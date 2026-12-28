import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from pytest_mock import MockerFixture

from polar.backoffice.app import app as backoffice_app
from polar.backoffice.dependencies import get_admin
from polar.backoffice.notes.repository import BackofficeNoteRepository
from polar.kit.utils import utc_now
from polar.models import (
    BackofficeNote,
    BackofficeUser,
    Platform,
)
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.organization import Organization
from polar.models.user import User
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession, get_db_session
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_organization,
)


async def _notes(session: AsyncSession, organization: Organization) -> str:
    await session.flush()
    notes = await BackofficeNoteRepository.from_session(session).list_by_organization(
        organization.id
    )
    return "\n".join(note.body for note in notes)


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
class TestAddNote:
    async def test_shows_the_note_with_its_author_and_links(
        self,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
        backoffice_user: BackofficeUser,
    ) -> None:
        organization.internal_notes = "Earlier note"

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/add-note",
            data={
                "note": "See https://example.com/ticket_(1) (https://example.com/ticket)."
            },
        )
        assert response.status_code == 303

        page = await backoffice_client.get(f"/organizations/{organization.id}")
        assert backoffice_user.email in page.text
        assert 'href="https://example.com/ticket_(1)"' in page.text
        assert 'href="https://example.com/ticket"' in page.text
        assert "Earlier note" in page.text


@pytest.mark.anyio
class TestEditNote:
    async def test_author_can_edit_their_note(
        self,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        backoffice_user: BackofficeUser,
    ) -> None:
        note = BackofficeNote(
            organization=organization, author=backoffice_user, body="Typo here"
        )
        await save_fixture(note)

        page = await backoffice_client.get(f"/organizations/{organization.id}")
        assert f"/organizations/{organization.id}/notes/{note.id}/edit" in page.text

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/notes/{note.id}/edit",
            data={"note": "Fixed"},
        )
        assert response.status_code == 303
        assert await _notes(session, organization) == "Fixed"

        page = await backoffice_client.get(f"/organizations/{organization.id}")
        assert "edited" in page.text

    @pytest.mark.parametrize("author", ["someone_else", "system"])
    async def test_cannot_edit_other_notes(
        self,
        author: str,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        other = BackofficeUser(email=f"{uuid.uuid4()}@example.com")
        await save_fixture(other)
        note = BackofficeNote(
            organization=organization,
            author=other if author == "someone_else" else None,
            body="Not yours",
        )
        await save_fixture(note)

        page = await backoffice_client.get(f"/organizations/{organization.id}")
        assert f"/notes/{note.id}/edit" not in page.text

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/notes/{note.id}/edit",
            data={"note": "Changed"},
        )
        assert response.status_code == 404
        assert await _notes(session, organization) == "Not yours"


@pytest.mark.anyio
class TestDetailMetadata:
    async def test_shows_the_customer_portal_link(
        self,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
    ) -> None:
        response = await backoffice_client.get(f"/organizations/{organization.id}")

        assert response.status_code == 200
        assert f'href="{organization.hosted_portal_url}"' in response.text


@pytest.mark.anyio
class TestEditFeatures:
    async def test_disabling_sso_lifts_enforcement(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {"sso_enabled": True}
        organization.sso_enforced = True
        await save_fixture(organization)

        # Unchecked boxes are absent from the form, so an empty body disables
        # every flag.
        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit-features", data={}
        )

        assert response.status_code == 303
        assert organization.feature_settings["sso_enabled"] is False
        assert organization.sso_enforced is False

    async def test_keeps_enforcement_while_sso_enabled(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {"sso_enabled": True}
        organization.sso_enforced = True
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit-features",
            data={"sso_enabled": "on"},
        )

        assert response.status_code == 303
        assert organization.feature_settings["sso_enabled"] is True
        assert organization.sso_enforced is True


@pytest.mark.anyio
class TestEditOrganization:
    async def test_changes_slug(
        self,
        mocker: MockerFixture,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug = "existing-org-slug"
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit",
            data={
                "name": organization.name,
                "slug": "new-org-slug",
                "customer_invoice_prefix": organization.customer_invoice_prefix,
            },
        )

        assert response.status_code == 303
        assert organization.slug == "new-org-slug"

    async def test_name_change_keeps_slug(
        self,
        mocker: MockerFixture,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug = "existing-org-slug"
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit",
            data={
                "name": "A New Organization Name",
                "slug": organization.slug,
                "customer_invoice_prefix": organization.customer_invoice_prefix,
            },
        )

        assert response.status_code == 303
        assert organization.name == "A New Organization Name"
        assert organization.slug == "existing-org-slug"

    async def test_keeps_a_slug_that_no_longer_validates(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug = "123"
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit",
            data={
                "name": "A New Organization Name",
                "slug": organization.slug,
                "customer_invoice_prefix": organization.customer_invoice_prefix,
            },
        )

        assert response.status_code == 303
        assert organization.name == "A New Organization Name"

    async def test_invoice_prefix_follows_the_slug(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug = "old-slug"
        organization.customer_invoice_prefix = "OLD-SLUG"
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit",
            data={
                "name": organization.name,
                "slug": "new-slug",
                "customer_invoice_prefix": "OLD-SLUG",
            },
        )

        assert response.status_code == 303
        assert organization.customer_invoice_prefix == "NEW-SLUG"

    async def test_rejects_a_slug_another_organization_has(
        self,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        response = await backoffice_client.post(
            f"/organizations/{organization.id}/edit",
            data={
                "name": organization.name,
                "slug": organization_second.slug,
                "customer_invoice_prefix": organization.customer_invoice_prefix,
            },
        )

        assert response.status_code == 200
        assert "An organization with this slug already exists." in response.text
        assert organization.slug != organization_second.slug


@pytest.mark.anyio
class TestReleaseSlug:
    async def test_releases_a_reserved_slug(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.slug_history = [
            {"slug": "old-slug", "changed_at": utc_now().isoformat()}
        ]
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/release-slug",
            data={"slug": "old-slug"},
        )

        assert response.status_code == 303
        [entry] = organization.slug_history
        assert "released_at" in entry
        repository = OrganizationRepository.from_session(session)
        assert await repository.slug_exists("old-slug") is False

    async def test_releases_a_slug_a_deleted_organization_reserves(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug_history = [
            {"slug": "old-slug", "changed_at": utc_now().isoformat()}
        ]
        organization.deleted_at = utc_now()
        await save_fixture(organization)

        response = await backoffice_client.post(
            f"/organizations/{organization.id}/release-slug",
            data={"slug": "old-slug"},
        )

        assert response.status_code == 303
        [entry] = organization.slug_history
        assert "released_at" in entry


@pytest.mark.anyio
class TestListPlatform:
    async def test_filter_and_clear(
        self,
        backoffice_client: httpx2.AsyncClient,
        platform: Platform,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        response = await backoffice_client.get(
            "/organizations/", params={"platform_id": str(platform.id)}
        )
        assert response.status_code == 200
        filters = response.text.split('id="advanced-filters"', 1)[1].split(
            "</form>", 1
        )[0]
        assert 'name="platform_id"' in filters
        assert f'value="{platform.id}" selected' in filters
        assert organization.display_name in response.text
        assert organization_second.display_name not in response.text

        cleared = await backoffice_client.get(
            "/organizations/",
            params={"platform_id": ""},
            headers={"HX-Target": "org-list"},
        )
        assert cleared.status_code == 200
        assert organization.display_name in cleared.text
        assert organization_second.display_name in cleared.text


@pytest.mark.anyio
class TestListDaysInStatus:
    async def test_range_keeps_only_organizations_inside_it(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        organization.status_updated_at = datetime.now(UTC) - timedelta(days=2, hours=12)
        await save_fixture(organization)
        organization_second.status_updated_at = datetime.now(UTC) - timedelta(days=5)
        await save_fixture(organization_second)

        response = await backoffice_client.get(
            "/organizations/", params={"days_in_status": "2-3"}
        )

        assert response.status_code == 200
        assert organization.display_name in response.text
        assert organization_second.display_name not in response.text
        assert ">2–3 days<" in response.text


@pytest.mark.anyio
class TestListSearch:
    async def test_matches_slug_case_insensitively(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug = "acme-industries"
        await save_fixture(organization)

        response = await backoffice_client.get(
            "/organizations/", params={"q": "ME-INDUST"}
        )

        assert response.status_code == 200
        assert organization.display_name in response.text

    async def test_search_shorter_than_minimum_matches_nothing(
        self,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
    ) -> None:
        response = await backoffice_client.get(
            "/organizations/", params={"q": organization.display_name[:2]}
        )

        assert response.status_code == 200
        assert "Enter at least 3 characters to search." in response.text
        assert organization.display_name not in response.text

    async def test_ranks_exact_then_prefix_then_substring(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        user: User,
    ) -> None:
        # Ordered so the default sort (status, then oldest in status) would
        # return them relevance-last without the ranking.
        organizations = [
            ("Substring Org", "the-acme-group", datetime(2025, 1, 1, tzinfo=UTC)),
            ("Prefix Org", "acme-industries", datetime(2025, 1, 2, tzinfo=UTC)),
            ("Exact Org", "acme", datetime(2025, 1, 3, tzinfo=UTC)),
        ]
        for name, slug, status_updated_at in organizations:
            organization = await create_organization(save_fixture)
            organization.name = name
            organization.slug = slug
            organization.status_updated_at = status_updated_at
            await save_fixture(organization)

        response = await backoffice_client.get("/organizations/", params={"q": "acme"})

        assert response.status_code == 200
        positions = [
            response.text.index(name)
            for name in ("Exact Org", "Prefix Org", "Substring Org")
        ]
        assert positions == sorted(positions)


@pytest.mark.anyio
class TestStatusCounts:
    async def test_whitespace_only_search_excludes_deleted(
        self,
        backoffice_client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.set_deleted_at()
        await save_fixture(organization)

        response = await backoffice_client.get(
            "/organizations/status-counts", params={"q": "  "}
        )

        assert response.status_code == 200
        # Active tab badge: the list treats a blank search as no search and
        # hides deleted organizations, so the counts must agree.
        assert 'badge badge-success ml-2">0<' in response.text


@pytest.mark.anyio
class TestEditCatalogLimits:
    async def test_update(
        self,
        backoffice_client: httpx2.AsyncClient,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        url = f"/organizations/{organization.id}/edit-catalog-limits"
        response = await backoffice_client.get(url)
        assert response.status_code == 200
        assert 'name="products_limit"' in response.text
        assert 'name="benefits_limit"' in response.text

        response = await backoffice_client.post(
            url, data={"products_limit": "25", "benefits_limit": "0"}
        )
        assert response.status_code == 303
        await session.refresh(organization)
        assert organization.products_limit == 25
        assert organization.benefits_limit == 0

        response = await backoffice_client.post(
            url, data={"products_limit": "-1", "benefits_limit": "2147483648"}
        )
        assert response.status_code == 200
        await session.refresh(organization)
        assert organization.products_limit == 25
        assert organization.benefits_limit == 0
