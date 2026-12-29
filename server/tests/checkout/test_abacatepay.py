import asyncio
import base64
import hmac
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx2
import pytest
import time_machine
from dramatiq import Retry
from polar_currency import PresentmentCurrency
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from polar.auth.models import AuthSubject
from polar.checkout.schemas import (
    CheckoutConfirmAbacatePay,
    CheckoutProductsCreate,
    CheckoutPublic,
)
from polar.checkout.service import NotOpenCheckout, PaymentError
from polar.checkout.service import checkout as checkout_service
from polar.config import Environment, settings
from polar.dispute.repository import DisputeRepository
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.external_event.repository import ExternalEventRepository
from polar.external_event.service import external_event as external_event_service
from polar.integrations.abacatepay.client import ProviderError, UncertainCharge
from polar.integrations.abacatepay.reconciliation import process
from polar.integrations.abacatepay.repository import (
    AttemptRepository,
    ConnectionRepository,
)
from polar.integrations.abacatepay.schemas import AbacatePayCard, AbacatePayCredentials
from polar.integrations.abacatepay.service import ConnectionConflict
from polar.integrations.abacatepay.service import abacatepay as abacatepay_service
from polar.integrations.abacatepay.tasks import (
    initial_payment,
    process_refund,
    renewal,
    webhook,
)
from polar.integrations.abacatepay.webhooks import PUBLIC_KEY, Transparent
from polar.kit.db.postgres import create_async_sessionmaker
from polar.kit.encryption import get_key_provider
from polar.metrics.repository import MetricDashboardRepository
from polar.metrics.schemas import NetSalesParams
from polar.models import Checkout, Organization, User, UserOrganization
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.checkout import CheckoutStatus
from polar.models.dispute import DisputeStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderStatus
from polar.models.payment import PaymentTrigger
from polar.models.refund import RefundReason, RefundStatus
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.order.tasks import create_subscription_order
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.redis import Redis
from polar.refund.repository import RefundRepository
from polar.refund.service import refund as refund_service
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.tasks import subscription_cycle
from polar.version import V2027_01
from polar.worker import RedisMiddleware, SQLAlchemyMiddleware
from tests.fixtures.database import SaveFixture, save_fixture_factory
from tests.fixtures.random_objects import (
    create_checkout,
    create_checkout_link,
    create_customer,
    create_organization,
    create_product,
)
from tests.integrations.abacatepay.fixtures import (
    CUSTOMER,
    PAYMENT,
    STORE,
    page,
    success,
)

BASE = "https://api.abacatepay.com/v2"
CREDENTIALS = {
    "api_key": "abc_dev_test",
    "public_key": "pk_test",
    "webhook_secret": "a-separate-test-secret-for-this-store",
    "off_session": True,
}


@pytest.mark.anyio
@pytest.mark.auth
@pytest.mark.api_version(V2027_01)
class TestAbacatePay:
    @pytest.fixture
    async def connected(
        self,
        request: pytest.FixtureRequest,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        http_mocks: dict[tuple[str, str], Mock],
        client: httpx2.AsyncClient,
        mocker: MockerFixture,
    ) -> None:
        http_mocks["GET", f"{BASE}/stores/get"] = Mock(
            return_value=success({"id": STORE.id})
        )
        http_mocks["GET", f"{BASE}/transparents/list"] = Mock(return_value=page())
        http_mocks["GET", f"{BASE}/transparents/quote"] = Mock(
            return_value=success(
                {"installments": [{"installmentCount": 1, "total": 100}]}
            )
        )
        url = f"/v1/organizations/{organization.id}/payment-providers/abacatepay"
        credentials = CREDENTIALS
        if getattr(request, "param", None) == Environment.production:
            mocker.patch(
                "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
            )
            mocker.patch.object(settings, "ENV", Environment.production)
            assert (await client.put(url, json=credentials)).status_code == 400
            credentials = {**credentials, "api_key": "abc_prod_test"}
        response = await client.put(url, json=credentials)
        assert response.status_code == 200, response.text
        assert str(credentials["api_key"]) not in response.text
        assert response.json()["webhook_url"]
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                bind=await session.connection(),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ),
        )

    async def test_store_isolation(
        self,
        connected: None,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        with pytest.raises(ConnectionConflict):
            await abacatepay_service.configure(
                session,
                organization_second,
                AbacatePayCredentials.model_validate(CREDENTIALS),
                save=True,
            )
        http_mocks["GET", f"{BASE}/stores/get"].return_value = success(
            {"id": "store_other"}
        )
        await abacatepay_service.configure(
            session,
            organization_second,
            AbacatePayCredentials.model_validate(
                {**CREDENTIALS, "api_key": "abc_dev_other", "public_key": "pk_other"}
            ),
            save=True,
        )
        connections = ConnectionRepository.from_session(session)
        first = await connections.active(organization.id)
        second = await connections.active(organization_second.id)
        assert first is not None
        assert second is not None
        assert first.store_id != second.store_id
        assert await connections.pinned(organization_second.id, first.id) is None
        assert await connections.pinned(organization.id, second.id) is None
        mocker.patch.object(settings, "ENV", Environment.production)
        assert await connections.active(organization.id) is None
        assert await connections.pinned(organization_second.id, second.id) is None

    async def test_link_pins_original_connection(
        self,
        connected: None,
        organization: Organization,
        session: AsyncSession,
        client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=None,
            prices=[(4700, "brl")],
        )
        organization.default_presentment_currency = PresentmentCurrency.brl
        await save_fixture(organization)
        link = await create_checkout_link(save_fixture, products=[product])
        original = await checkout_service.checkout_link_create(session, link)
        url = f"/v1/organizations/{organization.id}/payment-providers/"
        assert (await client.post(url + "abacatepay/test")).status_code == 200
        assert (await client.put(url, json={"processor": None})).status_code == 200
        http_mocks["GET", f"{BASE}/stores/get"].return_value = success(
            {"id": "store_replacement"}
        )
        assert (
            await client.put(
                url + "abacatepay",
                json={
                    **CREDENTIALS,
                    "api_key": "abc_dev_replacement",
                    "public_key": "pk_replacement",
                },
            )
        ).status_code == 200
        fresh = await checkout_service.checkout_link_create(session, link)
        assert fresh.abacatepay_connection_id != original.abacatepay_connection_id
        assert fresh.payment_processor_metadata["publishable_key"] == "pk_replacement"
        pinned = await ConnectionRepository.from_session(session).pinned(
            organization.id, original.abacatepay_connection_id
        )
        assert pinned is not None
        assert not pinned.enabled
        assert pinned.store_id == STORE.id

    @pytest.fixture
    async def purchase(
        self,
        connected: None,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        organization: Organization,
        save_fixture: SaveFixture,
        auth_subject: AuthSubject[User],
        interval: SubscriptionRecurringInterval | None,
    ) -> Checkout:
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=interval,
            prices=[(4700, "brl")],
        )
        checkout = await checkout_service.create(
            session,
            CheckoutProductsCreate(
                products=[product.id], currency=PresentmentCurrency.brl
            ),
            auth_subject,
        )
        assert checkout.payment_processor == PaymentProcessor.abacatepay
        assert checkout.asaas_connection_id is None
        assert checkout.payment_method_types == ["card"]
        body = {
            "customer_email": CUSTOMER.email,
            "customer_name": CUSTOMER.name,
            "customer_billing_address": {
                "country": "BR",
                "state": "SP",
                "city": "Sao Paulo",
                "postal_code": "01001-000",
                "line1": "Praca da Se, 100",
            },
            "abacatepay": {
                "token": "ctok_test",
                "tax_id": CUSTOMER.taxId,
                "cellphone": CUSTOMER.cellphone,
                "auto_renew": interval is not None,
            },
        }
        confirm = CheckoutConfirmAbacatePay.model_validate(body)
        if interval:
            client_secret = checkout.client_secret
            assert confirm.abacatepay
            without_consent = confirm.model_copy(
                update={
                    "abacatepay": confirm.abacatepay.model_copy(
                        update={"auto_renew": False}
                    )
                }
            )
            with pytest.raises(PaymentError):
                async with session.begin_nested():
                    await checkout_service.confirm(
                        session, auth_subject, checkout, without_consent
                    )
            checkout = await checkout_service.get_by_client_secret(
                session, client_secret
            )
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
        else:
            url = f"/v1/checkouts/client/{checkout.client_secret}/confirm"
            blocked = await client.post(
                url, json={**body, "abacatepay": {"cardToken": "sensitive-fake-input"}}
            )
            assert blocked.status_code == 400
            assert "sensitive-fake-input" not in blocked.text
            response = await client.post(url, json=body)
            assert response.status_code == 200, response.text
            assert "ctok_test" not in response.text
            assert "abacatepay_attempt" not in response.text
            checkout = await checkout_service.get_by_client_secret(
                session, checkout.client_secret
            )
        await session.flush()
        with pytest.raises(NotOpenCheckout):
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
        assert checkout.status == CheckoutStatus.confirmed
        metadata = CheckoutPublic.model_validate(checkout).payment_processor_metadata
        assert metadata == {
            "publishable_key": "pk_test",
            "environment": "production" if settings.is_production() else "sandbox",
            "off_session": "true",
            "intent_status": "processing",
        }
        return checkout

    @pytest.mark.parametrize("interval", [None])
    async def test_retry_after_decline(
        self,
        purchase: Checkout,
        session: AsyncSession,
        client: httpx2.AsyncClient,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        original = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])
        post = http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
            return_value=httpx2.Response(
                400,
                json={
                    "success": False,
                    "error": "Não foi possível processar o pagamento com este cartão",
                },
            )
        )
        # Keep the actor's job queue context separate from the next API request.
        await asyncio.ensure_future(initial_payment(original))
        await session.refresh(purchase)
        assert purchase.status == CheckoutStatus.open
        assert "abacatepay_attempt" not in purchase.payment_processor_metadata
        orders = OrderRepository.from_session(session)
        assert await orders.get_earliest_by_checkout_id(purchase.id) is None
        response = await client.post(
            f"/v1/checkouts/client/{purchase.client_secret}/confirm",
            json={
                "abacatepay": {
                    "token": "ctok_replacement",
                    "tax_id": CUSTOMER.taxId,
                    "cellphone": CUSTOMER.cellphone,
                    "auto_renew": False,
                }
            },
        )
        assert response.status_code == 200, response.text
        purchase = await checkout_service.get_by_client_secret(
            session, purchase.client_secret
        )
        replacement = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])
        assert replacement != original
        post.return_value = success(
            {
                **PAYMENT,
                "metadata": {
                    "polarAttemptId": str(replacement),
                    "polarCustomerId": str(purchase.customer_id),
                },
            }
        )
        await initial_payment(original)
        await initial_payment(replacement)
        assert post.call_count == 2
        assert (
            json.loads(post.call_args.args[0].content)["data"]["token"]
            == "ctok_replacement"
        )
        order = await orders.get_earliest_by_checkout_id(purchase.id)
        assert order
        assert order.paid

    @pytest.mark.parametrize(
        ("interval", "settled"),
        [(None, False), (SubscriptionRecurringInterval.month, False), (None, True)],
    )
    async def test_full_refund(
        self,
        settled: bool,
        purchase: Checkout,
        session: AsyncSession,
        client: httpx2.AsyncClient,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        reference = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])
        payment = {
            **PAYMENT,
            "metadata": {
                "polarAttemptId": str(reference),
                "polarCustomerId": str(purchase.customer_id),
            },
        }
        http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
            return_value=success(payment)
        )
        await initial_payment(reference)
        order = await OrderRepository.from_session(session).get_earliest_by_checkout_id(
            purchase.id
        )
        assert order
        request = {
            "order_id": str(order.id),
            "amount": 4700,
            "reason": "customer_request",
            "comment": "Merchant only",
        }
        partial = await client.post("/v1/refunds/", json={**request, "amount": 4699})
        assert partial.status_code == 403
        enqueue = mocker.patch("polar.refund.service.enqueue_job")
        response = await client.post("/v1/refunds/", json=request)
        assert response.status_code == 201, response.text
        refund_id = UUID(response.json()["id"])
        enqueue.assert_called_once_with("abacatepay.refund", refund_id)
        assert (await client.post("/v1/refunds/", json=request)).status_code == 409
        lookup = http_mocks["GET", f"{BASE}/transparents/get"] = Mock(
            return_value=success(payment)
        )
        post = http_mocks["POST", f"{BASE}/transparents/refund"] = Mock(
            return_value=success({})
        )
        if settled:
            lookup.return_value = success({**payment, "status": "PAID"})
            post.return_value = httpx2.Response(
                400,
                json={
                    "success": False,
                    "error": "Não é possível reembolsar pelo cartão porque essa venda já foi liquidada. Faça um Pix para o comprador final.",
                },
            )
            await process_refund(refund_id)
            await process_refund(refund_id)
            post.assert_called_once()
            failed = await RefundRepository.from_session(session).get_by_id(refund_id)
            assert failed
            assert failed.status == RefundStatus.failed
            unchanged = await OrderRepository.from_session(session).get_by_id(order.id)
            assert unchanged
            assert unchanged.status == OrderStatus.paid
            assert unchanged.refunded_amount == 0
            return
        await process_refund(refund_id)
        with pytest.raises(Retry):
            await process_refund(refund_id)
        lookup.return_value = success({**payment, "status": "REFUNDED"})
        await process_refund(refund_id)
        await process_refund(refund_id)
        post.assert_called_once()
        assert json.loads(post.call_args.args[0].content) == {"id": PAYMENT["id"]}
        (refund,) = await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        assert refund.id == refund_id
        assert refund.succeeded
        assert refund.subscription_id == order.subscription_id
        updated = await OrderRepository.from_session(session).get_by_id(order.id)
        assert updated
        assert updated.refunded

    @pytest.mark.parametrize("interval", [SubscriptionRecurringInterval.month])
    async def test_approved_without_reusable_card(
        self,
        purchase: Checkout,
        session: AsyncSession,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        reference = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])
        payment = {
            **PAYMENT,
            "cardToken": None,
            "metadata": {
                "polarAttemptId": str(reference),
                "polarCustomerId": str(purchase.customer_id),
            },
        }
        post = http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
            return_value=success(payment)
        )
        lookup = http_mocks["GET", f"{BASE}/transparents/get"] = Mock(
            return_value=success(payment)
        )
        await initial_payment(reference)
        await initial_payment(reference)
        row = await AttemptRepository.from_session(session).get(reference)
        assert row
        assert row.payment.is_succeeded
        assert row.token is None
        assert row.payer is None
        subscription = await SubscriptionRepository.from_session(
            session
        ).get_by_checkout_id(purchase.id)
        assert subscription
        assert subscription.payment_method_id is None
        (order,) = await OrderRepository.from_session(session).get_all_by_subscription(
            subscription.id
        )
        assert order.paid
        post.assert_called_once()
        lookup.assert_called_once()

    @pytest.mark.parametrize("interval", [None])
    @pytest.mark.parametrize(
        ("resolution", "expected"),
        [("PAID", DisputeStatus.won), ("REFUNDED", DisputeStatus.lost)],
    )
    async def test_lost_response_pending_webhook_and_settlement(
        self,
        resolution: str,
        expected: DisputeStatus,
        mocker: MockerFixture,
        purchase: Checkout,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        reference = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])
        post = http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
            side_effect=httpx2.ReadTimeout("lost")
        )
        # A nested test savepoint would roll back the independent claim with the actor.
        with pytest.raises(UncertainCharge):
            await process(session, reference)
        submitted = await AttemptRepository.from_session(session).get(reference)
        assert submitted
        assert submitted.submitted_at
        assert submitted.token is None
        data = json.loads(post.call_args.args[0].content)["data"]
        assert data["token"] == "ctok_test"
        payment = {
            **PAYMENT,
            "metadata": data["metadata"],
            "updatedAt": "2026-01-31T23:59:00Z",
            "platformFee": 180,
        }
        http_mocks["GET", f"{BASE}/transparents/list"] = Mock(
            return_value=page(payment)
        )
        lookup = http_mocks["GET", f"{BASE}/transparents/get"] = Mock(
            return_value=success({**payment, "status": "PENDING"})
        )
        with pytest.raises(Retry):
            await initial_payment(reference)
        orders = OrderRepository.from_session(session)
        assert await orders.get_earliest_by_checkout_id(purchase.id) is None
        assert purchase.status == CheckoutStatus.confirmed
        enqueued = mocker.patch("polar.external_event.service.enqueue_job")
        connection = purchase.abacatepay_connection_id
        url = f"/v1/integrations/abacatepay/webhook/{connection}"
        body = json.dumps(
            {
                "event": "transparent.completed",
                "id": "evt_test",
                "devMode": True,
                "apiVersion": 2,
                "data": {
                    "payerInformation": {"method": "CARD"},
                    "transparent": payment,
                },
            }
        ).encode()
        assert (await client.post(url, content=body)).status_code == 401
        headers = {
            "X-Webhook-Secret": str(CREDENTIALS["webhook_secret"]),
            "X-Webhook-Signature": base64.b64encode(
                hmac.digest(PUBLIC_KEY, body, "sha256")
            ).decode(),
        }
        for _ in range(2):
            assert (
                await client.post(url, content=body, headers=headers)
            ).status_code == 200
        event = await ExternalEventRepository.from_session(
            session
        ).get_by_source_and_external_id(
            ExternalEventSource.abacatepay, f"{connection}:evt_test"
        )
        assert event
        assert "cardToken" not in str(event.data)
        enqueued.assert_called_once_with("abacatepay.webhook", event.id, delay=None)
        lookup.return_value = success(payment)
        await webhook(event.id)
        await webhook(event.id)
        await initial_payment(reference)
        order = await orders.get_earliest_by_checkout_id(purchase.id)
        assert order
        assert order.paid
        row = await AttemptRepository.from_session(session).get(reference)
        assert row
        assert row.submitted_at
        assert row.token is None
        assert row.payer is None
        assert connection
        notification = Transparent.model_validate(payment)
        for status in ("PAID", "APPROVED"):
            lookup.return_value = success(
                {**payment, "status": status, "updatedAt": "2026-02-01T00:00:10Z"}
            )
            await process(
                session,
                reference,
                connection_id=connection,
                event=notification,
                event_type="transparent.completed",
            )
        assert row.payment.processor_metadata["status"] == "PAID"
        assert row.payment.processor_id == f"abacatepay:{connection}:card_test"
        report = MetricDashboardRepository.from_session(session)
        filters = NetSalesParams(
            organization_id=order.organization_id,
            connection_id=connection,
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 2, 1, tzinfo=UTC),
        )
        assert not await report.net_sales(filters, AsaasEnvironment.production)
        (sale,) = await report.net_sales(filters, AsaasEnvironment.sandbox)
        assert sale["net_sales"] == 4700
        assert sale["after_fees"] == 4520
        assert (
            len(
                await PaymentRepository.from_session(session).get_all_by_order(order.id)
            )
            == 1
        )
        for index, status in enumerate(("UNDER_DISPUTE", resolution, resolution)):
            lookup.return_value = success(
                {**payment, "status": status, "updatedAt": "2026-02-05T00:00:00Z"}
            )
            dispute_event = await external_event_service.enqueue(
                session,
                ExternalEventSource.abacatepay,
                "abacatepay.webhook",
                f"{connection}:adjustment_{index}",
                {**event.data, "event": "transparent.disputed"},
            )
            await webhook(dispute_event.id)
        (dispute,) = await DisputeRepository.from_session(session).get_all_by_order(
            order.id
        )
        assert dispute.status == expected
        refunds = await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        await session.refresh(order)
        filters.start = filters.end
        filters.end = datetime(2026, 3, 1, tzinfo=UTC)
        adjustments = await report.net_sales(filters, AsaasEnvironment.sandbox)
        if expected == DisputeStatus.won:
            assert order.status == OrderStatus.paid
            assert not refunds
            assert not adjustments
        else:
            assert order.refunded
            (loss,) = adjustments
            assert loss["refunds"] == 4700
            assert loss["chargeback_losses"] == 0
            assert loss["net_sales"] == -4700
            (refund,) = refunds
            assert refund.total_amount == order.total_amount
            assert refund.processor == PaymentProcessor.abacatepay
        post.assert_called_once()

    @pytest.mark.parametrize(
        ("interval", "cancel", "connected"),
        [
            (SubscriptionRecurringInterval.month, False, Environment.testing),
            (SubscriptionRecurringInterval.year, False, Environment.testing),
            (SubscriptionRecurringInterval.month, True, Environment.testing),
            (SubscriptionRecurringInterval.year, False, Environment.production),
        ],
        indirect=["connected"],
    )
    async def test_subscription_cycle(
        self,
        purchase: Checkout,
        session: AsyncSession,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
        redis: Redis,
        interval: SubscriptionRecurringInterval,
        cancel: bool,
    ) -> None:
        reference = UUID(purchase.payment_processor_metadata["abacatepay_attempt"])

        def charge(request: httpx2.Request) -> httpx2.Response:
            if settings.is_production():
                assert request.headers["authorization"] == "Bearer abc_prod_test"
            data = json.loads(request.content)["data"]
            if "token" not in data:
                assert data["cardToken"] == PAYMENT["cardToken"]
            return success(
                {
                    **PAYMENT,
                    "devMode": not settings.is_production(),
                    "id": f"card_{data['metadata']['polarAttemptId']}",
                    "metadata": data["metadata"],
                    "updatedAt": datetime.now(UTC).isoformat(),
                }
            )

        post = http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
            side_effect=charge
        )
        await initial_payment(reference)
        await initial_payment(reference)
        subscription = await SubscriptionRepository.from_session(
            session
        ).get_by_checkout_id(purchase.id)
        assert subscription
        assert subscription.payment_method_id == reference
        row = await AttemptRepository.from_session(session).get(reference)
        assert row
        assert row.consented_at
        assert row.token
        assert str(PAYMENT["cardToken"]) not in row.token.encrypted_value
        orders = OrderRepository.from_session(session)
        (first,) = await orders.get_all_by_subscription(subscription.id)
        assert first.paid
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        jobs = mocker.patch("polar.subscription.service.enqueue_job")
        assert subscription.current_period_end
        with time_machine.travel(subscription.current_period_end, tick=False):
            await subscription_cycle(subscription.id)
            await subscription_cycle(subscription.id)
            (job,) = [
                call
                for call in jobs.call_args_list
                if call.args[0] == "order.create_subscription_order"
            ]
            for _ in range(2):
                await create_subscription_order(*job.args[1:], **job.kwargs, force=True)
            (invoice,) = [
                o
                for o in await orders.get_all_by_subscription(subscription.id)
                if o.id != first.id
            ]
            payments = PaymentRepository.from_session(session)
            attempt = await payments.get_pending_renewal(
                invoice.id, PaymentProcessor.abacatepay
            )
            assert attempt
            assert invoice.payment_processor_metadata["environment"] == (
                "production" if settings.is_production() else "sandbox"
            )
            if cancel:
                subscription.cancel_at_period_end = True
                await session.flush()
                await renewal(attempt.id)
                await renewal(attempt.id)
                await session.refresh(invoice)
                assert not invoice.paid
                post.assert_called_once()
                return
            if interval == SubscriptionRecurringInterval.month:
                post.side_effect = lambda _: httpx2.Response(
                    400, json={"success": False, "error": "Card token not found"}
                )
                await renewal(attempt.id)
                await session.refresh(
                    invoice,
                    attribute_names=[
                        "status",
                        "payment_lock_acquired_at",
                        "payment_processor_metadata",
                        "organization",
                        "next_payment_attempt_at",
                    ],
                )
                await session.refresh(subscription)
                assert invoice.status == OrderStatus.pending
                assert not invoice.paid
                assert invoice.payment_lock_acquired_at is None
                queued = mocker.patch(
                    "polar.integrations.abacatepay.service.enqueue_job"
                )
                async with order_service.acquire_payment_lock(session, invoice):
                    attempt = await abacatepay_service.queue_renewal(
                        session, subscription, invoice, PaymentTrigger.retry_customer
                    )
                queued.assert_called_once_with("abacatepay.renewal", attempt.id)
                post.side_effect = charge
            await renewal(attempt.id)
            await renewal(attempt.id)
            await session.refresh(invoice)
            assert invoice.paid
            assert len(await orders.get_all_by_subscription(subscription.id)) == 2
            filters = NetSalesParams(
                organization_id=invoice.organization_id,
                connection_id=purchase.abacatepay_connection_id,
                start=first.created_at - timedelta(days=1),
                end=datetime.now(UTC) + timedelta(days=1),
            )
            (sales,) = await MetricDashboardRepository.from_session(session).net_sales(
                filters,
                AsaasEnvironment.production
                if settings.is_production()
                else AsaasEnvironment.sandbox,
            )
            assert sales["net_sales"] == 9400
            assert sales["gateway_fees"] is None
            assert sales["after_fees"] is None
            assert post.call_count == (
                3 if interval == SubscriptionRecurringInterval.month else 2
            )


@pytest.mark.anyio
async def test_concurrent_redelivery_after_worker_rollback(
    isolated_database_engine: AsyncEngine,
    mocker: MockerFixture,
    http_mocks: dict[tuple[str, str], Mock],
) -> None:
    sessions = create_async_sessionmaker(isolated_database_engine)
    mocker.patch.object(SQLAlchemyMiddleware, "get_async_session", side_effect=sessions)
    store_id = f"store_{uuid4()}"
    http_mocks["GET", f"{BASE}/stores/get"] = Mock(
        return_value=success({"id": store_id})
    )
    listing = http_mocks["GET", f"{BASE}/transparents/list"] = Mock(return_value=page())
    http_mocks["GET", f"{BASE}/transparents/quote"] = Mock(
        return_value=success({"installments": [{"installmentCount": 1, "total": 100}]})
    )
    async with sessions.begin() as setup:
        save = save_fixture_factory(setup)
        organization = await create_organization(save)
        await abacatepay_service.configure(
            setup,
            organization,
            AbacatePayCredentials.model_validate(CREDENTIALS),
            save=True,
        )
        connection = await ConnectionRepository.from_session(setup).active(
            organization.id
        )
        assert connection
        product = await create_product(
            save,
            organization=organization,
            recurring_interval=None,
            prices=[(4700, "brl")],
        )
        customer = await create_customer(
            save, organization=organization, stripe_customer_id=None
        )
        checkout = await create_checkout(
            save,
            products=[product],
            customer=customer,
            currency="brl",
            payment_processor=PaymentProcessor.abacatepay,
            status=CheckoutStatus.confirmed,
            payment_processor_metadata={"publishable_key": "pk_test"},
        )
        checkout.abacatepay_connection_id = connection.id
        checkout.customer_name = CUSTOMER.name
        checkout.customer_email = customer.email
        await abacatepay_service.confirm(
            setup,
            checkout,
            AbacatePayCard.model_validate(
                {
                    "token": "ctok_test",
                    "tax_id": CUSTOMER.taxId,
                    "cellphone": CUSTOMER.cellphone,
                    "auto_renew": False,
                }
            ),
        )
        reference = UUID(checkout.payment_processor_metadata["abacatepay_attempt"])
    post = http_mocks["POST", f"{BASE}/transparents/create"] = Mock(
        side_effect=httpx2.ReadTimeout("lost")
    )
    with pytest.raises(UncertainCharge):
        await initial_payment(reference)
    async with sessions() as observer:
        claim = await AttemptRepository.from_session(observer).get(reference)
        assert claim
        assert claim.submitted_at
        assert claim.token is None
    payment = {
        **PAYMENT,
        "id": f"card_{reference}",
        "metadata": json.loads(post.call_args.args[0].content)["data"]["metadata"],
    }
    listing.return_value = page(payment)
    lookup = http_mocks["GET", f"{BASE}/transparents/get"] = Mock(
        return_value=success({**payment, "status": "PENDING"})
    )
    with pytest.raises(Retry):
        await initial_payment(reference)
    listing.reset_mock()
    lookup.return_value = success(payment)
    async with asyncio.timeout(12):
        await asyncio.gather(initial_payment(reference), initial_payment(reference))
    async with sessions() as observer:
        order = await OrderRepository.from_session(
            observer
        ).get_earliest_by_checkout_id(checkout.id)
        assert order
        assert order.paid
        (sale,) = await PaymentRepository.from_session(observer).get_all_by_order(
            order.id
        )
        assert sale.id == reference
    listing.assert_not_called()
    post.assert_called_once()

    enqueue = mocker.patch("polar.refund.service.enqueue_job")
    async with sessions.begin() as merchant:
        orders = OrderRepository.from_session(merchant)
        paid = await orders.get_by_id(order.id, options=orders.get_eager_options())
        assert paid
        refund = await refund_service.create(
            merchant,
            paid,
            amount=paid.net_amount,
            reason=RefundReason.customer_request,
        )
    enqueue.assert_called_once_with("abacatepay.refund", refund.id)
    refund_post = http_mocks["POST", f"{BASE}/transparents/refund"] = Mock(
        side_effect=httpx2.ReadTimeout("lost refund response")
    )
    with pytest.raises(ProviderError):
        await process_refund(refund.id)
    with pytest.raises(Retry):
        await process_refund(refund.id)
    lookup.return_value = success({**payment, "status": "REFUNDED"})
    async with asyncio.timeout(12):
        await asyncio.gather(process_refund(refund.id), process_refund(refund.id))
    async with sessions() as observer:
        (result,) = await RefundRepository.from_session(observer).get_all_by_order(
            order.id
        )
        assert result.id == refund.id
        assert result.succeeded
        updated = await OrderRepository.from_session(observer).get_by_id(order.id)
        assert updated
        assert updated.refunded_amount == sale.amount
    refund_post.assert_called_once()
