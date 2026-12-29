from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_EventTypeRead = BusinessAuthenticator(
    required_scopes={
        Scope.events_read,
        Scope.events_write,
    },
    allowed_subjects={Platform, User, Organization},
)
EventTypeRead = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_EventTypeRead)
]

_EventTypeWrite = BusinessAuthenticator(
    required_scopes={Scope.events_write},
    allowed_subjects={Platform, User, Organization},
)
EventTypeWrite = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_EventTypeWrite)
]
