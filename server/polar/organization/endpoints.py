from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, Query, status

from polar.auth.permission import ROLE_PERMISSIONS
from polar.authz.dependencies import (
    AuthorizeBusinessOrgAccess,
    AuthorizeMembersManage,
    AuthorizeMembersRead,
    AuthorizeMembersSetRole,
    AuthorizeOrgAccess,
    AuthorizeOrgAccessUser,
    AuthorizeOrgManage,
    AuthorizeOrgManageRead,
    AuthorizeOrgManageUser,
    AuthorizeOrgManageUserRead,
)
from polar.authz.service import AmbiguousExternalOrganizationID
from polar.config import settings
from polar.exceptions import (
    NotPermitted,
    ResourceNotFound,
)
from polar.kit.http import check_url_reachable
from polar.kit.pagination import ListResource, Pagination, PaginationParamsQuery
from polar.kit.versioning import version
from polar.models import (
    Organization,
    OrganizationInvitation,
    UserOrganization,
    UserSession,
)
from polar.models.user_organization import OrganizationRole
from polar.openapi import APITag
from polar.organization_domain.service import (
    organization_domain as organization_domain_service,
)
from polar.organization_invitation.schemas import (
    OrganizationInvitation as OrganizationInvitationSchema,
)
from polar.organization_invitation.service import AlreadyMember
from polar.organization_invitation.service import (
    organization_invitation as organization_invitation_service,
)
from polar.postgres import (
    AsyncReadSession,
    AsyncSession,
    get_db_read_session,
    get_db_session,
)
from polar.routing import APIRouter
from polar.sso.repository import OrganizationSSOConnectionRepository
from polar.sso.service import SSORequiresVerifiedDomain
from polar.user_organization.schemas import (
    OrganizationMember,
    OrganizationMemberInvite,
    OrganizationMemberRoleUpdate,
)
from polar.user_organization.service import (
    CannotRemoveOrganizationOwner,
    ConcurrentRoleModification,
    InvalidOwnerRoleAssignment,
    OwnerRoleCannotBeRemoved,
    UserNotMemberOfOrganization,
)
from polar.user_organization.service import (
    user_organization as user_organization_service,
)
from polar.version import V2027_01

from . import auth, legacy_schemas, sorting
from .embed_hosts import is_shared_host, parse_host_pattern
from .schemas import Organization as OrganizationSchema
from .schemas import (
    OrganizationCreate,
    OrganizationDeletionResponse,
    OrganizationEmbedHosts,
    OrganizationEmbedHostsAdd,
    OrganizationEmbedStatus,
    OrganizationID,
    OrganizationListParams,
    OrganizationPaymentStatus,
    OrganizationRoleDefinition,
    OrganizationSlugAvailability,
    OrganizationSlugCheck,
    OrganizationSlugState,
    OrganizationSlugUpdate,
    OrganizationUpdate,
    OrganizationValidateWebsiteRequest,
    OrganizationValidateWebsiteResponse,
)
from .service import (
    CannotCreateOrganizationError,
    DisputeAutoAcceptNotEnabled,
    SlugChangeLimitReached,
    SSOEnforcementRequiresConnection,
)
from .service import organization as organization_service

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.get(
    "/{id}/environment",
    response_model=Literal["production", "sandbox"],
    tags=[APITag.private],
)
async def get_environment(
    authz: AuthorizeBusinessOrgAccess,
) -> Literal["production", "sandbox"]:
    return "sandbox" if authz.organization.sandbox_of_id is not None else "production"


OrganizationNotFound = {
    "description": "Organization not found.",
    "model": ResourceNotFound.schema(),
}


@router.get(
    "/",
    summary="List Organizations",
    response_model=ListResource[OrganizationSchema],
    tags=[APITag.public, APITag.mcp, APITag.cli],
    operation_id="organizations:list",
)
async def list_organizations(
    filters: Annotated[OrganizationListParams, Query()],
    auth_subject: auth.OrganizationsRead,
    pagination: PaginationParamsQuery,
    sorting: sorting.ListSorting,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> ListResource[OrganizationSchema]:
    """List organizations."""
    results, count = await organization_service.list(
        session,
        auth_subject,
        slug=filters.slug,
        external_id=filters.external_id,
        pagination=pagination,
        sorting=sorting,
    )

    return ListResource.from_paginated_results(
        [OrganizationSchema.model_validate(result) for result in results],
        count,
        pagination,
    )


@router.get(
    "/{id}",
    summary="Get Organization",
    response_model=OrganizationSchema,
    responses={404: OrganizationNotFound},
    tags=[APITag.public, APITag.mcp, APITag.cli],
)
async def get(
    authz: auth.OrganizationsBusinessAccess,
) -> Organization:
    """Get an organization by ID."""
    return authz.organization


@router.get(
    "/external/{external_id}",
    summary="Get Organization by External ID",
    response_model=OrganizationSchema,
    responses={
        404: OrganizationNotFound,
        409: {
            "description": "Several accessible organizations share this external ID.",
            "model": AmbiguousExternalOrganizationID.schema(),
        },
    },
    tags=[APITag.public],
)
@version(starting_from=V2027_01)
async def get_external(authz: auth.OrganizationsAccessExternal) -> Organization:
    """Get an organization by external ID."""
    return authz.organization


OrganizationUpdateResponses: dict[int | str, dict[str, Any]] = {
    200: {"description": "Organization updated."},
    403: {
        "description": (
            "You don't have the permission to update this organization, or "
            "dispute auto-accept isn't enabled for it."
        ),
        "model": NotPermitted.schema() | DisputeAutoAcceptNotEnabled.schema(),
    },
    404: OrganizationNotFound,
    409: {
        "description": (
            "Cannot enforce SSO without an enabled connection and a verified domain."
        ),
        "model": SSOEnforcementRequiresConnection.schema()
        | SSORequiresVerifiedDomain.schema(),
    },
}


@router.patch(
    "/external/{external_id}",
    summary="Update Organization by External ID",
    response_model=OrganizationSchema,
    responses={
        **OrganizationUpdateResponses,
        409: {
            "description": (
                "Several accessible organizations share this external ID, or "
                "SSO cannot be enforced without an enabled connection and a verified domain."
            ),
            "model": OrganizationUpdateResponses[409]["model"]
            | AmbiguousExternalOrganizationID.schema(),
        },
    },
    tags=[APITag.public],
)
@version(starting_from=V2027_01)
async def update_external(
    authz: auth.OrganizationsManageExternal,
    organization_update: OrganizationUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Update an organization by external ID."""
    return await _update(authz, organization_update, session)


@router.get(
    "/{id}/slug",
    summary="Get Organization Slug State",
    response_model=OrganizationSlugState,
    responses={404: OrganizationNotFound},
    tags=[APITag.private],
)
async def get_slug_state(
    authz: AuthorizeOrgManageUserRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> OrganizationSlugState:
    """Get an organization's slug, its previous slugs and whether it can change it."""
    return await organization_service.get_slug_state(session, authz.organization)


@router.patch(
    "/{id}/slug",
    summary="Update Organization Slug",
    response_model=OrganizationSchema,
    responses={
        403: {
            "description": "The organization changed its slug in the last 180 days.",
            "model": SlugChangeLimitReached.schema(),
        },
        404: OrganizationNotFound,
    },
    tags=[APITag.private],
)
async def update_slug(
    authz: AuthorizeOrgManageUser,
    body: OrganizationSlugUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Change an organization's slug."""
    return await organization_service.update_slug(
        session, authz.organization, body.slug, user=authz.auth_subject.subject
    )


@router.get(
    "/{id}/embed-status",
    summary="Get Organization Embed Status",
    response_model=OrganizationEmbedStatus,
    responses={404: OrganizationNotFound},
    tags=[APITag.private],
)
async def get_embed_status(
    authz: AuthorizeOrgManageRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> OrganizationEmbedStatus:
    """Whether this organization needs to configure its embed hosts."""
    organization = authz.organization
    registered = set(
        await organization_domain_service.get_payment_method_domains(
            session, organization
        )
    )
    vouched_for = set(
        await organization_domain_service.get_payment_method_domains(
            session, organization, approved_only=False
        )
    )

    def entries(domains: set[str]) -> list[str]:
        return [
            entry
            for entry in organization.embed_hosts
            if (pattern := parse_host_pattern(entry)) is not None
            and not pattern.wildcard
            and pattern.scheme is None
            and pattern.host in domains
        ]

    return OrganizationEmbedStatus(
        embed_hosts=organization.embed_hosts,
        shared_hosts=[
            entry for entry in organization.embed_hosts if is_shared_host(entry)
        ],
        wallet_hosts=entries(registered),
        pending_wallet_hosts=entries(vouched_for - registered),
    )


@router.get(
    "/{id}/embed-hosts",
    summary="List Organization Embed Hosts",
    response_model=OrganizationEmbedHosts,
    responses={404: OrganizationNotFound},
    tags=[APITag.public, APITag.mcp, APITag.cli],
)
@version(starting_from=V2027_01)
async def list_embed_hosts(
    authz: auth.OrganizationsAccess,
) -> OrganizationEmbedHosts:
    """List the hosts allowed to embed an organization's checkout."""
    return OrganizationEmbedHosts(hosts=authz.organization.embed_hosts)


@router.post(
    "/{id}/embed-hosts",
    summary="Add Organization Embed Hosts",
    response_model=OrganizationEmbedHosts,
    responses={404: OrganizationNotFound},
    tags=[APITag.public, APITag.mcp, APITag.cli],
)
@version(starting_from=V2027_01)
async def add_embed_hosts(
    authz: auth.OrganizationsManage,
    embed_hosts_add: OrganizationEmbedHostsAdd,
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationEmbedHosts:
    """
    Allow hosts to embed an organization's checkout.

    Hosts already on the list are left as they are.
    """
    organization = await organization_service.add_embed_hosts(
        session, authz.organization, embed_hosts_add.hosts
    )
    return OrganizationEmbedHosts(hosts=organization.embed_hosts)


@router.delete(
    "/{id}/embed-hosts",
    summary="Remove Organization Embed Host",
    response_model=OrganizationEmbedHosts,
    responses={404: OrganizationNotFound},
    tags=[APITag.public, APITag.mcp, APITag.cli],
)
@version(starting_from=V2027_01)
async def remove_embed_host(
    authz: auth.OrganizationsManage,
    host: Annotated[
        str, Query(description="The host to remove, as written on the list.")
    ],
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationEmbedHosts:
    """
    Stop a host from embedding an organization's checkout.

    Embeds on that host stop working at once.
    """
    organization = await organization_service.remove_embed_host(
        session, authz.organization, host
    )
    return OrganizationEmbedHosts(hosts=organization.embed_hosts)


@router.post(
    "/",
    response_model=OrganizationSchema,
    status_code=201,
    summary="Create Organization",
    responses={
        201: {"description": "Organization created."},
        403: {"model": CannotCreateOrganizationError.schema()},
    },
    tags=[APITag.public],
)
async def create(
    organization_create: legacy_schemas.OrganizationCreate,
    auth_subject: auth.OrganizationsCreate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Create an organization."""
    return await organization_service.create(session, organization_create, auth_subject)


@router.post(
    "/",
    name="create",
    response_model=OrganizationSchema,
    status_code=201,
    summary="Create Organization",
    responses={
        201: {"description": "Organization created."},
        403: {"model": CannotCreateOrganizationError.schema()},
    },
    tags=[APITag.public],
)
@version(starting_from=V2027_01)
async def create_v2027_01(
    organization_create: OrganizationCreate,
    auth_subject: auth.PlatformOrganizationsCreate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Create an organization."""
    return await organization_service.create(session, organization_create, auth_subject)


@router.post(
    "/check-slug",
    response_model=OrganizationSlugAvailability,
    summary="Check Organization Slug Availability",
    tags=[APITag.private],
)
async def check_slug(
    body: OrganizationSlugCheck,
    auth_subject: auth.OrganizationsCreate,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> OrganizationSlugAvailability:
    """Check whether a slug is valid and available for a new organization."""
    return await organization_service.check_slug_availability(
        session, body.slug, body.name
    )


@router.patch(
    "/{id}",
    response_model=OrganizationSchema,
    summary="Update Organization",
    responses={
        200: {"description": "Organization updated."},
        403: {
            "description": (
                "You don't have the permission to update this organization, or "
                "dispute auto-accept isn't enabled for it."
            ),
            "model": NotPermitted.schema() | DisputeAutoAcceptNotEnabled.schema(),
        },
        404: OrganizationNotFound,
        409: {
            "description": "Cannot enforce SSO without an enabled connection.",
            "model": SSOEnforcementRequiresConnection.schema(),
        },
    },
    tags=[APITag.public],
)
async def update(
    authz: auth.OrganizationsManage,
    organization_update: legacy_schemas.OrganizationUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Update an organization."""
    return await _update(authz, organization_update, session)


@router.patch(
    "/{id}",
    name="update",
    response_model=OrganizationSchema,
    summary="Update Organization",
    responses=OrganizationUpdateResponses,
    tags=[APITag.public],
)
@version(starting_from=V2027_01)
async def update_v2027_01(
    authz: auth.OrganizationsBusinessManage,
    organization_update: OrganizationUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Update an organization."""
    return await _update(authz, organization_update, session)


async def _update(
    authz: auth.OrganizationsManage,
    organization_update: OrganizationUpdate,
    session: AsyncSession,
) -> Organization:
    """Update an organization."""
    if organization_update.sso_enforced is True:
        # Only allow enforcing SSO from a dashboard session already authenticated
        # through this organization's SSO — proof it works — and only while an
        # enabled connection exists, so an admin can't lock everyone out.
        # Check the persisted scope: the request's scope can come from a header.
        if not isinstance(authz.auth_subject.session, UserSession) or not any(
            scope.organization_id == authz.organization.id
            for scope in authz.auth_subject.session.organization_scopes
        ):
            raise NotPermitted(
                "You must be signed in through SSO for this organization to enforce it."
            )
        connection_repository = OrganizationSSOConnectionRepository.from_session(
            session
        )
        if not await connection_repository.get_enabled_by_organization(
            authz.organization.id
        ):
            raise SSOEnforcementRequiresConnection()
        if not await organization_domain_service.has_verified(
            session, authz.organization
        ):
            raise SSORequiresVerifiedDomain()
    return await organization_service.update(
        session, authz.organization, organization_update
    )


@router.post(
    "/{id}/enable-preview-access",
    response_model=OrganizationSchema,
    summary="Enable Preview Access",
    responses={
        200: {"description": "Preview access enabled."},
        403: {
            "description": (
                "Preview access can only be enabled on the Sandbox environment."
            ),
            "model": NotPermitted.schema(),
        },
        404: OrganizationNotFound,
    },
    tags=[APITag.private],
)
async def enable_preview_access(
    authz: AuthorizeOrgManage,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    """Enable preview access to in-preview features for an organization.

    On the Sandbox environment, organizations can opt into the features that
    are otherwise only available to paid plans in production.
    """
    if not settings.is_sandbox():
        raise NotPermitted(
            "Preview access can only be enabled on the Sandbox environment."
        )
    return await organization_service.enable_preview_access(session, authz.organization)


@router.delete(
    "/{id}",
    response_model=OrganizationDeletionResponse,
    summary="Delete Organization",
    responses={
        200: {"description": "Organization deleted or deletion request submitted."},
        403: {
            "description": "You don't have the permission to delete this organization.",
            "model": NotPermitted.schema(),
        },
        404: OrganizationNotFound,
    },
    tags=[APITag.private],
)
async def delete(
    authz: AuthorizeOrgManageUser,
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationDeletionResponse:
    """Request deletion of an organization.

    Organizations with paid orders or active paid subscriptions require support.
    """
    result = await organization_service.request_deletion(
        session, authz.auth_subject, authz.organization
    )

    return OrganizationDeletionResponse(
        deleted=result.can_delete_immediately,
        requires_support=not result.can_delete_immediately,
        blocked_reasons=result.blocked_reasons,
    )


@router.get(
    "/{id}/payment-status",
    response_model=OrganizationPaymentStatus,
    tags=[APITag.private],
    summary="Get Organization Payment Status",
    responses={404: OrganizationNotFound},
)
async def get_payment_status(
    id: OrganizationID,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> OrganizationPaymentStatus:
    organization = await organization_service.get_anonymous(session, id)
    if organization is None:
        raise ResourceNotFound()

    payment_status = await organization_service.get_payment_status(
        session, organization
    )

    return OrganizationPaymentStatus(
        payment_ready=payment_status.payment_ready,
        organization_status=payment_status.organization_status,
    )


@router.get(
    "/{id}/members",
    response_model=ListResource[OrganizationMember],
    tags=[APITag.private],
)
async def members(
    authz: AuthorizeMembersRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> ListResource[OrganizationMember]:
    """List members in an organization."""
    organization = authz.organization
    members = await user_organization_service.list_by_org(session, organization.id)

    return ListResource(
        items=[OrganizationMember.model_validate(m) for m in members],
        pagination=Pagination(total_count=len(members), max_page=1),
    )


@router.get(
    "/{id}/roles",
    response_model=list[OrganizationRoleDefinition],
    responses={404: OrganizationNotFound},
    tags=[APITag.private],
)
async def roles(authz: AuthorizeOrgAccess) -> list[OrganizationRoleDefinition]:
    """List the roles available in an organization, with the permissions
    each role grants.

    The set is currently static (identical across organizations); the
    per-organization route shape leaves room for org-level role
    customization in the future.
    """
    return [
        OrganizationRoleDefinition(id=role, permissions=sorted(permissions))
        for role, permissions in ROLE_PERMISSIONS.items()
    ]


@router.post(
    "/{id}/members/invite",
    response_model=OrganizationInvitationSchema,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": AlreadyMember.schema()}},
    tags=[APITag.private],
)
async def invite_member(
    authz: AuthorizeMembersManage,
    invite_body: OrganizationMemberInvite,
    session: AsyncSession = Depends(get_db_session),
) -> OrganizationInvitation:
    """Invite a user to join an organization."""
    return await organization_invitation_service.invite(
        session,
        authz.organization,
        invite_body.email,
        invite_body.role,
        authz.auth_subject.subject,
    )


@router.delete(
    "/{id}/members/leave",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=[APITag.private],
    responses={
        204: {"description": "Successfully left the organization."},
        403: {
            "description": "Cannot leave organization (admin or only member).",
            "model": NotPermitted.schema(),
        },
        404: OrganizationNotFound,
    },
)
async def leave_organization(
    authz: AuthorizeOrgAccessUser,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Leave an organization.

    The organization owner cannot leave; ownership must be transferred first.
    """
    organization = authz.organization
    user = authz.auth_subject.subject

    user_org = await user_organization_service.get_by_user_and_org(
        session, user.id, organization.id
    )
    if user_org is None:
        raise ResourceNotFound()

    if user_org.role == OrganizationRole.owner:
        raise NotPermitted(
            "The organization owner cannot leave; transfer ownership first."
        )

    # Check if user is the only member
    member_count = await user_organization_service.get_member_count(
        session, organization.id
    )
    if member_count <= 1:
        raise NotPermitted("Cannot leave organization as the only member.")

    await user_organization_service.remove_member(
        session,
        user_id=user.id,
        organization_id=organization.id,
    )


@router.delete(
    "/{id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=[APITag.private],
    responses={
        204: {"description": "Member successfully removed."},
        403: {
            "description": "Not authorized to remove members.",
            "model": NotPermitted.schema(),
        },
        404: OrganizationNotFound,
    },
)
async def remove_member(
    authz: AuthorizeMembersManage,
    user_id: str,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Remove a member from an organization.

    Requires `members:manage` permission. Owners cannot be removed.
    """
    try:
        target_user_id = UUID(user_id)
    except ValueError:
        raise ResourceNotFound()

    try:
        await user_organization_service.remove_member_safe(
            session,
            user_id=target_user_id,
            organization_id=authz.organization.id,
        )
    except UserNotMemberOfOrganization:
        raise ResourceNotFound()
    except CannotRemoveOrganizationOwner:
        raise NotPermitted("Cannot remove the organization owner.")


@router.patch(
    "/{id}/members/{user_id}",
    response_model=OrganizationMember,
    summary="Set Member Role",
    tags=[APITag.private],
    responses={
        200: {"description": "Role updated."},
        403: {
            "description": "Not authorized to change member roles, or the role "
            "transition is not allowed.",
            "model": NotPermitted.schema(),
        },
        404: OrganizationNotFound,
        409: {"model": ConcurrentRoleModification.schema()},
    },
)
async def set_member_role(
    authz: AuthorizeMembersSetRole,
    user_id: UUID,
    body: OrganizationMemberRoleUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> UserOrganization:
    """Change a member's role on an organization.

    `admin`, `finance`, and `member` are accepted; ownership transfers go
    through a separate flow (today the backoffice `change_owner` endpoint,
    which calls `user_organization_service.transfer_ownership`).
    """
    try:
        return await user_organization_service.set_role(
            session,
            user_id=user_id,
            organization_id=authz.organization.id,
            role=body.role,
        )
    except UserNotMemberOfOrganization:
        raise ResourceNotFound()
    except OwnerRoleCannotBeRemoved:
        raise NotPermitted(
            "The organization owner cannot be moved to another role; "
            "transfer ownership first."
        )
    except InvalidOwnerRoleAssignment:
        # Should be unreachable given the schema rejects `owner`, but kept
        # as defence-in-depth in case the schema constraint is ever relaxed.
        raise NotPermitted("Cannot assign the owner role via this endpoint.")


@router.post(
    "/{id}/validate-website",
    response_model=OrganizationValidateWebsiteResponse,
    summary="Validate Website URL",
    responses={
        200: {"description": "Website validation result."},
        404: OrganizationNotFound,
    },
    tags=[APITag.private],
)
async def validate_website(
    authz: AuthorizeOrgManage,
    body: OrganizationValidateWebsiteRequest,
) -> OrganizationValidateWebsiteResponse:
    """Validate that a website URL is reachable and not targeting a private network."""
    result = await check_url_reachable(body.url)
    return OrganizationValidateWebsiteResponse(
        reachable=result.reachable,
        status=result.status,
        error=result.error,
    )
