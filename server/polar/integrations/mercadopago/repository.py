from uuid import UUID

from sqlalchemy.orm import joinedload

from polar.config import settings
from polar.kit.repository import (
    RepositoryBase,
    RepositorySoftDeletionIDMixin,
    RepositorySoftDeletionMixin,
)
from polar.models import (
    Checkout,
    MercadoPagoCharge,
    MercadoPagoConnection,
    Order,
    Payment,
    PaymentMethod,
)
from polar.models.payment import PaymentStatus


class ConnectionRepository(
    RepositorySoftDeletionIDMixin[MercadoPagoConnection, UUID],
    RepositorySoftDeletionMixin[MercadoPagoConnection],
    RepositoryBase[MercadoPagoConnection],
):
    model = MercadoPagoConnection

    async def active(self, organization_id: UUID) -> MercadoPagoConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.organization_id == organization_id,
                self.model.live_mode == settings.is_production(),
                self.model.enabled,
            )
        )

    async def by_seller(self, seller_id: str) -> MercadoPagoConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.live_mode == settings.is_production(),
                self.model.seller_id == seller_id,
            )
        )


class ChargeRepository(
    RepositorySoftDeletionIDMixin[MercadoPagoCharge, UUID],
    RepositorySoftDeletionMixin[MercadoPagoCharge],
    RepositoryBase[MercadoPagoCharge],
):
    model = MercadoPagoCharge

    async def for_profile(
        self, connection_id: UUID, profile_key: str
    ) -> MercadoPagoCharge | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .join(PaymentMethod, PaymentMethod.id == self.model.id)
            .where(
                self.model.connection_id == connection_id,
                PaymentMethod.processor_id == profile_key,
            )
            .options(joinedload(self.model.connection))
        )

    async def locked(self, reference: UUID) -> MercadoPagoCharge | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .where(
                self.model.id == reference,
            )
            .options(joinedload(self.model.connection), joinedload(self.model.payment))
            .with_for_update(of=self.model)
            .execution_options(populate_existing=True)
        )

    async def for_refund(
        self, order: Order, payment: Payment
    ) -> MercadoPagoCharge | None:
        checkout_id = order.checkout_id or (
            order.subscription.checkout_id if order.subscription else None
        )
        return await self.get_one_or_none(
            self.get_base_statement()
            .join(
                Checkout, Checkout.mercadopago_connection_id == self.model.connection_id
            )
            .where(
                self.model.id == payment.id,
                self.model.customer_id == order.customer_id,
                self.model.remote_order_id.is_not(None),
                Checkout.id == checkout_id,
                Checkout.customer_id == order.customer_id,
                Checkout.organization_id == order.organization_id,
                Checkout.payment_processor == payment.processor,
            )
            .options(joinedload(self.model.connection))
        )

    async def for_checkout(self, checkout_id: UUID) -> MercadoPagoCharge | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .join(self.model.payment)
            .where(
                Payment.checkout_id == checkout_id,
                Payment.status == PaymentStatus.succeeded,
            )
            .options(joinedload(self.model.connection), joinedload(self.model.payment))
        )
