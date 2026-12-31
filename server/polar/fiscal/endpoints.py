import asyncio
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, Query, Request, Response
from starlette.datastructures import UploadFile

from polar.auth.models import AuthSubject
from polar.authz.dependencies import AuthorizeProviderRead, AuthorizeProviderWrite
from polar.config import settings
from polar.customer_portal.auth import (
    CustomerPortalUnionBillingRead,
    CustomerPortalUnionBillingWrite,
)
from polar.customer_portal.utils import get_customer_id
from polar.exceptions import BadRequest, ResourceNotFound
from polar.kit.pagination import ListResource, PaginationParamsQuery
from polar.kit.versioning import version
from polar.models import (
    Customer,
    FiscalDocument,
    FiscalSettings,
    Member,
    Organization,
    Platform,
    User,
)
from polar.openapi import APITag, destructive
from polar.order.auth import OrdersRead
from polar.postgres import (
    AsyncReadSession,
    AsyncSession,
    get_db_read_session,
    get_db_session,
)
from polar.routing import APIRouter
from polar.version import V2027_01

from .certificate import A1
from .repository import FiscalRepository, SettingsRepository
from .schemas import (
    CustomerFiscalInvoice,
    FiscalAction,
    FiscalConfiguration,
    FiscalDownload,
    FiscalFilters,
    FiscalInvoice,
    FiscalOverview,
    FiscalRecipient,
)
from .service import audit, download
from .service import fiscal as fiscal_service

router = APIRouter(prefix="/fiscal", tags=["fiscal", APITag.public])
management = APIRouter(
    prefix="/organizations/{id}/fiscal", tags=["fiscal_settings", APITag.private]
)
portal = APIRouter(
    prefix="/customer-portal/fiscal", tags=["customer_portal", APITag.public]
)
Viewer = AuthSubject[Platform | User | Organization | Customer | Member]
Extension = Literal["xml", "pdf"]


def overview(org: Organization, row: FiscalSettings | None) -> FiscalOverview:
    return FiscalOverview(
        configuration=FiscalConfiguration.model_validate(row.configuration)
        if row
        else None,
        next_number=row.next_number if row else None,
        expires_at=row.expires_at if row else None,
        sandbox=org.sandbox_of_id is not None,
        audit=row.audit[-25:] if row else [],
    )


@management.get("/", response_model=FiscalOverview)
async def get_settings(
    authz: AuthorizeProviderRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> FiscalOverview:
    return overview(
        authz.organization,
        await SettingsRepository.from_session(session).get(authz.organization.id),
    )


@management.put(
    "/",
    response_model=FiscalOverview,
    openapi_extra=destructive(),
    responses={400: {"model": BadRequest.schema()}},
)
async def configure(
    authz: AuthorizeProviderWrite,
    data: FiscalConfiguration,
    session: AsyncSession = Depends(get_db_session),
) -> FiscalOverview:
    row = await fiscal_service.configure(
        session, authz.organization, authz.auth_subject.subject.id, data
    )
    return overview(authz.organization, row)


@management.put(
    "/certificate",
    response_model=FiscalOverview,
    openapi_extra=destructive(),
    responses={400: {"model": BadRequest.schema()}},
)
async def register_certificate(
    authz: AuthorizeProviderWrite,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> FiscalOverview:
    org = authz.organization
    row = await SettingsRepository.from_session(session).get(org.id, lock=True)
    if (
        not row
        or row.configuration["environment"] == "simulation"
        or not settings.AWS_KMS_KEY_ID
        or not (settings.is_production() or settings.is_sandbox())
    ):
        raise BadRequest(
            "Save the issuer and configure KMS before registering a certificate."
        )
    async with request.form(max_files=1, max_fields=1, max_part_size=16384) as form:
        upload, password = form.get("certificate"), form.get("password")
        if (
            not isinstance(upload, UploadFile)
            or not isinstance(password, str)
            or not password
            or not upload.size
            or upload.size > 65536
        ):
            raise BadRequest("A PKCS#12 file and password are required.")
        cert = await asyncio.to_thread(
            A1.load,
            await upload.read(),
            password.encode(),
            row.configuration["issuer"]["tax_id"],
        )
    audit(
        row,
        "certificate_replaced" if row.expires_at else "certificate_registered",
        authz.auth_subject.subject.id,
    )
    row.certificate = await cert.seal(org.id)
    row.expires_at = cert.leaf.not_valid_after_utc
    return overview(org, row)


@management.delete(
    "/certificate",
    response_model=FiscalOverview,
    responses={404: {"model": ResourceNotFound.schema()}},
)
async def deactivate_certificate(
    authz: AuthorizeProviderWrite, session: AsyncSession = Depends(get_db_session)
) -> FiscalOverview:
    org = authz.organization
    row = await SettingsRepository.from_session(session).get(org.id, lock=True)
    if not row:
        raise ResourceNotFound()
    row.certificate = None
    row.expires_at = None
    audit(row, "certificate_deactivated", authz.auth_subject.subject.id)
    return overview(org, row)


@management.post(
    "/{document_id}/resolve",
    response_model=FiscalInvoice,
    openapi_extra=destructive(),
    responses={
        400: {"model": BadRequest.schema()},
        404: {"model": ResourceNotFound.schema()},
    },
)
async def resolve(
    document_id: UUID,
    authz: AuthorizeProviderWrite,
    action: FiscalAction,
    session: AsyncSession = Depends(get_db_session),
) -> FiscalDocument:
    return await fiscal_service.resolve(
        session,
        authz.organization.id,
        document_id,
        action,
        authz.auth_subject.subject.id,
    )


async def invoices[T: CustomerFiscalInvoice](
    session: AsyncReadSession,
    subject: Viewer,
    filters: FiscalFilters,
    pagination: PaginationParamsQuery,
    schema: type[T],
) -> ListResource[T]:
    repo = FiscalRepository.from_session(session)
    items, total = await repo.paginate(
        repo.readable(subject, filters), limit=pagination.limit, page=pagination.page
    )
    return ListResource[T].from_paginated_results(
        [schema.model_validate(item) for item in items], total, pagination
    )


async def file_url(
    session: AsyncReadSession,
    subject: Viewer,
    document_id: UUID,
    extension: Extension,
    response: Response,
) -> FiscalDownload:
    repo = FiscalRepository.from_session(session)
    doc = await repo.get_readable(subject, document_id)
    if not doc:
        raise ResourceNotFound()
    response.headers["Cache-Control"] = "private, no-store"
    return download(doc, extension)


@router.get("/", response_model=ListResource[FiscalInvoice])
@version(starting_from=V2027_01)
async def list_invoices(
    auth_subject: OrdersRead,
    filters: Annotated[FiscalFilters, Query()],
    pagination: PaginationParamsQuery,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> ListResource[FiscalInvoice]:
    return await invoices(session, auth_subject, filters, pagination, FiscalInvoice)


@router.get(
    "/{document_id}",
    response_model=FiscalInvoice,
    responses={404: {"model": ResourceNotFound.schema()}},
)
@version(starting_from=V2027_01)
async def get_invoice(
    document_id: UUID,
    auth_subject: OrdersRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> FiscalDocument:
    document = await FiscalRepository.from_session(session).get_readable(
        auth_subject, document_id
    )
    if not document:
        raise ResourceNotFound()
    return document


@router.get(
    "/{document_id}/{extension}",
    response_model=FiscalDownload,
    responses={404: {"model": ResourceNotFound.schema()}},
)
@version(starting_from=V2027_01)
async def download_invoice(
    document_id: UUID,
    extension: Extension,
    response: Response,
    auth_subject: OrdersRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> FiscalDownload:
    return await file_url(session, auth_subject, document_id, extension, response)


@portal.get("/", response_model=ListResource[CustomerFiscalInvoice])
@version(starting_from=V2027_01)
async def list_fiscal_invoices(
    auth_subject: CustomerPortalUnionBillingRead,
    filters: Annotated[FiscalFilters, Query()],
    pagination: PaginationParamsQuery,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> ListResource[CustomerFiscalInvoice]:
    return await invoices(
        session, auth_subject, filters, pagination, CustomerFiscalInvoice
    )


@portal.get(
    "/{document_id}/{extension}",
    response_model=FiscalDownload,
    responses={404: {"model": ResourceNotFound.schema()}},
)
@version(starting_from=V2027_01)
async def download_fiscal_invoice(
    document_id: UUID,
    extension: Extension,
    response: Response,
    auth_subject: CustomerPortalUnionBillingRead,
    session: AsyncReadSession = Depends(get_db_read_session),
) -> FiscalDownload:
    return await file_url(session, auth_subject, document_id, extension, response)


@portal.put(
    "/subscriptions/{subscription_id}/recipient",
    status_code=204,
    responses={404: {"model": ResourceNotFound.schema()}},
)
@version(starting_from=V2027_01)
async def update_fiscal_recipient(
    subscription_id: UUID,
    auth_subject: CustomerPortalUnionBillingWrite,
    data: FiscalRecipient,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    sub = await SettingsRepository.from_session(session).subscription(
        subscription_id, get_customer_id(auth_subject)
    )
    if not sub:
        raise ResourceNotFound()
    sub.fiscal_recipient = data.model_dump()
