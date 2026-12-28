from polar.exceptions import PolarError

from .schemas import Attempt, Charge, Order, Payment, PaymentOrigin


class Mismatch(PolarError):
    def __init__(self) -> None:
        super().__init__("Conflicting Pagar.me payment evidence. Review required.", 409)


def verify_payment(attempt: Attempt, order: Order, charge: Charge) -> Payment:
    transaction = charge.last_transaction
    embedded = order.charges[0]
    sources = (embedded, charge)
    cycles = {c.recurrence_cycle for c in sources if c.recurrence_cycle is not None}
    origins = {c.payment_origin.charge_id for c in sources if c.payment_origin}
    if (
        charge.id != embedded.id
        or charge.code != order.code
        or (
            charge.order
            and (charge.order.id != order.id or charge.order.code != order.code)
        )
        or order.amount != attempt.amount
        or charge.amount != attempt.amount
        or order.currency != attempt.currency
        or charge.currency != attempt.currency
        or order.customer.id != attempt.card.customer_id
        or charge.customer.id != attempt.card.customer_id
        or charge.payment_method != "credit_card"
        or cycles != ({attempt.recurrence_cycle} if attempt.recurrence_cycle else set())
        or origins != ({attempt.origin.charge_id} if attempt.origin else set())
    ):
        raise Mismatch
    if transaction and (
        transaction.transaction_type != "credit_card"
        or transaction.amount != attempt.amount
        or (transaction.card and transaction.card.id != attempt.card.card_id)
    ):
        raise Mismatch

    if (
        order.closed
        and order.status == charge.status == "paid"
        and charge.paid_amount == attempt.amount
        and transaction
        and transaction.card
        and transaction.status == "captured"
        and transaction.success
    ):
        origin = attempt.origin
        if attempt.recurrence_cycle == "first":
            origin = PaymentOrigin(
                charge_id=charge.id, card=attempt.card, amount=attempt.amount
            )
        return Payment(
            order_id=order.id, charge_id=charge.id, status="paid", origin=origin
        )
    if not charge.paid_amount:
        if order.status == charge.status == "failed" and (
            not transaction
            or (
                not transaction.success
                and transaction.status in ("failed", "not_authorized")
            )
        ):
            return Payment(order_id=order.id, charge_id=charge.id, status="failed")
        if order.status == charge.status == "canceled" and (
            not transaction or transaction.status == "voided"
        ):
            return Payment(order_id=order.id, charge_id=charge.id, status="canceled")
        if order.status == "pending" and charge.status in ("pending", "processing"):
            return Payment(order_id=order.id, charge_id=charge.id, status="pending")
    return Payment(order_id=order.id, charge_id=charge.id, status="review")
