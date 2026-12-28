from collections.abc import AsyncIterator
from unittest.mock import Mock

import httpx2
import pytest
from pydantic import SecretStr

from polar.integrations.abacatepay.client import AbacatePayClient

from .fixtures import STORE, success


@pytest.fixture
def api() -> Mock:
    return Mock()


@pytest.fixture
async def gateway(api: Mock) -> AsyncIterator[AbacatePayClient]:
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.url.host == "api.abacatepay.com"
        assert request.url.scheme == "https"
        assert request.headers["Authorization"] == "Bearer abc_dev_test"
        if request.url.path == "/v2/stores/get":
            assert request.method == "GET"
            return success({"id": STORE.id, "name": "Loja Teste"})
        return api(request)

    client = AbacatePayClient(
        SecretStr("abc_dev_test"), dev_mode=True, transport=httpx2.MockTransport(handle)
    )
    try:
        yield client
    finally:
        await client.aclose()
