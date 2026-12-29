import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast
from urllib.parse import urlparse
from uuid import UUID

import structlog
from polar_currency import PresentmentCurrency
from pydantic import MISSING, BaseModel, Field, TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.exc import IntegrityError

from polar.agent.repository import AgentRepository
from polar.auth.models import AuthSubject, is_agent, is_platform, is_user
from polar.authz.service import get_accessible_org_ids
from polar.catalog.service import catalog as catalog_service
from polar.config import settings
from polar.customer.repository import CustomerRepository
from polar.declarative_config.guard import DeclarativeConfigManaged
from polar.enums import InvoiceNumbering, SubscriptionProrationBehavior
from polar.exceptions import (
    NotPermitted,
    PolarError,
    PolarRequestValidationError,
    ValidationError,
)
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.resend.service import resend as resend_service
from polar.kit.anonymization import anonymize_email_for_deletion, anonymize_for_deletion
from polar.kit.pagination import PaginationParams
from polar.kit.repository import Options
from polar.kit.sorting import Sorting
from polar.models import (
    Agent,
    BackofficeNote,
    BackofficeUser,
    Customer,
    Organization,
    Platform,
    User,
    UserOrganization,
)
from polar.models.benefit import BenefitType
from polar.models.organization import (
    DEFAULT_TRIAL_ENDED_REACTIVATION_PERIOD,
    STATUS_CAPABILITIES,
    CapabilityName,
    OrganizationCapabilities,
    OrganizationCustomerPortalSettings,
    OrganizationDetails,
    OrganizationDisputeSettings,
    OrganizationStatus,
    build_email_sender_name,
    build_hosted_portal_url,
    build_sender_email_address,
    build_statement_descriptor,
)
from polar.models.user_organization import OrganizationRole
from polar.models.webhook_endpoint import WebhookEventType
from polar.oauth2.service.oauth2_token import (
    oauth2_token as oauth2_token_service,
)
from polar.organization_domain.repository import OrganizationDomainRepository
from polar.organization_email.service import (
    organization_email as organization_email_service,
)
from polar.postgres import AsyncReadSession, AsyncSession, sql
from polar.posthog import posthog
from polar.product.repository import ProductRepository
from polar.user_organization.service import (
    user_organization as user_organization_service,
)
from polar.webhook.service import webhook as webhook_service
from polar.worker import enqueue_job

from .repository import (
    OFFBOARD_EXPIRED_BATCH_SIZE,
    OrganizationRepository,
)
from .schemas import (
    BUSINESS_SETTINGS,
    OrganizationCreate,
    OrganizationDeletionBlockedReason,
    OrganizationSlugAvailability,
    OrganizationSlugChange,
    OrganizationSlugPreview,
    OrganizationSlugState,
    OrganizationUpdate,
    SlugInput,
)
from .sorting import OrganizationSortProperty

log = structlog.get_logger()

_slug_input_adapter: TypeAdapter[str] = TypeAdapter(SlugInput)


def _build_slug_preview(slug: str, name: str) -> OrganizationSlugPreview:
    display_name = name.strip() or slug
    descriptor = build_statement_descriptor(slug)
    return OrganizationSlugPreview(
        customer_portal_url=build_hosted_portal_url(slug),
        statement_descriptor=descriptor,
        invoice_prefix=slug.upper(),
        invoice_sender_name=display_name,
        email_sender_name=build_email_sender_name(display_name),
        email_sender_address=build_sender_email_address(slug),
    )


# Benefit types that deliver nothing to the customer without a merchant API
# integration: `feature_flag` (the merchant's app has to read the flag via the
# API) and `meter_credit` (the credit is only meaningful once the merchant
# ingests usage events via the API).
_CHECKOUT_API_ONLY_BENEFITS: frozenset[BenefitType] = frozenset(
    {BenefitType.feature_flag, BenefitType.meter_credit}
)

# Every other benefit delivers something on
# its own — Polar grants it automatically (downloadables, license_keys,
# github_repository, discord, slack_shared_channel) or the customer sees it in
# their portal (custom note).
_CHECKOUT_FULFILLABLE_BENEFITS: frozenset[BenefitType] = (
    frozenset(BenefitType) - _CHECKOUT_API_ONLY_BENEFITS
)

# Hosting domains where it's unreasonable to expect the organization's support email to
# match the website domain — e.g. a user whose product is hosted at `x.framer.com`
# won't have `@framer.com` email.
_HOSTED_WEBSITE_DOMAINS: frozenset[str] = frozenset(
    {
        "chromewebstore.google.com",
        "figma.com",
        "github.com",
        "framer.com",
    }
)


def _website_domain(website: str | None) -> str | None:
    if not website:
        return None
    host = urlparse(website).hostname
    return host.removeprefix("www.") if host else None


def _is_hosted_website_domain(website_domain: str) -> bool:
    return any(
        website_domain == d or website_domain.endswith(f".{d}")
        for d in _HOSTED_WEBSITE_DOMAINS
    )


def _email_domain_matches_website(email_domain: str, website_domain: str) -> bool:
    """Whether the support email domain belongs to the website's domain.

    A subdomain relationship in either direction counts as a match, so a
    `support@example.com` email is accepted for a website hosted on a subdomain
    like `app.example.com`, and vice versa.
    """
    if email_domain == website_domain:
        return True
    return website_domain.endswith(f".{email_domain}") or email_domain.endswith(
        f".{website_domain}"
    )


def _append_internal_note(
    session: AsyncSession,
    organization: Organization,
    message: str,
    *,
    reason: str | None = None,
    author: BackofficeUser | None = None,
) -> None:
    body = f"{message}\nReason: {reason}" if reason else message
    session.add(BackofficeNote(organization=organization, author=author, body=body))


def _merge_customer_portal_settings(
    stored: OrganizationCustomerPortalSettings,
    update: OrganizationCustomerPortalSettings,
) -> OrganizationCustomerPortalSettings:
    merged: dict[str, Any] = {**stored}
    for key, value in update.items():
        current = merged.get(key)
        merged[key] = (
            {**current, **value}
            if isinstance(current, dict) and isinstance(value, dict)
            else value
        )
    return cast(OrganizationCustomerPortalSettings, merged)


class PaymentStatusResponse(BaseModel):
    """Service-level response for payment status."""

    payment_ready: bool = Field(
        description="Whether the organization is ready to accept payments"
    )
    organization_status: OrganizationStatus = Field(
        description="Current organization status"
    )


class OrganizationDeletionCheckResult(BaseModel):
    """Result of checking if an organization can be deleted."""

    can_delete_immediately: bool = Field(
        description="Whether the organization can be deleted immediately"
    )
    blocked_reasons: list[OrganizationDeletionBlockedReason] = Field(
        default_factory=list,
        description="Reasons why immediate deletion is blocked",
    )


class OrganizationError(PolarError): ...


class ActivationGate(StrEnum):
    details = "Organization details submitted"


@dataclass(frozen=True)
class ActivationRequirement:
    gate: ActivationGate
    missing: str | None = None

    @property
    def label(self) -> str:
        return self.gate.value

    @property
    def ready(self) -> bool:
        return self.missing is None


@dataclass(frozen=True)
class ActivationReadiness:
    requirements: tuple[ActivationRequirement, ...]

    @property
    def is_ready(self) -> bool:
        return all(requirement.ready for requirement in self.requirements)

    @property
    def missing(self) -> list[ActivationRequirement]:
        return [
            requirement for requirement in self.requirements if not requirement.ready
        ]


_AGENT_ONE_ORGANIZATION_MESSAGE = "An agent can only create one organization."


def _organization_exists_error(
    field: str, value: str | None
) -> PolarRequestValidationError:
    return PolarRequestValidationError(
        [
            {
                "loc": ("body", field),
                "msg": f"An organization with this {field} already exists.",
                "type": "value_error",
                "input": value,
            }
        ]
    )


class CannotCreateOrganizationError(OrganizationError):
    def __init__(
        self,
        message: str = (
            "You cannot create an organization from a session restricted to a "
            "specific organization."
        ),
    ) -> None:
        super().__init__(message, 403)


class DisputeAutoAcceptNotEnabled(OrganizationError):
    def __init__(self) -> None:
        super().__init__(
            "Dispute auto-accept is not enabled for this organization.",
            403,
        )


class SSOEnforcementRequiresConnection(OrganizationError):
    def __init__(self) -> None:
        super().__init__(
            "This organization must have an enabled SSO connection before SSO "
            "can be enforced.",
            409,
        )


class SlugChangeLimitReached(OrganizationError):
    def __init__(self) -> None:
        super().__init__(
            "You already changed your slug. "
            "You can only change your slug once every 180 days.",
            403,
        )


class OrganizationService:
    async def list(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        *,
        slug: str | None = None,
        external_id: Sequence[str] | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[OrganizationSortProperty]] = (
            (OrganizationSortProperty.created_at, False),
        ),
    ) -> tuple[Sequence[Organization], int]:
        repository = OrganizationRepository.from_session(session)
        org_ids = await get_accessible_org_ids(session, auth_subject)
        statement = repository.get_statement_by_org_ids(
            org_ids, include_blocked=is_platform(auth_subject)
        )

        if slug is not None:
            statement = statement.where(
                Organization.platform_id.is_(None), Organization.slug == slug
            )
        if external_id is not None:
            statement = statement.where(Organization.external_id.in_(external_id))

        statement = repository.apply_sorting(statement, sorting)

        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def get(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        id: uuid.UUID,
        *,
        options: Options = (),
    ) -> Organization | None:
        repository = OrganizationRepository.from_session(session)
        org_ids = await get_accessible_org_ids(session, auth_subject)
        statement = (
            repository.get_statement_by_org_ids(
                org_ids, include_blocked=is_platform(auth_subject)
            )
            .where(Organization.id == id)
            .options(*options)
        )
        return await repository.get_one_or_none(statement)

    async def get_anonymous(
        self,
        session: AsyncReadSession,
        id: uuid.UUID,
        *,
        options: Options = (),
    ) -> Organization | None:
        """Use it with precaution! Get organization by ID for anonymous users."""
        repository = OrganizationRepository.from_session(session)
        statement = (
            repository.get_base_statement()
            .where(Organization.status != OrganizationStatus.BLOCKED)
            .where(Organization.id == id)
            .options(*options)
        )

        return await repository.get_one_or_none(statement)

    async def check_slug_availability(
        self, session: AsyncReadSession, slug: str, name: str
    ) -> OrganizationSlugAvailability:
        """Check whether a slug is valid and available for a new organization.

        Runs the slug through `SlugInput` (the same validator used when
        creating an organization) and reports invalid slugs as unavailable
        rather than as a 422.
        """
        try:
            normalized = _slug_input_adapter.validate_python(slug)
        except PydanticValidationError:
            return OrganizationSlugAvailability(available=False, preview=None)

        repository = OrganizationRepository.from_session(session)
        return OrganizationSlugAvailability(
            available=not await repository.slug_exists(normalized),
            preview=_build_slug_preview(normalized, name),
        )

    async def create(
        self,
        session: AsyncSession,
        create_schema: OrganizationCreate,
        auth_subject: AuthSubject[Platform | User | Agent],
    ) -> Organization:
        if auth_subject.organization_ids is not None:
            raise CannotCreateOrganizationError()
        if is_agent(auth_subject) and auth_subject.subject.organization_id is not None:
            raise CannotCreateOrganizationError(_AGENT_ONE_ORGANIZATION_MESSAGE)

        platform = auth_subject.subject if is_platform(auth_subject) else None
        platform_id = platform.id if platform is not None else None
        slug = create_schema.slug
        if platform is None:
            self._check_non_platform_create(create_schema)

        repository = OrganizationRepository.from_session(session)
        if slug is not None and await repository.slug_exists(
            slug, platform_id=platform_id
        ):
            raise _organization_exists_error("slug", slug)
        external_id = create_schema.external_id
        if (
            platform_id is not None
            and external_id is not None
            and await repository.external_id_exists(platform_id, external_id)
        ):
            raise _organization_exists_error("external_id", external_id)

        create_data = create_schema.model_dump(
            exclude_unset=True,
            exclude_none=True,
            exclude={"socials", "customer_invoice_prefix"},
        )
        create_data["feature_settings"] = {
            **create_data.get("feature_settings", {}),
            # Meter cycling is GA, but API versions up to 2026-10 still expose the
            # flag. Drop this once those versions no longer read it.
            "meter_cycling_enabled": True,
        }
        if "subscription_settings" in create_data:
            create_data["subscription_settings"] = {
                "trial_ended_reactivation_period": (
                    DEFAULT_TRIAL_ENDED_REACTIVATION_PERIOD
                ),
                **create_data["subscription_settings"],
            }
        if slug:
            create_data["status"] = OrganizationStatus.ACTIVE
            create_data["capabilities"] = {
                **STATUS_CAPABILITIES[OrganizationStatus.ACTIVE]
            }
            create_data["status_updated_at"] = datetime.now(UTC)

        organization_id = Organization.generate_id()
        customer_invoice_prefix = create_schema.customer_invoice_prefix
        if customer_invoice_prefix is MISSING:
            customer_invoice_prefix = (
                slug.upper() if slug is not None else str(organization_id)[:8].upper()
            )
        try:
            async with session.begin_nested():
                organization = await repository.create(
                    Organization(
                        **create_data,
                        id=organization_id,
                        platform=platform,
                        customer_invoice_prefix=customer_invoice_prefix,
                    )
                )
                await session.flush()
                await repository.provision_sandboxes([organization.id])
        except IntegrityError as e:
            if "external_id" in str(e.orig):
                raise _organization_exists_error("external_id", external_id) from e
            if "ix_organizations_platform_id_slug" in str(e.orig):
                raise _organization_exists_error("slug", slug) from e
            raise

        enqueue_job("organization.created", organization_id=organization.id)

        if platform is not None:
            return organization

        if is_agent(auth_subject):
            agent_repository = AgentRepository.from_session(session)
            agent = await agent_repository.set_organization(
                auth_subject.subject, organization
            )
            if agent is None:
                raise CannotCreateOrganizationError(_AGENT_ONE_ORGANIZATION_MESSAGE)
            posthog.agent_event(
                agent,
                "organization",
                "create",
                {
                    "organization_id": str(organization.id),
                    "organization_slug": organization.slug,
                },
            )
            return organization

        assert is_user(auth_subject)
        await self.set_up_for_owner(session, organization, auth_subject.subject)
        return organization

    def _check_non_platform_create(self, create_schema: OrganizationCreate) -> None:
        errors: list[ValidationError] = []
        if create_schema.slug is None:
            errors.append(
                {
                    "loc": ("body", "slug"),
                    "msg": "A slug is required.",
                    "type": "missing",
                    "input": None,
                }
            )
        platform_fields = {
            "external_id": create_schema.external_id,
            "customer_invoice_prefix": create_schema.customer_invoice_prefix,
        }
        for field, value in platform_fields.items():
            if value is not None and value is not MISSING:
                errors.append(
                    {
                        "loc": ("body", field),
                        "msg": "Only a platform can set this field.",
                        "type": "value_error",
                        "input": value,
                    }
                )
        if errors:
            raise PolarRequestValidationError(errors)

    async def set_up_for_owner(
        self, session: AsyncSession, organization: Organization, owner: User
    ) -> None:
        """Make `owner` the owner of a new organization and run its setup."""
        await self.add_user(
            session,
            organization,
            owner,
            role=OrganizationRole.owner,
        )

        posthog.user_event(
            owner,
            "organizations",
            "create",
            "done",
            {
                "id": organization.id,
                "name": organization.name,
                "slug": organization.slug,
            },
        )

    async def _validate_currency_change(
        self,
        session: AsyncSession,
        organization: Organization,
        new_currency: PresentmentCurrency,
    ) -> None:
        """Validate that all active products have the target currency."""
        if new_currency == organization.default_presentment_currency:
            return

        product_repo = ProductRepository.from_session(session)
        products_without_currency = await product_repo.get_products_without_currency(
            organization.id, new_currency
        )

        if products_without_currency:
            raise PolarRequestValidationError(
                [
                    {
                        "loc": ("body", "default_presentment_currency"),
                        "msg": (
                            "All active products must have prices in the new currency."
                        ),
                        "type": "value_error",
                        "input": new_currency,
                    }
                ]
            )

    async def update(
        self,
        session: AsyncSession,
        organization: Organization,
        update_schema: OrganizationUpdate,
    ) -> Organization:
        repository = OrganizationRepository.from_session(session)
        if (
            organization.sandbox_of_id is not None
            and update_schema.model_fields_set - BUSINESS_SETTINGS
        ):
            raise NotPermitted(
                "Shared organization settings must be changed in Production."
            )
        config_settings = None
        if organization.is_config_as_code_enabled:
            await session.refresh(organization, with_for_update=True)
            config_settings = catalog_service.get_settings(organization, None)

        if organization.onboarded_at is None:
            organization.onboarded_at = datetime.now(UTC)

        if update_schema.feature_settings is not MISSING:
            organization.feature_settings = {
                **organization.feature_settings,
                **update_schema.feature_settings.model_dump(
                    mode="json", exclude_unset=True
                ),
            }

        if update_schema.subscription_settings is not MISSING:
            if (
                update_schema.subscription_settings.get("proration_behavior")
                == SubscriptionProrationBehavior.reset
                and not organization.feature_settings.get(
                    "reset_proration_behavior_enabled"
                )
            ):
                raise PolarRequestValidationError(
                    [
                        {
                            "type": "value_error",
                            "loc": (
                                "body",
                                "subscription_settings",
                                "proration_behavior",
                            ),
                            "msg": "The 'reset' proration behavior is not enabled for this organization.",
                            "input": update_schema.subscription_settings[
                                "proration_behavior"
                            ],
                        }
                    ]
                )
            organization.subscription_settings = {
                "trial_ended_reactivation_period": (
                    organization.trial_ended_reactivation_period
                ),
                **update_schema.subscription_settings,
            }

        if update_schema.dispute_settings is not MISSING:
            if (
                update_schema.dispute_settings.auto_accept_below_amount is not None
                and not organization.is_dispute_auto_accept_enabled
            ):
                raise DisputeAutoAcceptNotEnabled()
            organization.dispute_settings = cast(
                OrganizationDisputeSettings,
                {
                    **organization.dispute_settings,
                    **update_schema.dispute_settings.model_dump(
                        mode="json", exclude_unset=True
                    ),
                },
            )

        if update_schema.customer_portal_settings is not MISSING:
            organization.customer_portal_settings = _merge_customer_portal_settings(
                organization.customer_portal_settings,
                update_schema.customer_portal_settings,
            )

        if update_schema.default_presentment_currency is not MISSING:
            await self._validate_currency_change(
                session, organization, update_schema.default_presentment_currency
            )

        sso_newly_enforced = (
            update_schema.sso_enforced is True and not organization.sso_enforced
        )

        update_dict = update_schema.model_dump(
            by_alias=True,
            exclude_unset=True,
            exclude={
                "profile_settings",
                "feature_settings",
                "subscription_settings",
                "dispute_settings",
                "customer_portal_settings",
                "details",
                "socials",
            },
        )

        if update_schema.details is not MISSING:
            organization.details = cast(
                OrganizationDetails, update_schema.details.model_dump()
            )

        previous_email = organization.email

        organization = await repository.update(organization, update_dict=update_dict)

        if config_settings is not None and config_settings != (
            catalog_service.get_settings(organization, None)
        ):
            raise DeclarativeConfigManaged()

        if organization.email != previous_email:
            await organization_email_service.track_change(session, organization)

        if sso_newly_enforced:
            await oauth2_token_service.revoke_for_sso_enforcement(
                session, organization.id
            )

        await self._after_update(session, organization)
        return organization

    async def get_slug_state(
        self, session: AsyncReadSession, organization: Organization
    ) -> OrganizationSlugState:
        repository = OrganizationRepository.from_session(session)
        editable = not (
            organization.has_recently_reserved_a_slug
            and await repository.has_orders(organization.id)
        )
        return OrganizationSlugState(
            slug=organization.slug,
            editable=editable,
            history=[
                OrganizationSlugChange(
                    slug=entry["slug"],
                    changed_at=entry["changed_at"],
                    released_at=entry.get("released_at"),
                )
                for entry in organization.slug_history
                if "changed_at" in entry
            ],
        )

    async def update_slug(
        self,
        session: AsyncSession,
        organization: Organization,
        slug: str,
        *,
        user: User | BackofficeUser,
    ) -> Organization:
        if slug == organization.slug:
            return organization

        repository = OrganizationRepository.from_session(session)
        has_orders = await repository.has_orders(organization.id)
        if (
            isinstance(user, User)
            and has_orders
            and organization.has_recently_reserved_a_slug
        ):
            raise SlugChangeLimitReached()

        existing = await repository.get_by_slug(
            slug, include_deleted=True, platform_id=organization.platform_id
        )
        reserving = await repository.get_all_reserving_slug(
            slug, platform_id=organization.platform_id
        )
        if (existing is not None and existing.id != organization.id) or any(
            reserving_organization.id != organization.id
            for reserving_organization in reserving
        ):
            raise PolarRequestValidationError(
                [
                    {
                        "loc": ("body", "slug"),
                        "msg": "An organization with this slug already exists.",
                        "type": "value_error",
                        "input": slug,
                    }
                ]
            )

        slug_history = organization.slug_history
        if organization.slug is not None:
            now = datetime.now(UTC).isoformat()
            entry: dict[str, Any] = {
                "slug": organization.slug,
                "changed_at": now,
                "backoffice_user_id"
                if isinstance(user, BackofficeUser)
                else "user_id": str(user.id),
            }
            # Without orders, no customer holds a link with the old slug.
            if not has_orders:
                entry["released_at"] = now
            slug_history = [*slug_history, entry]

        organization = await repository.update(
            organization,
            update_dict={
                "slug": slug,
                "slug_history": slug_history,
                "customer_invoice_prefix": slug.upper(),
            },
        )
        return organization

    async def release_slug(
        self, session: AsyncSession, organization: Organization, slug: str
    ) -> Organization:
        released_at = datetime.now(UTC).isoformat()
        slug_history = [
            {**entry, "released_at": released_at}
            if entry["slug"] == slug
            and "changed_at" in entry
            and "released_at" not in entry
            else entry
            for entry in organization.slug_history
        ]
        repository = OrganizationRepository.from_session(session)
        return await repository.update(
            organization, update_dict={"slug_history": slug_history}
        )

    async def add_embed_hosts(
        self, session: AsyncSession, organization: Organization, hosts: Sequence[str]
    ) -> Organization:
        await session.refresh(organization, with_for_update=True)
        return await self._set_embed_hosts(
            session,
            organization,
            [
                *organization.embed_hosts,
                *(host for host in hosts if host not in organization.embed_hosts),
            ],
        )

    async def remove_embed_host(
        self, session: AsyncSession, organization: Organization, host: str
    ) -> Organization:
        await session.refresh(organization, with_for_update=True)
        return await self._set_embed_hosts(
            session,
            organization,
            [entry for entry in organization.embed_hosts if entry != host],
        )

    async def _set_embed_hosts(
        self,
        session: AsyncSession,
        organization: Organization,
        embed_hosts: Sequence[str],
    ) -> Organization:
        previous_embed_hosts = organization.embed_hosts
        if embed_hosts == previous_embed_hosts:
            return organization
        repository = OrganizationRepository.from_session(session)
        organization = await repository.update(
            organization, update_dict={"embed_hosts": embed_hosts}
        )
        await self._after_update(session, organization)
        return organization

    def set_status(
        self, organization: Organization, status: OrganizationStatus
    ) -> None:
        previous_status = organization.status
        organization.set_status(status)
        resend_service.on_organization_status_changed(
            organization.id, previous_status, status
        )

    async def check_can_delete(
        self,
        session: AsyncReadSession,
        organization: Organization,
    ) -> OrganizationDeletionCheckResult:
        """Check if an organization can be deleted immediately.

        An organization can be deleted immediately if it has:
        - No paid or pending orders (excludes $0 orders from free/discounted
          products, and void/draft orders that never collected money)
        - No paid active subscriptions (excludes inherently free or
          permanently discounted subscriptions)

        """
        blocked_reasons: list[OrganizationDeletionBlockedReason] = []
        repository = OrganizationRepository.from_session(session)

        # Check for paid orders (excludes $0 orders)
        order_count = await repository.count_paid_orders_by_organization(
            organization.id
        )
        if order_count > 0:
            blocked_reasons.append(OrganizationDeletionBlockedReason.HAS_ORDERS)

        # Check for paid active subscriptions (excludes free subscriptions)
        active_subscription_count = (
            await repository.count_paid_active_subscriptions_by_organization(
                organization.id
            )
        )
        if active_subscription_count > 0:
            blocked_reasons.append(
                OrganizationDeletionBlockedReason.HAS_ACTIVE_SUBSCRIPTIONS
            )

        return OrganizationDeletionCheckResult(
            can_delete_immediately=len(blocked_reasons) == 0,
            blocked_reasons=blocked_reasons,
        )

    async def request_deletion(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        organization: Organization,
    ) -> OrganizationDeletionCheckResult:
        """Request deletion of an organization.

        Authorization is handled by the AuthorizeOrgDelete policy dependency
        at the endpoint level.

        """
        check_result = await self.check_can_delete(session, organization)

        if not check_result.can_delete_immediately:
            # Organization has orders or active subscriptions
            enqueue_job(
                "organization.deletion_requested",
                organization_id=organization.id,
                user_id=auth_subject.subject.id,
                blocked_reasons=[r.value for r in check_result.blocked_reasons],
            )
            return check_result

        # Soft delete the organization, releasing its slug for reuse
        await self.soft_delete_organization(session, organization, release_slug=True)

        return OrganizationDeletionCheckResult(
            can_delete_immediately=True,
            blocked_reasons=[],
        )

    async def soft_delete_organization(
        self,
        session: AsyncSession,
        organization: Organization,
        *,
        release_slug: bool = False,
    ) -> Organization:
        """Soft-delete an organization, anonymizing its PII.

        When ``release_slug`` is set, the previous slug is archived to
        ``slug_history`` and the live slug is rewritten to a tombstone so a new
        organization can claim the original. Otherwise the slug is scrubbed like
        any other PII field, leaving no recoverable trace.
        """
        repository = OrganizationRepository.from_session(session)

        update_dict: dict[str, Any] = {}
        pii_fields = ["name", "website", "customer_invoice_prefix"]

        if release_slug and organization.slug:
            now = datetime.now(UTC)
            update_dict["slug_history"] = [
                *organization.slug_history,
                {"slug": organization.slug, "deleted_at": now.isoformat()},
            ]
            update_dict["slug"] = f"__deleted__-{organization.slug}-{organization.id}"
        else:
            pii_fields = ["name", "slug", "website", "customer_invoice_prefix"]

        github_fields = ["bio", "company", "blog", "location", "twitter_username"]
        for pii_field in pii_fields + github_fields:
            value = getattr(organization, pii_field)
            if value:
                update_dict[pii_field] = anonymize_for_deletion(
                    value, organization.created_at
                )

        if organization.email:
            update_dict["email"] = anonymize_email_for_deletion(
                organization.email, organization.created_at
            )

        if organization._avatar_url:
            # Anonymize by setting to Polar logo
            update_dict["avatar_url"] = (
                "https://avatars.githubusercontent.com/u/105373340?s=48&v=4"
            )

        if organization.details:
            update_dict["details"] = {}

        if organization.socials:
            update_dict["socials"] = []

        organization = await repository.update(organization, update_dict=update_dict)
        await repository.soft_delete(organization)
        await OrganizationDomainRepository.from_session(
            session
        ).soft_delete_by_organization(organization.id)

        # Close an open *appeal* support case — it's moot once the org is gone.
        # Only appeals: dispute and refund cases are deliberately left open, as
        # they're financial matters (chargebacks, refunds) that outlive the
        # merchant deleting their account.

        resend_service.enqueue_sync_organization_members(organization.id)

        log.info(
            "organization.deleted",
            organization_id=organization.id,
            slug=organization.slug,
        )

        return organization

    async def add_user(
        self,
        session: AsyncSession,
        organization: Organization,
        user: User,
        *,
        role: OrganizationRole = OrganizationRole.member,
    ) -> None:
        try:
            async with session.begin_nested():
                relation = UserOrganization(
                    user_id=user.id, organization_id=organization.id, role=role
                )
                session.add(relation)
                await session.flush()
                log.info(
                    "organization.member.added",
                    user_id=user.id,
                    organization_id=organization.id,
                    role=role,
                )
        except IntegrityError:
            # TODO: Currently, we treat this as success since the connection
            # exists. However, once we use status to distinguish active/inactive
            # installations we need to change this.
            log.info(
                "organization.member.re_added",
                organization_id=organization.id,
                user_id=user.id,
                role=role,
            )
            # Update
            stmt = (
                sql.Update(UserOrganization)
                .where(
                    UserOrganization.user_id == user.id,
                    UserOrganization.organization_id == organization.id,
                )
                .values(
                    deleted_at=None,  # un-delete user if exists
                    role=role,
                )
            )
            await session.execute(stmt)
            await session.flush()
        finally:
            resend_service.enqueue_sync_user(user.id)

    async def change_owner(
        self,
        session: AsyncSession,
        *,
        new_owner_id: uuid.UUID,
        organization_id: uuid.UUID,
    ) -> None:
        await user_organization_service.transfer_ownership(
            session,
            new_owner_user_id=new_owner_id,
            organization_id=organization_id,
        )

    async def get_next_invoice_number(
        self,
        session: AsyncSession,
        organization: Organization,
        customer: "Customer",
    ) -> str:
        match organization.invoice_numbering:
            case InvoiceNumbering.customer:
                customer_repository = CustomerRepository.from_session(session)
                invoice_number = (
                    await customer_repository.increment_invoice_next_number(customer.id)
                )
                return f"{organization.customer_invoice_prefix}-{customer.short_id_str}-{invoice_number:04d}"

            case InvoiceNumbering.organization:
                repository = OrganizationRepository.from_session(session)
                invoice_number = (
                    await repository.increment_customer_invoice_next_number(
                        organization.id
                    )
                )
                return f"{organization.customer_invoice_prefix}-{invoice_number:04d}"

    async def _after_update(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        await webhook_service.send(
            session, organization, WebhookEventType.organization_updated, organization
        )

    async def block_organization(
        self,
        session: AsyncSession,
        organization: Organization,
    ) -> Organization:
        """Block an organization by setting status to BLOCKED."""
        self.set_status(organization, OrganizationStatus.BLOCKED)
        session.add(organization)
        return organization

    async def get_activation_readiness(
        self, session: AsyncReadSession, organization: Organization
    ) -> ActivationReadiness:
        return ActivationReadiness(
            requirements=(
                ActivationRequirement(
                    ActivationGate.details,
                    None
                    if organization.slug and not organization.is_deleted
                    else "An active organization with a slug is required.",
                ),
            )
        )

    async def maybe_activate(
        self, session: AsyncSession, organization: Organization
    ) -> bool:
        if (
            organization.status != OrganizationStatus.CREATED
            or not organization.slug
            or organization.is_deleted
        ):
            return False
        self.set_status(organization, OrganizationStatus.ACTIVE)
        session.add(organization)
        return True

    async def add_internal_note(
        self,
        session: AsyncSession,
        organization: Organization,
        message: str,
        *,
        author: BackofficeUser | None = None,
    ) -> None:
        """Append a timestamped, admin-only internal note (append-only)."""
        _append_internal_note(session, organization, message, author=author)
        session.add(organization)

    async def offboard_expired_organizations(
        self, session: AsyncSession
    ) -> Sequence[Organization]:
        """Enqueue a per-org job for each offboarding org past the wind-down floor.

        The cron only filters on when the org entered offboarding. Each
        follow-up job re-checks the last paid order so a payment still inside
        the chargeback window blocks the terminal transition. Returns the
        organizations enqueued.
        """
        repository = OrganizationRepository.from_session(session)
        cutoff = datetime.now(UTC) - settings.ORGANIZATION_OFFBOARDING_PERIOD
        candidates = await repository.get_offboarding_past_period(cutoff)
        log.info(
            "offboard_expired.candidates",
            count=len(candidates),
            cutoff=cutoff.isoformat(),
        )
        # Orgs blocked by a recent payment stay in the candidate set until their
        # chargeback window closes, so a saturated batch could keep newly
        # eligible orgs waiting behind them.
        if len(candidates) == OFFBOARD_EXPIRED_BATCH_SIZE:
            log.warning(
                "offboard_expired.batch_saturated",
                limit=OFFBOARD_EXPIRED_BATCH_SIZE,
            )
        for organization in candidates:
            enqueue_job(
                "organization.offboard_expired_one",
                organization_id=organization.id,
            )
        return candidates

    async def complete_expired_offboarding(
        self, session: AsyncSession, organization_id: UUID
    ) -> Organization | None:
        """Transition one offboarding org to offboarded if both gates have elapsed.

        Locks the org row. Skips if status changed, or if the later of last
        paid (not fully refunded) order and offboarding-entry is still inside
        the offboarding period.
        """
        repository = OrganizationRepository.from_session(session)
        organization = await repository.get_by_id(organization_id, for_update=True)
        if (
            organization is None
            or organization.status != OrganizationStatus.OFFBOARDING
        ):
            return None

        cutoff = datetime.now(UTC) - settings.ORGANIZATION_OFFBOARDING_PERIOD
        last_paid_order_at = await repository.get_last_paid_order_at(organization.id)
        status_entered_at = organization.status_updated_at or organization.created_at
        anchor = (
            max(last_paid_order_at, status_entered_at)
            if last_paid_order_at is not None
            else status_entered_at
        )
        if anchor > cutoff:
            log.info(
                "offboard_expired.skipped_recent_order",
                organization_id=str(organization.id),
                last_paid_order_at=(
                    last_paid_order_at.isoformat() if last_paid_order_at else None
                ),
            )
            return None

        self._transition_to_offboarded(
            session,
            organization,
            "Automatically offboarded after the offboarding period elapsed.",
        )
        return organization

    async def cancel_expired_organizations_subscriptions(
        self, session: AsyncSession
    ) -> Sequence[Organization]:
        """Enqueue a per-org cancellation job for each organization denied,
        blocked, or offboarded past the cancellation delay that still has
        billable or paused subscriptions. Returns the organizations enqueued.
        """
        repository = OrganizationRepository.from_session(session)
        cutoff = (
            datetime.now(UTC) - settings.ORGANIZATION_SUBSCRIPTION_CANCELLATION_DELAY
        )
        organizations = await repository.get_status_cancellation_expired(cutoff)
        for organization in organizations:
            enqueue_job(
                "subscription.cancel_for_organization",
                organization_id=organization.id,
            )
        return organizations

    async def set_organization_offboarded(
        self,
        session: AsyncSession,
        organization: Organization,
        *,
        author: BackofficeUser | None = None,
    ) -> Organization:
        """Manually transition an offboarding org to the terminal offboarded state.

        Same effect as the auto-offboard cron, but triggered from the
        backoffice — used to complete offboarding before the wind-down period
        has fully elapsed.
        """
        if organization.status != OrganizationStatus.OFFBOARDING:
            raise OrganizationError(
                "Only organizations that are offboarding can be set to offboarded.",
                403,
            )
        self._transition_to_offboarded(
            session,
            organization,
            "Manually offboarded from the backoffice.",
            author=author,
        )
        return organization

    def _transition_to_offboarded(
        self,
        session: AsyncSession,
        organization: Organization,
        note: str,
        *,
        author: BackofficeUser | None = None,
    ) -> None:
        self.set_status(organization, OrganizationStatus.OFFBOARDED)
        _append_internal_note(session, organization, note, author=author)
        session.add(organization)
        enqueue_job("organization.offboarded", organization_id=organization.id)

    async def set_organization_offboarding(
        self,
        session: AsyncSession,
        organization: Organization,
        *,
        reason: str | None = None,
        author: BackofficeUser | None = None,
    ) -> Organization:
        if organization.status != OrganizationStatus.DENIED:
            raise OrganizationError(
                "Only denied organizations can be set to offboarding.",
                403,
            )
        self.set_status(organization, OrganizationStatus.OFFBOARDING)
        _append_internal_note(
            session,
            organization,
            "Organization set to offboarding.",
            reason=reason,
            author=author,
        )
        session.add(organization)
        return organization

    async def get_payment_status(
        self, session: AsyncReadSession, organization: Organization
    ) -> PaymentStatusResponse:
        ready = False
        if organization.can_accept_payments and not settings.is_production():
            _, connection = await asaas_connection.resolve_checkout(
                session, organization.id, "brl"
            )
            ready = connection is not None
        return PaymentStatusResponse(
            payment_ready=ready,
            organization_status=organization.status,
        )

    async def enable_preview_access(
        self, session: AsyncSession, organization: Organization
    ) -> Organization:
        repository = OrganizationRepository.from_session(session)
        organization = await repository.update(
            organization,
            update_dict={
                "feature_settings": {
                    **organization.feature_settings,
                    **{
                        flag: True
                        for flag in (
                            "reset_proration_behavior_enabled",
                            "off_session_charges_enabled",
                            "slack_benefit_enabled",
                            "preview_access_enabled",
                        )
                    },
                }
            },
        )
        return organization

    async def set_capability(
        self,
        session: AsyncSession,
        organization: Organization,
        capability: CapabilityName,
        value: bool,
        *,
        reason: str,
        admin_email: str | None = None,
        author: BackofficeUser | None = None,
    ) -> Organization:
        """Override a single capability on an organization.

        The override persists across status transitions: `set_status` only
        moves capabilities that still match the previous status default.
        """
        current: OrganizationCapabilities = dict(  # type: ignore[assignment]
            organization.capabilities
        )
        if current[capability] == value:
            return organization

        current[capability] = value
        organization.capabilities = current

        action = "enabled" if value else "disabled"
        by = f" by {admin_email}" if admin_email else ""
        _append_internal_note(
            session,
            organization,
            f"Capability '{capability}' {action}{by}",
            reason=reason,
            author=author,
        )
        session.add(organization)
        return organization


organization = OrganizationService()
