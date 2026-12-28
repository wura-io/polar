import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture

from polar.integrations.stripe.service import (
    FX_QUOTES_API_VERSION,
    SHARED_PAYMENT_TOKENS_API_VERSION,
)
from polar.integrations.stripe.service import stripe as stripe_service


@pytest.mark.anyio
class TestGetSharedPaymentGrantedToken:
    async def test_valid(self, mocker: MockerFixture) -> None:
        fetch = mocker.patch(
            "polar.integrations.stripe.service.stripe_client.raw_request_async",
            new_callable=AsyncMock,
            return_value=MagicMock(body=json.dumps({"id": "spt_123"})),
        )

        granted_token = await stripe_service.get_shared_payment_granted_token("spt_123")

        assert granted_token == {"id": "spt_123"}
        fetch.assert_awaited_once_with(
            "get",
            "/v1/shared_payment/granted_tokens/spt_123",
            stripe_version=SHARED_PAYMENT_TOKENS_API_VERSION,
        )


@pytest.mark.anyio
class TestGetUsdBaseRates:
    async def test_valid(self, mocker: MockerFixture) -> None:
        fetch = mocker.patch(
            "polar.integrations.stripe.service.stripe_client.raw_request_async",
            new_callable=AsyncMock,
            return_value=MagicMock(
                body=json.dumps(
                    {"rates": {"eur": {"rate_details": {"base_rate": 1.14738}}}}
                )
            ),
        )

        rates = await stripe_service.get_usd_base_rates(["EUR"])

        assert rates == {"eur": 1.14738}
        fetch.assert_awaited_once_with(
            "post",
            "/v1/fx_quotes",
            to_currency="usd",
            from_currencies=["eur"],
            lock_duration="none",
            stripe_version=FX_QUOTES_API_VERSION,
        )
