from uuid import UUID

from fastapi import Depends, Request
from pydantic import SecretStr

from polar.authz.dependencies import AuthorizeOrgManageUser, AuthorizeOrgManageUserRead
from polar.exceptions import BadRequest, PolarError
from polar.external_event.service import external_event as external_event_service
from polar.models.external_event import ExternalEventSource
from polar.openapi import APITag
from polar.postgres import (
    AsyncReadSession,
    AsyncSession,
    get_db_read_session,
    get_db_session,
)
from polar.routing import APIRouter

from .client import ProviderError
from .repository import ConnectionRepository
from .schemas import AbacatePayCredentials, AbacatePaySettings, Store
from .service import ConnectionConflict
from .service import abacatepay as abacatepay_service
from .webhooks import authenticate_webhook

router = APIRouter(tags=["integrations_abacatepay", APITag.private])
SETTINGS_PATH = "/organizations/{id}/payment-providers/abacatepay"


@router.get(SETTINGS_PATH, response_model=AbacatePaySettings | None)
async def get_abacatepay_connection(
    authz: AuthorizeOrgManageUserRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> AbacatePaySettings | None:
    active = await ConnectionRepository.from_session(session).active(
        authz.organization.id
    )
    if active is None:
        return None
    return abacatepay_service.describe(active.id, active.store_id, active.off_session)


@router.post(
    SETTINGS_PATH + "/test",
    response_model=AbacatePaySettings,
    responses={
        400: {"model": BadRequest.schema()},
        409: {"model": ConnectionConflict.schema()},
        502: {"model": ProviderError.schema()},
    },
)
async def verify_abacatepay_connection(
    authz: AuthorizeOrgManageUser,
    data: AbacatePayCredentials | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> AbacatePaySettings:
    return await abacatepay_service.configure(
        session, authz.organization, data, save=False
    )


@router.put(
    SETTINGS_PATH,
    response_model=AbacatePaySettings,
    responses={
        400: {"model": BadRequest.schema()},
        409: {"model": ConnectionConflict.schema()},
        502: {"model": ProviderError.schema()},
    },
)
async def update_abacatepay_connection(
    authz: AuthorizeOrgManageUser,
    data: AbacatePayCredentials,
    session: AsyncSession = Depends(get_db_session),
) -> AbacatePaySettings:
    return await abacatepay_service.configure(
        session, authz.organization, data, save=True
    )


@router.post(
    "/integrations/abacatepay/webhook/{connection_id}",
    name="integrations.abacatepay.webhook",
)
async def abacatepay_webhook(
    connection_id: UUID,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    connection = await ConnectionRepository.from_session(session).webhook(connection_id)
    if connection is None:
        raise PolarError("Invalid AbacatePay webhook credentials.", 401)
    notification = authenticate_webhook(
        await request.body(),
        headers=request.headers,
        query=request.query_params,
        secret=SecretStr(
            await connection.webhook_secret.decrypt(id=str(connection_id))
        ),
        store=Store(id=connection.store_id, dev_mode=connection.dev_mode),
    )
    event = notification.delivery
    await external_event_service.enqueue(
        session,
        ExternalEventSource.abacatepay,
        "abacatepay.webhook",
        f"{connection_id}:{event.id}",
        {
            "connection_id": str(connection_id),
            "event": event.event,
            "charge": event.transparent.model_dump(mode="json"),
        },
    )
