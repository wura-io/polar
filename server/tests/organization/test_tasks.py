import uuid

import pytest
from pytest_mock import MockerFixture

from polar.kit.db.postgres import AsyncSession
from polar.models import Organization, User, UserOrganization
from polar.organization.tasks import (
    OrganizationDoesNotExist,
    organization_cancel_expired_subscriptions,
    organization_created,
    organization_offboarded,
)


@pytest.mark.anyio
class TestOrganizationCreated:
    async def test_not_existing_organization(self, session: AsyncSession) -> None:
        # then
        session.expunge_all()

        with pytest.raises(OrganizationDoesNotExist):
            await organization_created(uuid.uuid4())

    async def test_existing_organization(
        self, organization: Organization, session: AsyncSession
    ) -> None:
        # then
        session.expunge_all()

        await organization_created(organization.id)


@pytest.mark.anyio
class TestOrganizationOffboarded:
    async def test_not_existing_organization(self, session: AsyncSession) -> None:
        session.expunge_all()

        with pytest.raises(OrganizationDoesNotExist):
            await organization_offboarded(uuid.uuid4())

    async def test_emails_each_member(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
        user_organization: UserOrganization,
    ) -> None:
        session.expunge_all()

        enqueue_email_mock = mocker.patch(
            "polar.organization.tasks.enqueue_email_template"
        )

        await organization_offboarded(organization.id)

        enqueue_email_mock.assert_called_once()
        args, kwargs = enqueue_email_mock.call_args
        assert kwargs["to_email_addr"] == user.email
        assert organization.name in kwargs["subject"]
        email = args[0]


@pytest.mark.anyio
class TestOrganizationCancelExpiredSubscriptions:
    async def test_invokes_service(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
    ) -> None:
        cancel_mock = mocker.patch(
            "polar.organization.tasks.organization_service."
            "cancel_expired_organizations_subscriptions"
        )

        await organization_cancel_expired_subscriptions()

        cancel_mock.assert_called_once()
