from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_CustomerRead = BusinessAuthenticator(
    required_scopes={
        Scope.customers_read,
        Scope.customers_write,
    },
    allowed_subjects={Platform, User, Organization},
)
CustomerRead = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_CustomerRead)
]

_CustomerWrite = BusinessAuthenticator(
    required_scopes={
        Scope.customers_write,
    },
    allowed_subjects={Platform, User, Organization},
)
CustomerWrite = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_CustomerWrite)
]
