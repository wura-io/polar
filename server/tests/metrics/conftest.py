from typing import Any

from polar.event.system import SystemEvent
from polar.models import Customer, Event, Order, Organization, Product, Subscription
from polar.models.event import EventSource
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_event, create_payment


async def create_events_for_fixtures(
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
    products: dict[str, Product],
    subscriptions: dict[str, Subscription],
    orders: dict[str, Order],
) -> list[Event]:
    """Create Events corresponding to orders/subscriptions."""
    events: list[Event] = []

    for sub in subscriptions.values():
        product = next((p for p in products.values() if p.id == sub.product_id), None)
        if product is None:
            continue

        metadata: dict[str, Any] = {
            "subscription_id": str(sub.id),
            "product_id": str(product.id),
            "customer_id": str(customer.id),
            "started_at": sub.started_at.isoformat(),
            "recurring_interval": (
                product.recurring_interval.value if product.recurring_interval else None
            ),
            "recurring_interval_count": 1,
        }

        ev = await create_event(
            save_fixture,
            organization=organization,
            customer=customer,
            source=EventSource.system,
            name=SystemEvent.subscription_created.value,
            timestamp=sub.started_at,
            metadata=metadata,
        )
        events.append(ev)

        if sub.canceled_at and sub.ends_at:
            cancel_metadata: dict[str, Any] = {
                "subscription_id": str(sub.id),
                "canceled_at": sub.canceled_at.isoformat(),
                "ends_at": sub.ends_at.isoformat(),
            }
            if sub.customer_cancellation_reason:
                cancel_metadata["customer_cancellation_reason"] = (
                    sub.customer_cancellation_reason.value
                )
            ev = await create_event(
                save_fixture,
                organization=organization,
                customer=customer,
                source=EventSource.system,
                name=SystemEvent.subscription_canceled.value,
                timestamp=sub.canceled_at,
                metadata=cancel_metadata,
            )
            events.append(ev)

    for order in orders.values():
        if not order.paid:
            continue
        product = next((p for p in products.values() if p.id == order.product_id), None)

        paid_metadata: dict[str, Any] = {
            "order_id": str(order.id),
            "product_id": str(order.product_id),
            "amount": order.net_amount,
            "currency": "usd",
        }
        if order.subscription_id:
            paid_metadata["subscription_id"] = str(order.subscription_id)
        if product is not None:
            paid_metadata["billing_type"] = product.billing_type.value
        ev = await create_event(
            save_fixture,
            organization=organization,
            customer=customer,
            source=EventSource.system,
            name=SystemEvent.order_paid.value,
            timestamp=order.created_at,
            metadata=paid_metadata,
        )
        events.append(ev)

        payment = await create_payment(
            save_fixture,
            organization,
            order=order,
            amount=order.net_amount,
            currency=order.currency,
            created_at=order.created_at,
        )
        payment.confirmed_at = order.created_at
        payment.processor_metadata = {"fee_amount": 0}
        await save_fixture(payment)

    return events
