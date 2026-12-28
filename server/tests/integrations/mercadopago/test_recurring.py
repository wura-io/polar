import json
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr

from polar.exceptions import BadRequest
from polar.integrations.mercadopago.client import (
    MercadoPagoClient,
    MercadoPagoError,
    RecurringPaymentUnavailable,
    UncertainPayment,
)
from polar.integrations.mercadopago.schemas import (
    Account,
    Attempt,
    CardToken,
    Credentials,
    Customer,
    RecurringCard,
    State,
)

EMAIL = "testuser123@testuser.com"


@pytest.fixture
def credentials(mp_account: Account) -> Credentials:
    return Credentials(
        account=mp_account,
        access_token=SecretStr("APP_USR-sandbox"),
        automatic_payments_enabled=True,
    )


@pytest.fixture
def renewal(attempt: Attempt) -> Attempt:
    card = RecurringCard(
        customer=Customer(account=attempt.account, id="123-abc"),
        profile_id="profileabc",
    )
    return attempt.model_copy(update={"recurring": card})


@pytest.fixture
def profile() -> dict[str, Any]:
    return {
        "id": "profileabc",
        "status": "READY",
        "payment_methods": [{"id": "visa", "type": "credit_card", "status": "READY"}],
    }


@pytest.mark.anyio
class TestRegistration:
    async def test_payment_type_not_authorized(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        customer = Customer(account=attempt.account, id="123-abc")
        first = attempt.model_copy(
            update={"recurring": RecurringCard(customer=customer)}
        )
        responses.append(
            httpx2.Response(403, json={"errors": [{"code": "action_not_allowed"}]})
        )
        with pytest.raises(MercadoPagoError, match="not authorized") as exc:
            await gateway.charge(first, card, email=EMAIL, consent=True)
        assert exc.value.status_code == 403
        assert [r.method for r in requests_sent] == ["GET", "POST"]

    @pytest.mark.parametrize("existing", [False, True])
    async def test_first_payment(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
        existing: bool,
    ) -> None:
        responses.append(
            httpx2.Response(
                400, json={"cause": [{"code": "101", "customer_id": "123-abc"}]}
            )
            if existing
            else httpx2.Response(201, json={"id": "123-abc", "live_mode": False})
        )
        customer = await gateway.create_customer(EMAIL, consent=True)
        assert customer == Customer(account=attempt.account, id="123-abc")
        assert requests_sent[-1].url.path == "/v1/customers"
        assert json.loads(requests_sent[-1].content) == {"email": EMAIL}
        first = attempt.model_copy(
            update={"recurring": RecurringCard(customer=customer)}
        )
        with pytest.raises(RecurringPaymentUnavailable):
            await gateway.charge(first, card, email=EMAIL)
        order["transactions"]["payments"][0]["automatic_payments"] = {
            "payment_profile_id": "profileabc"
        }
        responses.append(httpx2.Response(201, json=order))
        result = await gateway.charge(first, card, email=EMAIL, consent=True)
        assert result.state == State.paid
        assert result.profile_id == "profileabc"
        body = json.loads(requests_sent[-1].content)
        assert body["payer"] == {"customer_id": "123-abc"}
        payment = body["transactions"]["payments"][0]
        assert payment["payment_method"]["token"] == "a" * 32
        assert payment["stored_credential"] == {
            "payment_initiator": "customer",
            "reason": "recurring",
            "first_payment": True,
            "store_payment_method": True,
        }


@pytest.mark.anyio
class TestChargeSaved:
    async def test_timeout(
        self,
        gateway: MercadoPagoClient,
        renewal: Attempt,
        profile: dict[str, Any],
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        order["payer"] = {"customer_id": "123-abc"}
        payment = order["transactions"]["payments"][0]
        del payment["payment_method"]
        payment["automatic_payments"] = {"payment_profile_id": "profileabc"}
        responses.extend(
            [
                httpx2.Response(200, json=profile),
                httpx2.ReadTimeout("lost"),
                httpx2.Response(
                    200, json={"paging": {"total": "1"}, "data": [{"id": "ORD123"}]}
                ),
                httpx2.Response(200, json=order),
            ]
        )
        result = await gateway.charge_saved(renewal, consent=True)
        assert result.state == State.paid
        assert [(r.method, r.url.path) for r in requests_sent] == [
            ("GET", "/users/me"),
            ("GET", "/v1/customers/123-abc/payment-profiles/profileabc"),
            ("POST", "/v1/orders"),
            ("GET", "/v1/orders"),
            ("GET", "/v1/orders/ORD123"),
        ]
        request = requests_sent[2]
        assert request.headers["X-Idempotency-Key"] == str(renewal.id)
        assert json.loads(request.content) == {
            "type": "online",
            "processing_mode": "automatic",
            "external_reference": str(renewal.id),
            "total_amount": "10.01",
            "payer": {"customer_id": "123-abc"},
            "transactions": {
                "payments": [
                    {
                        "amount": "10.01",
                        "automatic_payments": {"payment_profile_id": "profileabc"},
                        "stored_credential": {
                            "payment_initiator": "merchant",
                            "reason": "recurring",
                            "first_payment": False,
                        },
                    }
                ]
            },
        }

    @pytest.mark.parametrize(
        "change",
        [
            {"id": "another"},
            {"status": "PENDING"},
            {"max_day_overdue": 5},
            {"sequence_control": "MANUAL"},
            {
                "payment_methods": [
                    {"id": "visa", "type": "debit_card", "status": "READY"}
                ]
            },
            {
                "payment_methods": [
                    {"id": "visa", "type": "credit_card", "status": "BLOCKED"}
                ]
            },
        ],
    )
    async def test_ineligible_profile(
        self,
        gateway: MercadoPagoClient,
        renewal: Attempt,
        profile: dict[str, Any],
        change: dict[str, object],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        responses.append(httpx2.Response(200, json=profile | change))
        with pytest.raises(RecurringPaymentUnavailable):
            await gateway.charge_saved(renewal, consent=True)
        assert [r.method for r in requests_sent] == ["GET", "GET"]

    async def test_consent_and_merchant(
        self,
        gateway: MercadoPagoClient,
        renewal: Attempt,
        requests_sent: list[httpx2.Request],
    ) -> None:
        with pytest.raises(RecurringPaymentUnavailable):
            await gateway.charge_saved(renewal, consent=False)
        other = renewal.account.model_copy(update={"seller_id": "555"})
        wrong_account = renewal.model_copy(update={"account": other, "id": uuid4()})
        with pytest.raises(BadRequest):
            await gateway.charge_saved(wrong_account, consent=True)
        with pytest.raises(BadRequest):
            await gateway.reconcile(wrong_account, order_id="ORD123")
        assert not requests_sent

    @pytest.mark.parametrize(
        ("customer_id", "profile_id"), [("999", "profileabc"), ("123-abc", "other")]
    )
    async def test_wrong_customer_or_profile(
        self,
        gateway: MercadoPagoClient,
        renewal: Attempt,
        order: dict[str, Any],
        customer_id: str,
        profile_id: str,
        responses: list[httpx2.Response | httpx2.RequestError],
    ) -> None:
        order["payer"] = {"customer_id": customer_id}
        order["transactions"]["payments"][0]["automatic_payments"] = {
            "payment_profile_id": profile_id
        }
        responses.append(httpx2.Response(200, json=order))
        with pytest.raises(UncertainPayment):
            await gateway.reconcile(renewal, order_id="ORD123")
