from typing import Any

from fastapi import Depends

from polar.authz.dependencies import AuthorizeOrgManageUser, AuthorizeOrgManageUserRead
from polar.exceptions import BadRequest, ResourceNotFound
from polar.openapi import APITag
from polar.postgres import (
    AsyncReadSession,
    AsyncSession,
    get_db_read_session,
    get_db_session,
)
from polar.routing import APIRouter

from .client import AsaasClientError
from .schemas import AsaasConnectionTest, PaymentProviderSettings, PaymentProviderUpdate
from .service import ConnectionConflict
from .service import asaas_connection as asaas_connection_service

router = APIRouter(
    prefix="/organizations/{id}/payment-providers",
    tags=["payment_providers", APITag.private],
)

connection_errors: dict[int | str, dict[str, Any]] = {
    400: {"model": BadRequest.schema()},
    404: {"model": ResourceNotFound.schema()},
    409: {"model": ConnectionConflict.schema()},
    502: {"model": AsaasClientError.schema()},
}


@router.get(
    "/",
    response_model=PaymentProviderSettings,
    responses={404: {"model": ResourceNotFound.schema()}},
)
async def get_payment_providers(
    authz: AuthorizeOrgManageUserRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> PaymentProviderSettings:
    return await asaas_connection_service.get_settings(session, authz.organization.id)


@router.post(
    "/asaas/test", response_model=PaymentProviderSettings, responses=connection_errors
)
async def verify_asaas_connection(
    authz: AuthorizeOrgManageUser,
    data: AsaasConnectionTest,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> PaymentProviderSettings:
    return await asaas_connection_service.test(
        session, authz.organization.id, data.api_key
    )


@router.put("/", response_model=PaymentProviderSettings, responses=connection_errors)
async def update_payment_providers(
    authz: AuthorizeOrgManageUser,
    data: PaymentProviderUpdate,
    session: AsyncSession = Depends(get_db_session),
) -> PaymentProviderSettings:
    return await asaas_connection_service.update(session, authz.organization, data)
