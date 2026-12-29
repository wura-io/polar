import typing
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Select,
    String,
    and_,
    case,
    false,
    func,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased, contains_eager, joinedload, with_polymorphic

from polar.authz.types import AccessibleOrganizationID
from polar.enums import PaymentProcessor
from polar.kit.repository import (
    RepositoryBase,
    RepositorySoftDeletionIDMixin,
    RepositorySoftDeletionMixin,
    RepositorySortingMixin,
    SortingClause,
)
from polar.kit.repository.base import Options
from polar.models import (
    AbacatePayConnection,
    AsaasConnection,
    Customer,
    MercadoPagoConnection,
    Order,
    Organization,
    OrganizationDomain,
    OrganizationSSOConnection,
    Subscription,
    User,
    UserOrganization,
)
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.discount import (
    Discount,
    DiscountDuration,
    DiscountPercentage,
    DiscountType,
)
from polar.models.order import OrderStatus
from polar.models.organization import (
    CAPABILITY_NAMES,
    STATUS_CAPABILITIES,
    OrganizationStatus,
)
from polar.models.subscription import SubscriptionStatus
from polar.models.user_organization import OrganizationRole

from .sorting import OrganizationSortProperty

# Maximum orgs the auto-offboard cron processes per run.
OFFBOARD_EXPIRED_BATCH_SIZE = 500

# Maximum orgs the subscription-cancellation cron processes per run.
CANCEL_SUBSCRIPTIONS_BATCH_SIZE = 500

# ``offboarded``, not ``offboarding``: offboarding intentionally keeps renewals
# on during the wind-down, so subscriptions are only cancelled once it completes.
SUBSCRIPTION_CANCELLATION_STATUSES = (
    OrganizationStatus.DENIED,
    OrganizationStatus.BLOCKED,
    OrganizationStatus.OFFBOARDED,
)


def _transition_capabilities_expression(
    previous_statuses: Sequence[OrganizationStatus], status: OrganizationStatus
) -> ColumnElement[typing.Any]:
    def _bool(value: bool) -> ColumnElement[bool]:
        return true() if value else false()

    new_defaults = STATUS_CAPABILITIES[status]
    entries: list[ColumnElement[typing.Any]] = []
    for name in CAPABILITY_NAMES:
        current = Organization.capabilities[name].as_boolean()
        is_previous_default = or_(
            *(
                and_(
                    Organization.status == previous_status,
                    func.coalesce(
                        current,
                        _bool(STATUS_CAPABILITIES[previous_status][name]),
                    )
                    == _bool(STATUS_CAPABILITIES[previous_status][name]),
                )
                for previous_status in previous_statuses
            )
        )
        entries.append(literal(name, String))
        entries.append(
            case((is_previous_default, _bool(new_defaults[name])), else_=current)
        )
    return func.jsonb_build_object(*entries)


class OrganizationRepository(
    RepositorySortingMixin[Organization, OrganizationSortProperty],
    RepositorySoftDeletionIDMixin[Organization, UUID],
    RepositorySoftDeletionMixin[Organization],
    RepositoryBase[Organization],
):
    model = Organization

    def get_base_statement(
        self, *, include_deleted: bool = False
    ) -> Select[Organization]:
        return (
            super()
            .get_base_statement(include_deleted=include_deleted)
            .where(Organization.sandbox_of_id.is_(None))
        )

    def _sandbox_statement(self) -> Select[Organization]:
        principal = aliased(Organization)
        return (
            select(Organization)
            .join(Organization.sandbox_of.of_type(principal))
            .where(
                principal.can_authenticate,
                principal.status != OrganizationStatus.BLOCKED,
                ~Organization.is_deleted,
                Organization.status != OrganizationStatus.BLOCKED,
            )
            .options(contains_eager(Organization.sandbox_of.of_type(principal)))
        )

    async def get_sandbox_ids(
        self, principal_ids: set[AccessibleOrganizationID]
    ) -> dict[UUID, UUID]:
        statement = (
            self._sandbox_statement()
            .where(Organization.sandbox_of_id.in_(principal_ids))
            .with_only_columns(Organization.sandbox_of_id, Organization.id)
        )
        return {
            parent: child
            for parent, child in await self.session.execute(statement)
            if parent is not None
        }

    async def get_sandbox(self, principal_id: UUID) -> Organization | None:
        statement = self._sandbox_statement().where(
            Organization.sandbox_of_id == principal_id
        )
        return await self.get_one_or_none(statement)

    async def get_sandbox_parent_id(self, organization_id: UUID) -> UUID | None:
        statement = select(Organization.sandbox_of_id).where(
            Organization.id == organization_id
        )
        return (await self.session.execute(statement)).scalar_one()

    async def get_operational_by_id(
        self,
        organization_id: UUID,
        *,
        options: Options = (),
        for_update: bool = False,
        include_deleted: bool = False,
        include_blocked: bool = False,
    ) -> Organization | None:
        """Use only with an authorized or persisted resource's organization ID."""
        statement = (
            super()
            .get_base_statement(include_deleted=include_deleted)
            .where(Organization.id == organization_id)
            .options(joinedload(Organization.sandbox_of), *options)
        )
        if not include_blocked:
            statement = statement.where(
                Organization.status != OrganizationStatus.BLOCKED
            )
        if for_update:
            statement = statement.with_for_update(of=Organization).execution_options(
                populate_existing=True
            )
        return await self.get_one_or_none(statement)

    async def payment_connections(
        self, organization: Organization
    ) -> dict[PaymentProcessor, tuple[UUID, str]]:
        environment = (
            AsaasEnvironment.production
            if organization.live_payments
            else AsaasEnvironment.sandbox
        )
        providers = (
            select(
                AsaasConnection.id,
                AsaasConnection.account_id.cast(String),
                literal(PaymentProcessor.asaas.value),
            )
            .where(
                AsaasConnection.organization_id == organization.id,
                AsaasConnection.environment == environment,
                AsaasConnection.enabled,
                ~AsaasConnection.is_deleted,
            )
            .union_all(
                select(
                    AbacatePayConnection.id,
                    AbacatePayConnection.store_id,
                    literal(PaymentProcessor.abacatepay.value),
                ).where(
                    AbacatePayConnection.organization_id == organization.id,
                    AbacatePayConnection.dev_mode == (not organization.live_payments),
                    AbacatePayConnection.enabled,
                    ~AbacatePayConnection.is_deleted,
                ),
                select(
                    MercadoPagoConnection.id,
                    MercadoPagoConnection.seller_id,
                    literal(PaymentProcessor.mercadopago.value),
                ).where(
                    MercadoPagoConnection.organization_id == organization.id,
                    MercadoPagoConnection.live_mode == organization.live_payments,
                    MercadoPagoConnection.enabled,
                    ~MercadoPagoConnection.is_deleted,
                ),
            )
        )
        return {
            PaymentProcessor(processor): (connection_id, account[-6:])
            for connection_id, account, processor in await self.session.execute(
                providers
            )
        }

    async def preserve_payment_default(
        self, organization: Organization, processor: PaymentProcessor
    ) -> None:
        if organization.default_payment_processor is None:
            # Legacy organizations have at most one enabled provider.
            active = await self.payment_connections(organization)
            if len(active) <= 1:
                organization.default_payment_processor = next(iter(active), processor)

    async def get_legacy_test_organizations(
        self, principal_ids: Sequence[UUID]
    ) -> set[UUID]:
        test_connections = (
            select(AsaasConnection.organization_id)
            .where(AsaasConnection.environment == AsaasEnvironment.sandbox)
            .union(
                select(AbacatePayConnection.organization_id).where(
                    AbacatePayConnection.dev_mode
                ),
                select(MercadoPagoConnection.organization_id).where(
                    ~MercadoPagoConnection.live_mode
                ),
            )
        )
        return set(
            await self.session.scalars(
                select(Organization.id).where(
                    Organization.id.in_(principal_ids),
                    Organization.id.in_(test_connections),
                )
            )
        )

    async def get_missing_sandbox_ids(
        self, *, after: UUID | None, limit: int
    ) -> Sequence[UUID]:
        sandbox = aliased(Organization)
        statement = (
            select(Organization.id)
            .where(
                Organization.sandbox_of_id.is_(None),
                ~Organization.is_deleted,
                ~select(sandbox.id)
                .where(sandbox.sandbox_of_id == Organization.id)
                .exists(),
            )
            .order_by(Organization.id)
            .limit(limit)
        )
        if after is not None:
            statement = statement.where(Organization.id > after)
        return (await self.session.scalars(statement)).all()

    async def provision_sandboxes(self, principal_ids: Sequence[UUID]) -> int:
        if not principal_ids:
            return 0
        statement = (
            insert(Organization)
            .values(
                [
                    {
                        "sandbox_of_id": principal_id,
                        "customer_invoice_prefix": "TEST",
                        "status": OrganizationStatus.ACTIVE,
                        "capabilities": dict(
                            STATUS_CAPABILITIES[OrganizationStatus.ACTIVE]
                        ),
                    }
                    for principal_id in principal_ids
                ]
            )
            .on_conflict_do_nothing(
                index_elements=[Organization.sandbox_of_id],
                index_where=Organization.sandbox_of_id.is_not(None),
            )
            .returning(Organization.id)
        )
        return len((await self.session.scalars(statement)).all())

    @typing.overload
    async def get_by_id(
        self,
        id: UUID,
        *,
        options: Options = (),
        include_deleted: bool = False,
        include_blocked: bool = False,
        for_update: typing.Literal[False] = False,
    ) -> Organization | None: ...

    @typing.overload
    async def get_by_id(
        self,
        id: UUID,
        *,
        options: Options = (),
        include_deleted: bool = False,
        include_blocked: bool = False,
        for_update: typing.Literal[True],
        nowait: bool = False,
    ) -> Organization | None: ...

    async def get_by_id(
        self,
        id: UUID,
        *,
        options: Options = (),
        include_deleted: bool = False,
        include_blocked: bool = False,
        for_update: bool = False,
        nowait: bool = False,
    ) -> Organization | None:
        statement = (
            self.get_base_statement(include_deleted=include_deleted)
            .where(self.model.id == id)
            .options(*options)
        )

        if not include_blocked:
            statement = statement.where(self.model.status != OrganizationStatus.BLOCKED)

        if for_update:
            statement = statement.with_for_update(of=self.model, nowait=nowait)

        return await self.get_one_or_none(statement)

    async def get_by_slug(
        self,
        slug: str,
        include_deleted: bool = False,
        *,
        platform_id: UUID | None = None,
    ) -> Organization | None:
        statement = self.get_base_statement(include_deleted=include_deleted).where(
            Organization.platform_id == platform_id, Organization.slug == slug
        )
        return await self.get_one_or_none(statement)

    async def get_sso_enforced_by_domain(self, domain: str) -> Organization | None:
        statement = (
            self.get_base_statement()
            .join(
                OrganizationDomain,
                OrganizationDomain.organization_id == Organization.id,
            )
            .where(
                OrganizationDomain.domain == domain,
                Organization.platform_id.is_(None),
                OrganizationDomain.verified_at.is_not(None),
                OrganizationDomain.deleted_at.is_(None),
                Organization.sso_enforced.is_(True),
                Organization.feature_settings["sso_enabled"].as_boolean(),
                select(OrganizationSSOConnection.id)
                .where(
                    OrganizationSSOConnection.organization_id == Organization.id,
                    OrganizationSSOConnection.enabled.is_(True),
                    OrganizationSSOConnection.deleted_at.is_(None),
                )
                .exists(),
            )
        )
        return await self.get_one_or_none(statement)

    async def slug_exists(self, slug: str, *, platform_id: UUID | None = None) -> bool:
        """Check if slug is taken or reserved, including by soft-deleted organizations.

        Soft-deleted organizations are included to prevent slug reuse,
        ensuring backoffice links continue to work.
        """
        if (
            await self.get_by_slug(slug, include_deleted=True, platform_id=platform_id)
            is not None
        ):
            return True
        return len(await self.get_all_reserving_slug(slug, platform_id=platform_id)) > 0

    async def get_all_reserving_slug(
        self, slug: str, *, platform_id: UUID | None = None
    ) -> list[Organization]:
        statement = self.get_base_statement(include_deleted=True).where(
            Organization.platform_id == platform_id,
            Organization.slug_history.contains([{"slug": slug}]),
        )
        organizations = await self.get_all(statement)
        return [
            organization
            for organization in organizations
            if organization.reserves_slug(slug)
        ]

    async def has_orders(self, organization_id: UUID) -> bool:
        statement = select(
            select(Order.id).where(Order.organization_id == organization_id).exists()
        )
        result = await self.session.execute(statement)
        return result.scalar_one()

    async def external_id_exists(self, platform_id: UUID, external_id: str) -> bool:
        statement = self.get_base_statement(include_deleted=True).where(
            Organization.platform_id == platform_id,
            Organization.external_id == external_id,
        )
        return await self.get_one_or_none(statement) is not None

    async def get_by_customer(self, customer_id: UUID) -> Organization:
        statement = (
            super()
            .get_base_statement()
            .join(Customer, Customer.organization_id == Organization.id)
            .where(Customer.id == customer_id)
            .options(joinedload(Organization.sandbox_of))
        )
        return await self.get_one(statement)

    async def get_all_by_user(self, user: UUID) -> Sequence[Organization]:
        statement = (
            self.get_base_statement()
            .join(UserOrganization)
            .where(
                UserOrganization.user_id == user,
                ~UserOrganization.is_deleted,
                Organization.status != OrganizationStatus.BLOCKED,
            )
        )
        return await self.get_all(statement)

    async def get_offboarding_past_period(
        self, cutoff: datetime, *, limit: int = OFFBOARD_EXPIRED_BATCH_SIZE
    ) -> Sequence[Organization]:
        """Offboarding orgs past the merchant wind-down floor.

        Floor = when the org entered offboarding (``status_updated_at``,
        falling back to ``created_at``). The last-paid-order / chargeback
        gate is checked per org by the follow-up task, not here: a joined
        ``MAX(orders.created_at)`` timed out the production cron.
        """
        status_entered_at = func.coalesce(
            Organization.status_updated_at, Organization.created_at
        )
        statement = (
            self.get_base_statement()
            .where(
                Organization.status == OrganizationStatus.OFFBOARDING,
                status_entered_at <= cutoff,
            )
            .order_by(status_entered_at.asc())
            .limit(limit)
        )
        return await self.get_all(statement)

    async def get_status_cancellation_expired(
        self, cutoff: datetime, *, limit: int = CANCEL_SUBSCRIPTIONS_BATCH_SIZE
    ) -> Sequence[Organization]:
        """Orgs denied, blocked, or offboarded past the cutoff that still have a
        cancelable (billable or paused) subscription.

        The ``EXISTS`` gate makes the scan idempotent: once an org's
        subscriptions are all cancelled it drops out and is not re-enqueued.
        Falls back to ``created_at`` when ``status_updated_at`` is unset, so a
        terminal org with a legacy null timestamp is still wound down.
        """
        has_cancelable_subscription = (
            select(Subscription.id)
            .where(
                Subscription.organization_id == Organization.id,
                Subscription.status.in_(SubscriptionStatus.cancelable_statuses()),
                Subscription.ended_at.is_(None),
                Subscription.deleted_at.is_(None),
            )
            .correlate(Organization)
            .exists()
        )
        status_entered_at = func.coalesce(
            Organization.status_updated_at, Organization.created_at
        )
        statement = (
            self.get_base_statement()
            .where(
                Organization.status.in_(SUBSCRIPTION_CANCELLATION_STATUSES),
                status_entered_at <= cutoff,
                has_cancelable_subscription,
            )
            .order_by(status_entered_at.asc())
            .limit(limit)
        )
        return await self.get_all(statement)

    async def get_last_paid_order_at(self, organization_id: UUID) -> datetime | None:
        """Most recent paid (not fully refunded) order date for an org.

        Chargeback-risk anchor for a single organization — used by the
        per-org auto-offboard task and the backoffice remaining-window UI.
        """
        statement = select(func.max(Order.created_at)).where(
            Order.organization_id == organization_id,
            Order.status.in_(OrderStatus.paid_statuses()),
            Order.deleted_at.is_(None),
        )
        result = await self.session.execute(statement)
        return result.scalar_one_or_none()

    def get_sorting_clause(self, property: OrganizationSortProperty) -> SortingClause:
        match property:
            case OrganizationSortProperty.created_at:
                return self.model.created_at
            case OrganizationSortProperty.slug:
                return self.model.slug
            case OrganizationSortProperty.organization_name:
                return self.model.name
            case OrganizationSortProperty.days_in_status:
                # Calculate days since status was last updated
                return (
                    func.extract(
                        "epoch",
                        func.now()
                        - func.coalesce(
                            self.model.status_updated_at, self.model.modified_at
                        ),
                    )
                    / 86400
                )

    def get_statement_by_org_ids(
        self, org_ids: set[AccessibleOrganizationID], *, include_blocked: bool = False
    ) -> Select[Organization]:
        statement = self.get_base_statement().where(Organization.id.in_(org_ids))
        if not include_blocked:
            statement = statement.where(
                Organization.status != OrganizationStatus.BLOCKED
            )
        return statement

    async def get_owner_user(self, organization: Organization) -> User | None:
        """Get the owner of the organization."""
        statement = (
            select(User)
            .join(UserOrganization, UserOrganization.user_id == User.id)
            .where(
                UserOrganization.organization_id == organization.id,
                UserOrganization.role == OrganizationRole.owner,
                ~UserOrganization.is_deleted,
                ~User.is_deleted,
            )
        )
        result = await self.session.execute(statement)
        return result.unique().scalar_one_or_none()

    async def count_paid_orders_by_organization(self, organization_id: UUID) -> int:
        """Count paid or in-flight orders for all customers of this organization.

        Excludes $0 orders (e.g. free products or fully discounted orders)
        so that test accounts with only free activity can self-serve delete.

        Also excludes ``void`` (never collected) and ``draft`` (never finalized)
        orders, which carry ``total_amount > 0`` but are not paid by any
        definition in the codebase (``OrderStatus.paid_statuses()`` nor
        ``Order.paid``). ``pending`` is kept so an in-flight payment that later
        settles does not land on a soft-deleted org.
        """
        statement = (
            select(func.count(Order.id))
            .join(Customer, Order.customer_id == Customer.id)
            .where(
                Order.organization_id == organization_id,
                ~Customer.is_deleted,
                Order.total_amount > 0,
                Order.status.in_(
                    [
                        OrderStatus.paid,
                        OrderStatus.refunded,
                        OrderStatus.partially_refunded,
                        OrderStatus.pending,
                    ]
                ),
            )
        )
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def count_paid_active_subscriptions_by_organization(
        self, organization_id: UUID
    ) -> int:
        """Count active subscriptions that involve real payments.

        Excludes free subscriptions (amount == 0) when they are inherently
        free or permanently free via a forever discount. Subscriptions made
        temporarily free by a once/repeating discount are still counted,
        since they will become paid when the discount expires.
        """
        discount = with_polymorphic(Discount, [DiscountPercentage])
        statement = (
            select(func.count(Subscription.id))
            .join(Customer, Subscription.customer_id == Customer.id)
            .outerjoin(discount, Subscription.discount_id == discount.id)
            .where(
                Subscription.organization_id == organization_id,
                ~Customer.is_deleted,
                Subscription.status.in_(SubscriptionStatus.active_statuses()),
                ~(
                    (Subscription.amount == 0)
                    & (
                        Subscription.discount_id.is_(None)
                        | (
                            (discount.type == DiscountType.percentage)
                            & (discount.DiscountPercentage.basis_points == 10000)
                            & (discount.duration == DiscountDuration.forever)
                        )
                    )
                ),
            )
        )
        result = await self.session.execute(statement)
        return result.scalar() or 0

    async def increment_customer_invoice_next_number(
        self, organization_id: UUID
    ) -> int:
        """
        Atomically increment customer_invoice_next_number and return the value
        before increment.
        """
        stmt = (
            update(Organization)
            .where(Organization.id == organization_id)
            .values(
                customer_invoice_next_number=Organization.customer_invoice_next_number
                + 1
            )
            .returning(Organization.customer_invoice_next_number)
        )
        result = await self.session.execute(stmt)
        next_number = result.scalar_one()
        return next_number - 1

    async def get_all_by_owner_user(self, user_id: UUID) -> Sequence[Organization]:
        statement = (
            self.get_base_statement()
            .join(
                UserOrganization,
                UserOrganization.organization_id == Organization.id,
            )
            .where(
                UserOrganization.user_id == user_id,
                UserOrganization.role == OrganizationRole.owner,
                ~UserOrganization.is_deleted,
            )
        )
        return await self.get_all(statement)

    async def get_ids_with_feature(
        self, organization_ids: set[UUID], *features: str
    ) -> set[UUID]:
        statement = select(Organization.id).where(
            Organization.id.in_(organization_ids),
            or_(
                *(
                    Organization.feature_settings[feature].as_boolean().is_(True)
                    for feature in features
                )
            ),
        )
        result = await self.session.execute(statement)
        return set(result.scalars().all())
