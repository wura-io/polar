import hmac
import json
from time import time
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
import time_machine
from polar_currency import PresentmentCurrency
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import async_sessionmaker

from polar.auth.models import AuthSubject
from polar.checkout.schemas import (
    CheckoutConfirmMercadoPago,
    CheckoutProductsCreate,
    CheckoutPublic,
)
from polar.checkout.service import NotOpenCheckout
from polar.checkout.service import checkout as checkout_service
from polar.config import Environment, settings
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import NotPermitted, PolarError
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.mercadopago.billing import queue_renewal
from polar.integrations.mercadopago.repository import (
    ChargeRepository,
    ConnectionRepository,
)
from polar.integrations.mercadopago.schemas import MercadoPagoSettings
from polar.integrations.mercadopago.service import (
    account_for,
    automatic_payments,
    can_dispatch,
    mercadopago,
)
from polar.integrations.mercadopago.tasks import dispatch, process, webhook
from polar.invoice.generator import Invoice
from polar.models import MercadoPagoConnection, Organization, User, UserOrganization
from polar.models.checkout import CheckoutStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.order.tasks import create_subscription_order
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession
from polar.receipt.generator import Receipt
from polar.redis import Redis
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.tasks import subscription_cycle
from polar.version import V2027_01
from polar.worker import RedisMiddleware, SQLAlchemyMiddleware
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_product

BASE = "https://api.mercadopago.com"
SECRET = "mock-webhook-secret"
KEY = "APP_USR-456-fake-123"
SETTINGS = {
    "access_token": KEY,
    "seller_id": "123",
    "application_id": "456",
    "public_key": f"APP_USR-{uuid4()}",
    "webhook_secret": SECRET,
}


def test_production_permissions_are_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    live = MercadoPagoConnection(
        enabled=True, live_mode=True, application_id="456", seller_id="123"
    )
    with pytest.raises(NotPermitted):
        account_for(live)
    monkeypatch.setattr(settings, "ENV", Environment.production)
    monkeypatch.setattr(settings, "MERCADOPAGO_SANDBOX_AUTOMATIC_PAYMENTS", {"456:123"})
    monkeypatch.setattr(settings, "MERCADOPAGO_PRODUCTION_SELLERS", {"456:124"})
    monkeypatch.setattr(settings, "MERCADOPAGO_PRODUCTION_AUTOMATIC_PAYMENTS", set())
    assert not can_dispatch(live)
    monkeypatch.setattr(settings, "MERCADOPAGO_PRODUCTION_SELLERS", {"456:123"})
    assert can_dispatch(live)
    assert not automatic_payments(live)
    monkeypatch.setattr(
        settings, "MERCADOPAGO_PRODUCTION_AUTOMATIC_PAYMENTS", {"456:123"}
    )
    assert automatic_payments(live)
    live.enabled = False
    assert not automatic_payments(live)
    assert account_for(live).live_mode


@pytest.mark.anyio
@pytest.mark.auth
@pytest.mark.api_version(V2027_01)
class TestBilling:
    @pytest.mark.parametrize(
        "extra",
        [{"confirmation_token_id": "mixed"}, {"mercadopago_auto_renew": "unsafe"}],
    )
    async def test_no_token_echo(
        self, client: httpx2.AsyncClient, extra: dict[str, str]
    ) -> None:
        response = await client.post(
            "/v1/checkouts/client/test/confirm",
            json={
                "mercadopago_card": {"token": "x" * 32, "payment_method_id": "visa"},
                **extra,
            },
        )
        assert response.status_code == 400
        assert "x" * 32 not in response.text

    @pytest.fixture(autouse=True)
    def seller(self, http_mocks: dict[tuple[str, str], Mock]) -> None:
        http_mocks["GET", f"{BASE}/users/me"] = Mock(
            side_effect=lambda _: httpx2.Response(
                200,
                json={
                    "site_id": "MLB",
                    "tags": ["test_user"],
                    "id": 123,
                },
            )
        )

    async def test_account(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        organization: Organization,
        organization_second: Organization,
        user_organization: UserOrganization,
    ) -> None:
        path = f"/v1/organizations/{organization.id}/payment-providers/"
        assert (
            await client.post(path + "mercadopago/test", json=SETTINGS)
        ).status_code == 200
        assert (await client.get(path)).json()["processor"] is None
        invalid = await client.put(
            path + "mercadopago", json={**SETTINGS, "public_key": KEY}
        )
        assert invalid.status_code == 400
        assert KEY not in invalid.text
        response = await client.put(path + "mercadopago", json=SETTINGS)
        assert response.status_code == 200
        assert (await client.get(path)).json() == response.json()
        assert KEY not in response.text
        assert SECRET not in response.text
        connection = await ConnectionRepository.from_session(session).active(
            organization.id
        )
        assert connection
        assert KEY not in connection.access_token.encrypted_value
        with pytest.raises(PolarError, match="bound"):
            await mercadopago.connect(
                session,
                organization_second,
                MercadoPagoSettings.model_validate(SETTINGS),
            )
        assert (
            await asaas_connection.resolve_checkout(
                session, organization_second.id, "brl"
            )
        ) == ("unconfigured", None)
        assert (
            await asaas_connection.resolve_checkout(session, organization.id, "usd")
        ) == ("unconfigured", None)
        assert (await client.put(path, json={"processor": None})).status_code == 200
        assert (
            await asaas_connection.resolve_checkout(session, organization.id, "brl")
        ) == ("unconfigured", None)

    @pytest.mark.parametrize(
        "scenario",
        [
            "timeout",
            "pending",
            "decline",
            "disabled",
            "blocked",
            "unauthorized",
            "month",
            "year",
            "cancel",
            "recover",
        ],
    )
    async def test_charge(
        self,
        scenario: str,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        auth_subject: AuthSubject[User],
        client: httpx2.AsyncClient,
        save_fixture: SaveFixture,
        mocker: MockerFixture,
        redis: Redis,
        http_mocks: dict[tuple[str, str], Mock],
        order: dict[str, Any],
    ) -> None:
        await mercadopago.connect(
            session, organization, MercadoPagoSettings.model_validate(SETTINGS)
        )
        recurring = scenario in {
            "month",
            "year",
            "cancel",
            "blocked",
            "recover",
            "unauthorized",
        }
        if recurring and scenario != "blocked":
            mocker.patch.object(
                settings, "MERCADOPAGO_SANDBOX_AUTOMATIC_PAYMENTS", {"456:123"}
            )
        product = await create_product(
            save_fixture,
            organization=organization,
            prices=[(1001, "brl")],
            recurring_interval=SubscriptionRecurringInterval.year
            if scenario == "year"
            else SubscriptionRecurringInterval.month
            if recurring
            else None,
        )
        checkout = await checkout_service.create(
            session,
            CheckoutProductsCreate(
                products=[product.id], currency=PresentmentCurrency.brl
            ),
            auth_subject,
        )
        assert checkout.payment_processor == PaymentProcessor.mercadopago
        assert checkout.mercadopago_connection_id
        confirm = CheckoutConfirmMercadoPago.model_validate(
            {
                "customer_email": "buyer@example.com",
                "customer_name": "Test Buyer",
                "customer_billing_address": {
                    "country": "BR",
                    "state": "SP",
                    "city": "Sao Paulo",
                    "postal_code": "01001-000",
                    "line1": "Test, 1",
                },
                "mercadopago_card": {"token": "a" * 32, "payment_method_id": "visa"},
                "mercadopago_auto_renew": recurring,
            }
        )
        if scenario == "blocked":
            assert not checkout.payment_method_types
            with pytest.raises(NotPermitted):
                await checkout_service.confirm(session, auth_subject, checkout, confirm)
            return
        http_mocks["POST", BASE + "/v1/customers"] = Mock(
            return_value=httpx2.Response(201, json={"id": "cust", "live_mode": False})
        )
        order["external_reference"] = str(checkout.id)
        transaction = order["transactions"]["payments"][0]
        if recurring:
            transaction["automatic_payments"] = {"payment_profile_id": "profile"}
            order["payer"] = {"customer_id": "cust"}
        post = http_mocks["POST", BASE + "/v1/orders"] = Mock(
            return_value=httpx2.Response(201, json=order)
        )
        if scenario == "timeout":
            post.side_effect = httpx2.ReadTimeout("lost")
            http_mocks["GET", BASE + "/v1/orders"] = Mock(
                side_effect=[
                    httpx2.Response(200, json={"data": [], "paging": {"total": 0}}),
                    httpx2.Response(
                        200, json={"data": [{"id": "ORD123"}], "paging": {"total": 1}}
                    ),
                ]
            )
        elif scenario == "pending":
            post.return_value = httpx2.Response(
                201,
                json={**order, "status": "processing", "status_detail": "in_process"},
            )
        elif scenario == "unauthorized":
            post.return_value = httpx2.Response(
                403,
                headers={"X-Request-Id": "mp-support-id"},
                json={"errors": [{"code": "action_not_allowed", "message": "private"}]},
            )
        elif scenario == "decline":
            order.update(status="failed", status_detail="failed", total_paid_amount="0")
            transaction.update(
                status="failed", status_detail="insufficient_amount", paid_amount="0"
            )
            post.return_value = httpx2.Response(
                402, json={"errors": [{"code": "failed"}], "data": order}
            )
        http_mocks["GET", BASE + "/v1/orders/ORD123"] = Mock(
            side_effect=lambda _: httpx2.Response(200, json=order)
        )
        if scenario == "pending":
            path = f"/v1/checkouts/client/{checkout.client_secret}/confirm"
            response = await client.post(
                path,
                json={
                    **confirm.model_dump(mode="json", exclude_unset=True),
                    "mercadopago_card": {
                        "token": "a" * 32,
                        "payment_method_id": "visa",
                    },
                },
            )
            assert response.status_code == 200
            assert response.json()["status"] == "confirmed"
            assert "a" * 32 not in response.text
            checkout = await checkout_service.get_by_client_secret(
                session, checkout.client_secret
            )
        else:
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
            await session.flush()
        with pytest.raises(NotOpenCheckout):
            await checkout_service.confirm(session, auth_subject, checkout, confirm)
        post.assert_not_called()
        public = CheckoutPublic.model_validate(checkout).model_dump_json()
        assert SETTINGS["public_key"] in public
        assert KEY not in public
        assert "a" * 32 not in public
        if scenario == "disabled":
            await client.put(
                f"/v1/organizations/{organization.id}/payment-providers/",
                json={"processor": None},
            )
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                bind=await session.connection(),
                join_transaction_mode="create_savepoint",
                expire_on_commit=False,
            ),
        )
        await dispatch(checkout.id)
        orders = OrderRepository.from_session(session)
        charge = await ChargeRepository.from_session(session).locked(checkout.id)
        assert charge
        assert charge.claimed_at
        assert charge.card_token is None
        if scenario == "unauthorized":
            await dispatch(checkout.id)
            assert charge.payment.decline_reason == "action_not_allowed"
            assert charge.payment.processor_metadata == {"request_id": "mp-support-id"}
            assert charge.payment.decline_message
            assert "private" not in charge.payment.decline_message
            assert not charge.profile
            assert (
                await SubscriptionRepository.from_session(session).get_by_checkout_id(
                    checkout.id
                )
                is None
            )
        if scenario in {"decline", "disabled", "unauthorized"}:
            assert charge.payment.is_failed
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            assert post.call_count == (0 if scenario == "disabled" else 1)
            return
        if scenario in {"pending", "timeout"}:
            assert charge.payment.status == PaymentStatus.pending
            assert await orders.get_earliest_by_checkout_id(checkout.id) is None
            await process(
                session, checkout.id, connection_id=uuid4(), remote_id="ORD123"
            )
            assert charge.payment.status == PaymentStatus.pending
        if scenario == "pending":
            path = "/v1/integrations/mercadopago/webhook/123?data.id=ORD123"
            event = {
                "type": "order",
                "action": "order.processed",
                "data": {"id": "ORD123", "version": 2},
                "user_id": "123",
                "application_id": "456",
                "live_mode": False,
            }
            ts = int(time())
            digest = hmac.digest(
                SECRET.encode(), f"id:ord123;request-id:abc;ts:{ts};".encode(), "sha256"
            ).hex()
            headers = {"x-request-id": "abc", "x-signature": f"ts={ts},v1={digest}"}
            enqueue = mocker.patch("polar.external_event.service.enqueue_job")
            assert (await client.post(path, json=event)).status_code == 401
            for _ in range(2):
                assert (
                    await client.post(path, json=event, headers=headers)
                ).status_code == 200
            enqueue.assert_called_once()
            await webhook(enqueue.call_args.args[1])
            await webhook(enqueue.call_args.args[1])
            event["data"] = {"id": "ORD123", "version": 1}
            await client.post(path, json=event, headers=headers)
            await webhook(enqueue.call_args.args[1])
        await dispatch(checkout.id)
        post.assert_called_once()
        checkout = await checkout_service.get_by_client_secret(
            session, checkout.client_secret
        )
        await session.refresh(checkout, ["status"])
        assert checkout.status == CheckoutStatus.succeeded
        first = await orders.get_earliest_by_checkout_id(
            checkout.id, options=orders.get_eager_options()
        )
        assert first
        assert first.paid
        assert first.total_amount == 1001
        assert first.net_amount == first.total_amount
        if scenario == "timeout":
            for document in (
                Invoice.from_order(first),
                Receipt.from_order(first, [charge.payment], []),
            ):
                assert document.seller_name == first.organization.display_name
                assert document.seller_address is None
                assert document.statement_descriptor is None
        if not recurring:
            return
        sub = await SubscriptionRepository.from_session(session).get_by_checkout_id(
            checkout.id
        )
        assert sub
        assert sub.payment_method_id == checkout.id
        assert sub.current_period_end
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        cycle_jobs = mocker.patch("polar.subscription.service.enqueue_job")
        with time_machine.travel(sub.current_period_end, tick=False):
            await subscription_cycle(sub.id)
            await subscription_cycle(sub.id)
            (job,) = [
                call
                for call in cycle_jobs.call_args_list
                if call.args[0] == "order.create_subscription_order"
            ]
            await create_subscription_order(*job.args[1:], **job.kwargs, force=True)
            await create_subscription_order(*job.args[1:], **job.kwargs, force=True)
        (invoice,) = [
            item
            for item in await orders.get_all_by_subscription(sub.id)
            if item.id != first.id
        ]
        assert invoice.payment_lock_acquired_at
        assert not invoice.paid
        renewal = await PaymentRepository.from_session(session).get_latest_for_order(
            invoice.id
        )
        assert renewal
        assert renewal.amount == 1001
        if scenario == "cancel":
            sub.cancel_at_period_end = True
            await session.flush()
        transaction["id"] = "PAY456"
        order.update(id="ORD456", external_reference=str(renewal.id))
        if scenario == "recover":
            http_mocks["GET", BASE + "/v1/customers/cust/payment-profiles/profile"] = (
                Mock(
                    return_value=httpx2.Response(
                        200,
                        json={
                            "id": "profile",
                            "status": "PENDING",
                            "payment_methods": [],
                        },
                    )
                )
            )
            await dispatch(renewal.id)
            post.assert_called_once()
            await session.refresh(sub)
            assert sub.status == SubscriptionStatus.past_due
            locked = await orders.get_by_id(
                invoice.id, options=orders.get_eager_options(), for_update=True
            )
            assert locked
            invoice = locked
            await session.refresh(
                invoice,
                [
                    "payment_lock_acquired_at",
                    "next_payment_attempt_at",
                    "payment_processor_metadata",
                ],
            )
            assert invoice.payment_lock_acquired_at is None
            assert invoice.next_payment_attempt_at == sub.past_due_deadline
            queued = mocker.patch("polar.integrations.mercadopago.billing.enqueue_job")
            async with order_service.acquire_payment_lock(session, invoice):
                await queue_renewal(
                    session, invoice, sub, PaymentTrigger.retry_customer
                )
            retry = await PaymentRepository.from_session(session).get_pending_renewal(
                invoice.id, PaymentProcessor.mercadopago
            )
            assert retry
            assert retry.id != renewal.id
            queued.assert_called_once_with("mercadopago.dispatch", retry.id)
            renewal = retry
            order["external_reference"] = str(retry.id)
        post.return_value = httpx2.Response(201, json=order)
        http_mocks["GET", BASE + "/v1/customers/cust/payment-profiles/profile"] = Mock(
            return_value=httpx2.Response(
                200,
                json={
                    "id": "profile",
                    "status": "READY",
                    "payment_methods": [
                        {"id": "visa", "type": "credit_card", "status": "READY"}
                    ],
                },
            )
        )
        await dispatch(renewal.id)
        await dispatch(renewal.id)
        await session.refresh(invoice)
        if scenario == "cancel":
            post.assert_called_once()
            assert not invoice.paid
        else:
            assert invoice.paid
            await session.refresh(sub, ["status"])
            assert sub.status == SubscriptionStatus.active
            assert post.call_count == 2
            payload = json.loads(post.call_args.args[0].content)
            assert (
                payload["transactions"]["payments"][0]["stored_credential"][
                    "payment_initiator"
                ]
                == "merchant"
            )
            assert "token" not in str(payload)
