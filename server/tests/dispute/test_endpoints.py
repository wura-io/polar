import uuid
from datetime import datetime, timedelta

import pytest
from httpx2 import AsyncClient

from polar.kit.utils import utc_now
from polar.models import Customer, Dispute, Organization, Product, UserOrganization
from polar.version import V2026_10, V2027_01
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_dispute,
    create_dispute_case,
    create_order,
    create_payment,
)


@pytest.fixture
async def dispute_organization_second(
    save_fixture: SaveFixture,
    product_organization_second: Product,
    customer_organization_second: Customer,
) -> Dispute:
    order = await create_order(
        save_fixture,
        product=product_organization_second,
        customer=customer_organization_second,
    )
    payment = await create_payment(
        save_fixture,
        customer_organization_second.organization,
        order=order,
    )
    return await create_dispute(save_fixture, order, payment)


@pytest.fixture
async def dispute(
    save_fixture: SaveFixture,
    product: Product,
    customer: Customer,
) -> Dispute:
    order = await create_order(save_fixture, product=product, customer=customer)
    payment = await create_payment(save_fixture, customer.organization, order=order)
    return await create_dispute(save_fixture, order, payment)


@pytest.mark.anyio
class TestListDisputes:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get("/v1/disputes/")

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_does_not_see_other_organization_disputes(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        dispute_organization_second: Dispute,
    ) -> None:
        response = await client.get("/v1/disputes/")

        assert response.status_code == 200
        json = response.json()
        assert json["pagination"]["total_count"] == 0

    @pytest.mark.auth
    async def test_user_sees_own_dispute_with_customer(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        dispute: Dispute,
        customer: Customer,
    ) -> None:
        response = await client.get("/v1/disputes/")

        assert response.status_code == 200
        json = response.json()
        assert json["pagination"]["total_count"] == 1
        item = json["items"][0]
        assert item["id"] == str(dispute.id)
        assert item["customer"]["id"] == str(customer.id)
        assert item["customer"]["email"] == customer.email


@pytest.mark.anyio
class TestGetDispute:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get(f"/v1/disputes/{uuid.uuid4()}")

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_cannot_access_other_organization_dispute(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        dispute_organization_second: Dispute,
    ) -> None:
        response = await client.get(f"/v1/disputes/{dispute_organization_second.id}")

        assert response.status_code == 404

    @pytest.mark.auth
    async def test_case_id_present_when_case_exists(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
        product: Product,
        user_organization: UserOrganization,
    ) -> None:
        case = await create_dispute_case(save_fixture, organization, customer, product)

        response = await client.get(f"/v1/disputes/{case.dispute_id}")

        assert response.status_code == 200
        assert response.json()["case_id"] == str(case.id)

    @pytest.mark.auth
    async def test_case_id_null_without_case(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
        product: Product,
        user_organization: UserOrganization,
    ) -> None:
        order = await create_order(save_fixture, customer=customer, product=product)
        payment = await create_payment(save_fixture, organization, order=order)
        dispute = await create_dispute(save_fixture, order, payment)

        response = await client.get(f"/v1/disputes/{dispute.id}")

        assert response.status_code == 200
        assert response.json()["case_id"] is None

    @pytest.mark.auth
    async def test_user_gets_own_dispute_with_customer(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        dispute: Dispute,
        customer: Customer,
    ) -> None:
        response = await client.get(f"/v1/disputes/{dispute.id}")

        assert response.status_code == 200
        json = response.json()
        assert json["id"] == str(dispute.id)
        assert json["customer"]["id"] == str(customer.id)
        assert json["customer"]["email"] == customer.email

    @pytest.mark.auth
    @pytest.mark.parametrize(
        ("due_in", "expected_due_in", "expected_past_due"),
        [
            (timedelta(days=10), timedelta(days=7), False),
            (timedelta(days=1), timedelta(days=-2), True),
        ],
    )
    async def test_evidence_due_by_leaves_review_margin(
        self,
        due_in: timedelta,
        expected_due_in: timedelta,
        expected_past_due: bool,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
        product: Product,
        user_organization: UserOrganization,
    ) -> None:
        now = utc_now()
        order = await create_order(save_fixture, customer=customer, product=product)
        payment = await create_payment(save_fixture, organization, order=order)
        dispute = await create_dispute(
            save_fixture, order, payment, evidence_due_by=now + due_in
        )

        response = await client.get(f"/v1/disputes/{dispute.id}")

        assert response.status_code == 200
        json = response.json()
        assert datetime.fromisoformat(json["evidence_due_by"]) == now + expected_due_in
        assert json["past_due"] is expected_past_due

    @pytest.mark.auth
    @pytest.mark.api_version(V2027_01)
    @pytest.mark.parametrize(
        ("reason", "expected_first_field"),
        [
            ("subscription_canceled", "cancellation_policy"),
            ("fraudulent", "customer_purchase_ip"),
            ("general", "customer_communication"),
            (None, "customer_communication"),
        ],
    )
    async def test_evidence_requirements_follow_reason(
        self,
        reason: str | None,
        expected_first_field: str,
        client: AsyncClient,
        save_fixture: SaveFixture,
        user_organization: UserOrganization,
        dispute: Dispute,
    ) -> None:
        dispute.reason = reason
        await save_fixture(dispute)

        response = await client.get(f"/v1/disputes/{dispute.id}")

        assert response.status_code == 200
        requirements = response.json()["evidence_requirements"]
        assert requirements[0]["field"] == expected_first_field
        assert requirements[-1] == {
            "field": "uncategorized_file",
            "kind": "file",
            "source": "merchant",
        }

    @pytest.mark.auth
    @pytest.mark.api_version(V2026_10)
    async def test_evidence_requirements_hidden_before_2027_01(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        dispute: Dispute,
    ) -> None:
        response = await client.get(f"/v1/disputes/{dispute.id}")

        assert response.status_code == 200
        assert "evidence_requirements" not in response.json()
