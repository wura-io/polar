from hmac import compare_digest
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, NotPermitted, PolarError, ResourceNotFound
from polar.external_event.service import external_event as external_event_service
from polar.kit.crypto import generate_token
from polar.models import AsaasConnection, Checkout, Organization
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.external_event import ExternalEventSource
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncReadSession, AsyncSession

from .client import verify_account
from .repository import AsaasConnectionRepository
from .schemas import AsaasNotification, PaymentProviderSettings, PaymentProviderUpdate


class ConnectionConflict(PolarError):
    def __init__(self) -> None:
        super().__init__(
            "This account cannot be linked. Use a separate Asaas account per "
            "organization and switch to Stripe before changing accounts.",
            409,
        )


class AsaasConnectionService:
    @property
    def environment(self) -> AsaasEnvironment:
        if settings.is_production():
            return AsaasEnvironment.production
        return AsaasEnvironment.sandbox

    def describe(self, account_id: UUID | None) -> PaymentProviderSettings:
        return PaymentProviderSettings(
            processor=PaymentProcessor.asaas if account_id else PaymentProcessor.stripe,
            environment=self.environment,
            account_suffix=str(account_id)[-6:] if account_id else None,
        )

    async def get_settings(
        self, session: AsyncReadSession, organization_id: UUID
    ) -> PaymentProviderSettings:
        active = await AsaasConnectionRepository.from_session(session).get_active(
            organization_id, self.environment
        )
        return self.describe(active.account_id if active else None)

    async def test(
        self,
        session: AsyncReadSession,
        organization_id: UUID,
        api_key: SecretStr | None,
    ) -> PaymentProviderSettings:
        active = await AsaasConnectionRepository.from_session(session).get_active(
            organization_id, self.environment
        )
        if api_key is None:
            if active is None:
                raise BadRequest("Enter an Asaas API key.")
            api_key = SecretStr(await active.get_api_key())
        account_id = await verify_account(api_key, self.environment)
        if active and active.account_id != account_id:
            raise ConnectionConflict()
        return self.describe(account_id)

    async def update(
        self,
        session: AsyncSession,
        organization: Organization,
        data: PaymentProviderUpdate,
    ) -> PaymentProviderSettings:
        key = data.api_key
        secret = data.webhook_secret
        if secret is not None:
            token = secret.get_secret_value()
            if (
                not 32 <= len(token) <= 255
                or not token.isascii()
                or not token.isprintable()
                or " " in token
                or token.startswith("$aact_")
            ):
                raise BadRequest(
                    "Use a separate webhook token of 32 to 255 printable ASCII characters without spaces."
                )
        if data.processor == PaymentProcessor.asaas:
            if self.environment != AsaasEnvironment.sandbox:
                raise BadRequest("Asaas card processing is only available in sandbox.")
            if key is None:
                raise BadRequest("Enter an Asaas API key.")
            account_id = await verify_account(key, self.environment)
        elif key is not None or secret is not None:
            raise BadRequest("Do not send Asaas credentials when selecting Stripe.")

        locked = await OrganizationRepository.from_session(session).get_by_id(
            organization.id, for_update=True
        )
        if locked is None:
            raise ResourceNotFound()
        repo = AsaasConnectionRepository.from_session(session)
        active = await repo.get_active(organization.id, self.environment)
        if key is None:
            if active:
                await repo.update(active, update_dict={"enabled": False}, flush=True)
            return self.describe(None)

        if active and active.account_id != account_id:
            raise ConnectionConflict()
        connection = active or await repo.get_by_account(self.environment, account_id)
        if connection is None:
            connection = AsaasConnection(
                id=AsaasConnection.generate_id(),
                organization=locked,
                environment=self.environment,
                account_id=account_id,
            )
            await connection.set_webhook_secret(
                secret.get_secret_value() if secret else generate_token()
            )
        elif connection.organization_id != organization.id:
            raise ConnectionConflict()
        elif secret is not None:
            await connection.set_webhook_secret(secret.get_secret_value())
        await connection.set_api_key(key.get_secret_value())
        connection.enabled = True
        try:
            await repo.create(connection, flush=True)
        except IntegrityError:
            raise ConnectionConflict() from None
        return self.describe(account_id)

    async def receive_webhook(
        self, session: AsyncSession, notification: AsaasNotification, token: str
    ) -> None:
        connection = await AsaasConnectionRepository.from_session(
            session
        ).get_by_account(self.environment, notification.account.id)
        if connection is None or self.environment != AsaasEnvironment.sandbox:
            raise NotPermitted()
        expected = await connection.webhook_secret_encrypted.decrypt(
            id=str(connection.id)
        )
        if not compare_digest(expected.encode(), token.encode()):
            raise NotPermitted()

        payment = notification.payment
        if not notification.event.startswith("PAYMENT_") or payment is None:
            return
        if not payment.externalReference:
            return
        try:
            checkout_id = UUID(payment.externalReference)
        except ValueError:
            # An organization may also collect payments outside Polar.
            return

        await external_event_service.enqueue(
            session,
            ExternalEventSource.asaas,
            "asaas.webhook.payment",
            f"{connection.id}:{notification.id}",
            {
                "event": notification.event,
                "connection_id": str(connection.id),
                "checkout_id": str(checkout_id),
                "payment_id": payment.id,
            },
        )

    async def resolve_checkout(
        self, session: AsyncReadSession, organization_id: UUID, currency: str
    ) -> tuple[PaymentProcessor, UUID | None]:
        if currency != "brl":
            return PaymentProcessor.stripe, None
        connection = await AsaasConnectionRepository.from_session(session).get_active(
            organization_id, self.environment
        )
        if connection is None:
            return PaymentProcessor.stripe, None
        if self.environment != AsaasEnvironment.sandbox:
            raise BadRequest("Asaas card processing is only available in sandbox.")
        return PaymentProcessor.asaas, connection.id

    async def get_checkout_key(
        self, session: AsyncReadSession, checkout: Checkout, *, reconcile: bool = False
    ) -> SecretStr:
        if checkout.asaas_connection_id is None:
            raise BadRequest("Missing Asaas connection. Start a new checkout.")
        connection = await AsaasConnectionRepository.from_session(
            session
        ).get_for_checkout(
            checkout.organization_id, checkout.asaas_connection_id, self.environment
        )
        # Disabled accounts may still have charges awaiting verification.
        if connection is None or not (connection.enabled or reconcile):
            raise BadRequest("Asaas connection disabled. Start a new checkout.")
        return SecretStr(await connection.get_api_key())


asaas_connection = AsaasConnectionService()
