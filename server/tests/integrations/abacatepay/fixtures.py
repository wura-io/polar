from datetime import UTC, datetime
from uuid import UUID

import httpx2
from pydantic import SecretStr

from polar.integrations.abacatepay.schemas import (
    Attempt,
    BrowserToken,
    CardAccess,
    Customer,
    Store,
)

STORE = Store(id="store_test", dev_mode=True)
ACCESS = CardAccess(store=STORE, transparent=True, off_session=True)
ATTEMPT = Attempt(
    id=UUID("00000000-0000-4000-8000-000000000001"),
    store=STORE,
    customer_id=UUID("00000000-0000-4000-8000-000000000002"),
    created_at=datetime(2026, 10, 12, 1, tzinfo=UTC),
    amount=4700,
    currency="BRL",
)
CUSTOMER = Customer.model_validate(
    {
        "name": "Cliente Teste",
        "email": "teste@example.com",
        "taxId": "529.982.247-25",
        "cellphone": "11999999999",
    }
)
TOKEN = BrowserToken(token=SecretStr("ctok_test"))
PAYMENT = {
    "id": "card_test",
    "devMode": True,
    "status": "APPROVED",
    "amount": 4700,
    "currency": "BRL",
    "metadata": ATTEMPT.metadata,
    "cardToken": "dev_card_4242",
}


def success(data: object, **extra: object) -> httpx2.Response:
    return httpx2.Response(
        200, json={"success": True, "error": None, "data": data, **extra}
    )


def page(*entries: object, cursor: str | None = None) -> httpx2.Response:
    return success(entries, pagination={"hasMore": cursor is not None, "next": cursor})
