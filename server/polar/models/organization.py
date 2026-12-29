from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from enum import IntEnum, StrEnum
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
    NotRequired,
    TypedDict,
    cast,
    get_args,
)
from urllib.parse import urlparse
from uuid import UUID

from alembic_utils.pg_function import PGFunction
from alembic_utils.pg_trigger import PGTrigger
from alembic_utils.replaceable_entity import register_entities
from polar_currency import PresentmentCurrency
from pydantic import Field
from pydantic.json_schema import WithJsonSchema
from sqlalchemy import (
    TIMESTAMP,
    Boolean,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    and_,
    false,
    or_,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from polar.config import settings
from polar.enums import (
    AutoProrationBehavior,
    InvoiceNumbering,
    PaymentProcessor,
    ProrationBehaviorSetting,
    SubscriptionProrationBehavior,
)
from polar.exceptions import PolarError
from polar.kit.db.models import RateLimitGroupMixin, RecordModel
from polar.kit.extensions.sqlalchemy import StringEnum
from polar.kit.versioning import Version
from polar.version import V2027_01

if TYPE_CHECKING:
    from polar.email.sender import EmailFromReply

    from .platform import Platform
    from .product import Product


class HostedPortalUnavailable(PolarError):
    def __init__(self) -> None:
        super().__init__("This organization has no hosted customer portal.", 403)


class OrganizationSocials(TypedDict):
    platform: str
    url: str


class OrganizationDetails(TypedDict, total=False):
    about: str
    product_description: str
    selling_categories: list[str]
    pricing_models: list[str]
    intended_use: str
    customer_acquisition: list[str]
    future_annual_revenue: int
    switching: bool
    switching_from: str | None
    previous_annual_revenue: int


DEFAULT_TRIAL_ENDED_REACTIVATION_PERIOD = 14


class OrganizationSubscriptionSettings(TypedDict):
    allow_multiple_subscriptions: bool
    proration_behavior: (
        Annotated[
            SubscriptionProrationBehavior,
            WithJsonSchema(
                {
                    "enum": ["invoice", "prorate", "next_period"],
                    "title": "PublicSubscriptionProrationBehavior",
                    "type": "string",
                }
            ),
        ]
        | AutoProrationBehavior
    )
    benefit_revocation_grace_period: int
    trial_ended_reactivation_period: Annotated[
        NotRequired[int],
        Field(ge=0),
        Version(starting_from=V2027_01, required_in_response=True),
    ]
    prevent_trial_abuse: bool
    # Legacy - to be removed separately
    allow_customer_updates: bool


def _default_subscription_settings() -> OrganizationSubscriptionSettings:
    return {
        "allow_multiple_subscriptions": False,
        "allow_customer_updates": True,
        "proration_behavior": SubscriptionProrationBehavior.prorate,
        "benefit_revocation_grace_period": 0,
        "trial_ended_reactivation_period": DEFAULT_TRIAL_ENDED_REACTIVATION_PERIOD,
        "prevent_trial_abuse": False,
    }


class OrganizationOrderSettings(TypedDict):
    invoice_numbering: InvoiceNumbering


def _default_order_settings() -> OrganizationOrderSettings:
    return {
        "invoice_numbering": InvoiceNumbering.customer,
    }


class OrganizationCustomerEmailSettings(TypedDict):
    order_confirmation: bool
    payment_method_expiration_reminder: bool
    subscription_cancellation: bool
    subscription_confirmation: bool
    subscription_cycled: bool
    subscription_cycled_after_trial: bool
    subscription_past_due: bool
    subscription_paused: bool
    subscription_resumed: bool
    subscription_renewal_reminder: bool
    subscription_revoked: bool
    subscription_trial_conversion_reminder: bool
    subscription_uncanceled: bool
    subscription_updated: bool


def _default_customer_email_settings() -> OrganizationCustomerEmailSettings:
    return {
        "order_confirmation": True,
        "payment_method_expiration_reminder": True,
        "subscription_cancellation": True,
        "subscription_confirmation": True,
        "subscription_cycled": True,
        "subscription_cycled_after_trial": True,
        "subscription_past_due": True,
        "subscription_paused": True,
        "subscription_resumed": True,
        "subscription_renewal_reminder": True,
        "subscription_revoked": True,
        "subscription_trial_conversion_reminder": True,
        "subscription_uncanceled": True,
        "subscription_updated": True,
    }


def resolve_default_customer_email_settings(
    stored: Mapping[str, Any],
) -> OrganizationCustomerEmailSettings:
    """Complete stored settings with defaults so reads tolerate keys added after
    an organization's settings were last written (lazy materialization)."""
    defaults = _default_customer_email_settings()
    # Default payment_method_expiration_reminder to the value of
    # subscription_cycled for graceful rollout
    defaults["payment_method_expiration_reminder"] = bool(
        stored.get("subscription_cycled", defaults["subscription_cycled"])
    )
    return cast(OrganizationCustomerEmailSettings, {**defaults, **stored})


class CustomerPortalUsageSettings(TypedDict):
    show: bool


class CustomerPortalSubscriptionSettings(TypedDict):
    update_seats: bool
    update_plan: bool
    update_units: NotRequired[bool]
    pause: NotRequired[bool]


class CustomerPortalCustomerSettings(TypedDict):
    allow_email_change: NotRequired[bool]


class OrganizationCustomerPortalSettings(TypedDict):
    usage: CustomerPortalUsageSettings
    subscription: CustomerPortalSubscriptionSettings
    customer: NotRequired[CustomerPortalCustomerSettings]


def _default_customer_portal_settings() -> OrganizationCustomerPortalSettings:
    return {
        "usage": {"show": True},
        "subscription": {
            "update_seats": True,
            "update_plan": True,
        },
        "customer": {
            "allow_email_change": False,
        },
    }


class OrganizationCheckoutSettings(TypedDict):
    require_3ds: bool


def _default_checkout_settings() -> OrganizationCheckoutSettings:
    return {
        "require_3ds": True,
    }


class OrganizationDisputeSettings(TypedDict):
    """`auto_accept_below_amount` is in Polar's settlement currency (USD)."""

    auto_accept_below_amount: int | None


def _default_dispute_settings() -> OrganizationDisputeSettings:
    return {
        "auto_accept_below_amount": None,
    }


def build_hosted_portal_url(slug: str) -> str:
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}/{slug}/portal"


def build_email_sender_name(name: str) -> str:
    return f"{name} (via {settings.EMAIL_FROM_NAME})"


def build_sender_email_address(slug: str) -> str:
    return f"{slug}@{settings.EMAIL_FROM_DOMAIN}"


def build_statement_descriptor(slug: str, suffix: str = "") -> str:
    max_length = settings.stripe_descriptor_suffix_max_length
    if suffix:
        return slug[: max_length - len(suffix)] + suffix
    return slug[:max_length]


class OrganizationIndividualLegalEntity(TypedDict):
    type: Literal["individual"]


class OrganizationCompanyLegalEntity(TypedDict):
    type: Literal["company"]
    registered_name: str


OrganizationLegalEntity = (
    OrganizationIndividualLegalEntity | OrganizationCompanyLegalEntity
)


class OrganizationStatus(StrEnum):
    CREATED = "created"
    DENIED = "denied"
    ACTIVE = "active"
    BLOCKED = "blocked"
    OFFBOARDING = "offboarding"
    OFFBOARDED = "offboarded"

    def get_display_name(self) -> str:
        return {
            OrganizationStatus.CREATED: "Created",
            OrganizationStatus.DENIED: "Denied",
            OrganizationStatus.ACTIVE: "Active",
            OrganizationStatus.BLOCKED: "Blocked",
            OrganizationStatus.OFFBOARDING: "Offboarding",
            OrganizationStatus.OFFBOARDED: "Offboarded",
        }[self]


class OrganizationPaymentUnavailableReason(StrEnum):
    TEST_MODE = "test_mode"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


class SupportTier(IntEnum):
    """Named support tiers, keyed by the benefit's metadata ``level``."""

    pro = 2
    growth = 3
    scale = 4

    def get_display_name(self) -> str:
        return self.name.capitalize()

    @classmethod
    def from_level(cls, level: int | None) -> "SupportTier | None":
        """Map a benefit's metadata ``level`` to a known tier, or ``None``.

        Only the self-serve tiers are recognized.
        """
        if level is None:
            return None
        try:
            return cls(level)
        except ValueError:
            return None


class OrganizationCapabilities(TypedDict):
    checkout_payments: bool
    subscription_renewals: bool
    refunds: bool
    api_access: bool
    dashboard_access: bool


CapabilityName = Literal[
    "checkout_payments",
    "subscription_renewals",
    "refunds",
    "api_access",
    "dashboard_access",
]

CAPABILITY_NAMES = cast(tuple[CapabilityName, ...], get_args(CapabilityName))


class InvalidStatusTransitionError(PolarError):
    def __init__(
        self, current: "OrganizationStatus", target: "OrganizationStatus"
    ) -> None:
        self.current = current
        self.target = target
        super().__init__(
            f"Cannot transition organization status from "
            f"{current.get_display_name()} to {target.get_display_name()}.",
            400,
        )


STATUS_CAPABILITIES: dict[OrganizationStatus, OrganizationCapabilities] = {
    OrganizationStatus.CREATED: {
        "checkout_payments": False,
        "subscription_renewals": False,
        "refunds": False,
        "api_access": True,
        "dashboard_access": True,
    },
    OrganizationStatus.ACTIVE: {
        "checkout_payments": True,
        "subscription_renewals": True,
        "refunds": True,
        "api_access": True,
        "dashboard_access": True,
    },
    OrganizationStatus.DENIED: {
        "checkout_payments": False,
        "subscription_renewals": False,
        "refunds": False,
        "api_access": True,
        "dashboard_access": True,
    },
    OrganizationStatus.OFFBOARDING: {
        "checkout_payments": True,
        "subscription_renewals": True,
        "refunds": True,
        "api_access": True,
        "dashboard_access": True,
    },
    OrganizationStatus.OFFBOARDED: {
        "checkout_payments": False,
        "subscription_renewals": False,
        "refunds": False,
        "api_access": True,
        "dashboard_access": True,
    },
    OrganizationStatus.BLOCKED: {
        "checkout_payments": False,
        "subscription_renewals": False,
        "refunds": False,
        "api_access": False,
        "dashboard_access": False,
    },
}


def transition_capabilities(
    current: OrganizationCapabilities,
    previous_status: OrganizationStatus,
    status: OrganizationStatus,
) -> OrganizationCapabilities:
    """Move capabilities to the defaults of `status`, keeping manual overrides.

    A capability whose value differs from the `previous_status` default was
    explicitly overridden, so it keeps its value across the transition.
    """
    previous_defaults = STATUS_CAPABILITIES[previous_status]
    new_defaults = STATUS_CAPABILITIES[status]
    capabilities = new_defaults.copy()
    for name in CAPABILITY_NAMES:
        if current.get(name, previous_defaults[name]) != previous_defaults[name]:
            capabilities[name] = current[name]
    return capabilities


CAPABILITY_METADATA: dict[CapabilityName, tuple[str, str]] = {
    "checkout_payments": (
        "Checkout payments",
        "Allow new checkouts and subscriptions.",
    ),
    "subscription_renewals": (
        "Subscription renewals",
        "Allow recurring billing cycles and dunning retries.",
    ),
    "refunds": (
        "Refunds",
        "Allow refunds to be issued on this organization's orders.",
    ),
    "api_access": (
        "API access",
        "Allow authenticated API access for team members.",
    ),
    "dashboard_access": (
        "Dashboard access",
        "Allow team members to sign in and access the dashboard.",
    ),
}


# DENIED → ACTIVE and BLOCKED → ACTIVE additionally require a reason,
# enforced at the service layer.
ALLOWED_STATUS_TRANSITIONS: dict[OrganizationStatus, frozenset[OrganizationStatus]] = {
    OrganizationStatus.CREATED: frozenset(
        {
            OrganizationStatus.ACTIVE,
            OrganizationStatus.DENIED,
            OrganizationStatus.BLOCKED,
        }
    ),
    OrganizationStatus.ACTIVE: frozenset(
        {
            OrganizationStatus.CREATED,
            OrganizationStatus.DENIED,
            OrganizationStatus.BLOCKED,
        }
    ),
    OrganizationStatus.DENIED: frozenset(
        {
            OrganizationStatus.CREATED,
            OrganizationStatus.ACTIVE,
            OrganizationStatus.OFFBOARDING,
            OrganizationStatus.BLOCKED,
        }
    ),
    OrganizationStatus.OFFBOARDING: frozenset(
        {
            OrganizationStatus.DENIED,
            OrganizationStatus.BLOCKED,
            OrganizationStatus.OFFBOARDED,
        }
    ),
    # Terminal state: only a block escape hatch remains.
    OrganizationStatus.OFFBOARDED: frozenset(
        {
            OrganizationStatus.BLOCKED,
        }
    ),
    OrganizationStatus.BLOCKED: frozenset(
        {
            OrganizationStatus.CREATED,
            OrganizationStatus.ACTIVE,
        }
    ),
}

# How long a deleted organization keeps the slugs it reserved.
SLUG_RESERVATION_AFTER_DELETION = timedelta(days=120)
SLUG_CHANGE_INTERVAL = timedelta(days=180)


class Organization(RateLimitGroupMixin, RecordModel):
    __tablename__ = "organizations"
    __table_args__ = (
        Index(
            "ix_organizations_sandbox_of_id",
            "sandbox_of_id",
            unique=True,
            postgresql_where=text("sandbox_of_id IS NOT NULL"),
        ),
        CheckConstraint(
            "sandbox_of_id IS NULL OR (sandbox_of_id <> id AND slug IS NULL "
            "AND external_id IS NULL AND platform_id IS NULL)",
            name="sandbox_identity",
        ),
        Index(
            "ix_organizations_platform_id_slug",
            "platform_id",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_organizations_platform_id_external_id",
            "platform_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
            postgresql_nulls_not_distinct=True,
        ),
        # Serves the backoffice list default (status/priority) ordering: the
        # column directions match `ORDER BY status DESC, status_updated_at ASC
        # NULLS FIRST` so the planner walks the index and stops at the page
        # limit instead of seq-scanning and sorting the whole table.
        Index(
            "ix_organizations_status_priority",
            text("status DESC"),
            text("status_updated_at ASC NULLS FIRST"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
        # Trigram GIN indexes back the backoffice search's leading-wildcard
        # `ILIKE '%q%'` on name/slug/email, which no btree index can serve.
        Index(
            "ix_organizations_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
        # `slug` is CITEXT, so `slug ILIKE ...` resolves to citext's operator,
        # which `gin_trgm_ops` (a `text` opclass) doesn't serve. Index the
        # `slug::text` expression; searches must cast the column the same way.
        Index(
            "ix_organizations_slug_trgm",
            text("(slug::text) gin_trgm_ops"),
            postgresql_using="gin",
        ),
        Index(
            "ix_organizations_email_trgm",
            "email",
            postgresql_using="gin",
            postgresql_ops={"email": "gin_trgm_ops"},
        ),
        Index(
            "ix_organizations_slug_history",
            "slug_history",
            postgresql_using="gin",
            postgresql_ops={"slug_history": "jsonb_path_ops"},
        ),
    )

    sandbox_of_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="restrict")
    )
    sandbox_of: Mapped["Organization | None"] = relationship(
        remote_side="Organization.id", lazy="raise"
    )

    @property
    def public_id(self) -> UUID:
        return self.sandbox_of_id or self.id

    @property
    def principal(self) -> "Organization":
        if self.sandbox_of_id is None:
            return self
        assert self.sandbox_of is not None
        return self.sandbox_of

    @property
    def can_serve_resources(self) -> bool:
        if self.sandbox_of_id is None:
            return self.can_authenticate
        return (
            not self.is_deleted
            and self.status != OrganizationStatus.BLOCKED
            and self.principal.can_authenticate
            and self.principal.status != OrganizationStatus.BLOCKED
        )

    name: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    slug: Mapped[str | None] = mapped_column(CITEXT, nullable=True)
    slug_history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    platform_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey("platforms.id"), nullable=True
    )
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)

    @declared_attr
    def platform(cls) -> Mapped["Platform | None"]:
        return relationship("Platform", lazy="raise")

    _avatar_url: Mapped[str | None] = mapped_column(
        String, name="avatar_url", nullable=True
    )

    email: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    website: Mapped[str | None] = mapped_column(String, nullable=True, default=None)

    @property
    def avatar_url(self) -> str | None:
        if self._avatar_url:
            return self._avatar_url

        if not self.website or not settings.LOGO_DEV_PUBLISHABLE_KEY:
            return None

        parsed = urlparse(self.website)
        domain = parsed.netloc or parsed.path
        domain = domain.lower().removeprefix("www.")

        return f"https://img.logo.dev/{domain}?size=64&retina=true&token={settings.LOGO_DEV_PUBLISHABLE_KEY}&fallback=404"

    @avatar_url.setter
    def avatar_url(self, value: str | None) -> None:
        self._avatar_url = value

    socials: Mapped[list[OrganizationSocials]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    details: Mapped[OrganizationDetails] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    details_submitted_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True)
    )

    customer_invoice_prefix: Mapped[str] = mapped_column(String, nullable=False)
    customer_invoice_next_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )

    status: Mapped[OrganizationStatus] = mapped_column(
        StringEnum(OrganizationStatus),
        nullable=False,
        default=OrganizationStatus.CREATED,
    )
    status_updated_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    # Support priority tier — the benefit's metadata ``level``, denormalized
    # from the active Polar support grant (see SupportTier). NULL = free; only
    # paid tiers are persisted, higher level = higher priority.
    support_tier: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None
    )

    internal_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    onboarded_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))

    capabilities: Mapped[OrganizationCapabilities] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {**STATUS_CAPABILITIES[OrganizationStatus.CREATED]},
    )

    country: Mapped[str | None] = mapped_column(String(2), nullable=True, default=None)

    profile_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )

    subscription_settings: Mapped[OrganizationSubscriptionSettings] = mapped_column(
        JSONB, nullable=False, default=_default_subscription_settings
    )

    order_settings: Mapped[OrganizationOrderSettings] = mapped_column(
        JSONB, nullable=False, default=_default_order_settings
    )

    customer_email_settings: Mapped[OrganizationCustomerEmailSettings] = mapped_column(
        JSONB, nullable=False, default=_default_customer_email_settings
    )

    customer_portal_settings: Mapped[OrganizationCustomerPortalSettings] = (
        mapped_column(JSONB, nullable=False, default=_default_customer_portal_settings)
    )

    checkout_settings: Mapped[OrganizationCheckoutSettings] = mapped_column(
        JSONB, nullable=False, default=_default_checkout_settings
    )

    dispute_settings: Mapped[OrganizationDisputeSettings] = mapped_column(
        JSONB, nullable=False, default=_default_dispute_settings
    )

    embed_hosts: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)

    legal_entity: Mapped[OrganizationLegalEntity | None] = mapped_column(
        JSONB, nullable=True, default=None
    )

    @property
    def allow_customer_updates(self) -> bool:
        return self.customer_portal_settings["subscription"]["update_plan"]

    #
    # Feature Flags
    #

    feature_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )

    @property
    def is_sso_enabled(self) -> bool:
        return self.feature_settings.get("sso_enabled", False)

    @property
    def is_dispute_auto_accept_enabled(self) -> bool:
        return self.feature_settings.get("dispute_auto_accept_enabled", False)

    @property
    def is_config_as_code_enabled(self) -> bool:
        return self.feature_settings.get("config_as_code_enabled", False)

    @property
    def is_catalog_versioning_enabled(self) -> bool:
        return self.is_config_as_code_enabled or self.feature_settings.get(
            "catalog_versioning_enabled", False
        )

    @property
    def usage_routing_metadata_key(self) -> str | None:
        return self.feature_settings.get("usage_routing_metadata_key")

    @property
    def is_reducer_unique_meters_enabled(self) -> bool:
        return self.feature_settings.get("reducer_unique_meters_enabled", False)

    products_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=settings.ORGANIZATION_DEFAULT_PRODUCTS_LIMIT,
    )
    benefits_limit: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=settings.ORGANIZATION_DEFAULT_BENEFITS_LIMIT,
    )

    sso_enforced: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    #
    # Currency settings
    #
    default_presentment_currency: Mapped[PresentmentCurrency] = mapped_column(
        String(3), nullable=False, default="usd"
    )
    default_payment_processor: Mapped[PaymentProcessor | None] = mapped_column(
        StringEnum(PaymentProcessor), nullable=True
    )

    @hybrid_property
    def live_payments(self) -> bool:
        return self.sandbox_of_id is None and settings.is_production()

    @live_payments.inplace.expression
    @classmethod
    def _live_payments_expression(cls) -> ColumnElement[bool]:
        return cls.sandbox_of_id.is_(None) if settings.is_production() else false()

    #
    # Fields synced from GitHub
    #

    # Org description or user bio
    bio: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    company: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    blog: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    location: Mapped[str | None] = mapped_column(String, nullable=True, default=None)
    twitter_username: Mapped[str | None] = mapped_column(
        String, nullable=True, default=None
    )

    #
    # End: Fields synced from GitHub
    #

    def _capability(self, name: CapabilityName) -> bool:
        return self.capabilities[name]

    @hybrid_property
    def can_authenticate(self) -> bool:
        return (
            self.sandbox_of_id is None
            and not self.is_deleted
            and self._capability("api_access")
        )

    @can_authenticate.inplace.expression
    @classmethod
    def _can_authenticate_expression(cls) -> ColumnElement[bool]:
        return and_(
            cls.sandbox_of_id.is_(None),
            ~cls.is_deleted,
            cls.capabilities["api_access"].as_boolean(),
        )

    @hybrid_property
    def can_access_dashboard(self) -> bool:
        return (
            self.sandbox_of_id is None
            and not self.is_deleted
            and self._capability("dashboard_access")
        )

    @can_access_dashboard.inplace.expression
    @classmethod
    def _can_access_dashboard_expression(cls) -> ColumnElement[bool]:
        return and_(
            cls.sandbox_of_id.is_(None),
            ~cls.is_deleted,
            cls.capabilities["dashboard_access"].as_boolean(),
        )

    @hybrid_property
    def can_accept_payments(self) -> bool:
        return (self.sandbox_of_id is not None or bool(self.slug)) and self._capability(
            "checkout_payments"
        )

    @can_accept_payments.inplace.expression
    @classmethod
    def _can_accept_payments_expression(cls) -> ColumnElement[bool]:
        return and_(
            or_(
                cls.sandbox_of_id.is_not(None),
                and_(cls.slug.is_not(None), cls.slug != ""),
            ),
            cls.capabilities["checkout_payments"].as_boolean(),
        )

    @property
    def payment_unavailable_reason(
        self,
    ) -> OrganizationPaymentUnavailableReason | None:
        if self.status == OrganizationStatus.DENIED:
            return OrganizationPaymentUnavailableReason.DENIED
        if self.can_accept_payments:
            return None
        if self.status == OrganizationStatus.CREATED:
            return OrganizationPaymentUnavailableReason.TEST_MODE
        return OrganizationPaymentUnavailableReason.UNAVAILABLE

    @hybrid_property
    def can_renew_subscriptions(self) -> bool:
        return self._capability("subscription_renewals")

    @can_renew_subscriptions.inplace.expression
    @classmethod
    def _can_renew_subscriptions_expression(cls) -> ColumnElement[bool]:
        return cls.capabilities["subscription_renewals"].as_boolean()

    @hybrid_property
    def can_refund(self) -> bool:
        return self._capability("refunds")

    @can_refund.inplace.expression
    @classmethod
    def _can_refund_expression(cls) -> ColumnElement[bool]:
        return cls.capabilities["refunds"].as_boolean()

    def set_status(self, status: OrganizationStatus) -> None:
        if (
            status != self.status
            and status not in ALLOWED_STATUS_TRANSITIONS[self.status]
        ):
            raise InvalidStatusTransitionError(self.status, status)
        previous_status = self.status
        self.status = status
        self.status_updated_at = datetime.now(UTC)
        self.capabilities = transition_capabilities(
            self.capabilities, previous_status, status
        )

    @property
    def display_name(self) -> str:
        return self.principal.name or self.principal.slug or str(self.public_id)

    @property
    def dashboard_slug(self) -> str | None:
        return self.principal.slug if self.principal.platform_id is None else None

    def dashboard_path(self, path: str = "") -> str:
        if not self.dashboard_slug:
            return "/dashboard"
        suffix = "~sandbox" if self.sandbox_of_id is not None else ""
        return f"/dashboard/{self.dashboard_slug}{suffix}{path}"

    @property
    def dashboard_url(self) -> str:
        return settings.generate_frontend_url(self.dashboard_path())

    @property
    def has_hosted_portal(self) -> bool:
        return bool(self.dashboard_slug)

    @property
    def hosted_portal_url(self) -> str:
        if not self.has_hosted_portal:
            raise HostedPortalUnavailable()
        assert self.dashboard_slug is not None
        return build_hosted_portal_url(self.dashboard_slug)

    @property
    def allow_multiple_subscriptions(self) -> bool:
        return self.subscription_settings["allow_multiple_subscriptions"]

    @property
    def proration_behavior(self) -> ProrationBehaviorSetting:
        value = self.subscription_settings["proration_behavior"]
        if value == "auto":
            return "auto"
        return SubscriptionProrationBehavior(value)

    @property
    def benefit_revocation_grace_period(self) -> int:
        return self.subscription_settings["benefit_revocation_grace_period"]

    @property
    def trial_ended_reactivation_period(self) -> int:
        return self.subscription_settings["trial_ended_reactivation_period"]

    @property
    def prevent_trial_abuse(self) -> bool:
        return self.subscription_settings.get("prevent_trial_abuse", False)

    @property
    def invoice_numbering(self) -> InvoiceNumbering:
        return InvoiceNumbering(self.order_settings["invoice_numbering"])

    @property
    def customer_portal_subscription_update_seats(self) -> bool:
        return self.customer_portal_settings.get("subscription", {}).get(
            "update_seats", True
        )

    @property
    def customer_portal_subscription_update_plan(self) -> bool:
        return self.customer_portal_settings.get("subscription", {}).get(
            "update_plan", True
        )

    @property
    def customer_portal_subscription_update_units(self) -> bool:
        return self.customer_portal_settings.get("subscription", {}).get(
            "update_units", False
        )

    @property
    def customer_portal_subscription_pause(self) -> bool:
        return self.customer_portal_settings.get("subscription", {}).get("pause", False)

    @property
    def customer_portal_usage_show(self) -> bool:
        return self.customer_portal_settings.get("usage", {}).get("show", True)

    @property
    def customer_portal_customer_allow_email_change(self) -> bool:
        return self.customer_portal_settings.get("customer", {}).get(
            "allow_email_change", False
        )

    @property
    def checkout_require_3ds(self) -> bool:
        return self.checkout_settings.get("require_3ds", False)

    @property
    def dispute_auto_accept_below_amount(self) -> int | None:
        return self.dispute_settings["auto_accept_below_amount"]

    @property
    def prevention_refund_threshold(self) -> int | None:
        return cast(Mapping[str, Any], self.dispute_settings).get(
            "prevention_refund_threshold"
        )

    @declared_attr
    def all_products(cls) -> Mapped[list["Product"]]:
        return relationship("Product", lazy="raise", back_populates="organization")

    @declared_attr
    def products(cls) -> Mapped[list["Product"]]:
        return relationship(
            "Product",
            lazy="raise",
            primaryjoin=(
                "and_(Product.organization_id == Organization.id, ~Product.is_archived)"
            ),
            viewonly=True,
        )

    def is_blocked(self) -> bool:
        return self.status == OrganizationStatus.BLOCKED

    def can_change_plan(self) -> bool:
        return self.status == OrganizationStatus.ACTIVE

    def reserves_slug(self, slug: str) -> bool:
        if (
            self.deleted_at is not None
            and datetime.now(UTC) - self.deleted_at > SLUG_RESERVATION_AFTER_DELETION
        ):
            return False
        return any(
            entry["slug"] == slug
            and "changed_at" in entry
            and "released_at" not in entry
            for entry in self.slug_history
        )

    @property
    def has_recently_reserved_a_slug(self) -> bool:
        # A change without orders releases the old slug
        # any other change reserved it
        cutoff = datetime.now(UTC) - SLUG_CHANGE_INTERVAL
        return any(
            "changed_at" in entry
            and entry.get("released_at") != entry["changed_at"]
            and datetime.fromisoformat(entry["changed_at"]) > cutoff
            for entry in self.slug_history
        )

    def statement_descriptor(self, suffix: str = "") -> str:
        if not self.slug:
            raise ValueError(
                "A card statement descriptor requires an organization slug."
            )
        return build_statement_descriptor(self.slug, suffix)

    @property
    def statement_descriptor_prefixed(self) -> str:
        # Cannot use *. Setting separator to # instead.
        return f"{settings.STRIPE_STATEMENT_DESCRIPTOR}# {self.statement_descriptor()}"

    @property
    def email_from_reply(self) -> "EmailFromReply":
        if self.sandbox_of_id is not None:
            return self.principal.email_from_reply
        if not self.slug:
            raise ValueError("A sender email address requires an organization slug.")
        name = self.name or self.slug
        return {
            "from_name": build_email_sender_name(name),
            "from_email_addr": build_sender_email_address(self.slug),
            "reply_to_name": name,
            "reply_to_email_addr": self.email
            or settings.EMAIL_DEFAULT_REPLY_TO_EMAIL_ADDRESS,
        }


register_entities(
    (
        PGFunction(
            schema="public",
            signature="enforce_organization_sandbox_parent()",
            definition="""
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_OP = 'UPDATE' THEN
                    IF NEW.sandbox_of_id IS DISTINCT FROM OLD.sandbox_of_id THEN
                        RAISE EXCEPTION 'Sandbox ownership is immutable' USING ERRCODE = '23514';
                    END IF;
                ELSIF NEW.sandbox_of_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM organizations
                    WHERE id = NEW.sandbox_of_id AND sandbox_of_id IS NULL
                ) THEN
                    RAISE EXCEPTION 'A sandbox requires a principal' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END
            $$
            """,
        ),
        PGTrigger(
            schema="public",
            signature="organization_sandbox_parent",
            on_entity="organizations",
            definition="""
            BEFORE INSERT OR UPDATE OF sandbox_of_id ON organizations
            FOR EACH ROW EXECUTE FUNCTION enforce_organization_sandbox_parent();
            """,
        ),
    )
)
