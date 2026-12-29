from typing import Annotated

from fastapi import Depends

from polar.auth.models import Agent, AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_DiscountRead = BusinessAuthenticator(
    required_scopes={
        Scope.discounts_read,
        Scope.discounts_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
DiscountRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_DiscountRead)
]

_DiscountWrite = BusinessAuthenticator(
    required_scopes={
        Scope.discounts_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
DiscountWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_DiscountWrite)
]
