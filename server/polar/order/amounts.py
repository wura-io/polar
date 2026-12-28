from collections.abc import Sequence
from dataclasses import dataclass

from polar.models import Discount, OrderItem


@dataclass(frozen=True)
class OrderAmounts:
    """Monetary breakdown of an order: allocates no invoice number, touches no balance."""

    subtotal_amount: int
    discount_amount: int
    net_amount: int
    total_amount: int


def compute_order_amounts(
    items: Sequence[OrderItem],
    *,
    currency: str,
    discount: Discount | None,
) -> OrderAmounts:
    subtotal_amount = sum(item.amount for item in items)

    discount_amount = 0
    if discount is not None:
        # Discount only applies to cycle and meter items, as prorations
        # use "last month's" discount and so this month's discount
        # shouldn't apply to those.
        discountable_amount = sum(item.amount for item in items if item.discountable)
        discount_amount = discount.get_discount_amount(discountable_amount, currency)

    # Direct settlement has no wallet. Apply only the credit this invoice
    # consumes. The billing entry retains the unused portion.
    if subtotal_amount < discount_amount:
        for item in items:
            if not item.proration or item.amount >= 0:
                continue
            deferred = min(-item.amount, discount_amount - subtotal_amount)
            item.amount += deferred
            item.net_amount = item.amount
            subtotal_amount += deferred
            if subtotal_amount == discount_amount:
                break

    net_amount = subtotal_amount - discount_amount
    return OrderAmounts(
        subtotal_amount=subtotal_amount,
        discount_amount=discount_amount,
        net_amount=net_amount,
        total_amount=net_amount,
    )
