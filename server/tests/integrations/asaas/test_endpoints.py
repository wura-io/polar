from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from httpx2 import AsyncClient
from pydantic import SecretStr
from pytest_mock import MockerFixture

from polar.config import Environment, settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest
from polar.external_event.repository import ExternalEventRepository
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import ConnectionConflict, asaas_connection
from polar.models import Checkout, Organization, UserOrganization
from polar.models.external_event import ExternalEventSource
from polar.models.user_organization import OrganizationRole
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture

STATUS = f"{SANDBOX_API_BASE_URL}/myAccount/status"
KEY = "$aact_hmlg_test_first"
TOKEN = "webhook-test-token-" * 3
WEBHOOK_URL = "/v1/integrations/asaas/webhook"


@pytest.mark.anyio
class TestWebhook:
    async def test_authentication_and_account_scoped_replay(
        self,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        enqueue = mocker.patch("polar.external_event.service.enqueue_job")
        events = ExternalEventRepository.from_session(session)
        checkout_id = str(uuid4())
        connections = []
        for index, org in enumerate((organization, organization_second), start=1):
            account_id = uuid4()
            token = f"{TOKEN}{index}"
            http_mocks["GET", STATUS] = Mock(
                return_value=httpx2.Response(200, json={"id": str(account_id)})
            )
            await asaas_connection.update(
                session,
                org,
                PaymentProviderUpdate(
                    processor=PaymentProcessor.asaas,
                    api_key=SecretStr(KEY),
                    webhook_secret=SecretStr(token),
                ),
            )
            connection = await AsaasConnectionRepository.from_session(
                session
            ).get_by_account(asaas_connection.environment, account_id)
            assert connection is not None
            connections.append(connection)
        for index, connection in enumerate(connections, start=1):
            token = f"{TOKEN}{index}"
            payload = {
                "id": "evt_test&123",
                "account": {"id": str(connection.account_id)},
                "event": "PAYMENT_CONFIRMED",
                "payment": {
                    "id": "pay_test",
                    "externalReference": checkout_id,
                    "status": "CONFIRMED",
                    "customer": "untrusted",
                    "creditCard": {"creditCardToken": "not-for-storage"},
                },
            }
            for headers in ({}, {"asaas-access-token": f"{TOKEN}{3 - index}"}):
                response = await client.post(WEBHOOK_URL, headers=headers, json=payload)
                assert response.status_code == 403
                assert TOKEN not in response.text
            external_id = f"{connection.id}:evt_test&123"
            assert (
                await events.get_by_source_and_external_id(
                    ExternalEventSource.asaas, external_id
                )
                is None
            )
            for _ in range(2):
                response = await client.post(
                    WEBHOOK_URL, headers={"asaas-access-token": token}, json=payload
                )
                assert response.status_code == 200
            stored = await events.get_by_source_and_external_id(
                ExternalEventSource.asaas, external_id
            )
            assert stored is not None
            assert stored.data == {
                "event": "PAYMENT_CONFIRMED",
                "checkout_id": checkout_id,
                "payment_id": "pay_test",
                "connection_id": str(connection.id),
            }
            assert enqueue.call_count == index
            enqueue.assert_called_with("asaas.webhook.payment", stored.id, delay=None)

    async def test_invalid_payload_is_not_echoed(self, client: AsyncClient) -> None:
        response = await client.post(
            WEBHOOK_URL,
            headers={"asaas-access-token": TOKEN},
            json={
                "id": "evt_1",
                "account": {"id": "invalid"},
                "customer": "private-data",
            },
        )
        assert response.status_code == 400
        assert "private-data" not in response.text
        assert TOKEN not in response.text


@pytest.mark.anyio
@pytest.mark.auth
class TestPaymentProviders:
    async def test_manage(
        self,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        url = f"/v1/organizations/{organization.id}/payment-providers/"
        account_id = str(uuid4())
        status = http_mocks["GET", STATUS] = Mock(
            side_effect=lambda _: httpx2.Response(200, json={"id": account_id})
        )
        checked = await client.post(f"{url}asaas/test", json={"api_key": KEY})
        assert checked.status_code == 200
        assert checked.json()["account_suffix"] == account_id[-6:]
        assert (await client.get(url)).json()["processor"] == "stripe"
        response = await client.put(
            url, json={"processor": "asaas", "api_key": KEY, "webhook_secret": TOKEN}
        )
        assert response.status_code == 200
        assert response.json() == {
            "processor": "asaas",
            "environment": "sandbox",
            "account_suffix": account_id[-6:],
        }
        assert (await client.get(url)).json() == response.json()
        rotated = await client.put(
            url, json={"processor": "asaas", "api_key": KEY + "2"}
        )
        assert rotated.status_code == 200
        assert (await client.post(f"{url}asaas/test", json={})).status_code == 200
        assert status.call_args.args[0].headers["access_token"] == KEY + "2"
        http_mocks["GET", STATUS] = Mock(return_value=httpx2.Response(401, text=KEY))
        invalid = await client.put(url, json={"processor": "asaas", "api_key": KEY})
        assert invalid.status_code == 400
        assert KEY not in invalid.text
        malformed = await client.put(
            url, json={"api_key": KEY, "webhook_secret": TOKEN}
        )
        assert malformed.status_code == 400
        assert KEY not in malformed.text
        assert TOKEN not in malformed.text
        assert (await client.get(url)).json() == response.json()
        disabled = await client.put(url, json={"processor": "stripe"})
        assert disabled.json()["processor"] == "stripe"
        assert (await client.get(url)).json()["account_suffix"] is None

    async def test_permissions(
        self,
        client: AsyncClient,
        organization: Organization,
        organization_second: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
    ) -> None:
        user_organization.role = OrganizationRole.member
        await save_fixture(user_organization)
        for org in (organization, organization_second):
            url = f"/v1/organizations/{org.id}/payment-providers/"
            assert (await client.get(url)).status_code in (403, 404)
            assert (await client.post(f"{url}asaas/test", json={})).status_code in (
                403,
                404,
            )
            assert (
                await client.put(url, json={"processor": "stripe"})
            ).status_code in (403, 404)

    async def test_checkout_keeps_its_original_account(
        self,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        http_mocks: dict[tuple[str, str], Mock],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        accounts = {KEY: str(uuid4()), KEY + "2": str(uuid4())}
        http_mocks["GET", STATUS] = Mock(
            side_effect=lambda r: httpx2.Response(
                200, json={"id": accounts[r.headers["access_token"]]}
            )
        )
        first = PaymentProviderUpdate(
            processor=PaymentProcessor.asaas,
            api_key=SecretStr(KEY),
            webhook_secret=SecretStr(TOKEN),
        )
        second = first.model_copy(update={"api_key": SecretStr(KEY + "2")})
        await asaas_connection.update(session, organization, first)
        with pytest.raises(ConnectionConflict):
            await asaas_connection.update(session, organization_second, first)
        with pytest.raises(ConnectionConflict):
            await asaas_connection.update(session, organization, second)
        await asaas_connection.update(session, organization_second, second)
        processor, connection_id = await asaas_connection.resolve_checkout(
            session, organization.id, "brl"
        )
        assert processor == PaymentProcessor.asaas
        assert connection_id is not None
        stored = await AsaasConnectionRepository.from_session(session).get_active(
            organization.id, asaas_connection.environment
        )
        assert stored is not None
        assert KEY not in stored.api_key_encrypted.encrypted_value
        assert TOKEN not in stored.webhook_secret_encrypted.encrypted_value
        assert await stored.webhook_secret_encrypted.decrypt(id=str(stored.id)) == TOKEN
        checkout = Checkout(
            organization_id=organization_second.id, asaas_connection_id=connection_id
        )
        with pytest.raises(BadRequest):
            await asaas_connection.get_checkout_key(session, checkout)
        checkout.organization_id = organization.id
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(processor=PaymentProcessor.stripe),
        )
        assert await asaas_connection.resolve_checkout(
            session, organization.id, "brl"
        ) == (PaymentProcessor.stripe, None)
        with pytest.raises(BadRequest):
            await asaas_connection.get_checkout_key(session, checkout)
        key = await asaas_connection.get_checkout_key(session, checkout, reconcile=True)
        assert key.get_secret_value() == KEY
        assert (
            await asaas_connection.resolve_checkout(
                session, organization_second.id, "brl"
            )
        )[0] == PaymentProcessor.asaas
        assert (
            await asaas_connection.resolve_checkout(
                session, organization_second.id, "usd"
            )
        )[0] == PaymentProcessor.stripe
        monkeypatch.setattr(settings, "ENV", Environment.production)
        assert (
            await asaas_connection.get_settings(session, organization_second.id)
        ).processor == PaymentProcessor.stripe
        with pytest.raises(BadRequest):
            await asaas_connection.test(session, organization.id, SecretStr(KEY))
        with pytest.raises(BadRequest):
            await asaas_connection.get_checkout_key(session, checkout, reconcile=True)
