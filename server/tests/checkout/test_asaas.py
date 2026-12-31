import asyncio
import json
from collections.abc import AsyncIterator
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
import time_machine
from dramatiq import Retry
from fastapi import FastAPI
from polar_currency import PresentmentCurrency
from pydantic import SecretStr, TypeAdapter, ValidationError
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from polar.auth.models import AuthSubject
from polar.benefit.grant.repository import BenefitGrantRepository
from polar.checkout.schemas import (
    CheckoutConfirm,
    CheckoutConfirmAsaas,
    CheckoutConfirmAsaasProduction,
    CheckoutConfirmStripe,
    CheckoutProductsCreate,
    CheckoutPublic,
    CheckoutUpdate,
)
from polar.checkout.service import NotOpenCheckout, PaymentError
from polar.checkout.service import checkout as checkout_service
from polar.checkout.tasks import (
    checkout_expired,
    checkout_success,
    expire_open_checkouts,
    verify_asaas_card,
)
from polar.config import Environment, settings
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import NotPermitted
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.capture import AsaasCardInput, AsaasDevice
from polar.integrations.asaas.challenge import consume_renewal_challenge
from polar.integrations.asaas.client import (
    PRODUCTION_API_BASE_URL,
    SANDBOX_API_BASE_URL,
    AsaasClientError,
)
from polar.integrations.asaas.renewal import request_renewal
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.tasks import initial_payment, payment_webhook, renewal
from polar.kit.db.postgres import create_async_sessionmaker
from polar.kit.encryption import get_key_provider
from polar.kit.trial import TrialInterval
from polar.models import Checkout, Organization, User, UserOrganization
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.order.tasks import create_subscription_order
from polar.organization.repository import OrganizationRepository
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncSession, get_db_session
from polar.redis import Redis
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.tasks import subscription_cycle
from polar.version import V2027_01
from polar.webhook.service import webhook as webhook_service
from polar.worker import JobQueueManager, RedisMiddleware, SQLAlchemyMiddleware
from tests.fixtures.database import SaveFixture, save_fixture_factory
from tests.fixtures.random_objects import (
    create_checkout_link,
    create_organization,
    create_product,
)

BUYER = {
    "customer_email": "buyer@example.com",
    "customer_name": "Test Buyer",
    "customer_billing_address": {
        "country": "BR",
        "state": "SP",
        "city": "Sao Paulo",
        "postal_code": "01001-000",
        "line1": "Praca da Se, 100",
    },
}
CARD = {
    "holder_name": "Synthetic Holder",
    "number": "4111111111111111",
    "expiry_month": "07",
    "expiry_year": "2035",
    "ccv": "834",
    "email": "synthetic-holder@example.invalid",
    "cpf_cnpj": "12345678901",
    "postal_code": "01234567",
    "address_number": "44",
    "phone": "11912345678",
}
DEVICE = {
    "colorDepth": 24,
    "screenHeight": 900,
    "screenWidth": 1440,
    "timeZoneOffset": -3,
    "language": "pt-BR",
    "userAgent": "Fictitious browser",
}


@pytest.mark.anyio
class TestAsaasCheckout:
    @pytest.mark.api_version(V2027_01)
    @pytest.mark.auth
    async def test_link_currency_selects_processor(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=None,
            prices=[(2990, "brl"), (590, "usd")],
        )
        http_mocks["GET", f"{SANDBOX_API_BASE_URL}/myAccount/status"] = Mock(
            return_value=httpx2.Response(200, json={"id": str(uuid4())})
        )
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(
                processor=PaymentProcessor.asaas, api_key=SecretStr("$aact_hmlg_test")
            ),
        )
        response = await client.post(
            "/v1/checkout-links/", json={"products": [str(product.id)]}
        )
        assert response.status_code == 201
        url = f"/v1/checkout-links/{response.json()['client_secret']}/redirect"
        for params, processor, amount in (
            ({}, "unconfigured", 590),
            ({"currency": "brl"}, PaymentProcessor.asaas, 2990),
        ):
            redirect = await client.get(url, params=params)
            assert redirect.status_code == 307
            location = redirect.headers["location"]
            assert "currency=" not in location
            checkout = await checkout_service.get_by_client_secret(
                session, location.rsplit("/", 1)[1]
            )
            assert checkout.payment_processor == processor
            assert checkout.total_amount == amount
        unavailable = await client.get(url, params={"currency": "eur"})
        assert unavailable.status_code == 422

    @pytest.mark.parametrize(
        "token", ["confirmation_token_id", "shared_payment_token_id"]
    )
    def test_reject_mixed_confirmation(self, token: str) -> None:
        with pytest.raises(ValidationError, match="mixed_processors"):
            TypeAdapter(CheckoutConfirm).validate_python(
                {"asaas_test_card": "visa", token: "spt_test"}
            )

    @pytest.mark.parametrize(
        "field", ["creditCard", "credit_card_token", "asaas_test_card"]
    )
    async def test_reject_card_data_without_echo(
        self, client: httpx2.AsyncClient, field: str
    ) -> None:
        body = {"asaas_test_card": "visa", field: "sensitive-fake-input"}
        response = await client.post(
            "/v1/checkouts/client/not-a-session/confirm",
            json=body,
            headers={"Polar-Version": "2027-01"},
        )
        assert response.status_code == 400
        assert "sensitive-fake-input" not in response.text

    async def test_link_resolves_provider_once_per_checkout(
        self,
        session: AsyncSession,
        organization: Organization,
        save_fixture: SaveFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=None,
            prices=[(2990, "brl"), (590, "usd")],
        )
        organization.default_presentment_currency = PresentmentCurrency.brl
        await save_fixture(organization)
        link = await create_checkout_link(save_fixture, products=[product])
        unconfigured = await checkout_service.checkout_link_create(session, link)
        assert unconfigured.payment_processor == "unconfigured"
        http_mocks["GET", f"{SANDBOX_API_BASE_URL}/myAccount/status"] = Mock(
            return_value=httpx2.Response(200, json={"id": str(uuid4())})
        )
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(
                processor=PaymentProcessor.asaas, api_key=SecretStr("$aact_hmlg_test")
            ),
        )
        checkout = await checkout_service.checkout_link_create(session, link)
        assert checkout.payment_processor == PaymentProcessor.asaas
        assert checkout.asaas_connection_id is not None
        assert unconfigured.asaas_connection_id is None
        assert unconfigured.payment_processor == "unconfigured"
        with pytest.raises(NotPermitted, match="new checkout"):
            await checkout_service.update(
                session, checkout, CheckoutUpdate(currency=PresentmentCurrency.usd)
            )

    @pytest.fixture
    async def card_checkout(
        self,
        scenario: str,
        mocker: MockerFixture,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]]:
        live = scenario.startswith(("production", "automatic_production"))
        url = PRODUCTION_API_BASE_URL if live else SANDBOX_API_BASE_URL
        if live:
            mocker.patch(
                "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
            )
            mocker.patch.object(settings, "ENV", Environment.production)
            mocker.patch.object(settings, "BASE_URL", "https://api.example.invalid")
            organization.default_presentment_currency = PresentmentCurrency.brl
        if scenario == "automatic_sandbox":
            mocker.patch(
                "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
            )
            mocker.patch.object(settings, "ENV", Environment.production)
            repository = OrganizationRepository.from_session(session)
            await repository.provision_sandboxes([organization.id])
            sandbox = await repository.get_sandbox(organization.id)
            assert sandbox is not None
            sandbox.default_presentment_currency = PresentmentCurrency.brl
            organization = sandbox
        http_mocks["GET", f"{url}/myAccount/status"] = Mock(
            return_value=httpx2.Response(200, json={"id": str(uuid4())})
        )
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(
                processor=PaymentProcessor.asaas,
                api_key=SecretStr("$aact_prod_fake" if live else "$aact_hmlg_test"),
            ),
        )
        trial = scenario in {"trial", "automatic_trial", "automatic_production_trial"}
        automatic = scenario.startswith("automatic")
        manual = scenario.startswith("manual") or scenario == "trial"
        if manual:
            mocker.patch.object(settings, "ASAAS_LOCAL_MANUAL_RENEWALS", True)
        interval = None
        if trial:
            interval = SubscriptionRecurringInterval.year
        elif manual or automatic:
            interval = SubscriptionRecurringInterval.month
        elif scenario == "weekly":
            interval = SubscriptionRecurringInterval.week
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=interval,
            trial_interval=TrialInterval.day if trial else None,
            trial_interval_count=7 if trial else None,
            prices=[(2990, "brl")],
        )
        if scenario == "automatic_sandbox" or live:
            link = await create_checkout_link(save_fixture, products=[product])
            checkout = await checkout_service.checkout_link_create(session, link)
            session.expunge_all()
            checkout = await checkout_service.get_by_client_secret(
                session, checkout.client_secret
            )
        else:
            checkout = await checkout_service.create(
                session,
                CheckoutProductsCreate(
                    products=[product.id], currency=PresentmentCurrency.brl
                ),
                auth_subject,
            )
        assert checkout.payment_processor == PaymentProcessor.asaas
        assert checkout.asaas_connection_id is not None
        assert checkout.payment_method_types == (
            [] if scenario == "weekly" else ["card"]
        )
        assert checkout.payment_processor_metadata == (
            {"environment": "production"} if live else {}
        )
        confirm = CheckoutConfirmAsaas.model_validate(
            {
                **BUYER,
                "asaas_test_card": "visa_declined" if scenario == "decline" else "visa",
            }
        )
        http_mocks["GET", f"{url}/customers"] = Mock(
            return_value=httpx2.Response(200, json={"data": []})
        )
        http_mocks["POST", f"{url}/customers"] = Mock(
            side_effect=lambda req: httpx2.Response(
                200,
                json={
                    "id": "cus_test",
                    "externalReference": json.loads(req.content)["externalReference"],
                },
            )
        )
        charge = {
            "id": "pay_0_test",
            "value": 29.90,
            "netValue": 28.61,
            "status": "CONFIRMED",
            "deleted": False,
            "externalReference": str(checkout.id),
            "customer": "cus_test",
            "billingType": "CREDIT_CARD",
            "creditCard": {
                "creditCardNumber": "1111" if live else "2220",
                "creditCardBrand": "VISA",
            },
        }
        return checkout, confirm, charge

    @pytest.mark.api_version(V2027_01)
    @pytest.mark.auth
    @pytest.mark.parametrize("scenario", ["automatic"])
    @pytest.mark.parametrize(
        ("status", "provider_code", "code"),
        [
            (400, "invalid_creditCard", "card_tokenization_declined"),
            (400, "invalid_customer", "card_tokenization_invalid"),
            (400, "unrecognized", "card_tokenization_unknown"),
            (503, "invalid_creditCard", "card_tokenization_unknown"),
            (None, None, "card_tokenization_unknown"),
        ],
    )
    async def test_tokenization_failure(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
        status: int | None,
        provider_code: str | None,
        code: str,
    ) -> None:
        checkout, confirm, _ = card_checkout
        base = SANDBOX_API_BASE_URL
        error = {"code": provider_code, "description": "private invalid_creditCard"}
        failure = (
            httpx2.Response(status, json={"errors": [error]})
            if status
            else httpx2.ReadTimeout("private")
        )
        tokenize = http_mocks["POST", f"{base}/creditCard/tokenizeCreditCard"] = Mock(
            side_effect=[failure]
        )
        post = http_mocks["POST", f"{base}/payments"] = Mock()
        queued = mocker.patch("polar.checkout.service.enqueue_job")
        webhook = mocker.spy(webhook_service, "send")
        path = f"/v1/checkouts/client/{checkout.client_secret}/confirm"
        confirm.asaas_auto_renew = True
        confirm.asaas_test_card = "visa_declined"
        body = confirm.model_dump(mode="json")
        response = await client.post(path, json=body)
        assert response.status_code == 400
        assert response.json()["error"] == "PaymentError"
        assert response.json()["code"] == code
        assert "private" not in response.text
        assert "invalid_creditCard" not in response.text
        tokenize.assert_called_once()
        queued.assert_not_called()
        post.assert_not_called()
        current = await checkout_service.get_by_client_secret(
            session, checkout.client_secret
        )
        assert current.status == CheckoutStatus.open
        assert current.payment_processor_metadata == {}
        methods = PaymentMethodRepository.from_session(session)
        grants = BenefitGrantRepository.from_session(session)
        assert not await methods.get_all_by_processor_id(
            PaymentProcessor.asaas, str(checkout.id)
        )
        assert not await grants.count(grants.get_base_statement())
        assert not await OrderRepository.from_session(
            session
        ).get_earliest_by_checkout_id(checkout.id)
        assert not await SubscriptionRepository.from_session(
            session
        ).get_by_checkout_id(checkout.id)
        assert not any(
            call.args[2] == WebhookEventType.checkout_updated
            for call in webhook.await_args_list
        )
        if code == "card_tokenization_declined":
            with time_machine.travel(checkout.expires_at + timedelta(seconds=1)):
                await expire_open_checkouts()
                await checkout_expired(checkout.id)
                assert (await client.post(path, json=body)).status_code == 410
            tokenize.assert_called_once()
            expired = [
                call.args[3]
                for call in webhook.await_args_list
                if call.args[2] == WebhookEventType.checkout_expired
            ]
            assert [(item.id, item.status) for item in expired] == [
                (checkout.id, CheckoutStatus.expired)
            ]

    @pytest.mark.api_version(V2027_01)
    async def test_concurrent_card_correction_and_lost_payment_response(
        self,
        isolated_database_engine: AsyncEngine,
        app: FastAPI,
        client: httpx2.AsyncClient,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        sessions = create_async_sessionmaker(isolated_database_engine)

        async def request_session() -> AsyncIterator[AsyncSession]:
            async with sessions.begin() as session:
                yield session

        mocker.patch.dict(app.dependency_overrides, {get_db_session: request_session})
        mocker.patch.object(
            SQLAlchemyMiddleware, "get_async_session", side_effect=sessions
        )
        base = SANDBOX_API_BASE_URL
        http_mocks["GET", f"{base}/myAccount/status"] = Mock(
            return_value=httpx2.Response(200, json={"id": str(uuid4())})
        )
        async with sessions.begin() as setup:
            save = save_fixture_factory(setup)
            organization = await create_organization(
                save, default_presentment_currency=PresentmentCurrency.brl
            )
            await asaas_connection.update(
                setup,
                organization,
                PaymentProviderUpdate(
                    processor=PaymentProcessor.asaas,
                    api_key=SecretStr("$aact_hmlg_test"),
                ),
            )
            product = await create_product(
                save,
                organization=organization,
                recurring_interval=SubscriptionRecurringInterval.month,
                prices=[(2990, "brl")],
            )
            link = await create_checkout_link(save, products=[product])
            checkout = await checkout_service.checkout_link_create(setup, link)

        http_mocks["GET", f"{base}/customers"] = Mock(
            side_effect=lambda req: httpx2.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "cus_test",
                            "externalReference": req.url.params["externalReference"],
                        }
                    ]
                },
            )
        )
        card = {"creditCardNumber": "2220", "creditCardBrand": "VISA"}
        tokenize = http_mocks["POST", f"{base}/creditCard/tokenizeCreditCard"] = Mock(
            side_effect=[
                httpx2.Response(400, json={"errors": [{"code": "invalid_creditCard"}]}),
                httpx2.Response(200, json={**card, "creditCardToken": "sandbox-only"}),
            ]
        )
        queued = mocker.patch("polar.checkout.service.enqueue_job")
        path = f"/v1/checkouts/client/{checkout.client_secret}/confirm"
        body = {
            **BUYER,
            "asaas_auto_renew": True,
            "asaas_test_card": "visa_declined",
        }
        rejected = await client.post(path, json=body)
        assert rejected.json()["code"] == "card_tokenization_declined"
        queued.assert_not_called()
        body["asaas_test_card"] = "visa"
        results = await asyncio.gather(
            client.post(path, json=body), client.post(path, json=body)
        )
        assert sorted(response.status_code for response in results) in (
            [200, 409],
            [200, 403],
        )
        assert tokenize.call_count == 2
        queued.assert_called_once_with("asaas.initial_payment", checkout.id)

        charge = {
            "id": "pay_test",
            "customer": "cus_test",
            "billingType": "CREDIT_CARD",
            "value": 29.90,
            "netValue": 28.61,
            "status": "CONFIRMED",
            "deleted": False,
            "externalReference": str(checkout.id),
            "creditCard": card,
        }
        lookup = http_mocks["GET", f"{base}/payments"] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 0, "data": []})
        )
        post = http_mocks["POST", f"{base}/payments"] = Mock(
            side_effect=httpx2.ReadTimeout("lost")
        )
        await initial_payment(checkout.id)
        with pytest.raises(Retry):
            await initial_payment(checkout.id)
        async with sessions() as observer:
            current = await checkout_service.get_by_client_secret(
                observer, checkout.client_secret
            )
            assert current.status == CheckoutStatus.confirmed
            assert current.payment_processor_metadata["asaas_submitted"] == "true"
            assert not await OrderRepository.from_session(
                observer
            ).get_earliest_by_checkout_id(checkout.id)
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [charge]}
        )
        await initial_payment(checkout.id)
        await initial_payment(checkout.id)
        post.assert_called_once()
        async with sessions() as observer:
            subscription = await SubscriptionRepository.from_session(
                observer
            ).get_by_checkout_id(checkout.id)
            assert subscription is not None
            (order,) = await OrderRepository.from_session(
                observer
            ).get_all_by_subscription(subscription.id)
            assert order.paid
            (payment,) = await PaymentRepository.from_session(
                observer
            ).get_all_by_order(order.id)
            assert payment.processor == PaymentProcessor.asaas

    @pytest.mark.api_version(V2027_01)
    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        [
            "production",
            "production_timeout",
            "production_challenge",
            "production_decline",
            "production_denied",
            "production_payment_denied",
            "production_token_timeout",
        ],
    )
    async def test_production_capture(
        self,
        scenario: str,
        session: AsyncSession,
        client: httpx2.AsyncClient,
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        checkout, sandbox, charge = card_checkout
        base = PRODUCTION_API_BASE_URL
        path = f"https://test/v1/checkouts/client/{checkout.client_secret}"
        body = {
            **sandbox.model_dump(mode="json", exclude={"asaas_test_card"}),
            "asaas_card": CARD,
            "device": DEVICE,
        }
        assert (
            await client.post(f"{path}/confirm", json=sandbox.model_dump(mode="json"))
        ).status_code == 403
        capture = f"{path}/confirm-asaas"
        malformed = await client.post(
            capture, content=CARD["number"], headers={"content-type": "text/plain"}
        )
        assert malformed.status_code in {400, 422}
        assert CARD["number"] not in malformed.text
        invalid_json = await client.post(
            capture,
            content='{"asaas_card": "sensitive"',
            headers={"content-type": "application/json"},
        )
        assert invalid_json.status_code == 422
        assert "sensitive" not in invalid_json.text
        untrusted = await client.post(
            capture, json=body, headers={"X-Forwarded-For": "8.8.8.8"}
        )
        assert untrusted.status_code == 400
        mocker.patch(
            "polar.integrations.asaas.capture.get_ip_address", return_value="8.8.8.8"
        )
        for invalid in (
            {"ccv": "invalid-sensitive-value"},
            {"number": "4539656048392220"},
        ):
            response = await client.post(
                capture, json={**body, "asaas_card": {**CARD, **invalid}}
            )
            assert response.status_code == 400
            assert CARD["number"] not in response.text
            assert CARD["cpf_cnpj"] not in response.text
            assert "invalid-sensitive-value" not in response.text
        assert (
            await client.post(capture.replace("https:", "http:"), json=body)
        ).status_code == 400
        http_mocks["POST", f"{base}/customers"].assert_not_called()
        token = "sensitive-reusable-test-token"
        tokenize = http_mocks["POST", f"{base}/creditCard/tokenizeCreditCard"] = Mock(
            side_effect=httpx2.ReadTimeout(CARD["number"])
            if scenario == "production_token_timeout"
            else None,
            return_value=httpx2.Response(
                403 if scenario == "production_denied" else 200,
                json={
                    "creditCardNumber": "1111",
                    "creditCardBrand": "VISA",
                    "creditCardToken": token,
                },
            ),
        )
        lookup = http_mocks["GET", f"{base}/payments"] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 0, "data": []})
        )
        challenge = "https://issuer.example.invalid/auth?secret=private"
        result = (
            {**charge, "status": "PENDING", "threeDSecureChallengeUrl": challenge}
            if scenario == "production_challenge"
            else charge
        )
        post = http_mocks["POST", f"{base}/payments"] = Mock(
            return_value=httpx2.Response(
                400
                if scenario == "production_decline"
                else 403
                if scenario == "production_payment_denied"
                else 200,
                json=result,
            ),
            side_effect=httpx2.ReadTimeout("lost")
            if scenario == "production_timeout"
            else None,
        )
        enqueue = mocker.patch("polar.checkout.service.enqueue_job")
        response = await client.post(capture, json=body)
        assert response.status_code == (
            400
            if scenario in {"production_denied", "production_token_timeout"}
            else 200
        ), response.text
        tokenize.assert_called_once()
        request = tokenize.call_args.args[0]
        assert request.headers["access_token"] == "$aact_prod_fake"
        payload = json.loads(request.content)
        assert payload["creditCard"]["number"] == CARD["number"]
        assert payload["creditCardHolderInfo"]["cpfCnpj"] == CARD["cpf_cnpj"]
        assert payload["remoteIp"] == "8.8.8.8"
        for secret in (
            token,
            CARD["number"],
            CARD["cpf_cnpj"],
            CARD["holder_name"],
            CARD["phone"],
        ):
            assert (
                secret not in response.text + str(enqueue.call_args_list) + caplog.text
            )
        post.assert_not_called()
        if scenario == "production_token_timeout":
            assert response.json()["code"] == "card_tokenization_unknown"
            return
        if scenario == "production_denied":
            assert response.json()["code"] == "card_tokenization_invalid"
            return
        assert response.json()["payment_processor_metadata"] == {
            "environment": "production"
        }
        checkout = await checkout_service.get_by_client_secret(
            session, checkout.client_secret
        )
        for secret in (token, CARD["number"], CARD["cpf_cnpj"], CARD["holder_name"]):
            assert secret not in str(checkout.payment_processor_metadata)
        assert (await client.post(capture, json=body)).status_code != 200
        tokenize.assert_called_once()
        await initial_payment(checkout.id)
        post.assert_called_once()
        sent = json.loads(post.call_args.args[0].content)
        assert sent["creditCardToken"] == token
        assert "creditCard" not in sent
        assert sent["deviceInfo"] == {**DEVICE, "remoteIp": "8.8.8.8"}
        assert (
            sent["threeDSecure"]["callbackUrl"]
            == "https://api.example.invalid/v1/integrations/asaas/card-return"
        )
        assert sent["value"] == 29.9
        orders = OrderRepository.from_session(session)
        assert await orders.get_earliest_by_checkout_id(checkout.id) is None
        if scenario in {"production_decline", "production_payment_denied"}:
            await initial_payment(checkout.id)
            post.assert_called_once()
            failed = (await client.get(path)).json()
            assert failed["status"] == "failed"
            if scenario == "production_payment_denied":
                assert (
                    failed["payment_processor_metadata"]["payment_error"]
                    == "provider_unavailable"
                )
            return
        if scenario == "production_challenge":
            redirect = await client.get(
                f"{path}/card-challenge", follow_redirects=False
            )
            assert redirect.headers["location"] == challenge
            assert (await client.get(f"{path}/card-challenge")).status_code == 404
            assert (
                await client.get("/v1/integrations/asaas/card-return")
            ).status_code == 200
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [charge]}
        )
        await initial_payment(checkout.id)
        await initial_payment(checkout.id)
        post.assert_called_once()
        order = await orders.get_earliest_by_checkout_id(checkout.id)
        assert order is not None
        assert order.paid
        assert order.invoice_number
        assert (
            len(
                await PaymentRepository.from_session(session).get_all_by_order(order.id)
            )
            == 1
        )

    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        [
            "automatic_challenge",
            "automatic_refused",
            "automatic_abandoned",
            "automatic_unsafe",
            "automatic_ipv6",
        ],
    )
    async def test_card_challenge(
        self,
        scenario: str,
        session: AsyncSession,
        mocker: MockerFixture,
        auth_subject: AuthSubject[User],
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        client: httpx2.AsyncClient,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        checkout, confirm, charge = card_checkout
        confirm.asaas_auto_renew = True
        base = SANDBOX_API_BASE_URL
        tokenize = http_mocks["POST", f"{base}/creditCard/tokenizeCreditCard"] = Mock(
            return_value=httpx2.Response(
                200,
                json={
                    "creditCardNumber": "2220",
                    "creditCardBrand": "VISA",
                    "creditCardToken": "sandbox-only",
                },
            )
        )
        if scenario == "automatic_ipv6":
            with pytest.raises(PaymentError, match="IPv4"):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="2001:db8::1"
                )
            tokenize.assert_not_called()
            return
        url = (
            "https://issuer.invalid/challenge?token=private"
            if scenario != "automatic_unsafe"
            else "javascript:alert(1)"
        )
        pending = {
            **charge,
            "status": "PENDING",
            "threeDSecureChallengeUrl": url,
            "creditCard": None,
        }
        lookup = http_mocks["GET", f"{base}/payments"] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 0, "data": []})
        )
        post = http_mocks["POST", f"{base}/payments"] = Mock(
            return_value=httpx2.Response(200, json=pending)
        )
        await checkout_service.confirm(
            session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
        )
        await session.flush()
        await initial_payment(checkout.id)
        checkout = await checkout_service.get_by_client_secret(
            session, checkout.client_secret
        )
        path = f"/v1/checkouts/client/{checkout.client_secret}"
        action = f"{path}/card-challenge"
        assert url not in str(checkout.payment_processor_metadata)
        assert checkout.status == CheckoutStatus.confirmed
        if scenario == "automatic_unsafe":
            assert (await client.get(action)).status_code == 404
            return
        response = await client.get(path)
        assert response.json()["payment_processor_metadata"] == {
            "intent_next_action_type": "card_challenge"
        }
        redirect = await client.get(action, follow_redirects=False)
        assert redirect.status_code == 303
        assert redirect.headers["location"] == url
        assert redirect.headers["referrer-policy"] == "no-referrer"
        assert redirect.headers["cache-control"] == "no-store"
        assert (await client.get(action)).status_code == 404
        orders = OrderRepository.from_session(session)
        assert await orders.get_earliest_by_checkout_id(checkout.id) is None
        success = scenario == "automatic_challenge"
        mocker.patch("polar.external_event.service.enqueue_job")
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [charge if success else pending]}
        )
        event = await external_event_service.enqueue(
            session,
            ExternalEventSource.asaas,
            "asaas.webhook.payment",
            str(uuid4()),
            {
                "checkout_id": str(checkout.id),
                "connection_id": str(checkout.asaas_connection_id),
                "payment_id": charge["id"],
                "event": {
                    "automatic_challenge": "PAYMENT_CONFIRMED",
                    "automatic_refused": "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED",
                    "automatic_abandoned": "PAYMENT_CREDIT_CARD_THREE_D_SECURE_CHALLENGE_FAILED",
                }[scenario],
            },
        )
        await payment_webhook(event.id)
        await payment_webhook(event.id)
        result = await checkout_service.get_by_client_secret(
            session, checkout.client_secret
        )
        assert result.status == (
            CheckoutStatus.succeeded if success else CheckoutStatus.failed
        )
        assert (
            await orders.get_earliest_by_checkout_id(checkout.id) is not None
        ) == success
        post.assert_called_once()

    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        [
            "manual",
            "trial",
            "manual_timeout",
            "manual_expired",
            "manual_declined",
            "automatic",
            "automatic_trial",
            "automatic_sandbox",
            "automatic_production",
            "automatic_production_recovery",
            "automatic_production_trial",
        ],
    )
    async def test_local_subscription(
        self,
        scenario: str,
        mocker: MockerFixture,
        session: AsyncSession,
        client: httpx2.AsyncClient,
        auth_subject: AuthSubject[User],
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        http_mocks: dict[tuple[str, str], Mock],
        redis: Redis,
    ) -> None:
        checkout, fixture, charge = card_checkout
        live = scenario.startswith("automatic_production")
        confirm: CheckoutConfirmAsaasProduction | CheckoutConfirmAsaas = (
            CheckoutConfirmAsaasProduction.model_validate(
                {
                    **fixture.model_dump(exclude={"asaas_test_card"}),
                    "asaas_card": CARD,
                    "device": DEVICE,
                }
            )
            if live
            else fixture
        )
        automatic = scenario.startswith("automatic")
        trial = scenario in {"trial", "automatic_trial", "automatic_production_trial"}
        if scenario == "automatic_sandbox":
            assert checkout.environment == "sandbox"
            assert checkout.supports_asaas_card
        elif automatic and not live:
            production = mocker.patch.object(settings, "ENV", Environment.production)
            assert not checkout.supports_asaas_card
            mocker.stop(production)
        assert (
            CheckoutPublic.model_validate(checkout).asaas_auto_renew_required
            is automatic
        )
        if automatic:
            with pytest.raises(PaymentError, match="renewal terms"):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
                )
            confirm.asaas_auto_renew = True
        orders = OrderRepository.from_session(session)
        url = PRODUCTION_API_BASE_URL if live else SANDBOX_API_BASE_URL
        missing = {"totalCount": 0, "data": []}
        lookups = [
            httpx2.Response(200, json=missing),
            httpx2.Response(200, json={"totalCount": 1, "data": [charge]}),
        ]
        http_mocks["GET", f"{url}/payments"] = Mock(side_effect=lookups)
        post = http_mocks["POST", f"{url}/payments"] = Mock(
            return_value=httpx2.Response(200, json=charge)
        )
        with pytest.raises(PaymentError, match="IPv4"):
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
        tokenize = http_mocks["POST", f"{url}/creditCard/tokenizeCreditCard"] = Mock(
            return_value=httpx2.Response(
                200,
                json={
                    "creditCardNumber": "1111" if live else "2220",
                    "creditCardBrand": "VISA",
                    "creditCardToken": "fictitious-card",
                },
            )
        )
        queued = mocker.patch("polar.checkout.service.enqueue_job")
        await checkout_service.confirm(
            session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
        )
        await session.flush()
        tokenize.assert_called_once()
        post.assert_not_called()
        assert (
            CheckoutPublic.model_validate(checkout).status == CheckoutStatus.confirmed
        )
        assert CheckoutPublic.model_validate(checkout).payment_processor_metadata == (
            {"environment": "production"} if live else {}
        )
        assert "fictitious-card" not in str(checkout.payment_processor_metadata)
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                bind=await session.connection(),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ),
        )
        if trial:
            job = next(
                call
                for call in queued.call_args_list
                if call.args[0] == "checkout.success"
            )
            await checkout_success(**job.kwargs)
            await checkout_success(**job.kwargs)
            post.assert_not_called()
        else:
            assert any(
                call.args[0] == "asaas.initial_payment"
                for call in queued.call_args_list
            )
            if scenario == "manual_timeout":
                post.side_effect = httpx2.ReadTimeout("timeout")
                lookups.insert(1, httpx2.Response(200, json=missing))
            if scenario == "manual_expired":
                checkout.payment_processor_metadata = {
                    **checkout.payment_processor_metadata,
                    "asaas_dispatch_before": "0",
                }
                await session.flush()
            if scenario == "manual_declined":
                post.return_value = httpx2.Response(
                    400, json={"errors": [{"code": "invalid_creditCard"}]}
                )
            webhook = mocker.spy(webhook_service, "send")
            await initial_payment(checkout.id)
            if scenario in {"manual_declined", "manual_expired"}:
                await initial_payment(checkout.id)
                await session.refresh(checkout)
                assert checkout.status == CheckoutStatus.failed
                assert post.call_count == (0 if scenario == "manual_expired" else 1)
                assert await orders.get_earliest_by_checkout_id(checkout.id) is None
                assert not await SubscriptionRepository.from_session(
                    session
                ).get_by_checkout_id(checkout.id)
                assert [
                    call.args[3].status
                    for call in webhook.await_args_list
                    if call.args[2] == WebhookEventType.checkout_updated
                ] == [CheckoutStatus.failed]
                if scenario == "manual_declined":
                    with pytest.raises(NotOpenCheckout):
                        await checkout_service.confirm(
                            session,
                            auth_subject,
                            checkout,
                            confirm,
                            ip_address="192.0.2.2",
                        )
                    JobQueueManager.set()
                    replacement = await client.post(
                        "/v1/checkouts/",
                        json={
                            "products": [str(checkout.product_id)],
                            "currency": "brl",
                        },
                    )
                    assert replacement.status_code == 201
                    assert replacement.json()["id"] != str(checkout.id)
                    assert replacement.json()["status"] == "open"
                    assert replacement.json()["payment_processor"] == "asaas"
                return
            body = json.loads(post.call_args.args[0].content)
            assert "creditCard" not in body
            assert "creditCardHolderInfo" not in body
            assert body["creditCardToken"] == "fictitious-card"
            assert body["externalReference"] == str(checkout.id)
            assert body["remoteIp"] == "192.0.2.2"
            mocker.patch.object(settings, "ASAAS_LOCAL_MANUAL_RENEWALS", False)
            if scenario == "manual_timeout":
                with pytest.raises(Retry):
                    await initial_payment(checkout.id)
                await initial_payment(checkout.id)
            else:
                await verify_asaas_card(checkout.id, "cus_test", "pay_0_test")
            await initial_payment(checkout.id)
            post.assert_called_once()
        subscription = await SubscriptionRepository.from_session(
            session
        ).get_by_checkout_id(checkout.id)
        assert subscription is not None
        assert subscription.status == (
            SubscriptionStatus.trialing if trial else SubscriptionStatus.active
        )
        assert subscription.payment_method_id
        (first,) = await orders.get_all_by_subscription(subscription.id)
        assert first.checkout_id == checkout.id
        assert first.paid
        assert first.invoice_number
        assert first.total_amount == (0 if trial else 2990)
        if not automatic:
            return
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        cycle_jobs = mocker.patch("polar.subscription.service.enqueue_job")
        scheduled = mocker.patch(
            "polar.integrations.asaas.subscription_card.enqueue_job"
        )
        period_end = subscription.current_period_end
        assert period_end is not None
        with time_machine.travel(period_end, tick=False):
            await subscription_cycle(subscription.id)
            await subscription_cycle(subscription.id)
            (invoice_job,) = [
                call
                for call in cycle_jobs.call_args_list
                if call.args[0] == "order.create_subscription_order"
            ]
            assert invoice_job.args[2] == (
                OrderBillingReasonInternal.subscription_cycle_after_trial
                if trial
                else OrderBillingReasonInternal.subscription_cycle
            )
            await create_subscription_order(
                *invoice_job.args[1:], **invoice_job.kwargs, force=True
            )
            await create_subscription_order(
                *invoice_job.args[1:], **invoice_job.kwargs, force=True
            )
        (invoice,) = [
            item
            for item in await orders.get_all_by_subscription(subscription.id)
            if item.id != first.id
        ]
        assert invoice.invoice_number != first.invoice_number
        assert invoice.next_payment_attempt_at is None
        payments = PaymentRepository.from_session(session)
        attempt = await payments.get_pending_asaas_renewal(invoice.id)
        assert attempt is not None
        scheduled.assert_called_once_with("asaas.renewal", attempt.id)
        assert attempt.trigger == PaymentTrigger.subscription_cycle
        assert attempt.amount == 2990
        assert invoice.payment_lock_acquired_at is not None
        assert invoice.customer_id == checkout.customer_id
        http_mocks["GET", f"{url}/customers"] = Mock(
            return_value=httpx2.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "cus_test",
                            "externalReference": f"polar:{invoice.organization_id}:{invoice.customer_id}",
                        }
                    ]
                },
            )
        )
        pending = {
            **charge,
            "id": "pay_next",
            "externalReference": str(attempt.id),
            "status": "PENDING",
            "creditCard": None,
        }
        lookup = http_mocks["GET", f"{url}/payments"] = Mock(
            return_value=httpx2.Response(200, json=missing)
        )
        create = http_mocks["POST", f"{url}/payments"] = Mock(
            return_value=httpx2.Response(200, json=pending)
        )
        settled = {**charge, "id": "pay_next", "externalReference": str(attempt.id)}
        pay = http_mocks["POST", f"{url}/payments/pay_next/payWithCreditCard"] = Mock(
            return_value=httpx2.Response(200, json=settled)
        )
        recovery = scenario == "automatic_production_recovery"
        issuer = "https://issuer.example.invalid/auth?secret=one-use"
        challenge = httpx2.Response(
            200, json={**pending, "threeDSecureChallengeUrl": issuer}
        )
        if recovery:
            pay.return_value = httpx2.Response(
                400, json={"errors": [{"code": "invalid_creditCard"}]}
            )
        elif live and trial:
            pay.return_value = challenge
        await renewal(attempt.id)
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [pending]}
        )
        await renewal(attempt.id)
        assert json.loads(pay.call_args.args[0].content) == {
            "creditCardToken": "fictitious-card"
        }
        if recovery:
            await renewal(attempt.id)
            await session.refresh(checkout, ["status", "payment_processor_metadata"])
            await session.refresh(subscription)
            orders = OrderRepository.from_session(session)
            failed_invoice = await orders.get_by_id(
                invoice.id, options=orders.get_eager_options()
            )
            assert failed_invoice is not None
            await session.refresh(
                failed_invoice,
                ["status", "payment_lock_acquired_at", "payment_processor_metadata"],
            )
            assert not failed_invoice.paid
            assert (
                failed_invoice.payment_processor_metadata["environment"] == "production"
            )
            new_card = {"creditCardNumber": "4444", "creditCardBrand": "MASTERCARD"}
            tokenize.return_value = httpx2.Response(
                200, json={**new_card, "creditCardToken": "replaced-secret"}
            )
            attempt = await request_renewal(
                session,
                redis,
                failed_invoice,
                buyer_ip="192.0.2.9",
                card=AsaasCardInput.model_validate(
                    {**CARD, "number": "5555555555554444"}
                ),
                device=AsaasDevice.model_validate(DEVICE),
            )
            await session.flush()
            assert attempt.asaas_payment_id == "pay_next"
            pay.return_value = challenge
            await renewal(attempt.id)
            payment_body = json.loads(pay.call_args.args[0].content)
            assert payment_body["deviceInfo"]["remoteIp"] == "192.0.2.9"
            assert payment_body["creditCardToken"] == "replaced-secret"
            settled["creditCard"] = new_card
        if live and (trial or recovery):
            await session.refresh(attempt)
            await session.refresh(invoice)
            assert (
                invoice.payment_processor_metadata["intent_next_action_type"]
                == "card_challenge"
            )
            assert issuer not in str(invoice.payment_processor_metadata)
            assert issuer not in str(attempt.processor_metadata)
            assert await consume_renewal_challenge(redis, invoice, attempt) == issuer
            assert not invoice.paid
            await session.flush()
            with pytest.raises(Retry):
                await renewal(attempt.id)
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [settled]}
        )
        await renewal(attempt.id)
        await renewal(attempt.id)
        await session.refresh(invoice)
        await session.refresh(subscription)
        assert invoice.paid
        assert (
            invoice.organization_id == first.organization_id == checkout.organization_id
        )
        assert attempt.organization_id == checkout.organization_id
        assert subscription.status == SubscriptionStatus.active
        assert subscription.current_period_start == period_end
        await session.refresh(attempt)
        attempts = await payments.get_all_by_order(invoice.id)
        assert len(attempts) == (2 if recovery else 1)
        assert sum(p.is_succeeded for p in attempts) == 1
        create.assert_called_once()
        assert pay.call_count == (2 if recovery else 1)

    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        [
            "success",
            "decline",
            "timeout",
            "crash_after_charge",
            "mismatch",
            "risk",
            "weekly",
            "existing",
            "ambiguous",
            "wrong_method",
            "webhook",
            "deleted",
        ],
    )
    async def test_card(
        self,
        scenario: str,
        mocker: MockerFixture,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        http_mocks: dict[tuple[str, str], Mock],
        organization: Organization,
    ) -> None:
        checkout, confirm, charge = card_checkout
        with pytest.raises(NotPermitted):
            await checkout_service.confirm(
                session, auth_subject, checkout, CheckoutConfirmStripe()
            )
        if scenario == "wrong_method":
            confirm.payment_method_type = "apple_pay"
            with pytest.raises(NotPermitted, match="only accepts card"):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
                )
            assert checkout.status == CheckoutStatus.open
            return
        if scenario == "weekly":
            with pytest.raises(
                PaymentError, match="does not support Asaas card payments"
            ):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
                )
            assert checkout.status == CheckoutStatus.open
            return
        url = SANDBOX_API_BASE_URL
        missing = {"totalCount": 0, "data": []}
        lookups = [httpx2.Response(200, json=missing)]
        if scenario in {"existing", "ambiguous"}:
            lookups = [
                httpx2.Response(
                    200,
                    json={
                        "totalCount": 1 if scenario == "existing" else 0,
                        "data": [charge],
                    },
                )
            ]
        if scenario == "timeout":
            lookups.append(httpx2.Response(200, json=missing))
        if scenario == "risk":
            pending = {**charge, "status": "AWAITING_RISK_ANALYSIS", "creditCard": None}
            lookups.append(
                httpx2.Response(200, json={"totalCount": 1, "data": [pending]})
            )
        verified = {**charge, "value": 1} if scenario == "mismatch" else charge
        if scenario == "deleted":
            verified = {**charge, "deleted": True}
        lookups.append(httpx2.Response(200, json={"totalCount": 1, "data": [verified]}))
        if scenario == "webhook":
            received = {**charge, "status": "RECEIVED", "netValue": 28.60}
            lookups.append(
                httpx2.Response(200, json={"totalCount": 1, "data": [received]})
            )
        http_mocks["GET", f"{url}/payments"] = Mock(side_effect=lookups)
        post = http_mocks["POST", f"{url}/payments"] = Mock(
            return_value=httpx2.Response(
                400 if scenario == "decline" else 200, json=charge
            )
        )
        if scenario == "timeout":
            post.side_effect = httpx2.ReadTimeout("uncertain")
        orders = OrderRepository.from_session(session)
        await checkout_service.confirm(
            session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
        )
        await session.flush()
        post.assert_not_called()
        public = CheckoutPublic.model_validate(checkout)
        assert public.status == CheckoutStatus.confirmed
        assert not public.payment_processor_metadata
        worker_session = mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                bind=await session.connection(),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ),
        )
        if scenario == "ambiguous":
            with pytest.raises(AsaasClientError, match="Ambiguous"):
                await initial_payment(checkout.id)
            post.assert_not_called()
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            return
        if scenario == "crash_after_charge":
            queue = mocker.patch(
                "polar.integrations.asaas.tasks.enqueue_job",
                side_effect=RuntimeError("queue unavailable"),
            )
            with pytest.raises(RuntimeError, match="queue unavailable"):
                await initial_payment(checkout.id)
            mocker.stop(queue)
            await initial_payment(checkout.id)
            post.assert_called_once()
            order = await orders.get_earliest_by_checkout_id(checkout.id)
            assert order is not None
            assert order.status == OrderStatus.paid
            return
        await initial_payment(checkout.id)
        await session.refresh(checkout, ["status", "payment_processor_metadata"])
        if scenario == "decline":
            assert checkout.status == CheckoutStatus.failed
            await initial_payment(checkout.id)
            post.assert_called_once()
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            return
        mocker.stop(worker_session)
        assert checkout.status == CheckoutStatus.confirmed
        assert not CheckoutPublic.model_validate(checkout).payment_processor_metadata
        await checkout_service.cancel_payment(session, checkout)
        with pytest.raises(NotOpenCheckout):
            await checkout_service.confirm(
                session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
            )
        assert checkout.customer is not None
        assert checkout.customer.stripe_customer_id is None
        if scenario != "existing":
            payload = json.loads(post.call_args.args[0].content)
            assert (
                payload["value"],
                payload["externalReference"],
                payload["remoteIp"],
            ) == (29.9, str(checkout.id), "192.0.2.2")
        assert await orders.get_earliest_by_checkout_id(checkout.id) is None
        if scenario == "mismatch":
            with pytest.raises(AsaasClientError):
                await verify_asaas_card(checkout.id, "cus_test", "pay_0_test")
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            return
        payment_id = None if scenario == "timeout" else "pay_0_test"
        if scenario in {"timeout", "risk"}:
            # A failed worker attempt must not roll back the API's checkout.
            await session.flush()
            worker_session = mocker.patch.object(
                SQLAlchemyMiddleware,
                "get_async_session",
                side_effect=async_sessionmaker(
                    bind=await session.connection(),
                    join_transaction_mode="create_savepoint",
                    expire_on_commit=False,
                ),
            )
            with pytest.raises(Retry):
                await initial_payment(checkout.id)
            mocker.stop(worker_session)
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
        webhook = mocker.spy(order_service, "send_webhook")
        jobs = mocker.patch("polar.order.service.enqueue_job")
        if scenario in {"webhook", "deleted", "timeout"}:
            mocker.patch("polar.external_event.service.enqueue_job")
            for connection_id in (uuid4(), checkout.asaas_connection_id):
                event = await external_event_service.enqueue(
                    session,
                    ExternalEventSource.asaas,
                    "asaas.webhook.payment",
                    str(uuid4()),
                    {
                        "checkout_id": str(checkout.id),
                        "connection_id": str(connection_id),
                        "payment_id": charge["id"],
                    },
                )
                await payment_webhook(event.id)
                await payment_webhook(event.id)
                if connection_id != checkout.asaas_connection_id:
                    assert checkout.status == CheckoutStatus.confirmed
            result = await checkout_service.get_by_client_secret(
                session, checkout.client_secret
            )
            if scenario == "deleted":
                assert result.status == CheckoutStatus.failed
                assert await orders.get_earliest_by_checkout_id(checkout.id) is None
                return
            assert result.status == CheckoutStatus.succeeded
            if scenario == "webhook":
                late = await external_event_service.enqueue(
                    session,
                    ExternalEventSource.asaas,
                    "asaas.webhook.payment",
                    str(uuid4()),
                    {**event.data, "event": "PAYMENT_CREATED"},
                )
                await payment_webhook(late.id)
        for _ in range(2):
            await verify_asaas_card(checkout.id, "cus_test", payment_id)
        if scenario == "existing":
            post.assert_not_called()
        else:
            post.assert_called_once()
        assert (
            await checkout_service.get_by_client_secret(session, checkout.client_secret)
        ).status == CheckoutStatus.succeeded
        order = await orders.get_earliest_by_checkout_id(checkout.id)
        assert order is not None
        assert order.status == OrderStatus.paid
        assert order.total_amount == 2990
        events = [call.args[2] for call in webhook.await_args_list]
        assert events.count(WebhookEventType.order_created) == 1
        assert events.count(WebhookEventType.order_paid) == 1
        grants = [
            call
            for call in jobs.call_args_list
            if call.args[0] == "benefit.enqueue_benefits_grants"
        ]
        assert len(grants) == 1
        assert grants[0].kwargs["order_id"] == order.id
        assert not any(call.args[0] == "order.balance" for call in jobs.call_args_list)
        payment = await PaymentRepository.from_session(session).get_succeeded_by_order(
            order.id
        )
        assert payment is not None
        assert payment.processor == PaymentProcessor.asaas
        if scenario == "webhook":
            assert payment.processor_metadata == {
                "status": "RECEIVED",
                "net_amount": 2860,
                "fee_amount": 130,
            }
        else:
            assert payment.processor_metadata == {
                "status": "CONFIRMED",
                "net_amount": 2861,
                "fee_amount": 129,
            }
        assert payment.organization_id == organization.id
        assert payment.method_metadata == {"brand": "visa", "last4": "2220"}
