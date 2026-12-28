import uuid

import pytest
from httpx2 import AsyncClient

from polar.models import Organization
from polar.models.user_organization import OrganizationRole, UserOrganization
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture


@pytest.mark.anyio
class TestPolicyGuardUpdateOrganization:
    """Test PolicyGuard behavior on PATCH /organizations/{id}."""

    @pytest.mark.auth(AuthSubjectFixture(subject="platform"))
    async def test_platform_can_update_only_owned_organizations(
        self,
        client: AsyncClient,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        response = await client.patch(
            f"/v1/organizations/{organization.id}", json={"name": "Updated"}
        )
        assert response.status_code == 200
        response = await client.patch(
            f"/v1/organizations/{organization_second.id}", json={"name": "Updated"}
        )
        assert response.status_code == 404

    async def test_anonymous_returns_401(self, client: AsyncClient) -> None:
        response = await client.patch(f"/v1/organizations/{uuid.uuid4()}", json={})
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_non_admin_returns_403_with_message(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        user_organization.role = OrganizationRole.member
        await save_fixture(user_organization)

        response = await client.patch(
            f"/v1/organizations/{organization.id}", json={"name": "Updated"}
        )
        assert response.status_code == 403
        assert (
            response.json()["detail"]
            == "You don't have permission to manage the organization"
        )


@pytest.mark.anyio
class TestPolicyGuardDeleteOrganization:
    """Test PolicyGuard behavior on DELETE /organizations/{id}."""

    async def test_anonymous_returns_401(self, client: AsyncClient) -> None:
        response = await client.delete(f"/v1/organizations/{uuid.uuid4()}")
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_non_member_returns_404(
        self,
        client: AsyncClient,
        organization: Organization,
    ) -> None:
        response = await client.delete(f"/v1/organizations/{organization.id}")
        assert response.status_code == 404

    @pytest.mark.auth
    async def test_non_admin_returns_403_with_message(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        user_organization.role = OrganizationRole.member
        await save_fixture(user_organization)

        response = await client.delete(f"/v1/organizations/{organization.id}")
        assert response.status_code == 403
        assert (
            response.json()["detail"]
            == "You don't have permission to manage the organization"
        )


@pytest.mark.anyio
class TestPolicyGuardInviteMember:
    """Test PolicyGuard behavior on POST /organizations/{id}/members/invite."""

    async def test_anonymous_returns_401(self, client: AsyncClient) -> None:
        response = await client.post(
            f"/v1/organizations/{uuid.uuid4()}/members/invite",
            json={"email": "test@example.com"},
        )
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_non_member_returns_404(
        self,
        client: AsyncClient,
        organization: Organization,
    ) -> None:
        response = await client.post(
            f"/v1/organizations/{organization.id}/members/invite",
            json={"email": "test@example.com"},
        )
        assert response.status_code == 404

    @pytest.mark.auth
    async def test_non_admin_returns_403(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        user_organization.role = OrganizationRole.member
        await save_fixture(user_organization)

        response = await client.post(
            f"/v1/organizations/{organization.id}/members/invite",
            json={"email": "newmember@example.com"},
        )
        assert response.status_code == 403
        assert (
            response.json()["detail"] == "You don't have permission to manage members"
        )


@pytest.mark.anyio
class TestPolicyGuardRemoveMember:
    """Test PolicyGuard behavior on DELETE /organizations/{id}/members/{user_id}."""

    async def test_anonymous_returns_401(self, client: AsyncClient) -> None:
        response = await client.delete(
            f"/v1/organizations/{uuid.uuid4()}/members/{uuid.uuid4()}"
        )
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_non_admin_returns_404(
        self,
        client: AsyncClient,
        organization: Organization,
    ) -> None:
        response = await client.delete(
            f"/v1/organizations/{organization.id}/members/{uuid.uuid4()}"
        )
        assert response.status_code == 404
