from uuid import UUID

from dramatiq import Retry
from pydantic import SecretStr

from polar.checkout.repository import CheckoutRepository
from polar.checkout.service import checkout as checkout_service
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, PolarTaskError
from polar.external_event.service import ExternalEventAlreadyHandled
from polar.external_event.service import external_event as external_event_service
from polar.kit.encryption import EncryptedString
from polar.kit.utils import utc_now
from polar.models import Checkout, MercadoPagoCharge, Order, PaymentMethod
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.mercadopago import PROFILE
from polar.models.order import OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.refund import RefundStatus
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from polar.worker import SQLAlchemyMiddleware, TaskPriority, actor, enqueue_job

from .adjustments import reconcile_adjustments
from .billing import payable, subscription_origin
from .client import MercadoPagoError, PaymentTypeNotAuthorized, UncertainPayment
from .repository import ChargeRepository, ConnectionRepository
from .schemas import Attempt, CardToken, Customer, RecurringCard, State
from .service import automatic_payments, can_dispatch, client_for, profile_key


async def claim_dispatch(
    session: AsyncSession, reference: UUID
) -> tuple[bool, SecretStr | None]:
    charge = await ChargeRepository.from_session(session).locked(reference)
    if (
        not charge
        or charge.claimed_at
        or charge.payment.status != PaymentStatus.pending
    ):
        return False, None
    token = None
    if charge.card_token is not None:
        token = SecretStr(await charge.card_token.decrypt(id=charge.binding))
        charge.card_token = None
    charge.claimed_at = utc_now()
    return True, token


@actor(
    actor_name="mercadopago.dispatch", priority=TaskPriority.HIGH, time_limit=120_000
)
async def dispatch(reference: UUID) -> None:
    reference = UUID(str(reference))
    # Commit the one dispatch permission before the first money-moving request.
    async with SQLAlchemyMiddleware.transaction() as claim:
        send, token = await claim_dispatch(claim, reference)
    await process(SQLAlchemyMiddleware.get(), reference, send=send, token=token)


@actor(actor_name="mercadopago.reconcile", priority=TaskPriority.MEDIUM)
async def reconcile(reference: UUID) -> None:
    await process(
        SQLAlchemyMiddleware.get(), UUID(str(reference)), reconcile_settled=True
    )


@actor(
    actor_name="mercadopago.refund", priority=TaskPriority.MEDIUM, time_limit=120_000
)
async def process_refund(refund_id: UUID) -> None:
    session = SQLAlchemyMiddleware.get()
    refund = await RefundRepository.from_session(session).get_by_id(
        UUID(str(refund_id))
    )
    if (
        refund
        and refund.processor == PaymentProcessor.mercadopago
        and refund.status == RefundStatus.pending
    ):
        await process(session, refund.payment_id, refund_id=refund.id)


async def process(
    session: AsyncSession,
    reference: UUID,
    *,
    send: bool = False,
    token: SecretStr | None = None,
    connection_id: UUID | None = None,
    remote_id: str | None = None,
    refund_id: UUID | None = None,
    reconcile_settled: bool = False,
) -> None:
    charge = await ChargeRepository.from_session(session).locked(reference)
    if not charge or not charge.claimed_at:
        return
    if connection_id is not None and (
        connection_id != charge.connection_id
        or charge.remote_order_id not in {None, remote_id}
    ):
        return
    payment, connection = charge.payment, charge.connection
    adjustment = payment.is_succeeded and (
        connection_id is not None or refund_id is not None or reconcile_settled
    )
    if not adjustment and (
        payment.status != PaymentStatus.pending or refund_id is not None
    ):
        return
    if (
        payment.processor != PaymentProcessor.mercadopago
        or payment.method != "card"
        or connection.organization_id != payment.organization_id
        or connection.is_deleted
        or payment.currency != "brl"
        or payment.amount <= 0
    ):
        raise PolarTaskError("Invalid Mercado Pago attempt")

    client = await client_for(connection)
    recurring = None
    if charge.consented_at:
        if not charge.remote_customer_id:
            raise PolarTaskError("Missing Mercado Pago customer")
        recurring = RecurringCard(
            customer=Customer(id=charge.remote_customer_id, account=client.account),
            profile_id=await charge.profile.decrypt(id=charge.binding)
            if charge.profile
            else None,
        )
    attempt = Attempt(
        id=reference,
        account=client.account,
        created_at=charge.claimed_at,
        amount=payment.amount,
        currency="brl",
        payment_method_id=payment.method_metadata["brand"],
        recurring=recurring,
    )
    if adjustment:
        await reconcile_adjustments(session, charge, client, attempt, refund_id)
        return
    checkout: Checkout | None = None
    order: Order | None = None
    eligible = can_dispatch(connection)
    if payment.checkout_id:
        checkouts = CheckoutRepository.from_session(session)
        checkout = await checkouts.get_by_id(
            payment.checkout_id, options=checkouts.get_eager_options(), for_update=True
        )
        if (
            not checkout
            or checkout.status != CheckoutStatus.confirmed
            or checkout.id != reference
            or checkout.payment_processor != PaymentProcessor.mercadopago
            or checkout.mercadopago_connection_id != connection.id
            or checkout.organization_id != payment.organization_id
            or checkout.customer_id != charge.customer_id
            or checkout.total_amount != payment.amount
            or checkout.currency != payment.currency
            or checkout.should_save_payment_method != bool(charge.consented_at)
            or not payment.customer_email
            or not checkout.is_payment_required
        ):
            raise PolarTaskError("Mercado Pago checkout mismatch")
        eligible = (
            eligible
            and not checkout.is_expired
            and checkout.organization.can_accept_payments
            and checkout.supports_mercadopago_card
        )
    elif payment.order_id:
        orders = OrderRepository.from_session(session)
        order = await orders.get_by_id(
            payment.order_id, options=orders.get_eager_options(), for_update=True
        )
        if (
            not order
            or order.status != OrderStatus.pending
            or not order.payment_lock_acquired_at
            or order.payment_processor_metadata.get("processor") != "mercadopago"
            or order.organization_id != payment.organization_id
            or order.customer_id != charge.customer_id
            or order.due_amount != payment.amount
            or order.total_amount != payment.amount
            or order.currency != payment.currency
            or not order.subscription
            or not charge.consented_at
            or not charge.profile
        ):
            raise PolarTaskError("Mercado Pago renewal mismatch")
        subscription = order.subscription
        await session.refresh(
            subscription,
            attribute_names=[
                "status",
                "cancel_at_period_end",
                "ended_at",
                "payment_method_id",
                "past_due_at",
            ],
            with_for_update=True,
        )
        origin = await subscription_origin(session, subscription)
        if not origin or origin.mercadopago_connection_id != charge.connection_id:
            raise PolarTaskError("Mercado Pago renewal account mismatch")
        eligible = (
            eligible
            and subscription.payment_method_id == origin.id
            and payable(order, subscription)
        )
    else:
        raise PolarTaskError("Missing Mercado Pago order or checkout")

    if recurring:
        eligible = eligible and automatic_payments(connection)
    if send and not eligible:
        await fail(session, charge, checkout, order, "unavailable")
        return
    try:
        if not send:
            result = await client.reconcile(
                attempt, order_id=charge.remote_order_id or remote_id
            )
        elif checkout:
            if token is None or not payment.customer_email:
                raise PolarTaskError("Missing Mercado Pago card token")
            result = await client.charge(
                attempt,
                CardToken(token=token, payment_method_id=attempt.payment_method_id),
                email=payment.customer_email,
                consent=bool(charge.consented_at),
            )
        else:
            result = await client.charge_saved(
                attempt, consent=bool(charge.consented_at)
            )
    except UncertainPayment as exc:
        if not send:
            raise
        charge.remote_order_id = exc.order_id
        enqueue_job("mercadopago.reconcile", reference, delay=5000)
        return
    except PaymentTypeNotAuthorized as exc:
        payment.decline_message = exc.message
        if exc.request_id:
            payment.processor_metadata = {
                **payment.processor_metadata,
                "request_id": exc.request_id,
            }
        await fail(session, charge, checkout, order, "action_not_allowed")
        return
    except (BadRequest, MercadoPagoError) as exc:
        if not send:
            raise
        # Order transport errors are UncertainPayment. Other 5xx errors here
        # are from preflight reads, before an order was submitted.
        await fail(
            session,
            charge,
            checkout,
            order,
            "unavailable" if exc.status_code >= 500 else "rejected",
        )
        return

    charge.remote_order_id = result.id
    payment.processor_id = (
        f"mercadopago:{connection.id}:{result.transactions.payments[0].id}"
    )
    if result.state in {State.declined, State.canceled, State.expired}:
        await fail(
            session,
            charge,
            checkout,
            order,
            result.transactions.payments[0].status_detail,
        )
        return
    if result.state != State.paid or (checkout and recurring and not result.profile_id):
        if send:
            enqueue_job("mercadopago.reconcile", reference, delay=30000)
        elif connection_id is None:
            raise Retry()
        return
    method = None
    if checkout and recurring and result.profile_id:
        charge.profile = await EncryptedString.encrypt(
            result.profile_id, context={**PROFILE, "id": charge.binding}
        )
        method = await PaymentMethodRepository.from_session(session).create(
            PaymentMethod(
                id=reference,
                processor=payment.processor,
                processor_id=profile_key(connection.id, result.profile_id),
                customer=checkout.customer,
                type="card",
                method_metadata=payment.method_metadata,
            )
        )
    payment.status = PaymentStatus.succeeded
    payment.confirmed_at = result.last_updated_date or utc_now()
    await session.flush()
    if checkout:
        await checkout_service.handle_success(session, checkout, payment, method)
    elif order:
        order.payment_processor_metadata = {
            **order.payment_processor_metadata,
            "processor": "mercadopago",
            "intent_status": "succeeded",
        }
        await order_service.handle_payment(session, order, payment)


async def fail(
    session: AsyncSession,
    charge: MercadoPagoCharge,
    checkout: Checkout | None,
    order: Order | None,
    reason: str,
) -> None:
    payment = charge.payment
    payment.status = PaymentStatus.failed
    payment.decline_reason = reason
    await session.flush()
    if checkout:
        await checkout_service.handle_failure(session, checkout, payment, reopen=False)
    elif order:
        order.payment_processor_metadata = {
            **order.payment_processor_metadata,
            "processor": "mercadopago",
            "intent_status": "requires_payment_method",
        }
        await order_service.handle_payment_failure(
            session,
            order,
            skip_dunning=payment.trigger == PaymentTrigger.retry_customer,
        )


@actor(actor_name="mercadopago.webhook", priority=TaskPriority.MEDIUM)
async def webhook(event_id: UUID) -> None:
    session = SQLAlchemyMiddleware.get()
    try:
        async with external_event_service.handle(
            session, ExternalEventSource.mercadopago, UUID(str(event_id))
        ) as event:
            connection_id = UUID(event.data["connection_id"])
            resource = event.data["resource"]
            if event.data["type"] == "payment_profile":
                saved = await ChargeRepository.from_session(session).for_profile(
                    connection_id, resource
                )
                if saved and saved.remote_customer_id and saved.profile:
                    client = await client_for(saved.connection)
                    await client.get_profile(
                        RecurringCard(
                            customer=Customer(
                                account=client.account, id=saved.remote_customer_id
                            ),
                            profile_id=await saved.profile.decrypt(id=saved.binding),
                        )
                    )
                return
            connection = await ConnectionRepository.from_session(session).get_by_id(
                connection_id
            )
            if not connection:
                raise PolarTaskError("Missing Mercado Pago webhook account")
            client = await client_for(connection)
            order = await client.read_order(resource)
            if (
                event.data.get("action") == "order.charged_back"
                and not order.transactions.chargebacks
            ):
                raise Retry()
            if (
                event.data.get("action")
                in {"order.refunded", "order.partially_refunded"}
                and not order.transactions.refunds
            ):
                raise Retry()
            try:
                reference = UUID(order.external_reference)
            except ValueError:
                return
            await process(
                session, reference, connection_id=connection_id, remote_id=resource
            )
    except ExternalEventAlreadyHandled:
        return
