import pytest
from fastapi import HTTPException
from httpx2 import AsyncClient
from starlette.requests import Request

from polar.integrations.stripe.endpoints import (
    WebhookEventGetter,
)


@pytest.mark.anyio
class TestStripeConnectRefresh:
    @pytest.mark.parametrize(
        "path", ["/dashboard/acme/finance/account", "https://example.org/redirect"]
    )
    async def test_no_account_onboarding_redirect(
        self, client: AsyncClient, path: str
    ) -> None:
        response = await client.get(
            "/v1/integrations/stripe/refresh", params={"return_path": path}
        )
        assert response.status_code == 404
        assert "location" not in response.headers


@pytest.mark.anyio
class TestWebhookAccountRisk:
    async def test_account_risk_webhook_removed(self, client: AsyncClient) -> None:
        response = await client.post(
            "/v1/integrations/stripe/webhook-account-risk",
            headers={"Stripe-Signature": "t=1,v1=forged"},
            content=b"{}",
        )

        assert response.status_code == 404


def _request_without_signature() -> Request:
    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"{}", "more_body": False}

    return Request({"type": "http", "headers": []}, receive)


@pytest.mark.anyio
class TestWebhookEventGetter:
    async def test_empty_secret_returns_404(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await WebhookEventGetter("")(_request_without_signature())
        assert exc_info.value.status_code == 404

    async def test_missing_signature_header_returns_400(self) -> None:
        with pytest.raises(HTTPException) as exc_info:
            await WebhookEventGetter("whsec_test")(_request_without_signature())
        assert exc_info.value.status_code == 400


THIN_EVENT = {
    "id": "evt_test",
    "object": "v2.core.event",
    "type": "v2.signals.account_signal.fraudulent_merchant_ready",
    "created": "2026-01-01T00:00:00.000Z",
    "livemode": False,
    "related_object": {
        "id": "acctsig_test",
        "type": "v2.signals.account_signal",
        "url": "/v2/signals/account_signals/acctsig_test",
    },
}
