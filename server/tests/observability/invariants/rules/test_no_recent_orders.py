from datetime import timedelta

import pytest

from polar.kit.utils import utc_now
from polar.models import Customer, Organization, Product
from polar.observability.invariants.rules.no_recent_orders import (
    NoRecentOrdersInvariant,
    NoRecentOrdersInvariantError,
)
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_customer, create_order, create_product


@pytest.fixture
async def invariant(session: AsyncSession) -> NoRecentOrdersInvariant:
    return NoRecentOrdersInvariant(session)


@pytest.mark.anyio
async def test_failure_no_orders(invariant: NoRecentOrdersInvariant) -> None:
    with pytest.raises(NoRecentOrdersInvariantError) as exc_info:
        await invariant.check()
    assert exc_info.value.context["last_order_at"] is None


@pytest.mark.anyio
async def test_sandbox_does_not_mask_production_outage(
    session: AsyncSession,
    invariant: NoRecentOrdersInvariant,
    save_fixture: SaveFixture,
    organization: Organization,
) -> None:
    repository = OrganizationRepository.from_session(session)
    await repository.provision_sandboxes([organization.id])
    sandbox = await repository.get_sandbox(organization.id)
    assert sandbox is not None
    product = await create_product(
        save_fixture, organization=sandbox, recurring_interval=None
    )
    customer = await create_customer(save_fixture, organization=sandbox)
    await create_order(save_fixture, product=product, customer=customer)
    with pytest.raises(NoRecentOrdersInvariantError):
        await invariant.check()


@pytest.mark.anyio
async def test_failure_stale_order(
    invariant: NoRecentOrdersInvariant,
    save_fixture: SaveFixture,
    product: Product,
    customer: Customer,
) -> None:
    await create_order(
        save_fixture,
        product=product,
        customer=customer,
        created_at=utc_now() - timedelta(hours=1),
    )

    with pytest.raises(NoRecentOrdersInvariantError) as exc_info:
        await invariant.check()
    assert exc_info.value.context["last_order_at"] is not None


@pytest.mark.anyio
async def test_success_recent_order(
    invariant: NoRecentOrdersInvariant,
    save_fixture: SaveFixture,
    product: Product,
    customer: Customer,
) -> None:
    await create_order(save_fixture, product=product, customer=customer)

    await invariant.check()
