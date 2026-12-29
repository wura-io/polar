from datetime import datetime
from typing import Annotated
from uuid import UUID

from dramatiq import Retry
from sqlalchemy.orm import joinedload

from polar.checkout.repository import CheckoutRepository
from polar.checkout.service import checkout as checkout_service
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, PolarTaskError
from polar.external_event.service import ExternalEventAlreadyHandled
from polar.external_event.service import external_event as external_event_service
from polar.kit.utils import utc_now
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

from .capture import open_dispatch
from .card import AsaasAccessDenied, AsaasCardDeclined, AsaasCards, valid_buyer_ip
from .challenge import record_challenge
from .reconciliation import (
    lock_payment_order,
    reconcile_adjustments,
    reconcile_card,
    verified_charge,
)
from .renewal import process_renewal, verified_subscription_charge
from .repository import AsaasCardTokenRepository
from .service import asaas_connection as asaas_connection_service


@actor(
    actor_name="asaas.initial_payment", priority=TaskPriority.HIGH, time_limit=120_000
)
async def initial_payment(checkout_id: Annotated[UUID, LoggableField]) -> None:
    checkout_id = UUID(str(checkout_id))
    session = SQLAlchemyMiddleware.get()
    # Consume the checkout's single dispatch permission before contacting Asaas.
    async with SQLAlchemyMiddleware.transaction() as claim:
        checkout = await CheckoutRepository.from_session(claim).get_by_id(
            checkout_id, for_update=True
        )
        if (
            checkout is None
            or checkout.payment_processor != PaymentProcessor.asaas
            or checkout.status != CheckoutStatus.confirmed
        ):
            return
        metadata = checkout.payment_processor_metadata.copy()
        deadline = metadata.pop("asaas_dispatch_before", None)
        test_card = metadata.pop("asaas_test_card", None)
        dispatch = metadata.pop("asaas_dispatch", None)
        if deadline is not None:
            checkout.payment_processor_metadata = {
                **metadata,
                "asaas_submitted": "true",
            }

    if deadline is None:
        await reconcile_card(session, checkout_id, payment_id=None)
        return

    checkouts = CheckoutRepository.from_session(session)
    checkout = await checkouts.get_by_id(
        checkout_id, options=checkouts.get_eager_options(), for_update=True
    )
    if checkout is None or checkout.status != CheckoutStatus.confirmed:
        return
    ip = (checkout.customer_signals or {}).get("ip_address")
    customer_id = checkout.payment_processor_metadata.get("asaas_customer_id")
    if (
        not checkout.supports_asaas_card
        or not checkout.has_asaas_card_payment
        or checkout.customer_id is None
        or not customer_id
        or not checkout.organization.can_accept_payments
        or not isinstance(ip, str)
        or not valid_buyer_ip(ip)
        or utc_now().timestamp() >= int(deadline)
    ):
        await checkout_service.handle_failure(session, checkout, reopen=False)
        return
    try:
        key = await asaas_connection_service.get_checkout_key(session, checkout)
    except BadRequest:
        await checkout_service.handle_failure(session, checkout, reopen=False)
        return
    cards = AsaasCards(checkout.organization_id, key)
    async with cards.client:
        if (
            cards.live != checkout.asaas_live
            or cards.live != bool(dispatch)
            or (cards.live and test_card)
        ):
            await checkout_service.handle_failure(session, checkout, reopen=False)
            return
        device, secret = (
            await open_dispatch(checkout, dispatch) if dispatch else (None, None)
        )
        try:
            if checkout.should_save_payment_method:
                token = await AsaasCardTokenRepository.from_session(
                    session
                ).get_for_checkout(checkout, key.environment)
                if token is None:
                    await checkout_service.handle_failure(
                        session, checkout, reopen=False
                    )
                    return
                secret = await token.get_token()
            if secret is not None:
                payment = await cards.charge_token(
                    reference=checkout.id,
                    customer_id=customer_id,
                    amount=checkout.total_amount,
                    token=secret,
                    ip_address=ip,
                    device=device,
                )
            elif test_card == "visa" or test_card == "visa_declined":
                payment = await cards.charge(
                    checkout_id=checkout.id,
                    customer_id=customer_id,
                    amount=checkout.total_amount,
                    test_card=test_card,
                    ip_address=ip,
                )
            else:
                raise PolarTaskError("Missing Asaas sandbox card selector")
        except (AsaasCardDeclined, AsaasAccessDenied) as exc:
            if isinstance(exc, AsaasAccessDenied):
                checkout.payment_processor_metadata = {
                    **checkout.payment_processor_metadata,
                    "payment_error": "provider_unavailable",
                }
            await checkout_service.handle_failure(session, checkout, reopen=False)
            return
    if payment is not None:
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "asaas_payment_id": payment.id,
        }
        await record_challenge(checkout, payment)
    enqueue_job(
        "checkout.verify_asaas_card",
        checkout_id=checkout.id,
        customer_id=customer_id,
        payment_id=payment.id if payment else None,
    )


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
            occurred_at = (
                datetime.fromisoformat(event.data["occurred_at"])
                if event.data.get("occurred_at")
                else None
            )
            payments = PaymentRepository.from_session(session)
            attempt = await payments.get_by_id(reference)
            if (
                attempt is not None
                and attempt.processor == PaymentProcessor.asaas
                and attempt.checkout_id is None
            ):
                if attempt.is_failed:
                    if attempt.order_id is None:
                        return
                    recovery = await payments.get_asaas_payment(
                        UUID(event.data["connection_id"]),
                        event.data["payment_id"],
                        order_id=attempt.order_id,
                    )
                    if (
                        recovery is None
                        or recovery.order_id != attempt.order_id
                        or recovery.processor_metadata.get("charge_reference")
                        != str(reference)
                    ):
                        return
                    reference = recovery.id
                await process_renewal(
                    session,
                    RedisMiddleware.get(),
                    reference,
                    connection_id=UUID(event.data["connection_id"]),
                    provider_id=event.data["payment_id"],
                    event_type=event.data.get("event"),
                    occurred_at=occurred_at,
                )
                return
            await reconcile_card(
                session,
                reference,
                connection_id=UUID(event.data["connection_id"]),
                payment_id=event.data["payment_id"],
                event_type=event.data.get("event"),
                occurred_at=occurred_at,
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
    order = await lock_payment_order(session, payment)
    pending = await refunds.get_pending_request(payment)
    if pending is None or pending.id != request.id:
        return
    checkout = await asaas_connection_service.get_refund_checkout(
        session, order, payment
    )
    if (
        checkout is None
        or pending.order_id != order.id
        or pending.subscription_id != order.subscription_id
        or pending.organization_id != order.organization_id
        or pending.currency != order.currency
        or pending.customer_id != order.customer_id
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
        await refund_service.finish_request(
            session, order, pending, RefundStatus.failed
        )
        return

    cards = AsaasCards(order.organization_id, key)
    async with cards.client:
        if payment.checkout_id is not None:
            charge = await verified_charge(cards, checkout, payment.asaas_payment_id)
        else:
            customer_id = checkout.payment_processor_metadata.get("asaas_customer_id")
            if not customer_id:
                raise PolarTaskError("Missing Asaas renewal customer")
            charge = await verified_subscription_charge(
                cards, payment, customer_id, payment.asaas_payment_id
            )
        if submitted:
            await reconcile_adjustments(session, payment, charge)
            if pending.status == RefundStatus.pending:
                raise Retry()
            return

        if (
            charge.deleted
            or charge.threeDSecureChallengeUrl is not None
            or charge.status not in {"CONFIRMED", "RECEIVED"}
            or (
                charge.chargeback is not None and charge.chargeback.status != "REVERSED"
            )
            or order.refunds_blocked
            or not order.organization.can_refund
            or (not cards.live and pending.total_amount != payment.amount)
            or not 0 < pending.total_amount <= order.refundable_amount
            or pending.amount > order.refundable_amount
            or charge.refunded_amount != order.refunded_amount
            or any(
                item.status not in {"DONE", "CANCELLED"}
                or item.description == pending.processor_id
                for item in charge.refunds or ()
            )
        ):
            await refund_service.finish_request(
                session, order, pending, RefundStatus.failed
            )
            return

        # The claim must survive a timeout or rollback after the provider receives the POST.
        async with SQLAlchemyMiddleware.transaction() as claim_session:
            claimed = await RefundRepository.from_session(claim_session).claim_request(
                refund_id, PaymentProcessor.asaas
            )
        if not claimed:
            raise Retry()
        accepted = await cards.request_refund(
            charge, pending.total_amount, pending.processor_id
        )
        if accepted is False:
            await refund_service.finish_request(
                session, order, pending, RefundStatus.failed
            )
            return
        enqueue_job("asaas.refund", refund_id, delay=5000)
