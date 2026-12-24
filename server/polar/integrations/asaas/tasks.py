from typing import Annotated
from uuid import UUID

from dramatiq import Retry
from sqlalchemy.orm import joinedload

from polar.checkout.repository import CheckoutRepository
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, PolarTaskError
from polar.external_event.service import ExternalEventAlreadyHandled
from polar.external_event.service import external_event as external_event_service
from polar.models import Refund
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.refund import RefundStatus
from polar.observability.task_logging import LoggableField
from polar.payment.repository import PaymentRepository
from polar.refund.repository import RefundRepository
from polar.refund.service import refund as refund_service
from polar.worker import (
    RedisMiddleware,
    SQLAlchemyMiddleware,
    TaskPriority,
    actor,
    enqueue_job,
)

from .card import AsaasSandboxCards
from .reconciliation import (
    lock_payment_order,
    reconcile_adjustments,
    reconcile_card,
    verified_charge,
)
from .renewal import process_renewal
from .service import asaas_connection as asaas_connection_service


@actor(actor_name="asaas.renewal", priority=TaskPriority.MEDIUM, time_limit=120_000)
async def renewal(payment_id: Annotated[UUID, LoggableField]) -> None:
    await process_renewal(
        SQLAlchemyMiddleware.get(), RedisMiddleware.get(), UUID(str(payment_id))
    )


@actor(actor_name="asaas.webhook.payment", priority=TaskPriority.MEDIUM)
async def payment_webhook(event_id: Annotated[UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    try:
        async with external_event_service.handle(
            session, ExternalEventSource.asaas, event_id
        ) as event:
            reference = UUID(event.data["checkout_id"])
            attempt = await PaymentRepository.from_session(session).get_by_id(reference)
            if (
                attempt is not None
                and attempt.processor == PaymentProcessor.asaas
                and attempt.checkout_id is None
            ):
                await process_renewal(
                    session,
                    RedisMiddleware.get(),
                    reference,
                    connection_id=UUID(event.data["connection_id"]),
                    provider_id=event.data["payment_id"],
                )
                return
            await reconcile_card(
                session,
                reference,
                connection_id=UUID(event.data["connection_id"]),
                payment_id=event.data["payment_id"],
                event_type=event.data.get("event"),
            )
    except ExternalEventAlreadyHandled:
        return


@actor(actor_name="asaas.refund", priority=TaskPriority.MEDIUM)
async def process_refund(refund_id: Annotated[UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    refunds = RefundRepository.from_session(session)
    request = await refunds.get_by_id(refund_id, options=(joinedload(Refund.payment),))
    if (
        request is None
        or request.processor != PaymentProcessor.asaas
        or request.status != RefundStatus.pending
    ):
        return

    payment = request.payment
    if payment.checkout_id is None or payment.processor != PaymentProcessor.asaas:
        raise PolarTaskError("Invalid Asaas refund payment")
    checkouts = CheckoutRepository.from_session(session)
    checkout = await checkouts.get_by_id(
        payment.checkout_id, options=checkouts.get_eager_options(), for_update=True
    )
    if (
        checkout is None
        or checkout.payment_processor != PaymentProcessor.asaas
        or checkout.status != CheckoutStatus.succeeded
        or not checkout.supports_asaas_card
        or checkout.organization_id != payment.organization_id
        or checkout.total_amount != payment.amount
        or checkout.currency != payment.currency
        or checkout.customer_id is None
        or not payment.is_succeeded
    ):
        raise PolarTaskError("Invalid Asaas refund checkout")
    order = await lock_payment_order(session, payment)
    pending = await refunds.get_pending_asaas(payment.id)
    if pending is None or pending.id != request.id:
        return
    if (
        pending.order_id != order.id
        or pending.organization_id != order.organization_id
        or pending.currency != order.currency
        or pending.customer_id != order.customer_id
        or checkout.customer_id != order.customer_id
    ):
        raise PolarTaskError("Invalid Asaas refund order")

    submitted = pending.processor_reason == "submitted"
    try:
        key = await asaas_connection_service.get_checkout_key(
            session, checkout, reconcile=submitted
        )
    except BadRequest:
        if submitted:
            raise
        await refund_service.finish_asaas_request(
            session, order, pending, RefundStatus.failed
        )
        return

    cards = AsaasSandboxCards(order.organization_id, key)
    async with cards.client:
        charge = await verified_charge(cards, checkout, payment.processor_id)
        if submitted:
            await reconcile_adjustments(session, payment, charge)
            if pending.status == RefundStatus.pending:
                raise Retry()
            return

        if (
            charge.deleted
            or charge.status not in {"CONFIRMED", "RECEIVED"}
            or (
                charge.chargeback is not None and charge.chargeback.status != "REVERSED"
            )
            or order.refunds_blocked
            or not order.organization.can_refund
            or pending.total_amount != payment.amount
            or not 0 < pending.total_amount <= order.remaining_balance
            or pending.amount > order.refundable_amount
            or pending.tax_amount > order.refundable_tax_amount
            or charge.refunded_amount
            != order.refunded_amount + order.refunded_tax_amount
            or any(
                item.status not in {"DONE", "CANCELLED"}
                or item.description == pending.processor_id
                for item in charge.refunds or ()
            )
        ):
            await refund_service.finish_asaas_request(
                session, order, pending, RefundStatus.failed
            )
            return

        # The claim must survive a timeout or rollback after the provider receives the POST.
        async with SQLAlchemyMiddleware.transaction() as claim_session:
            claimed = await RefundRepository.from_session(
                claim_session
            ).claim_asaas_request(refund_id)
        if not claimed:
            raise Retry()
        accepted = await cards.request_refund(
            charge, pending.total_amount, pending.processor_id
        )
        if accepted is False:
            await refund_service.finish_asaas_request(
                session, order, pending, RefundStatus.failed
            )
            return
        enqueue_job("asaas.refund", refund_id, delay=5000)
