from typing import Annotated

from fastapi.params import Depends

from polar.auth.models import Agent, AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator

_FileRead = BusinessAuthenticator(
    required_scopes={
        Scope.files_write,
        Scope.files_read,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
FileRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_FileRead)
]

_FileWrite = BusinessAuthenticator(
    required_scopes={
        Scope.files_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
FileWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_FileWrite)
]
