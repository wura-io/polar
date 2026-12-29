from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from polar.models import Organization
from polar.models.organization import HostedPortalUnavailable, OrganizationStatus
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession


def test_organization_display_name() -> None:
    organization = Organization(id=uuid4(), name=None, slug=None)
    assert organization.display_name == str(organization.id)
    organization.slug = "acme"
    assert organization.display_name == "acme"
    organization.name = "Acme Inc."
    assert organization.display_name == "Acme Inc."


@pytest.mark.parametrize(
    ("platform_id", "slug", "expected"),
    [
        (None, "acme", "/dashboard/acme/settings"),
        (None, None, "/dashboard"),
        (uuid4(), "acme", "/dashboard"),
    ],
)
def test_dashboard_path(
    platform_id: UUID | None, slug: str | None, expected: str
) -> None:
    organization = Organization(platform_id=platform_id, slug=slug)
    assert organization.dashboard_path("/settings") == expected


class TestHostedPortalURL:
    @pytest.mark.parametrize(
        ("platform_id", "slug"), [(uuid4(), "acme"), (None, None), (uuid4(), None)]
    )
    def test_unavailable(self, platform_id: UUID | None, slug: str | None) -> None:
        organization = Organization(platform_id=platform_id, slug=slug)
        with pytest.raises(HostedPortalUnavailable):
            _ = organization.hosted_portal_url


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("slug", "ready"), [(None, False), ("", False), ("acme", True)]
)
async def test_payment_readiness_requires_slug(
    session: AsyncSession, organization: Organization, slug: str | None, ready: bool
) -> None:
    organization.slug = slug
    await session.flush()
    assert organization.can_accept_payments is ready
    assert (
        await session.scalar(
            select(Organization.can_accept_payments).where(
                Organization.id == organization.id
            )
        )
        is ready
    )


@pytest.mark.anyio
async def test_sandbox_payment_readiness_without_slug(
    session: AsyncSession, organization: Organization
) -> None:
    organization.slug = None
    repository = OrganizationRepository.from_session(session)
    await repository.provision_sandboxes([organization.id])
    sandbox = await repository.get_sandbox(organization.id)
    assert sandbox is not None
    assert not organization.can_accept_payments
    assert sandbox.can_accept_payments
    assert await session.scalar(
        select(Organization.can_accept_payments).where(Organization.id == sandbox.id)
    )
    sandbox.capabilities = {**sandbox.capabilities, "checkout_payments": False}
    assert not sandbox.can_accept_payments


def test_missing_slug_for_statement_and_sender() -> None:
    organization = Organization(slug=None)
    with pytest.raises(ValueError, match="card statement descriptor"):
        organization.statement_descriptor()
    with pytest.raises(ValueError, match="sender email address"):
        _ = organization.email_from_reply


class TestCanChangePlan:
    @pytest.mark.parametrize(
        "status",
        [
            OrganizationStatus.ACTIVE,
        ],
    )
    def test_allowed_statuses(self, status: OrganizationStatus) -> None:
        organization = Organization(status=status)
        assert organization.can_change_plan() is True

    @pytest.mark.parametrize(
        "status",
        [
            OrganizationStatus.CREATED,
            OrganizationStatus.DENIED,
            OrganizationStatus.BLOCKED,
            OrganizationStatus.OFFBOARDING,
            OrganizationStatus.OFFBOARDED,
        ],
    )
    def test_blocked_statuses(self, status: OrganizationStatus) -> None:
        organization = Organization(status=status)
        assert organization.can_change_plan() is False
