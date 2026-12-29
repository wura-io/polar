from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.models import Platform
from polar.models.organization import Organization

_PaymentRead = BusinessAuthenticator(
    required_scopes={
        Scope.payments_read,
    },
    allowed_subjects={Platform, User, Organization},
)
PaymentRead = Annotated[
    AuthSubject[Platform | User | Organization], Depends(_PaymentRead)
]
