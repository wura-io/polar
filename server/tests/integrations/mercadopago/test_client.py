import json
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError

from polar.exceptions import BadRequest
from polar.integrations.mercadopago.client import (
    MercadoPagoClient,
    RecurringPaymentUnavailable,
    UncertainPayment,
)
from polar.integrations.mercadopago.schemas import (
    Attempt,
    CardToken,
    Customer,
    RecurringCard,
    State,
)

EMAIL = "testuser123@testuser.com"


@pytest.mark.anyio
class TestVerifyAccount:
    @pytest.mark.parametrize(
        "seller",
        [
            {"id": 999, "site_id": "MLB", "tags": ["test_user"]},
            {"id": 123, "site_id": "MLA", "tags": ["test_user"]},
            {"id": 123, "site_id": "MLB", "tags": []},
        ],
    )
    async def test_wrong_seller_blocks_dispatch(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
        seller: dict[str, object],
    ) -> None:
        responses[0] = httpx2.Response(200, json=seller)
        with pytest.raises(BadRequest):
            await gateway.charge(attempt, card, email=EMAIL)
        assert [r.url.path for r in requests_sent] == ["/users/me"]

    async def test_invalid_credentials(
        self,
        gateway: MercadoPagoClient,
        responses: list[httpx2.Response | httpx2.RequestError],
    ) -> None:
        responses[0] = httpx2.Response(401, text="sensitive payload")
        with pytest.raises(BadRequest, match="credentials") as exc:
            await gateway.verify_account()
        assert "sensitive" not in str(exc.value)


@pytest.mark.anyio
class TestCharge:
    async def test_decline_after_order_creation(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        order.update(status="failed", status_detail="failed", total_paid_amount="0")
        payment = order["transactions"]["payments"][0]
        payment.update(status="failed", status_detail="insufficient_amount")
        del payment["paid_amount"]
        responses.extend(
            [
                httpx2.Response(
                    402, json={"errors": [{"code": "failed"}], "data": order}
                ),
                httpx2.Response(200, json=order),
            ]
        )
        result = await gateway.charge(attempt, card, email=EMAIL)
        assert result.state == State.declined
        assert result.transactions.payments[0].status_detail == "insufficient_amount"
        assert [(r.method, r.url.path) for r in requests_sent] == [
            ("GET", "/users/me"),
            ("POST", "/v1/orders"),
            ("GET", "/v1/orders/ORD123"),
        ]

    async def test_automatic_payments_disabled_by_default(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        requests_sent: list[httpx2.Request],
    ) -> None:
        saved = RecurringCard(
            customer=Customer(account=attempt.account, id="123-abc"),
            profile_id="profileabc",
        )
        with pytest.raises(RecurringPaymentUnavailable):
            await gateway.create_customer(EMAIL, consent=True)
        with pytest.raises(RecurringPaymentUnavailable):
            await gateway.charge_saved(
                attempt.model_copy(update={"recurring": saved}), consent=True
            )
        assert not requests_sent

    async def test_purchase(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        responses.append(httpx2.Response(201, json=order))
        result = await gateway.charge(attempt, card, email=EMAIL)
        assert result.state == State.paid
        assert "secret" not in result.model_dump_json()
        request = requests_sent[-1]
        assert request.method == "POST"
        assert request.url.path == "/v1/orders"
        assert request.headers["X-Idempotency-Key"] == str(attempt.id)
        assert json.loads(request.content) == {
            "type": "online",
            "processing_mode": "automatic",
            "external_reference": str(attempt.id),
            "total_amount": "10.01",
            "payer": {"email": EMAIL},
            "transactions": {
                "payments": [
                    {
                        "amount": "10.01",
                        "payment_method": {
                            "id": "visa",
                            "type": "credit_card",
                            "token": "a" * 32,
                            "installments": 1,
                        },
                    }
                ]
            },
        }

    @pytest.mark.parametrize(
        "failure",
        [
            httpx2.ReadTimeout("lost"),
            httpx2.Response(402, json={"errors": [{"code": "failed"}]}),
            httpx2.Response(409),
            httpx2.Response(502),
            httpx2.Response(201, text="broken"),
        ],
    )
    async def test_lost_response(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
        failure: httpx2.Response | httpx2.RequestError,
    ) -> None:
        responses.extend(
            [
                failure,
                httpx2.Response(
                    200, json={"paging": {"total": "1"}, "data": [{"id": "ORD123"}]}
                ),
                httpx2.Response(200, json=order),
            ]
        )
        assert (await gateway.charge(attempt, card, email=EMAIL)).state == State.paid
        assert [(r.method, r.url.path) for r in requests_sent] == [
            ("GET", "/users/me"),
            ("POST", "/v1/orders"),
            ("GET", "/v1/orders"),
            ("GET", "/v1/orders/ORD123"),
        ]
        params = requests_sent[2].url.params
        assert params["external_reference"] == str(attempt.id)
        assert params["begin_date"] == "2026-12-15T12:55:00+00:00"
        assert params["end_date"] == "2026-12-16T13:00:00+00:00"

    @pytest.mark.parametrize(
        ("total", "data"),
        [(0, []), (2, [{"id": "ORD123"}]), (2, [{"id": "ORD123"}, {"id": "ORD456"}])],
    )
    async def test_uncertain_never_resubmits(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        card: CardToken,
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
        total: int,
        data: list[dict[str, str]],
    ) -> None:
        responses.extend(
            [
                httpx2.ReadTimeout("lost"),
                httpx2.Response(200, json={"paging": {"total": total}, "data": data}),
            ]
        )
        with pytest.raises(UncertainPayment):
            await gateway.charge(attempt, card, email=EMAIL)
        assert [r.method for r in requests_sent] == ["GET", "POST", "GET"]


@pytest.mark.anyio
class TestReconcile:
    @pytest.mark.parametrize(
        "change",
        [
            {"amount": "9.99"},
            {"payment_method": {"type": "debit_card", "id": "visa"}},
            {"payment_method": {"type": "credit_card", "id": "master"}},
        ],
    )
    async def test_wrong_transaction(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        change: dict[str, object],
    ) -> None:
        order["transactions"]["payments"][0].update(change)
        responses.append(httpx2.Response(200, json=order))
        with pytest.raises(UncertainPayment):
            await gateway.reconcile(attempt, order_id="ORD123")

    @pytest.mark.parametrize(
        "change",
        [
            {"paid_amount": "9.99"},
            {"status": "processing", "status_detail": "in_process"},
            {"status_detail": "partially_refunded"},
        ],
    )
    async def test_accredited_order_without_full_capture(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        change: dict[str, object],
    ) -> None:
        order["transactions"]["payments"][0].update(change)
        responses.append(httpx2.Response(200, json=order))
        result = await gateway.reconcile(attempt, order_id="ORD123")
        assert result.state == State.unknown

    @pytest.mark.parametrize(
        "change",
        [
            {"user_id": "999"},
            {"integration_data": {"application_id": "999"}},
            {"id": "ORD999"},
            {"live_mode": True},
            {"external_reference": "other"},
            {"total_amount": "10.02"},
            {"currency_id": "USD"},
            {"currency": "USD"},
            {"currency": None},
            {"country_code": "ARG"},
            {"transactions": {"payments": []}},
        ],
    )
    async def test_mismatch(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        change: dict[str, object],
    ) -> None:
        responses.append(httpx2.Response(200, json=order | change))
        with pytest.raises(UncertainPayment):
            await gateway.reconcile(attempt, order_id="ORD123")

    @pytest.mark.parametrize(
        ("status", "detail", "expected"),
        [
            ("processing", "in_process", State.pending),
            ("action_required", "waiting_capture", State.action_required),
            ("action_required", "waiting_retry", State.pending),
            ("failed", "rejected_by_issuer", State.declined),
            ("canceled", "expired", State.expired),
            ("processed", "partially_refunded", State.reversed),
            ("new", "accredited", State.unknown),
        ],
    )
    async def test_not_paid(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        status: str,
        detail: str,
        expected: State,
    ) -> None:
        order.update(status=status, status_detail=detail, total_paid_amount="0")
        order["transactions"]["payments"][0].update(
            status=status, status_detail=detail, paid_amount="0"
        )
        responses.append(httpx2.Response(200, json=order))
        assert (await gateway.reconcile(attempt, order_id="ORD123")).state == expected


class TestCardToken:
    def test_no_raw_card_fields(self, card: CardToken) -> None:
        with pytest.raises(ValidationError) as exc:
            CardToken.model_validate(
                {"token": "a" * 32, "payment_method_id": "visa", "cvv": "private"}
            )
        assert "private" not in str(exc.value)
        assert "a" * 32 not in repr(card)
        assert "token" not in card.model_dump()
