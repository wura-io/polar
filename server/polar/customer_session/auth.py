from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_CustomerSessionWrite = BusinessAuthenticator(
    required_scopes={
        Scope.customer_sessions_write,
    },
    allowed_subjects={Platform, User, Organization},
)
CustomerSessionWrite = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_CustomerSessionWrite)
]
