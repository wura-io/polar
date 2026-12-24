from typing import Literal
from uuid import UUID, uuid4

from dramatiq import Retry
from sqlalchemy.orm import joinedload

from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import NotPermitted, PolarTaskError
from polar.kit.utils import utc_now
from polar.models import Order, Payment, Subscription
from polar.models.checkout import CheckoutStatus
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.order.repository import OrderRepository
from polar.order.service import ManualRetryLimitExceeded, PaymentAlreadyInProgress
from polar.order.service import order as order_service
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.redis import Redis
from polar.worker import SQLAlchemyMiddleware, enqueue_job

from .card import AsaasCardDeclined, AsaasSandboxCards
from .reconciliation import reconcile_adjustments, record_settlement
from .service import asaas_connection as asaas_connection_service
from .subscription_card import subscription_card as subscription_card_service

RENEWAL_REASONS = {
    OrderBillingReasonInternal.subscription_cycle,
    OrderBillingReasonInternal.subscription_cycle_after_trial,
}


async def request_renewal(
    session: AsyncSession,
    redis: Redis,
    order: Order,
    *,
    buyer_ip: str | None,
    replacement: Literal["visa", "mastercard"] | None = None,
) -> Payment:
    if (
        not buyer_ip
        or order.status != OrderStatus.pending
        or order.billing_reason not in RENEWAL_REASONS
        or order.subscription_id is None
        or order.subscription is None
        or not order.organization.can_renew_subscriptions
        or order.currency != "brl"
        or order.due_amount <= 0
        or order.due_amount != order.total_amount
        or order.invoice_number is None
    ):
        raise NotPermitted(
            "Asaas renewal requires a payable order and a present buyer."
        )

    payments = PaymentRepository.from_session(session)
    async with order_service.acquire_payment_lock(session, order):
        await session.refresh(order, attribute_names=["status"])
        await session.refresh(
            order.subscription,
            attribute_names=["payment_method_id", "status", "ended_at", "past_due_at"],
            with_for_update=True,
        )
        deadline = order.subscription.past_due_deadline
        if deadline is not None and deadline <= utc_now():
            raise NotPermitted("The payment grace period has ended.")
        if (
            order.status != OrderStatus.pending
            or await payments.has_unresolved_or_paid_order(order.id)
        ):
            raise NotPermitted("Order already has a payment in progress.")
        if (
            await payments.count_customer_retry_payments_for_order(order.id)
            >= settings.CUSTOMER_RETRY_MAX_ATTEMPTS
        ):
            raise ManualRetryLimitExceeded(order)
        token = await subscription_card_service.get_for_subscription(
            session,
            order.subscription_id,
            organization_id=order.organization_id,
            customer_id=order.customer_id,
        )
        if replacement is not None:
            if await payments.has_pending_asaas_subscription_payment(
                order.subscription_id
            ):
                raise PaymentAlreadyInProgress(order)
            await subscription_card_service.replace(
                token,
                organization_id=order.organization_id,
                customer_id=order.customer_id,
                test_card=replacement,
                buyer_ip=buyer_ip,
            )
        order.payment_processor_metadata = {
            "processor": "asaas",
            "intent_status": "processing",
        }
        reference = uuid4()
        attempt = await payments.create(
            Payment(
                id=reference,
                processor=PaymentProcessor.asaas,
                processor_id=f"asaas:requested:{reference}",
                processor_metadata={"payment_method_id": str(token.id)},
                status=PaymentStatus.pending,
                trigger=PaymentTrigger.retry_customer,
                order=order,
                organization=order.organization,
                amount=order.due_amount,
                currency=order.currency,
                method="card",
                method_metadata=token.payment_method.method_metadata,
            ),
            flush=True,
        )
        # Never put the device IP in the task payload or payment metadata.
        await redis.set(f"asaas:buyer:{reference}", buyer_ip, ex=120)
        enqueue_job("asaas.renewal", reference)
        return attempt


async def process_renewal(
    session: AsyncSession,
    redis: Redis,
    reference: UUID,
    *,
    connection_id: UUID | None = None,
    provider_id: str | None = None,
) -> None:
    payments = PaymentRepository.from_session(session)
    attempt = await payments.get_by_id(reference)
    if (
        attempt is None
        or attempt.processor != PaymentProcessor.asaas
        or attempt.checkout_id is not None
        or attempt.order_id is None
    ):
        return
    orders = OrderRepository.from_session(session)
    order = await orders.get_by_id(
        attempt.order_id,
        options=(
            *orders.get_eager_options(),
            joinedload(Order.subscription).joinedload(Subscription.checkout),
        ),
        for_update=True,
    )
    await session.refresh(attempt)
    if (
        order is None
        or order.billing_reason not in RENEWAL_REASONS
        or order.subscription is None
        or order.subscription.checkout is None
        or order.organization_id != attempt.organization_id
        or order.subscription.organization_id != order.organization_id
        or order.subscription.customer_id != order.customer_id
        or order.total_amount != attempt.amount
        or attempt.currency != order.currency
        or order.currency != "brl"
    ):
        raise PolarTaskError("Invalid Asaas renewal order")
    checkout = order.subscription.checkout
    customer_id = checkout.payment_processor_metadata.get("asaas_customer_id")
    if (
        not customer_id
        or checkout.payment_processor != PaymentProcessor.asaas
        or checkout.status != CheckoutStatus.succeeded
        or checkout.customer_id != order.customer_id
        or checkout.organization_id != order.organization_id
        or (connection_id is not None and checkout.asaas_connection_id != connection_id)
        or attempt.is_failed
        or (attempt.is_succeeded and provider_id != attempt.processor_id)
    ):
        return

    requested = attempt.processor_id == f"asaas:requested:{attempt.id}"
    if requested and connection_id is not None:
        return
    if not attempt.is_succeeded and (
        order.status != OrderStatus.pending
        or order.payment_lock_acquired_at is None
        or order.due_amount != attempt.amount
    ):
        raise PolarTaskError("Asaas renewal no longer matches the locked order")

    if requested:
        raw_ip = await redis.get(f"asaas:buyer:{reference}")
        buyer_ip = raw_ip.decode("ascii") if isinstance(raw_ip, bytes) else raw_ip
        if (
            not buyer_ip
            or not order.organization.can_renew_subscriptions
            or not order.subscription.billable
            or order.subscription.ended_at is not None
            or str(order.subscription.payment_method_id)
            != attempt.processor_metadata["payment_method_id"]
        ):
            attempt.status = PaymentStatus.failed
            order.payment_processor_metadata = {
                "processor": "asaas",
                "intent_status": "requires_payment_method",
            }
            await order_service.handle_payment_failure(
                session, order, skip_dunning=True
            )
            return
        token = await subscription_card_service.get_for_subscription(
            session,
            order.subscription.id,
            organization_id=order.organization_id,
            customer_id=order.customer_id,
        )
    key = await asaas_connection_service.get_checkout_key(
        session, checkout, reconcile=not requested
    )
    cards = AsaasSandboxCards(order.organization_id, key)
    async with cards.client:
        if requested:
            assert buyer_ip
            if await cards.customer(order.customer_id, create=False) != customer_id:
                raise PolarTaskError("Asaas renewal customer mismatch")
            secret = await token.get_token()
            # Commit the claim independently: rollback after POST must never allow another debit.
            async with SQLAlchemyMiddleware.transaction() as claim:
                if not await PaymentRepository.from_session(claim).claim_asaas_renewal(
                    attempt.id
                ):
                    raise Retry()
            try:
                accepted = await cards.charge_token(
                    reference=attempt.id,
                    customer_id=customer_id,
                    amount=attempt.amount,
                    token=secret,
                    ip_address=buyer_ip,
                )
            except AsaasCardDeclined:
                attempt.status = PaymentStatus.failed
                order.payment_processor_metadata = {
                    "processor": "asaas",
                    "intent_status": "requires_payment_method",
                }
                attempt.decline_reason = "asaas_card_declined"
                await session.flush()
                await order_service.handle_payment_failure(
                    session,
                    order,
                    skip_dunning=order.next_payment_attempt_at is not None,
                )
                return
            if accepted is not None:
                attempt.processor_id = accepted.id
            enqueue_job("asaas.renewal", attempt.id, delay=5000)
            return

        if attempt.processor_id != f"asaas:submitted:{attempt.id}":
            if provider_id is not None and provider_id != attempt.processor_id:
                raise PolarTaskError("Asaas renewal payment mismatch")
            provider_id = attempt.processor_id
        charge = await cards.find_payment(attempt.id, payment_id=provider_id)
    if charge is None:
        raise Retry()
    charge.verify(attempt.id, customer_id, attempt.amount)
    if provider_id is not None and charge.id != provider_id:
        raise PolarTaskError("Asaas renewal payment mismatch")
    if attempt.is_succeeded:
        record_settlement(attempt, charge)
        await reconcile_adjustments(session, attempt, charge)
        return
    if charge.status in {"REPROVED_BY_RISK_ANALYSIS", "CANCELED", "CANCELLED"}:
        attempt.processor_id = charge.id
        attempt.status = PaymentStatus.failed
        order.payment_processor_metadata = {
            "processor": "asaas",
            "intent_status": "requires_payment_method",
        }
        attempt.decline_reason = "asaas_card_rejected"
        await session.flush()
        await order_service.handle_payment_failure(
            session,
            order,
            skip_dunning=order.next_payment_attempt_at is not None,
        )
        return
    if charge.status not in {"CONFIRMED", "RECEIVED"}:
        raise Retry()
    if (
        charge.refunded_amount
        or charge.chargeback is not None
        or charge.creditCard is None
        or charge.creditCard.creditCardNumber != attempt.method_metadata["last4"]
        or charge.creditCard.creditCardBrand.lower() != attempt.method_metadata["brand"]
    ):
        raise PolarTaskError("Unverified Asaas renewal card or settlement")
    attempt.processor_id = charge.id
    attempt.status = PaymentStatus.succeeded
    order.payment_processor_metadata = {
        "processor": "asaas",
        "intent_status": "succeeded",
    }
    record_settlement(attempt, charge)
    await session.flush()
    await order_service.handle_payment(session, order, attempt)
