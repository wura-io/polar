from typing import Annotated

from fastapi import Depends, Path, Request

from polar.exceptions import ResourceNotFound
from polar.models import CustomerSession, MemberSession
from polar.openapi import APITag
from polar.postgres import AsyncSession, get_db_session
from polar.routing import APIRouter

from ..schemas.organization import CustomerOrganizationData
from ..service.organization import (
    customer_organization as customer_organization_service,
)

router = APIRouter(prefix="/organizations", tags=["organizations", APITag.public])

OrganizationSlug = Annotated[str, Path(description="The organization slug.")]
OrganizationNotFound = {
    "description": "Organization not found.",
    "model": ResourceNotFound.schema(),
}


@router.get(
    "/{slug}",
    summary="Get Organization",
    response_model=CustomerOrganizationData,
    responses={404: OrganizationNotFound},
)
async def get(
    request: Request,
    slug: OrganizationSlug,
    session: AsyncSession = Depends(get_db_session),
) -> CustomerOrganizationData:
    """Get a customer portal's organization by slug."""
    credential = request.state.auth_subject.session
    if isinstance(credential, (CustomerSession, MemberSession)):
        bound = credential.customer.organization
        if bound.sandbox_of_id is not None:
            if bound.dashboard_slug != slug:
                raise ResourceNotFound()
            products = await customer_organization_service.list_portal_products(
                session, bound
            )
            return CustomerOrganizationData.model_validate(
                {"organization": bound, "products": products}
            )

    organization = await customer_organization_service.get_by_slug(session, slug)

    if organization is None:
        raise ResourceNotFound()

    return CustomerOrganizationData.model_validate(
        {"organization": organization, "products": organization.products}
    )
