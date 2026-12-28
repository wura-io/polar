from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, func, select

from polar.authz.types import AccessibleOrganizationID
from polar.enums import PaymentProcessor
from polar.kit.repository import (
    Options,
    RepositoryBase,
    RepositorySoftDeletionIDMixin,
    RepositorySoftDeletionMixin,
    RepositorySortingMixin,
    SortingClause,
)
from polar.models import Order, Payment
from polar.models.order import OrderBillingReasonInternal
from polar.models.payment import (
    DUNNING_COUNTING_TRIGGERS,
    PaymentStatus,
    PaymentTrigger,
)

from .sorting import PaymentSortProperty


class PaymentRepository(
    RepositorySortingMixin[Payment, PaymentSortProperty],
    RepositorySoftDeletionIDMixin[Payment, UUID],
    RepositorySoftDeletionMixin[Payment],
    RepositoryBase[Payment],
):
    model = Payment

    async def has_pending_asaas_subscription_payment(
        self,
        subscription_id: UUID,
        *,
        billing_reason: OrderBillingReasonInternal | None = None,
    ) -> bool:
        statement = (
            self.get_base_statement()
            .join(Payment.order)
            .where(
                Order.subscription_id == subscription_id,
                Payment.processor == PaymentProcessor.asaas,
                Payment.status == PaymentStatus.pending,
            )
        )
        if billing_reason is not None:
            statement = statement.where(Order.billing_reason == billing_reason)
        return bool(await self.session.scalar(select(statement.exists())))

    async def has_unresolved_or_paid_order(self, order_id: UUID) -> bool:
        statement = self.get_base_statement().where(
            Payment.order_id == order_id, Payment.status != PaymentStatus.failed
        )
        return bool(await self.session.scalar(select(statement.exists())))

    async def claim_asaas_renewal(self, payment_id: UUID) -> bool:
        attempt = await self.get_by_id(payment_id, for_update=True)
        if (
            attempt is None
            or attempt.processor != PaymentProcessor.asaas
            or attempt.status != PaymentStatus.pending
            or attempt.processor_id != f"asaas:requested:{attempt.id}"
        ):
            return False
        attempt.processor_id = f"asaas:submitted:{attempt.id}"
        return True

    async def claim_asaas_debit(
        self, payment_id: UUID, provider_id: str, connection_id: UUID
    ) -> bool:
        attempt = await self.get_by_id(payment_id, for_update=True)
        if (
            attempt is None
            or attempt.processor != PaymentProcessor.asaas
            or not (
                attempt.trigger == PaymentTrigger.subscription_cycle
                or (
                    attempt.trigger == PaymentTrigger.retry_customer
                    and attempt.processor_metadata.get("charge_reference")
                    and attempt.asaas_payment_id == provider_id
                )
            )
            or attempt.status != PaymentStatus.pending
            or attempt.processor_id
            not in {
                f"asaas:submitted:{payment_id}",
                provider_id,
                Payment.asaas_key(connection_id, provider_id),
            }
            or attempt.processor_metadata.get("debit_submitted")
        ):
            return False
        attempt.processor_id = Payment.asaas_key(connection_id, provider_id)
        attempt.processor_metadata = {
            **attempt.processor_metadata,
            "debit_submitted": True,
        }
        return True

    async def get_pending_asaas_renewal(self, order_id: UUID) -> Payment | None:
        return await self.get_pending_renewal(order_id, PaymentProcessor.asaas)

    async def get_pending_renewal(
        self, order_id: UUID, processor: PaymentProcessor
    ) -> Payment | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                Payment.order_id == order_id,
                Payment.processor == processor,
                Payment.status == PaymentStatus.pending,
                Payment.checkout_id.is_(None),
            )
        )

    async def get_all_by_customer(
        self, customer_id: UUID, *, status: PaymentStatus | None = None
    ) -> Sequence[Payment]:
        statement = (
            self.get_base_statement()
            .join(Order, Payment.order_id == Order.id)
            .where(~Order.is_deleted, Order.customer_id == customer_id)
        )
        if status is not None:
            statement = statement.where(Payment.status == status)
        return await self.get_all(statement)

    async def get_succeeded_by_order(
        self, order_id: UUID, *, options: Options = ()
    ) -> Payment | None:
        statement = (
            self.get_base_statement()
            .where(
                Payment.order_id == order_id,
                Payment.status == PaymentStatus.succeeded,
            )
            .options(*options)
        )
        return await self.get_one_or_none(statement)

    async def get_by_processor_id(
        self, processor: PaymentProcessor, processor_id: str, *, options: Options = ()
    ) -> Payment | None:
        statement = (
            self.get_base_statement()
            .where(Payment.processor == processor, Payment.processor_id == processor_id)
            .options(*options)
        )
        return await self.get_one_or_none(statement)

    async def get_asaas_payment(
        self,
        connection_id: UUID,
        provider_id: str,
        *,
        checkout_id: UUID | None = None,
        order_id: UUID | None = None,
    ) -> Payment | None:
        if checkout_id is None and order_id is None:
            raise ValueError("Missing Asaas operation reference")
        statement = self.get_base_statement().where(
            Payment.processor == PaymentProcessor.asaas,
            Payment.processor_id.in_(
                [Payment.asaas_key(connection_id, provider_id), provider_id]
            ),
            Payment.checkout_id == checkout_id,
        )
        if order_id is not None:
            statement = statement.where(Payment.order_id == order_id)
        return await self.get_one_or_none(statement)

    def get_statement_by_org_ids(
        self, org_ids: set[AccessibleOrganizationID]
    ) -> Select[Payment]:
        statement = self.get_base_statement()
        statement = statement.where(Payment.organization_id.in_(org_ids))
        return statement

    def get_sorting_clause(self, property: PaymentSortProperty) -> SortingClause:
        match property:
            case PaymentSortProperty.created_at:
                return Payment.created_at
            case PaymentSortProperty.status:
                return Payment.status
            case PaymentSortProperty.amount:
                return Payment.amount
            case PaymentSortProperty.method:
                return Payment.method

    async def count_failed_payments_for_order(self, order_id: UUID) -> int:
        """Count failed payments that count toward the dunning ceiling.

        See :data:`polar.models.payment.DUNNING_COUNTING_TRIGGERS` for the
        set of triggers included. Legacy rows with ``trigger IS NULL`` are
        excluded — the safer default for customers on historical data.
        """
        statement = select(func.count(Payment.id)).where(
            Payment.order_id == order_id,
            Payment.status == PaymentStatus.failed,
            Payment.trigger.in_(DUNNING_COUNTING_TRIGGERS),
        )
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def count_customer_retry_payments_for_order(self, order_id: UUID) -> int:
        """Count all payments triggered by manual customer retry for an order.

        Counts payments of *any* status (pending, failed, succeeded) with
        ``trigger = retry_customer`` to enforce a per-order ceiling on manual
        retry attempts — separate from the dunning ceiling.
        """
        return await self.count_payments_for_order_by_trigger(
            order_id, PaymentTrigger.retry_customer
        )

    async def count_payments_for_order_by_trigger(
        self, order_id: UUID, trigger: PaymentTrigger
    ) -> int:
        statement = select(func.count(Payment.id)).where(
            Payment.order_id == order_id,
            Payment.trigger == trigger,
        )
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def get_failed_card_payments_by_network_transaction_id(
        self, network_transaction_id: str, *, since: datetime
    ) -> Sequence[Payment]:
        statement = (
            self.get_base_statement()
            .where(
                Payment.status == PaymentStatus.failed,
                Payment.method == "card",
                Payment.created_at >= since,
                Payment.method_metadata["network_transaction_id"].astext.contains(
                    network_transaction_id, autoescape=True
                ),
            )
            .order_by(Payment.created_at.desc())
        )
        return await self.get_all(statement)

    async def get_failed_payments_by_amount_and_time(
        self, amount: int, currency: str, *, start: datetime, end: datetime
    ) -> Sequence[Payment]:
        statement = self.get_base_statement().where(
            Payment.status == PaymentStatus.failed,
            Payment.amount == amount,
            Payment.currency == currency,
            Payment.created_at >= start,
            Payment.created_at <= end,
        )
        return await self.get_all(statement)

    async def has_pending_sepa_debit_for_order(self, order_id: UUID) -> bool:
        statement = select(
            self.get_base_statement()
            .where(
                Payment.order_id == order_id,
                Payment.status == PaymentStatus.pending,
                Payment.method == "sepa_debit",
            )
            .exists()
        )
        return bool(await self.session.scalar(statement))

    async def get_latest_for_order(self, order_id: UUID) -> Payment | None:
        """Get the latest payment for a specific order."""
        statement = (
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
        return await self.get_one_or_none(statement)

    async def get_all_by_order(
        self, order_id: UUID, *, options: Options = ()
    ) -> Sequence[Payment]:
        """Get all payments for a specific order."""
        statement = (
            self.get_base_statement()
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at.desc())
            .options(*options)
        )
        return await self.get_all(statement)
