import json
from typing import Any

import httpx2
import pytest
import time_machine
from pydantic import SecretStr
from starlette.datastructures import Headers, QueryParams

from polar.integrations.mercadopago.client import MercadoPagoClient
from polar.integrations.mercadopago.schemas import Account, Attempt, State
from polar.integrations.mercadopago.webhooks import (
    InvalidWebhook,
    OrderEvent,
    ProfileEvent,
    verify_webhook,
)

SECRET = SecretStr("test-secret")
SIGNATURE = "ts=1797339600000,v1=55b5d0d22c2eb11d93e42bd760933b50da08a9f53c48998a397a9bf46f156952"
HEADERS = Headers({"x-request-id": "test-request", "x-signature": SIGNATURE})
QUERY = QueryParams("data.id=ORD123&type=order")
EVENT = {
    "action": "order.processed",
    "type": "order",
    "application_id": "456",
    "user_id": "123",
    "live_mode": False,
    "data": {"id": "ORD123", "version": 2, "status": "processed"},
}


@pytest.mark.time_machine(1797339600, tick=False)
class TestVerifyWebhook:
    @pytest.mark.anyio
    async def test_replayed_order_uses_current_status(
        self,
        gateway: MercadoPagoClient,
        attempt: Attempt,
        order: dict[str, Any],
        responses: list[httpx2.Response | httpx2.RequestError],
        requests_sent: list[httpx2.Request],
    ) -> None:
        order.update(status="refunded", status_detail="refunded")
        for version in [2, 2, 1]:
            body = json.dumps(
                EVENT
                | {"data": {"id": "ORD123", "version": version, "status": "processed"}}
            ).encode()
            event = verify_webhook(attempt.account, SECRET, HEADERS, QUERY, body)
            assert isinstance(event, OrderEvent)
            assert event.data.version == version
            responses.append(httpx2.Response(200, json=order))
            result = await gateway.reconcile(attempt, order_id=event.data.id)
            assert result.state == State.reversed
        assert all(r.method == "GET" for r in requests_sent)

    def test_profile(self, mp_account: Account) -> None:
        headers = Headers(
            {
                "x-request-id": "test-request",
                "x-signature": "ts=1797339600,v1=1987e7df2b1ffbfcfda817539d19fc8466e82bd247e0b639056d03efd979da55",
            }
        )
        body = json.dumps(
            {
                "id": "profileabc",
                "type": "payment_profile",
                "action": "payment_profile.updated",
                "version": 3,
                "live_mode": False,
                "collector_id": "123",
                "application_id": "456",
                "data": {"status": "ready"},
            }
        ).encode()
        event = verify_webhook(
            mp_account, SECRET, headers, QueryParams("data.id=profileabc"), body
        )
        assert isinstance(event, ProfileEvent)
        assert event.id == "profileabc"
        assert event.version == 3

    @pytest.mark.parametrize(
        "change",
        [
            {"user_id": "999"},
            {"application_id": "789"},
            {"live_mode": True},
            {"type": "payment"},
            {"data": {"id": "ORD999", "version": 2}},
        ],
    )
    def test_wrong_envelope(
        self, mp_account: Account, change: dict[str, object]
    ) -> None:
        with pytest.raises(InvalidWebhook):
            verify_webhook(
                mp_account, SECRET, HEADERS, QUERY, json.dumps(EVENT | change).encode()
            )

    @pytest.mark.parametrize(
        ("headers", "query"),
        [
            (Headers(), QUERY),
            (Headers({"x-request-id": "other", "x-signature": SIGNATURE}), QUERY),
            (
                Headers(
                    {
                        "x-request-id": "test-request",
                        "x-signature": SIGNATURE + ",ts=1797339600000",
                    }
                ),
                QUERY,
            ),
            (Headers(raw=HEADERS.raw * 2), QUERY),
            (HEADERS, QueryParams("data.id=ORD123&data.id=ORD123")),
            (HEADERS, QueryParams("data.id=ORD456")),
        ],
    )
    def test_invalid_signature(
        self, mp_account: Account, headers: Headers, query: QueryParams
    ) -> None:
        with pytest.raises(InvalidWebhook):
            verify_webhook(
                mp_account, SECRET, headers, query, json.dumps(EVENT).encode()
            )

    @time_machine.travel(1797339901, tick=False)
    def test_stale_signature(self, mp_account: Account) -> None:
        with pytest.raises(InvalidWebhook):
            verify_webhook(
                mp_account, SECRET, HEADERS, QUERY, json.dumps(EVENT).encode()
            )
