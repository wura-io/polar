from unittest.mock import AsyncMock, Mock

import httpx2
import pytest

from polar.integrations.abacatepay.client import (
    AbacatePayClient,
    UncertainCharge,
    VerificationError,
)
from polar.integrations.abacatepay.schemas import ChargeStatus

from .fixtures import ACCESS, ATTEMPT, CUSTOMER, PAYMENT, TOKEN, page, success


@pytest.mark.anyio
class TestReconciliation:
    async def test_lost_response_and_worker_redelivery(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        attempt = ATTEMPT.model_copy(update={"renewal_consent": True})
        claim = AsyncMock(side_effect=[True, False])
        listing = {"id": "card_test", "metadata": attempt.metadata}
        api.side_effect = [
            httpx2.ReadTimeout("response lost"),
            page({"id": "card_other", "metadata": {}}, cursor="next_page"),
            page(listing),
            success(PAYMENT),
            page(listing),
            success({**PAYMENT, "status": "PAID"}),
        ]

        first = await gateway.charge(
            attempt, CUSTOMER, TOKEN, access=ACCESS, claim=claim
        )
        replay = await gateway.charge(
            attempt, CUSTOMER, TOKEN, access=ACCESS, claim=claim
        )

        assert first.status == ChargeStatus.approved
        assert replay.status == ChargeStatus.paid
        assert first.id == replay.id == "card_test"
        assert first.saved_card is not None
        assert first.saved_card.token.get_secret_value() == "dev_card_4242"
        requests = [call.args[0] for call in api.call_args_list]
        assert [(req.method, req.url.path) for req in requests] == [
            ("POST", "/v2/transparents/create"),
            ("GET", "/v2/transparents/list"),
            ("GET", "/v2/transparents/list"),
            ("GET", "/v2/transparents/get"),
            ("GET", "/v2/transparents/list"),
            ("GET", "/v2/transparents/get"),
        ]
        assert dict(requests[1].url.params) == {
            "method": "CARD",
            "startDate": "2026-10-11",
        }
        assert requests[2].url.params["after"] == "next_page"
        assert dict(requests[3].url.params) == {"id": "card_test"}

    @pytest.mark.parametrize(
        "failure",
        [
            httpx2.ReadTimeout("timeout"),
            httpx2.Response(502, text="bad response"),
            httpx2.Response(200, json={"success": True, "data": {}}),
            httpx2.Response(200, json={"success": False, "error": "unknown"}),
        ],
    )
    async def test_no_match_does_not_authorize_replacement(
        self, gateway: AbacatePayClient, api: Mock, failure: object
    ) -> None:
        api.side_effect = [failure, page(), page()]
        claim = AsyncMock(side_effect=[True, False])
        for _ in range(2):
            with pytest.raises(UncertainCharge):
                await gateway.charge(
                    ATTEMPT, CUSTOMER, TOKEN, access=ACCESS, claim=claim
                )
        assert [call.args[0].method for call in api.call_args_list] == [
            "POST",
            "GET",
            "GET",
        ]

    async def test_read_failure_after_timeout_is_not_a_decline(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.side_effect = [
            httpx2.ReadTimeout("response lost"),
            httpx2.Response(401, json={"error": "Insufficient permissions"}),
        ]
        with pytest.raises(UncertainCharge):
            await gateway.charge(
                ATTEMPT,
                CUSTOMER,
                TOKEN,
                access=ACCESS,
                claim=AsyncMock(return_value=True),
            )
        assert [call.args[0].method for call in api.call_args_list] == ["POST", "GET"]

    async def test_multiple_matches_across_pages(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.side_effect = [
            page(PAYMENT, cursor="more"),
            page({**PAYMENT, "id": "card_duplicate"}),
        ]
        with pytest.raises(VerificationError):
            await gateway.reconcile(ATTEMPT)
        assert api.call_count == 2

    async def test_incomplete_search_is_not_a_match(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.side_effect = [page(PAYMENT, cursor="loop"), page(cursor="loop")]
        with pytest.raises(UncertainCharge):
            await gateway.reconcile(ATTEMPT)

    @pytest.mark.parametrize(
        "change",
        [
            {"id": "card_wrong"},
            {"amount": 4701},
            {"amount": "4700"},
            {"currency": "USD"},
            {"method": "PIX"},
            {"devMode": False},
            {"metadata": {**ATTEMPT.metadata, "polarAttemptId": "wrong"}},
            {"metadata": {**ATTEMPT.metadata, "polarCustomerId": "wrong"}},
            {"status": "UNKNOWN"},
            {"cardToken": "ctok_not_reusable"},
        ],
    )
    async def test_mismatched_payment(
        self, gateway: AbacatePayClient, api: Mock, change: dict[str, object]
    ) -> None:
        api.return_value = success({**PAYMENT, **change})
        with pytest.raises(VerificationError) as exc:
            await gateway.reconcile(ATTEMPT, charge_id="card_test")
        assert "dev_card" not in str(exc.value)
