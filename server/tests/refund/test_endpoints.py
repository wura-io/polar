import pytest
from httpx2 import AsyncClient
from pytest_mock import MockerFixture

from polar.auth.scope import Scope
from polar.benefit.grant.service import benefit_grant as benefit_grant_service
from polar.kit.utils import generate_uuid
from polar.models import (
    Customer,
    Order,
    Organization,
    Payment,
    Product,
    Subscription,
    UserOrganization,
)
from polar.models.dispute import DisputeStatus
from polar.models.order import OrderStatus
from polar.models.refund import RefundReason, RefundStatus
from polar.models.subscription import SubscriptionStatus
from polar.order.repository import OrderRepository
from polar.postgres import AsyncSession
from tests.fixtures import random_objects as ro
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture


async def create_order_and_payment(
    save_fixture: SaveFixture,
    *,
    product: Product,
    customer: Customer,
    amount: int,
    subscription: Subscription | None = None,
) -> tuple[Order, Payment]:
    order = await ro.create_order(
        save_fixture,
        product=product,
        customer=customer,
        subtotal_amount=amount,
        subscription=subscription,
    )
    payment = await ro.create_payment(
        save_fixture, product.organization, amount=amount, order=order
    )
    return order, payment


@pytest.mark.anyio
class TestListRefunds:
    async def seed_refunds(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,  # makes User a member of Organization
        product_organization_second: Product,
        product: Product,
        customer: Customer,
        customer_second: Customer,
        customer_organization_second: Customer,
    ) -> tuple[Order, Order, Order]:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            amount=1000,
        )
        order_second, payment_second = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            amount=1000,
        )
        order_second_org, payment_second_org = await create_order_and_payment(
            save_fixture,
            product=product_organization_second,
            customer=customer_organization_second,
            amount=1000,
        )

        def refund_id() -> str:
            id = generate_uuid()
            return f"re_{id}"

        # First order
        await ro.create_refund(
            save_fixture,
            order,
            payment,
            status=RefundStatus.pending,
            amount=80,
            processor_id=refund_id(),
        )
        await ro.create_refund(
            save_fixture,
            order,
            payment,
            status=RefundStatus.succeeded,
            amount=80,
            processor_id=refund_id(),
        )
        await ro.create_refund(
            save_fixture,
            order,
            payment,
            status=RefundStatus.succeeded,
            amount=160,
            processor_id=refund_id(),
        )
        await ro.create_refund(
            save_fixture,
            order,
            payment,
            status=RefundStatus.succeeded,
            amount=160,
            processor_id=refund_id(),
        )
        # Second order
        await ro.create_refund(
            save_fixture,
            order_second,
            payment_second,
            status=RefundStatus.succeeded,
            amount=240,
            processor_id=refund_id(),
        )
        await ro.create_refund(
            save_fixture,
            order_second,
            payment_second,
            status=RefundStatus.succeeded,
            amount=240,
            processor_id=refund_id(),
        )
        dispute = await ro.create_dispute(
            save_fixture,
            order=order_second,
            payment=payment_second,
            status=DisputeStatus.prevented,
        )
        await ro.create_refund(
            save_fixture,
            order_second,
            payment_second,
            status=RefundStatus.succeeded,
            reason=RefundReason.dispute_prevention,
            amount=240,
            processor_id=refund_id(),
            dispute=dispute,
        )

        # Second organization order
        await ro.create_refund(
            save_fixture,
            order_second_org,
            payment_second_org,
            status=RefundStatus.succeeded,
            amount=1000,
            processor_id=refund_id(),
        )

        return order, order_second, order_second_org

    async def test_anonymous(
        self, client: AsyncClient, organization: Organization
    ) -> None:
        response = await client.get("/v1/refunds/")
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_valid(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,  # makes User a member of Organization
        product_organization_second: Product,
        product: Product,
        customer: Customer,
        customer_second: Customer,
        customer_organization_second: Customer,
    ) -> None:
        order, order_second, _ = await self.seed_refunds(
            session,
            save_fixture,
            client,
            organization,
            user_organization,
            product_organization_second,
            product,
            customer,
            customer_second,
            customer_organization_second,
        )

        # Get all for organization
        response = await client.get("/v1/refunds/")
        json = response.json()
        assert json["pagination"]["total_count"] == 7

        # Get all succeeded for first order
        response = await client.get(
            "/v1/refunds/",
            params={
                "order_id": str(order.id),
                "succeeded": True,
            },
        )
        json = response.json()
        assert json["pagination"]["total_count"] == 3

        # Get non-succeeded refunds
        response = await client.get(
            "/v1/refunds/",
            params={
                "succeeded": False,
            },
        )
        json = response.json()
        assert json["pagination"]["total_count"] == 1

        # Get all for first order regardless of status
        response = await client.get(
            "/v1/refunds/",
            params={
                "order_id": str(order.id),
            },
        )
        json = response.json()
        assert json["pagination"]["total_count"] == 4

        # Get all for second order
        response = await client.get(
            "/v1/refunds/",
            params={
                "order_id": str(order_second.id),
                "succeeded": True,
            },
        )
        json = response.json()
        assert json["pagination"]["total_count"] == 3


@pytest.mark.anyio
class TestCreateRefunds:
    async def test_anonymous(
        self, client: AsyncClient, organization: Organization
    ) -> None:
        response = await client.post("/v1/refunds/")
        assert response.status_code == 401

    @pytest.mark.auth
    async def test_tampered(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,  # makes User a member of Organization
        product_organization_second: Product,
        product: Product,
        customer_organization_second: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product_organization_second,
            customer=customer_organization_second,
            amount=1000,
        )

        response = await client.post(
            "/v1/refunds/",
            json={
                "order_id": str(order.id),
                "amount": 500,
                "reason": "service_disruption",
            },
        )
        assert response.status_code == 422

        order_repository = OrderRepository.from_session(session)
        updated = await order_repository.get_by_id(order.id)
        assert updated is not None

        assert updated.status == OrderStatus.paid
        assert updated.refunded_amount == 0

    @pytest.mark.auth(
        AuthSubjectFixture(scopes={Scope.refunds_write}),
    )
    async def test_reject_dispute_prevention_reason(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,
        product: Product,
        customer: Customer,
    ) -> None:
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            amount=2000,
        )

        response = await client.post(
            "/v1/refunds/",
            json={
                "order_id": str(order.id),
                "reason": RefundReason.dispute_prevention.value,
                "amount": 500,
            },
        )
        assert response.status_code == 422

        order_repository = OrderRepository.from_session(session)
        updated = await order_repository.get_by_id(order.id)
        assert updated is not None
        assert updated.refunded_amount == 0
        assert updated.status == OrderStatus.paid


@pytest.mark.anyio
class TestCreateRefundsAndRevokeBenefits:
    @pytest.mark.auth
    async def test_disallow_subscriptions(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        mocker: MockerFixture,
        client: AsyncClient,
        organization: Organization,
        user_organization: UserOrganization,  # makes User a member of Organization
        product: Product,
        customer: Customer,
    ) -> None:
        subscription = await ro.create_subscription(
            save_fixture,
            product=product,
            status=SubscriptionStatus.active,
            customer=customer,
        )
        order, payment = await create_order_and_payment(
            save_fixture,
            product=product,
            customer=customer,
            subscription=subscription,
            amount=1000,
        )
        enqueue_revoke_benefits = mocker.patch.object(
            benefit_grant_service, "enqueue_benefits_grants"
        )
        # Get all for second order
        response = await client.post(
            "/v1/refunds/",
            json={
                "order_id": str(order.id),
                "amount": 100,
                "reason": "customer_request",
                "revoke_benefits": True,
            },
        )
        assert response.status_code == 400
        assert enqueue_revoke_benefits.call_count == 0
