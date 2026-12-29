from typing import Annotated

from fastapi import Depends, Path, Request

from polar.auth.dependencies import Authenticator
from polar.auth.environment import get_requested_environment
from polar.auth.exceptions import SandboxUnavailable
from polar.auth.models import ENVIRONMENT_HEADER, Agent, Anonymous, AuthSubject, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator
from polar.exceptions import ResourceNotFound
from polar.models import Platform
from polar.models.organization import Organization
from polar.postgres import AsyncReadSession, get_db_read_session

from .repository import CheckoutRepository


async def checkout_client_secret(
    request: Request,
    client_secret: Annotated[
        str, Path(description="The checkout session client secret.")
    ],
    session: AsyncReadSession = Depends(get_db_read_session),
) -> str:
    if ENVIRONMENT_HEADER in request.headers:
        sandbox = await CheckoutRepository.from_session(
            session
        ).is_sandbox_by_client_secret(client_secret)
        if sandbox is None:
            raise ResourceNotFound()
        if sandbox != (get_requested_environment(request) == "sandbox"):
            raise SandboxUnavailable()
    return client_secret


setattr(checkout_client_secret, "resolves_business_environment", True)

_CheckoutRead = BusinessAuthenticator(
    required_scopes={
        Scope.checkouts_read,
        Scope.checkouts_write,
    },
    allowed_subjects={Platform, User, Organization, Agent},
)
CheckoutRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CheckoutRead)
]

_CheckoutWrite = BusinessAuthenticator(
    required_scopes={Scope.checkouts_write},
    allowed_subjects={Platform, User, Organization, Agent},
)
CheckoutWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CheckoutWrite)
]

_CheckoutWeb = Authenticator(
    required_scopes=set(),
    allowed_subjects={User, Anonymous},
)
CheckoutWeb = Annotated[AuthSubject[User | Anonymous], Depends(_CheckoutWeb)]
