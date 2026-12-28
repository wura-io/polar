from dataclasses import dataclass
from uuid import UUID

from polar.enums import PaymentProcessor
from polar.integrations.asaas.service import (
    asaas_connection as asaas_connection_service,
)
from polar.integrations.mercadopago.repository import ConnectionRepository
from polar.integrations.mercadopago.service import account_for, automatic_payments
from polar.postgres import AsyncReadSession


@dataclass(frozen=True)
class CheckoutDestination:
    processor: PaymentProcessor
    asaas_id: UUID | None = None
    mercadopago_id: UUID | None = None
    public_key: str | None = None
    automatic: bool = False

    @property
    def metadata(self) -> dict[str, str]:
        if not self.public_key:
            return {}
        return {
            "mercadopago_public_key": self.public_key,
            "mercadopago_automatic": "true" if self.automatic else "false",
        }


async def resolve_checkout(
    session: AsyncReadSession, organization_id: UUID, currency: str
) -> CheckoutDestination:
    if currency == "brl":
        connection = await ConnectionRepository.from_session(session).active(
            organization_id
        )
        if connection:
            account_for(connection)
            return CheckoutDestination(
                PaymentProcessor.mercadopago,
                mercadopago_id=connection.id,
                public_key=connection.public_key,
                automatic=automatic_payments(connection),
            )
    processor, connection_id = await asaas_connection_service.resolve_checkout(
        session, organization_id, currency
    )
    return CheckoutDestination(processor, asaas_id=connection_id)
