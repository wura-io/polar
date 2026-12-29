from uuid import UUID

from sqlalchemy import Select
from sqlalchemy.orm import joinedload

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
    Organization,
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

    def get_base_statement(
        self, *, include_deleted: bool = False
    ) -> Select[MercadoPagoConnection]:
        return (
            super()
            .get_base_statement(include_deleted=include_deleted)
            .options(joinedload(self.model.organization))
        )

    async def active(self, organization_id: UUID) -> MercadoPagoConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.organization_id == organization_id,
                self.model.organization.has(
                    self.model.live_mode == Organization.live_payments
                ),
                self.model.enabled,
            )
        )

    async def by_seller(
        self,
        seller_id: str,
        *,
        live_mode: bool | None = None,
        connection_id: UUID | None = None,
    ) -> MercadoPagoConnection | None:
        statement = self.get_base_statement().where(self.model.seller_id == seller_id)
        if live_mode is not None:
            statement = statement.where(self.model.live_mode == live_mode)
        if connection_id is not None:
            statement = statement.where(self.model.id == connection_id)
        matches = await self.get_all(statement.limit(2))
        return matches[0] if len(matches) == 1 else None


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
            .options(
                joinedload(self.model.connection).joinedload(
                    MercadoPagoConnection.organization
                )
            )
        )

    async def locked(self, reference: UUID) -> MercadoPagoCharge | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .where(
                self.model.id == reference,
            )
            .options(
                joinedload(self.model.connection).joinedload(
                    MercadoPagoConnection.organization
                ),
                joinedload(self.model.payment),
            )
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
            .options(
                joinedload(self.model.connection).joinedload(
                    MercadoPagoConnection.organization
                )
            )
        )

    async def for_checkout(self, checkout_id: UUID) -> MercadoPagoCharge | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .join(self.model.payment)
            .where(
                Payment.checkout_id == checkout_id,
                Payment.status == PaymentStatus.succeeded,
            )
            .options(
                joinedload(self.model.connection).joinedload(
                    MercadoPagoConnection.organization
                ),
                joinedload(self.model.payment),
            )
        )
