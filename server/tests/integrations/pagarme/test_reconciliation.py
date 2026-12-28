from typing import Any

import httpx2
import pytest

from polar.integrations.pagarme.client import OutcomeUnknown, connect
from polar.integrations.pagarme.reconciliation import Mismatch
from polar.integrations.pagarme.schemas import Attempt, Credentials


@pytest.mark.anyio
class TestReconcile:
    @pytest.mark.parametrize(
        ("order_status", "charge_status", "transaction_status", "expected"),
        [
            ("pending", "processing", "authorized_pending_capture", "pending"),
            ("failed", "failed", "not_authorized", "failed"),
            ("canceled", "canceled", "voided", "canceled"),
            ("paid", "paid", "authorized_pending_capture", "review"),
            ("paid", "chargedback", "captured", "review"),
            ("paid", "paid", "partial_refunded", "review"),
            ("paid", "unexpected", "captured", "review"),
        ],
    )
    async def test_not_paid(
        self,
        credentials: Credentials,
        attempt: Attempt,
        order: dict[str, Any],
        charge: dict[str, Any],
        transport: httpx2.MockTransport,
        order_status: str,
        charge_status: str,
        transaction_status: str,
        expected: str,
    ) -> None:
        order["status"] = order_status
        charge.update(
            status=charge_status, paid_amount=1250 if order_status == "paid" else 0
        )
        charge["last_transaction"].update(
            status=transaction_status, success=transaction_status != "not_authorized"
        )
        async with connect(credentials, transport=transport) as client:
            result = await client.reconcile(attempt)
        assert result.status == expected
        assert result.origin is None

    @pytest.mark.parametrize(
        "change",
        [
            {"id": "ch_B"},
            {"code": "another-order"},
            {"order": {"id": "or_B", "code": "another-order"}},
            {"payment_method": "debit_card"},
            {"customer": {"id": "cus_B"}},
            {"currency": "USD"},
            {"amount": 1251},
            {"recurrence_cycle": "first"},
        ],
    )
    async def test_conflicting_charge(
        self,
        credentials: Credentials,
        attempt: Attempt,
        charge: dict[str, Any],
        change: dict[str, Any],
        transport: httpx2.MockTransport,
    ) -> None:
        charge.update(change)
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(Mismatch):
                await client.reconcile(attempt)

    async def test_multiple_charges(
        self,
        credentials: Credentials,
        attempt: Attempt,
        order: dict[str, Any],
        transport: httpx2.MockTransport,
    ) -> None:
        order["charges"].append({"id": "ch_B"})
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(Mismatch):
                await client.reconcile(attempt)

    async def test_accepted_but_unverifiable(
        self,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        routes["GET /charges/ch_A"] = httpx2.Response(404)
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(OutcomeUnknown) as error:
                await client.submit(attempt)
        assert error.value.order is not None
        assert error.value.order.id == "or_A"
        assert sum(r.method == "POST" for r in requests) == 1
