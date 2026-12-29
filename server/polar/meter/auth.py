from typing import Annotated

from fastapi import Depends

from polar.auth.models import Agent, AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_MeterRead = BusinessAuthenticator(
    required_scopes={
        Scope.meters_read,
        Scope.meters_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
MeterRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_MeterRead)
]

_MeterWrite = BusinessAuthenticator(
    required_scopes={
        Scope.meters_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
MeterWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_MeterWrite)
]
