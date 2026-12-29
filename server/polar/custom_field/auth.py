from typing import Annotated

from fastapi import Depends

from polar.auth.models import Agent, AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_CustomFieldRead = BusinessAuthenticator(
    required_scopes={
        Scope.custom_fields_read,
        Scope.custom_fields_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
CustomFieldRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CustomFieldRead)
]

_CustomFieldWrite = BusinessAuthenticator(
    required_scopes={
        Scope.custom_fields_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
CustomFieldWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CustomFieldWrite)
]
