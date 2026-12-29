from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from httpx2 import AsyncClient
from polar_currency import PresentmentCurrency
from pydantic import SecretStr
from pytest_mock import MockerFixture

from polar.config import Environment, settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest
from polar.external_event.repository import ExternalEventRepository
from polar.integrations.asaas.client import (
    PRODUCTION_API_BASE_URL,
    SANDBOX_API_BASE_URL,
)
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import ConnectionConflict, asaas_connection
from polar.kit.encryption import get_key_provider
from polar.models import Checkout, Organization, UserOrganization
from polar.models.external_event import ExternalEventSource
from polar.models.user_organization import OrganizationRole
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from polar.version import V2027_01
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_product

STATUS = f"{SANDBOX_API_BASE_URL}/myAccount/status"
KEY = "$aact_hmlg_test_first"
TOKEN = "webhook-test-token-" * 3
WEBHOOK_URL = "/v1/integrations/asaas/webhook"


@pytest.mark.anyio
class TestWebhook:
    @pytest.mark.parametrize("live", [True, False])
    async def test_authentication_and_account_scoped_replay(
        self,
        live: bool,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        if live:
            mocker.patch(
                "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
            )
            mocker.patch.object(settings, "ENV", Environment.production)
        status = f"{PRODUCTION_API_BASE_URL}/myAccount/status" if live else STATUS
        enqueue = mocker.patch("polar.external_event.service.enqueue_job")
        events = ExternalEventRepository.from_session(session)
        checkout_id = str(uuid4())
        connections = []
        for index, org in enumerate((organization, organization_second), start=1):
            account_id = uuid4()
            token = f"{TOKEN}{index}"
            http_mocks["GET", status] = Mock(
                return_value=httpx2.Response(200, json={"id": str(account_id)})
            )
            await asaas_connection.update(
                session,
                org,
                PaymentProviderUpdate(
                    processor=PaymentProcessor.asaas,
                    api_key=SecretStr(f"$aact_prod_fake{index}" if live else KEY),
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
    @pytest.mark.api_version(V2027_01)
    async def test_internal_sandbox_routing(
        self,
        client: AsyncClient,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        http_mocks: dict[tuple[str, str], Mock],
        monkeypatch: pytest.MonkeyPatch,
        mocker: MockerFixture,
    ) -> None:
        mocker.patch(
            "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
        )
        monkeypatch.setattr(settings, "ENV", Environment.production)
        organization.capabilities = {
            **organization.capabilities,
            "checkout_payments": False,
        }
        repository = OrganizationRepository.from_session(session)
        await repository.provision_sandboxes([organization.id])
        child = await repository.get_sandbox(organization.id)
        assert child is not None
        child.default_presentment_currency = PresentmentCurrency.brl
        await session.flush()
        product = await create_product(
            save_fixture,
            organization=child,
            recurring_interval=None,
            prices=[(1200, "brl")],
        )
        url = f"/v1/organizations/{organization.id}/payment-providers/"
        headers = {"Polar-Environment": "sandbox"}
        account_id = uuid4()
        http_mocks["GET", STATUS] = Mock(
            side_effect=lambda _: httpx2.Response(200, json={"id": str(account_id)})
        )
        http_mocks["GET", "https://api.mercadopago.com/users/me"] = Mock(
            side_effect=lambda _: httpx2.Response(
                200, json={"site_id": "MLB", "tags": ["test_user"], "id": 123}
            )
        )
        data = {"processor": "asaas", "api_key": KEY, "webhook_secret": TOKEN}
        assert (await client.put(url, json=data)).status_code == 400
        connected = await client.put(url, headers=headers, json=data)
        assert connected.status_code == 200, connected.text
        wrong = await client.put(
            url, headers=headers, json={**data, "api_key": "$aact_prod_test"}
        )
        assert wrong.status_code == 400
        mp = await client.put(
            url + "mercadopago",
            headers=headers,
            json={
                "access_token": "APP_USR-456-fake-123",
                "seller_id": "123",
                "application_id": "456",
                "public_key": f"APP_USR-{uuid4()}",
                "webhook_secret": "mock-webhook-secret",
            },
        )
        assert mp.status_code == 200, mp.text
        overview = (await client.get(url, headers=headers)).json()
        assert overview["processor"] == "asaas"
        assert {c["processor"] for c in overview["connections"]} == {
            "asaas",
            "mercadopago",
        }
        assert (await client.get(url)).json()["connections"] == []

        live_key = "$aact_prod_fake"
        live_url = f"{PRODUCTION_API_BASE_URL}/myAccount/status"
        live_status = http_mocks["GET", live_url] = Mock(
            return_value=httpx2.Response(200, json={"id": str(uuid4())})
        )
        test_url = f"{url}asaas/test"
        assert (await client.post(test_url, json={"api_key": KEY})).status_code == 400
        assert (
            await client.post(test_url, headers=headers, json={"api_key": live_key})
        ).status_code == 400
        live_status.assert_not_called()
        assert (
            await client.post(test_url, json={"api_key": live_key})
        ).status_code == 200
        assert (await client.get(url)).json()["connections"] == []
        for key in (live_key, live_key + "_rotated"):
            saved = await client.put(url, json={**data, "api_key": key})
            assert saved.status_code == 200
            assert saved.json()["environment"] == "production"
            assert key not in saved.text
            assert live_status.call_args.args[0].headers["access_token"] == key
        live_status.return_value = httpx2.Response(200, json={"id": str(uuid4())})
        assert (
            await client.put(url, json={**data, "api_key": live_key})
        ).status_code == 409
        assert (
            await client.patch(url, json={"processor": "asaas", "action": "disconnect"})
        ).status_code == 200
        assert (await client.get(url, headers=headers)).json() == overview

        payload = {"products": [str(product.id)], "currency": "brl"}
        assert (await client.post("/v1/checkouts/", json=payload)).status_code == 422
        first = await client.post("/v1/checkouts/", headers=headers, json=payload)
        assert first.status_code == 201, first.text
        assert first.json()["payment_processor"] == "asaas"
        assert str(child.id) not in first.text
        change = await client.patch(
            url, headers=headers, json={"action": "default", "processor": "mercadopago"}
        )
        assert change.status_code == 200, change.text
        for requested, expected in (
            (None, "mercadopago"),
            ("asaas", "asaas"),
            ("abacatepay", None),
        ):
            body = (
                payload
                if requested is None
                else {**payload, "payment_provider": requested}
            )
            result = await client.post("/v1/checkouts/", headers=headers, json=body)
            if expected is None:
                assert result.status_code == 400
            else:
                assert result.json()["payment_processor"] == expected
        public_path = f"/v1/checkouts/client/{first.json()['client_secret']}"
        public = await client.get(public_path)
        assert public.status_code == 200, public.text
        assert public.json()["payment_processor"] == "asaas"
        assert public.json()["environment"] == "sandbox"
        assert public.json()["organization"]["id"] == str(organization.id)
        assert public.json()["organization"]["payment_ready"] is True
        assert public.json()["organization"]["payment_unavailable_reason"] is None
        assert str(child.id) not in public.text
        assert (await client.get(public_path, headers=headers)).json()[
            "environment"
        ] == "sandbox"
        assert (
            await client.get(public_path, headers={"Polar-Environment": "production"})
        ).status_code == 409
        link = await client.post(
            "/v1/checkout-links/",
            headers=headers,
            json={"products": payload["products"]},
        )
        assert link.status_code == 201, link.text
        redirect = await client.get(
            f"/v1/checkout-links/{link.json()['client_secret']}/redirect"
        )
        assert redirect.status_code == 307
        assert str(child.id) not in redirect.headers["location"]

    async def test_manage(
        self,
        client: AsyncClient,
        session: AsyncSession,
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
        assert (await client.get(url)).json()["processor"] is None
        response = await client.put(
            url, json={"processor": "asaas", "api_key": KEY, "webhook_secret": TOKEN}
        )
        assert response.status_code == 200
        assert response.json() == {
            "processor": "asaas",
            "environment": "sandbox",
            "account_suffix": account_id[-6:],
        }
        overview = {**response.json(), "connections": [response.json()]}
        assert (await client.get(url)).json() == overview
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
        assert (await client.get(url)).json() == overview
        disabled = await client.put(url, json={"processor": None})
        assert disabled.json()["processor"] is None
        assert (await client.get(url)).json()["account_suffix"] is None
        repository = OrganizationRepository.from_session(session)
        assert await repository.get_legacy_test_organizations([organization.id]) == {
            organization.id
        }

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
        ) == ("unconfigured", None)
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
        )[0] == "unconfigured"
        monkeypatch.setattr(settings, "ENV", Environment.production)
        assert (
            await asaas_connection.get_settings(session, organization_second.id)
        ).processor is None
        with pytest.raises(BadRequest):
            await asaas_connection.test(session, organization.id, SecretStr(KEY))
        with pytest.raises(BadRequest):
            await asaas_connection.get_checkout_key(session, checkout, reconcile=True)
