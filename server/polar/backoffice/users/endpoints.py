import uuid
from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Form, HTTPException, Query, Request
from pydantic import UUID4
from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload
from tagflow import tag, text

from polar.backoffice.routing import BackofficeRouter
from polar.kit.pagination import PaginationParamsQuery
from polar.models import OrganizationSSOConnection, User, UserOrganization
from polar.models.user import OAuthAccount, OAuthPlatform
from polar.organization.sorting import OrganizationSortProperty
from polar.postgres import AsyncSession, get_db_read_session, get_db_session
from polar.sso.repository import OrganizationSSOConnectionRepository
from polar.user import sorting
from polar.user.repository import UserRepository
from polar.user.schemas import UserDeletionBlockedReason
from polar.user.service import user as user_service
from polar.user.sorting import UserSortProperty

from .. import formatters
from ..components import (
    alert,
    button,
    datatable,
    description_list,
    input,
    modal,
    section,
    status_badge,
)
from ..components._clipboard_button import clipboard_button
from ..layout import layout
from ..toast import add_toast

router = BackofficeRouter()


class FullNameColumn(datatable.DatatableAttrColumn[User, UserSortProperty]):
    def __init__(self) -> None:
        super().__init__("full_name", "Full Name")


_SIGN_IN_PLATFORMS = {OAuthPlatform.github, OAuthPlatform.google, OAuthPlatform.apple}


def _platform_label(account: OAuthAccount) -> str:
    return str(account.platform).replace("_", " ").title()


def _render_oauth_account(account: OAuthAccount) -> None:
    with tag.li(
        classes="flex items-start justify-between gap-4 "
        "border-b border-base-200 py-3 last:border-b-0"
    ):
        with tag.div(classes="flex flex-col gap-0.5 min-w-0"):
            with tag.div(classes="flex items-center gap-2 font-medium"):
                text(_platform_label(account))
                if account.deleted_at is not None:
                    with tag.div(classes="badge badge-sm badge-neutral"):
                        text("Removed")
            with tag.div(classes="text-sm text-base-content/60 break-all"):
                text(
                    " · ".join(
                        value
                        for value in (account.account_email, account.account_username)
                        if value
                    )
                )
            with tag.div(
                classes="flex items-center gap-1 font-mono text-xs text-base-content/60"
            ):
                text(account.account_id)
                with clipboard_button(account.account_id):
                    pass
        with tag.div(classes="shrink-0 text-right text-xs text-base-content/60"):
            with tag.div():
                text(f"Connected {account.created_at.strftime('%Y-%m-%d')}")
            if account.deleted_at is not None:
                with tag.div():
                    text(f"Removed {account.deleted_at.strftime('%Y-%m-%d')}")
            elif account.expires_at is not None:
                with tag.div():
                    text(
                        "Token expires "
                        f"{datetime.fromtimestamp(account.expires_at, tz=UTC).strftime('%Y-%m-%d')}"
                    )


class OrganizationColumn(datatable.DatatableColumn[UserOrganization]):
    def render(
        self, request: Request, item: UserOrganization
    ) -> Generator[None] | None:
        organization = item.organization
        with tag.div(classes="flex flex-col"):
            with tag.div(classes="flex items-center gap-2"):
                with tag.a(
                    href=str(
                        request.url_for(
                            "organizations:detail", organization_id=organization.id
                        )
                    ),
                    classes="link font-medium",
                ):
                    text(organization.name or organization.slug or str(organization.id))
                if organization.is_deleted:
                    with tag.div(classes="badge badge-sm badge-neutral"):
                        text("Deleted")
            if organization.slug:
                with tag.span(classes="font-mono text-xs text-base-content/60"):
                    text(organization.slug)
        return None


class OrganizationStatusColumn(datatable.DatatableColumn[UserOrganization]):
    def render(
        self, request: Request, item: UserOrganization
    ) -> Generator[None] | None:
        with status_badge(item.organization.status):
            pass
        return None


class RoleColumn(datatable.DatatableColumn[UserOrganization]):
    def render(
        self, request: Request, item: UserOrganization
    ) -> Generator[None] | None:
        text(item.role.capitalize())
        if item.deleted_at is not None:
            with tag.div(classes="text-xs text-base-content/60"):
                text(f"Removed {item.deleted_at.strftime('%Y-%m-%d')}")
        return None


@router.get("/", name="users:list")
async def list(
    request: Request,
    pagination: PaginationParamsQuery,
    sorting: sorting.ListSorting,
    query: str | None = Query(None),
    session: AsyncSession = Depends(get_db_read_session),
) -> None:
    repository = UserRepository.from_session(session)
    statement = repository.get_base_statement()
    if query:
        try:
            statement = statement.where(User.id == uuid.UUID(query))
        except ValueError:
            statement = (
                statement.outerjoin(User.oauth_accounts)
                .where(
                    or_(
                        User.email.ilike(f"%{query}%"),
                        OAuthAccount.account_email.ilike(f"%{query}%"),
                    )
                )
                .distinct()
            )
    statement = repository.apply_sorting(statement, sorting)
    items, has_more = await repository.paginate_has_more(
        statement, limit=pagination.limit, page=pagination.page
    )

    with layout(
        request,
        [
            ("Users", str(request.url_for("users:list"))),
        ],
        "users:list",
    ):
        with tag.div(classes="flex flex-col gap-4"):
            with tag.h1(classes="text-4xl"):
                text("Users")
            with tag.form(method="GET", classes="w-full flex flex-row gap-2"):
                with input.search("query", query):
                    pass
                with button(type="submit"):
                    text("Filter")
            with datatable.Datatable[User, UserSortProperty](
                datatable.DatatableAttrColumn(
                    "id", "ID", href_route_name="users:get", clipboard=True
                ),
                datatable.DatatableAttrColumn(
                    "email", "Email", clipboard=True, sorting=UserSortProperty.email
                ),
                FullNameColumn(),
                datatable.DatatableDateTimeColumn(
                    "created_at",
                    "Created At",
                    sorting=UserSortProperty.created_at,
                ),
            ).render(request, items, sorting=sorting):
                pass
            with datatable.pagination_has_more(
                request, pagination, len(items), has_more
            ):
                pass


@router.api_route("/{id}", name="users:get", methods=["GET", "POST"])
async def get(
    request: Request,
    id: UUID4,
    session: AsyncSession = Depends(get_db_session),
) -> Any:
    repository = UserRepository.from_session(session)
    user = await repository.get_by_id(id)

    if user is None:
        raise HTTPException(status_code=404)

    user_orgs_result = await session.execute(
        select(UserOrganization)
        .options(selectinload(UserOrganization.organization))
        .where(UserOrganization.user_id == user.id)
    )
    user_orgs = user_orgs_result.scalars().all()

    active_oauth_result = await session.execute(
        select(OAuthAccount).where(
            OAuthAccount.user_id == user.id,
            ~OAuthAccount.is_deleted,
        )
    )
    active_oauth_accounts = active_oauth_result.scalars().all()

    deleted_oauth_result = await session.execute(
        select(OAuthAccount).where(
            OAuthAccount.user_id == user.id,
            OAuthAccount.is_deleted,
        )
    )
    deleted_oauth_accounts = deleted_oauth_result.scalars().all()

    sso_repository = OrganizationSSOConnectionRepository.from_session(session)
    has_sso = bool(
        await sso_repository.get_all(
            sso_repository.get_base_statement()
            .where(
                OrganizationSSOConnection.enabled,
                OrganizationSSOConnection.organization_id.in_(
                    [m.organization_id for m in user_orgs if m.deleted_at is None]
                ),
            )
            .limit(1)
        )
    )
    sign_in_methods = [
        "Email code",
        *(
            _platform_label(account)
            for account in active_oauth_accounts
            if account.platform in _SIGN_IN_PLATFORMS
        ),
        *(["Organization SSO"] if has_sso else []),
    ]

    memberships = sorted(
        user_orgs,
        key=lambda m: (
            m.deleted_at is not None or m.organization.is_deleted,
            -m.organization.created_at.timestamp(),
        ),
    )

    with layout(
        request,
        [
            ("Users", str(request.url_for("users:list"))),
            (user.email, str(request.url)),
        ],
        "users:get",
    ):
        with tag.div(classes="flex flex-col gap-8"):
            with tag.header(classes="flex flex-wrap items-start justify-between gap-6"):
                with tag.div(classes="flex flex-col gap-2 min-w-0"):
                    with tag.div(
                        classes="flex items-center gap-1 text-sm text-base-content/60"
                    ):
                        with tag.span(classes="font-mono break-all"):
                            text(str(user.id))
                        with clipboard_button(str(user.id)):
                            pass
                    with tag.div(classes="flex flex-wrap items-center gap-3"):
                        with tag.h1(classes="text-3xl font-semibold break-all"):
                            text(user.full_name or user.email)
                        if not user.full_name:
                            with clipboard_button(user.email):
                                pass
                        if user.blocked_at is not None:
                            with tag.div(classes="badge badge-error"):
                                text("Blocked")
                    if user.full_name:
                        with tag.div(
                            classes="flex items-center gap-1 text-sm text-base-content/60"
                        ):
                            with tag.span(classes="break-all"):
                                text(user.email)
                            with clipboard_button(user.email):
                                pass
                with tag.div(classes="flex flex-wrap gap-2"):
                    with button(
                        variant="error",
                        outline=True,
                        hx_get=str(request.url_for("users:delete", id=user.id)),
                        hx_target="#modal",
                    ):
                        text("Delete User")

            if user.blocked_at is not None:
                with alert("error", soft=True):
                    text(f"Blocked since {formatters.datetime(user.blocked_at)} UTC")

            with tag.div(classes="border-y border-base-200 py-5"):
                with description_list.DescriptionGrid[User](
                    description_list.DescriptionListDateTimeItem(
                        "created_at", "Joined"
                    ),
                    columns="grid-cols-1 sm:grid-cols-3",
                ).render(request, user):
                    with description_list.grid_item("Can sign in with"):
                        text(", ".join(sign_in_methods))
                    with description_list.grid_item("Terms accepted"):
                        text(
                            formatters.datetime(user.accepted_terms_of_service_at)
                            if user.accepted_terms_of_service_at is not None
                            else "Not accepted"
                        )

            with tag.div(classes="grid grid-cols-1 xl:grid-cols-5 gap-x-12 gap-y-8"):
                with tag.div(classes="xl:col-span-3 min-w-0"):
                    with section("Organizations"):
                        if memberships:
                            with datatable.Datatable[
                                UserOrganization, OrganizationSortProperty
                            ](
                                OrganizationColumn("Organization"),
                                OrganizationStatusColumn("Status"),
                                datatable.DatatableDateTimeColumn(
                                    "organization.created_at", "Created"
                                ),
                                RoleColumn("Role"),
                                datatable.DatatableActionsColumn(
                                    "",
                                    datatable.DatatableActionHTMX[UserOrganization](
                                        "Delete Organization",
                                        lambda r, i: str(
                                            r.url_for(
                                                "organizations:delete_dialog",
                                                organization_id=i.organization_id,
                                            )
                                        ),
                                        target="#modal",
                                        hidden=lambda _, i: i.organization.is_deleted,
                                    ),
                                ),
                            ).render(request, memberships):
                                pass
                        else:
                            with tag.p(classes="text-sm text-base-content/60"):
                                text("Not a member of any organization")

                with tag.div(classes="xl:col-span-2 flex flex-col gap-8 min-w-0"):
                    with section("Connected accounts"):
                        if active_oauth_accounts or deleted_oauth_accounts:
                            with tag.ul():
                                for account in (
                                    *active_oauth_accounts,
                                    *deleted_oauth_accounts,
                                ):
                                    _render_oauth_account(account)
                        else:
                            with tag.p(classes="text-sm text-base-content/60"):
                                text("No connected accounts")


@router.api_route(
    "/{id}/delete",
    name="users:delete",
    methods=["GET", "POST"],
)
async def delete_user(
    request: Request,
    id: UUID4,
    confirm: bool = Form(False),
    session: AsyncSession = Depends(get_db_session),
) -> Any:
    repository = UserRepository.from_session(session)
    user = await repository.get_by_id(id)

    if user is None:
        raise HTTPException(status_code=404)

    # Check if user can be deleted
    check_result = await user_service.check_can_delete(session, user)
    has_blocking_reasons = bool(check_result.blocked_reasons)

    if request.method == "POST" and confirm:
        if has_blocking_reasons:
            # Show error if there are blocking reasons
            error_message = "Cannot delete user: "
            if (
                UserDeletionBlockedReason.HAS_ACTIVE_ORGANIZATIONS
                in check_result.blocked_reasons
            ):
                error_message += (
                    "User has active organizations that must be deleted first."
                )
            await add_toast(request, error_message, "error")
            return

        # Perform the soft deletion
        await user_service.soft_delete_user(session, user)
        await add_toast(
            request,
            f"User {user.email} has been soft-deleted",
            "success",
        )
        return

    # Show modal with errors if any
    with modal(f"Delete User {user.email}", open=True):
        with tag.div(classes="flex flex-col gap-4"):
            with tag.p():
                text("Are you sure you want to delete this user? ")
                text("This will soft-delete the user account, anonymize PII, ")
                text("and remove all OAuth accounts. This action cannot be undone.")

            # Show blocking reasons if any
            if has_blocking_reasons:
                with tag.div(classes="alert alert-error"):
                    with tag.div(classes="flex items-center gap-2"):
                        with tag.div(classes="icon-alert-triangle"):
                            pass
                        with tag.p():
                            text("Cannot delete this user:")
                            with tag.ul(classes="list-disc pl-4 mt-1"):
                                if (
                                    UserDeletionBlockedReason.HAS_ACTIVE_ORGANIZATIONS
                                    in check_result.blocked_reasons
                                ):
                                    with tag.li():
                                        text(
                                            "User has active organizations that must be deleted first"
                                        )
                                    with tag.ul(classes="list-disc pl-4 mt-1"):
                                        for org in check_result.blocking_organizations:
                                            with tag.li():
                                                text(
                                                    f"{org.name or org.slug or org.id} ({org.id})"
                                                )

            with tag.div(classes="modal-action"):
                with tag.form(method="dialog"):
                    with button(ghost=True):
                        text("Cancel")
                # Only show confirm button if no blocking reasons
                if not has_blocking_reasons:
                    with button(
                        type="button",
                        variant="error",
                        hx_post=str(request.url),
                        hx_target="#modal",
                        hx_vals='{"confirm": "true"}',
                    ):
                        text("Delete User")
