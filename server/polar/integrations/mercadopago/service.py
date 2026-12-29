from hashlib import sha256
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy.exc import IntegrityError

from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, NotPermitted, PolarError, ResourceNotFound
from polar.integrations.asaas.schemas import PaymentProviderSettings
from polar.kit.encryption import EncryptedString
from polar.models import MercadoPagoConnection, Organization
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.mercadopago import ACCESS, WEBHOOK
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncReadSession, AsyncSession

from .client import MercadoPagoClient
from .repository import ConnectionRepository
from .schemas import Account, Credentials, MercadoPagoSettings


def profile_key(connection_id: UUID, profile: str) -> str:
    return sha256(f"{connection_id}:{profile}".encode()).hexdigest()


def _matches_environment(connection: MercadoPagoConnection) -> bool:
    return connection.live_mode == connection.organization.live_payments


def account_for(connection: MercadoPagoConnection) -> Account:
    if not _matches_environment(connection):
        raise NotPermitted("Mercado Pago connection environment mismatch.")
    return Account(
        seller_id=connection.seller_id,
        application_id=connection.application_id,
        live_mode=connection.live_mode,
    )


def can_dispatch(connection: MercadoPagoConnection) -> bool:
    return (
        connection.enabled
        and not connection.is_deleted
        and _matches_environment(connection)
        and (
            not connection.live_mode
            or f"{connection.application_id}:{connection.seller_id}"
            in settings.MERCADOPAGO_PRODUCTION_SELLERS
        )
    )


def automatic_payments(connection: MercadoPagoConnection) -> bool:
    approved = (
        settings.MERCADOPAGO_PRODUCTION_AUTOMATIC_PAYMENTS
        if connection.live_mode
        else settings.MERCADOPAGO_SANDBOX_AUTOMATIC_PAYMENTS
    )
    return can_dispatch(connection) and (
        f"{connection.application_id}:{connection.seller_id}" in approved
    )


async def client_for(connection: MercadoPagoConnection) -> MercadoPagoClient:
    return MercadoPagoClient(
        Credentials(
            account=account_for(connection),
            access_token=SecretStr(
                await connection.access_token.decrypt(id=str(connection.id))
            ),
            automatic_payments_enabled=automatic_payments(connection),
        )
    )


def describe(seller_id: str, live_mode: bool) -> PaymentProviderSettings:
    return PaymentProviderSettings(
        processor=PaymentProcessor.mercadopago,
        environment=AsaasEnvironment.production
        if live_mode
        else AsaasEnvironment.sandbox,
        account_suffix=seller_id[-6:],
    )


class MercadoPagoService:
    async def checkout_metadata(
        self,
        session: AsyncReadSession,
        organization_id: UUID,
        connection_id: UUID | None,
    ) -> dict[str, str]:
        connection = await ConnectionRepository.from_session(session).active(
            organization_id
        )
        if (
            not connection
            or connection.id != connection_id
            or not can_dispatch(connection)
        ):
            return {}
        return {
            "mercadopago_public_key": connection.public_key,
            "mercadopago_live_mode": str(connection.live_mode).lower(),
            "mercadopago_automatic": str(automatic_payments(connection)).lower(),
        }

    async def test(
        self, data: MercadoPagoSettings, organization: Organization
    ) -> PaymentProviderSettings:
        token = data.access_token.get_secret_value()
        if (
            not token.startswith(f"APP_USR-{data.application_id}-")
            or not token.endswith(f"-{data.seller_id}")
            or data.webhook_secret == data.access_token
            or (
                organization.live_payments
                and not data.public_key.startswith("APP_USR-")
            )
        ):
            raise BadRequest(
                "Check the Mercado Pago application, seller and credentials."
            )
        account = Account(
            seller_id=data.seller_id,
            application_id=data.application_id,
            live_mode=organization.live_payments,
        )
        await MercadoPagoClient(
            Credentials(account=account, access_token=data.access_token)
        ).verify_account()
        return describe(data.seller_id, organization.live_payments)

    async def connect(
        self,
        session: AsyncSession,
        organization: Organization,
        data: MercadoPagoSettings,
    ) -> PaymentProviderSettings:
        result = await self.test(data, organization)
        if (
            organization.live_payments
            and f"{data.application_id}:{data.seller_id}"
            not in settings.MERCADOPAGO_PRODUCTION_SELLERS
        ):
            raise NotPermitted(
                "This Mercado Pago seller is not enabled for production."
            )
        organizations = OrganizationRepository.from_session(session)
        locked = await organizations.get_operational_by_id(
            organization.id, for_update=True
        )
        if locked is None:
            raise ResourceNotFound()
        repo = ConnectionRepository.from_session(session)
        active = await repo.active(organization.id)
        if active and active.seller_id != data.seller_id:
            raise PolarError(
                "Disable the current BRL provider before changing accounts.", 409
            )
        connection = await repo.by_seller(
            data.seller_id, live_mode=organization.live_payments
        )
        if connection is None:
            connection = MercadoPagoConnection(
                id=MercadoPagoConnection.generate_id(),
                organization=locked,
                seller_id=data.seller_id,
                application_id=data.application_id,
                live_mode=organization.live_payments,
            )
        elif (
            connection.organization_id != organization.id
            or connection.application_id != data.application_id
        ):
            raise PolarError(
                "This seller is bound to another organization or application.", 409
            )
        await organizations.preserve_payment_default(
            locked, PaymentProcessor.mercadopago
        )
        connection.public_key = data.public_key
        connection.enabled = True
        connection.access_token = await EncryptedString.encrypt(
            data.access_token.get_secret_value(),
            context={**ACCESS, "id": str(connection.id)},
        )
        if data.webhook_secret:
            connection.webhook_secret = await EncryptedString.encrypt(
                data.webhook_secret.get_secret_value(),
                context={**WEBHOOK, "id": str(connection.id)},
            )
        try:
            await repo.create(connection, flush=True)
        except IntegrityError:
            raise PolarError("Mercado Pago account conflict.", 409) from None
        return result


mercadopago = MercadoPagoService()
