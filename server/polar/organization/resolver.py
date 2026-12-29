from collections.abc import Collection
from typing import Protocol
from uuid import UUID

from pydantic import UUID4

from polar.auth.exceptions import SandboxUnavailable
from polar.auth.models import AuthSubject, is_agent, is_organization
from polar.authz.service import get_accessible_org_ids
from polar.exceptions import PolarRequestValidationError
from polar.models import Agent, Organization, Platform, User
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncReadSession


class _OrganizationIDModelNone(Protocol):
    organization_id: UUID4 | None


class _OrganizationIDModel(Protocol):
    organization_id: UUID4


OrganizationIDModel = _OrganizationIDModelNone | _OrganizationIDModel


async def get_payload_organization(
    session: AsyncReadSession,
    auth_subject: AuthSubject[Platform | User | Organization | Agent],
    model: OrganizationIDModel,
) -> Organization:
    principal_id = model.organization_id
    if is_organization(auth_subject):
        if model.organization_id is not None:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "organization_token",
                        "msg": (
                            "Setting organization_id is disallowed "
                            "when using an organization token."
                        ),
                        "loc": (
                            "body",
                            "organization_id",
                        ),
                        "input": model.organization_id,
                    }
                ]
            )
        if auth_subject.sandbox_ids is None:
            return auth_subject.subject
        principal_id = auth_subject.subject.id

    accessible: Collection[UUID]
    if auth_subject.sandbox_ids is not None:
        accessible = auth_subject.sandbox_ids.keys()
    else:
        accessible = await get_accessible_org_ids(session, auth_subject)

    if (
        principal_id is None
        and (is_agent(auth_subject) or auth_subject.scoped_organization_id is not None)
        and len(accessible) == 1
    ):
        principal_id = next(iter(accessible))
    if principal_id is None:
        raise PolarRequestValidationError(
            [
                {
                    "type": "missing",
                    "msg": "organization_id is required.",
                    "loc": (
                        "body",
                        "organization_id",
                    ),
                    "input": None,
                }
            ]
        )

    repository = OrganizationRepository.from_session(session)
    organization = None
    if principal_id in accessible:
        if auth_subject.sandbox_ids is None:
            organization = await repository.get_by_id(principal_id)
        else:
            organization = await repository.get_sandbox(principal_id)
            if (
                organization is None
                or organization.id != auth_subject.sandbox_ids[principal_id]
            ):
                raise SandboxUnavailable()

    if organization is None:
        raise PolarRequestValidationError(
            [
                {
                    "loc": (
                        "body",
                        "organization_id",
                    ),
                    "msg": "Organization not found.",
                    "type": "value_error",
                    "input": model.organization_id,
                }
            ]
        )

    return organization
