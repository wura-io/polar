import uuid
from typing import Annotated

import structlog

from polar.email.schemas import (
    OrganizationOffboardedEmail,
    OrganizationOffboardedProps,
)
from polar.email.sender import enqueue_email_template
from polar.exceptions import PolarTaskError
from polar.integrations.plain.service import plain as plain_service
from polar.observability.task_logging import LoggableField
from polar.user.repository import UserRepository
from polar.user_organization.service import (
    user_organization as user_organization_service,
)
from polar.worker import (
    CronTrigger,
    SQLAlchemyMiddleware,
    TaskPriority,
    actor,
)

from .repository import OrganizationRepository
from .service import organization as organization_service

log = structlog.get_logger()


class OrganizationTaskError(PolarTaskError): ...


class OrganizationDoesNotExist(OrganizationTaskError):
    def __init__(self, organization_id: uuid.UUID) -> None:
        self.organization_id = organization_id
        message = f"The organization with id {organization_id} does not exist."
        super().__init__(message)


class UserDoesNotExist(OrganizationTaskError):
    def __init__(self, user_id: uuid.UUID) -> None:
        self.user_id = user_id
        message = f"The user with id {user_id} does not exist."
        super().__init__(message)


@actor(
    actor_name="organization.created",
    priority=TaskPriority.LOW,
)
async def organization_created(
    organization_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    repository = OrganizationRepository.from_session(session)
    organization = await repository.get_by_id(organization_id)
    if organization is None:
        raise OrganizationDoesNotExist(organization_id)


@actor(
    actor_name="organization.offboard_expired",
    cron_trigger=CronTrigger.from_crontab("0 4 * * *"),
    priority=TaskPriority.LOW,
    max_retries=0,
)
async def organization_offboard_expired() -> None:
    """Enqueue a per-org job for each offboarding org past the wind-down floor."""
    session = SQLAlchemyMiddleware.get()
    await organization_service.offboard_expired_organizations(session)


@actor(
    actor_name="organization.offboard_expired_one",
    priority=TaskPriority.LOW,
)
async def organization_offboard_expired_one(
    organization_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    """Complete offboarding for one org if the chargeback window has also elapsed."""
    session = SQLAlchemyMiddleware.get()
    await organization_service.complete_expired_offboarding(session, organization_id)


@actor(
    actor_name="organization.cancel_expired_subscriptions",
    cron_trigger=CronTrigger.from_crontab("0 5 * * *"),
    priority=TaskPriority.LOW,
    max_retries=0,
)
async def organization_cancel_expired_subscriptions() -> None:
    """Cancel customer subscriptions of orgs denied/blocked/offboarded past the
    cancellation delay. Customers are not notified."""
    session = SQLAlchemyMiddleware.get()
    await organization_service.cancel_expired_organizations_subscriptions(session)


@actor(
    actor_name="organization.offboarded",
    priority=TaskPriority.LOW,
)
async def organization_offboarded(
    organization_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    """Notify an organization's members that it has been offboarded."""
    session = SQLAlchemyMiddleware.get()
    repository = OrganizationRepository.from_session(session)
    # include_blocked: an admin may block the org between the offboard
    # transition and this task running; we still want to send the email.
    organization = await repository.get_by_id(organization_id, include_blocked=True)
    if organization is None:
        raise OrganizationDoesNotExist(organization_id)

    members = await user_organization_service.list_by_org(session, organization.id)
    for member in members:
        email = member.user.email
        if not email:
            continue
        enqueue_email_template(
            OrganizationOffboardedEmail(
                props=OrganizationOffboardedProps(
                    email=email,
                    organization_name=organization.display_name,
                )
            ),
            to_email_addr=email,
            subject=f"{organization.display_name} has been offboarded from Polar",
        )


@actor(
    actor_name="organization.deletion_requested",
    priority=TaskPriority.HIGH,
)
async def organization_deletion_requested(
    organization_id: Annotated[uuid.UUID, LoggableField],
    user_id: Annotated[uuid.UUID, LoggableField],
    blocked_reasons: Annotated[list[str], LoggableField],
) -> None:
    """Handle organization deletion request that requires support review."""
    session = SQLAlchemyMiddleware.get()
    repository = OrganizationRepository.from_session(session)
    organization = await repository.get_by_id(organization_id)
    if organization is None:
        raise OrganizationDoesNotExist(organization_id)

    user_repository = UserRepository.from_session(session)
    user = await user_repository.get_by_id(user_id)
    if user is None:
        raise UserDoesNotExist(user_id)

    # Create Plain ticket for support handling
    await plain_service.create_organization_deletion_thread(
        session, organization, user, blocked_reasons
    )
