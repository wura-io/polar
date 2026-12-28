from datetime import UTC
from hmac import compare_digest
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from polar.checkout.repository import CheckoutRepository
from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, NotPermitted, PolarError, ResourceNotFound
from polar.external_event.service import external_event as external_event_service
from polar.integrations.abacatepay.repository import (
    ConnectionRepository as AbacatePayConnectionRepository,
)

from polar.integrations.mercadopago.repository import ConnectionRepository
from polar.integrations.mercadopago.service import describe as describe_mercadopago
from polar.kit.crypto import generate_token
from polar.models import (
    AsaasConnection,
    Checkout,
    Order,
    Organization,
    Payment,
    Subscription,
)
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderBillingReasonInternal
from polar.models.organization import OrganizationStatus
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncReadSession, AsyncSession

from .client import verify_account
from .repository import AsaasConnectionRepository
from .schemas import AsaasNotification, PaymentProviderSettings, PaymentProviderUpdate

SUBSCRIPTION_INVOICE_REASONS = {
    OrderBillingReasonInternal.subscription_cycle,
    OrderBillingReasonInternal.subscription_cycle_after_trial,
    OrderBillingReasonInternal.subscription_update,
}


class ConnectionConflict(PolarError):
    def __init__(self) -> None:
        super().__init__(
            "This account cannot be linked. Use a separate Asaas account per "
            "organization and disconnect before changing accounts.",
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
            processor=PaymentProcessor.asaas if account_id else None,
            environment=self.environment,
            account_suffix=str(account_id)[-6:] if account_id else None,
        )

    async def get_settings(
        self, session: AsyncReadSession, organization_id: UUID
    ) -> PaymentProviderSettings:
        abacate = await AbacatePayConnectionRepository.from_session(session).active(
            organization_id
        )
        if abacate:
            return PaymentProviderSettings(
                processor=PaymentProcessor.abacatepay,
                environment=self.environment,
                account_suffix=abacate.store_id[-6:],
            )

        mp = await ConnectionRepository.from_session(session).active(organization_id)
        if mp:
            return describe_mercadopago(mp.seller_id)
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
        if data.processor == PaymentProcessor.mercadopago:
            raise BadRequest("Use the Mercado Pago connection endpoint.")
        secret = data.webhook_secret
        if data.processor == PaymentProcessor.abacatepay:
            raise BadRequest("Use the AbacatePay connection settings.")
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
            raise BadRequest("Do not send credentials when disconnecting Asaas.")

        locked = await OrganizationRepository.from_session(session).get_by_id(
            organization.id, for_update=True
        )
        if locked is None:
            raise ResourceNotFound()
        mp = await ConnectionRepository.from_session(session).active(organization.id)
        if mp:
            if key is not None:
                raise ConnectionConflict()
            mp.enabled = False
        repo = AsaasConnectionRepository.from_session(session)
        abacate = await AbacatePayConnectionRepository.from_session(session).active(
            organization.id
        )
        if abacate:
            if key is not None:
                raise BadRequest("Disable AbacatePay before switching to Asaas.")
            abacate.enabled = False
            await session.flush()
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
        if (
            locked.status == OrganizationStatus.CREATED
            and locked.slug
            and not locked.is_deleted
        ):
            locked.set_status(OrganizationStatus.ACTIVE)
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

        occurred_at = notification.dateCreated
        if occurred_at is not None and occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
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
                **(
                    {"occurred_at": occurred_at.astimezone(UTC).isoformat()}
                    if occurred_at
                    else {}
                ),
            },
        )

    async def resolve_checkout(
        self, session: AsyncReadSession, organization_id: UUID, currency: str
    ) -> tuple[PaymentProcessor | Literal["unconfigured"], UUID | None]:
        if currency != "brl":
            return "unconfigured", None
        abacate = await AbacatePayConnectionRepository.from_session(session).active(
            organization_id
        )
        if abacate:
            return PaymentProcessor.abacatepay, abacate.id
        mp = await ConnectionRepository.from_session(session).active(organization_id)
        if mp:
            return PaymentProcessor.mercadopago, mp.id
        connection = await AsaasConnectionRepository.from_session(session).get_active(
            organization_id, self.environment
        )
        if connection is None:
            return "unconfigured", None
        if self.environment != AsaasEnvironment.sandbox:
            raise BadRequest("Asaas card processing is only available in sandbox.")
        return PaymentProcessor.asaas, connection.id

    async def get_subscription_origin(
        self, session: AsyncReadSession, subscription: Subscription
    ) -> Checkout | None:
        if subscription.currency != "brl" or subscription.checkout_id is None:
            return None
        origin = await CheckoutRepository.from_session(session).get_by_id(
            subscription.checkout_id, include_deleted=True
        )
        if origin is None or origin.payment_processor not in (
            PaymentProcessor.asaas,
            PaymentProcessor.abacatepay,
            PaymentProcessor.mercadopago,
        ):
            return None
        if (
            origin.organization_id != subscription.organization_id
            or origin.customer_id != subscription.customer_id
            or origin.currency != subscription.currency
            or (
                origin.asaas_connection_id
                if origin.payment_processor == PaymentProcessor.asaas
                else origin.mercadopago_connection_id
                if origin.payment_processor == PaymentProcessor.mercadopago
                else origin.abacatepay_connection_id
            )
            is None
        ):
            raise NotPermitted("Invalid subscription checkout binding.")
        return origin

    async def get_refund_checkout(
        self, session: AsyncReadSession, order: Order, payment: Payment
    ) -> Checkout | None:
        if (
            self.environment != AsaasEnvironment.sandbox
            or payment.processor != PaymentProcessor.asaas
            or not payment.is_succeeded
            or payment.method != "card"
            or payment.order_id != order.id
            or payment.checkout_id != order.checkout_id
            or payment.organization_id != order.organization_id
            or payment.amount != order.total_amount
            or payment.currency != order.currency
            or order.currency != "brl"
        ):
            return None
        origin = order.checkout_id
        if order.subscription_id is not None:
            subscription = order.subscription
            if (
                subscription is None
                or subscription.organization_id != order.organization_id
                or subscription.customer_id != order.customer_id
                or (origin is not None and origin != subscription.checkout_id)
                or (
                    origin is None
                    and order.billing_reason not in SUBSCRIPTION_INVOICE_REASONS
                )
            ):
                return None
            origin = subscription.checkout_id
        if origin is None:
            return None
        checkouts = CheckoutRepository.from_session(session)
        checkout = await checkouts.get_by_id(
            origin, options=checkouts.get_eager_options()
        )
        if (
            checkout is None
            or checkout.organization_id != order.organization_id
            or checkout.customer_id != order.customer_id
            or checkout.currency != order.currency
            or checkout.status != CheckoutStatus.succeeded
            or checkout.payment_processor != PaymentProcessor.asaas
            or checkout.asaas_connection_id is None
        ):
            return None
        if payment.checkout_id is not None and (
            not checkout.has_asaas_card_payment
            or checkout.total_amount != payment.amount
        ):
            return None
        return checkout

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
