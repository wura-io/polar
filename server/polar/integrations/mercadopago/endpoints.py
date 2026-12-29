from uuid import UUID

from fastapi import Depends, Request
from pydantic import SecretStr

from polar.authz.dependencies import AuthorizeProviderWrite
from polar.exceptions import BadRequest
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.schemas import PaymentProviderSettings
from polar.models.external_event import ExternalEventSource
from polar.openapi import APITag
from polar.postgres import AsyncSession, get_db_session
from polar.routing import APIRouter

from .repository import ConnectionRepository
from .schemas import MercadoPagoSettings
from .service import account_for, profile_key
from .service import mercadopago as mercadopago_service
from .webhooks import InvalidWebhook, OrderEvent, verify_webhook

router = APIRouter(tags=["integrations_mercadopago", APITag.private])
connection_path = "/organizations/{id}/payment-providers/mercadopago"


@router.post(
    connection_path + "/test",
    response_model=PaymentProviderSettings,
    responses={400: {"model": BadRequest.schema()}},
)
async def test_mercadopago(
    authz: AuthorizeProviderWrite, data: MercadoPagoSettings
) -> PaymentProviderSettings:
    return await mercadopago_service.test(data, authz.organization)


@router.put(
    connection_path,
    response_model=PaymentProviderSettings,
    responses={
        400: {"model": BadRequest.schema()},
        409: {"description": "Account conflict."},
    },
)
async def connect_mercadopago(
    authz: AuthorizeProviderWrite,
    data: MercadoPagoSettings,
    session: AsyncSession = Depends(get_db_session),
) -> PaymentProviderSettings:
    return await mercadopago_service.connect(session, authz.organization, data)


@router.post(
    "/integrations/mercadopago/webhook/{seller_id}/{connection_id}",
    name="mercadopago_connection_webhook",
    responses={401: {"model": InvalidWebhook.schema()}},
)
@router.post(
    "/integrations/mercadopago/webhook/{seller_id}",
    responses={401: {"model": InvalidWebhook.schema()}},
)
async def mercadopago_webhook(
    seller_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
    connection_id: UUID | None = None,
) -> None:
    connection = await ConnectionRepository.from_session(session).by_seller(
        seller_id, connection_id=connection_id
    )
    if connection is None or connection.webhook_secret is None:
        raise InvalidWebhook()
    secret = await connection.webhook_secret.decrypt(id=str(connection.id))
    event = verify_webhook(
        account_for(connection),
        SecretStr(secret),
        request.headers,
        request.query_params,
        await request.body(),
    )
    if isinstance(event, OrderEvent):
        resource, version = event.data.id, event.data.version
    else:
        resource, version = profile_key(connection.id, event.id), event.version
    await external_event_service.enqueue(
        session,
        ExternalEventSource.mercadopago,
        "mercadopago.webhook",
        f"{connection.id}:{event.type}:{resource}:{version}",
        {
            "connection_id": str(connection.id),
            "type": event.type,
            "resource": resource,
            "action": event.action,
        },
    )
