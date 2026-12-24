from uuid import UUID

from dramatiq import Retry

from polar.checkout.repository import CheckoutRepository
from polar.checkout.service import checkout as checkout_service
from polar.enums import PaymentProcessor
from polar.exceptions import PolarTaskError
from polar.models import Payment
from polar.models.checkout import CheckoutStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession

from .card import AsaasPayment, AsaasSandboxCards
from .service import asaas_connection as asaas_connection_service


def record_settlement(payment: Payment, charge: AsaasPayment) -> None:
    metadata = {**payment.processor_metadata, "status": charge.status}
    if charge.netValue is not None:
        net = int(charge.netValue * 100)
        metadata.update(net_amount=net, fee_amount=payment.amount - net)
    payment.processor_metadata = metadata


async def reconcile_card(
    session: AsyncSession,
    checkout_id: UUID,
    *,
    payment_id: str | None,
    customer_id: str | None = None,
    connection_id: UUID | None = None,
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
        checkout.payment_processor != PaymentProcessor.asaas
        or not checkout.supports_asaas_card
        or not checkout.is_payment_required
        or checkout.customer_id is None
    ):
        return

    metadata = checkout.payment_processor_metadata
    expected_id = metadata.get("asaas_payment_id")
    if expected_id and payment_id and expected_id != payment_id:
        return
    key = await asaas_connection_service.get_checkout_key(
        session, checkout, reconcile=True
    )
    cards = AsaasSandboxCards(checkout.organization_id, key)
    async with cards.client:
        expected_customer = metadata.get("asaas_customer_id", customer_id)
        if expected_customer is None:
            # Sessions created before the webhook rollout did not pin a customer ID.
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

    payments = PaymentRepository.from_session(session)
    if settled:
        payment = await payments.get_by_processor_id(PaymentProcessor.asaas, charge.id)
        if payment is None or payment.checkout_id != checkout.id:
            raise PolarTaskError("Asaas payment does not belong to this checkout")
        if not charge.deleted and charge.status in {"CONFIRMED", "RECEIVED"}:
            record_settlement(payment, charge)
        return

    if charge.deleted or charge.status in {
        "CANCELED",
        "CANCELLED",
        "REPROVED_BY_RISK_ANALYSIS",
        "REFUNDED",
    }:
        # A persisted charge owns this reference, so a retry needs a new checkout.
        await checkout_service.handle_failure(session, checkout, reopen=False)
        return
    if charge.status in {"PENDING", "AWAITING_RISK_ANALYSIS", "AUTHORIZED"}:
        if connection_id is None:
            raise Retry()
        return
    if charge.status not in {"CONFIRMED", "RECEIVED"} or charge.creditCard is None:
        raise PolarTaskError("Asaas card payment not confirmed")

    payment = await payments.create(
        Payment(
            processor=PaymentProcessor.asaas,
            processor_id=charge.id,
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
