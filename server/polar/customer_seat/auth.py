from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator

_SeatRead = BusinessAuthenticator(
    required_scopes={
        Scope.customer_seats_read,
    },
    allowed_subjects={Platform, User, Organization},
)
SeatRead = Annotated[AuthSubject[Platform | User | Organization], Depends(_SeatRead)]

_SeatWrite = BusinessAuthenticator(
    required_scopes={
        Scope.customer_seats_write,
    },
    allowed_subjects={Platform, User, Organization},
)
SeatWrite = Annotated[AuthSubject[Platform | User | Organization], Depends(_SeatWrite)]
