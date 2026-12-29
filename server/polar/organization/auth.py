from typing import Annotated

from fastapi import Depends

from polar.auth.dependencies import Authenticator
from polar.auth.models import Agent, AuthSubject, Organization, Platform, User
from polar.auth.scope import Scope
from polar.authz.dependencies import AuthzContext, OrgPolicyGuard
from polar.authz.policies import organization as org_policy

OrganizationsRead = Annotated[
    AuthSubject[Platform | User | Organization | Agent],
    Depends(
        Authenticator(
            required_scopes={
                Scope.organizations_read,
                Scope.organizations_write,
            },
            allowed_subjects={Platform, User, Organization, Agent},
        )
    ),
]

OrganizationsCreate = Annotated[
    AuthSubject[User | Agent],
    Depends(
        Authenticator(
            required_scopes={
                Scope.organizations_write,
            },
            allowed_subjects={User, Agent},
        )
    ),
]

PlatformOrganizationsCreate = Annotated[
    AuthSubject[Platform | User | Agent],
    Depends(
        Authenticator(
            required_scopes={
                Scope.organizations_write,
            },
            allowed_subjects={Platform, User, Agent},
        )
    ),
]

OrganizationsBusinessAccess = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(
        OrgPolicyGuard(
            allowed_subjects={Platform, User, Organization, Agent},
            business_environment=True,
        )
    ),
]

OrganizationsBusinessManage = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(
        OrgPolicyGuard(
            org_policy.can_manage,
            allowed_subjects={Platform, User, Organization, Agent},
            required_scopes={Scope.organizations_write},
            business_environment=True,
        )
    ),
]

OrganizationsAccess = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(OrgPolicyGuard(allowed_subjects={Platform, User, Organization, Agent})),
]

OrganizationsManage = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(
        OrgPolicyGuard(
            org_policy.can_manage,
            allowed_subjects={Platform, User, Organization, Agent},
            required_scopes={Scope.organizations_write},
        )
    ),
]

OrganizationsAccessExternal = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(
        OrgPolicyGuard(
            by_external_id=True,
            allowed_subjects={Platform, User, Organization, Agent},
            business_environment=True,
        )
    ),
]

OrganizationsManageExternal = Annotated[
    AuthzContext[Platform | User | Organization | Agent],
    Depends(
        OrgPolicyGuard(
            org_policy.can_manage,
            by_external_id=True,
            business_environment=True,
            allowed_subjects={Platform, User, Organization, Agent},
            required_scopes={Scope.organizations_write},
        )
    ),
]
