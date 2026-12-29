from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_CustomerMeterRead = BusinessAuthenticator(
    required_scopes={
        Scope.customer_meters_read,
    },
    allowed_subjects={Platform, User, Organization},
)

_CustomerMeterWrite = BusinessAuthenticator(
    required_scopes={
        Scope.customers_write,
    },
    allowed_subjects={Platform, User, Organization},
)

CustomerMeterRead = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_CustomerMeterRead)
]

CustomerMeterWrite = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_CustomerMeterWrite)
]
