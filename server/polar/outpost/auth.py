from typing import Annotated

from fastapi import Depends

from polar.auth.exceptions import RequestedOrganizationNotAccessible
from polar.auth.models import AuthSubject, Organization, Platform, is_platform
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.authz.service import get_accessible_organization
from polar.benefit.auth import BenefitGrantsRead
from polar.customer_meter.auth import CustomerMeterRead
from polar.exceptions import NotPermitted
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession, get_db_session

_OutpostWrite = Annotated[
    AuthSubject[Platform | Organization],
    Depends(
        BusinessAuthenticator(
            required_scopes={Scope.events_write},
            allowed_subjects={Platform, Organization},
        )
    ),
]


async def _get_outpost_organization(
    auth_subject: _OutpostWrite,
    # Outpost holds the customers' meter usage and benefit grants: the token must be
    # allowed to read them through the API too.
    _meters: CustomerMeterRead,
    _grants: BenefitGrantsRead,
    session: AsyncSession = Depends(get_db_session),
) -> Organization:
    if is_platform(auth_subject):
        organization_id = auth_subject.scoped_organization_id
        if organization_id is None:
            raise NotPermitted("Outpost requires a single organization.")
        organization = await get_accessible_organization(
            session, auth_subject, organization_id
        )
        if organization is None:
            raise RequestedOrganizationNotAccessible()
    else:
        assert isinstance(auth_subject.subject, Organization)
        organization = auth_subject.subject
    if auth_subject.sandbox_ids is None:
        return organization
    sandbox = await OrganizationRepository.from_session(session).get_sandbox(
        organization.id
    )
    if sandbox is None or sandbox.id != auth_subject.operational_id(organization.id):
        raise RequestedOrganizationNotAccessible()
    return sandbox


OutpostWriteOrganization = Annotated[Organization, Depends(_get_outpost_organization)]
