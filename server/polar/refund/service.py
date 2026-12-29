import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import stripe as stripe_lib
import structlog
from sqlalchemy.orm import joinedload

from polar.auth.models import AuthSubject
from polar.auth.permission import OrganizationPermission
from polar.authz.service import assert_resource_permission, get_accessible_org_ids
from polar.benefit.grant.service import benefit_grant as benefit_grant_service
from polar.customer_seat.service import seat_service as customer_seat_service
from polar.dispute.repository import DisputeRepository
from polar.enums import PaymentProcessor
from polar.event.service import event as event_service
from polar.event.system import OrderRefundedMetadata, SystemEvent, build_system_event
from polar.exceptions import PolarError, PolarRequestValidationError, ResourceNotFound
from polar.integrations.abacatepay.repository import (
    AttemptRepository,
    ConnectionRepository,
)
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.asaas.service import (
    asaas_connection as asaas_connection_service,
)
from polar.integrations.mercadopago.repository import (
    ChargeRepository as MercadoPagoChargeRepository,
)
from polar.integrations.mercadopago.service import (
    can_dispatch as can_dispatch_mercadopago,
)
from polar.integrations.stripe.utils import get_expandable_id
from polar.kit.db.postgres import AsyncSession
from polar.kit.pagination import PaginationParams
from polar.kit.sorting import Sorting
from polar.logging import Logger
from polar.models import (
    Customer,
    Dispute,
    Order,
    Organization,
    Payment,
    Platform,
    User,
)
from polar.models.dispute import DisputeStatus
from polar.models.order import RefundAmountTooHigh
from polar.models.refund import Refund, RefundFailureReason, RefundReason, RefundStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.payment.repository import PaymentRepository
from polar.webhook.service import webhook as webhook_service
from polar.worker import enqueue_job

from .repository import RefundRepository
from .schemas import RefundCreate
from .sorting import RefundSortProperty

log: Logger = structlog.get_logger()


class RefundError(PolarError): ...


class RefundUnknownPayment(ResourceNotFound):
    def __init__(
        self, id: str | UUID, payment_type: Literal["charge", "order"]
    ) -> None:
        self.id = id
        message = f"Refund issued for unknown {payment_type}: {id}"
        super().__init__(message, 404)


class RefundedAlready(RefundError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Order is already fully refunded: {order.id}"
        super().__init__(message, 403)


class RefundDisputedPayment(RefundError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Refund cannot be issued for order with disputed payment: {order.id}"
        super().__init__(message, 403)


class RefundPendingCreation(RefundError):
    def __init__(self, refund_id: UUID) -> None:
        self.refund_id = refund_id
        message = f"Refund is pending creation: {refund_id}"
        super().__init__(message, 409)


class RevokeSubscriptionBenefitsProhibited(RefundError):
    def __init__(self) -> None:
        message = "Subscription benefits can only be revoked upon cancellation"
        super().__init__(message, 400)


class RefundsBlocked(RefundError):
    def __init__(self, order: Order, message: str | None = None) -> None:
        self.order = order
        super().__init__(message or f"Refunds are blocked for order: {order.id}", 403)


class RefundService:
    async def list(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        id: Sequence[UUID] | None = None,
        organization_id: Sequence[UUID] | None = None,
        order_id: Sequence[UUID] | None = None,
        subscription_id: Sequence[UUID] | None = None,
        customer_id: Sequence[UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        succeeded: bool | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[RefundSortProperty]] = (
            (RefundSortProperty.created_at, True),
        ),
    ) -> tuple[Sequence[Refund], int]:
        repository = RefundRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.sales_read
        )
        statement = repository.get_statement_by_org_ids(org_ids)

        if id is not None:
            statement = statement.where(Refund.id.in_(id))

        if organization_id is not None:
            statement = statement.where(
                Refund.organization_id.in_(
                    auth_subject.operational_ids(organization_id)
                )
            )

        if order_id is not None:
            statement = statement.where(Refund.order_id.in_(order_id))

        if subscription_id is not None:
            statement = statement.where(Refund.subscription_id.in_(subscription_id))

        if customer_id is not None:
            statement = statement.where(Refund.customer_id.in_(customer_id))

        if external_customer_id is not None:
            statement = statement.join(Customer).where(
                Customer.external_id.in_(external_customer_id)
            )

        if succeeded is not None:
            if succeeded:
                statement = statement.where(Refund.status == RefundStatus.succeeded)
            else:
                statement = statement.where(Refund.status != RefundStatus.succeeded)

        statement = repository.apply_sorting(statement, sorting).options(
            *repository.get_eager_options()
        )

        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def user_create(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        create_schema: RefundCreate,
    ) -> Refund:
        order_repository = OrderRepository.from_session(session)
        order = await order_repository.get_one_or_none(
            order_repository.get_readable_statement(auth_subject)
            .where(Order.id == create_schema.order_id)
            .options(*order_repository.get_eager_options())
        )
        if not order:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "order_id"),
                        "msg": "Order not found",
                        "input": create_schema.order_id,
                    }
                ]
            )

        await assert_resource_permission(
            session, auth_subject, order, OrganizationPermission.sales_manage
        )

        try:
            return await self.create(
                session,
                order,
                amount=create_schema.amount,
                reason=create_schema.reason,
                comment=create_schema.comment,
                revoke_benefits=create_schema.revoke_benefits,
                metadata=create_schema.metadata,
                idempotency_key=create_schema.idempotency_key,
            )
        except RefundAmountTooHigh as e:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "amount"),
                        "msg": "Refund amount exceeds refundable amount",
                        "input": create_schema.amount,
                    }
                ]
            ) from e

    async def create(
        self,
        session: AsyncSession,
        order: Order,
        *,
        amount: int,
        reason: RefundReason,
        comment: str | None = None,
        revoke_benefits: bool = False,
        metadata: dict[str, Any] | None = None,
        idempotency_key: UUID | None = None,
    ) -> Refund:
        repository = RefundRepository.from_session(session)
        order = await OrderRepository.from_session(session).lock_for_refund(order.id)
        if idempotency_key is not None:
            previous = await repository.get_by_key(order.id, idempotency_key)
            if previous is not None:
                if (
                    previous.amount != amount
                    or previous.reason != reason
                    or previous.comment != comment
                    or previous.revoke_benefits != revoke_benefits
                    or previous.user_metadata != (metadata or {})
                ):
                    raise RefundError(
                        "Refund key already used with different parameters.", 409
                    )
                return previous
        if order.refunds_blocked or not order.organization.can_refund:
            raise RefundsBlocked(order)

        if order.refunded:
            raise RefundedAlready(order)

        is_subscription = order.subscription_id is not None
        if revoke_benefits and is_subscription:
            raise RevokeSubscriptionBenefitsProhibited()

        payment_repository = PaymentRepository.from_session(session)
        payment = await payment_repository.get_succeeded_by_order(order.id)
        if payment is None:
            raise RefundUnknownPayment(order.id, payment_type="order")
        if payment.processor in {
            PaymentProcessor.asaas,
            PaymentProcessor.abacatepay,
            PaymentProcessor.mercadopago,
        }:
            if (
                not order.paid
                or payment.organization_id != order.organization_id
                or payment.currency != order.currency
            ):
                raise RefundsBlocked(order)
            if payment.processor == PaymentProcessor.asaas:
                checkout = await asaas_connection_service.get_refund_checkout(
                    session, order, payment
                )
                if checkout is None or checkout.asaas_connection_id is None:
                    raise RefundsBlocked(order)
                connection = await AsaasConnectionRepository.from_session(
                    session
                ).get_for_checkout(
                    order.organization_id,
                    checkout.asaas_connection_id,
                    await asaas_connection_service.environment_for(
                        session, order.organization_id
                    ),
                )
                if connection is None or not connection.enabled:
                    raise RefundsBlocked(order)
            elif payment.processor == PaymentProcessor.mercadopago:
                charge = await MercadoPagoChargeRepository.from_session(
                    session
                ).for_refund(order, payment)
                if (
                    not charge
                    or not can_dispatch_mercadopago(charge.connection)
                    or charge.connection.organization_id != order.organization_id
                    or payment.amount != order.net_amount
                ):
                    raise RefundsBlocked(order)
            else:
                attempt = await AttemptRepository.from_session(session).get(payment.id)
                if attempt is None or attempt.customer_id != order.customer_id:
                    raise RefundsBlocked(order)
                store = await ConnectionRepository.from_session(session).pinned(
                    order.organization_id, attempt.connection_id
                )
                if not store or not store.enabled:
                    raise RefundsBlocked(order)
            pending = await repository.get_pending_request(payment)
            if pending is not None:
                raise RefundPendingCreation(pending.id)
            disputes = await DisputeRepository.from_session(session).get_all_by_order(
                order.id
            )
            if any(d.status != DisputeStatus.won for d in disputes):
                raise RefundDisputedPayment(order)
            if not 0 < amount <= order.refundable_amount:
                raise RefundAmountTooHigh(order)
            if (
                payment.processor == PaymentProcessor.abacatepay
                or (
                    payment.processor == PaymentProcessor.asaas
                    and not order.organization.live_payments
                )
            ) and (amount != order.refundable_amount or amount != payment.amount):
                provider = (
                    "Asaas"
                    if payment.processor == PaymentProcessor.asaas
                    else "AbacatePay"
                )
                raise RefundsBlocked(
                    order, f"Only full refunds are available for {provider} payments."
                )
        else:
            raise RefundsBlocked(
                order, "Refund this legacy payment with its original provider."
            )

        refund = Refund(
            id=uuid.uuid4(),
            idempotency_key=idempotency_key,
            status=RefundStatus.pending,
            reason=reason,
            comment=comment,
            revoke_benefits=revoke_benefits,
            user_metadata=metadata or {},
            amount=amount,
            currency=order.currency,
            payment=payment,
            order=order,
            subscription=order.subscription,
            organization=order.organization,
            customer=order.customer,
            dispute=None,
            processor=payment.processor,
        )

        refund.processor_id = f"Polar {refund.id}"
        refund.processor_reason = "requested"
        refund = await repository.create(refund, flush=True)
        await self._on_created(session, refund)
        if payment.processor == PaymentProcessor.asaas:
            enqueue_job("asaas.refund", refund.id)
        elif payment.processor == PaymentProcessor.mercadopago:
            enqueue_job("mercadopago.refund", refund.id)
        else:
            enqueue_job("abacatepay.refund", refund.id)

        return refund

    async def finish_request(
        self,
        session: AsyncSession,
        order: Order,
        refund: Refund,
        status: Literal[
            RefundStatus.succeeded, RefundStatus.failed, RefundStatus.canceled
        ],
    ) -> None:
        if refund.status != RefundStatus.pending:
            return
        refund.order = order
        refund.customer = order.customer
        refund.status = status
        if refund.succeeded:
            if refund.total_amount > order.refundable_amount:
                raise RefundAmountTooHigh(order)
            await self._on_succeeded(session, refund)
            await self._revoke_benefits(session, refund)
        await self._on_updated(session, refund)

    async def reconcile_external(
        self,
        session: AsyncSession,
        order: Order,
        payment: Payment,
        refunded_total: int,
        *,
        processor_id: str | None = None,
        effective_at: datetime | None = None,
    ) -> None:
        # Asaas has no stable refund ID. Apply only the increase in the sum of
        # completed refunds while the caller holds the order lock.
        delta = refunded_total - order.refunded_amount
        if delta <= 0:
            return
        if delta > order.refundable_amount:
            raise RefundAmountTooHigh(order)
        refund = await RefundRepository.from_session(session).create(
            Refund(
                status=RefundStatus.succeeded,
                reason=RefundReason.other,
                amount=delta,
                currency=order.currency,
                payment=payment,
                order=order,
                organization=order.organization,
                customer=order.customer,
                subscription=order.subscription,
                dispute=None,
                processor=payment.processor,
                processor_id=processor_id
                or f"{payment.processor}:{payment.id}:{refunded_total}",
                effective_at=effective_at,
                processor_reason="external",
                revoke_benefits=order.subscription_id is None
                and delta == order.refundable_amount,
            ),
            flush=True,
        )
        await self._on_created(session, refund)

    async def upsert_from_stripe(
        self, session: AsyncSession, stripe_refund: stripe_lib.Refund
    ) -> Refund:
        repository = RefundRepository.from_session(session)
        order_repository = OrderRepository.from_session(session)
        refund = await repository.get_by_processor_id(
            stripe_refund.id,
            options=repository.get_eager_options(
                order_options=order_repository.get_eager_options()
            ),
        )

        if refund is not None:
            return await self.update_from_stripe(session, refund, stripe_refund)

        if stripe_refund.metadata and getattr(
            stripe_refund.metadata, "refund_id", None
        ):
            raise RefundPendingCreation(uuid.UUID(stripe_refund.metadata["refund_id"]))

        return await self.create_from_stripe(session, stripe_refund)

    async def create_from_stripe(
        self,
        session: AsyncSession,
        stripe_refund: stripe_lib.Refund,
    ) -> Refund:
        repository = RefundRepository.from_session(session)
        order, payment = await self._get_resources(session, stripe_refund)

        refund = Refund.from_stripe(stripe_refund, order, payment)

        refund = await repository.create(refund, flush=True)

        await self._on_created(session, refund)

        return refund

    async def update_from_stripe(
        self,
        session: AsyncSession,
        refund: Refund,
        stripe_refund: stripe_lib.Refund,
    ) -> Refund:
        repository = RefundRepository.from_session(session)
        had_succeeded = refund.succeeded
        status = (
            RefundStatus(stripe_refund.status)
            if stripe_refund.status
            else refund.status
        )

        # Reference: https://docs.stripe.com/refunds#see-also
        # Only `metadata` and `destination_details` should update according to
        # docs, but a pending refund can surely become `succeeded`, `canceled` or `failed`
        refund = await repository.update(
            refund,
            update_dict={
                "failure_reason": RefundFailureReason.from_stripe(
                    getattr(stripe_refund, "failure_reason", None)
                ),
                "destination_details": Refund.destination_details_from_stripe(
                    stripe_refund
                ),
                "processor_receipt_number": stripe_refund.receipt_number,
            },
        )
        if status in (RefundStatus.canceled, RefundStatus.failed) and had_succeeded:
            return await self.revert(session, refund.id, status=status)

        refund.status = status
        await self._on_updated(session, refund)

        transitioned_to_succeeded = refund.succeeded and not had_succeeded
        if transitioned_to_succeeded:
            await self._on_succeeded(session, refund)

        return refund

    async def revert(
        self,
        session: AsyncSession,
        refund_id: UUID,
        *,
        status: Literal[
            RefundStatus.canceled, RefundStatus.failed
        ] = RefundStatus.canceled,
    ) -> Refund:
        """Reverse a succeeded refund in Polar without issuing a processor refund."""
        repository = RefundRepository.from_session(session)
        refund = await repository.get_for_reversal(
            refund_id,
            options=repository.get_eager_options(
                order_options=OrderRepository.from_session(session).get_eager_options()
            ),
        )
        if status not in (RefundStatus.failed, RefundStatus.canceled):
            raise ValueError("A reversed refund must be failed or canceled")
        if refund.status in (RefundStatus.failed, RefundStatus.canceled):
            return refund
        if not refund.succeeded:
            raise RefundError("Only a succeeded refund can be reversed", 409)

        refund.status = status
        await self._on_updated(session, refund)
        order = refund.order
        if order is not None:
            await session.refresh(order, ["refunded_amount"], with_for_update=True)
            await order_service.update_refunds(
                session,
                order,
                refunded_amount=-refund.amount,
            )
        return refund

    async def create_from_dispute(
        self,
        session: AsyncSession,
        dispute: Dispute,
    ) -> Refund:
        repository = RefundRepository.from_session(session)

        assert dispute.payment_processor is not None
        assert dispute.payment_processor_id is not None

        order_repository = OrderRepository.from_session(session)
        order = await order_repository.get_by_id(
            dispute.order_id, options=order_repository.get_eager_options()
        )
        assert order is not None
        payment_repository = PaymentRepository.from_session(session)
        payment = await payment_repository.get_by_id(dispute.payment_id)
        assert payment is not None

        refund = await repository.create(
            Refund(
                status=RefundStatus.succeeded,
                reason=RefundReason.dispute_prevention,
                amount=dispute.amount,
                currency=dispute.currency,
                failure_reason=None,
                payment=payment,
                order=order,
                subscription=None,
                customer=order.customer,
                organization=order.organization,
                dispute=dispute,
                processor=dispute.payment_processor,
                processor_id=dispute.payment_processor_id,
                processor_receipt_number=None,
                processor_reason="other",
                revoke_benefits=True,
            ),
            flush=True,
        )

        await self._on_created(session, refund)

        return refund

    async def _on_created(self, session: AsyncSession, refund: Refund) -> None:
        organization = refund.organization
        assert organization is not None

        await webhook_service.send(
            session, organization, WebhookEventType.refund_created, refund
        )

        if refund.succeeded:
            await self._on_succeeded(session, refund)
        if refund.processor == PaymentProcessor.stripe or refund.succeeded:
            await self._revoke_benefits(session, refund)

    async def _revoke_benefits(self, session: AsyncSession, refund: Refund) -> None:
        order = refund.order
        customer = refund.customer
        assert order is not None
        assert customer is not None
        if refund.revoke_benefits and order.seats is not None:
            await customer_seat_service.revoke_all_seats_for_order(session, order)
        elif refund.revoke_benefits and order.product is not None:
            await benefit_grant_service.enqueue_benefits_grants(
                session,
                task="revoke",
                customer=customer,
                product=order.product,
                order=order,
            )

    async def _on_succeeded(
        self,
        session: AsyncSession,
        refund: Refund,
    ) -> None:
        if refund.reason == RefundReason.dispute_prevention:
            enqueue_job("refund.send_chargeback_prevention_notice", refund.id)

        order = refund.order
        if order is not None:
            await order_service.update_refunds(
                session,
                order,
                refunded_amount=refund.amount,
            )

            await event_service.create_event(
                session,
                build_system_event(
                    SystemEvent.order_refunded,
                    customer=order.customer,
                    organization=order.organization,
                    metadata=OrderRefundedMetadata(
                        order_id=str(order.id),
                        refunded_amount=order.refunded_amount,
                        currency=order.currency,
                    ),
                ),
            )

            # Send order.refunded
            await webhook_service.send(
                session, order.organization, WebhookEventType.order_refunded, order
            )

            if order.receipt_number is not None:
                enqueue_job("receipt.render", order.id)

    async def _on_updated(self, session: AsyncSession, refund: Refund) -> None:
        if refund.organization is not None:
            await webhook_service.send(
                session, refund.organization, WebhookEventType.refund_updated, refund
            )

    async def _get_resources(
        self, session: AsyncSession, refund: stripe_lib.Refund
    ) -> tuple[Order, Payment]:
        if refund.charge is None:
            raise RefundUnknownPayment(refund.id, payment_type="charge")

        charge_id = get_expandable_id(refund.charge)

        payment_repository = PaymentRepository.from_session(session)
        order_repository = OrderRepository.from_session(session)
        payment = await payment_repository.get_by_processor_id(
            PaymentProcessor.stripe,
            charge_id,
            options=(
                joinedload(Payment.order).options(
                    *order_repository.get_eager_options()  # type: ignore
                ),
            ),
        )
        if payment is None:
            raise RefundUnknownPayment(charge_id, payment_type="charge")

        if payment.order is None:
            raise RefundUnknownPayment(payment.id, payment_type="order")

        return payment.order, payment


refund = RefundService()
