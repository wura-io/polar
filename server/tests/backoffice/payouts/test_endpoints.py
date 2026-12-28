import re
from collections.abc import AsyncGenerator

import httpx2
import pytest

from polar.backoffice.app import app as backoffice_app
from polar.backoffice.dependencies import get_admin
from polar.enums import PayoutAccountType
from polar.models import Account, Organization, User
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.payout import PayoutStatus
from polar.postgres import AsyncSession, get_db_read_session, get_db_session
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_payout, create_payout_account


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
    async def test_status_filter_keeps_selected_status(
        self, backoffice_client: httpx2.AsyncClient
    ) -> None:
        response = await backoffice_client.get(
            "/payouts/", params={"status": PayoutStatus.pending.value}
        )

        assert response.status_code == 200
        assert re.search(
            r'<option(?=[^>]*value="pending")(?=[^>]*selected)[^>]*>\s*Pending\s*</option>',
            response.text,
        )


@pytest.mark.anyio
class TestLegacyActions:
    async def test_admin_cannot_restore_payout_capability(
        self, backoffice_client: httpx2.AsyncClient, organization: Organization
    ) -> None:
        response = await backoffice_client.post(
            f"/organizations/{organization.id}/capabilities/payouts",
            params={"value": "true"},
            data={"reason": "Legacy override"},
        )
        assert response.status_code == 404

    @pytest.mark.parametrize(
        ("processor", "status", "action"),
        [
            (PayoutAccountType.stripe, PayoutStatus.pending, "retry"),
            (PayoutAccountType.manual, PayoutStatus.pending, "mark-paid"),
            (PayoutAccountType.stripe, PayoutStatus.held, "release-held-payout"),
            (PayoutAccountType.stripe, PayoutStatus.held, "cancel"),
        ],
    )
    async def test_only_history_is_available(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        account: Account,
        user: User,
        processor: PayoutAccountType,
        status: PayoutStatus,
        action: str,
    ) -> None:
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=processor
        )
        payout = await create_payout(
            save_fixture, account=account, payout_account=payout_account, status=status
        )
        path = f"/payouts/{payout.id}"
        history = await backoffice_client.get(path)
        assert history.status_code == 200
        assert f"{path}/{action}" not in history.text
        response = await backoffice_client.post(f"{path}/{action}")
        assert response.status_code == 404
