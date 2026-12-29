from datetime import datetime
from typing import Literal
from uuid import UUID

from dramatiq import Retry
from sqlalchemy.orm import joinedload

from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import NotPermitted, PolarTaskError
from polar.kit.encryption import EncryptedString
from polar.kit.utils import utc_now
from polar.models import Checkout, Order, Organization, Payment, Subscription
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.checkout import CheckoutStatus
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.order.repository import OrderRepository
from polar.order.service import ManualRetryLimitExceeded, PaymentAlreadyInProgress
from polar.order.service import order as order_service
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.redis import Redis
from polar.subscription.repository import (
    SubscriptionRepository,
    SubscriptionUpdateRepository,
)
from polar.subscription.service import SubscriptionUpdateContext
from polar.subscription.service import subscription as subscription_service
from polar.worker import SQLAlchemyMiddleware, enqueue_job

from .capture import AsaasCardInput, AsaasDevice
from .card import (
    CAPTURE_FAILURE_EVENTS,
    AsaasAccessDenied,
    AsaasCardDeclined,
    AsaasCards,
    AsaasPayment,
    valid_buyer_ip,
)
from .challenge import record_renewal_challenge
from .reconciliation import (
    check_adjustment_visibility,
    reconcile_adjustments,
    record_settlement,
)
from .service import SUBSCRIPTION_INVOICE_REASONS
from .service import asaas_connection as asaas_connection_service
from .subscription_card import subscription_card as subscription_card_service


async def verified_subscription_charge(
    cards: AsaasCards,
    attempt: Payment,
    customer_id: str,
    provider_id: str | None,
) -> AsaasPayment:
    original = attempt.processor_metadata.get("charge_reference")
    reference = UUID(original) if original else attempt.id
    charge = await cards.find_payment(reference, payment_id=provider_id)
    if charge is None:
        raise Retry()
    charge.verify(reference, customer_id, attempt.amount)
    if provider_id is not None and charge.id != provider_id:
        raise PolarTaskError("Asaas renewal payment mismatch")
    return charge


async def request_renewal(
    session: AsyncSession,
    redis: Redis,
    order: Order,
    *,
    buyer_ip: str | None,
    replacement: Literal["visa", "mastercard"] | None = None,
    card: AsaasCardInput | None = None,
    device: AsaasDevice | None = None,
) -> Payment:
    if (
        not buyer_ip
        or not valid_buyer_ip(buyer_ip)
        or order.status != OrderStatus.pending
        or order.billing_reason
        not in {
            OrderBillingReasonInternal.subscription_cycle,
            OrderBillingReasonInternal.subscription_cycle_after_trial,
        }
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
        live = token.connection.environment == AsaasEnvironment.production
        if (
            live != (device is not None)
            or (live and replacement)
            or (not live and card)
        ):
            raise NotPermitted("Card details do not match the Asaas environment.")
        new_card = card or replacement
        if new_card is not None:
            if await payments.has_pending_asaas_subscription_payment(
                order.subscription_id
            ):
                raise PaymentAlreadyInProgress(order)
            await subscription_card_service.replace(
                token,
                organization_id=order.organization_id,
                customer_id=order.customer_id,
                test_card=new_card,
                buyer_ip=buyer_ip,
            )
        previous = await payments.get_latest_for_order(order.id)
        if previous is not None:
            await session.refresh(
                previous, attribute_names=["status", "processor_metadata"]
            )
        attempt = await subscription_card_service.queue_renewal(
            session, order, token, PaymentTrigger.retry_customer
        )
        if (
            previous is not None
            and previous.processor == PaymentProcessor.asaas
            and previous.is_failed
            and previous.processor_metadata.get("pending_charge")
        ):
            attempt.processor_id = Payment.asaas_key(
                token.connection_id, previous.processor_metadata["pending_charge"]
            )
            attempt.processor_metadata = {
                **attempt.processor_metadata,
                "charge_reference": previous.processor_metadata["charge_reference"],
            }
        # Never put the device IP in the task payload or payment metadata.
        await redis.set(f"asaas:buyer:{attempt.id}", buyer_ip, ex=120)
        if device:
            encrypted = await EncryptedString.encrypt(
                device.model_dump_json(), context=_device_context(attempt)
            )
            await redis.set(
                f"asaas:device:{attempt.id}", encrypted.encrypted_value, ex=120
            )
        return attempt


def _device_context(attempt: Payment) -> dict[str, str]:
    return {"table": "payments", "column": "asaas_device", "id": str(attempt.id)}


async def _device(redis: Redis, attempt: Payment) -> AsaasDevice | None:
    value = await redis.get(f"asaas:device:{attempt.id}")
    if not value:
        return None
    encrypted = EncryptedString(
        value.decode() if isinstance(value, bytes) else value, _device_context(attempt)
    )
    return AsaasDevice.model_validate_json(await encrypted.decrypt())


async def _fail_renewal(
    session: AsyncSession,
    order: Order,
    attempt: Payment,
    reason: str,
    *,
    pending: AsaasPayment | None = None,
) -> None:
    attempt.status = PaymentStatus.failed
    attempt.decline_reason = reason
    order.payment_processor_metadata = {
        "processor": "asaas",
        "environment": order.payment_processor_metadata.get("environment", "sandbox"),
        "intent_status": "requires_payment_method",
    }
    if pending is not None:
        # A rejected capture can leave the invoice payable. Keep it for portal
        # recovery instead of opening a second charge for the same order.
        attempt.processor_id = f"asaas:failed:{attempt.id}"
        attempt.processor_metadata = {
            **attempt.processor_metadata,
            "pending_charge": pending.id,
            "charge_reference": str(pending.externalReference),
        }
    await session.flush()
    if order.billing_reason == OrderBillingReasonInternal.subscription_update:
        # A declined upgrade must not put the customer's paid plan into dunning.
        assert order.subscription is not None
        update = order.subscription.pending_update
        if (
            update is None
            or str(update.id) != attempt.processor_metadata["subscription_update_id"]
        ):
            raise PolarTaskError("Asaas plan change mismatch")
        await SubscriptionUpdateRepository.from_session(session).soft_delete(update)
        order.subscription.pending_update = None
        if order.subscription.scheduler_locked_at is not None:
            await SubscriptionRepository.from_session(session).release_scheduler_lock(
                order.subscription
            )
        await order_service.handle_payment_failure(session, order, skip_dunning=True)
        await order_service.void(session, order)
        return
    await order_service.handle_payment_failure(
        session,
        order,
        skip_dunning=order.next_payment_attempt_at is not None
        or (
            reason == "asaas_authorization_expired"
            and attempt.trigger == PaymentTrigger.retry_customer
        ),
    )


async def _dispatch_two_step(
    session: AsyncSession,
    order: Order,
    attempt: Payment,
    customer_id: str,
    charge: AsaasPayment | None,
    redis: Redis,
) -> None:
    subscription = order.subscription
    assert subscription is not None
    assert subscription.checkout is not None
    checkout = subscription.checkout
    if checkout.asaas_connection_id is None:
        raise PolarTaskError("Missing Asaas renewal connection")
    await session.refresh(
        subscription,
        attribute_names=[
            "status",
            "ended_at",
            "cancel_at_period_end",
            "payment_method_id",
            "checkout_id",
            "past_due_at",
        ],
        with_for_update=True,
    )
    authentication = None
    if attempt.trigger == PaymentTrigger.retry_customer:
        deadline = subscription.past_due_deadline
        raw_ip = await redis.get(f"asaas:buyer:{attempt.id}")
        ip = raw_ip.decode("ascii") if isinstance(raw_ip, bytes) else raw_ip
        if checkout.asaas_live and ip:
            device = await _device(redis, attempt)
            if device is not None:
                authentication = device.authentication(ip)
        authorized = (
            charge is not None
            and valid_buyer_ip(ip)
            and (not checkout.asaas_live or authentication is not None)
            and subscription.billable
            and (deadline is None or deadline > utc_now())
        )
    else:
        authorized = (
            checkout.asaas_auto_renewal
            and subscription.status == SubscriptionStatus.active
            and not subscription.cancel_at_period_end
        )
    if (
        not authorized
        or subscription.checkout_id != checkout.id
        or not order.organization.can_renew_subscriptions
        or subscription.ended_at is not None
        or str(subscription.payment_method_id)
        != attempt.processor_metadata["payment_method_id"]
    ):
        await _fail_renewal(
            session, order, attempt, "asaas_authorization_expired", pending=charge
        )
        return
    try:
        token = await subscription_card_service.get_for_subscription(
            session,
            subscription.id,
            organization_id=order.organization_id,
            customer_id=order.customer_id,
        )
    except NotPermitted:
        await _fail_renewal(
            session, order, attempt, "asaas_card_unavailable", pending=charge
        )
        return
    if (
        token.asaas_customer_id != customer_id
        or token.payment_method.method_metadata != attempt.method_metadata
    ):
        raise PolarTaskError("Asaas renewal card changed")
    key = await asaas_connection_service.get_checkout_key(session, checkout)
    cards = AsaasCards(order.organization_id, key)
    async with cards.client:
        if await cards.customer(order.customer_id, create=False) != customer_id:
            raise PolarTaskError("Asaas renewal customer mismatch")
        if charge is None:
            if await cards.find_payment(attempt.id) is not None:
                raise PolarTaskError("Unexpected Asaas payment before creation")
            async with SQLAlchemyMiddleware.transaction() as claim:
                if not await PaymentRepository.from_session(claim).claim_asaas_renewal(
                    attempt.id
                ):
                    raise Retry()
            try:
                created = await cards.create_pending(
                    attempt.id, customer_id, attempt.amount
                )
            except (AsaasCardDeclined, AsaasAccessDenied) as exc:
                await _fail_renewal(
                    session,
                    order,
                    attempt,
                    "asaas_access_denied"
                    if isinstance(exc, AsaasAccessDenied)
                    else "asaas_creation_rejected",
                )
                return
            if created is not None:
                attempt.processor_id = Payment.asaas_key(
                    checkout.asaas_connection_id, created.id
                )
                if cards.live and created.threeDSecureChallengeUrl is not None:
                    await record_renewal_challenge(redis, order, attempt, created)
        else:
            secret = await token.get_token()
            # A pending charge after a lost debit response is not a new authorization.
            async with SQLAlchemyMiddleware.transaction() as claim:
                if not await PaymentRepository.from_session(claim).claim_asaas_debit(
                    attempt.id, charge.id, checkout.asaas_connection_id
                ):
                    raise Retry()
            try:
                result = await cards.pay_pending(
                    charge, secret, authentication=authentication
                )
                if (
                    cards.live
                    and result is not None
                    and result.threeDSecureChallengeUrl is not None
                ):
                    await session.refresh(attempt)
                    await record_renewal_challenge(redis, order, attempt, result)
            except (AsaasCardDeclined, AsaasAccessDenied) as exc:
                await session.refresh(attempt)
                attempt.processor_metadata = {
                    **attempt.processor_metadata,
                    "debit_refused": True,
                    "access_denied": isinstance(exc, AsaasAccessDenied),
                }
    enqueue_job("asaas.renewal", attempt.id, delay=5000)


async def process_renewal(
    session: AsyncSession,
    redis: Redis,
    reference: UUID,
    *,
    connection_id: UUID | None = None,
    provider_id: str | None = None,
    event_type: str | None = None,
    occurred_at: datetime | None = None,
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
            joinedload(Order.subscription)
            .joinedload(Subscription.checkout)
            .joinedload(Checkout.organization)
            .load_only(Organization.sandbox_of_id),
        ),
        for_update=True,
    )
    await session.refresh(attempt)
    if (
        order is None
        or order.billing_reason not in SUBSCRIPTION_INVOICE_REASONS
        or order.invoice_number is None
        or order.subscription is None
        or order.subscription.checkout is None
        or order.organization_id != attempt.organization_id
        or order.subscription.organization_id != order.organization_id
        or order.subscription.customer_id != order.customer_id
        or order.total_amount != attempt.amount
        or attempt.amount <= 0
        or attempt.currency != order.currency
        or order.currency != "brl"
    ):
        raise PolarTaskError("Invalid Asaas renewal order")
    checkout = order.subscription.checkout
    customer_id = checkout.payment_processor_metadata.get("asaas_customer_id")
    if (
        not customer_id
        or checkout.asaas_connection_id is None
        or checkout.payment_processor != PaymentProcessor.asaas
        or checkout.status != CheckoutStatus.succeeded
        or checkout.customer_id != order.customer_id
        or checkout.organization_id != order.organization_id
        or (connection_id is not None and checkout.asaas_connection_id != connection_id)
        or attempt.is_failed
        or (attempt.is_succeeded and provider_id != attempt.asaas_payment_id)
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

    update = None
    if (
        not attempt.is_succeeded
        and order.billing_reason == OrderBillingReasonInternal.subscription_update
    ):
        subscriptions = SubscriptionRepository.from_session(session)
        subscription = await subscriptions.get_by_id(
            order.subscription.id,
            options=subscriptions.get_eager_options(),
            for_update=True,
        )
        assert subscription is not None
        update = subscription.pending_update
        if (
            update is None
            or not update.proration_behavior.is_immediate()
            or str(update.id)
            != attempt.processor_metadata.get("subscription_update_id")
            or update.product_id != order.product_id
            or order.product is None
            or order.product.organization_id != order.organization_id
            or attempt.trigger != PaymentTrigger.subscription_cycle
        ):
            raise PolarTaskError("Asaas plan change mismatch")
        if not any(
            item.product_price is not None
            and item.product_price.product_id == update.product_id
            and item.product_price.price_currency == order.currency
            for item in order.items
        ):
            raise PolarTaskError("Missing Asaas invoice price")

    automatic = attempt.trigger == PaymentTrigger.subscription_cycle
    if requested and automatic:
        await _dispatch_two_step(session, order, attempt, customer_id, None, redis)
        return
    if requested:
        raw_ip = await redis.get(f"asaas:buyer:{reference}")
        buyer_ip = raw_ip.decode("ascii") if isinstance(raw_ip, bytes) else raw_ip
        device = await _device(redis, attempt) if checkout.asaas_live else None
        if (
            not buyer_ip
            or (checkout.asaas_live and device is None)
            or not order.organization.can_renew_subscriptions
            or not order.subscription.billable
            or order.subscription.ended_at is not None
            or str(order.subscription.payment_method_id)
            != attempt.processor_metadata["payment_method_id"]
        ):
            await _fail_renewal(session, order, attempt, "asaas_authorization_expired")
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
    cards = AsaasCards(order.organization_id, key)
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
                    device=device,
                )
            except (AsaasCardDeclined, AsaasAccessDenied) as exc:
                await _fail_renewal(
                    session,
                    order,
                    attempt,
                    "asaas_access_denied"
                    if isinstance(exc, AsaasAccessDenied)
                    else "asaas_card_declined",
                )
                return
            if accepted is not None:
                attempt.processor_id = Payment.asaas_key(
                    checkout.asaas_connection_id, accepted.id
                )
                if cards.live:
                    await record_renewal_challenge(redis, order, attempt, accepted)
            enqueue_job("asaas.renewal", attempt.id, delay=5000)
            return

        if attempt.processor_id != f"asaas:submitted:{attempt.id}":
            if provider_id is not None and provider_id != attempt.asaas_payment_id:
                raise PolarTaskError("Asaas renewal payment mismatch")
            provider_id = attempt.asaas_payment_id
        original = attempt.processor_metadata.get("charge_reference")
        charge = await verified_subscription_charge(
            cards, attempt, customer_id, provider_id
        )
    check_adjustment_visibility(charge, event_type)
    if attempt.is_succeeded:
        record_settlement(attempt, charge)
        await reconcile_adjustments(
            session, attempt, charge, event_type=event_type, occurred_at=occurred_at
        )
        return
    if charge.status in {"REPROVED_BY_RISK_ANALYSIS", "CANCELED", "CANCELLED"}:
        attempt.processor_id = Payment.asaas_key(
            checkout.asaas_connection_id, charge.id
        )
        await _fail_renewal(session, order, attempt, "asaas_card_rejected")
        return
    # A recovered charge shares the original payment reference. A delayed
    # refusal cannot identify which of the two debits it belongs to.
    if (
        event_type in CAPTURE_FAILURE_EVENTS
        and not original
        and (not automatic or attempt.processor_metadata.get("debit_submitted"))
        and charge.status in {"PENDING", "OVERDUE"}
    ):
        reason = (
            "asaas_authentication_failed"
            if event_type == "PAYMENT_CREDIT_CARD_THREE_D_SECURE_CHALLENGE_FAILED"
            else "asaas_card_declined"
        )
        await _fail_renewal(session, order, attempt, reason, pending=charge)
        return
    if charge.threeDSecureChallengeUrl is not None:
        # A challenge is neither authorization to debit nor proof of capture.
        if cards.live and not attempt.processor_metadata.get("challenge_issued"):
            attempt.processor_id = Payment.asaas_key(
                checkout.asaas_connection_id, charge.id
            )
            if await record_renewal_challenge(redis, order, attempt, charge):
                enqueue_job("asaas.renewal", attempt.id, delay=5000)
                return
        raise Retry()
    if (automatic or original) and charge.status in {"PENDING", "OVERDUE"}:
        if attempt.processor_metadata.get("challenge_issued"):
            raise Retry()
        if attempt.processor_metadata.get("debit_submitted"):
            if attempt.processor_metadata.get("debit_refused"):
                await _fail_renewal(
                    session,
                    order,
                    attempt,
                    "asaas_access_denied"
                    if attempt.processor_metadata.get("access_denied")
                    else "asaas_card_declined",
                    pending=charge,
                )
                return
            raise Retry()
        if connection_id is None:
            if charge.status != "PENDING":
                raise PolarTaskError("Overdue Asaas charge requires reconciliation")
            await _dispatch_two_step(
                session, order, attempt, customer_id, charge, redis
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
    attempt.processor_id = Payment.asaas_key(checkout.asaas_connection_id, charge.id)
    attempt.status = PaymentStatus.succeeded
    if event_type == "PAYMENT_CONFIRMED":
        attempt.confirmed_at = occurred_at
    order.payment_processor_metadata = {
        "processor": "asaas",
        "environment": order.payment_processor_metadata.get("environment", "sandbox"),
        "intent_status": "succeeded",
    }
    record_settlement(attempt, charge)
    await session.flush()
    if update is not None:
        async with SubscriptionUpdateContext(
            session, order.subscription, subscription_service
        ) as ctx:
            await subscription_service.apply_paid_plan_change(
                session, ctx, order.subscription, update, order
            )
        if order.subscription.scheduler_locked_at is not None:
            await SubscriptionRepository.from_session(session).release_scheduler_lock(
                order.subscription
            )
    await order_service.handle_payment(session, order, attempt)
