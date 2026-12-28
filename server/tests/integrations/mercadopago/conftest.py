from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx2
import pytest
from pydantic import SecretStr

from polar.integrations.mercadopago.client import MercadoPagoClient
from polar.integrations.mercadopago.schemas import (
    Account,
    Attempt,
    CardToken,
    Credentials,
)


@pytest.fixture
def mp_account() -> Account:
    return Account(seller_id="123", application_id="456", live_mode=False)


@pytest.fixture
def credentials(mp_account: Account) -> Credentials:
    return Credentials(account=mp_account, access_token=SecretStr("APP_USR-sandbox"))


@pytest.fixture
def attempt(mp_account: Account) -> Attempt:
    return Attempt(
        id=UUID("f4704d7e-1a3c-4572-a10b-5ee451d29480"),
        account=mp_account,
        created_at=datetime(2026, 12, 15, 13, tzinfo=UTC),
        amount=1001,
        currency="brl",
        payment_method_id="visa",
    )


@pytest.fixture
def card() -> CardToken:
    return CardToken(token=SecretStr("a" * 32), payment_method_id="visa")


@pytest.fixture
def order(attempt: Attempt) -> dict[str, Any]:
    return {
        "id": "ORD123",
        "type": "online",
        "user_id": "123",
        "integration_data": {"application_id": "456"},
        "country_code": "BRA",
        "currency": "BRL",
        "external_reference": str(attempt.id),
        "status": "processed",
        "status_detail": "accredited",
        "total_amount": "10.01",
        "total_paid_amount": "10.01",
        "transactions": {
            "payments": [
                {
                    "id": "PAY123",
                    "status": "processed",
                    "status_detail": "accredited",
                    "amount": "10.01",
                    "paid_amount": "10.01",
                    "payment_method": {
                        "id": "visa",
                        "type": "credit_card",
                        "token": "secret",
                    },
                }
            ]
        },
    }


@pytest.fixture
def requests_sent() -> list[httpx2.Request]:
    return []


@pytest.fixture
def responses() -> list[httpx2.Response | httpx2.RequestError]:
    return [
        httpx2.Response(200, json={"id": 123, "site_id": "MLB", "tags": ["test_user"]})
    ]


@pytest.fixture
def gateway(
    credentials: Credentials,
    requests_sent: list[httpx2.Request],
    responses: list[httpx2.Response | httpx2.RequestError],
) -> MercadoPagoClient:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "api.mercadopago.com"
        assert request.headers["authorization"] == "Bearer APP_USR-sandbox"
        requests_sent.append(request)
        response = responses.pop(0)
        if isinstance(response, httpx2.RequestError):
            raise response
        return response

    return MercadoPagoClient(credentials, transport=httpx2.MockTransport(handle))
