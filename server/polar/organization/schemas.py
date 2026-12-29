import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

from polar_currency import PresentmentCurrency
from pydantic import (
    MISSING,
    UUID4,
    AfterValidator,
    BeforeValidator,
    Field,
    PlainSerializer,
    StringConstraints,
    computed_field,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from pydantic.networks import HttpUrl

from polar.auth.permission import ROLE_PERMISSIONS, OrganizationPermission
from polar.config import settings
from polar.enums import ProrationBehaviorSetting
from polar.kit.address import CountryAlpha2, CountryAlpha2Input
from polar.kit.email import EmailStrDNS
from polar.kit.schemas import (
    ORGANIZATION_ID_EXAMPLE,
    AttributeOverlay,
    HttpUrlToStr,
    IDSchema,
    MergeJSONSchema,
    MultipleQueryFilter,
    Schema,
    SlugValidator,
    TimestampedSchema,
)
from polar.kit.versioning import (
    _ACTIVE_API_VERSION,
    Omissible,
    QuerySchema,
    Version,
    VersionedJsonSchema,
)
from polar.models.organization import (
    Organization as OrganizationModel,
)
from polar.models.organization import (
    OrganizationCustomerEmailSettings,
    OrganizationCustomerPortalSettings,
    OrganizationDisputeSettings,
    OrganizationStatus,
    OrganizationSubscriptionSettings,
    resolve_default_customer_email_settings,
)
from polar.models.user_organization import (
    OrganizationNotificationSettings,
    OrganizationRole,
)
from polar.organization.embed_hosts import InvalidEmbedHost, validate_host_pattern
from polar.version import V2026_10, V2027_01

OrganizationID = Annotated[
    UUID4,
    MergeJSONSchema({"description": "The organization ID."}),
    Field(examples=[ORGANIZATION_ID_EXAMPLE]),
]


def validate_blocked_words(value: str) -> str:
    pattern = re.compile(
        r"\b("
        + "|".join(re.escape(w) for w in settings.ORGANIZATION_BLOCKED_WORDS)
        + r")\b",
        re.IGNORECASE,
    )
    if pattern.search(value):
        raise ValueError("This name is not allowed.")
    return value


NameInput = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=3),
    AfterValidator(validate_blocked_words),
]


def validate_embed_hosts(value: list[str]) -> list[str]:
    hosts: list[str] = []
    for entry in value:
        try:
            host = validate_host_pattern(entry)
        except InvalidEmbedHost as e:
            raise ValueError(str(e)) from e
        if host not in hosts:
            hosts.append(host)
    return hosts


_embed_hosts_description = (
    "Hosts allowed to embed this organization's checkout. "
    "An entry is a host and an optional port, without a scheme: HTTPS is always "
    "allowed, and HTTP too for local hosts — `localhost`, any `.localhost` or "
    "`.local` name, and loopback or private addresses. "
    "`*.example.com` matches any subdomain, but not `example.com` itself. "
    "An app origin such as `chrome-extension://abcdef` carries its scheme, "
    "having no host to match on."
)

EmbedHostsInput = Annotated[
    list[str],
    AfterValidator(validate_embed_hosts),
    Field(
        description=_embed_hosts_description,
        examples=[["example.com", "*.example.com", "localhost:3000"]],
    ),
]


def validate_reserved_keywords(value: str) -> str:
    if (
        value in settings.ORGANIZATION_SLUG_RESERVED_KEYWORDS
        or value == settings.EMAIL_FROM_LOCAL
    ):
        raise ValueError("This slug is reserved.")
    return value


def validate_statement_descriptor_letter(value: str) -> str:
    length = settings.stripe_descriptor_suffix_max_length
    if not re.search(r"[a-z]", value[:length]):
        raise ValueError(
            f"The slug must contain a letter in its first {length} characters."
        )
    return value


SLUG_MAX_LENGTH = 64


SlugInput = Annotated[
    str,
    StringConstraints(to_lower=True, min_length=3, max_length=SLUG_MAX_LENGTH),
    SlugValidator,
    AfterValidator(validate_statement_descriptor_letter),
    AfterValidator(validate_reserved_keywords),
    AfterValidator(validate_blocked_words),
]

CustomerInvoicePrefix = Annotated[
    str,
    StringConstraints(
        to_upper=True, min_length=3, pattern=r"^[a-zA-Z0-9\-]+[a-zA-Z0-9]$"
    ),
]


class OrganizationSlugCheck(Schema):
    slug: str = Field(description="The slug to check availability for.")
    name: str = Field(description="The organization name to preview the slug with.")


class OrganizationSlugPreview(Schema):
    customer_portal_url: str = Field(description="URL of the hosted customer portal.")
    statement_descriptor: str = Field(
        description="Descriptor shown on customers' card statements."
    )
    invoice_prefix: str = Field(description="Prefix of customer invoice numbers.")
    invoice_sender_name: str = Field(
        description="Sender shown on customer invoices and receipts."
    )
    email_sender_name: str = Field(description="Sender name of emails to customers.")
    email_sender_address: str = Field(
        description="Address that emails to customers are sent from."
    )


class OrganizationSlugAvailability(Schema):
    available: bool = Field(
        description="Whether the slug is available for a new organization."
    )
    preview: OrganizationSlugPreview | None = Field(
        description="Where the slug appears to customers. Null if the slug is invalid.",
    )


def _discard_logo_dev_url(url: HttpUrl) -> HttpUrl | None:
    if url.host and url.host.endswith("logo.dev"):
        return None
    return url


AvatarUrl = Annotated[HttpUrlToStr, AfterValidator(_discard_logo_dev_url)]


class OrganizationCapabilities(Schema):
    checkout_payments: bool = Field(
        description="Whether the organization can accept new checkout payments."
    )
    subscription_renewals: bool = Field(
        description="Whether the organization can process subscription renewals."
    )
    refunds: bool = Field(description="Whether the organization can issue refunds.")
    api_access: bool = Field(description="Whether the organization can access the API.")
    dashboard_access: bool = Field(
        description="Whether the organization can access the dashboard."
    )


def _coerce_overview_metrics(value: Any) -> Any:
    if isinstance(value, bool):
        return None
    return value


OverviewMetrics = Annotated[list[str] | None, BeforeValidator(_coerce_overview_metrics)]


class OrganizationFeatureSettings(Schema):
    issue_funding_enabled: bool = Field(
        False, description="If this organization has issue funding enabled"
    )
    wallets_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(False, description="If this organization has Wallets enabled"),
    ] = False
    member_model_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(False, description="If this organization has the Member model enabled"),
    ] = False
    checkout_localization_enabled: bool = Field(
        False,
        description="If this organization has checkout localization enabled",
    )
    overview_metrics: OverviewMetrics = Field(
        None,
        description="Ordered list of metric slugs shown on the dashboard overview.",
    )
    reset_proration_behavior_enabled: bool = Field(
        False,
        description="If this organization has access to reset proration behavior.",
    )
    off_session_charges_enabled: bool = Field(
        False,
        description=(
            "If this organization can create and finalize draft orders via the API "
            "(off-session charges against a saved payment method)."
        ),
    )
    meter_cycling_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(
            False,
            description=(
                "If this organization can set a separate meter cycle on recurring "
                "products (a meter interval independent of the billing interval)."
            ),
        ),
    ] = False
    slack_benefit_enabled: bool = Field(
        False, description="Enables the slack shared channel benefit"
    )
    preview_access_enabled: bool = Field(
        False,
        description="If this organization has preview access to new features enabled",
    )
    disputes_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(
            False,
            description="If this organization has the disputes dashboard enabled",
        ),
    ] = False
    sso_enabled: bool = Field(
        False,
        description="If this organization has single sign-on configuration enabled",
    )
    dispute_auto_accept_enabled: Annotated[
        bool,
        VersionedJsonSchema(
            lambda schema: {
                **schema,
                "description": (
                    "If this organization can set a threshold below which Polar "
                    "concedes disputes on its behalf."
                ),
            },
            starting_from=V2027_01,
        ),
        VersionedJsonSchema(
            lambda schema: {
                **schema,
                "description": (
                    "If this organization can set a threshold below which Polar "
                    "concedes disputes on its behalf. Requires `disputes_enabled`."
                ),
            },
            up_to=V2026_10,
        ),
    ] = False
    compass_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(
            description=(
                "If this organization has the split product navigation "
                "(Billing / Compass / Customers) enabled in the dashboard"
            ),
        ),
    ] = False
    config_as_code_enabled: Annotated[
        bool,
        Version(starting_from=V2027_01),
        Field(
            description=(
                "If this organization can manage its configuration from a "
                "declarative config document."
            ),
        ),
    ] = False
    catalog_versioning_enabled: Annotated[
        bool,
        Version(starting_from=V2027_01),
        Field(
            description=(
                "If changes to this organization's products, benefits and "
                "meters create new versions, published as catalogs. "
                "Config as code implies it."
            ),
        ),
    ] = False
    reducer_unique_meters_enabled: Annotated[
        bool,
        Version(starting_from=V2027_01),
        Field(
            description=(
                "If this organization can use unique aggregation meters "
                "with reducer billing."
            ),
        ),
    ] = False


class OrganizationFeatureSettingsUpdate(Schema):
    """Feature settings that organizations can update themselves.

    Other feature settings are managed by Polar staff: they're ignored if
    provided and keep their current value.
    """

    member_model_enabled: Annotated[
        bool,
        Version(up_to=V2026_10),
        Field(False, description="If this organization has the Member model enabled"),
    ] = False
    checkout_localization_enabled: bool = Field(
        False,
        description="If this organization has checkout localization enabled",
    )
    overview_metrics: Omissible[list[str]] = Field(
        MISSING,
        description="Ordered list of metric slugs shown on the dashboard overview.",
    )


DISPUTE_AUTO_ACCEPT_MAX_AMOUNT = 10_000


class OrganizationDisputeSettingsUpdate(Schema):
    auto_accept_below_amount: int | None = Field(
        None,
        ge=1,
        le=DISPUTE_AUTO_ACCEPT_MAX_AMOUNT,
        description=(
            "Concede disputes below this amount, in USD cents, without asking "
            "the organization. A dispute charged in another currency converts "
            "at the rate its payment settled at. `null` turns it off. The "
            "disputed amount and the processor's dispute fee are still deducted."
        ),
    )


class OrganizationDetailsInput(Schema):
    product_description: str | None = Field(
        None, description="Description of digital products being sold."
    )
    selling_categories: list[str] = Field(
        default_factory=list, description="Categories of products being sold."
    )
    pricing_models: list[str] = Field(
        default_factory=list, description="Pricing models used by the organization."
    )
    switching: bool = Field(False, description="Switching from another platform?")
    switching_from: (
        Literal["paddle", "lemon_squeezy", "gumroad", "stripe", "other"] | None
    ) = Field(None, description="Which platform the organization is migrating from.")


class OrganizationSocialPlatforms(StrEnum):
    x = "x"
    github = "github"
    facebook = "facebook"
    instagram = "instagram"
    youtube = "youtube"
    tiktok = "tiktok"
    linkedin = "linkedin"
    threads = "threads"
    discord = "discord"
    other = "other"


PLATFORM_DOMAINS = {
    "x": ["twitter.com", "x.com"],
    "github": ["github.com"],
    "facebook": ["facebook.com", "fb.com"],
    "instagram": ["instagram.com"],
    "youtube": ["youtube.com", "youtu.be"],
    "tiktok": ["tiktok.com"],
    "linkedin": ["linkedin.com"],
    "threads": ["threads.net"],
    "discord": ["discord.gg", "discord.com"],
}

# Reverse mapping: domain -> platform for auto-detection
DOMAIN_TO_PLATFORM: dict[str, str] = {}
for _platform, _domains in PLATFORM_DOMAINS.items():
    for _domain in _domains:
        DOMAIN_TO_PLATFORM[_domain] = _platform


def detect_platform_from_url(url: str) -> str | None:
    """Detect the social platform from a URL's hostname."""
    try:
        parsed = urlparse(url.lower())
        hostname = parsed.hostname or ""
        hostname = hostname.removeprefix("www.")
        return DOMAIN_TO_PLATFORM.get(hostname)
    except Exception:
        return None


class OrganizationSocialLink(Schema):
    platform: OrganizationSocialPlatforms = Field(
        ..., description="The social platform of the URL"
    )
    url: HttpUrlToStr = Field(..., description="The URL to the organization profile")

    @model_validator(mode="before")
    @classmethod
    def validate_url(cls, data: dict[str, Any]) -> dict[str, Any]:
        url = data.get("url", "")
        if not url or not isinstance(url, str):
            return data
        url = url.lower()

        # Auto-detect platform from URL domain, fallback to "other"
        detected = detect_platform_from_url(url)
        data["platform"] = detected or "other"

        return data


def _merge_customer_email_settings_defaults(value: Any) -> Any:
    if isinstance(value, dict):
        return resolve_default_customer_email_settings(value)
    return value


CustomerEmailSettings = Annotated[
    OrganizationCustomerEmailSettings,
    BeforeValidator(_merge_customer_email_settings_defaults),
]


def _serialize_organization_identifier(value: str | None) -> str | None:
    version = _ACTIVE_API_VERSION.get()
    if value is None and version is not None and version <= V2026_10:
        return ""
    return value


OrganizationIdentifier = Annotated[
    str | None,
    PlainSerializer(_serialize_organization_identifier),
    VersionedJsonSchema(lambda _: {"type": "string"}, up_to=V2026_10),
]


class OrganizationBase(IDSchema, TimestampedSchema):
    @model_validator(mode="before")
    @classmethod
    def public_identity(cls, value: Any) -> Any:
        if isinstance(value, OrganizationModel) and value.sandbox_of_id is not None:
            overrides = {
                name: getattr(value, name)
                for name in BUSINESS_SETTINGS & cls.model_fields.keys()
            }
            if "payment_ready" in cls.model_fields:
                overrides["can_accept_payments"] = value.can_accept_payments
                overrides["payment_unavailable_reason"] = (
                    value.payment_unavailable_reason
                )
            return AttributeOverlay(value.principal, overrides)
        return value

    display_name: Annotated[str, Version(starting_from=V2027_01)] = Field(
        description="Organization name for display, falling back to the slug and then the ID."
    )
    name: OrganizationIdentifier = Field(
        description="Organization name shown in checkout, customer portal, emails etc.",
    )
    slug: Annotated[
        OrganizationIdentifier,
        VersionedJsonSchema(
            lambda schema: {
                **schema,
                "description": "Organization slug used in checkout, the customer portal and card statements.",
            },
            starting_from=V2027_01,
        ),
        VersionedJsonSchema(
            lambda schema: {
                **schema,
                "description": "Unique organization slug in checkout, customer portal and credit card statements.",
            },
            up_to=V2026_10,
        ),
    ]
    avatar_url: str | None = Field(
        description="Avatar URL shown in checkout, customer portal, emails etc."
    )
    proration_behavior: ProrationBehaviorSetting = Field(
        description="Proration behavior applied when customer updates their subscription from the portal.",
    )
    allow_customer_updates: bool = Field(
        description="Whether customers can update their subscriptions from the customer portal.",
    )

    # Deprecated attributes
    bio: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)] = Field(
        ..., deprecated=""
    )
    company: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)] = Field(
        ...,
        deprecated="Legacy attribute no longer in use.",
    )
    blog: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)] = Field(
        ...,
        deprecated="Legacy attribute no longer in use.",
    )
    location: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)] = Field(
        ...,
        deprecated="Legacy attribute no longer in use.",
    )
    twitter_username: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)] = (
        Field(
            ...,
            deprecated="Legacy attribute no longer in use.",
        )
    )


BUSINESS_SETTINGS = frozenset(
    {
        "subscription_settings",
        "customer_email_settings",
        "customer_portal_settings",
        "dispute_settings",
        "default_presentment_currency",
        "feature_settings",
    }
)


class OrganizationPublicBase(OrganizationBase):
    # Attributes that we used to have publicly, but now want to hide from
    # the public schema.
    # Keep it for now for backward compatibility in the SDK
    email: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)]
    website: Annotated[SkipJsonSchema[str | None], Version(up_to=V2026_10)]
    socials: Annotated[
        SkipJsonSchema[list[OrganizationSocialLink]], Version(up_to=V2026_10)
    ]
    details_submitted_at: Annotated[
        SkipJsonSchema[datetime | None], Version(up_to=V2026_10)
    ]

    feature_settings: Annotated[
        SkipJsonSchema[OrganizationFeatureSettings | None], Version(up_to=V2026_10)
    ]
    subscription_settings: Annotated[
        SkipJsonSchema[OrganizationSubscriptionSettings], Version(up_to=V2026_10)
    ]
    customer_email_settings: Annotated[
        SkipJsonSchema[CustomerEmailSettings], Version(up_to=V2026_10)
    ]


class Organization(OrganizationBase):
    email: str | None = Field(description="Public support email.")
    website: str | None = Field(description="Official website of the organization.")
    socials: Annotated[list[OrganizationSocialLink], Version(up_to=V2026_10)] = Field(
        deprecated="Social links are no longer collected.",
        description="Links to social profiles.",
    )
    status: OrganizationStatus = Field(description="Current organization status")
    details_submitted_at: datetime | None = Field(
        description="When the business details were submitted.",
    )
    sso_enforced: bool = Field(
        description=(
            "Whether members must access this organization through its SSO connection."
        ),
    )

    default_presentment_currency: str = Field(
        description=(
            "Default presentment currency. "
            "Used as fallback in checkout and customer portal, "
            "if the customer's local currency is not available."
        )
    )
    feature_settings: OrganizationFeatureSettings | None = Field(
        description="Organization feature settings",
    )
    subscription_settings: OrganizationSubscriptionSettings = Field(
        description="Settings related to subscriptions management",
    )
    customer_email_settings: CustomerEmailSettings = Field(
        description="Settings related to customer emails",
    )
    customer_portal_settings: OrganizationCustomerPortalSettings = Field(
        description="Settings related to the customer portal",
    )
    dispute_settings: OrganizationDisputeSettings = Field(
        description="Settings related to disputes",
    )
    embed_hosts: Annotated[
        list[str],
        Version(up_to=V2026_10),
        Field(description=_embed_hosts_description),
    ]
    country: CountryAlpha2 | None = Field(
        None, description="Two-letter country code (ISO 3166-1 alpha-2)."
    )

    platform_id: Annotated[UUID4 | None, Version(starting_from=V2027_01)] = Field(
        description="ID of the platform that manages the organization."
    )
    external_id: Annotated[str | None, Version(starting_from=V2027_01)] = Field(
        description="ID of the organization in its platform's system."
    )

    capabilities: OrganizationCapabilities = Field(
        description="Capabilities currently granted to the organization.",
    )

    @computed_field(  # type: ignore[prop-decorator]
        exclude_if=Version(up_to=V2026_10).exclude_if,
        deprecated="Notification preferences are now configured per member.",
    )
    @property
    def notification_settings(self) -> SkipJsonSchema[OrganizationNotificationSettings]:
        """Deprecated. Notification preferences are now configured per member,
        not at the organization level. Still serialized with a static default for
        backward compatibility with older SDK versions that require the field, but
        hidden from the schema so it's dropped from future SDK versions."""
        return OrganizationNotificationSettings(
            new_order=True,
            new_subscription=True,
            chargeback_prevention=True,
            subscription_renewal=False,
        )


class OrganizationWithRole(Organization):
    """Variant of `Organization` embedded on `GET /v1/users/me` that
    includes the user's role on the organization."""

    role: OrganizationRole = Field(description="The user's role on this organization.")
    platform_id: UUID4 | None
    permissions: list[OrganizationPermission] = Field(
        description="The permissions the user's role grants on this organization."
    )

    @classmethod
    def from_organization(
        cls, organization: Any, role: OrganizationRole
    ) -> "OrganizationWithRole":
        """Build from a SQLAlchemy `Organization` plus the user's role."""
        return cls.model_validate_overlay(
            organization, role=role, permissions=sorted(ROLE_PERMISSIONS[role])
        )


class OrganizationRoleDefinition(Schema):
    """A role available in an organization and the permissions it grants."""

    id: OrganizationRole = Field(description="The role identifier.")
    permissions: list[OrganizationPermission] = Field(
        description="The permissions this role grants in the organization."
    )


class OrganizationEmbedStatus(Schema):
    embed_hosts: list[str] = Field(description=_embed_hosts_description)
    shared_hosts: list[str] = Field(
        description=(
            "Entries of `embed_hosts` admitting every tenant of a platform, "
            "such as `*.vercel.app`."
        )
    )
    wallet_hosts: list[str] = Field(
        description=(
            "Entries of `embed_hosts` registered with Stripe for wallet payments, "
            "such as Apple Pay and Google Pay."
        )
    )
    pending_wallet_hosts: list[str] = Field(
        description=(
            "Entries of `embed_hosts` that get wallet payments once the "
            "organization can take payments."
        )
    )


class OrganizationEmbedHosts(Schema):
    hosts: list[str] = Field(description=_embed_hosts_description)


class OrganizationEmbedHostsAdd(Schema):
    hosts: EmbedHostsInput


class OrganizationIndividualLegalEntitySchema(Schema):
    type: Literal["individual"]


class OrganizationCompanyLegalEntitySchema(Schema):
    type: Literal["company"]
    registered_name: str


OrganizationLegalEntitySchema = Annotated[
    OrganizationIndividualLegalEntitySchema | OrganizationCompanyLegalEntitySchema,
    Field(discriminator="type"),
]


class OrganizationCreate(Schema):
    name: NameInput
    slug: SlugInput | None = Field(
        None, description="Required, except for an organization created by a platform."
    )
    external_id: Annotated[
        Annotated[str, StringConstraints(min_length=1)] | None,
        Version(starting_from=V2027_01),
    ] = Field(
        None,
        description=(
            "ID of the organization in the platform's system. "
            "Only a platform can set it."
        ),
    )
    customer_invoice_prefix: Annotated[
        Omissible[CustomerInvoicePrefix], Version(starting_from=V2027_01)
    ] = Field(
        MISSING,
        description=(
            "Prefix of customer invoice numbers. Defaults to the slug, "
            "or to the start of the organization ID. Only a platform can set it."
        ),
    )
    avatar_url: AvatarUrl | None = None
    legal_entity: OrganizationLegalEntitySchema | None = None
    email: EmailStrDNS | None = Field(None, description="Public support email.")
    website: HttpUrlToStr | None = Field(
        None, description="Official website of the organization."
    )
    socials: Annotated[list[OrganizationSocialLink] | None, Version(up_to=V2026_10)] = (
        Field(
            None,
            deprecated="Social links are no longer collected. This value is ignored.",
            description="Link to social profiles.",
        )
    )
    details: OrganizationDetailsInput | None = Field(
        None,
        description="Private business details provided by the organization.",
    )
    country: CountryAlpha2Input | None = Field(
        None, description="Two-letter country code (ISO 3166-1 alpha-2)."
    )
    feature_settings: OrganizationFeatureSettingsUpdate | None = None
    subscription_settings: OrganizationSubscriptionSettings | None = None
    customer_email_settings: OrganizationCustomerEmailSettings | None = None
    customer_portal_settings: OrganizationCustomerPortalSettings | None = None
    default_presentment_currency: PresentmentCurrency = Field(
        PresentmentCurrency.usd,
        description="Default presentment currency for the organization",
    )


class OrganizationUpdate(Schema):
    name: Omissible[NameInput] = MISSING
    avatar_url: AvatarUrl | None = None

    email: EmailStrDNS | None = Field(None, description="Public support email.")
    website: HttpUrlToStr | None = Field(
        None, description="Official website of the organization."
    )
    socials: Annotated[
        Omissible[list[OrganizationSocialLink]], Version(up_to=V2026_10)
    ] = Field(
        MISSING,
        deprecated="Social links are no longer collected. This value is ignored.",
        description="Links to social profiles.",
    )
    details: Omissible[OrganizationDetailsInput] = Field(
        MISSING,
        description="Private business details provided by the organization.",
    )
    country: CountryAlpha2Input | None = Field(
        None, description="Two-letter country code (ISO 3166-1 alpha-2)."
    )

    feature_settings: Omissible[OrganizationFeatureSettingsUpdate] = MISSING
    subscription_settings: Omissible[OrganizationSubscriptionSettings] = MISSING
    customer_email_settings: Omissible[OrganizationCustomerEmailSettings] = MISSING
    customer_portal_settings: Omissible[OrganizationCustomerPortalSettings] = MISSING
    dispute_settings: Omissible[OrganizationDisputeSettingsUpdate] = MISSING
    default_presentment_currency: Omissible[PresentmentCurrency] = Field(
        MISSING, description="Default presentment currency for the organization"
    )
    sso_enforced: Omissible[bool] = Field(
        MISSING,
        description=(
            "Whether members must access this organization through its SSO "
            "connection. Turning this on requires an active SSO session for "
            "this organization and at least one enabled SSO connection."
        ),
    )


class OrganizationPaymentStatus(Schema):
    payment_ready: bool = Field(
        description="Whether the organization is ready to accept payments"
    )
    organization_status: OrganizationStatus = Field(
        description="Current organization status"
    )


class OrganizationDeletionBlockedReason(StrEnum):
    """Reasons why an organization cannot be immediately deleted."""

    HAS_ORDERS = "has_orders"
    HAS_ACTIVE_SUBSCRIPTIONS = "has_active_subscriptions"


class OrganizationDeletionResponse(Schema):
    """Response for organization deletion request."""

    deleted: bool = Field(
        description="Whether the organization was immediately deleted"
    )
    requires_support: bool = Field(
        description="Whether a support ticket was created for manual handling"
    )
    blocked_reasons: list[OrganizationDeletionBlockedReason] = Field(
        default_factory=list,
        description="Reasons why immediate deletion is blocked",
    )


class OrganizationValidateWebsiteRequest(Schema):
    url: HttpUrl = Field(description="The URL to validate.")


class OrganizationValidateWebsiteResponse(Schema):
    reachable: bool = Field(description="Whether the URL is reachable.")
    status: int | None = Field(
        default=None, description="HTTP status code returned by the URL."
    )
    error: str | None = Field(
        default=None, description="Error message if the URL is not reachable."
    )


class OrganizationSlugUpdate(Schema):
    slug: SlugInput


class OrganizationSlugChange(Schema):
    slug: str = Field(description="The slug before the change.")
    changed_at: datetime = Field(description="When the slug was changed.")
    released_at: datetime | None = Field(
        description=(
            "When the previous slug became available to other organizations. "
            "Null while the organization still reserves it."
        )
    )


class OrganizationSlugState(Schema):
    slug: str | None = Field(description="The current slug.")
    editable: bool = Field(
        description="Whether the organization can change its slug itself right now."
    )
    history: list[OrganizationSlugChange] = Field(
        description="Previous slugs, oldest first."
    )


class OrganizationListParams(QuerySchema):
    slug: str | None = Field(None, description="Filter by slug.")
    external_id: Annotated[
        MultipleQueryFilter[str] | None, Version(starting_from=V2027_01)
    ] = Field(
        None,
        title="ExternalID Filter",
        description="Filter by organization external ID.",
    )
