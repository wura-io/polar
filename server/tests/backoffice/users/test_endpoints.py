from collections.abc import AsyncGenerator

import httpx2
import pytest
from sqlalchemy import select

from polar.backoffice.app import app as backoffice_app
from polar.backoffice.dependencies import get_admin
from polar.models import (
    Organization,
    OrganizationSSOConnection,
    User,
    UserOrganization,
)
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.organization_sso_connection import (
    OIDCAuthMethod,
    OrganizationSSOConnectionType,
)
from polar.models.user import OAuthPlatform
from polar.postgres import AsyncSession, get_db_session
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_oauth_account


@pytest.fixture
async def backoffice_client(
    session: AsyncSession, backoffice_user_session: BackofficeUserSession
) -> AsyncGenerator[httpx2.AsyncClient]:
    backoffice_app.dependency_overrides[get_db_session] = lambda: session
    backoffice_app.dependency_overrides[get_admin] = lambda: backoffice_user_session
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=backoffice_app),
            base_url="http://test",
        ) as client:
            yield client
    finally:
        backoffice_app.dependency_overrides.pop(get_db_session, None)
        backoffice_app.dependency_overrides.pop(get_admin, None)


@pytest.mark.anyio
class TestGet:
    async def test_shows_organizations_and_login_methods(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        user: User,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        user.first_name = "Ada"
        await save_fixture(user)
        await create_oauth_account(save_fixture, user, OAuthPlatform.github)
        await create_oauth_account(
            save_fixture, user, OAuthPlatform.github_repository_benefit
        )
        await save_fixture(
            OrganizationSSOConnection(
                organization=organization,
                type=OrganizationSSOConnectionType.oidc,
                configuration={
                    "issuer": "https://idp.example.com",
                    "client_id": "client",
                    "auth_method": OIDCAuthMethod.client_secret,
                    "authorization_parameters": {},
                },
            )
        )
        response = await backoffice_client.get(f"/users/{user.id}")

        assert response.status_code == 200
        assert str(organization.id) in response.text
        assert "Owner" in response.text
        assert "Email code, Github, Organization SSO" in response.text
        assert "foo@bar.com" in response.text


@pytest.mark.anyio
class TestDeleteUser:
    async def test_soft_delete_user(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        session: AsyncSession,
        user_second: User,
    ) -> None:
        response = await backoffice_client.post(
            f"/users/{user_second.id}/delete",
            data={"confirm": "true"},
        )

        # The users delete endpoint bare-returns (200) after add_toast; assert
        # the side effects.
        assert response.status_code == 200

        refreshed = (
            (await session.execute(select(User).where(User.id == user_second.id)))
            .unique()
            .scalar_one()
        )
        assert refreshed.deleted_at is not None
