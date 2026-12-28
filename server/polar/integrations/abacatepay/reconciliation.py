from contextlib import aclosing
from datetime import timedelta
from uuid import UUID

from dramatiq import Retry
from pydantic import SecretStr
from sqlalchemy.orm import joinedload

from polar.checkout.repository import CheckoutRepository
from polar.checkout.service import checkout as checkout_service
from polar.dispute.repository import DisputeRepository
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor
from polar.exceptions import NotPermitted, PolarTaskError
from polar.kit.utils import utc_now
from polar.models import (
    AbacatePayAttempt,
    Checkout,
    Order,
    Payment,
    PaymentMethod,
    Subscription,
)
from polar.models.checkout import CheckoutStatus
from polar.models.dispute import DisputeStatus
from polar.models.order import OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.refund import RefundStatus
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from polar.refund.service import refund as refund_service
from polar.worker import SQLAlchemyMiddleware, enqueue_job

from .client import (
    AbacatePayClient,
    CardDeclined,
    CardsUnavailable,
    InvalidCardToken,
    RequestRejected,
)
from .repository import AttemptRepository, ConnectionRepository
from .schemas import (
    Attempt,
    BrowserToken,
    CardAccess,
    Charge,
    ChargeStatus,
    Customer,
    SavedCard,
    Store,
)
from .service import abacatepay as abacatepay_service
from .webhooks import Transparent


async def claim(attempt: Attempt) -> bool:
    # This transaction must survive a rollback of fulfillment after the POST.
    async with SQLAlchemyMiddleware.transaction() as session:
        return await AttemptRepository.from_session(session).claim(attempt.id)


async def dispatch(
    session: AsyncSession,
    client: AbacatePayClient,
    attempt: Attempt,
    row: AbacatePayAttempt,
    checkout: Checkout,
    order: Order | None,
    access: CardAccess,
) -> Charge:
    card: BrowserToken | SavedCard
    if not access.transparent or (attempt.renewal_consent and not access.off_session):
        raise NotPermitted()
    if order is None:
        if (
            not checkout.organization.can_accept_payments
            or not checkout.supports_abacatepay_card
            or checkout.should_save_payment_method != attempt.renewal_consent
            or row.created_at + timedelta(seconds=60) <= utc_now()
            or row.token is None
        ):
            raise NotPermitted()
        source = row
        card = BrowserToken(token=SecretStr(await row.token.decrypt(id=row.binding)))
    else:
        subscription = order.subscription
        trigger = row.payment.trigger
        if subscription is None or trigger not in (
            PaymentTrigger.subscription_cycle,
            PaymentTrigger.retry_customer,
        ):
            raise NotPermitted()
        await session.refresh(
            subscription,
            attribute_names=[
                "status",
                "cancel_at_period_end",
                "ended_at",
                "payment_method_id",
                "checkout_id",
                "past_due_at",
            ],
            with_for_update=True,
        )
        source = await abacatepay_service.saved_card(
            session, subscription, order, trigger
        )
        if (
            source.id != row.saved_method_id
            or source.connection_id != row.connection_id
            or source.token is None
            or subscription.checkout_id != checkout.id
        ):
            raise NotPermitted()
        card = SavedCard(
            store=attempt.store,
            customer_id=attempt.customer_id,
            token=SecretStr(await source.token.decrypt(id=source.binding)),
        )
    if source.payer is None:
        raise NotPermitted()
    payer = Customer.model_validate_json(await source.payer.decrypt(id=source.binding))
    return await client.charge(attempt, payer, card, access=access, claim=claim)


async def fail(
    session: AsyncSession,
    row: AbacatePayAttempt,
    checkout: Checkout,
    order: Order | None,
    reason: str,
) -> None:
    row.token = row.payer = None
    payment = row.payment
    payment.status = PaymentStatus.failed
    payment.decline_reason = reason
    await session.flush()
    if order is None:
        await checkout_service.handle_failure(
            session,
            checkout,
            payment,
            reopen=reason
            in {
                CardDeclined.__name__,
                InvalidCardToken.__name__,
                ChargeStatus.failed.value,
            },
        )
    else:
        order.payment_processor_metadata = {
            **order.payment_processor_metadata,
            "processor": "abacatepay",
            "intent_status": "requires_payment_method",
        }
        await order_service.handle_payment_failure(
            session, order, skip_dunning=order.next_payment_attempt_at is not None
        )


async def lock_adjustment_order(session: AsyncSession, payment: Payment) -> Order:
    if payment.order_id is None:
        raise Retry()
    orders = OrderRepository.from_session(session)
    order = await orders.get_by_id(
        payment.order_id, options=orders.get_eager_options(), for_update=True
    )
    if (
        order is None
        or order.organization_id != payment.organization_id
        or order.checkout_id != payment.checkout_id
        or order.total_amount != payment.amount
        or order.currency != payment.currency
        or not order.paid
    ):
        raise PolarTaskError("AbacatePay adjustment does not match the order")
    return order


async def submit_refund(
    session: AsyncSession,
    client: AbacatePayClient,
    payment: Payment,
    charge: Charge,
    refund_id: UUID,
    enabled: bool,
) -> None:
    order = await lock_adjustment_order(session, payment)
    pending = await RefundRepository.from_session(session).get_pending_request(payment)
    if pending is None or pending.id != refund_id:
        return
    if pending.processor_reason == "submitted":
        raise Retry()
    disputes = await DisputeRepository.from_session(session).get_all_by_order(order.id)
    if (
        not enabled
        or not charge.status.successful
        or not order.paid
        or order.refunds_blocked
        or not order.organization.can_refund
        or pending.order_id != order.id
        or pending.customer_id != order.customer_id
        or pending.organization_id != order.organization_id
        or pending.subscription_id != order.subscription_id
        or pending.currency != order.currency
        or pending.total_amount != payment.amount
        or pending.amount != order.refundable_amount
        or any(d.status != DisputeStatus.won for d in disputes)
    ):
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
        return
    async with SQLAlchemyMiddleware.transaction() as independent:
        claimed = await RefundRepository.from_session(independent).claim_request(
            pending.id, PaymentProcessor.abacatepay
        )
    if not claimed:
        raise Retry()
    try:
        await client.refund(charge)
    except RequestRejected:
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
        return
    enqueue_job("abacatepay.refund", refund_id, delay=5000)


async def record_adjustment(
    session: AsyncSession, payment: Payment, charge: Charge, *, disputed: bool
) -> None:
    order = await lock_adjustment_order(session, payment)
    if charge.status == ChargeStatus.refunded:
        pending = await RefundRepository.from_session(session).get_pending_request(
            payment
        )
        if pending is not None:
            if pending.order_id != order.id or pending.total_amount != payment.amount:
                raise PolarTaskError("Inconsistent AbacatePay refund")
            await refund_service.finish_request(
                session, order, pending, RefundStatus.succeeded
            )
        else:
            await refund_service.reconcile_external(
                session, order, payment, payment.amount
            )
        if charge.updated_at is not None:
            refunds = await RefundRepository.from_session(
                session
            ).get_succeeded_by_order(order.id)
            for refund in refunds:
                if (
                    refund.payment_id == payment.id
                    and refund.amount == payment.amount
                    and refund.effective_at is None
                ):
                    refund.effective_at = charge.updated_at
    if disputed:
        status = {
            ChargeStatus.under_dispute: DisputeStatus.under_review,
            ChargeStatus.paid: DisputeStatus.won,
            ChargeStatus.refunded: DisputeStatus.lost,
        }[charge.status]
        await dispute_service.reconcile_external(
            session,
            order,
            payment,
            processor_id=charge.id,
            status=status,
            total=payment.amount,
            reason=None,
            effective_at=charge.updated_at,
        )


async def process(
    session: AsyncSession,
    reference: UUID,
    *,
    connection_id: UUID | None = None,
    event: Transparent | None = None,
    event_type: str | None = None,
    refund_id: UUID | None = None,
) -> None:
    payment = await PaymentRepository.from_session(session).get_by_id(reference)
    if payment is None or payment.processor != PaymentProcessor.abacatepay:
        return
    order = None
    if payment.checkout_id is not None:
        checkouts = CheckoutRepository.from_session(session)
        checkout = await checkouts.get_by_id(
            payment.checkout_id, options=checkouts.get_eager_options(), for_update=True
        )
    elif payment.order_id is not None:
        orders = OrderRepository.from_session(session)
        order = await orders.get_by_id(
            payment.order_id,
            options=(
                *orders.get_eager_options(),
                joinedload(Order.subscription).joinedload(Subscription.checkout),
            ),
            for_update=True,
        )
        if order is None or order.subscription is None:
            raise PolarTaskError("Missing AbacatePay subscription order")
        checkout = order.subscription.checkout
    else:
        raise PolarTaskError("Missing AbacatePay payment origin")

    # Re-read after taking the checkout/order lock: a concurrent worker may have settled.
    row = await AttemptRepository.from_session(session).get(reference)
    if (
        row is None
        or payment.is_failed
        or (payment.is_succeeded and event is None and refund_id is None)
    ):
        return
    if connection_id is not None and connection_id != row.connection_id:
        return
    if (
        checkout is None
        or checkout.abacatepay_connection_id != row.connection_id
        or checkout.payment_processor != PaymentProcessor.abacatepay
        or checkout.customer_id != row.customer_id
        or checkout.organization_id != payment.organization_id
        or checkout.currency != "brl"
        or payment.currency != "brl"
        or payment.method != "card"
    ):
        raise PolarTaskError("AbacatePay payment binding mismatch")
    if order is None:
        if (
            payment.amount != checkout.total_amount
            or checkout.payment_processor_metadata.get("abacatepay_attempt")
            != str(reference)
            or checkout.status
            != (
                CheckoutStatus.succeeded
                if payment.is_succeeded
                else CheckoutStatus.confirmed
            )
        ):
            raise PolarTaskError("AbacatePay checkout mismatch")
    elif (
        checkout.status != CheckoutStatus.succeeded
        or order.customer_id != row.customer_id
        or order.organization_id != payment.organization_id
        or order.currency != payment.currency
        or order.total_amount != payment.amount
        or order.subscription is None
        or order.subscription.organization_id != payment.organization_id
        or order.subscription.customer_id != row.customer_id
        or (
            not payment.is_succeeded
            and (
                order.status != OrderStatus.pending
                or order.payment_lock_acquired_at is None
                or order.due_amount != payment.amount
            )
        )
    ):
        raise PolarTaskError("AbacatePay invoice mismatch")

    connection = await ConnectionRepository.from_session(session).pinned(
        payment.organization_id, row.connection_id
    )
    if connection is None:
        raise PolarTaskError("AbacatePay connection mismatch")
    store = Store(id=connection.store_id, dev_mode=connection.dev_mode)
    attempt = Attempt(
        id=row.id,
        store=store,
        amount=payment.amount,
        currency="BRL",
        created_at=row.created_at,
        customer_id=row.customer_id,
        renewal_consent=row.consented_at is not None,
    )
    prefix = f"abacatepay:{row.connection_id}:"
    charge_id = (
        payment.processor_id.removeprefix(prefix)
        if payment.processor_id.startswith(prefix)
        else None
    )
    if payment.is_succeeded and not charge_id:
        raise PolarTaskError("Invalid AbacatePay charge binding")
    if refund_id and (
        not payment.is_succeeded or not charge_id or not row.submitted_at
    ):
        raise PolarTaskError("Invalid AbacatePay refund payment")
    if event is not None:
        if (
            not row.submitted_at
            or event.metadata.polarCustomerId != row.customer_id
            or event.amount != payment.amount
            or event.devMode != store.dev_mode
            or (charge_id and event.id != charge_id)
        ):
            return
        charge_id = event.id
    key = SecretStr(await connection.api_key.decrypt(id=str(connection.id)))
    async with aclosing(AbacatePayClient(key, dev_mode=store.dev_mode)) as client:
        if row.submitted_at is None:
            try:
                charge = await dispatch(
                    session,
                    client,
                    attempt,
                    row,
                    checkout,
                    order,
                    CardAccess(
                        store=store,
                        transparent=connection.enabled,
                        off_session=connection.off_session,
                    ),
                )
            except (
                NotPermitted,
                CardDeclined,
                InvalidCardToken,
                CardsUnavailable,
                RequestRejected,
            ) as exc:
                await fail(session, row, checkout, order, type(exc).__name__)
                return
        else:
            charge = await client.reconcile(attempt, charge_id=charge_id)
        if refund_id and charge.status != ChargeStatus.refunded:
            await submit_refund(
                session, client, payment, charge, refund_id, connection.enabled
            )
            return
        if (
            not payment.is_succeeded
            and order is None
            and attempt.renewal_consent
            and charge.status.successful
            and not charge.saved_card
            and row.submitted_at is None
        ):
            charge = await client.reconcile(attempt, charge_id=charge.id)

    previous = payment.processor_metadata.get("status")
    if charge.status == ChargeStatus.pending:
        if not payment.is_succeeded and not payment.processor_id.startswith(prefix):
            # Retry rolls back this worker's transaction. Keep the verified ID for
            # direct lookup even when the charge is not yet visible in the list.
            async with SQLAlchemyMiddleware.transaction() as independent:
                pending = await PaymentRepository.from_session(independent).get_by_id(
                    reference, for_update=True
                )
                if pending is None or pending.status != PaymentStatus.pending:
                    raise PolarTaskError("Missing pending AbacatePay payment")
                pending.processor_id = prefix + charge.id
                pending.processor_metadata = {"status": charge.status.value}
        raise Retry()
    if (
        event_type in {"transparent.refunded", "transparent.lost"}
        and charge.status != ChargeStatus.refunded
    ) or (
        event_type == "transparent.disputed" and charge.status == ChargeStatus.approved
    ):
        raise Retry()
    disputed = (
        charge.status == ChargeStatus.under_dispute
        or previous == ChargeStatus.under_dispute
        or event_type in {"transparent.disputed", "transparent.lost"}
    )
    # PAID is settlement, not the sale date. A delayed completion can supply
    # the original approval time even after the provider reports a refund.
    if charge.status != ChargeStatus.failed:
        approved_at = (
            event.updatedAt
            if event is not None and event_type == "transparent.completed"
            else None
        )
        if approved_at is None and charge.status == ChargeStatus.approved:
            approved_at = charge.updated_at
        if approved_at and (
            payment.confirmed_at is None or approved_at < payment.confirmed_at
        ):
            payment.confirmed_at = approved_at
        if charge.fee is not None and charge.status.successful:
            payment.processor_metadata = {
                **payment.processor_metadata,
                "fee_amount": charge.fee,
            }
    if payment.is_succeeded and (
        charge.status in {ChargeStatus.failed, ChargeStatus.approved}
        or (
            previous == ChargeStatus.refunded and charge.status != ChargeStatus.refunded
        )
    ):
        return
    if not payment.is_succeeded and charge.status in {
        ChargeStatus.under_dispute,
        ChargeStatus.refunded,
    }:
        raise PolarTaskError(
            "AbacatePay adjustment before fulfillment; review the original charge"
        )
    payment.processor_id = prefix + charge.id
    payment.processor_metadata = {
        **payment.processor_metadata,
        "status": charge.status.value,
    }
    if payment.is_succeeded:
        if disputed or charge.status == ChargeStatus.refunded:
            await record_adjustment(session, payment, charge, disputed=disputed)
        return
    if not charge.status.successful:
        await fail(session, row, checkout, order, charge.status.value)
        return
    method = None
    if order is None and attempt.renewal_consent and charge.saved_card is not None:
        assert checkout.customer is not None
        method = await PaymentMethodRepository.from_session(session).create(
            PaymentMethod(
                id=row.id,
                processor=PaymentProcessor.abacatepay,
                processor_id=str(checkout.id),
                type="card",
                customer=checkout.customer,
                method_metadata={},
            ),
            flush=True,
        )
        row.saved_method_id = method.id
        row.token = await row.encrypt(
            "token", charge.saved_card.token.get_secret_value()
        )
    else:
        row.payer = row.token = None
        if order is None and attempt.renewal_consent:
            payment.processor_metadata["missing_card_token"] = True
    payment.status = PaymentStatus.succeeded
    await session.flush()
    if order is None:
        await checkout_service.handle_success(
            session, checkout, payment=payment, payment_method=method
        )
    else:
        order.payment_processor_metadata = {
            **order.payment_processor_metadata,
            "processor": "abacatepay",
            "intent_status": "succeeded",
        }
        await order_service.handle_payment(session, order, payment)
