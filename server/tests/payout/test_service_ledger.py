from datetime import timedelta
from functools import partial

import pytest
from httpx2 import AsyncClient

from polar.kit.utils import utc_now
from polar.models import Account, Organization, User, UserOrganization
from polar.models.organization import STATUS_CAPABILITIES, OrganizationStatus
from polar.payout.repository import PayoutRepository
from polar.postgres import AsyncSession
from polar.transaction.service.transaction import transaction as transaction_service
from tests.fixtures import random_objects as ro
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_payout_account

ten_days_ago = utc_now() - timedelta(days=10)
create_payment_transaction = partial(
    ro.create_payment_transaction, amount=10000, created_at=ten_days_ago
)
create_balance_transaction = partial(
    ro.create_balance_transaction, amount=10000, created_at=ten_days_ago
)


@pytest.mark.anyio
class TestWithdrawalDisabled:
    @pytest.mark.auth
    @pytest.mark.parametrize(
        "status", [OrganizationStatus.ACTIVE, OrganizationStatus.REVIEW]
    )
    async def test_legacy_grant_cannot_reserve_funds(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        account: Account,
        user: User,
        user_organization: UserOrganization,
        status: OrganizationStatus,
    ) -> None:
        organization.status = status
        organization.capabilities = {**STATUS_CAPABILITIES[status], "payouts": True}
        await create_payout_account(save_fixture, organization, user)
        payment = await create_payment_transaction(save_fixture)
        await create_balance_transaction(
            save_fixture, account=account, payment_transaction=payment
        )

        response = await client.get(f"/v1/organizations/{organization.id}")
        assert response.status_code == 200
        assert response.json()["capabilities"]["payouts"] is False
        params = {"organization_id": str(organization.id)}
        estimate = await client.get("/v1/payouts/estimate", params=params)
        assert estimate.status_code == 410
        withdrawal = await client.post("/v1/payouts/", json=params)
        assert withdrawal.status_code == 410
        assert withdrawal.json()["error"] == "ResourceUnavailable"

        repository = PayoutRepository.from_session(session)
        assert await repository.count(repository.get_base_statement()) == 0
        summary = await transaction_service.get_summary(session, account)
        assert summary.available_balance.amount == 10000
