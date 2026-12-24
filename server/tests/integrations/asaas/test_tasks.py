from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from dramatiq import Retry
from pydantic import SecretStr
from pytest_mock import MockerFixture

from polar.benefit.grant.service import benefit_grant as benefit_grant_service
from polar.dispute.repository import DisputeRepository
from polar.dispute.service import DisputeNotOpenError
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.card import AsaasPayment
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL
from polar.integrations.asaas.reconciliation import (
    reconcile_adjustments,
    reconcile_card,
)
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.tasks import payment_webhook
from polar.models import Customer, Organization, Payment
from polar.models.checkout import CheckoutStatus
from polar.models.dispute import DisputeStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderStatus, RefundAmountTooHigh
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_checkout,
    create_order,
    create_payment,
    create_product,
)


@pytest.fixture
async def paid_card(
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
    http_mocks: dict[tuple[str, str], Mock],
) -> Payment:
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
    connection = await AsaasConnectionRepository.from_session(session).get_active(
        organization.id, asaas_connection.environment
    )
    assert connection is not None
    product = await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=None,
        prices=[(2700, "brl")],
    )
    checkout = await create_checkout(
        save_fixture,
        products=[product],
        currency="brl",
        tax_amount=290,
        customer=customer,
        payment_processor=PaymentProcessor.asaas,
        status=CheckoutStatus.succeeded,
        payment_processor_metadata={
            "asaas_customer_id": "cus_test",
            "asaas_payment_id": "pay_test",
        },
    )
    checkout.asaas_connection_id = connection.id
    order = await create_order(
        save_fixture,
        product=product,
        customer=customer,
        currency="brl",
        checkout=checkout,
        subtotal_amount=2700,
        tax_amount=290,
    )
    return await create_payment(
        save_fixture,
        organization,
        processor=PaymentProcessor.asaas,
        processor_id="pay_test",
        checkout=checkout,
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
        transaction = mocker.patch(
            "polar.refund.service.refund_transaction_service.create"
        )
        wallet = mocker.patch(
            "polar.refund.service.wallet_service.get_billing_wallet_balance"
        )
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
            assert order.refunded_amount + order.refunded_tax_amount == total
            if total == 1000:
                assert order.status == OrderStatus.partially_refunded
                assert order.refunded_tax_amount == 97
            elif total == 2990:
                assert order.refunded_tax_amount == 290
                assert order.status == OrderStatus.refunded
        refunds = await RefundRepository.from_session(session).get_succeeded_by_order(
            paid_card.order_id
        )
        assert [r.total_amount for r in refunds] == [1000, 1990]
        revoke.assert_awaited_once()
        assert revoke.await_args.kwargs["task"] == "revoke"
        transaction.assert_not_called()
        wallet.assert_not_called()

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
        close = mocker.patch("polar.dispute.service.stripe_service.close_dispute")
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
            ).get_by_payment_processor_dispute_id(PaymentProcessor.asaas, "cb_test")
            assert dispute is not None
            assert dispute.status == expected
            if dispute.status == DisputeStatus.needs_response:
                with pytest.raises(DisputeNotOpenError):
                    await dispute_service.accept(session, dispute)
                assert not await dispute_service.auto_accept_applies(session, dispute)
        assert [call.args[2] for call in send.await_args_list] == [
            WebhookEventType.dispute_created,
            WebhookEventType.dispute_updated,
            WebhookEventType.dispute_updated,
        ]
        assert revoke.await_count == (1 if outcome == "DONE" else 0)
        close.assert_not_called()
        assert paid_card.order is not None
        assert paid_card.order.status == OrderStatus.paid
