import base64
import hmac
import json
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from starlette.datastructures import Headers, QueryParams

from polar.exceptions import BadRequest, PolarError
from polar.integrations.abacatepay.client import AbacatePayClient, VerificationError
from polar.integrations.abacatepay.schemas import ChargeStatus, Store
from polar.integrations.abacatepay.webhooks import PUBLIC_KEY, authenticate_webhook

from .fixtures import ATTEMPT, PAYMENT, STORE, success

SECRET = SecretStr("test-secret-for-this-store-only-1234")
BODY = json.dumps(
    {
        "id": "log_test",
        "apiVersion": 2,
        "devMode": True,
        "event": "transparent.completed",
        "data": {
            "transparent": {
                "id": "card_test",
                "devMode": True,
                "amount": 4700,
                "status": "APPROVED",
                "metadata": ATTEMPT.metadata,
                "cardToken": "never_trust_this",
            },
            "payerInformation": {"method": "CARD"},
        },
    }
).encode()


def signed_headers(body: bytes) -> Headers:
    return Headers(
        {
            "X-Webhook-Secret": SECRET.get_secret_value(),
            "X-Webhook-Signature": base64.b64encode(
                hmac.digest(PUBLIC_KEY, body, "sha256")
            ).decode(),
        }
    )


class TestAuthenticateWebhook:
    @pytest.mark.parametrize("source", ["header", "query", "both"])
    def test_authenticated_delivery(self, source: str) -> None:
        headers = signed_headers(BODY).mutablecopy()
        if source == "query":
            del headers["X-Webhook-Secret"]
        query = (
            QueryParams(webhookSecret=SECRET.get_secret_value())
            if source != "header"
            else QueryParams()
        )
        event = authenticate_webhook(
            BODY, headers=headers, query=query, secret=SECRET, store=STORE
        )
        assert event.delivery.id == "log_test"
        assert event.delivery.event == "transparent.completed"
        assert "never_trust_this" not in event.delivery.model_dump_json()

    @pytest.mark.parametrize(
        "failure",
        [
            "missing",
            "wrong",
            "duplicate",
            "repeated_query",
            "conflict",
            "tamper",
            "duplicate_signature",
            "unsigned",
        ],
    )
    def test_rejects_invalid_proofs(self, failure: str) -> None:
        headers = signed_headers(BODY).mutablecopy()
        query = QueryParams()
        body = BODY
        match failure:
            case "missing":
                del headers["X-Webhook-Secret"]
            case "wrong":
                headers["X-Webhook-Secret"] = "wrong"
            case "duplicate":
                headers.append("X-Webhook-Secret", SECRET.get_secret_value())
            case "repeated_query":
                query = QueryParams([("webhookSecret", SECRET.get_secret_value())] * 2)
            case "conflict":
                query = QueryParams(webhookSecret="wrong")
            case "tamper":
                body += b" "
            case "duplicate_signature":
                headers.append("X-Webhook-Signature", headers["X-Webhook-Signature"])
            case "unsigned":
                del headers["X-Webhook-Signature"]
        with pytest.raises(PolarError) as exc:
            authenticate_webhook(
                body, headers=headers, query=query, secret=SECRET, store=STORE
            )
        assert exc.value.status_code == 401

    @pytest.mark.parametrize(
        "body",
        [BODY.replace(b"CARD", b"PIX"), BODY.replace(b"true", b"false"), b"not json"],
    )
    def test_invalid_card_event(self, body: bytes) -> None:
        with pytest.raises(BadRequest):
            authenticate_webhook(
                body,
                headers=signed_headers(body),
                query=QueryParams(),
                secret=SECRET,
                store=STORE,
            )


@pytest.mark.anyio
class TestVerifyWebhook:
    async def test_api_is_authoritative_even_on_replay(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        event = authenticate_webhook(
            BODY,
            headers=signed_headers(BODY),
            query=QueryParams(),
            secret=SECRET,
            store=STORE,
        )
        attempt = ATTEMPT.model_copy(update={"renewal_consent": True})
        api.side_effect = [success(PAYMENT), success({**PAYMENT, "status": "REFUNDED"})]
        first = await gateway.reconcile(attempt, notification=event)
        assert first.saved_card is not None
        assert first.saved_card.token.get_secret_value() == "dev_card_4242"
        replay = await gateway.reconcile(attempt, notification=event)
        assert replay.status == ChargeStatus.refunded
        for call in api.call_args_list:
            request = call.args[0]
            assert request.method == "GET"
            assert request.url.path == "/v2/transparents/get"
            assert request.url.params["id"] == "card_test"

    @pytest.mark.parametrize("mismatch", ["store", "amount", "id"])
    async def test_mismatched_event(
        self, gateway: AbacatePayClient, api: Mock, mismatch: str
    ) -> None:
        event = authenticate_webhook(
            BODY,
            headers=signed_headers(BODY),
            query=QueryParams(),
            secret=SECRET,
            store=Store(id="store_other", dev_mode=True)
            if mismatch == "store"
            else STORE,
        )
        attempt = (
            ATTEMPT.model_copy(update={"amount": 100})
            if mismatch == "amount"
            else ATTEMPT
        )
        with pytest.raises(VerificationError):
            await gateway.reconcile(
                attempt,
                charge_id="card_other" if mismatch == "id" else None,
                notification=event,
            )
        api.assert_not_called()
