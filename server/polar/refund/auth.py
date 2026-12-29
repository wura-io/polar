from typing import Annotated

from fastapi import Depends

from polar.auth.models import AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator

RefundsRead = Annotated[
    AuthSubject[Platform | User | Organization],
    Depends(
        BusinessAuthenticator(
            required_scopes={
                Scope.refunds_read,
                Scope.refunds_write,
            },
            allowed_subjects={Platform, User, Organization},
        )
    ),
]

RefundsWrite = Annotated[
    AuthSubject[Platform | User | Organization],
    Depends(
        BusinessAuthenticator(
            required_scopes={
                Scope.refunds_write,
            },
            allowed_subjects={Platform, User, Organization},
        )
    ),
]
