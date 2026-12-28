"""Shared constants and helpers for purchase E2E tests."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from httpx2 import AsyncClient

from polar.customer.repository import CustomerRepository
from polar.customer_session.service import customer_session as customer_session_service
from polar.kit.address import Address
from polar.kit.db.postgres import AsyncSession
from polar.models import Discount, Organization, Product
from polar.models.checkout import CheckoutStatus
from polar.product.repository import ProductRepository
from tests.e2e.infra import DrainFn, StripeSimulator
from tests.fixtures.database import save_fixture_factory
from tests.fixtures.random_objects import create_checkout, create_customer

BUYER_EMAIL = "buyer@example.com"
BUYER_NAME = "Test Buyer"
BILLING_ADDRESS = {
    "country": "US",
    "city": "San Francisco",
    "postal_code": "94105",
    "line1": "123 Market St",
    "state": "CA",
}


@dataclass
class CompletedPurchase:
    """Result of a completed purchase flow."""

    checkout_id: str
    order_id: str
    order: dict[str, Any]  # Full order JSON from API
    customer_session_token: str | None = None


async def complete_purchase(
    client: AsyncClient,
    session: AsyncSession,
    stripe_sim: StripeSimulator,
    drain: DrainFn,
    organization: Organization,
    product: Product,
    *,
    amount: int,
    discount_id: str | None = None,
    seats: int | None = None,
    units: int | None = None,
) -> CompletedPurchase:
    """Reconcile a confirmed Stripe checkout without authorizing a new charge."""
    save = save_fixture_factory(session)
    products = ProductRepository.from_session(session)
    current_product = await products.get_by_id_and_organization(
        product.id, organization.id, options=products.get_eager_options()
    )
    assert current_product is not None
    customer = await CustomerRepository.from_session(
        session
    ).get_by_email_and_organization(
        BUYER_EMAIL, organization.id
    ) or await create_customer(
        save,
        organization=organization,
        email=BUYER_EMAIL,
        name=BUYER_NAME,
        billing_address=Address.model_validate(BILLING_ADDRESS),
        stripe_customer_id=stripe_sim.customer_id,
    )
    discount = await session.get(Discount, UUID(discount_id)) if discount_id else None
    checkout = await create_checkout(
        save,
        products=[current_product],
        customer=customer,
        status=CheckoutStatus.confirmed,
        seats=seats,
        units=units,
        discount=discount,
        currency="usd",
        customer_billing_address=customer.billing_address,
        payment_processor_metadata={"intent_id": stripe_sim.payment_intent_id},
    )
    assert checkout.total_amount == amount
    checkout_id = str(checkout.id)
    customer_session_token, _ = await customer_session_service.create_customer_session(
        session, customer
    )
    await stripe_sim.send_charge_webhook(
        session, organization_id=organization.id, checkout_id=checkout_id, amount=amount
    )
    await drain()

    response = await client.get("/v1/orders/")
    assert response.status_code == 200
    orders = response.json()
    assert orders["pagination"]["total_count"] >= 1
    order = orders["items"][0]

    return CompletedPurchase(
        checkout_id=checkout_id,
        order_id=order["id"],
        order=order,
        customer_session_token=customer_session_token,
    )
