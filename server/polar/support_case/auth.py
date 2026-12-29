from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator

_SupportCasesRead = BusinessAuthenticator(
    required_scopes={Scope.organizations_read, Scope.organizations_write},
    allowed_subjects={Platform, User, Organization},
)
SupportCasesRead = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_SupportCasesRead)
]

_SupportCasesWrite = BusinessAuthenticator(
    required_scopes={Scope.organizations_write},
    allowed_subjects={User},
)
SupportCasesWrite = Annotated[AuthSubject[User], Depends(_SupportCasesWrite)]
