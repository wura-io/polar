import json
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx2
import pytest
from dramatiq import Message, Retry
from pydantic import SecretStr
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import async_sessionmaker

from polar.benefit.grant.service import benefit_grant as benefit_grant_service
from polar.config import Environment, settings
from polar.dispute.repository import DisputeRepository
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import PolarTaskError
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.card import AsaasPayment
from polar.integrations.asaas.client import (
    PRODUCTION_API_BASE_URL,
    SANDBOX_API_BASE_URL,
)
from polar.integrations.asaas.reconciliation import (
    reconcile_adjustments,
    reconcile_card,
)
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.tasks import payment_webhook, process_refund
from polar.kit.address import Address
from polar.kit.encryption import get_key_provider
from polar.models import Customer, Organization, Payment
from polar.models.checkout import CheckoutStatus
from polar.models.dispute import DisputeStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import (
    OrderBillingReasonInternal,
    OrderStatus,
    RefundAmountTooHigh,
)
from polar.models.refund import RefundStatus
from polar.models.subscription import SubscriptionStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from polar.worker import SQLAlchemyMiddleware, broker
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_checkout,
    create_order,
    create_payment,
    create_product,
    create_refund,
)


@pytest.fixture
async def paid_card(
    request: pytest.FixtureRequest,
    mocker: MockerFixture,
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
    http_mocks: dict[tuple[str, str], Mock],
) -> Payment:
    live = getattr(request, "param", None) == "production"
    if live:
        mocker.patch(
            "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
        )
        mocker.patch.object(settings, "ENV", Environment.production)
    base = PRODUCTION_API_BASE_URL if live else SANDBOX_API_BASE_URL
    http_mocks["GET", f"{base}/myAccount/status"] = Mock(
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
    connection = await AsaasConnectionRepository.from_session(session).get_active(
        organization.id, asaas_connection.environment
    )
    assert connection is not None
    kind = "purchase" if live else getattr(request, "param", "purchase")
    recurring = kind != "purchase"
    product = await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=SubscriptionRecurringInterval.month if recurring else None,
        prices=[(2990, "brl")],
    )
    checkout = await create_checkout(
        save_fixture,
        products=[product],
        currency="brl",
        customer=customer,
        payment_processor=PaymentProcessor.asaas,
        status=CheckoutStatus.succeeded,
        payment_processor_metadata={
            **({"environment": "production"} if live else {}),
            "asaas_customer_id": "cus_test",
            "asaas_payment_id": "pay_test",
        },
    )
    checkout.asaas_connection_id = connection.id
    subscription = None
    if recurring:
        subscription = await create_active_subscription(
            save_fixture, customer=customer, product=product, currency="brl"
        )
        subscription.checkout = checkout
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "asaas_submitted": "true",
        }
    initial = kind in {"purchase", "subscription_create"}
    order = await create_order(
        save_fixture,
        product=product,
        customer=customer,
        currency="brl",
        checkout=checkout if initial else None,
        subscription=subscription,
        billing_reason=OrderBillingReasonInternal(kind),
        subtotal_amount=2990,
    )
    return await create_payment(
        save_fixture,
        organization,
        processor=PaymentProcessor.asaas,
        processor_id="pay_test",
        checkout=checkout if initial else None,
        order=order,
        amount=2990,
        currency="brl",
    )


@pytest.fixture
def charge(paid_card: Payment) -> dict[str, object]:
    return {
        "id": paid_card.processor_id,
        "customer": "cus_test",
        "billingType": "CREDIT_CARD",
        "externalReference": str(paid_card.checkout_id),
        "value": 29.90,
        "deleted": False,
        "status": "RECEIVED",
    }


@pytest.mark.anyio
@pytest.mark.auth
@pytest.mark.usefixtures("user_organization")
class TestProcessRefund:
    @pytest.fixture(autouse=True)
    def worker_sessions(self, session: AsyncSession, mocker: MockerFixture) -> None:
        # The claim and the task have separate identity maps in the worker.
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                session.bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ),
        )

    @pytest.fixture
    def request_body(self, paid_card: Payment) -> dict[str, object]:
        return {
            "order_id": str(paid_card.order_id),
            "amount": 2990,
            "reason": "customer_request",
            "comment": "Private merchant note",
            "metadata": {"case": "example"},
            "revoke_benefits": True,
        }

    @pytest.fixture
    def refund_post(
        self, http_mocks: dict[tuple[str, str], Mock], charge: dict[str, object]
    ) -> Mock:
        base = (
            PRODUCTION_API_BASE_URL
            if settings.is_production()
            else SANDBOX_API_BASE_URL
        )
        http_mocks["GET", f"{base}/payments"] = Mock(
            side_effect=lambda _: httpx2.Response(
                200, json={"totalCount": 1, "data": [charge]}
            )
        )
        post = Mock(return_value=httpx2.Response(200, json={}))
        http_mocks["POST", f"{base}/payments/pay_test/refund"] = post
        return post

    @pytest.mark.parametrize("paid_card", ["production"], indirect=True)
    @pytest.mark.parametrize("amount", [1290, 2990])
    async def test_production_refund(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        amount: int,
        paid_card: Payment,
        request_body: dict[str, object],
        refund_post: Mock,
        charge: dict[str, object],
    ) -> None:
        refund_post.side_effect = httpx2.ReadTimeout("lost response")
        response = await client.post(
            "/v1/refunds/",
            json={**request_body, "amount": amount, "revoke_benefits": False},
        )
        assert response.status_code == 201, response.text
        refund_id = UUID(response.json()["id"])
        await process_refund(refund_id)
        assert (
            json.loads(refund_post.call_args.args[0].content)["value"] == amount / 100
        )
        charge["refunds"] = [{"status": "DONE", "value": amount / 100}]
        if amount == 2990:
            charge["status"] = "REFUNDED"
        with pytest.raises(PolarTaskError, match="Unmatched"):
            await process_refund(refund_id)
        charge["refunds"] = [
            {
                "status": "DONE",
                "value": amount / 100,
                "description": f"Polar {refund_id}",
            }
        ]
        await process_refund(refund_id)
        await process_refund(refund_id)
        refund_post.assert_called_once()
        assert paid_card.order_id
        order = await OrderRepository.from_session(session).get_by_id(
            paid_card.order_id
        )
        assert order is not None
        assert order.refunded_amount == amount

    @pytest.mark.auth(AuthSubjectFixture(subject="organization_second"))
    async def test_other_organization(
        self,
        client: httpx2.AsyncClient,
        request_body: dict[str, object],
        mocker: MockerFixture,
    ) -> None:
        enqueue = mocker.patch("polar.refund.service.enqueue_job")
        response = await client.post("/v1/refunds/", json=request_body)
        assert response.status_code == 422
        assert "Order not found" in response.text
        enqueue.assert_not_called()

    @pytest.mark.parametrize("previous_refund", [False, True])
    async def test_partial_refund_blocked(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        paid_card: Payment,
        request_body: dict[str, object],
        previous_refund: bool,
        mocker: MockerFixture,
    ) -> None:
        order = paid_card.order
        assert order is not None
        if previous_refund:
            order.update_refunds(1)
            await session.flush()
        enqueue = mocker.patch("polar.refund.service.enqueue_job")
        response = await client.post(
            "/v1/refunds/", json={**request_body, "amount": 2989}
        )
        assert response.status_code == 403
        assert "Only full refunds" in response.json()["detail"]
        assert not await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        enqueue.assert_not_called()

    @pytest.mark.parametrize("submitted", [False, True])
    async def test_previously_queued_partial_refund(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        paid_card: Payment,
        refund_post: Mock,
        charge: dict[str, object],
        submitted: bool,
    ) -> None:
        order = paid_card.order
        assert order is not None
        refund = await create_refund(
            save_fixture,
            order,
            paid_card,
            processor=PaymentProcessor.asaas,
            processor_id="Polar legacy",
            processor_reason="submitted" if submitted else "requested",
            status=RefundStatus.pending,
            amount=1495,
            currency="brl",
        )
        if submitted:
            charge["refunds"] = [
                {"description": refund.processor_id, "value": 14.95, "status": "DONE"}
            ]
        await process_refund(refund.id)
        await session.refresh(refund)
        await session.refresh(order)
        assert refund.status == (
            RefundStatus.succeeded if submitted else RefundStatus.failed
        )
        assert order.refunded_amount == (1495 if submitted else 0)
        refund_post.assert_not_called()

    @pytest.mark.parametrize(
        "paid_card",
        ["subscription_create", "subscription_cycle", "subscription_update"],
        indirect=True,
    )
    async def test_subscription_refund(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        paid_card: Payment,
        request_body: dict[str, object],
        refund_post: Mock,
        charge: dict[str, object],
        mocker: MockerFixture,
    ) -> None:
        order = paid_card.order
        assert order is not None
        assert order.subscription_id is not None
        order.billing_address = Address.model_validate({"country": "BR"})
        await session.flush()
        if paid_card.checkout_id is None:
            reference = paid_card.id
            if order.billing_reason == OrderBillingReasonInternal.subscription_cycle:
                reference = uuid4()
                paid_card.processor_metadata = {"charge_reference": str(reference)}
                await session.flush()
            charge["externalReference"] = str(reference)
        revoke = mocker.spy(benefit_grant_service, "enqueue_benefits_grants")
        request_body["revoke_benefits"] = False
        response = await client.post("/v1/refunds/", json=request_body)
        assert response.status_code == 201, response.text
        refund_id = UUID(response.json()["id"])
        await process_refund(refund_id)
        charge.update(status="REFUNDED", refunds=[{"value": 29.90, "status": "DONE"}])
        await process_refund(refund_id)
        await process_refund(refund_id)
        repository = OrderRepository.from_session(session)
        order = await repository.get_by_id(
            order.id, options=repository.get_eager_options()
        )
        assert order is not None
        assert order.refunded_amount == 2990
        assert order.status == OrderStatus.refunded
        assert order.subscription is not None
        assert order.subscription.status == SubscriptionStatus.active
        refunds = await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        assert len(refunds) == 1
        assert refunds[0].subscription_id == order.subscription_id
        revoke.assert_not_called()
        refund_post.assert_called_once()

    @pytest.mark.parametrize("timeout", [False, True])
    async def test_full_refund(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        paid_card: Payment,
        request_body: dict[str, object],
        refund_post: Mock,
        charge: dict[str, object],
        timeout: bool,
        mocker: MockerFixture,
    ) -> None:
        if timeout:
            refund_post.side_effect = httpx2.ReadTimeout("unknown")
        enqueue = mocker.patch("polar.refund.service.enqueue_job")
        revoke = mocker.spy(benefit_grant_service, "enqueue_benefits_grants")
        response = await client.post("/v1/refunds/", json=request_body)
        assert response.status_code == 201, response.text
        data = response.json()
        assert data["status"] == "pending"
        assert "tax_amount" not in data
        assert data["amount"] == 2990
        refund_id = UUID(data["id"])
        enqueue.assert_called_once_with("asaas.refund", refund_id)
        refund_post.assert_not_called()
        actor = broker.get_actor("asaas.refund")
        message = Message.decode(actor.message(refund_id).encode())
        await process_refund(*message.args)
        body = json.loads(refund_post.call_args.args[0].content)
        assert body == {"value": 29.90, "description": f"Polar {refund_id}"}
        revoke.assert_not_called()
        duplicate = await client.post("/v1/refunds/", json=request_body)
        assert duplicate.status_code == 409
        assert paid_card.order_id is not None
        order = await OrderRepository.from_session(session).get_by_id(
            paid_card.order_id
        )
        assert order is not None
        assert order.refunded_amount == 0
        charge["refunds"] = [{**body, "status": "PENDING"}]
        with pytest.raises(Retry):
            await process_refund(*message.args)
        revoke.assert_not_called()
        charge["refunds"] = [{**body, "status": "DONE"}]
        await process_refund(*message.args)
        await process_refund(*message.args)
        await session.refresh(order)
        assert order.status == OrderStatus.refunded
        assert order.refunded_amount == 2990
        refunds = await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        assert len(refunds) == 1
        assert refunds[0].id == refund_id
        assert refunds[0].user_metadata == {"case": "example"}
        assert refunds[0].status == RefundStatus.succeeded
        revoke.assert_awaited_once()
        refund_post.assert_called_once()

    @pytest.mark.parametrize("with_reference", [True, False])
    @pytest.mark.parametrize("revoke_benefits", [True, False])
    async def test_webhook_before_poll(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        request_body: dict[str, object],
        paid_card: Payment,
        refund_post: Mock,
        charge: dict[str, object],
        mocker: MockerFixture,
        with_reference: bool,
        revoke_benefits: bool,
    ) -> None:
        request_body["revoke_benefits"] = revoke_benefits
        revoke = mocker.spy(benefit_grant_service, "enqueue_benefits_grants")
        response = await client.post("/v1/refunds/", json=request_body)
        refund_id = UUID(response.json()["id"])
        await process_refund(refund_id)
        checkout = paid_card.checkout
        assert checkout is not None
        charge.update(
            status="REFUNDED",
            refunds=[
                {
                    "description": f"Polar {refund_id}" if with_reference else None,
                    "value": 29.90,
                    "status": "DONE",
                }
            ],
        )
        mocker.patch("polar.external_event.service.enqueue_job")
        event = await external_event_service.enqueue(
            session,
            ExternalEventSource.asaas,
            "asaas.webhook.payment",
            str(uuid4()),
            {
                "connection_id": str(checkout.asaas_connection_id),
                "checkout_id": str(checkout.id),
                "payment_id": paid_card.processor_id,
                "event": "PAYMENT_REFUNDED",
            },
        )
        await session.flush()
        await payment_webhook(event.id)
        await process_refund(refund_id)
        assert paid_card.order_id is not None
        refunds = await RefundRepository.from_session(session).get_succeeded_by_order(
            paid_card.order_id
        )
        assert [(r.id, r.total_amount) for r in refunds] == [(refund_id, 2990)]
        assert revoke.await_count == int(revoke_benefits)
        refund_post.assert_called_once()

    async def test_disabled_before_dispatch(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        request_body: dict[str, object],
        organization: Organization,
        refund_post: Mock,
    ) -> None:
        response = await client.post("/v1/refunds/", json=request_body)
        refund_id = UUID(response.json()["id"])
        connection = await AsaasConnectionRepository.from_session(session).get_active(
            organization.id, asaas_connection.environment
        )
        assert connection is not None
        connection.enabled = False
        await session.flush()
        await process_refund(refund_id)
        refund = await RefundRepository.from_session(session).get_by_id(refund_id)
        assert refund is not None
        assert refund.status == RefundStatus.failed
        refund_post.assert_not_called()
        blocked = await client.post("/v1/refunds/", json=request_body)
        assert blocked.status_code == 403

    async def test_equal_amount_without_reference(
        self,
        client: httpx2.AsyncClient,
        request_body: dict[str, object],
        refund_post: Mock,
        charge: dict[str, object],
    ) -> None:
        response = await client.post("/v1/refunds/", json=request_body)
        refund_id = UUID(response.json()["id"])
        await process_refund(refund_id)
        charge["refunds"] = [{"value": 29.90, "status": "DONE"}]
        with pytest.raises(PolarTaskError, match="Unmatched Asaas refund"):
            await process_refund(refund_id)
        refund_post.assert_called_once()

    @pytest.mark.parametrize(
        "outcome", ["denied", "canceled", "external_pending", "disputed"]
    )
    async def test_unsuccessful_request(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        request_body: dict[str, object],
        refund_post: Mock,
        charge: dict[str, object],
        outcome: str,
        mocker: MockerFixture,
    ) -> None:
        revoke = mocker.spy(benefit_grant_service, "enqueue_benefits_grants")
        if outcome == "denied":
            refund_post.return_value = httpx2.Response(400)
        elif outcome == "external_pending":
            charge["refunds"] = [{"status": "PENDING", "value": 20}]
        elif outcome == "disputed":
            charge["chargeback"] = {
                "payment": "pay_test",
                "id": "case",
                "status": "REQUESTED",
                "value": 29.90,
            }
        response = await client.post("/v1/refunds/", json=request_body)
        assert response.status_code == 201, response.text
        refund_id = UUID(response.json()["id"])
        await process_refund(refund_id)
        if outcome == "canceled":
            charge["refunds"] = [
                {
                    "description": f"Polar {refund_id}",
                    "value": 29.90,
                    "status": "CANCELLED",
                }
            ]
        await process_refund(refund_id)
        refund = await RefundRepository.from_session(session).get_by_id(refund_id)
        assert refund is not None
        assert refund.status == (
            RefundStatus.canceled if outcome == "canceled" else RefundStatus.failed
        )
        assert refund.order_id is not None
        order = await OrderRepository.from_session(session).get_by_id(refund.order_id)
        assert order is not None
        assert order.status == OrderStatus.paid
        revoke.assert_not_called()
        assert refund_post.call_count == (
            0 if outcome in {"disputed", "external_pending"} else 1
        )


@pytest.mark.anyio
class TestAdjustments:
    async def test_notification_before_api_update(
        self,
        session: AsyncSession,
        paid_card: Payment,
        charge: dict[str, object],
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        checkout = paid_card.checkout
        assert checkout is not None
        http_mocks["GET", f"{SANDBOX_API_BASE_URL}/payments"] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 1, "data": [charge]})
        )
        with pytest.raises(Retry):
            await reconcile_card(
                session,
                checkout.id,
                connection_id=checkout.asaas_connection_id,
                payment_id=paid_card.processor_id,
                event_type="PAYMENT_REFUNDED",
            )
        assert paid_card.order_id is not None
        assert not await RefundRepository.from_session(session).get_all_by_order(
            paid_card.order_id
        )

    async def test_refunds(
        self,
        session: AsyncSession,
        paid_card: Payment,
        charge: dict[str, object],
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        checkout = paid_card.checkout
        assert checkout is not None
        assert paid_card.order_id is not None
        mocker.patch("polar.external_event.service.enqueue_job")
        revoke = mocker.spy(benefit_grant_service, "enqueue_benefits_grants")
        for notification, total in (
            ("PAYMENT_REFUND_IN_PROGRESS", 0),
            ("PAYMENT_PARTIALLY_REFUNDED", 1000),
            ("PAYMENT_PARTIALLY_REFUNDED", 1000),
            ("PAYMENT_REFUNDED", 2990),
            ("PAYMENT_CONFIRMED", 2990),
        ):
            charge["refunds"] = [
                {"status": "DONE" if total else "PENDING", "value": 10},
                {"status": "CANCELLED", "value": 10},
                {"status": "DONE" if total == 2990 else "PENDING", "value": 19.90},
            ]
            if total == 2990:
                charge["status"] = "REFUNDED"
            http_mocks["GET", f"{SANDBOX_API_BASE_URL}/payments"] = Mock(
                return_value=httpx2.Response(
                    200, json={"totalCount": 1, "data": [charge]}
                )
            )
            event = await external_event_service.enqueue(
                session,
                ExternalEventSource.asaas,
                "asaas.webhook.payment",
                str(uuid4()),
                {
                    "connection_id": str(checkout.asaas_connection_id),
                    "checkout_id": str(checkout.id),
                    "payment_id": paid_card.processor_id,
                    "event": notification,
                },
            )
            await payment_webhook(event.id)
            order = await OrderRepository.from_session(session).get_by_id(
                paid_card.order_id
            )
            assert order is not None
            assert order.refunded_amount == total
            if total == 1000:
                assert order.status == OrderStatus.partially_refunded
            elif total == 2990:
                assert order.status == OrderStatus.refunded
        refunds = await RefundRepository.from_session(session).get_succeeded_by_order(
            paid_card.order_id
        )
        assert [r.total_amount for r in refunds] == [1000, 1990]
        revoke.assert_awaited_once()
        assert revoke.await_args.kwargs["task"] == "revoke"

    async def test_over_refund(
        self, session: AsyncSession, paid_card: Payment, charge: dict[str, object]
    ) -> None:
        charge["refunds"] = [{"status": "DONE", "value": 29.91}]
        with pytest.raises(RefundAmountTooHigh):
            await reconcile_adjustments(
                session, paid_card, AsaasPayment.model_validate(charge)
            )
        assert paid_card.order is not None
        assert paid_card.order.status == OrderStatus.paid

    async def test_lost_renewal_chargeback_with_completed_refund(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=SubscriptionRecurringInterval.month,
            prices=[(2990, "brl")],
        )
        subscription = await create_active_subscription(
            save_fixture, customer=customer, product=product, currency="brl"
        )
        order = await create_order(
            save_fixture,
            customer=customer,
            product=product,
            subscription=subscription,
            billing_reason=OrderBillingReasonInternal.subscription_cycle,
            currency="brl",
            subtotal_amount=2990,
        )
        payment = await create_payment(
            save_fixture,
            organization,
            processor=PaymentProcessor.asaas,
            processor_id="pay_renewal",
            order=order,
            amount=2990,
            currency="brl",
        )
        charge = AsaasPayment.model_validate(
            {
                "id": payment.processor_id,
                "customer": "cus_test",
                "externalReference": str(payment.id),
                "billingType": "CREDIT_CARD",
                "value": 29.90,
                "deleted": False,
                "status": "REFUNDED",
                "refunds": [{"status": "DONE", "value": 29.90}],
                "chargeback": {
                    "id": "cb_renewal",
                    "payment": payment.processor_id,
                    "status": "DONE",
                    "value": 29.90,
                },
            }
        )
        await reconcile_adjustments(session, payment, charge)
        await reconcile_adjustments(session, payment, charge)
        assert subscription.status == SubscriptionStatus.canceled
        assert order.refunded_amount == 2990
        refunds = await RefundRepository.from_session(session).get_all_by_order(
            order.id
        )
        assert len(refunds) == 1
        assert refunds[0].subscription_id == subscription.id
        assert not refunds[0].revoke_benefits

    @pytest.mark.parametrize("paid_card", ["purchase", "production"], indirect=True)
    @pytest.mark.parametrize("outcome", ["DONE", "REVERSED"])
    async def test_chargeback(
        self,
        session: AsyncSession,
        paid_card: Payment,
        charge: dict[str, object],
        mocker: MockerFixture,
        outcome: str,
    ) -> None:
        send = mocker.spy(dispute_service, "_send_webhook")
        revoke = mocker.spy(dispute_service, "_revoke")
        final = DisputeStatus.lost if outcome == "DONE" else DisputeStatus.won
        for status, expected in (
            ("REQUESTED", DisputeStatus.needs_response),
            ("IN_DISPUTE", DisputeStatus.under_review),
            (outcome, final),
            ("REQUESTED", final),
        ):
            charge["chargeback"] = {
                "id": "cb_test",
                "payment": "pay_test",
                "status": status,
                "value": 29.90,
            }
            await reconcile_adjustments(
                session, paid_card, AsaasPayment.model_validate(charge)
            )
            dispute = await DisputeRepository.from_session(
                session
            ).get_by_payment_processor_dispute_id(
                PaymentProcessor.asaas, f"{paid_card.id}:cb_test"
            )
            assert dispute is not None
            assert dispute.status == expected
            # Each webhook runs in a new worker session, without the previous order binding.
            session.expunge(dispute)
        assert [call.args[2] for call in send.await_args_list] == [
            WebhookEventType.dispute_created,
            WebhookEventType.dispute_updated,
            WebhookEventType.dispute_updated,
        ]
        assert revoke.await_count == (1 if outcome == "DONE" else 0)
        assert paid_card.order is not None
        assert paid_card.order.status == OrderStatus.paid
