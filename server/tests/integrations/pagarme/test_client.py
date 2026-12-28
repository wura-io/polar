import json
from base64 import b64decode
from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from polar.exceptions import BadRequest
from polar.integrations.pagarme.client import OutcomeUnknown, connect
from polar.integrations.pagarme.reconciliation import Mismatch
from polar.integrations.pagarme.schemas import (
    Account,
    Attempt,
    BillingAddress,
    CardToken,
    Credentials,
    CustomerRef,
    SavedCard,
)


@pytest.mark.anyio
class TestConnect:
    async def test_read_only_basic_auth(
        self,
        credentials: Credentials,
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        async with connect(credentials, transport=transport):
            pass
        (request,) = requests
        assert request.method == "GET"
        assert str(request.url) == "https://api.pagar.me/core/v5/hooks?size=1"
        scheme, value = request.headers["Authorization"].split()
        assert scheme == "Basic"
        assert b64decode(value) == b"sk_test_secret:"
        assert credentials.tokenization_url == (
            "https://api.pagar.me/core/v5/tokens?appId=pk_test_public"
        )
        assert "sk_test_secret" not in repr(credentials)

    @pytest.mark.parametrize(
        "response",
        [
            httpx2.Response(401, text="private information"),
            httpx2.Response(403),
            {"data": []},
            {"data": [{"account": {"id": "acc_B"}}]},
        ],
    )
    async def test_unverified_account(
        self,
        credentials: Credentials,
        routes: dict[str, Any],
        transport: httpx2.MockTransport,
        response: object,
    ) -> None:
        routes["GET /hooks"] = response
        with pytest.raises((BadRequest, Mismatch)) as error:
            async with connect(credentials, transport=transport):
                pytest.fail("Unverified account")
        assert "private information" not in str(error.value)

    @pytest.mark.parametrize(
        ("secret", "public"),
        [("sk_live_fake", "pk_test_fake"), ("sk_test_fake", "pk_live_fake")],
    )
    async def test_mixed_environments(
        self, credentials: Credentials, secret: str, public: str
    ) -> None:
        with pytest.raises(BadRequest):
            Credentials(
                account=credentials.account,
                mode="psp",
                secret_key=SecretStr(secret),
                public_key=public,
            )


@pytest.mark.anyio
class TestSaveCard:
    async def test_wallet_token(
        self,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        routes["POST /customers/cus_A/cards"] = routes[
            "GET /customers/cus_A/cards/card_A"
        ]
        token = CardToken.model_validate({"token": "token_A"})
        address = BillingAddress(
            line_1="1, Rua Teste",
            zip_code="01001000",
            city="Sao Paulo",
            state="SP",
            country="BR",
        )
        async with connect(credentials, transport=transport) as client:
            saved = await client.save_card(CustomerRef(id="cus_A"), token, address)
        assert saved == attempt.card
        assert "token_A" not in repr(token)
        assert "card_A" not in repr(saved)
        assert json.loads(requests[-1].content) == {
            "token": "token_A",
            "billing_address": address.model_dump(exclude_none=True),
        }

    @pytest.mark.parametrize(
        "data",
        [
            {"token": "card_A"},
            {"token": "token_A", "cvv": "private"},
            {"number": "private"},
        ],
    )
    async def test_reject_card_fields(self, data: dict[str, str]) -> None:
        with pytest.raises(BadRequest) as error:
            CardToken.model_validate(data)
        assert "private" not in str(error.value)


@pytest.mark.anyio
class TestSubmit:
    @pytest.mark.parametrize(
        "lost_response",
        [
            httpx2.ReadTimeout("response lost"),
            httpx2.Response(409),
            httpx2.Response(500),
            httpx2.Response(200, text="truncated"),
        ],
    )
    async def test_recover_without_second_debit(
        self,
        lost_response: Exception | httpx2.Response,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        routes["POST /orders"] = lost_response
        async with connect(credentials, transport=transport) as client:
            payment = await client.submit(attempt)
        assert payment.status == "paid"
        assert payment.charge_id == "ch_A"
        (submit,) = [r for r in requests if r.method == "POST"]
        assert submit.headers["Idempotency-Key"] == str(attempt.id)
        body = json.loads(submit.content)
        assert body["code"] == str(attempt.id)
        assert body["customer_id"] == "cus_A"
        assert body["items"][0]["amount"] == 1250
        assert body["payments"] == [
            {
                "payment_method": "credit_card",
                "credit_card": {
                    "card_id": "card_A",
                    "installments": 1,
                    "operation_type": "auth_and_capture",
                    "auto_recovery": False,
                },
            }
        ]
        assert requests[-3].url.params["code"] == str(attempt.id)
        assert requests[-1].url.path == "/core/v5/charges/ch_A"

    async def test_not_yet_visible(
        self,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        routes["POST /orders"] = httpx2.ReadTimeout("response lost")
        found = routes["GET /orders"]
        routes["GET /orders"] = {"data": [], "paging": {"total": 0}}
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(OutcomeUnknown):
                await client.submit(attempt)
            routes["GET /orders"] = found
            assert (await client.reconcile(attempt)).status == "paid"
        assert sum(r.method == "POST" for r in requests) == 1

    async def test_ambiguous_match(
        self,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        transport: httpx2.MockTransport,
    ) -> None:
        routes["GET /orders"]["paging"]["total"] = 2
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(Mismatch):
                await client.reconcile(attempt)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("amount", 0),
            ("amount", 12.5),
            ("currency", "USD"),
            ("recurrence_cycle", "other"),
        ],
    )
    async def test_invalid_order(
        self, attempt: Attempt, field: str, value: object
    ) -> None:
        with pytest.raises(ValidationError):
            Attempt.model_validate({**attempt.model_dump(), field: value})

    async def test_wrong_account(
        self,
        credentials: Credentials,
        attempt: Attempt,
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        other = SavedCard(
            account=Account(id="acc_B", environment="sandbox"),
            customer_id="cus_A",
            card_id="card_A",
        )
        foreign = attempt.model_copy(update={"card": other})
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(Mismatch):
                await client.submit(foreign)
            with pytest.raises(Mismatch):
                await client.reconcile(foreign)
        assert len(requests) == 1

    @pytest.mark.parametrize(
        "change", [{"customer": {"id": "cus_B"}}, {"id": "card_B"}]
    )
    async def test_mismatched_wallet(
        self,
        credentials: Credentials,
        attempt: Attempt,
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
        change: dict[str, object],
    ) -> None:
        routes["GET /customers/cus_A/cards/card_A"].update(change)
        async with connect(credentials, transport=transport) as client:
            with pytest.raises(Mismatch):
                await client.submit(attempt)
        assert all(r.method == "GET" for r in requests)

    async def test_psp_requires_complete_customer(
        self,
        credentials: Credentials,
        attempt: Attempt,
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        psp = credentials.model_copy(update={"mode": "psp"})
        async with connect(psp, transport=transport) as client:
            with pytest.raises(BadRequest, match="PSP"):
                await client.submit(attempt)
        assert all(r.method == "GET" for r in requests)


@pytest.mark.anyio
class TestRecurrence:
    @pytest.mark.parametrize("mode", ["psp", "gateway"])
    async def test_first_then_off_session(
        self,
        mode: str,
        credentials: Credentials,
        attempt: Attempt,
        order: dict[str, Any],
        charge: dict[str, Any],
        routes: dict[str, Any],
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        if mode == "psp":
            routes["GET /customers/cus_A"].update(
                email="buyer@example.com",
                document="00000000000",
                type="individual",
                address={
                    "line_1": "1, Rua Teste",
                    "city": "Sao Paulo",
                    "state": "SP",
                    "country": "BR",
                    "zip_code": "01001000",
                },
                phones={
                    "mobile_phone": {
                        "country_code": "55",
                        "area_code": "11",
                        "number": "900000000",
                    }
                },
            )
        first = attempt.model_copy(update={"recurrence_cycle": "first"})
        charge["recurrence_cycle"] = "first"
        async with connect(
            credentials.model_copy(update={"mode": mode}), transport=transport
        ) as client:
            initial = await client.submit(first)
            assert initial.status == "paid"
            assert initial.origin is not None
            renewal = Attempt(
                id=uuid4(),
                amount=1250,
                currency="BRL",
                card=attempt.card,
                recurrence_cycle="subsequent",
                origin=initial.origin,
            )
            order.update(
                id="or_B",
                code=str(renewal.id),
                charges=[
                    {
                        "id": "ch_B",
                        "recurrence_cycle": "subsequent",
                        "payment_origin": {"charge_id": "ch_A"},
                    }
                ],
            )
            charge.pop("recurrence_cycle")
            charge.update(id="ch_B", code=str(renewal.id))
            routes["GET /orders/or_B"] = order
            routes["GET /charges/ch_B"] = charge
            result = await client.submit(renewal)
            charge["payment_origin"] = {"charge_id": "ch_wrong"}
            routes["GET /orders"] = {"data": [order], "paging": {"total": 1}}
            with pytest.raises(Mismatch):
                await client.reconcile(renewal)
        assert result.status == "paid"
        assert result.origin == initial.origin
        posts = [r for r in requests if r.method == "POST"]
        assert [r.headers["Idempotency-Key"] for r in posts] == [
            str(first.id),
            str(renewal.id),
        ]
        first_card, subsequent = [
            json.loads(r.content)["payments"][0]["credit_card"] for r in posts
        ]
        assert first_card["recurrence_cycle"] == "first"
        assert "payment_origin" not in first_card
        assert subsequent == {
            "card_id": "card_A",
            "operation_type": "auth_and_capture",
            "installments": 1,
            "auto_recovery": False,
            "recurrence_cycle": "subsequent",
            "recurrence_model": "subscription",
            "payment_origin": {"charge_id": "ch_A"},
        }

    @pytest.mark.parametrize("change", [None, {"amount": 1500}, {"card_id": "card_B"}])
    async def test_missing_or_changed_origin(
        self, attempt: Attempt, change: dict[str, Any] | None
    ) -> None:
        data = attempt.model_dump()
        data["recurrence_cycle"] = "subsequent"
        if change:
            data["origin"] = {
                "charge_id": "ch_A",
                "amount": change.get("amount", 1250),
                "card": {**data["card"], "card_id": change.get("card_id", "card_A")},
            }
        with pytest.raises(BadRequest):
            Attempt.model_validate(data)
