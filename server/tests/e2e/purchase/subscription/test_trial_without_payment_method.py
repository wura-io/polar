"""Cardless trials grant access without authorising a payment."""

import pytest
from httpx2 import AsyncClient

from polar.enums import SubscriptionRecurringInterval
from polar.kit.db.postgres import AsyncSession
from polar.kit.trial import TrialInterval
from polar.models import Organization, Product
from tests.e2e.conftest import E2E_AUTH
from tests.e2e.infra import DrainFn
from tests.e2e.purchase.conftest import BUYER_EMAIL, BUYER_NAME
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_product


@pytest.fixture
async def cardless_trial_product(
    save_fixture: SaveFixture, organization: Organization
) -> Product:
    return await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=SubscriptionRecurringInterval.month,
        name="E2E Cardless Trial Plan",
        prices=[(1500, "usd")],
        trial_interval=TrialInterval.day,
        trial_interval_count=14,
        trial_payment_setup_required=False,
    )


@pytest.mark.anyio
class TestSubscriptionTrialWithoutPaymentMethod:
    @E2E_AUTH
    async def test_cardless_trial_without_a_payment_connection(
        self,
        client: AsyncClient,
        session: AsyncSession,
        drain: DrainFn,
        cardless_trial_product: Product,
    ) -> None:
        response = await client.post(
            "/v1/checkouts/", json={"products": [str(cardless_trial_product.id)]}
        )
        assert response.status_code == 201, response.text
        checkout = response.json()
        assert checkout["trial_end"] is not None
        assert checkout["is_payment_form_required"] is False
        assert checkout["is_payment_setup_required"] is False
        await drain()

        response = await client.post(
            f"/v1/checkouts/client/{checkout['client_secret']}/confirm",
            json={"customer_email": BUYER_EMAIL, "customer_name": BUYER_NAME},
        )
        assert response.status_code == 200, response.text
        confirmed = response.json()
        await drain()
        response = await client.get("/v1/subscriptions/")
        assert response.status_code == 200
        (subscription,) = response.json()["items"]
        assert subscription["status"] == "trialing"
        assert subscription["trial_end"] == confirmed["trial_end"]
        orders = await client.get("/v1/orders/")
        assert orders.status_code == 200
        assert all(order["total_amount"] == 0 for order in orders.json()["items"])
