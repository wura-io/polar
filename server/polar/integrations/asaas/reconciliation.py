from datetime import datetime
from uuid import UUID

from dramatiq import Retry

from polar.checkout.repository import CheckoutRepository
from polar.checkout.service import checkout as checkout_service
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor
from polar.exceptions import PolarTaskError
from polar.models import Checkout, Order, Payment
from polar.models.checkout import CheckoutStatus
from polar.models.dispute import DisputeStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.refund import RefundStatus
from polar.order.repository import OrderRepository
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from polar.refund.service import refund as refund_service
from polar.worker import enqueue_job

from .card import CAPTURE_FAILURE_EVENTS, AsaasCards, AsaasPayment
from .challenge import record_challenge
from .service import asaas_connection as asaas_connection_service

CHARGEBACK_STATUSES = {
    "REQUESTED": DisputeStatus.needs_response,
    "IN_DISPUTE": DisputeStatus.under_review,
    "DISPUTE_LOST": DisputeStatus.under_review,
    "DONE": DisputeStatus.lost,
    "REVERSED": DisputeStatus.won,
}


def record_settlement(payment: Payment, charge: AsaasPayment) -> None:
    if (
        payment.processor_metadata.get("status") == "RECEIVED"
        and charge.status == "CONFIRMED"
    ):
        return
    metadata = {**payment.processor_metadata, "status": charge.status}
    if charge.netValue is not None:
        net = int(charge.netValue * 100)
        metadata.update(net_amount=net, fee_amount=payment.amount - net)
    payment.processor_metadata = metadata


async def lock_payment_order(session: AsyncSession, payment: Payment) -> Order:
    if payment.order_id is None:
        raise Retry()
    orders = OrderRepository.from_session(session)
    order = await orders.get_by_id(
        payment.order_id, options=orders.get_eager_options(), for_update=True
    )
    if (
        order is None
        or order.checkout_id != payment.checkout_id
        or order.organization_id != payment.organization_id
        or order.net_amount != payment.amount
        or order.currency != payment.currency
        or not order.paid
    ):
        raise PolarTaskError("Asaas order mismatch")
    return order


async def reconcile_adjustments(
    session: AsyncSession,
    payment: Payment,
    charge: AsaasPayment,
    *,
    event_type: str | None = None,
    occurred_at: datetime | None = None,
) -> None:
    if (
        event_type == "PAYMENT_CONFIRMED"
        and occurred_at
        and (payment.confirmed_at is None or occurred_at < payment.confirmed_at)
    ):
        payment.confirmed_at = occurred_at
    chargeback = charge.chargeback
    refunded = charge.refunded_amount
    if not charge.refunds and chargeback is None:
        if charge.status in {"REFUNDED", "CHARGEBACK_REQUESTED", "CHARGEBACK_DISPUTE"}:
            raise Retry()
        return
    order = await lock_payment_order(session, payment)
    pending = await RefundRepository.from_session(session).get_pending_request(payment)
    if pending is not None and pending.processor_reason == "submitted":
        matches = [
            item
            for item in charge.refunds or ()
            if item.description == pending.processor_id
        ]
        # Asaas can omit the description on a completed full card refund.
        if (
            not order.organization.live_payments
            and charge.status == "REFUNDED"
            and not charge.deleted
            and chargeback is None
            and charge.refunds
            and len(charge.refunds) == 1
            and not charge.refunds[0].description
            and refunded
            == payment.amount
            == pending.total_amount
            == order.refundable_amount
        ):
            matches = charge.refunds
        if not matches and refunded > order.refunded_amount:
            raise PolarTaskError("Unmatched Asaas refund while a request is pending")
        if matches:
            item = matches[0]
            if len(matches) != 1 or item.value * 100 != pending.total_amount:
                raise PolarTaskError("Inconsistent Asaas refund")
            if item.status == "DONE":
                if refunded < order.refunded_amount + pending.total_amount:
                    raise PolarTaskError("Asaas refund already accounted for")
                await refund_service.finish_request(
                    session, order, pending, RefundStatus.succeeded
                )
            elif item.status == "CANCELLED":
                await refund_service.finish_request(
                    session, order, pending, RefundStatus.canceled
                )
    if refunded:
        await refund_service.reconcile_external(session, order, payment, refunded)
        if occurred_at and event_type in {
            "PAYMENT_REFUNDED",
            "PAYMENT_PARTIALLY_REFUNDED",
        }:
            refunds = await RefundRepository.from_session(
                session
            ).get_succeeded_by_order(order.id)
            undated = [
                r
                for r in refunds
                if r.payment_id == payment.id and r.effective_at is None
            ]
            if (
                len(undated) == 1
                and (event_type == "PAYMENT_REFUNDED") == (refunded == payment.amount)
                and sum(r.total_amount for r in refunds) == refunded
                and sum(item.status == "DONE" for item in charge.refunds or ())
                == len(refunds)
            ):
                undated[0].effective_at = occurred_at
    if chargeback is not None:
        status = CHARGEBACK_STATUSES.get(chargeback.status)
        total = int(chargeback.value * 100)
        if chargeback.payment != charge.id or total > payment.amount or status is None:
            raise PolarTaskError("Invalid Asaas chargeback")
        await dispute_service.reconcile_external(
            session,
            order,
            payment,
            processor_id=chargeback.id,
            effective_at=occurred_at
            if (event_type == "PAYMENT_REFUNDED" and status == DisputeStatus.lost)
            or (
                event_type in {"PAYMENT_CONFIRMED", "PAYMENT_RECEIVED"}
                and status == DisputeStatus.won
            )
            else None,
            status=status,
            total=total,
            reason=chargeback.reason,
        )


async def verified_charge(
    cards: AsaasCards,
    checkout: Checkout,
    payment_id: str | None,
    customer_id: str | None = None,
) -> AsaasPayment:
    metadata = checkout.payment_processor_metadata
    expected_id = metadata.get("asaas_payment_id")
    expected_customer = metadata.get("asaas_customer_id", customer_id)
    if expected_customer is None:
        # Sessions created before the webhook rollout did not pin a customer ID.
        assert checkout.customer_id is not None
        expected_customer = await cards.customer(checkout.customer_id, create=False)
    charge = await cards.find_payment(checkout.id, payment_id=expected_id)
    if charge is None:
        raise Retry()
    charge.verify(
        checkout.id, expected_customer, checkout.total_amount, allow_deleted=True
    )
    if (expected_id and charge.id != expected_id) or (
        payment_id and charge.id != payment_id
    ):
        raise PolarTaskError("Unexpected Asaas payment")
    return charge


def check_adjustment_visibility(charge: AsaasPayment, event_type: str | None) -> None:
    # Notifications can precede visibility of the adjustment in the read API.
    if (
        event_type == "PAYMENT_REFUNDED"
        and charge.refunded_amount < charge.value * 100
        and charge.chargeback is None
    ):
        raise Retry()
    if event_type == "PAYMENT_PARTIALLY_REFUNDED" and not charge.refunded_amount:
        raise Retry()
    if (
        event_type
        in {
            "PAYMENT_CHARGEBACK_REQUESTED",
            "PAYMENT_CHARGEBACK_DISPUTE",
            "PAYMENT_AWAITING_CHARGEBACK_REVERSAL",
        }
        and charge.chargeback is None
    ):
        raise Retry()


async def reconcile_card(
    session: AsyncSession,
    checkout_id: UUID,
    *,
    payment_id: str | None,
    customer_id: str | None = None,
    connection_id: UUID | None = None,
    event_type: str | None = None,
    occurred_at: datetime | None = None,
) -> None:
    repository = CheckoutRepository.from_session(session)
    checkout = await repository.get_by_id(
        checkout_id, options=repository.get_eager_options(), for_update=True
    )
    if checkout is None or (
        connection_id is not None and checkout.asaas_connection_id != connection_id
    ):
        return
    settled = checkout.status == CheckoutStatus.succeeded
    if checkout.status != CheckoutStatus.confirmed and not (settled and connection_id):
        return
    if (
        not checkout.has_asaas_card_payment
        or checkout.customer_id is None
        or checkout.asaas_connection_id is None
    ):
        return

    metadata = checkout.payment_processor_metadata
    expected_id = metadata.get("asaas_payment_id")
    if expected_id and payment_id and expected_id != payment_id:
        return
    key = await asaas_connection_service.get_checkout_key(
        session, checkout, reconcile=True
    )
    cards = AsaasCards(checkout.organization_id, key)
    async with cards.client:
        charge = await verified_charge(cards, checkout, payment_id, customer_id)

    check_adjustment_visibility(charge, event_type)
    payments = PaymentRepository.from_session(session)
    if settled:
        payment = await payments.get_asaas_payment(
            checkout.asaas_connection_id, charge.id, checkout_id=checkout.id
        )
        if (
            payment is None
            or payment.checkout_id != checkout.id
            or payment.organization_id != checkout.organization_id
            or payment.amount != checkout.total_amount
            or payment.currency != checkout.currency
            or not payment.is_succeeded
        ):
            raise PolarTaskError("Asaas payment does not belong to this checkout")
        if not charge.deleted and charge.status in {"CONFIRMED", "RECEIVED"}:
            record_settlement(payment, charge)
        await reconcile_adjustments(
            session, payment, charge, event_type=event_type, occurred_at=occurred_at
        )
        return

    if (
        charge.deleted
        or (
            event_type in CAPTURE_FAILURE_EVENTS
            and charge.status in {"PENDING", "OVERDUE", "AUTHORIZED"}
        )
        or charge.refunded_amount == checkout.total_amount
        or charge.status
        in {
            "CANCELED",
            "CANCELLED",
            "REPROVED_BY_RISK_ANALYSIS",
            "REFUNDED",
        }
    ):
        # A persisted charge owns this reference, so a retry needs a new checkout.
        if event_type in CAPTURE_FAILURE_EVENTS:
            checkout.payment_processor_metadata = {
                **metadata,
                "payment_error": "authentication_failed"
                if event_type == "PAYMENT_CREDIT_CARD_THREE_D_SECURE_CHALLENGE_FAILED"
                else "card_declined",
            }
        await checkout_service.handle_failure(session, checkout, reopen=False)
        return
    if charge.threeDSecureChallengeUrl is not None:
        if await record_challenge(checkout, charge):
            # Commit the action before polling again; raising Retry rolls it back.
            enqueue_job(
                "checkout.verify_asaas_card",
                checkout.id,
                charge.customer,
                charge.id,
                delay=5000,
            )
            return
        raise Retry()
    if charge.status in {"PENDING", "AWAITING_RISK_ANALYSIS", "AUTHORIZED"}:
        if connection_id is None or event_type in {
            "PAYMENT_CONFIRMED",
            "PAYMENT_RECEIVED",
        }:
            raise Retry()
        return
    if charge.chargeback is not None and charge.chargeback.status != "REVERSED":
        raise PolarTaskError("Asaas charge disputed before fulfillment")
    if charge.status not in {"CONFIRMED", "RECEIVED"} or charge.creditCard is None:
        raise PolarTaskError("Asaas card payment not confirmed")
    if checkout.asaas_live and (
        charge.creditCard.creditCardNumber != metadata.get("asaas_last4")
        or charge.creditCard.creditCardBrand.lower() != metadata.get("asaas_brand")
    ):
        raise PolarTaskError("Asaas checkout card mismatch")

    if not expected_id or "asaas_challenge" in metadata:
        checkout.payment_processor_metadata = {
            **{
                k: v
                for k, v in metadata.items()
                if k not in {"asaas_challenge", "intent_next_action_type"}
            },
            "asaas_payment_id": charge.id,
        }
    payment = await payments.create(
        Payment(
            processor=PaymentProcessor.asaas,
            processor_id=Payment.asaas_key(checkout.asaas_connection_id, charge.id),
            confirmed_at=occurred_at if event_type == "PAYMENT_CONFIRMED" else None,
            status=PaymentStatus.succeeded,
            trigger=PaymentTrigger.purchase,
            amount=checkout.total_amount,
            currency=checkout.currency,
            customer_email=checkout.customer_email,
            method="card",
            method_metadata={
                "brand": charge.creditCard.creditCardBrand.lower(),
                "last4": charge.creditCard.creditCardNumber,
            },
            checkout=checkout,
            organization=checkout.organization,
        ),
        flush=True,
    )
    record_settlement(payment, charge)
    await checkout_service.handle_success(session, checkout, payment=payment)
    await reconcile_adjustments(
        session, payment, charge, event_type=event_type, occurred_at=occurred_at
    )
