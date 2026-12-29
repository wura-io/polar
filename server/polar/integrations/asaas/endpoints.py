from typing import Any

from fastapi import Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from polar.authz.dependencies import AuthorizeProviderRead, AuthorizeProviderWrite
from polar.exceptions import BadRequest, NotPermitted, ResourceNotFound
from polar.openapi import APITag
from polar.postgres import (
    AsyncReadSession,
    AsyncSession,
    get_db_read_session,
    get_db_session,
)
from polar.routing import APIRouter

from .client import AsaasClientError
from .schemas import (
    AsaasConnectionTest,
    AsaasNotification,
    PaymentProviderOverview,
    PaymentProviderSelection,
    PaymentProviderSettings,
    PaymentProviderUpdate,
)
from .service import ConnectionConflict
from .service import asaas_connection as asaas_connection_service

router = APIRouter(
    prefix="/organizations/{id}/payment-providers",
    tags=["payment_providers", APITag.private],
)
webhook_router = APIRouter(
    prefix="/integrations/asaas", tags=["integrations_asaas", APITag.private]
)

connection_errors: dict[int | str, dict[str, Any]] = {
    400: {"model": BadRequest.schema()},
    404: {"model": ResourceNotFound.schema()},
    409: {"model": ConnectionConflict.schema()},
    502: {"model": AsaasClientError.schema()},
}


@router.get(
    "/",
    response_model=PaymentProviderOverview,
    responses={404: {"model": ResourceNotFound.schema()}},
)
async def get_payment_providers(
    authz: AuthorizeProviderRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> PaymentProviderOverview:
    return await asaas_connection_service.get_settings(session, authz.organization.id)


@router.patch("/", response_model=PaymentProviderOverview, responses=connection_errors)
async def select_payment_provider(
    authz: AuthorizeProviderWrite,
    data: PaymentProviderSelection,
    session: AsyncSession = Depends(get_db_session),
) -> PaymentProviderOverview:
    return await asaas_connection_service.select(session, authz.organization.id, data)


@router.post(
    "/asaas/test", response_model=PaymentProviderSettings, responses=connection_errors
)
async def verify_asaas_connection(
    authz: AuthorizeProviderWrite,
    data: AsaasConnectionTest,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> PaymentProviderSettings:
    return await asaas_connection_service.test(
        session, authz.organization.id, data.api_key
    )


@router.put("/", response_model=PaymentProviderSettings, responses=connection_errors)
async def update_payment_providers(
    authz: AuthorizeProviderWrite,
    data: PaymentProviderUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> PaymentProviderSettings:
    return await asaas_connection_service.update(session, authz.organization, data)


@webhook_router.get("/card-return", response_class=HTMLResponse)
async def card_return() -> HTMLResponse:
    # The original tab polls the verified payment. Never accept a result from the browser.
    return HTMLResponse(
        '<!doctype html><html lang="pt-BR"><meta charset="utf-8">'
        "<title>Asaas</title><p>Volte à aba de pagamento para consultar o resultado.</p>"
        "<script>window.close()</script></html>",
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@webhook_router.post(
    "/webhook",
    name="integrations.asaas.webhook",
    responses={
        400: {"model": BadRequest.schema()},
        403: {"model": NotPermitted.schema()},
    },
)
async def asaas_webhook(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    tokens = request.headers.getlist("asaas-access-token")
    if len(tokens) != 1 or not tokens[0]:
        raise NotPermitted()
    try:
        notification = AsaasNotification.model_validate_json(await request.body())
    except ValidationError:
        raise BadRequest("Invalid Asaas notification.") from None
    await asaas_connection_service.receive_webhook(session, notification, tokens[0])
