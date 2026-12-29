from typing import Annotated

from fastapi import Depends

from polar.auth.models import (
    Agent,
    AuthSubject,
    User,
    is_platform,
    is_single_organization_credential,
)
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.exceptions import NotPermitted
from polar.models import Platform
from polar.models.organization import Organization

# Not for unclaimed agents: events embed the customer they belong to.
_EventRead = BusinessAuthenticator(
    required_scopes={
        Scope.events_read,
        Scope.events_write,
    },
    allowed_subjects={Platform, User, Organization},
)
EventRead = Annotated[AuthSubject[Platform | User | Organization], Depends(_EventRead)]

_EventNamesRead = BusinessAuthenticator(
    required_scopes={
        Scope.events_read,
        Scope.events_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
EventNamesRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_EventNamesRead)
]

_EventWrite = BusinessAuthenticator(
    required_scopes={
        Scope.events_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
EventWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_EventWrite)
]


async def _event_write_single_organization(
    auth_subject: EventWrite,
) -> AuthSubject[Platform | User | Organization | Agent]:
    if is_platform(auth_subject):
        if auth_subject.scoped_organization_id is None:
            raise NotPermitted("Ingesting events requires a single organization.")
    elif not is_single_organization_credential(auth_subject):
        raise NotPermitted(
            "Ingesting events requires an organization access token, "
            "or an OAuth token scoped to a single organization."
        )
    return auth_subject


EventWriteSingleOrganization = Annotated[
    AuthSubject[Platform | User | Organization | Agent],
    Depends(_event_write_single_organization),
]
