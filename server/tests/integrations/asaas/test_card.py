import json
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr

from polar.integrations.asaas.card import AsaasAccountKey, AsaasCards
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL, AsaasClientError
from polar.models.asaas_connection import AsaasEnvironment


@pytest.mark.anyio
class TestChargeToken:
    @pytest.mark.parametrize(
        "scenario", ["success", "timeout", "existing", "wrong_customer"]
    )
    async def test_charge(
        self, scenario: str, http_mocks: dict[tuple[str, str], Mock]
    ) -> None:
        reference = uuid4()
        org = uuid4()
        cards = AsaasCards(
            org, AsaasAccountKey(org, "$aact_hmlg_test", AsaasEnvironment.sandbox)
        )
        payment = {
            "id": "pay_test",
            "externalReference": str(reference),
            "billingType": "CREDIT_CARD",
            "value": 29.90,
            "customer": "cus_other" if scenario == "wrong_customer" else "cus_test",
            "status": "CONFIRMED",
            "deleted": False,
        }
        matches = [payment] if scenario in {"existing", "wrong_customer"} else []
        url = f"{SANDBOX_API_BASE_URL}/payments"
        http_mocks["GET", url] = Mock(
            return_value=httpx2.Response(
                200, json={"totalCount": len(matches), "data": matches}
            )
        )
        post = http_mocks["POST", url] = Mock(
            return_value=httpx2.Response(200, json=payment),
            side_effect=httpx2.ReadTimeout("timeout")
            if scenario == "timeout"
            else None,
        )
        async with cards.client:
            attempt = cards.charge_token(
                reference=reference,
                customer_id="cus_test",
                amount=2990,
                token=SecretStr("test-token"),
                ip_address="192.0.2.4",
            )
            if scenario == "wrong_customer":
                with pytest.raises(AsaasClientError):
                    await attempt
                post.assert_not_called()
                return
            result = await attempt
        if scenario == "timeout":
            assert result is None
        else:
            assert result is not None
            assert result.id == "pay_test"
        if matches:
            post.assert_not_called()
            return
        post.assert_called_once()
        body = json.loads(post.call_args.args[0].content)
        assert body["creditCardToken"] == "test-token"
        assert "creditCard" not in body
        assert "creditCardHolderInfo" not in body
        assert body["remoteIp"] == "192.0.2.4"
        assert body["externalReference"] == str(reference)
        assert body["customer"] == "cus_test"
        assert body["value"] == 29.9
