from typing import Any
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from polar.customer_seat.service import SeatService
from polar.models import (
    Customer,
    Organization,
    Product,
)
from polar.models.order import OrderStatus
from polar.models.refund import RefundReason, RefundStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.order.repository import OrderRepository
from polar.order.service import order as order_service
from polar.postgres import AsyncSession
from polar.refund.service import (
    RefundsBlocked,
)
from polar.refund.service import refund as refund_service
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_dispute,
    create_order,
    create_order_and_payment,
    create_payment,
    create_product,
    create_refund,
)
from tests.fixtures.stripe import build_stripe_refund


def assert_order_updated_webhook_called(send_webhook_mock: MagicMock) -> None:
    """Helper to verify that order.updated webhook was sent."""
    calls = send_webhook_mock.call_args_list
    order_updated_calls = [
        call
        for call in calls
        if len(call[0]) > 2 and call[0][2] == WebhookEventType.order_updated
    ]
    assert len(order_updated_calls) >= 1, "order.updated webhook should be called"


@pytest.mark.anyio
class TestCreate:
    async def test_no_central_refund(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
        mocker: MockerFixture,
    ) -> None:
        order, _ = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1000,
        )
        submit = mocker.patch("stripe.Refund.create_async")
        with pytest.raises(RefundsBlocked):
            await refund_service.create(
                session, order, amount=1000, reason=RefundReason.customer_request
            )
        submit.assert_not_awaited()

    async def test_valid_pending(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )

        assert order.refunded_amount == 0

        pending_stripe_refund = build_stripe_refund(
            status="pending", amount=100, charge_id=payment.processor_id
        )
        refund = await refund_service.upsert_from_stripe(session, pending_stripe_refund)
        assert refund.status == RefundStatus.pending

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.refunded_amount == 0

        succeeded_stripe_refund = build_stripe_refund(
            id=pending_stripe_refund.id,
            status="succeeded",
            amount=100,
            charge_id=payment.processor_id,
        )
        refund = await refund_service.upsert_from_stripe(
            session, succeeded_stripe_refund
        )
        assert refund.status == RefundStatus.succeeded

    async def test_valid_full_refund(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )
        assert order.refunded_amount == 0

        stripe_refund = build_stripe_refund(
            status="succeeded", amount=1250, charge_id=payment.processor_id
        )
        refund = await refund_service.create_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.succeeded

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.status == OrderStatus.refunded
        assert updated_order.refunded_amount == 1250

    async def test_valid_partial_refunds(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )
        assert order.refunded_amount == 0

        stripe_refund = build_stripe_refund(
            status="succeeded",
            amount=375,
            charge_id=payment.processor_id,
        )
        refund = await refund_service.create_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.succeeded

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.status == OrderStatus.partially_refunded
        assert updated_order.refunded_amount == 375

        stripe_refund = build_stripe_refund(
            status="succeeded",
            amount=375,
            charge_id=payment.processor_id,
        )
        refund = await refund_service.create_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.succeeded

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.status == OrderStatus.partially_refunded
        assert updated_order.refunded_amount == 750


@pytest.mark.anyio
class TestCreateFromDispute:
    async def test_valid(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )
        dispute = await create_dispute(
            save_fixture,
            order,
            payment,
            amount=1000,
        )

        refund = await refund_service.create_from_dispute(
            session, dispute, "DISPUTE_BALANCE_TRANSACTION_ID"
        )
        assert refund.status == RefundStatus.succeeded
        assert refund.reason == RefundReason.dispute_prevention
        assert refund.amount == dispute.amount
        assert refund.currency == dispute.currency
        assert refund.dispute_id == dispute.id
        assert refund.order_id == order.id
        assert refund.processor == dispute.payment_processor
        assert refund.processor_id == dispute.payment_processor_id
        assert refund.revoke_benefits is True

    async def test_seat_based_order_revokes_seats(
        self,
        mocker: MockerFixture,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        customer: Customer,
    ) -> None:
        customer_seat_service_mock = mocker.patch(
            "polar.refund.service.customer_seat_service", spec=SeatService
        )
        benefit_grant_service_mock = mocker.patch(
            "polar.refund.service.benefit_grant_service"
        )
        product = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=None,
            prices=[("seat", 1000, "usd")],
        )
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1000,
        )
        order.seats = 3
        await save_fixture(order)
        dispute = await create_dispute(save_fixture, order, payment, amount=1000)

        await refund_service.create_from_dispute(
            session, dispute, "DISPUTE_BALANCE_TRANSACTION_ID"
        )

        customer_seat_service_mock.revoke_all_seats_for_order.assert_awaited_once()
        assert (
            customer_seat_service_mock.revoke_all_seats_for_order.await_args.args[1].id
            == order.id
        )
        benefit_grant_service_mock.enqueue_benefits_grants.assert_not_called()

    async def test_valid_exceeding_refund(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )
        dispute = await create_dispute(
            save_fixture,
            order,
            payment,
            amount=1350,
        )

        refund = await refund_service.create_from_dispute(
            session, dispute, "DISPUTE_BALANCE_TRANSACTION_ID"
        )
        assert refund.status == RefundStatus.succeeded
        assert refund.reason == RefundReason.dispute_prevention
        assert refund.amount == dispute.amount
        assert refund.currency == dispute.currency
        assert refund.dispute_id == dispute.id
        assert refund.order_id == order.id
        assert refund.processor == dispute.payment_processor
        assert refund.processor_id == dispute.payment_processor_id
        assert refund.revoke_benefits is True

        assert order.status == OrderStatus.refunded
        assert order.refundable_amount == 0
        assert order.refunded_amount == 1350


@pytest.mark.anyio
class TestUpdatedWebhooks:
    async def test_valid(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product_organization_second: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product_organization_second,
            customer=customer,
            subtotal_amount=1250,
        )

        refund_id = "re_stripe_refund_1337"
        stripe_refund = build_stripe_refund(
            status="pending", amount=100, id=refund_id, charge_id=payment.processor_id
        )
        refund = await refund_service.upsert_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.pending

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.refunded_amount == 0

        stripe_refund = build_stripe_refund(
            status="succeeded", amount=100, id=refund_id, charge_id=payment.processor_id
        )
        refund = await refund_service.upsert_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.succeeded

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.refunded_amount == 100

    async def test_reverted(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product_organization_second: Product,
        customer: Customer,
    ) -> None:
        order = await create_order(
            save_fixture,
            product=product_organization_second,
            customer=customer,
            status=OrderStatus.refunded,
            subtotal_amount=80,
            refunded_amount=80,
        )
        payment = await create_payment(
            save_fixture, customer.organization, amount=100, order=order
        )
        refund = await create_refund(save_fixture, order, payment, amount=80)

        updated_refund = await refund_service.update_from_stripe(
            session,
            refund,
            build_stripe_refund(
                status="failed",
                amount=100,
                id=refund.processor_id,
                charge_id=payment.processor_id,
            ),
        )

        assert updated_refund.status == RefundStatus.failed

        order_repository = OrderRepository.from_session(session)
        updated_order = await order_repository.get_by_id(order.id)
        assert updated_order is not None
        assert updated_order.refunded_amount == 0
        assert updated_order.status == OrderStatus.paid


@pytest.mark.anyio
class TestRevert:
    async def test_cancel_succeeded_refund_once(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
        mocker: MockerFixture,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=80,
        )
        order.update_refunds(80)
        refund = await create_refund(save_fixture, order, payment, amount=80)
        await session.flush()
        refund_id = refund.id
        session.expunge_all()
        updated = await refund_service.revert(session, refund_id)
        await refund_service.revert(session, refund_id)

        assert updated.status == RefundStatus.canceled
        assert updated.order is not None
        assert updated.order.status == OrderStatus.paid
        assert updated.order.refunded_amount == 0


@pytest.mark.anyio
class TestOrderUpdatedWebhook:
    """Test that order.updated webhook is sent when refunds are processed."""

    async def test_order_updated_webhook_on_full_refund(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        """Test that order.updated webhook is invoked on full refund."""
        # Create order and payment
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )

        # Mock order_service.send_webhook to verify it's called
        send_webhook_mock = mocker.patch.object(order_service, "send_webhook")

        # Create a full refund
        stripe_refund = build_stripe_refund(
            status="succeeded",
            amount=1250,
            charge_id=payment.processor_id,
        )
        await refund_service.create_from_stripe(session, stripe_refund)

        # Verify order.updated webhook was sent
        assert_order_updated_webhook_called(send_webhook_mock)

    async def test_order_updated_webhook_on_partial_refund(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        """Test that order.updated webhook is invoked on partial refund."""
        # Create order and payment
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )

        # Mock order_service.send_webhook to verify it's called
        send_webhook_mock = mocker.patch.object(order_service, "send_webhook")

        # Create a partial refund (30% of the order)
        stripe_refund = build_stripe_refund(
            status="succeeded",
            amount=375,
            charge_id=payment.processor_id,
        )
        await refund_service.create_from_stripe(session, stripe_refund)

        # Verify order.updated webhook was sent
        assert_order_updated_webhook_called(send_webhook_mock)

    async def test_order_updated_webhook_on_refund_revert(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product_organization_second: Product,
        customer: Customer,
    ) -> None:
        """Test that order.updated webhook is invoked when a refund is reverted."""
        # Create a fully refunded order
        order = await create_order(
            save_fixture,
            product=product_organization_second,
            customer=customer,
            status=OrderStatus.refunded,
            subtotal_amount=80,
            refunded_amount=80,
        )
        payment = await create_payment(
            save_fixture, customer.organization, amount=100, order=order
        )
        refund = await create_refund(save_fixture, order, payment, amount=80)

        # Mock order_service.send_webhook to verify it's called
        send_webhook_mock = mocker.patch.object(order_service, "send_webhook")

        # Update refund to failed status (which reverts the refund)
        await refund_service.update_from_stripe(
            session,
            refund,
            build_stripe_refund(
                status="failed",
                amount=100,
                id=refund.processor_id,
                charge_id=payment.processor_id,
            ),
        )

        # Verify order.updated webhook was sent
        assert_order_updated_webhook_called(send_webhook_mock)


@pytest.mark.anyio
class TestOrganizationRefundsBlocked:
    async def test_create_refund_blocked_by_organization(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
        customer: Customer,
    ) -> None:
        """Test that refunds are blocked when the refunds capability is disabled."""
        from polar.organization.repository import OrganizationRepository

        org_repository = OrganizationRepository.from_session(session)
        organization = await org_repository.update(
            organization,
            update_dict={
                "capabilities": {
                    **organization.capabilities,
                    "refunds": False,
                },
            },
        )

        # Create an order
        order = await create_order(
            save_fixture,
            product=product,
            customer=customer,
            status=OrderStatus.paid,
        )

        # Should raise RefundsBlocked exception
        with pytest.raises(RefundsBlocked) as exc_info:
            await refund_service.create(
                session,
                order,
                amount=100,
                reason=RefundReason.customer_request,
            )

        assert exc_info.value.order.id == order.id


NOTICE_ACTOR = "refund.send_chargeback_prevention_notice"


def _notice_calls(enqueue_job_mock: MagicMock) -> list[Any]:
    return [
        call
        for call in enqueue_job_mock.call_args_list
        if call.args and call.args[0] == NOTICE_ACTOR
    ]


@pytest.mark.anyio
class TestChargebackPreventionNotice:
    async def test_enqueues_on_create_from_dispute(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.refund.service.enqueue_job")

        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )
        dispute = await create_dispute(save_fixture, order, payment, amount=1000)

        refund = await refund_service.create_from_dispute(
            session, dispute, "DISPUTE_BALANCE_TRANSACTION_ID"
        )

        notice_calls = _notice_calls(enqueue_job_mock)
        assert len(notice_calls) == 1
        assert notice_calls[0].args == (NOTICE_ACTOR, refund.id)

    async def test_does_not_enqueue_for_other_reason(
        self,
        session: AsyncSession,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        product: Product,
        customer: Customer,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.refund.service.enqueue_job")

        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=1250,
        )

        stripe_refund = build_stripe_refund(
            status="succeeded", amount=1250, charge_id=payment.processor_id
        )
        refund = await refund_service.create_from_stripe(session, stripe_refund)
        assert refund.status == RefundStatus.succeeded
        assert refund.reason != RefundReason.dispute_prevention

        assert _notice_calls(enqueue_job_mock) == []
