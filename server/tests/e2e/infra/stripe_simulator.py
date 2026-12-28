"""Reconcile provider events for billing tests, without initiating charges."""

import uuid
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import MagicMock

import stripe as stripe_lib

from polar.integrations.stripe.payment import handle_success
from polar.kit.db.postgres import AsyncSession
from tests.fixtures.stripe import build_stripe_charge

CARD = {
    "type": "card",
    "card": {
        "brand": "visa",
        "last4": "4242",
        "exp_month": 12,
        "exp_year": 2030,
        "country": "US",
    },
}


def _e2e_id(prefix: str) -> str:
    return f"{prefix}_e2e_{uuid.uuid4().hex[:8]}"


@dataclass
class StripeSimulator:
    """
    Configures a mocked StripeService for a single payment flow and
    generates the corresponding Stripe webhook objects.

    Ensures IDs (customer, payment intent, charge) are consistent
    between the mock return values and the webhook charge object.
    """

    mock: MagicMock

    customer_id: str = field(default_factory=lambda: _e2e_id("cus"))
    payment_intent_id: str = field(default_factory=lambda: _e2e_id("pi"))
    customer_name: str = "Test Buyer"
    customer_email: str = "buyer@example.com"
    billing_address: dict[str, Any] = field(
        default_factory=lambda: {
            "country": "US",
            "city": "San Francisco",
            "postal_code": "94105",
            "line1": "123 Market St",
            "state": "CA",
        }
    )

    def _build_order_charge(
        self, *, amount: int, currency: str, metadata: dict[str, str] | None = None
    ) -> stripe_lib.Charge:
        charge = build_stripe_charge(
            id=_e2e_id("ch"),
            amount=amount,
            currency=currency,
            customer=self.customer_id,
            payment_intent=_e2e_id("pi"),
            metadata={"type": "product", **(metadata or {})},
            billing_details={
                "name": self.customer_name,
                "email": self.customer_email,
                "address": self.billing_address,
            },
            payment_method_details=CARD,
        )
        charge["object"] = "charge"
        charge["payment_method"] = "pm_e2e_test"
        return charge

    async def send_order_charge_webhook(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        order_id: str,
        amount: int,
        currency: str = "usd",
    ) -> None:
        """
        Simulate the ``charge.succeeded`` webhook of an order charged off-session,
        as a renewal is.
        """
        charge = self._build_order_charge(
            amount=amount,
            currency=currency,
            metadata={"organization_id": str(organization_id), "order_id": order_id},
        )
        await handle_success(session, charge)

    async def send_charge_webhook(
        self,
        session: AsyncSession,
        *,
        organization_id: uuid.UUID,
        checkout_id: str,
        amount: int,
    ) -> None:
        charge = self._build_order_charge(
            amount=amount,
            currency="usd",
            metadata={
                "organization_id": str(organization_id),
                "checkout_id": checkout_id,
            },
        )
        charge.payment_intent = self.payment_intent_id
        await handle_success(session, charge)
