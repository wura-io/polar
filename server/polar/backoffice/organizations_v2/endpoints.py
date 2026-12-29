"""
Organizations V2 - Redesigned backoffice interface with improved UX.

This module provides a modern, three-column layout with:
- Enhanced list view with status tabs and smart grouping
- Progressive disclosure in detail views
- Contextual actions based on organization status
- Keyboard shortcuts and accessibility improvements
"""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import structlog
from fastapi import Depends, HTTPException, Query, Request
from pydantic import (
    UUID4,
    BaseModel,
    BeforeValidator,
    ValidationError,
    field_validator,
)
from pydantic_core import PydanticCustomError
from sqlalchemy import ColumnElement, Select, and_, case, false, func, or_, select
from sqlalchemy.orm import contains_eager
from tagflow import tag, text

from polar.backoffice.routing import BackofficeRouter
from polar.exceptions import PolarRequestValidationError
from polar.file.repository import FileRepository
from polar.file.sorting import FileSortProperty
from polar.kit.pagination import count_subquery
from polar.kit.schemas import empty_str_to_none
from polar.kit.sorting import Sorting
from polar.models import (
    BackofficeNote,
    Organization,
    User,
    UserOrganization,
)
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.customer import Customer
from polar.models.file import FileServiceTypes
from polar.models.order import Order, OrderStatus
from polar.models.organization import (
    CAPABILITY_METADATA,
    CAPABILITY_NAMES,
    OrganizationStatus,
)
from polar.organization.repository import OrganizationRepository
from polar.organization.schemas import OrganizationFeatureSettings
from polar.organization.service import organization as organization_service
from polar.organization_email.service import (
    organization_email as organization_email_service,
)
from polar.platform.repository import PlatformRepository
from polar.postgres import AsyncSession, get_db_session

from ..components import button, modal
from ..dependencies import get_admin
from ..layout import layout
from ..notes.repository import BackofficeNoteRepository
from ..responses import HXRedirectResponse
from ..search import organization_ilike
from ..support_cases.queries import cases_statement, open_case_organization_ids
from ..toast import add_toast
from .forms import (
    AddOrganizationInternalNoteForm,
    UpdateCatalogLimitsForm,
    UpdateOrganizationBasicForm,
    UpdateOrganizationDetailsForm,
    UpdateRateLimitGroupForm,
)
from .views.detail_view import OrganizationDetailView
from .views.list_view import (
    MIN_SEARCH_LENGTH,
    DeletedFilter,
    OrganizationListView,
    apply_deleted_filter,
)
from .views.modals import SetCapabilityModal
from .views.sections.files_section import FilesSection
from .views.sections.overview_section import OverviewSection
from .views.sections.settings_section import SettingsSection
from .views.sections.support_cases_list_section import SupportCasesListSection
from .views.sections.team_section import TeamSection

router = BackofficeRouter(prefix="/organizations", tags=["organizations"])

logger = structlog.getLogger(__name__)


class SetCapabilityForm(BaseModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def reason_min_length(cls, v: str) -> str:
        if len(v.strip()) < 10:
            raise ValueError("Reason must be at least 10 characters.")
        return v.strip()

    @classmethod
    def model_validate_form(cls, data: Any) -> "SetCapabilityForm":
        return cls.model_validate(dict(data))


async def count_test_sales(
    session: AsyncSession, organization_id: UUID4
) -> tuple[int, int]:
    """
    Count test sales (self-purchases by org team members with positive amounts).

    Uses UserOrganization + User to get actual org team member emails,
    NOT the Member model which represents customer usage entities.

    Returns (total_count, unrefunded_count).
    """
    team_member_emails_subquery = (
        select(func.lower(User.email))
        .join(UserOrganization, User.id == UserOrganization.user_id)
        .where(
            UserOrganization.organization_id == organization_id,
            UserOrganization.deleted_at.is_(None),
        )
        .correlate(None)
    )

    test_sales_filter = (
        Order.organization_id == organization_id,
        func.lower(Customer.email).in_(team_member_emails_subquery),
        Order.net_amount > 0,
    )

    orders_count_result = await session.execute(
        select(func.count(Order.id))
        .join(Customer, Order.customer_id == Customer.id)
        .where(*test_sales_filter)
    )
    orders_count = orders_count_result.scalar() or 0

    unrefunded_orders_result = await session.execute(
        select(func.count(Order.id))
        .join(Customer, Order.customer_id == Customer.id)
        .where(
            *test_sales_filter,
            Order.status.notin_([OrderStatus.refunded, OrderStatus.partially_refunded]),
        )
    )
    unrefunded_orders_count = unrefunded_orders_result.scalar() or 0

    return orders_count, unrefunded_orders_count


async def _orgs_with_open_cases(
    session: AsyncSession, organizations: Sequence[Organization]
) -> set[uuid.UUID]:
    """Org ids (among the given page) with at least one open support case
    ."""
    org_ids = [org.id for org in organizations]
    if not org_ids:
        return set()
    result = await session.execute(open_case_organization_ids(organization_ids=org_ids))
    return set(result.scalars().all())


async def _orgs_awaiting_reply(
    session: AsyncSession, organizations: Sequence[Organization]
) -> set[uuid.UUID]:
    """Org ids (among the given page) with an open case
    awaiting a platform reply."""
    org_ids = [org.id for org in organizations]
    if not org_ids:
        return set()
    result = await session.execute(
        open_case_organization_ids(organization_ids=org_ids, awaiting_reply=True)
    )
    return set(result.scalars().all())


async def _count_open_cases(session: AsyncSession) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(open_case_organization_ids().subquery())
        )
        or 0
    )


_STATUS_FILTERS: dict[str, OrganizationStatus] = {
    "active": OrganizationStatus.ACTIVE,
    "denied": OrganizationStatus.DENIED,
    "created": OrganizationStatus.CREATED,
    "offboarding": OrganizationStatus.OFFBOARDING,
    "offboarded": OrganizationStatus.OFFBOARDED,
    "blocked": OrganizationStatus.BLOCKED,
}


def _parse_status_filter(status: str | None) -> OrganizationStatus | None:
    return _STATUS_FILTERS.get(status) if status else None


def _normalize_search(q: str | None) -> str | None:
    return (q.strip() or None) if q else None


def _search_match(term: str) -> ColumnElement[bool]:
    return or_(organization_ilike(term), Organization.email.ilike(term))


def _search_rank(q: str) -> ColumnElement[int]:
    """Rank an `%q%` trigram match: exact first, then prefix, then substring."""
    return case((_search_match(q), 0), (_search_match(f"{q}%"), 1), else_=2)


def _apply_sql_sort(
    stmt: Select[*tuple[Any, ...]], sort: str, direction: str
) -> Select[*tuple[Any, ...]]:
    is_desc = direction == "desc"
    if sort == "name":
        return stmt.order_by(
            Organization.name.desc() if is_desc else Organization.name.asc()
        )
    if sort == "country":
        return stmt.order_by(
            Organization.country.desc().nullslast()
            if is_desc
            else Organization.country.asc().nullslast()
        )
    if sort == "created":
        return stmt.order_by(
            Organization.created_at.desc() if is_desc else Organization.created_at.asc()
        )
    if sort == "updated":
        return stmt.order_by(
            Organization.modified_at.desc()
            if is_desc
            else Organization.modified_at.asc()
        )
    if sort == "status_duration":
        return stmt.order_by(
            Organization.status_updated_at.desc().nullslast()
            if is_desc
            else Organization.status_updated_at.asc().nullsfirst()
        )
    if sort == "priority":
        return stmt.order_by(
            Organization.status.desc(),
            Organization.status_updated_at.asc().nullsfirst(),
        )
    return stmt


@router.get("/", name="organizations:list")
async def list_organizations(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    status: str | None = Query(None),
    q: str | None = Query(None),
    sort: str = Query("priority"),
    direction: str | None = Query(None),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    # Advanced filters
    platform_id: Annotated[
        uuid.UUID | None, BeforeValidator(empty_str_to_none), Query()
    ] = None,
    country: str | None = Query(""),
    days_in_status: str | None = Query("", pattern=r"^(\d+(-\d+)?)?$"),
    deleted: DeletedFilter | None = Query(None),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> None:
    """List organisations by status, country, platform and open cases."""
    list_view = OrganizationListView(session)

    # Convert empty strings to None and parse numbers
    q = _normalize_search(q)
    country = country if country else None
    min_days_in_status, _, max_days_in_status = (days_in_status or "").partition("-")
    # When searching, include deleted so matches surface.
    deleted_filter: DeletedFilter = deleted or ("include" if q else "exclude")

    status_filter = _parse_status_filter(status)

    # "Open cases" is a separate dimension (not an org status).
    selected_open_cases = status == "open_cases"

    # Build query
    stmt = select(Organization).where(Organization.sandbox_of_id.is_(None))

    # Apply filters
    if platform_id is not None:
        stmt = stmt.where(Organization.platform_id == platform_id)
    if status_filter:
        stmt = stmt.where(Organization.status == status_filter)
    elif selected_open_cases:
        # Don't apply the default denied/blocked exclusion: open cases
        # typically live on denied organizations.
        stmt = stmt.where(Organization.id.in_(open_case_organization_ids()))
    elif not q:
        # By default, exclude denied, blocked, and offboarded organizations
        # (terminal states with their own tabs) — but not when searching.
        stmt = stmt.where(
            Organization.status.notin_(
                [
                    OrganizationStatus.DENIED,
                    OrganizationStatus.BLOCKED,
                    OrganizationStatus.OFFBOARDED,
                ]
            )
        )

    search_too_short = False
    search_rank: ColumnElement[int] | None = None
    if q:
        try:
            stmt = stmt.where(Organization.id == uuid.UUID(q))
        except ValueError:
            if len(q) < MIN_SEARCH_LENGTH:
                # pg_trgm can't extract a trigram from a shorter pattern, so
                # the search would fall back to a seq scan of the whole table
                # (the search box fires on every keystroke).
                search_too_short = True
                stmt = stmt.where(false())
            else:
                stmt = stmt.where(_search_match(f"%{q}%"))
                search_rank = _search_rank(q)

    # Country filter
    if country:
        stmt = stmt.where(Organization.country == country)

    # Days in status filter
    if max_days_in_status:
        stmt = stmt.where(
            func.coalesce(Organization.status_updated_at, Organization.created_at)
            > datetime.now(UTC) - timedelta(days=int(max_days_in_status) + 1)
        )
    if min_days_in_status and int(min_days_in_status):
        threshold_date = datetime.now(UTC) - timedelta(days=int(min_days_in_status))
        # Organizations in status for more than X days:
        # - Either status_updated_at exists and is older than threshold
        # - Or status_updated_at is NULL (never changed) and created_at is older than threshold
        stmt = stmt.where(
            or_(
                Organization.status_updated_at <= threshold_date,
                and_(
                    Organization.status_updated_at.is_(None),
                    Organization.created_at <= threshold_date,
                ),
            )
        )

    stmt = apply_deleted_filter(stmt, deleted_filter)

    direction = direction or "asc"

    # A `%term%` match hits anywhere in the name, slug or email, so an exact
    # or prefix match can land pages deep. Rank it up front, unless the
    # operator picked a column to sort by.
    if search_rank is not None and sort == "priority":
        stmt = stmt.order_by(search_rank)

    stmt = _apply_sql_sort(stmt, sort, direction)
    offset = (page - 1) * limit
    stmt = stmt.offset(offset).limit(limit + 1)
    result = await session.execute(stmt)
    organizations = list(result.scalars().unique().all())
    has_more = len(organizations) > limit
    if has_more:
        organizations = organizations[:limit]
    open_case_org_ids = await _orgs_with_open_cases(session, organizations)
    awaiting_reply_org_ids = await _orgs_awaiting_reply(session, organizations)

    is_htmx_table_request = request.headers.get("HX-Target") == "org-list"
    lazy_counts_url = str(
        request.url_for("organizations:status_counts").include_query_params(
            **{k: v for k, v in request.query_params.items() if v}
        )
    )

    if is_htmx_table_request:
        with list_view.render_table_only(
            request,
            organizations,
            status_filter,
            page,
            has_more,
            sort,
            direction,
            open_case_org_ids=open_case_org_ids,
            awaiting_reply_org_ids=awaiting_reply_org_ids,
            selected_open_cases=selected_open_cases,
            search_too_short=search_too_short,
        ):
            pass
    else:
        countries = await list_view.get_distinct_countries()
        platform_repository = PlatformRepository.from_session(session)
        platforms = await platform_repository.get_all(
            platform_repository.get_list_statement()
        )
        open_cases_count = await _count_open_cases(session)
        with layout(
            request,
            [("Organizations", str(request.url))],
            "organizations:list",
        ):
            with list_view.render(
                request,
                organizations,
                status_filter,
                None,
                page,
                has_more,
                sort,
                direction,
                countries,
                country,
                platforms=platforms,
                selected_platform_id=platform_id,
                selected_q=q,
                selected_days_in_status=days_in_status,
                selected_deleted=deleted_filter,
                open_case_org_ids=open_case_org_ids,
                awaiting_reply_org_ids=awaiting_reply_org_ids,
                selected_open_cases=selected_open_cases,
                open_cases_count=open_cases_count,
                search_too_short=search_too_short,
                lazy_counts_url=lazy_counts_url,
            ):
                pass


@router.get("/status-counts", name="organizations:status_counts")
async def status_counts(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    status: str | None = Query(None),
    q: str | None = Query(None),
    deleted: DeletedFilter | None = Query(None),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> None:
    list_view = OrganizationListView(session)
    # Same normalization as the list: `lazy_counts_url` forwards the raw query
    # params, so a whitespace-only `q` must not flip the deleted filter here
    # while the list treats it as no search at all.
    q = _normalize_search(q)
    deleted_filter: DeletedFilter = deleted or ("include" if q else "exclude")
    open_cases_count = await _count_open_cases(session)
    status_filter = _parse_status_filter(status)
    counts = await list_view.get_status_counts(deleted_filter)
    list_view.render_status_tabs(
        request,
        status_filter,
        counts,
        status == "open_cases",
        open_cases_count,
    )


@router.get("/{organization_id}", name="organizations:detail")
async def get_organization_detail(
    request: Request,
    organization_id: UUID4,
    section: str = Query("overview"),
    files_page: int = Query(1, ge=1),
    files_limit: int = Query(10, ge=1, le=100),
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> None:
    """
    Organization detail view with three-column layout.

    Features:
    - Left sidebar: Section navigation
    - Main content: Current section details
    - Right sidebar: Contextual actions and metadata
    """
    repository = OrganizationRepository(session)

    # Fetch organization with relationships
    stmt = select(Organization).where(
        Organization.id == organization_id, Organization.sandbox_of_id.is_(None)
    )

    result = await session.execute(stmt)
    organization = result.scalars().unique().one_or_none()

    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    # Fetch members separately
    members_stmt = (
        select(UserOrganization)
        .join(User, User.id == UserOrganization.user_id)
        .options(contains_eager(UserOrganization.user))
        .where(
            UserOrganization.organization_id == organization_id,
            ~UserOrganization.is_deleted,
            ~User.is_deleted,
        )
    )
    members_result = await session.execute(members_stmt)
    members = list(members_result.scalars().unique().all())
    organization.members = members  # type: ignore[attr-defined]

    # Fetch owner user email for Plain search
    owner_user = await repository.get_owner_user(organization)
    owner_email = owner_user.email if owner_user else None

    # Determine impersonation target: owner, or first member as fallback
    impersonate_user = owner_user
    if not impersonate_user and members:
        impersonate_user = members[0].user

    # Any open case lights the Support Cases nav badge.
    open_case_count = await session.scalar(
        select(func.count()).select_from(
            count_subquery(
                cases_statement(organization_id=organization.id, status="open")
            )
        )
    )
    has_open_case = bool(open_case_count)

    # Create views
    detail_view = OrganizationDetailView(
        organization,
        owner_email=owner_email,
        impersonate_user=impersonate_user,
        has_open_case=has_open_case,
        notes=await BackofficeNoteRepository.from_session(session).list_by_organization(
            organization_id
        ),
        viewer_id=user_session.user_id,
    )

    # Render based on section
    with layout(
        request,
        [
            ("Organizations", str(request.url_for("organizations:list"))),
            (organization.display_name, str(request.url)),
        ],
        "organizations:detail",
    ):
        with detail_view.render(request, section):
            # Render section content
            if section == "overview":
                overview = OverviewSection(organization)
                with overview.render(request):
                    pass
            elif section == "team":
                team_section = TeamSection(organization)
                with team_section.render(request):
                    pass
            elif section == "files":
                # Fetch downloadable files from repository with pagination
                file_sorting: list[Sorting[FileSortProperty]] = [
                    (FileSortProperty.created_at, True)
                ]
                file_repository = FileRepository(session)
                files, files_count = await file_repository.paginate_by_organization(
                    organization.id,
                    service=FileServiceTypes.downloadable,
                    sorting=file_sorting,
                    limit=files_limit,
                    page=files_page,
                )
                files_section = FilesSection(
                    organization,
                    files=files,
                    page=files_page,
                    limit=files_limit,
                    total_count=files_count,
                )
                with files_section.render(request):
                    pass
            elif section == "support_case":
                case_rows = (
                    await session.execute(
                        cases_statement(
                            organization_id=organization.id,
                            viewer_user_id=user_session.user_id,
                        )
                    )
                ).all()
                support_cases_section = SupportCasesListSection(
                    organization,
                    case_rows,  # type: ignore[arg-type]
                )
                with support_cases_section.render(request):
                    pass
            elif section == "history":
                # TODO: Implement history section
                with tag.div():
                    text("History section coming soon...")
            elif section == "settings":
                settings_section = SettingsSection(organization)
                with settings_section.render(request):
                    pass
            else:
                with tag.div():
                    text(f"Unknown section: {section}")


@router.post(
    "/{organization_id}/support-email/verify",
    name="organizations:verify_support_email",
)
async def verify_support_email(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse:
    repository = OrganizationRepository.from_session(session)
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    await organization_email_service.mark_verified(session, organization)
    await add_toast(request, "Support email verified.", "success")

    return HXRedirectResponse(
        request,
        str(request.url_for("organizations:detail", organization_id=organization_id))
        + "?section=overview",
        303,
    )


@router.api_route(
    "/{organization_id}/block-dialog",
    name="organizations:block_dialog",
    methods=["GET", "POST"],
    response_model=None,
)
async def block_dialog(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Block organization dialog and action."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    if request.method == "POST":
        await organization_service.block_organization(session, organization)
        return HXRedirectResponse(
            request,
            str(
                request.url_for("organizations:detail", organization_id=organization_id)
            ),
            303,
        )

    with modal("Block Organization", open=True):
        with tag.form(
            hx_post=str(
                request.url_for(
                    "organizations:block_dialog",
                    organization_id=organization_id,
                )
            ),
            hx_target="#modal",
            classes="flex flex-col gap-4",
        ):
            with tag.p(classes="text-sm text-base-content/70"):
                text(
                    "Blocks all access, payments, and API. "
                    "Typically used for fraud or ToS violations."
                )

            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(variant="error", type="submit"):
                    text("Block Organization")

    return None


@router.post(
    "/{organization_id}/release-slug",
    name="organizations:release_slug",
    response_model=None,
)
async def release_slug(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> HXRedirectResponse:
    repository = OrganizationRepository.from_session(session)
    organization = await repository.get_by_id(
        organization_id, include_blocked=True, include_deleted=True
    )
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    data = await request.form()
    await organization_service.release_slug(session, organization, str(data["slug"]))

    return HXRedirectResponse(
        request,
        str(request.url_for("organizations:detail", organization_id=organization_id)),
        303,
    )


@router.api_route(
    "/{organization_id}/edit",
    name="organizations:edit",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_organization(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> HXRedirectResponse | None:
    """Edit organization details."""
    repository = OrganizationRepository(session)

    # Fetch organization
    organization = await repository.get_by_id(
        organization_id, include_blocked=True, include_deleted=True
    )
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error = None

    if request.method == "POST":
        data = await request.form()
        try:
            form = UpdateOrganizationBasicForm.model_validate_form(
                data, context={"current_slug": organization.slug}
            )
            previous_invoice_prefix = organization.customer_invoice_prefix
            organization = await organization_service.update_slug(
                session, organization, form.slug, user=user_session.user
            )
            exclude = {"slug"}
            if form.customer_invoice_prefix == previous_invoice_prefix:
                exclude.add("customer_invoice_prefix")
            organization = await repository.update(
                organization,
                update_dict=form.model_dump(exclude=exclude, exclude_none=True),
            )

            redirect_url = (
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                )
                + "?section=settings"
            )
            return HXRedirectResponse(request, redirect_url, 303)

        except ValidationError as e:
            validation_error = e
        except PolarRequestValidationError as e:
            validation_error = ValidationError.from_exception_data(
                title="UpdateOrganizationBasicForm",
                line_errors=[
                    {
                        "loc": error["loc"][1:],
                        "type": PydanticCustomError(error["type"], error["msg"]),
                        "input": error["input"],
                    }
                    for error in e.errors()
                ],
            )

    # Prepare data for form rendering
    form_data = {
        "name": organization.name,
        "slug": organization.slug,
        "customer_invoice_prefix": organization.customer_invoice_prefix,
    }

    with modal("Edit Basic Settings", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Update organization name, slug, and customer invoice prefix")

        with UpdateOrganizationBasicForm.render(
            data=form_data,
            validation_error=validation_error,
            hx_post=str(
                request.url_for("organizations:edit", organization_id=organization_id)
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            # Action buttons
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(
                    type="submit",
                    variant="primary",
                ):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-details",
    name="organizations:edit_details",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_details(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization details (about, product description, intended use)."""
    repository = OrganizationRepository(session)

    # Fetch organization
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error = None

    if request.method == "POST":
        try:
            data = await request.form()
            form = UpdateOrganizationDetailsForm.model_validate_form(data)

            # Update organization with form data
            form_dict = form.model_dump(exclude_none=True)
            organization = await repository.update(
                organization,
                update_dict=form_dict,
            )
            redirect_url = (
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                )
                + "?section=settings"
            )
            return HXRedirectResponse(request, redirect_url, 303)

        except ValidationError as e:
            validation_error = e

    # Prepare data for form rendering
    form_data = {
        "email": organization.email,
        "website": organization.website,
        "details": organization.details or {},
    }

    with modal("Edit Organization Details", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Update organization email, website, and details")

        with UpdateOrganizationDetailsForm.render(
            data=form_data,
            validation_error=validation_error,
            hx_post=str(
                request.url_for(
                    "organizations:edit_details", organization_id=organization_id
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            # Action buttons
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(
                    type="submit",
                    variant="primary",
                ):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-order-settings",
    name="organizations:edit_order_settings",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_order_settings(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization order settings."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    if request.method == "POST":
        data = await request.form()
        updated_order_settings = {
            **organization.order_settings,
            "invoice_numbering": data.get("invoice_numbering", "organization"),
        }
        await repository.update(
            organization, update_dict={"order_settings": updated_order_settings}
        )
        return HXRedirectResponse(
            request,
            str(
                request.url_for("organizations:detail", organization_id=organization_id)
            )
            + "?section=settings",
            303,
        )

    current = organization.order_settings.get("invoice_numbering", "organization")

    with modal("Edit Order Settings", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Configure how invoice numbers are generated")

        with tag.form(
            hx_post=str(
                request.url_for(
                    "organizations:edit_order_settings",
                    organization_id=organization_id,
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            with tag.div(classes="space-y-3"):
                for value, label, desc in [
                    (
                        "organization",
                        "Organization-wide",
                        "Sequential numbering across all customers",
                    ),
                    ("customer", "Per-customer", "Separate numbering per customer"),
                ]:
                    with tag.label(
                        classes="label cursor-pointer justify-start gap-3 p-3 border border-base-300 rounded-lg hover:bg-base-200"
                    ):
                        with tag.input(
                            type="radio",
                            name="invoice_numbering",
                            value=value,
                            classes="radio radio-sm",
                            **{"checked": ""} if current == value else {},
                        ):
                            pass
                        with tag.div():
                            with tag.div(classes="font-semibold text-sm"):
                                text(label)
                            with tag.div(classes="text-xs text-base-content/60"):
                                text(desc)

            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(type="submit", variant="primary"):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-rate-limit-group",
    name="organizations:edit_rate_limit_group",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_rate_limit_group(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization rate limit group."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error: ValidationError | None = None

    if request.method == "POST":
        data = await request.form()
        try:
            form = UpdateRateLimitGroupForm.model_validate_form(data)
            await repository.update(
                organization,
                update_dict={"rate_limit_group": form.rate_limit_group},
            )
            return HXRedirectResponse(
                request,
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                )
                + "?section=settings",
                303,
            )
        except ValidationError as e:
            validation_error = e

    with modal("Edit Rate Limit Group", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Configure which rate limit group applies to this organization")

        with UpdateRateLimitGroupForm.render(
            data={"rate_limit_group": organization.rate_limit_group.value},
            validation_error=validation_error,
            hx_post=str(
                request.url_for(
                    "organizations:edit_rate_limit_group",
                    organization_id=organization_id,
                )
            ),
            hx_target="#modal",
            classes="flex flex-col",
        ):
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(type="submit", variant="primary"):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-catalog-limits",
    name="organizations:edit_catalog_limits",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_catalog_limits(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization catalog limits."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error: ValidationError | None = None

    if request.method == "POST":
        data = await request.form()
        try:
            form = UpdateCatalogLimitsForm.model_validate_form(data)
            await repository.update(
                organization,
                update_dict=form.model_dump(),
            )
            return HXRedirectResponse(
                request,
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                )
                + "?section=settings",
                303,
            )
        except ValidationError as e:
            validation_error = e

    with modal("Edit Catalog Limits", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text(
                "Archived products count towards these limits; deleted products and benefits do not."
            )

        with UpdateCatalogLimitsForm.render(
            data={
                "products_limit": organization.products_limit,
                "benefits_limit": organization.benefits_limit,
            },
            validation_error=validation_error,
            hx_post=str(
                request.url_for(
                    "organizations:edit_catalog_limits",
                    organization_id=organization_id,
                )
            ),
            hx_target="#modal",
            classes="flex flex-col",
        ):
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(type="submit", variant="primary"):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-features",
    name="organizations:edit_features",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_features(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization feature flags."""
    repository = OrganizationRepository(session)

    # Fetch organization
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error = None

    if request.method == "POST":
        try:
            data = await request.form()

            # Parse boolean feature flags from form data
            feature_flags: dict[str, bool] = {}
            for (
                field_name,
                field_info,
            ) in OrganizationFeatureSettings.model_fields.items():
                if field_info.annotation is bool:
                    feature_flags[field_name] = field_name in data

            # Merge with existing feature_settings
            updated_feature_settings = {
                **organization.feature_settings,
                **feature_flags,
            }

            update_dict: dict[str, Any] = {"feature_settings": updated_feature_settings}
            # Enforcement outliving SSO would strand the organization: no SSO
            # session can be minted, and enforcement hides it from every other one.
            if not updated_feature_settings.get("sso_enabled", False):
                update_dict["sso_enforced"] = False

            # Update organization
            organization = await repository.update(
                organization,
                update_dict=update_dict,
            )

            redirect_url = (
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                )
                + "?section=settings"
            )
            return HXRedirectResponse(request, redirect_url, 303)

        except ValidationError as e:
            validation_error = e

    # Render feature flags form
    with modal("Edit Feature Flags", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Enable or disable feature flags for this organization")

        with tag.form(
            hx_post=str(
                request.url_for(
                    "organizations:edit_features", organization_id=organization_id
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            # Feature flags checkboxes (boolean fields only)
            with tag.div(classes="space-y-3"):
                for (
                    field_name,
                    field_info,
                ) in OrganizationFeatureSettings.model_fields.items():
                    if field_info.annotation is not bool:
                        continue
                    enabled = organization.feature_settings.get(field_name, False)
                    label = field_name.replace("_", " ").title()

                    with tag.div(classes="form-control"):
                        with tag.label(
                            classes="label cursor-pointer justify-start gap-3"
                        ):
                            with tag.input(
                                type="checkbox",
                                name=field_name,
                                classes="checkbox checkbox-sm",
                                **{"checked": ""} if enabled else {},
                            ):
                                pass
                            with tag.span(classes="label-text"):
                                text(label)

            # Action buttons
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(
                    type="submit",
                    variant="primary",
                ):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/edit-checkout-settings",
    name="organizations:edit_checkout_settings",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_checkout_settings(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Edit organization checkout settings (e.g., require 3DS)."""
    repository = OrganizationRepository(session)

    # Fetch organization
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    if request.method == "POST":
        data = await request.form()

        # Parse checkout settings from form data
        checkout_settings = {
            "require_3ds": "require_3ds" in data,
        }

        # Merge with existing checkout_settings
        updated_checkout_settings = {
            **organization.checkout_settings,
            **checkout_settings,
        }

        # Update organization
        await repository.update(
            organization,
            update_dict={"checkout_settings": updated_checkout_settings},
        )

        redirect_url = (
            str(
                request.url_for("organizations:detail", organization_id=organization_id)
            )
            + "?section=settings"
        )
        return HXRedirectResponse(request, redirect_url, 303)

    # Render checkout settings form
    require_3ds = organization.checkout_require_3ds

    with modal("Edit Checkout Settings", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Configure checkout behavior for this organization")

        with tag.form(
            hx_post=str(
                request.url_for(
                    "organizations:edit_checkout_settings",
                    organization_id=organization_id,
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            # Checkout settings checkboxes
            with tag.div(classes="space-y-3"):
                with tag.div(classes="form-control"):
                    with tag.label(classes="label cursor-pointer justify-start gap-3"):
                        with tag.input(
                            type="checkbox",
                            name="require_3ds",
                            classes="checkbox checkbox-sm",
                            **{"checked": ""} if require_3ds else {},
                        ):
                            pass
                        with tag.span(classes="label-text"):
                            text("Require 3DS on all checkouts")

            # Action buttons
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(
                    type="submit",
                    variant="primary",
                ):
                    text("Save Changes")

    return None


@router.api_route(
    "/{organization_id}/add-note",
    name="organizations:add_note",
    methods=["GET", "POST"],
    response_model=None,
)
async def add_note(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> HXRedirectResponse | None:
    """Add internal notes to an organization."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    validation_error = None

    if request.method == "POST":
        try:
            data = await request.form()
            form = AddOrganizationInternalNoteForm.model_validate_form(data)
            await BackofficeNoteRepository.from_session(session).create(
                BackofficeNote(
                    organization=organization,
                    author=user_session.user,
                    body=form.note,
                )
            )
            return HXRedirectResponse(
                request,
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                ),
                303,
            )

        except ValidationError as e:
            validation_error = e

    with modal("Add Internal Note", open=True):
        with tag.p(classes="text-sm text-base-content/60 mb-4"):
            text("Add an internal note about this organization (admin only)")

        with AddOrganizationInternalNoteForm.render(
            validation_error=validation_error,
            hx_post=str(
                request.url_for(
                    "organizations:add_note", organization_id=organization_id
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            # Action buttons
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(
                    type="submit",
                    variant="primary",
                ):
                    text("Add Note")

    return None


@router.api_route(
    "/{organization_id}/notes/{note_id}/edit",
    name="organizations:edit_note",
    methods=["GET", "POST"],
    response_model=None,
)
async def edit_note(
    request: Request,
    organization_id: UUID4,
    note_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> HXRedirectResponse | None:
    note_repository = BackofficeNoteRepository.from_session(session)
    note = await note_repository.get_organization_note_by_author(
        note_id, organization_id, user_session.user_id
    )
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")

    validation_error = None

    if request.method == "POST":
        try:
            data = await request.form()
            form = AddOrganizationInternalNoteForm.model_validate_form(data)
            if form.note != note.body:
                await note_repository.update(note, update_dict={"body": form.note})
            return HXRedirectResponse(
                request,
                str(
                    request.url_for(
                        "organizations:detail", organization_id=organization_id
                    )
                ),
                303,
            )
        except ValidationError as e:
            validation_error = e

    with modal("Edit Internal Note", open=True):
        with AddOrganizationInternalNoteForm.render(
            data={"note": note.body},
            validation_error=validation_error,
            hx_post=str(
                request.url_for(
                    "organizations:edit_note",
                    organization_id=organization_id,
                    note_id=note_id,
                )
            ),
            hx_target="#modal",
            classes="space-y-4",
        ):
            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with button(type="submit", variant="primary"):
                    text("Save Note")

    return None


@router.post(
    "/{organization_id}/make-owner/{user_id}",
    name="organizations:make_owner",
)
async def make_owner(
    request: Request,
    organization_id: UUID4,
    user_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse:
    """Make a user the owner of the organization."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    try:
        await organization_service.change_owner(
            session, new_owner_id=user_id, organization_id=organization_id
        )
    except Exception as e:
        logger.error("Failed to make user owner", error=str(e))
        raise HTTPException(status_code=400, detail=str(e))

    redirect_url = (
        str(request.url_for("organizations:detail", organization_id=organization_id))
        + "?section=team"
    )
    return HXRedirectResponse(request, redirect_url, 303)


@router.delete(
    "/{organization_id}/remove-member/{user_id}",
    name="organizations:remove_member",
)
async def remove_member(
    request: Request,
    organization_id: UUID4,
    user_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse:
    """Remove a member from the organization."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    # Remove the user from the organization
    try:
        from polar.user_organization.service import (
            user_organization as user_organization_service,
        )

        await user_organization_service.remove_member(
            session,
            user_id=user_id,
            organization_id=organization.id,
        )
    except Exception as e:
        logger.error("Failed to remove member", error=str(e))
        raise HTTPException(status_code=400, detail=str(e))

    redirect_url = (
        str(request.url_for("organizations:detail", organization_id=organization_id))
        + "?section=team"
    )
    return HXRedirectResponse(request, redirect_url, 303)


@router.api_route(
    "/{organization_id}/delete-dialog",
    name="organizations:delete_dialog",
    methods=["GET", "POST"],
    response_model=None,
)
async def delete_dialog(
    request: Request,
    organization_id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> HXRedirectResponse | None:
    """Delete organization dialog and action."""
    repository = OrganizationRepository(session)

    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if not organization:
        raise HTTPException(status_code=404, detail="Organization not found")

    if request.method == "POST":
        await organization_service.soft_delete_organization(session, organization)

        return HXRedirectResponse(
            request,
            str(request.url_for("organizations:list")),
            303,
        )

    with modal(f"Delete Organization {organization.display_name}", open=True):
        with tag.div(classes="flex flex-col gap-4"):
            with tag.p(classes="font-semibold text-error"):
                text("Are you sure you want to delete this organization?")

            with tag.div(classes="bg-base-200 p-4 rounded-lg"):
                with tag.p(classes="font-semibold mb-2"):
                    text("Deleting this organization DOES NOT:")
                with tag.ul(classes="list-disc list-inside space-y-1 text-sm"):
                    with tag.li():
                        text("Delete or anonymize users")
                    with tag.li():
                        text("Delete or anonymize the account")
                    with tag.li():
                        text(
                            "Delete customers, products, discounts, benefits, or checkouts"
                        )
                    with tag.li():
                        text("Revoke granted benefits")
                    with tag.li():
                        text("Remove API tokens")

            with tag.div(classes="modal-action pt-6 border-t border-base-200"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                with tag.form(
                    hx_post=str(
                        request.url_for(
                            "organizations:delete_dialog",
                            organization_id=organization_id,
                        )
                    ),
                ):
                    with button(variant="error", type="submit"):
                        text("Delete Organization")

    return None


# =============================================================================
# Fee Credit Management Endpoints
# =============================================================================


@router.api_route(
    "/{organization_id}/capabilities/{capability}",
    name="organizations:set_capability",
    methods=["GET", "POST"],
    response_model=None,
)
async def set_capability(
    request: Request,
    organization_id: UUID4,
    capability: str,
    value: bool,
    session: AsyncSession = Depends(get_db_session),
    user_session: BackofficeUserSession = Depends(get_admin),
) -> HXRedirectResponse | None:
    """Render the capability override modal (GET) or apply it (POST)."""
    if capability not in CAPABILITY_NAMES:
        raise HTTPException(status_code=404, detail="Unknown capability")

    repository = OrganizationRepository(session)
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if organization is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    current_value = organization.capabilities[capability]

    settings_url = str(
        request.url_for(
            "organizations:detail", organization_id=organization_id
        ).include_query_params(section="settings")
    )

    if current_value == value:
        state = "enabled" if value else "disabled"
        await add_toast(
            request,
            f"Capability '{capability}' is already {state}.",
            "error",
        )
        return HXRedirectResponse(request, settings_url, 303)

    label, _ = CAPABILITY_METADATA[capability]
    validation_error: ValidationError | None = None

    if request.method == "POST":
        data = await request.form()
        try:
            form = SetCapabilityForm.model_validate_form(data)
            await organization_service.set_capability(
                session,
                organization,
                capability,
                value,
                reason=form.reason,
                admin_email=user_session.user.email,
                author=user_session.user,
            )

            action_word = "enabled" if value else "disabled"
            await add_toast(
                request,
                f"Capability '{label}' has been {action_word}.",
                "success",
            )
            return HXRedirectResponse(request, settings_url, 303)
        except ValidationError as e:
            validation_error = e

    form_action = str(
        request.url_for(
            "organizations:set_capability",
            organization_id=organization_id,
            capability=capability,
        ).include_query_params(value="true" if value else "false")
    )
    modal_view = SetCapabilityModal(
        organization,
        capability,
        label,
        value,
        form_action,
        validation_error,
    )
    with modal_view.render():
        pass

    return None


__all__ = ["router"]
