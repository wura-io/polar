from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pytest_mock import MockerFixture
from sqlalchemy import update

from polar.auth.models import AuthSubject
from polar.backoffice.notes.repository import BackofficeNoteRepository
from polar.config import settings
from polar.dispute.dispute_case import dispute_case as dispute_case_service
from polar.enums import (
    InvoiceNumbering,
    SubscriptionProrationBehavior,
    SubscriptionRecurringInterval,
)
from polar.exceptions import PolarError, PolarRequestValidationError
from polar.kit.utils import utc_now
from polar.models import (
    Agent,
    Customer,
    Organization,
    OrganizationDomain,
    Platform,
    Product,
    User,
    UserOrganization,
)
from polar.models.backoffice_user import BackofficeUser
from polar.models.discount import Discount, DiscountDuration, DiscountType
from polar.models.order import OrderStatus
from polar.models.organization import (
    STATUS_CAPABILITIES,
    InvalidStatusTransitionError,
    OrganizationStatus,
    OrganizationSubscriptionSettings,
    transition_capabilities,
)
from polar.models.subscription import SubscriptionStatus
from polar.models.user_organization import OrganizationRole
from polar.oauth2.service.oauth2_token import oauth2_token as oauth2_token_service
from polar.organization.repository import OrganizationRepository
from polar.organization.schemas import (
    OrganizationCreate,
    OrganizationUpdate,
)
from polar.organization.service import (
    CannotCreateOrganizationError,
)
from polar.organization.service import organization as organization_service
from polar.organization_email.service import (
    organization_email as organization_email_service,
)
from polar.postgres import AsyncSession
from polar.support_case.repository import SupportCaseMessageRepository
from polar.user_organization.service import (
    user_organization as user_organization_service,
)
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_discount,
    create_dispute,
    create_order,
    create_payment,
    create_product,
    create_subscription,
)


async def _notes(session: AsyncSession, organization: Organization) -> str:
    await session.flush()
    notes = await BackofficeNoteRepository.from_session(session).list_by_organization(
        organization.id
    )
    return "\n".join(note.body for note in notes)


@pytest.mark.anyio
class TestCreate:
    @pytest.mark.auth
    @pytest.mark.parametrize(
        "slug",
        [
            "",
            "a",
            "ab",
            "Polar Software Inc 🌀",
            "slug/with/slashes",
            *settings.ORGANIZATION_SLUG_RESERVED_KEYWORDS,
        ],
    )
    async def test_slug_validation(
        self, slug: str, auth_subject: AuthSubject[User], session: AsyncSession
    ) -> None:
        with pytest.raises(ValidationError):
            await organization_service.create(
                session,
                OrganizationCreate(name="My New Organization", slug=slug),
                auth_subject,
            )

    @pytest.mark.auth
    async def test_organization_scoped_session_forbidden(
        self,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        auth_subject.organization_ids = frozenset({organization.id})
        with pytest.raises(CannotCreateOrganizationError):
            await organization_service.create(
                session,
                OrganizationCreate(
                    name="My New Organization", slug="scoped-session-org"
                ),
                auth_subject,
            )

    @pytest.mark.auth
    async def test_existing_slug(
        self,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        assert organization.name is not None
        assert organization.slug is not None
        with pytest.raises(PolarRequestValidationError):
            await organization_service.create(
                session,
                OrganizationCreate(name=organization.name, slug=organization.slug),
                auth_subject,
            )

    @pytest.mark.auth
    async def test_concurrent_slug_creation(
        self,
        mocker: MockerFixture,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        """
        Concurrent slug creation (TOCTOU race) is handled as a validation error.

        Simulates the race where slug_exists() returns False for both requests
        but the DB unique constraint catches the duplicate on INSERT.
        """
        # Bypass the pre-check to simulate both requests passing the pre-check
        mocker.patch.object(
            OrganizationRepository, "slug_exists", new=AsyncMock(return_value=False)
        )

        assert organization.name is not None
        assert organization.slug is not None
        with pytest.raises(PolarRequestValidationError) as exc_info:
            await organization_service.create(
                session,
                OrganizationCreate(name=organization.name, slug=organization.slug),
                auth_subject,
            )

    @pytest.mark.auth
    @pytest.mark.parametrize("slug", ["polar-software-inc", "slug-with-dashes"])
    async def test_valid(
        self,
        slug: str,
        mocker: MockerFixture,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        organization = await organization_service.create(
            session,
            OrganizationCreate(name="My New Organization", slug=slug),
            auth_subject,
        )

        assert organization.name == "My New Organization"
        assert organization.slug == slug
        assert organization.feature_settings == {
            "meter_cycling_enabled": True,
        }

        user_organization = await user_organization_service.get_by_user_and_org(
            session, auth_subject.subject.id, organization.id
        )
        assert user_organization is not None
        assert user_organization.role == OrganizationRole.owner

        repository = OrganizationRepository.from_session(session)
        sandbox = await repository.get_sandbox(organization.id)
        assert sandbox is not None
        assert sandbox.id != organization.id
        assert sandbox.public_id == organization.id
        assert sandbox.slug is None
        assert sandbox.dashboard_slug == slug
        assert sandbox.customer_invoice_prefix != organization.customer_invoice_prefix
        assert sandbox.feature_settings == {}
        assert not sandbox.can_authenticate
        assert not sandbox.can_access_dashboard
        assert await repository.get_by_id(sandbox.id) is None
        assert await repository.get_owner_user(sandbox) is None

        enqueue_job_mock.assert_called_once_with(
            "organization.created", organization_id=organization.id
        )

    @pytest.mark.auth
    async def test_sandbox_failure_rolls_back_principal(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        mocker: MockerFixture,
    ) -> None:
        enqueue = mocker.patch("polar.organization.service.enqueue_job")
        mocker.patch.object(
            OrganizationRepository,
            "provision_sandboxes",
            side_effect=RuntimeError("failed"),
        )
        with pytest.raises(RuntimeError, match="failed"):
            await organization_service.create(
                session, OrganizationCreate(name="Shop", slug="shop"), auth_subject
            )
        repository = OrganizationRepository.from_session(session)
        assert not await repository.slug_exists("shop")
        enqueue.assert_not_called()

    @pytest.mark.auth
    async def test_subscription_settings_without_trial_ended_reactivation_period(
        self, auth_subject: AuthSubject[User], session: AsyncSession
    ) -> None:
        organization = await organization_service.create(
            session,
            OrganizationCreate(
                name="My New Organization",
                slug="my-new-organization",
                subscription_settings=OrganizationSubscriptionSettings(
                    allow_multiple_subscriptions=True,
                    proration_behavior=SubscriptionProrationBehavior.invoice,
                    benefit_revocation_grace_period=0,
                    prevent_trial_abuse=False,
                    allow_customer_updates=True,
                ),
            ),
            auth_subject,
        )

        assert organization.allow_multiple_subscriptions is True
        assert (
            organization.subscription_settings["trial_ended_reactivation_period"] == 14
        )

    @pytest.mark.auth
    async def test_valid_with_feature_settings(
        self, auth_subject: AuthSubject[User], session: AsyncSession
    ) -> None:
        organization = await organization_service.create(
            session,
            OrganizationCreate.model_validate(
                {
                    "name": "My New Organization",
                    "slug": "my-new-organization",
                    "feature_settings": {
                        "checkout_localization_enabled": True,
                        "off_session_charges_enabled": True,
                    },
                }
            ),
            auth_subject,
        )

        assert organization.name == "My New Organization"

        assert organization.feature_settings == {
            "checkout_localization_enabled": True,
            "meter_cycling_enabled": True,
        }

    @pytest.mark.auth
    async def test_valid_with_none_subscription_settings(
        self, auth_subject: AuthSubject[User], session: AsyncSession
    ) -> None:
        organization = await organization_service.create(
            session,
            OrganizationCreate(
                name="My New Organization",
                slug="my-new-organization",
                subscription_settings=None,
            ),
            auth_subject,
        )

        assert organization.subscription_settings is not None

    @pytest.mark.auth
    async def test_sandbox_creates_active_organization(
        self,
        mocker: MockerFixture,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
    ) -> None:
        mocker.patch(
            "polar.organization.service.settings.is_sandbox", return_value=True
        )

        organization = await organization_service.create(
            session,
            OrganizationCreate(name="Sandbox Org", slug="sandbox-org"),
            auth_subject,
        )

        assert organization.status == OrganizationStatus.ACTIVE
        assert (
            organization.capabilities == STATUS_CAPABILITIES[OrganizationStatus.ACTIVE]
        )
        assert organization.status_updated_at is not None

    @pytest.mark.auth
    async def test_non_sandbox_creates_organization_with_default_status(
        self,
        mocker: MockerFixture,
        auth_subject: AuthSubject[User],
        session: AsyncSession,
    ) -> None:
        mocker.patch(
            "polar.organization.service.settings.is_sandbox", return_value=False
        )

        organization = await organization_service.create(
            session,
            OrganizationCreate(name="Prod Org", slug="prod-org"),
            auth_subject,
        )

        assert organization.status == OrganizationStatus.ACTIVE
        assert (
            organization.capabilities == STATUS_CAPABILITIES[OrganizationStatus.ACTIVE]
        )

    @pytest.mark.auth(AuthSubjectFixture(subject="agent"))
    async def test_agent_organization_skips_the_human_owner_steps_until_the_claim(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        auth_subject: AuthSubject[Agent],
        session: AsyncSession,
    ) -> None:
        agent = auth_subject.subject
        agent.organization = None
        await save_fixture(agent)
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")
        posthog_mock = mocker.patch("polar.organization.service.posthog")

        organization = await organization_service.create(
            session,
            OrganizationCreate(name="Agent Organization", slug="agent-organization"),
            auth_subject,
        )

        assert agent.organization_id == organization.id
        sandbox = await OrganizationRepository.from_session(session).get_sandbox(
            organization.id
        )
        assert sandbox is not None
        assert sandbox.id != agent.organization_id
        posthog_mock.agent_event.assert_called_once_with(
            agent,
            "organization",
            "create",
            {
                "organization_id": str(organization.id),
                "organization_slug": "agent-organization",
            },
        )
        posthog_mock.user_event.assert_not_called()
        await session.refresh(organization)
        assert not organization.is_config_as_code_enabled
        assert (
            await user_organization_service.get_member_count(session, organization.id)
            == 0
        )
        enqueue_job_mock.assert_called_once_with(
            "organization.created", organization_id=organization.id
        )

    @pytest.mark.auth(AuthSubjectFixture(subject="agent"))
    async def test_agent_create_fails_when_a_concurrent_create_linked_an_organization_first(
        self,
        save_fixture: SaveFixture,
        auth_subject: AuthSubject[Agent],
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        """
        A concurrent create links its organization after this request loaded
        the agent, so the early check passes but the conditional update doesn't.
        """
        agent = auth_subject.subject
        agent.organization = None
        await save_fixture(agent)
        await session.execute(
            update(Agent)
            .where(Agent.id == agent.id)
            .values(organization_id=organization.id)
            .execution_options(synchronize_session=False)
        )

        with pytest.raises(CannotCreateOrganizationError):
            await organization_service.create(
                session,
                OrganizationCreate(
                    name="Agent Organization", slug="agent-organization"
                ),
                auth_subject,
            )


@pytest.mark.anyio
async def test_get_next_invoice_number_organization(
    session: AsyncSession,
    organization: Organization,
    customer: Customer,
) -> None:
    organization.order_settings = {
        **organization.order_settings,
        "invoice_numbering": InvoiceNumbering.organization,
    }
    assert organization.customer_invoice_next_number == 1

    next_invoice_number = await organization_service.get_next_invoice_number(
        session, organization, customer
    )

    assert next_invoice_number == f"{organization.customer_invoice_prefix}-0001"
    assert organization.customer_invoice_next_number == 2

    await session.refresh(customer)
    assert customer.invoice_next_number == 1


@pytest.mark.anyio
async def test_get_next_invoice_number_customer(
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
) -> None:
    organization.order_settings = {
        **organization.order_settings,
        "invoice_numbering": InvoiceNumbering.customer,
    }
    await save_fixture(organization)

    initial_org_counter = organization.customer_invoice_next_number
    assert customer.invoice_next_number == 1

    next_invoice_number = await organization_service.get_next_invoice_number(
        session, organization, customer
    )

    assert (
        next_invoice_number
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0001"
    )
    await session.flush()
    await session.refresh(customer)
    assert customer.invoice_next_number == 2

    await session.refresh(organization)
    assert organization.customer_invoice_next_number == initial_org_counter

    await session.refresh(customer)

    next_invoice_number = await organization_service.get_next_invoice_number(
        session, organization, customer
    )

    assert (
        next_invoice_number
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0002"
    )
    await session.flush()
    await session.refresh(customer)
    assert customer.invoice_next_number == 3


@pytest.mark.anyio
async def test_get_next_invoice_number_multiple_customers(
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
) -> None:
    organization.order_settings = {
        **organization.order_settings,
        "invoice_numbering": InvoiceNumbering.customer,
    }
    await save_fixture(organization)

    customer2 = Customer(
        email="customer2@example.com",
        organization=organization,
        short_id=1,
    )
    session.add(customer2)

    invoice1 = await organization_service.get_next_invoice_number(
        session, organization, customer
    )
    assert (
        invoice1
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0001"
    )
    await session.flush()
    assert (
        invoice1
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0001"
    )

    invoice2 = await organization_service.get_next_invoice_number(
        session, organization, customer2
    )
    assert (
        invoice2
        == f"{organization.customer_invoice_prefix}-{customer2.short_id_str}-0001"
    )
    await session.flush()
    assert (
        invoice2
        == f"{organization.customer_invoice_prefix}-{customer2.short_id_str}-0001"
    )

    invoice3 = await organization_service.get_next_invoice_number(
        session, organization, customer
    )
    assert (
        invoice3
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0002"
    )
    await session.flush()
    assert (
        invoice3
        == f"{organization.customer_invoice_prefix}-{customer.short_id_str}-0002"
    )

    await session.refresh(customer)
    await session.refresh(customer2)
    assert customer.invoice_next_number == 3
    assert customer2.invoice_next_number == 2


@pytest.mark.anyio
class TestUpdateConfigAsCode:
    @pytest.mark.auth
    @pytest.mark.usefixtures("config_as_code_enabled")
    async def test_managed_settings_unchanged(
        self, session: AsyncSession, organization: Organization
    ) -> None:
        result = await organization_service.update(
            session,
            organization,
            OrganizationUpdate(
                name="Renamed",
                subscription_settings=organization.subscription_settings,
            ),
        )

        assert result.name == "Renamed"


@pytest.mark.anyio
class TestUpdateEmail:
    @pytest.mark.auth
    async def test_change_records_unverified_email(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        mocker.patch("polar.organization.service.enqueue_job")

        await organization_service.update(
            session, organization, OrganizationUpdate(email="support@acme.com")
        )

        current = await organization_email_service.get_current(session, organization)
        assert current is not None
        assert current.email == "support@acme.com"
        assert current.verified_at is None

    @pytest.mark.auth
    async def test_unchanged_email_records_nothing(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.email = "support@acme.com"
        await save_fixture(organization)
        mocker.patch("polar.organization.service.enqueue_job")

        await organization_service.update(
            session, organization, OrganizationUpdate(email="support@acme.com")
        )

        assert (
            await organization_email_service.get_current(session, organization) is None
        )


@pytest.mark.anyio
class TestUpdateSlug:
    async def test_without_orders_releases_the_old_slug(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        organization.slug = "old-slug"
        await save_fixture(organization)

        await organization_service.update_slug(
            session, organization, "new-slug", user=user
        )

        assert organization.slug == "new-slug"
        assert organization.customer_invoice_prefix == "NEW-SLUG"
        [entry] = organization.slug_history
        assert entry["slug"] == "old-slug"
        assert entry["user_id"] == str(user.id)
        assert "released_at" in entry
        repository = OrganizationRepository.from_session(session)
        assert await repository.slug_exists("old-slug") is False

    async def test_with_a_zero_amount_order_reserves_the_old_slug(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        customer: Customer,
        user: User,
    ) -> None:
        organization.slug = "old-slug"
        await save_fixture(organization)
        await create_order(save_fixture, customer=customer, subtotal_amount=0)

        await organization_service.update_slug(
            session, organization, "new-slug", user=user
        )

        assert organization.slug == "new-slug"
        assert organization.customer_invoice_prefix == "NEW-SLUG"
        [entry] = organization.slug_history
        assert "released_at" not in entry
        repository = OrganizationRepository.from_session(session)
        assert await repository.slug_exists("old-slug") is True

    async def test_with_orders_allows_one_change(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        customer: Customer,
        user: User,
    ) -> None:
        await create_order(save_fixture, customer=customer)
        await organization_service.update_slug(
            session, organization, "new-slug", user=user
        )

        with pytest.raises(PolarError) as e:
            await organization_service.update_slug(
                session, organization, "newer-slug", user=user
            )

        assert e.value.status_code == 403
        assert organization.slug == "new-slug"

    async def test_backoffice_changes_again(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        customer: Customer,
        user: User,
        backoffice_user: BackofficeUser,
    ) -> None:
        await create_order(save_fixture, customer=customer)
        await organization_service.update_slug(
            session, organization, "new-slug", user=user
        )

        await organization_service.update_slug(
            session, organization, "newer-slug", user=backoffice_user
        )

        assert organization.slug == "newer-slug"
        assert organization.slug_history[-1]["backoffice_user_id"] == str(
            backoffice_user.id
        )

    async def test_rejects_a_slug_another_organization_reserves(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        user: User,
    ) -> None:
        organization_second.slug_history = [
            {"slug": "reserved-slug", "changed_at": utc_now().isoformat()}
        ]
        await save_fixture(organization_second)

        with pytest.raises(PolarRequestValidationError):
            await organization_service.update_slug(
                session, organization, "reserved-slug", user=user
            )

    async def test_backoffice_takes_back_a_slug_the_organization_reserves(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        customer: Customer,
        user: User,
        backoffice_user: BackofficeUser,
    ) -> None:
        organization.slug = "old-slug"
        await save_fixture(organization)
        await create_order(save_fixture, customer=customer)
        await organization_service.update_slug(
            session, organization, "new-slug", user=user
        )

        await organization_service.update_slug(
            session, organization, "old-slug", user=backoffice_user
        )

        assert organization.slug == "old-slug"

    async def test_ignores_a_reservation_on_another_platform(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        user: User,
    ) -> None:
        organization_second.slug_history = [
            {"slug": "reserved-slug", "changed_at": utc_now().isoformat()}
        ]
        await save_fixture(organization_second)
        organization.platform = Platform(name="Partner")
        await save_fixture(organization)

        await organization_service.update_slug(
            session, organization, "reserved-slug", user=user
        )

        assert organization.slug == "reserved-slug"


@pytest.mark.anyio
class TestBlockOrganization:
    async def test_block_organization(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.ACTIVE

        result = await organization_service.block_organization(session, organization)

        assert result.status == OrganizationStatus.BLOCKED


@pytest.mark.anyio
class TestCheckCanDelete:
    async def test_can_delete_no_activity(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        """Organization with no orders and no subscriptions can be deleted."""
        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_blocked_with_paid_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """Organization with paid orders cannot be immediately deleted."""
        from tests.fixtures.random_objects import create_order

        await create_order(save_fixture, customer=customer, subtotal_amount=1000)

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_orders" in [r.value for r in result.blocked_reasons]

    async def test_not_blocked_with_zero_amount_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """Organization with only $0 orders can be deleted."""
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            subtotal_amount=0,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_not_blocked_with_fully_discounted_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """Organization with only fully discounted $0 orders can be deleted."""
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            subtotal_amount=1000,
            discount_amount=1000,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_not_blocked_with_void_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """A voided (never-collected) order does not block self-serve deletion.

        Voided orders carry ``total_amount > 0`` but are not paid by any
        definition in the codebase (``OrderStatus.paid_statuses()`` nor
        ``Order.paid``), so they must not be counted as paid orders.
        """
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.void,
            subtotal_amount=1000,
        )

        repository = OrganizationRepository.from_session(session)
        count = await repository.count_paid_orders_by_organization(organization.id)
        assert count == 0

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_not_blocked_with_draft_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """A draft (never-finalized) order does not block self-serve deletion."""
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.draft,
            subtotal_amount=1000,
        )

        repository = OrganizationRepository.from_session(session)
        count = await repository.count_paid_orders_by_organization(organization.id)
        assert count == 0

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_blocked_with_pending_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """A pending (in-flight) order still blocks self-serve deletion.

        A pending payment can settle to paid later; soft-deleting the org first
        would orphan that payment, so pending orders must remain counted.
        """
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.pending,
            subtotal_amount=1000,
        )

        repository = OrganizationRepository.from_session(session)
        count = await repository.count_paid_orders_by_organization(organization.id)
        assert count == 1

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_orders" in [r.value for r in result.blocked_reasons]

    async def test_blocked_with_refunded_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """A fully refunded order still blocks self-serve deletion.

        A refunded order is a real payment that happened (and can still be
        disputed), so it is conservatively counted, consistent with the broad
        ``Order.paid`` definition.
        """
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.refunded,
            subtotal_amount=1000,
        )

        repository = OrganizationRepository.from_session(session)
        count = await repository.count_paid_orders_by_organization(organization.id)
        assert count == 1

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_orders" in [r.value for r in result.blocked_reasons]

    async def test_blocked_with_paid_and_void_orders(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """A single paid order blocks deletion even when void orders are present."""
        from tests.fixtures.random_objects import create_order

        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.void,
            subtotal_amount=1000,
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            subtotal_amount=1000,
        )

        repository = OrganizationRepository.from_session(session)
        count = await repository.count_paid_orders_by_organization(organization.id)
        assert count == 1

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_orders" in [r.value for r in result.blocked_reasons]

    @pytest.mark.parametrize(
        "discount_type", [None, DiscountType.fixed, DiscountType.percentage]
    )
    async def test_blocked_with_paid_active_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
        customer: Customer,
        discount_type: DiscountType | None,
    ) -> None:
        """Organization with paid active subscriptions cannot be immediately deleted."""
        discount: Discount | None = None
        if discount_type == DiscountType.fixed:
            discount = await create_discount(
                save_fixture,
                organization=organization,
                type=DiscountType.fixed,
                amounts={"usd": 100},
                duration=DiscountDuration.forever,
            )
        elif discount_type == DiscountType.percentage:
            discount = await create_discount(
                save_fixture,
                organization=organization,
                type=DiscountType.percentage,
                basis_points=5000,
                duration=DiscountDuration.forever,
            )
        await create_subscription(
            save_fixture,
            product=product,
            customer=customer,
            status=SubscriptionStatus.active,
            discount=discount,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_active_subscriptions" in [r.value for r in result.blocked_reasons]

    async def test_not_blocked_with_free_active_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        """Organization with only free active subscriptions can be deleted."""
        from polar.models.subscription import SubscriptionStatus
        from tests.fixtures.random_objects import create_subscription

        free_product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=SubscriptionRecurringInterval.month,
            prices=[(None, "usd")],
        )
        await create_subscription(
            save_fixture,
            product=free_product,
            customer=customer,
            status=SubscriptionStatus.active,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_not_blocked_with_forever_discounted_free_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        """Organization with subscriptions made free by a forever discount can be deleted."""
        from polar.models.discount import DiscountDuration, DiscountType
        from polar.models.subscription import SubscriptionStatus
        from tests.fixtures.random_objects import create_discount, create_subscription

        discount = await create_discount(
            save_fixture,
            type=DiscountType.percentage,
            basis_points=10000,
            duration=DiscountDuration.forever,
            organization=organization,
        )
        await create_subscription(
            save_fixture,
            product=product,
            customer=customer,
            status=SubscriptionStatus.active,
            discount=discount,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []

    async def test_blocked_with_non_forever_discounted_free_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        """Subscription with a 100% off once discount still blocks deletion."""
        from polar.models.discount import DiscountDuration, DiscountType
        from polar.models.subscription import SubscriptionStatus
        from tests.fixtures.random_objects import create_discount, create_subscription

        discount = await create_discount(
            save_fixture,
            type=DiscountType.percentage,
            basis_points=10000,
            duration=DiscountDuration.once,
            organization=organization,
        )
        await create_subscription(
            save_fixture,
            product=product,
            customer=customer,
            status=SubscriptionStatus.active,
            discount=discount,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is False
        assert "has_active_subscriptions" in [r.value for r in result.blocked_reasons]

    async def test_not_blocked_with_canceled_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        """Organization with canceled subscriptions can be deleted."""
        from polar.models.subscription import SubscriptionStatus
        from tests.fixtures.random_objects import create_subscription

        await create_subscription(
            save_fixture,
            product=product,
            customer=customer,
            status=SubscriptionStatus.canceled,
        )

        result = await organization_service.check_can_delete(session, organization)

        assert result.can_delete_immediately is True
        assert result.blocked_reasons == []


@pytest.mark.anyio
class TestRequestDeletion:
    @pytest.mark.auth
    async def test_immediate_deletion_no_activity(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        organization: Organization,
    ) -> None:
        """Organization with no activity is immediately deleted."""
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.request_deletion(
            session, auth_subject, organization
        )

        assert result.can_delete_immediately is True
        assert organization.deleted_at is not None
        # No job should be enqueued for immediate deletion
        enqueue_job_mock.assert_not_called()

    @pytest.mark.auth
    async def test_blocked_creates_support_ticket(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        auth_subject: AuthSubject[User],
        organization: Organization,
        customer: Customer,
    ) -> None:
        """Organization with orders creates support ticket."""
        await create_order(save_fixture, customer=customer)

        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.request_deletion(
            session, auth_subject, organization
        )

        assert result.can_delete_immediately is False
        assert organization.deleted_at is None
        enqueue_job_mock.assert_called_once_with(
            "organization.deletion_requested",
            organization_id=organization.id,
            user_id=auth_subject.subject.id,
            blocked_reasons=["has_orders"],
        )


@pytest.mark.anyio
class TestSoftDeleteOrganization:
    async def test_leaves_dispute_case_open(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
        product: Product,
    ) -> None:
        # Disputes are live financial matters — they must outlive the merchant
        # deleting their account.
        order = await create_order(save_fixture, customer=customer, product=product)
        payment = await create_payment(save_fixture, organization, order=order)
        dispute = await create_dispute(save_fixture, order, payment)
        case = await dispute_case_service.open_case(
            session, dispute, organization=organization
        )
        assert case.organization_id == organization.id

        await organization_service.soft_delete_organization(session, organization)

        message_repository = SupportCaseMessageRepository.from_session(session)
        assert await message_repository.is_open(case.id) is True

    async def test_anonymizes_pii_and_releases_slug(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        original_slug = organization.slug
        organization.name = "Test Organization"
        organization.email = "test@example.com"
        organization.website = "https://test.com"
        organization.bio = "Test bio"
        organization.avatar_url = "https://example.com/avatar.png"
        await save_fixture(organization)

        result = await organization_service.soft_delete_organization(
            session, organization, release_slug=True
        )

        # The live slug should no longer be the original, freeing it for reuse.
        assert result.slug != original_slug

        # The original slug is archived in slug_history.
        assert len(result.slug_history) == 1
        assert result.slug_history[0]["slug"] == original_slug
        assert "deleted_at" in result.slug_history[0]

        # PII should be anonymized
        assert result.name != "Test Organization"
        assert result.email != "test@example.com"
        assert result.website != "https://test.com"
        assert result.bio != "Test bio"

        # Avatar should be set to Polar logo
        assert result.avatar_url is not None
        assert "avatars.githubusercontent.com" in result.avatar_url

        # Should be soft deleted
        assert result.deleted_at is not None

    async def test_releases_slug_for_reuse(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        original_slug = organization.slug
        await organization_service.soft_delete_organization(
            session, organization, release_slug=True
        )
        await session.flush()

        repository = OrganizationRepository.from_session(session)
        # Original slug is now free — slug_exists (which still inspects
        # soft-deleted rows defensively) reports it as available.
        assert original_slug is not None
        assert await repository.slug_exists(original_slug) is False

    async def test_appends_to_existing_slug_history(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        previous_entry = {
            "slug": "previous-slug",
            "deleted_at": "2026-01-01T00:00:00+00:00",
        }
        organization.slug_history = [previous_entry]
        await save_fixture(organization)

        result = await organization_service.soft_delete_organization(
            session, organization, release_slug=True
        )

        assert len(result.slug_history) == 2
        assert result.slug_history[0] == previous_entry
        assert result.slug_history[1]["slug"] != previous_entry["slug"]

    async def test_clears_details_and_socials(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        """Soft delete clears details and socials."""
        organization.details = {"about": "Test company"}
        organization.socials = [
            {"platform": "twitter", "url": "https://twitter.com/test"}
        ]
        await save_fixture(organization)

        result = await organization_service.soft_delete_organization(
            session, organization
        )

        assert result.details == {}
        assert result.socials == []

    async def test_scrubs_slug_without_releasing(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        # Backoffice/erasure deletions scrub the slug as PII rather than
        # archiving it for reuse, leaving no recoverable trace of the original.
        original_slug = organization.slug

        result = await organization_service.soft_delete_organization(
            session, organization
        )

        assert result.slug != original_slug
        assert original_slug is not None
        assert result.slug is not None
        assert original_slug not in result.slug
        assert result.slug_history == []

    async def test_releases_verified_domains(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        await save_fixture(
            OrganizationDomain(
                organization=organization, domain="example.com", verified_at=utc_now()
            )
        )

        await organization_service.soft_delete_organization(session, organization)

        await save_fixture(
            OrganizationDomain(
                organization=organization_second,
                domain="example.com",
                verified_at=utc_now(),
            )
        )


@pytest.mark.anyio
class TestUpdateFeatureSettings:
    async def test_non_updatable_flag_ignored(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {}
        await save_fixture(organization)

        result = await organization_service.update(
            session,
            organization,
            OrganizationUpdate.model_validate(
                {"feature_settings": {"off_session_charges_enabled": True}}
            ),
        )

        assert "off_session_charges_enabled" not in result.feature_settings

    async def test_non_updatable_flag_preserved(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {"preview_access_enabled": True}
        await save_fixture(organization)

        result = await organization_service.update(
            session,
            organization,
            OrganizationUpdate.model_validate(
                {
                    "feature_settings": {
                        "preview_access_enabled": False,
                        "checkout_localization_enabled": True,
                    }
                }
            ),
        )

        assert result.feature_settings["preview_access_enabled"] is True
        assert result.feature_settings["checkout_localization_enabled"] is True

    async def test_overview_metrics_updated(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {"checkout_localization_enabled": True}
        await save_fixture(organization)

        result = await organization_service.update(
            session,
            organization,
            OrganizationUpdate.model_validate(
                {"feature_settings": {"overview_metrics": ["revenue", "orders"]}}
            ),
        )

        assert result.feature_settings["overview_metrics"] == ["revenue", "orders"]
        assert result.feature_settings["checkout_localization_enabled"] is True


@pytest.mark.anyio
class TestResetProrationBehavior:
    async def test_cant_set_without_feature_flag(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {
            **organization.feature_settings,
            "reset_proration_behavior_enabled": False,
        }
        await save_fixture(organization)

        with pytest.raises(PolarRequestValidationError):
            await organization_service.update(
                session,
                organization,
                OrganizationUpdate(
                    subscription_settings=OrganizationSubscriptionSettings(
                        allow_multiple_subscriptions=False,
                        proration_behavior=SubscriptionProrationBehavior.reset,
                        benefit_revocation_grace_period=0,
                        prevent_trial_abuse=False,
                        allow_customer_updates=True,
                    ),
                ),
            )

    async def test_can_set_with_feature_flag(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.feature_settings = {
            **organization.feature_settings,
            "reset_proration_behavior_enabled": True,
        }
        await save_fixture(organization)

        result = await organization_service.update(
            session,
            organization,
            OrganizationUpdate(
                subscription_settings=OrganizationSubscriptionSettings(
                    allow_multiple_subscriptions=False,
                    proration_behavior=SubscriptionProrationBehavior.reset,
                    benefit_revocation_grace_period=0,
                    prevent_trial_abuse=False,
                    allow_customer_updates=True,
                ),
            ),
        )

        assert (
            result.subscription_settings["proration_behavior"]
            == SubscriptionProrationBehavior.reset
        )


@pytest.mark.anyio
class TestSetOrganizationOffboarding:
    async def test_from_denied(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.DENIED

        result = await organization_service.set_organization_offboarding(
            session, organization
        )

        assert result.status == OrganizationStatus.OFFBOARDING
        assert result.status_updated_at is not None

    @pytest.mark.parametrize(
        "status",
        [
            OrganizationStatus.ACTIVE,
            OrganizationStatus.CREATED,
        ],
    )
    async def test_from_invalid_status_raises(
        self,
        status: OrganizationStatus,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = status

        with pytest.raises(Exception, match="Only denied organizations"):
            await organization_service.set_organization_offboarding(
                session, organization
            )

    async def test_with_reason_appends_internal_notes(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.DENIED
        organization.internal_notes = None

        result = await organization_service.set_organization_offboarding(
            session, organization, reason="Requested by merchant"
        )

        assert result.status == OrganizationStatus.OFFBOARDING
        notes = await _notes(session, result)
        assert "Requested by merchant" in notes


@pytest.mark.anyio
class TestSetOrganizationOffboarded:
    async def test_from_offboarding(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.set_organization_offboarded(
            session, organization
        )

        assert result.status == OrganizationStatus.OFFBOARDED
        assert result.status_updated_at is not None
        notes = await _notes(session, result)
        assert "Manually offboarded" in notes
        enqueue_job_mock.assert_called_once_with(
            "organization.offboarded", organization_id=organization.id
        )

    @pytest.mark.parametrize(
        "status",
        [
            OrganizationStatus.ACTIVE,
            OrganizationStatus.DENIED,
            OrganizationStatus.CREATED,
            OrganizationStatus.OFFBOARDED,
        ],
    )
    async def test_from_non_offboarding_raises(
        self,
        status: OrganizationStatus,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.status = status

        with pytest.raises(Exception, match="Only organizations that are offboarding"):
            await organization_service.set_organization_offboarded(
                session, organization
            )


@pytest.mark.anyio
class TestOffboardExpiredOrganizations:
    async def _make_offboarding(
        self,
        save_fixture: SaveFixture,
        organization: Organization,
        *,
        status_updated_days_ago: int,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        organization.status_updated_at = datetime.now(UTC) - timedelta(
            days=status_updated_days_ago
        )
        await save_fixture(organization)

    async def test_past_status_floor_enqueues(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=121
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=10),
        )
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.offboard_expired_organizations(session)

        assert len(result) == 1
        assert result[0].id == organization.id
        assert result[0].status == OrganizationStatus.OFFBOARDING
        enqueue_job_mock.assert_called_once_with(
            "organization.offboard_expired_one",
            organization_id=organization.id,
        )

    async def test_recent_offboarding_not_enqueued(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=4
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=149),
        )
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.offboard_expired_organizations(session)

        assert result == []
        assert organization.status == OrganizationStatus.OFFBOARDING
        enqueue_job_mock.assert_not_called()

    async def test_recent_offboarding_no_orders_not_enqueued(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=10
        )

        result = await organization_service.offboard_expired_organizations(session)

        assert result == []
        assert organization.status == OrganizationStatus.OFFBOARDING


@pytest.mark.anyio
class TestCompleteExpiredOffboarding:
    async def _make_offboarding(
        self,
        save_fixture: SaveFixture,
        organization: Organization,
        *,
        status_updated_days_ago: int,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        organization.status_updated_at = datetime.now(UTC) - timedelta(
            days=status_updated_days_ago
        )
        await save_fixture(organization)

    async def test_both_anchors_old_transitions(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=121
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=121),
        )
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is not None
        assert result.status == OrganizationStatus.OFFBOARDED
        enqueue_job_mock.assert_called_once_with(
            "organization.offboarded", organization_id=organization.id
        )

    async def test_old_paid_order_but_recent_offboarding_skipped(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=4
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=149),
        )

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is None
        assert organization.status == OrganizationStatus.OFFBOARDING

    async def test_recent_paid_order_skipped(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=200
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=10),
        )

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is None
        assert organization.status == OrganizationStatus.OFFBOARDING

    async def test_partially_refunded_recent_order_skipped(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=200
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.partially_refunded,
            created_at=datetime.now(UTC) - timedelta(days=10),
        )

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is None
        assert organization.status == OrganizationStatus.OFFBOARDING

    async def test_fully_refunded_order_falls_back_to_status_updated_at(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=121
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.refunded,
            created_at=datetime.now(UTC) - timedelta(days=1),
        )
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is not None
        assert result.status == OrganizationStatus.OFFBOARDED
        enqueue_job_mock.assert_called_once_with(
            "organization.offboarded", organization_id=organization.id
        )

    async def test_no_orders_uses_status_updated_at(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=121
        )
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is not None
        assert result.status == OrganizationStatus.OFFBOARDED
        enqueue_job_mock.assert_called_once_with(
            "organization.offboarded", organization_id=organization.id
        )

    async def test_old_offboarding_recent_paid_order_skipped(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        await self._make_offboarding(
            save_fixture, organization, status_updated_days_ago=200
        )
        await create_order(
            save_fixture,
            customer=customer,
            status=OrderStatus.paid,
            created_at=datetime.now(UTC) - timedelta(days=4),
        )

        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is None
        assert organization.status == OrganizationStatus.OFFBOARDING

    async def test_not_offboarding_is_noop(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        result = await organization_service.complete_expired_offboarding(
            session, organization.id
        )

        assert result is None
        assert organization.status != OrganizationStatus.OFFBOARDED


@pytest.mark.anyio
class TestStatusTransitions:
    """Tests for the organization status transition rules enforced in
    Organization.set_status()."""

    @pytest.mark.parametrize(
        "current",
        [
            OrganizationStatus.CREATED,
            OrganizationStatus.ACTIVE,
            OrganizationStatus.DENIED,
            OrganizationStatus.OFFBOARDING,
            OrganizationStatus.OFFBOARDED,
        ],
    )
    async def test_every_status_can_go_to_blocked(
        self,
        current: OrganizationStatus,
        organization: Organization,
    ) -> None:
        organization.status = current
        organization.set_status(OrganizationStatus.BLOCKED)
        assert organization.status == OrganizationStatus.BLOCKED

    async def test_offboarding_can_go_to_offboarded(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        organization.set_status(OrganizationStatus.OFFBOARDED)
        assert organization.status == OrganizationStatus.OFFBOARDED
        assert (
            organization.capabilities
            == STATUS_CAPABILITIES[OrganizationStatus.OFFBOARDED]
        )

    async def test_offboarded_blocks_payments(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        organization.set_status(OrganizationStatus.OFFBOARDED)
        assert organization.can_accept_payments is False
        assert organization.can_renew_subscriptions is False
        assert organization.can_refund is False

    @pytest.mark.parametrize(
        "target",
        [
            OrganizationStatus.ACTIVE,
            OrganizationStatus.DENIED,
            OrganizationStatus.OFFBOARDING,
        ],
    )
    async def test_offboarded_is_terminal_except_blocked(
        self,
        target: OrganizationStatus,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDED
        with pytest.raises(InvalidStatusTransitionError):
            organization.set_status(target)

    async def test_offboarding_can_go_to_denied(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.OFFBOARDING
        organization.set_status(OrganizationStatus.DENIED)
        assert organization.status == OrganizationStatus.DENIED

    async def test_denied_can_go_to_offboarding(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.DENIED
        organization.set_status(OrganizationStatus.OFFBOARDING)
        assert organization.status == OrganizationStatus.OFFBOARDING

    @pytest.mark.parametrize(
        "current",
        [
            OrganizationStatus.CREATED,
            OrganizationStatus.ACTIVE,
            OrganizationStatus.BLOCKED,
        ],
    )
    async def test_only_denied_can_go_to_offboarding(
        self,
        current: OrganizationStatus,
        organization: Organization,
    ) -> None:
        organization.status = current
        with pytest.raises(InvalidStatusTransitionError):
            organization.set_status(OrganizationStatus.OFFBOARDING)

    async def test_self_transition_is_noop(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.BLOCKED
        organization.set_status(OrganizationStatus.BLOCKED)
        assert organization.status == OrganizationStatus.BLOCKED

    @pytest.mark.parametrize(
        "target",
        [
            OrganizationStatus.DENIED,
            OrganizationStatus.OFFBOARDING,
        ],
    )
    async def test_blocked_only_transitions_to_active_or_created(
        self,
        target: OrganizationStatus,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.BLOCKED
        with pytest.raises(InvalidStatusTransitionError):
            organization.set_status(target)

    @pytest.mark.parametrize(
        "previous_status",
        [OrganizationStatus.DENIED, OrganizationStatus.BLOCKED],
    )
    async def test_reactivation_to_created_is_allowed(
        self,
        previous_status: OrganizationStatus,
        organization: Organization,
    ) -> None:
        organization.status = previous_status
        organization.set_status(OrganizationStatus.CREATED)
        assert organization.status == OrganizationStatus.CREATED


@pytest.mark.anyio
class TestCapabilityOverrides:
    """Capability overrides flip enforcement gates without changing status."""

    async def test_checkout_payments_override_blocks_active_org(
        self,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        assert organization.capabilities is not None
        organization.capabilities = {
            **organization.capabilities,
            "checkout_payments": False,
        }

        assert organization.can_accept_payments is False

    async def test_can_authenticate_follows_api_access_capability(
        self,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        assert organization.can_authenticate is True
        assert organization.capabilities is not None

        organization.capabilities = {
            **organization.capabilities,
            "api_access": False,
        }
        assert organization.can_authenticate is False

    async def test_can_access_dashboard_follows_dashboard_access_capability(
        self,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        assert organization.can_access_dashboard is True
        assert organization.capabilities is not None

        organization.capabilities = {
            **organization.capabilities,
            "dashboard_access": False,
        }
        assert organization.can_access_dashboard is False


@pytest.mark.anyio
class TestSetStatusCapabilities:
    @pytest.mark.parametrize("previous_status", list(OrganizationStatus))
    @pytest.mark.parametrize("status", list(OrganizationStatus))
    async def test_defaults_move_to_new_status_defaults(
        self,
        previous_status: OrganizationStatus,
        status: OrganizationStatus,
    ) -> None:
        assert (
            transition_capabilities(
                {**STATUS_CAPABILITIES[previous_status]}, previous_status, status
            )
            == STATUS_CAPABILITIES[status]
        )

    async def test_set_status_preserves_overrides(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.ACTIVE
        organization.capabilities = {
            **STATUS_CAPABILITIES[OrganizationStatus.ACTIVE],
            "dashboard_access": False,
        }

        organization.set_status(OrganizationStatus.DENIED)

        assert organization.capabilities == {
            **STATUS_CAPABILITIES[OrganizationStatus.DENIED],
            "dashboard_access": False,
        }

    async def test_set_status_moves_non_overridden_capabilities(
        self,
        organization: Organization,
    ) -> None:
        organization.status = OrganizationStatus.DENIED
        organization.capabilities = {
            **STATUS_CAPABILITIES[OrganizationStatus.DENIED],
            "dashboard_access": False,
        }

        organization.set_status(OrganizationStatus.ACTIVE)

        assert organization.capabilities == {
            **STATUS_CAPABILITIES[OrganizationStatus.ACTIVE],
            "dashboard_access": False,
        }


@pytest.mark.anyio
class TestSetCapability:
    async def test_flips_value(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        assert organization.capabilities is not None
        assert organization.capabilities["refunds"] is True

        result = await organization_service.set_capability(
            session,
            organization,
            "refunds",
            False,
            reason="Investigating refund activity",
        )

        assert result.capabilities is not None
        assert result.capabilities["refunds"] is False
        assert result.capabilities["checkout_payments"] is True

    async def test_appends_internal_note_with_reason(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        organization.internal_notes = None

        await organization_service.set_capability(
            session,
            organization,
            "refunds",
            False,
            reason="Manual ops hold",
            admin_email="ops@polar.sh",
        )

        notes = await _notes(session, organization)
        assert "Capability 'refunds' disabled by ops@polar.sh" in notes
        assert "Reason: Manual ops hold" in notes

    async def test_noop_when_unchanged(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.ACTIVE)
        organization.internal_notes = None
        initial = dict(organization.capabilities or {})

        await organization_service.set_capability(
            session,
            organization,
            "refunds",
            True,
            reason="Already enabled, should not change",
        )

        assert organization.capabilities == initial
        assert await _notes(session, organization) == ""

    async def test_status_transition_keeps_override(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        organization.set_status(OrganizationStatus.DENIED)
        await organization_service.set_capability(
            session,
            organization,
            "refunds",
            True,
            reason="Permit refunds while checkout is disabled",
        )
        assert organization.capabilities is not None
        assert organization.capabilities["refunds"] is True

        organization.set_status(OrganizationStatus.CREATED)
        assert organization.capabilities is not None
        assert organization.capabilities["refunds"] is True
        assert organization.capabilities["checkout_payments"] is False


@pytest.mark.anyio
class TestChangeOwnerRoleSwap:
    """
    `change_owner` swaps `UserOrganization.role`: the previous `owner` is
    demoted to `admin`, and the new owner is promoted to `owner`. The flow
    no longer touches `Account.admin_id`; ownership is driven entirely
    by `UserOrganization.role`.
    """

    async def test_swaps_owner_role_on_owner_change(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
        user_second: User,
    ) -> None:
        previous_owner_uo = UserOrganization(
            user_id=user.id,
            organization_id=organization.id,
            role=OrganizationRole.owner,
        )
        new_owner_uo = UserOrganization(
            user_id=user_second.id,
            organization_id=organization.id,
            role=OrganizationRole.member,
        )
        await save_fixture(previous_owner_uo)
        await save_fixture(new_owner_uo)

        await save_fixture(user_second)

        await organization_service.change_owner(
            session,
            new_owner_id=user_second.id,
            organization_id=organization.id,
        )

        previous = await user_organization_service.get_by_user_and_org(
            session, user.id, organization.id
        )
        new = await user_organization_service.get_by_user_and_org(
            session, user_second.id, organization.id
        )
        assert previous is not None
        assert new is not None
        assert previous.role == OrganizationRole.admin
        assert new.role == OrganizationRole.owner

    async def test_no_previous_owner_promotes_new_owner(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
        user_second: User,
    ) -> None:
        # Edge case: org has no current `owner` (shouldn't happen in
        # production post-backfill, but the swap should still promote
        # the new owner rather than blow up).
        previous_member_uo = UserOrganization(
            user_id=user.id,
            organization_id=organization.id,
            role=OrganizationRole.member,
        )
        new_owner_uo = UserOrganization(
            user_id=user_second.id,
            organization_id=organization.id,
            role=OrganizationRole.member,
        )
        await save_fixture(previous_member_uo)
        await save_fixture(new_owner_uo)

        await save_fixture(user_second)

        await organization_service.change_owner(
            session,
            new_owner_id=user_second.id,
            organization_id=organization.id,
        )

        previous = await user_organization_service.get_by_user_and_org(
            session, user.id, organization.id
        )
        new = await user_organization_service.get_by_user_and_org(
            session, user_second.id, organization.id
        )
        assert previous is not None
        assert new is not None
        assert previous.role == OrganizationRole.member
        assert new.role == OrganizationRole.owner


@pytest.mark.anyio
class TestCancelExpiredOrganizationsSubscriptions:
    async def test_enqueues_for_expired_org(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")
        organization.status = OrganizationStatus.DENIED
        organization.status_updated_at = datetime.now(UTC) - timedelta(days=8)
        await save_fixture(organization)
        await create_active_subscription(
            save_fixture, product=product, customer=customer
        )

        result = await organization_service.cancel_expired_organizations_subscriptions(
            session
        )

        assert organization.id in {org.id for org in result}
        enqueue_job_mock.assert_called_once_with(
            "subscription.cancel_for_organization",
            organization_id=organization.id,
        )

    async def test_skips_recent_org(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.organization.service.enqueue_job")
        organization.status = OrganizationStatus.DENIED
        organization.status_updated_at = datetime.now(UTC) - timedelta(days=1)
        await save_fixture(organization)
        await create_active_subscription(
            save_fixture, product=product, customer=customer
        )

        result = await organization_service.cancel_expired_organizations_subscriptions(
            session
        )

        assert organization.id not in {org.id for org in result}
        enqueue_job_mock.assert_not_called()


@pytest.mark.anyio
class TestUpdateSSOEnforcement:
    @pytest.mark.auth
    async def test_enabling_revokes_tokens(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        revoke_mock = mocker.patch.object(
            oauth2_token_service, "revoke_for_sso_enforcement"
        )
        organization.sso_enforced = False
        session.add(organization)
        await session.flush()

        await organization_service.update(
            session, organization, OrganizationUpdate(sso_enforced=True)
        )

        revoke_mock.assert_awaited_once_with(session, organization.id)

    @pytest.mark.auth
    async def test_already_enforced_does_not_revoke(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        revoke_mock = mocker.patch.object(
            oauth2_token_service, "revoke_for_sso_enforcement"
        )
        organization.sso_enforced = True
        session.add(organization)
        await session.flush()

        await organization_service.update(
            session, organization, OrganizationUpdate(sso_enforced=True)
        )

        revoke_mock.assert_not_awaited()


@pytest.mark.anyio
class TestSetStatus:
    async def test_notifies_resend(
        self, mocker: MockerFixture, organization: Organization
    ) -> None:
        on_status_changed = mocker.patch(
            "polar.organization.service.resend_service.on_organization_status_changed"
        )

        organization_service.set_status(organization, OrganizationStatus.DENIED)

        assert organization.status == OrganizationStatus.DENIED
        on_status_changed.assert_called_once_with(
            organization.id, OrganizationStatus.ACTIVE, OrganizationStatus.DENIED
        )
