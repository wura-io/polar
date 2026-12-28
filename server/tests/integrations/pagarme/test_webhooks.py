import json
from base64 import b64encode
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from polar.exceptions import BadRequest, NotPermitted
from polar.integrations.pagarme.client import connect
from polar.integrations.pagarme.reconciliation import Mismatch
from polar.integrations.pagarme.schemas import Attempt, Credentials
from polar.integrations.pagarme.webhooks import authenticate

AUTH = "Basic " + b64encode(b"polar:test-secret").decode()
PASSWORD = SecretStr("test-secret")


@pytest.fixture
def delivery() -> dict[str, Any]:
    return {
        "id": "hook_A",
        "type": "charge.paid",
        "account": {"id": "acc_A"},
        "data": {"id": "ch_A", "status": "paid", "customer": {"name": "Private"}},
    }


class TestAuthenticate:
    @pytest.mark.parametrize("headers", [[], ["wrong"], [AUTH, AUTH], [AUTH, "other"]])
    def test_authenticate_before_parsing(
        self, credentials: Credentials, headers: list[str]
    ) -> None:
        with pytest.raises(NotPermitted):
            authenticate(
                b"invalid", headers, account=credentials.account, password=PASSWORD
            )

    def test_wrong_merchant(
        self, credentials: Credentials, delivery: dict[str, Any]
    ) -> None:
        delivery["account"]["id"] = "acc_B"
        with pytest.raises(NotPermitted):
            authenticate(
                json.dumps(delivery).encode(),
                [AUTH],
                account=credentials.account,
                password=PASSWORD,
            )

    def test_wrong_resource(
        self, credentials: Credentials, delivery: dict[str, Any]
    ) -> None:
        delivery["type"] = "order.paid"
        with pytest.raises(BadRequest):
            authenticate(
                json.dumps(delivery).encode(),
                [AUTH],
                account=credentials.account,
                password=PASSWORD,
            )


@pytest.mark.anyio
class TestReconcileNotification:
    async def test_replay_and_late_notification(
        self,
        credentials: Credentials,
        delivery: dict[str, Any],
        attempt: Attempt,
        requests: list[httpx2.Request],
        transport: httpx2.MockTransport,
    ) -> None:
        delivery["data"]["code"] = str(attempt.id)
        async with connect(credentials, transport=transport) as client:
            for event in (
                "charge.paid",
                "charge.paid",
                "charge.pending",
                "order.payment_failed",
            ):
                delivery["type"] = event
                if event.startswith("order."):
                    delivery["data"]["id"] = "or_A"
                notification = authenticate(
                    json.dumps(delivery).encode(),
                    [AUTH],
                    account=credentials.account,
                    password=PASSWORD,
                )
                assert "Private" not in notification.model_dump_json()
                assert notification.attempt_id == attempt.id
                result = await client.reconcile_notification(attempt, notification)
                assert result.status == "paid"
                assert result.charge_id == "ch_A"
        assert all(r.method == "GET" for r in requests)

    async def test_no_fulfillment_from_event_alone(
        self,
        credentials: Credentials,
        delivery: dict[str, Any],
        attempt: Attempt,
        order: dict[str, Any],
        charge: dict[str, Any],
        transport: httpx2.MockTransport,
    ) -> None:
        order["status"] = "pending"
        charge.update(status="processing", paid_amount=0, last_transaction=None)
        notification = authenticate(
            json.dumps(delivery).encode(),
            [AUTH],
            account=credentials.account,
            password=PASSWORD,
        )
        async with connect(credentials, transport=transport) as client:
            result = await client.reconcile_notification(attempt, notification)
            assert result.status == "pending"
            with pytest.raises(Mismatch):
                await client.reconcile_notification(
                    attempt, notification.model_copy(update={"resource_id": "ch_B"})
                )
