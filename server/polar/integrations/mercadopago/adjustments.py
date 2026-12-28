from uuid import UUID

from dramatiq import Retry

from polar.dispute.repository import DisputeRepository
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, PolarTaskError
from polar.kit.utils import utc_now
from polar.models import MercadoPagoCharge, Order, Payment, Refund
from polar.models.dispute import DisputeStatus
from polar.models.refund import RefundStatus
from polar.order.repository import OrderRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from polar.refund.service import refund as refund_service
from polar.worker import SQLAlchemyMiddleware, enqueue_job

from .client import MercadoPagoClient, MercadoPagoError
from .repository import ChargeRepository
from .schemas import Attempt
from .schemas import Order as RemoteOrder
from .service import can_dispatch


async def reconcile_adjustments(
    session: AsyncSession,
    charge: MercadoPagoCharge,
    client: MercadoPagoClient,
    attempt: Attempt,
    refund_id: UUID | None,
) -> None:
    payment = charge.payment
    if not payment.order_id or not charge.remote_order_id:
        raise Retry()
    order = await OrderRepository.from_session(session).lock_for_refund(
        payment.order_id
    )
    if (
        not order.paid
        or order.organization_id != payment.organization_id
        or order.checkout_id != payment.checkout_id
        or order.currency != payment.currency
        or order.net_amount != payment.amount
        or not await ChargeRepository.from_session(session).for_refund(order, payment)
    ):
        raise PolarTaskError("Mercado Pago adjustment does not match the order")

    # Another worker may have finished this refund while we waited on the charge.
    pending = await RefundRepository.from_session(session).get_pending_request(payment)
    if refund_id is not None and (pending is None or pending.id != refund_id):
        return
    remote = await client.reconcile(attempt, order_id=charge.remote_order_id)
    transaction = remote.transactions.payments[0]
    if payment.processor_id != f"mercadopago:{charge.connection_id}:{transaction.id}":
        raise PolarTaskError("Mercado Pago adjustment does not match the payment")

    before = order.refunded_amount
    await reconcile_refunds(session, order, payment, remote, pending)
    await reconcile_chargebacks(session, order, payment, client, remote)
    if not pending or pending.id != refund_id or pending.status != RefundStatus.pending:
        return
    if pending.processor_reason == "submitted":
        raise Retry()
    disputes = await DisputeRepository.from_session(session).get_all_by_order(order.id)
    if (
        not can_dispatch(charge.connection)
        or before != order.refunded_amount
        or not order.organization.can_refund
        or order.refunds_blocked
        or pending.order_id != order.id
        or pending.organization_id != order.organization_id
        or pending.customer_id != order.customer_id
        or pending.subscription_id != order.subscription_id
        or pending.currency != order.currency
        or not 0 < pending.amount <= order.refundable_amount
        or any(d.status != DisputeStatus.won for d in disputes)
        or remote.status != "processed"
        or remote.status_detail not in {"accredited", "partially_refunded"}
        or transaction.status != "processed"
        or transaction.paid_amount != attempt.total
        or any(
            r.status not in {"processed", "failed", "canceled"}
            for r in remote.transactions.refunds
        )
    ):
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
        return

    # Keep the claim even if the worker stops after Mercado Pago receives the POST.
    async with SQLAlchemyMiddleware.transaction() as independent:
        claimed = await RefundRepository.from_session(independent).claim_request(
            pending.id, PaymentProcessor.mercadopago
        )
    if not claimed:
        raise Retry()
    try:
        result = await client.refund(remote, pending.id, pending.amount)
    except BadRequest:
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
        return
    except MercadoPagoError:
        enqueue_job("mercadopago.refund", pending.id, delay=5000)
        return
    pending.processor_id = f"mercadopago:{payment.id}:{result.id}"
    pending.processor_reason = "submitted"
    if result.status == "processed":
        pending.effective_at = utc_now()
        await refund_service.finish_request(
            session, order, pending, RefundStatus.succeeded
        )
    elif result.status in {"failed", "canceled"}:
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
    else:
        enqueue_job("mercadopago.refund", pending.id, delay=5000)


async def reconcile_chargebacks(
    session: AsyncSession,
    order: Order,
    payment: Payment,
    client: MercadoPagoClient,
    remote: RemoteOrder,
) -> None:
    entries = remote.transactions.chargebacks
    transaction = remote.transactions.payments[0]
    if not entries and "charged_back" in (remote.status, transaction.status):
        raise Retry()
    if len({entry.case_id for entry in entries}) != len(entries):
        raise PolarTaskError("Duplicate Mercado Pago chargeback case")
    for entry in entries:
        # Orders links the PAY transaction to the numeric case. The case API's
        # legacy payment numbers are not Orders transaction IDs.
        if entry.transaction_id != transaction.id:
            raise PolarTaskError("Mercado Pago chargeback payment mismatch")
        case = await client.read_chargeback(entry)
        total = int(case.amount * 100)
        if total > payment.amount:
            raise PolarTaskError("Mercado Pago chargeback exceeds payment")
        if case.coverage_applied is not None:
            status = DisputeStatus.won if case.coverage_applied else DisputeStatus.lost
        elif case.documentation_status == "pending":
            status = DisputeStatus.needs_response
        else:
            status = DisputeStatus.under_review
        await dispute_service.reconcile_external(
            session,
            order,
            payment,
            processor_id=case.id,
            status=status,
            total=total,
            reason=case.reason,
            effective_at=case.date_last_updated,
            evidence_due_by=case.date_documentation_deadline
            if status == DisputeStatus.needs_response
            else None,
        )


async def reconcile_refunds(
    session: AsyncSession,
    order: Order,
    payment: Payment,
    remote: RemoteOrder,
    pending: Refund | None,
) -> None:
    transaction = remote.transactions.payments[0]
    refunds = remote.transactions.refunds
    if not refunds and not transaction.refunded_amount and not order.refunded_amount:
        if remote.status == "refunded" or remote.status_detail == "partially_refunded":
            raise Retry()
        return
    total = sum(int(r.amount * 100) for r in refunds if r.status == "processed")
    if (
        any(r.transaction_id != transaction.id for r in refunds)
        or len({r.id for r in refunds}) != len(refunds)
        or total > payment.amount
        or total < order.refunded_amount
        or (remote.status == "refunded" and total != payment.amount)
        or (
            transaction.refunded_amount is not None
            and transaction.refunded_amount * 100 != total
        )
    ):
        raise PolarTaskError("Inconsistent Mercado Pago refund history")
    repo = RefundRepository.from_session(session)
    known = {
        r.processor_id: r.amount for r in await repo.get_succeeded_by_order(order.id)
    }
    if not known.keys() <= {f"mercadopago:{payment.id}:{item.id}" for item in refunds}:
        raise PolarTaskError("Mercado Pago omitted a completed refund")
    # The claim is committed only after all earlier refunds have been recorded.
    # Orders doesn't echo the idempotency key in its refund history.
    if (
        pending
        and pending.processor_reason == "submitted"
        and pending.processor_id == f"Polar {pending.id}"
    ):
        candidates = [
            r
            for r in refunds
            if f"mercadopago:{payment.id}:{r.id}" not in known
            and r.amount * 100 == pending.amount
            and r.status == "processed"
        ]
        if len(candidates) > 1:
            raise PolarTaskError(
                "Ambiguous Mercado Pago refund. Review the seller's order."
            )
        if candidates:
            pending.processor_id = f"mercadopago:{payment.id}:{candidates[0].id}"
    for item in refunds:
        processor_id = f"mercadopago:{payment.id}:{item.id}"
        amount = int(item.amount * 100)
        effective_at = remote.last_updated_date or utc_now()
        if processor_id in known:
            if known[processor_id] != amount or item.status != "processed":
                raise PolarTaskError("Mercado Pago changed a completed refund")
            continue
        if pending and pending.processor_id == processor_id:
            if pending.amount != amount:
                raise PolarTaskError("Mercado Pago refund amount mismatch")
            if item.status == "processed":
                pending.effective_at = effective_at
                await refund_service.finish_request(
                    session, order, pending, RefundStatus.succeeded
                )
            elif item.status in {"canceled", "failed"}:
                await refund_service.finish_request(
                    session, order, pending, RefundStatus.failed
                )
        elif item.status == "processed":
            await refund_service.reconcile_external(
                session,
                order,
                payment,
                order.refunded_amount + amount,
                processor_id=processor_id,
                effective_at=effective_at,
            )
    if order.refunded_amount != total:
        raise PolarTaskError("Mercado Pago refund total mismatch")
