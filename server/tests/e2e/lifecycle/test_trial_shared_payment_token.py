"""A shared token alone cannot authorize a trial on a paid plan."""

from datetime import UTC, datetime

import pytest
import time_machine
from httpx2 import AsyncClient

from polar.enums import SubscriptionRecurringInterval
from polar.kit.trial import TrialInterval
from polar.models import Organization, Product
from tests.e2e.infra import DrainFn, SchedulerSimulator
from tests.e2e.purchase.conftest import BILLING_ADDRESS, BUYER_EMAIL, BUYER_NAME
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_product

TRIAL_START = datetime(2026, 4, 8, 12, 0, 0, tzinfo=UTC)
TRIAL_END = datetime(2026, 4, 15, 12, 0, 0, tzinfo=UTC)
PRICE_AMOUNT = 2900
TOKEN_ID = "spt_e2e_trial"


@pytest.fixture
async def trial_product(
    save_fixture: SaveFixture, organization: Organization
) -> Product:
    return await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=SubscriptionRecurringInterval.month,
        trial_interval=TrialInterval.week,
        trial_interval_count=1,
        prices=[(PRICE_AMOUNT, "usd")],
    )


@pytest.mark.anyio
class TestTrialSharedPaymentToken:
    @pytest.mark.auth
    async def test_shared_token_is_not_a_direct_connection(
        self,
        client: AsyncClient,
        drain: DrainFn,
        scheduler_sim: SchedulerSimulator,
        trial_product: Product,
    ) -> None:
        with time_machine.travel(TRIAL_START, tick=False):
            response = await client.post(
                "/v1/checkouts/", json={"products": [str(trial_product.id)]}
            )
            assert response.status_code == 201, response.text
            await drain()

            response = await client.post(
                f"/v1/checkouts/client/{response.json()['client_secret']}/confirm",
                headers={"Polar-Version": "2027-01"},
                json={
                    "shared_payment_token_id": TOKEN_ID,
                    "customer_name": BUYER_NAME,
                    "customer_email": BUYER_EMAIL,
                    "customer_billing_address": BILLING_ADDRESS,
                },
            )
            assert response.status_code == 403, response.text
            assert response.json()["error"] == "PaymentNotReady"
            await drain()
        with time_machine.travel(TRIAL_END, tick=False):
            assert await scheduler_sim.get_due_count() == 0
