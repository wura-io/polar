"""
E2E: One-time purchase — payment failure.

When a charge fails, no order should be created and the checkout
should return to open status so the customer can retry.
"""

from uuid import UUID

import pytest
from httpx2 import AsyncClient

from polar.discount.repository import DiscountRedemptionRepository
from polar.kit.db.postgres import AsyncSession
from polar.models import Organization, Product
from polar.models.discount import DiscountDuration, DiscountType
from tests.e2e.conftest import E2E_AUTH
from tests.e2e.infra import DrainFn
from tests.e2e.purchase.conftest import BILLING_ADDRESS, BUYER_EMAIL
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_discount


@pytest.mark.anyio
class TestPaymentFailure:
    @E2E_AUTH
    async def test_no_route_does_not_create_order_or_redeem_discount(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        drain: DrainFn,
        organization: Organization,
        one_time_product: Product,
    ) -> None:
        discount = await create_discount(
            save_fixture,
            type=DiscountType.percentage,
            basis_points=2000,
            duration=DiscountDuration.once,
            organization=organization,
            products=[one_time_product],
        )
        response = await client.post(
            "/v1/checkouts/",
            json={
                "products": [str(one_time_product.id)],
                "discount_id": str(discount.id),
            },
        )
        assert response.status_code == 201, response.text
        checkout_id = response.json()["id"]
        client_secret = response.json()["client_secret"]
        await drain()

        response = await client.post(
            f"/v1/checkouts/client/{client_secret}/confirm",
            json={
                "confirmation_token_id": "tok_test_confirm",
                "customer_email": BUYER_EMAIL,
                "customer_billing_address": BILLING_ADDRESS,
            },
        )
        assert response.status_code == 403, response.text
        assert response.json()["error"] == "PaymentNotReady"
        await drain()
        response = await client.get("/v1/orders/")
        assert response.status_code == 200
        assert response.json()["pagination"]["total_count"] == 0
        response = await client.get(f"/v1/checkouts/{checkout_id}")
        assert response.status_code == 200
        assert response.json()["status"] == "open"
        repository = DiscountRedemptionRepository.from_session(session)
        assert (
            await repository.get_one_or_none(
                repository.get_base_statement().where(
                    repository.model.checkout_id == UUID(checkout_id)
                )
            )
            is None
        )
