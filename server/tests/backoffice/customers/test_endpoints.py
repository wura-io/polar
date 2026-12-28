import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import httpx2
import pytest

from polar.backoffice.app import app as backoffice_app
from polar.backoffice.dependencies import get_admin
from polar.customer.service import customer as customer_service
from polar.member_session.service import member_session as member_session_service
from polar.models import Customer, Member, Organization
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.customer import CustomerType
from polar.postgres import AsyncSession, get_db_read_session, get_db_session
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_customer,
)


@pytest.fixture
async def backoffice_client(
    session: AsyncSession, backoffice_user_session: BackofficeUserSession
) -> AsyncGenerator[httpx2.AsyncClient]:
    backoffice_app.dependency_overrides[get_db_session] = lambda: session
    backoffice_app.dependency_overrides[get_db_read_session] = lambda: session
    backoffice_app.dependency_overrides[get_admin] = lambda: backoffice_user_session
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=backoffice_app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        backoffice_app.dependency_overrides.pop(get_db_session, None)
        backoffice_app.dependency_overrides.pop(get_db_read_session, None)
        backoffice_app.dependency_overrides.pop(get_admin, None)


@pytest.mark.anyio
class TestList:
    async def test_paginates_without_total_count(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        created_at = datetime.now(UTC) - timedelta(days=1)
        for index in range(3):
            await create_customer(
                save_fixture,
                organization=organization,
                email=f"customer-{index}@example.com",
                created_at=created_at + timedelta(minutes=index),
            )

        first_page = await backoffice_client.get(
            "/customers/", params={"limit": 2, "page": 1}
        )

        assert first_page.status_code == 200
        first_page_text = re.sub(r"<[^>]+>", "", first_page.text)
        assert "Showing 1 to 2" in first_page_text
        assert "entries" not in first_page_text
        assert "customer-2@example.com" in first_page.text
        assert "customer-0@example.com" not in first_page.text
        assert "page=2" in first_page.text

        second_page = await backoffice_client.get(
            "/customers/", params={"limit": 2, "page": 2}
        )

        assert second_page.status_code == 200
        second_page_text = re.sub(r"<[^>]+>", "", second_page.text)
        assert "Showing 3 to 3" in second_page_text
        assert "customer-0@example.com" in second_page.text
        assert "page=3" not in second_page.text

    async def test_query_by_organization_id(
        self,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
        customer: Customer,
        customer_organization_second: Customer,
    ) -> None:
        response = await backoffice_client.get(
            "/customers/", params={"query": str(organization.id)}
        )

        assert response.status_code == 200
        assert str(customer.id) in response.text
        assert str(customer_organization_second.id) not in response.text


@pytest.mark.anyio
class TestRestoreCustomer:
    async def test_no_historical_owner(
        self,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        customer: Customer,
    ) -> None:
        await customer_service.delete(session, customer)
        await session.flush()

        response = await backoffice_client.post(f"/customers/{customer.id}/restore")

        assert response.status_code == 307
        await session.flush()
        await session.refresh(customer)
        assert customer.deleted_at is None
        assert customer.owner is None

    @pytest.mark.parametrize(
        "customer_type", [CustomerType.individual, CustomerType.team]
    )
    async def test_restores_original_owner(
        self,
        customer_type: CustomerType,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        customer: Customer,
        member_owner: Member,
        member_second: Member,
    ) -> None:
        if customer_type == CustomerType.team:
            customer.type = CustomerType.team
            customer.email = None
        token, _ = await member_session_service.create_member_session(
            session, member_owner
        )
        await customer_service.delete(session, customer)
        await session.flush()
        assert member_owner.deleted_at is not None

        preview = await backoffice_client.get(f"/customers/{customer.id}/restore")
        assert member_owner.is_deleted

        response = await backoffice_client.post(
            f"/customers/{customer.id}/restore", headers={"HX-Request": "true"}
        )

        assert response.status_code == 200
        assert response.headers["HX-Redirect"].endswith(f"/customers/{customer.id}")
        await session.flush()
        await session.refresh(customer)
        await session.refresh(member_second)
        assert customer.deleted_at is None
        assert customer.owner == member_owner
        assert "The owner will be restored" in preview.text
        assert member_second.deleted_at is not None
        assert await member_session_service.get_by_token(session, token) is None
        new_token, _ = await member_session_service.create_member_session(
            session, member_owner
        )
        assert await member_session_service.get_by_token(session, new_token) is not None

    @pytest.mark.parametrize(
        "anonymize", [True, False], ids=["anonymized", "email_changed"]
    )
    async def test_keeps_unverified_owner_deleted(
        self,
        anonymize: bool,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        customer: Customer,
        member_owner: Member,
    ) -> None:
        if not anonymize:
            customer.email = "changed@example.com"
        await customer_service.delete(session, customer, anonymize=anonymize)
        await session.flush()

        preview = await backoffice_client.get(f"/customers/{customer.id}/restore")

        response = await backoffice_client.post(f"/customers/{customer.id}/restore")

        assert response.status_code == 307
        await session.flush()
        await session.refresh(customer)
        assert customer.deleted_at is None
        assert customer.owner is None
        assert "restored without an owner" in preview.text
