from typing import Any
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr

from polar.integrations.pagarme.schemas import Account, Attempt, Credentials, SavedCard


@pytest.fixture
def credentials() -> Credentials:
    return Credentials(
        account=Account(id="acc_A", environment="sandbox"),
        mode="gateway",
        secret_key=SecretStr("sk_test_secret"),
        public_key="pk_test_public",
    )


@pytest.fixture
def attempt(credentials: Credentials) -> Attempt:
    return Attempt(
        id=uuid4(),
        amount=1250,
        currency="BRL",
        card=SavedCard(
            account=credentials.account, customer_id="cus_A", card_id="card_A"
        ),
    )


@pytest.fixture
def order(attempt: Attempt) -> dict[str, Any]:
    return {
        "id": "or_A",
        "code": str(attempt.id),
        "amount": 1250,
        "currency": "BRL",
        "closed": True,
        "status": "paid",
        "customer": {"id": "cus_A"},
        "charges": [{"id": "ch_A"}],
    }


@pytest.fixture
def charge(attempt: Attempt) -> dict[str, Any]:
    return {
        "id": "ch_A",
        "code": str(attempt.id),
        "amount": 1250,
        "paid_amount": 1250,
        "currency": "BRL",
        "payment_method": "credit_card",
        "customer": {"id": "cus_A"},
        "status": "paid",
        "last_transaction": {
            "transaction_type": "credit_card",
            "amount": 1250,
            "success": True,
            "status": "captured",
            "card": {"id": "card_A"},
        },
    }


@pytest.fixture
def routes(order: dict[str, Any], charge: dict[str, Any]) -> dict[str, Any]:
    return {
        "GET /hooks": {"data": [{"account": {"id": "acc_A"}}]},
        "GET /customers/cus_A": {"id": "cus_A", "name": "Test Buyer"},
        "GET /customers/cus_A/cards/card_A": {
            "id": "card_A",
            "customer": {"id": "cus_A"},
            "type": "credit",
            "status": "active",
        },
        "POST /orders": order,
        "GET /orders": {"data": [order], "paging": {"total": 1}},
        "GET /orders/or_A": order,
        "GET /charges/ch_A": charge,
    }


@pytest.fixture
def requests() -> list[httpx2.Request]:
    return []


@pytest.fixture
def transport(
    routes: dict[str, Any], requests: list[httpx2.Request]
) -> httpx2.MockTransport:
    def handle(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        assert request.url.host == "api.pagar.me"
        assert request.url.path.startswith("/core/v5/")
        path = request.url.path.removeprefix("/core/v5")
        result = routes[f"{request.method} {path}"]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx2.Response):
            return result
        return httpx2.Response(200, json=result)

    return httpx2.MockTransport(handle)
