from typing import Annotated

from fastapi import Depends

from polar.auth.models import Agent, AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import BusinessAuthenticator

_CatalogRead = BusinessAuthenticator(
    required_scopes={Scope.catalogs_read, Scope.catalogs_write},
    allowed_subjects={Platform, User, Organization, Agent},
)
CatalogRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CatalogRead)
]

_CatalogWrite = BusinessAuthenticator(
    required_scopes={Scope.products_write},
    allowed_subjects={Platform, User, Organization, Agent},
)
CatalogWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CatalogWrite)
]

_CatalogMigrationWrite = BusinessAuthenticator(
    required_scopes={Scope.subscriptions_write},
    allowed_subjects={Platform, User, Organization, Agent},
)
CatalogMigrationWrite = Annotated[
    AuthSubject[Platform | User | Organization | Agent], Depends(_CatalogMigrationWrite)
]
