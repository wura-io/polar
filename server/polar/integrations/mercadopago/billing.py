from uuid import uuid4

from polar.checkout.repository import CheckoutRepository
from polar.enums import PaymentProcessor
from polar.exceptions import NotPermitted
from polar.kit.encryption import EncryptedString
from polar.kit.utils import utc_now
from polar.models import Checkout, MercadoPagoCharge, Order, Payment, Subscription
from polar.models.checkout import CheckoutStatus
from polar.models.mercadopago import PROFILE, TOKEN
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncReadSession, AsyncSession
from polar.worker import enqueue_job

from .repository import ChargeRepository, ConnectionRepository
from .schemas import CardToken
from .service import account_for, automatic_payments, client_for


async def queue_purchase(
    session: AsyncSession, checkout: Checkout, card: CardToken | None, consent: bool
) -> None:
    if (
        checkout.status != CheckoutStatus.open
        or checkout.is_expired
        or checkout.customer is None
        or checkout.customer.is_deleted
        or checkout.customer.organization_id != checkout.organization_id
        or checkout.mercadopago_connection_id is None
        or consent != checkout.should_save_payment_method
        or checkout.is_payment_required != (card is not None)
    ):
        raise NotPermitted("Review the Mercado Pago checkout and payment terms.")
    connection = await ConnectionRepository.from_session(session).get_by_id(
        checkout.mercadopago_connection_id
    )
    if (
        not connection
        or not connection.enabled
        or connection.organization_id != checkout.organization_id
        or connection.public_key
        != checkout.payment_processor_metadata.get("mercadopago_public_key")
        or (consent and not automatic_payments(connection))
    ):
        raise NotPermitted("Mercado Pago connection unavailable. Start a new checkout.")
    account_for(connection)
    if not checkout.is_payment_form_required and not consent:
        return
    if (
        not checkout.supports_mercadopago_card
        or card is None
        or not checkout.customer.email
    ):
        raise NotPermitted(
            "Mercado Pago requires a supported BRL credit card purchase."
        )
    customer = None
    if consent:
        client = await client_for(connection)
        customer = await client.create_customer(checkout.customer.email, consent=True)
    checkout.payment_method_type = "card"
    payment = Payment(
        id=checkout.id,
        processor=PaymentProcessor.mercadopago,
        processor_id=f"mercadopago:requested:{checkout.id}",
        status=PaymentStatus.pending,
        trigger=PaymentTrigger.purchase,
        amount=checkout.total_amount,
        currency=checkout.currency,
        checkout=checkout,
        organization=checkout.organization,
        customer_email=checkout.customer.email,
        method="card",
        method_metadata={"brand": card.payment_method_id},
    )
    charge = MercadoPagoCharge(
        id=payment.id,
        payment=payment,
        connection=connection,
        connection_id=connection.id,
        customer_id=checkout.customer.id,
        remote_customer_id=customer.id if customer else None,
        consented_at=utc_now() if consent else None,
    )
    charge.card_token = await EncryptedString.encrypt(
        card.token.get_secret_value(), context={**TOKEN, "id": charge.binding}
    )
    await ChargeRepository.from_session(session).create(charge, flush=True)
    enqueue_job("mercadopago.dispatch", charge.id)


async def subscription_origin(
    session: AsyncReadSession, subscription: Subscription
) -> Checkout | None:
    if not subscription.checkout_id or subscription.currency != "brl":
        return None
    checkout = await CheckoutRepository.from_session(session).get_by_id(
        subscription.checkout_id, include_deleted=True
    )
    if checkout is None or checkout.payment_processor != PaymentProcessor.mercadopago:
        return None
    if (
        checkout.organization_id != subscription.organization_id
        or checkout.customer_id != subscription.customer_id
        or checkout.currency != subscription.currency
        or checkout.mercadopago_connection_id is None
        or checkout.status != CheckoutStatus.succeeded
    ):
        raise NotPermitted("Mercado Pago subscription origin mismatch.")
    return checkout


def payable(order: Order, subscription: Subscription) -> bool:
    return (
        order.payment_processor_metadata.get("processor") == "mercadopago"
        and order.status == OrderStatus.pending
        and order.billing_reason
        in {
            OrderBillingReasonInternal.subscription_cycle,
            OrderBillingReasonInternal.subscription_cycle_after_trial,
        }
        and order.subscription_id == subscription.id
        and order.customer_id == subscription.customer_id
        and order.organization_id == subscription.organization_id
        and order.invoice_number is not None
        and order.due_amount == order.total_amount > 0
        and order.currency == subscription.currency == "brl"
        and order.organization.can_renew_subscriptions
        and subscription.status
        in {SubscriptionStatus.active, SubscriptionStatus.past_due}
        and subscription.ended_at is None
        and not subscription.cancel_at_period_end
        and (
            subscription.past_due_deadline is None
            or subscription.past_due_deadline > utc_now()
        )
    )


async def queue_renewal(
    session: AsyncSession,
    order: Order,
    subscription: Subscription,
    trigger: PaymentTrigger,
) -> None:
    origin = await subscription_origin(session, subscription)
    if (
        origin is None
        or not payable(order, subscription)
        or subscription.payment_method_id != origin.id
        or await PaymentRepository.from_session(session).has_unresolved_or_paid_order(
            order.id
        )
    ):
        raise NotPermitted("Mercado Pago renewal unavailable.")
    method = await PaymentMethodRepository.from_session(session).get_by_id(origin.id)
    saved = await ChargeRepository.from_session(session).for_checkout(origin.id)
    if (
        not method
        or method.processor != PaymentProcessor.mercadopago
        or method.customer_id != order.customer_id
        or not saved
        or saved.payment.processor != PaymentProcessor.mercadopago
        or saved.connection.organization_id != order.organization_id
        or saved.connection.is_deleted
        or saved.customer_id != order.customer_id
        or saved.connection_id != origin.mercadopago_connection_id
        or saved.profile is None
        or not saved.remote_customer_id
        or not saved.consented_at
        or not saved.connection.enabled
        or not automatic_payments(saved.connection)
    ):
        raise NotPermitted("Mercado Pago subscription card unavailable.")
    reference = uuid4()
    payment = Payment(
        id=reference,
        processor=PaymentProcessor.mercadopago,
        processor_id=f"mercadopago:requested:{reference}",
        status=PaymentStatus.pending,
        trigger=trigger,
        order=order,
        organization=order.organization,
        amount=order.due_amount,
        currency=order.currency,
        method="card",
        method_metadata=saved.payment.method_metadata,
    )
    charge = MercadoPagoCharge(
        id=reference,
        payment=payment,
        connection=saved.connection,
        connection_id=saved.connection_id,
        customer_id=order.customer_id,
        remote_customer_id=saved.remote_customer_id,
        consented_at=saved.consented_at,
    )
    charge.profile = await EncryptedString.encrypt(
        await saved.profile.decrypt(id=saved.binding),
        context={**PROFILE, "id": charge.binding},
    )
    order.payment_processor_metadata = {
        "processor": "mercadopago",
        "intent_status": "processing",
    }
    await ChargeRepository.from_session(session).create(charge, flush=True)
    enqueue_job("mercadopago.dispatch", reference)
