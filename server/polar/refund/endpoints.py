from typing import Annotated, Any

from fastapi import Depends, Query

from polar.kit.pagination import ListResource, PaginationParamsQuery
from polar.kit.versioning import version
from polar.models import Refund
from polar.openapi import APITag
from polar.postgres import AsyncSession, get_db_session
from polar.routing import APIRouter
from polar.version import V2027_01

from . import auth
from .schemas import Refund as RefundSchema
from .schemas import RefundCreate, RefundListParams
from .service import RefundedAlready, RefundPendingCreation
from .service import refund as refund_service
from .sorting import RefundListSorting

router = APIRouter(
    prefix="/refunds", tags=["refunds", APITag.public, APITag.mcp, APITag.cli]
)


@router.get("/", summary="List Refunds", response_model=ListResource[RefundSchema])
async def list(
    filters: Annotated[RefundListParams, Query()],
    pagination: PaginationParamsQuery,
    sorting: RefundListSorting,
    auth_subject: auth.RefundsRead,
    session: AsyncSession = Depends(get_db_session),
) -> ListResource[RefundSchema]:
    """List refunds."""
    results, count = await refund_service.list(
        session,
        auth_subject,
        id=filters.id,
        organization_id=filters.organization_id,
        order_id=filters.order_id,
        subscription_id=filters.subscription_id,
        customer_id=filters.customer_id,
        external_customer_id=filters.external_customer_id,
        succeeded=filters.succeeded,
        pagination=pagination,
        sorting=sorting,
    )

    return ListResource.from_paginated_results(
        [RefundSchema.model_validate(result) for result in results],
        count,
        pagination,
    )


create_responses: dict[int | str, dict[str, Any]] = {
    201: {"description": "Refund created."},
    403: {
        "description": "Order is already fully refunded.",
        "model": RefundedAlready.schema(),
    },
}


@router.post(
    "/",
    summary="Create Refund",
    response_model=RefundSchema,
    status_code=201,
    responses={
        **create_responses,
        409: {
            "description": "A refund request is already pending.",
            "model": RefundPendingCreation.schema(),
        },
    },
)
async def create(
    refund_create: RefundCreate,
    auth_subject: auth.RefundsWrite,
    session: AsyncSession = Depends(get_db_session),
) -> Refund:
    """Refund a payment on its original connection. Mercado Pago and production Asaas cards support partial refunds. Asaas Sandbox and AbacatePay require the full payment amount."""
    return await refund_service.user_create(
        session,
        auth_subject,
        create_schema=refund_create,
    )


@router.post(
    "/",
    name="create",
    summary="Create Refund",
    response_model=RefundSchema,
    status_code=201,
    description=create.__doc__,
    responses={
        **create_responses,
        409: {
            "description": "A request is pending or the key was used for a different refund.",
            "model": RefundPendingCreation.schema(),
        },
    },
)
@version(starting_from=V2027_01)
async def create_v2027_01(
    refund_create: RefundCreate,
    auth_subject: auth.RefundsWrite,
    session: AsyncSession = Depends(get_db_session),
) -> Refund:
    return await create(refund_create, auth_subject, session)
