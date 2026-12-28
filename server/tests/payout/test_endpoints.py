import uuid

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient

from polar.models import Organization, Payout, User, UserOrganization
from polar.models.transaction import TransactionType
from polar.models.user_organization import OrganizationRole
from polar.postgres import AsyncSession, get_db_sessionmaker
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_account,
    create_payout,
    create_payout_account,
)
from tests.transaction.conftest import create_transaction


@pytest.fixture
async def payout_organization_second(
    save_fixture: SaveFixture,
    organization_second: Organization,
    user_second: User,
) -> Payout:
    account = await create_account(save_fixture, user_second)
    organization_second.account = account
    await save_fixture(organization_second)
    payout_account = await create_payout_account(
        save_fixture, organization_second, user_second
    )
    transaction = await create_transaction(
        save_fixture, account=account, type=TransactionType.payout
    )
    return await create_payout(
        save_fixture,
        account=account,
        payout_account=payout_account,
        transaction=transaction,
    )


@pytest.mark.anyio
class TestList:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get("/v1/payouts/")

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_does_not_see_other_organization_payouts(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        payout_organization_second: Payout,
    ) -> None:
        response = await client.get("/v1/payouts/")

        assert response.status_code == 200
        json = response.json()
        assert json["pagination"]["total_count"] == 0


@pytest.mark.anyio
class TestGetEstimate:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get(
            "/v1/payouts/estimate", params={"organization_id": str(uuid.uuid4())}
        )

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_not_organization_member(
        self,
        client: AsyncClient,
        organization_second: Organization,
    ) -> None:
        response = await client.get(
            "/v1/payouts/estimate",
            params={"organization_id": str(organization_second.id)},
        )

        assert response.status_code == 404


@pytest.mark.anyio
class TestGetCSV:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get(f"/v1/payouts/{uuid.uuid4()}/csv")

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_cannot_access_other_organization_payout(
        self,
        app: FastAPI,
        client: AsyncClient,
        user_organization: UserOrganization,
        payout_organization_second: Payout,
    ) -> None:
        # The CSV endpoint depends on `get_db_sessionmaker`, which the test
        # harness doesn't provide. The authz check raises before the
        # sessionmaker is used, so a stub override is sufficient to let the
        # dependency resolve.
        app.dependency_overrides[get_db_sessionmaker] = lambda: None
        try:
            response = await client.get(
                f"/v1/payouts/{payout_organization_second.id}/csv"
            )
        finally:
            app.dependency_overrides.pop(get_db_sessionmaker)

        assert response.status_code == 404


@pytest.mark.anyio
class TestGenerateInvoice:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.post(f"/v1/payouts/{uuid.uuid4()}/invoice", json={})

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_cannot_access_other_organization_payout(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        payout_organization_second: Payout,
    ) -> None:
        response = await client.post(
            f"/v1/payouts/{payout_organization_second.id}/invoice",
            json={"invoice_number": "INV-001"},
        )

        assert response.status_code == 404


@pytest.mark.anyio
class TestGetInvoice:
    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.get(f"/v1/payouts/{uuid.uuid4()}/invoice")

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_user_cannot_access_other_organization_payout(
        self,
        client: AsyncClient,
        user_organization: UserOrganization,
        payout_organization_second: Payout,
    ) -> None:
        response = await client.get(
            f"/v1/payouts/{payout_organization_second.id}/invoice"
        )

        assert response.status_code == 404


@pytest.mark.anyio
class TestCreate:
    @pytest.mark.auth
    async def test_finance_reader_cannot_manage_withdrawals(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        user_organization: UserOrganization,
    ) -> None:
        user_organization.role = OrganizationRole.finance
        await save_fixture(user_organization)
        params = {"organization_id": str(user_organization.organization_id)}

        estimate = await client.get("/v1/payouts/estimate", params=params)
        assert estimate.status_code == 403
        response = await client.post("/v1/payouts/", json=params)
        assert response.status_code == 403

    async def test_anonymous(self, client: AsyncClient) -> None:
        response = await client.post("/v1/payouts/", json={})

        assert response.status_code == 401

    @pytest.mark.auth
    async def test_not_existing_organization(self, client: AsyncClient) -> None:
        response = await client.post(
            "/v1/payouts/", json={"organization_id": str(uuid.uuid4())}
        )

        assert response.status_code == 404

    @pytest.mark.auth
    async def test_not_permitted(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        client: AsyncClient,
        organization: Organization,
        user_second: User,
    ) -> None:
        organization.account = await create_account(save_fixture, user_second)
        await save_fixture(organization)

        response = await client.post(
            "/v1/payouts/", json={"organization_id": str(organization.id)}
        )
        assert response.status_code == 404
