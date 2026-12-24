import json
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from dramatiq import Retry
from polar_currency import PresentmentCurrency
from pydantic import SecretStr, TypeAdapter, ValidationError
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import async_sessionmaker

from polar.auth.models import AuthSubject
from polar.checkout.schemas import (
    CheckoutConfirm,
    CheckoutConfirmAsaas,
    CheckoutConfirmStripe,
    CheckoutProductsCreate,
    CheckoutPublic,
    CheckoutUpdate,
)
from polar.checkout.service import NotOpenCheckout, PaymentError
from polar.checkout.service import checkout as checkout_service
from polar.checkout.tasks import checkout_success, verify_asaas_card
from polar.config import settings
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import NotPermitted
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL, AsaasClientError
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.tasks import initial_payment, payment_webhook
from polar.kit.trial import TrialInterval
from polar.models import Checkout, Organization, User, UserOrganization
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderStatus
from polar.models.subscription import SubscriptionStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.subscription.repository import SubscriptionRepository
from polar.version import V2027_01
from polar.worker import SQLAlchemyMiddleware
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_checkout_link, create_product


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
            is_tax_applicable=False,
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
            ({}, PaymentProcessor.stripe, 590),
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
            is_tax_applicable=False,
        )
        organization.default_presentment_currency = PresentmentCurrency.brl
        await save_fixture(organization)
        link = await create_checkout_link(save_fixture, products=[product])
        stripe = await checkout_service.checkout_link_create(session, link)
        assert stripe.payment_processor == PaymentProcessor.stripe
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
        assert stripe.asaas_connection_id is None
        assert stripe.payment_processor == PaymentProcessor.stripe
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
        manual = scenario.startswith("manual") or scenario == "trial"
        if manual:
            mocker.patch.object(settings, "ASAAS_LOCAL_MANUAL_RENEWALS", True)
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=SubscriptionRecurringInterval.year
            if scenario == "trial"
            else SubscriptionRecurringInterval.month
            if manual or scenario == "recurring"
            else None,
            trial_interval=TrialInterval.day if scenario == "trial" else None,
            trial_interval_count=7 if scenario == "trial" else None,
            prices=[(2990, "brl")],
            is_tax_applicable=False,
        )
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
            [] if scenario == "recurring" else ["card"]
        )
        assert not checkout.payment_processor_metadata
        confirm = CheckoutConfirmAsaas.model_validate(
            {
                "customer_email": "buyer@example.com",
                "customer_name": "Test Buyer",
                "customer_billing_address": {
                    "country": "BR",
                    "state": "SP",
                    "city": "Sao Paulo",
                    "postal_code": "01001-000",
                    "line1": "Praca da Se, 100",
                },
                "asaas_test_card": "visa_declined" if scenario == "decline" else "visa",
            }
        )
        url = SANDBOX_API_BASE_URL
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
            "creditCard": {"creditCardNumber": "2220", "creditCardBrand": "VISA"},
        }
        return checkout, confirm, charge

    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        ["manual", "trial", "manual_timeout", "manual_expired", "manual_declined"],
    )
    async def test_local_subscription(
        self,
        scenario: str,
        mocker: MockerFixture,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        card_checkout: tuple[Checkout, CheckoutConfirmAsaas, dict[str, object]],
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        checkout, confirm, charge = card_checkout
        orders = OrderRepository.from_session(session)
        url = SANDBOX_API_BASE_URL
        missing = {"totalCount": 0, "data": []}
        lookups = [
            httpx2.Response(200, json=missing),
            httpx2.Response(200, json={"totalCount": 1, "data": [charge]}),
        ]
        http_mocks["GET", f"{url}/payments"] = Mock(side_effect=lookups)
        post = http_mocks["POST", f"{url}/payments"] = Mock(
            return_value=httpx2.Response(200, json=charge)
        )
        with pytest.raises(PaymentError, match="Missing buyer IP"):
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
        tokenize = http_mocks["POST", f"{url}/creditCard/tokenizeCreditCard"] = Mock(
            return_value=httpx2.Response(
                200,
                json={
                    "creditCardNumber": "2220",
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
        assert not CheckoutPublic.model_validate(checkout).payment_processor_metadata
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
        if scenario == "trial":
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
                post.return_value = httpx2.Response(400)
            await initial_payment(checkout.id)
            if scenario in {"manual_declined", "manual_expired"}:
                await initial_payment(checkout.id)
                await session.refresh(checkout)
                assert checkout.status == CheckoutStatus.failed
                assert post.call_count == (0 if scenario == "manual_expired" else 1)
                assert await orders.get_earliest_by_checkout_id(checkout.id) is None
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
            SubscriptionStatus.trialing
            if scenario == "trial"
            else SubscriptionStatus.active
        )
        assert subscription.payment_method_id
        (first,) = await orders.get_all_by_subscription(subscription.id)
        assert first.checkout_id == checkout.id
        assert first.paid
        assert first.invoice_number
        assert first.total_amount == (0 if scenario == "trial" else 2990)

    @pytest.mark.auth
    @pytest.mark.parametrize(
        "scenario",
        [
            "success",
            "decline",
            "timeout",
            "mismatch",
            "risk",
            "recurring",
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
        if scenario == "recurring":
            with pytest.raises(PaymentError, match="one-time BRL price"):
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
        if scenario == "ambiguous":
            with pytest.raises(AsaasClientError, match="Ambiguous"):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
                )
            post.assert_not_called()
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            return
        if scenario == "decline":
            with pytest.raises(PaymentError):
                await checkout_service.confirm(
                    session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
                )
            assert checkout.status == CheckoutStatus.open
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            return
        await checkout_service.confirm(
            session, auth_subject, checkout, confirm, ip_address="192.0.2.2"
        )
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
                await verify_asaas_card(checkout.id, "cus_test", payment_id)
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
