"""Canceling a metered trial must not bill its unconverted usage."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import time_machine
from httpx2 import AsyncClient
from sqlalchemy import select

from polar.auth.scope import Scope
from polar.enums import SubscriptionRecurringInterval
from polar.kit.db.postgres import AsyncSession
from polar.kit.trial import TrialInterval
from polar.models import Order, Organization, Product
from polar.reducer.service import reducer as reducer_service
from tests.e2e.infra import DrainFn, SchedulerSimulator
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    METER_TEST_EVENT,
    create_customer,
    create_meter,
    create_product,
    create_trialing_subscription,
)

TRIAL_START = datetime(2026, 4, 8, 12, 0, 0, tzinfo=UTC)
TRIAL_END = datetime(2026, 4, 15, 12, 0, 0, tzinfo=UTC)

UNIT_AMOUNT_CENTS = 2900  # $29 per metered unit
USAGE_UNITS = 4

# Needs `events:write` on top of the normal E2E scopes to call /v1/events/ingest.
_TRIAL_METERED_AUTH = pytest.mark.auth(
    AuthSubjectFixture(
        subject="user",
        scopes={
            Scope.checkouts_read,
            Scope.checkouts_write,
            Scope.orders_read,
            Scope.subscriptions_read,
            Scope.subscriptions_write,
            Scope.events_write,
        },
    )
)


@pytest.fixture
async def trial_metered_product(
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
) -> Product:
    """Metered product with a 1-week trial."""
    meter = await create_meter(save_fixture, organization=organization)
    await reducer_service.sync_meter(session, meter)
    return await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=SubscriptionRecurringInterval.month,
        trial_interval=TrialInterval.week,
        trial_interval_count=1,
        prices=[(meter, Decimal(UNIT_AMOUNT_CENTS), None, "usd")],
        name="Metered Trial Plan",
    )


@pytest.mark.anyio
class TestTrialMeteredCancel:
    @_TRIAL_METERED_AUTH
    async def test_canceling_metered_trial_does_not_charge_customer(
        self,
        client: AsyncClient,
        session: AsyncSession,
        drain: DrainFn,
        scheduler_sim: SchedulerSimulator,
        organization: Organization,
        save_fixture: SaveFixture,
        trial_metered_product: Product,
    ) -> None:
        with time_machine.travel(TRIAL_START, tick=False):
            customer = await create_customer(save_fixture, organization=organization)
            subscription = await create_trialing_subscription(
                save_fixture,
                customer=customer,
                product=trial_metered_product,
                trial_interval=TrialInterval.week,
            )
            subscription_id = str(subscription.id)

            response = await client.patch(
                f"/v1/subscriptions/{subscription_id}",
                json={"cancel_at_period_end": True},
            )
            assert response.status_code == 200, response.text
            sub_data = response.json()
            assert sub_data["status"] == "trialing"
            assert sub_data["cancel_at_period_end"] is True
            customer_id = sub_data["customer_id"]
            await drain(ignored_actors={"email.send"})

        # ── Ingest metered usage via the public API, once its bucket is closed ──
        with time_machine.travel(TRIAL_START + timedelta(minutes=10), tick=False):
            # Each event matches the meter (filter: name == METER_TEST_EVENT,
            # aggregation: count), so USAGE_UNITS events produce USAGE_UNITS
            # billable units.
            response = await client.post(
                "/v1/events/ingest",
                json={
                    "events": [
                        {
                            "name": METER_TEST_EVENT,
                            "customer_id": customer_id,
                            "organization_id": str(organization.id),
                            "timestamp": TRIAL_START.isoformat(),
                        }
                        for _ in range(USAGE_UNITS)
                    ]
                },
            )
            assert response.status_code == 200, response.text
            assert response.json()["inserted"] == USAGE_UNITS
            await drain(ignored_actors={"email.send"})

        # ── Trial end: scheduler fires `subscription.cycle` ──
        with time_machine.travel(TRIAL_END, tick=False):
            assert await scheduler_sim.get_due_count() == 1, (
                "Expected the trialing subscription to be due at trial_end"
            )

            # `email.send` relies on a native binary unavailable in some dev
            # environments; skip it — the payment path is what we care about.
            async def _drain(**_kwargs: object) -> object:
                return await drain(ignored_actors={"email.send"})

            await scheduler_sim.trigger_due_cycles(_drain)  # type: ignore[arg-type]

        # And no billable `subscription_cancel` order may exist.
        billable_cancel_orders = (
            (
                await session.execute(
                    select(Order).where(
                        Order.subscription_id == uuid.UUID(subscription_id),
                        Order.billing_reason == "subscription_cancel",
                        Order.net_amount > 0,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(billable_cancel_orders) == 0, (
            f"Expected no billable subscription_cancel order, got "
            f"{len(billable_cancel_orders)} "
            f"(amounts: {[o.net_amount for o in billable_cancel_orders]})."
        )
