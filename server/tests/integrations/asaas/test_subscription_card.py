import json
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
import time_machine
from dramatiq import Retry
from pydantic import SecretStr
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import async_sessionmaker

from polar.billing_entry.repository import BillingEntryRepository
from polar.checkout.service import NotConfirmedCheckout
from polar.checkout.service import checkout as checkout_service
from polar.config import settings
from polar.enums import (
    PaymentProcessor,
    SubscriptionRecurringInterval,
    TaxBehavior,
    TaxProcessor,
)
from polar.exceptions import BadRequest, NotPermitted, PolarTaskError
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.card import AsaasCardDeclined
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL, AsaasClientError
from polar.integrations.asaas.renewal import process_renewal, request_renewal
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.subscription_card import subscription_card
from polar.integrations.asaas.tasks import payment_webhook, renewal
from polar.kit.address import Address
from polar.kit.trial import TrialInterval
from polar.kit.utils import utc_now
from polar.models import Checkout, Customer, Order, Organization, Payment
from polar.models.billing_entry import BillingEntryType
from polar.models.checkout import CheckoutStatus
from polar.models.discount import DiscountDuration, DiscountType
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.order.repository import OrderRepository
from polar.order.service import PaymentAlreadyInProgress
from polar.order.service import order as order_service
from polar.order.tasks import create_subscription_order
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.payment_method.schemas import PaymentMethodCard
from polar.payment_method.service import payment_method as payment_method_service
from polar.postgres import AsyncSession
from polar.redis import Redis
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.tasks import subscription_cycle
from polar.version import V2027_01
from polar.worker import RedisMiddleware, SQLAlchemyMiddleware
from tests.fixtures.auth import CUSTOMER_AUTH_SUBJECT
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_billing_entry,
    create_checkout,
    create_discount,
    create_order,
    create_payment,
    create_payment_method,
    create_product,
)

TOKEN = "sandbox-token-not-for-metadata"


@pytest.fixture
async def recurring_checkout(
    session: AsyncSession,
    save_fixture: SaveFixture,
    organization: Organization,
    customer: Customer,
    http_mocks: dict[tuple[str, str], Mock],
    request: pytest.FixtureRequest,
) -> Checkout:
    interval = getattr(request, "param", SubscriptionRecurringInterval.month)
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
    processor, connection_id = await asaas_connection.resolve_checkout(
        session, organization.id, "brl"
    )
    product = await create_product(
        save_fixture,
        organization=organization,
        recurring_interval=interval,
        prices=[(2990, "brl")],
    )
    checkout = await create_checkout(
        save_fixture,
        products=[product],
        customer=customer,
        currency="brl",
        payment_processor=processor,
    )
    checkout.asaas_connection_id = connection_id
    checkout.customer_signals = {"ip_address": "192.0.2.4"}
    await session.flush()
    return checkout


@pytest.fixture
def tokenize(
    http_mocks: dict[tuple[str, str], Mock],
    customer: Customer,
) -> Mock:
    http_mocks["GET", f"{SANDBOX_API_BASE_URL}/customers"] = Mock(
        return_value=httpx2.Response(
            200,
            json={
                "data": [
                    {
                        "id": "cus_test",
                        "externalReference": f"polar:{customer.organization_id}:{customer.id}",
                    }
                ]
            },
        )
    )
    post = Mock(
        return_value=httpx2.Response(
            200,
            json={
                "creditCardNumber": "2220",
                "creditCardBrand": "VISA",
                "creditCardToken": TOKEN,
            },
        )
    )
    http_mocks["POST", f"{SANDBOX_API_BASE_URL}/creditCard/tokenizeCreditCard"] = post
    return post


@pytest.mark.anyio
class TestPrepare:
    @pytest.mark.parametrize(
        "failure", ["decline", "timeout", "invalid_card", "missing_token"]
    )
    async def test_no_method_on_failure(
        self,
        session: AsyncSession,
        recurring_checkout: Checkout,
        customer: Customer,
        tokenize: Mock,
        failure: str,
    ) -> None:
        if failure == "decline":
            tokenize.return_value = httpx2.Response(400, json={"description": TOKEN})
        elif failure == "timeout":
            tokenize.side_effect = httpx2.ReadTimeout(TOKEN)
        elif failure == "invalid_card":
            tokenize.return_value = httpx2.Response(
                200,
                json={
                    "creditCardNumber": "1234",
                    "creditCardBrand": "VISA",
                    "creditCardToken": TOKEN,
                },
            )
        else:
            tokenize.return_value = httpx2.Response(
                200, json={"creditCardNumber": "2220", "creditCardBrand": "VISA"}
            )
        with pytest.raises(
            AsaasCardDeclined if failure == "decline" else AsaasClientError
        ) as error:
            await subscription_card.prepare(session, recurring_checkout.id, "visa")
        assert TOKEN not in str(error.value)
        tokenize.assert_called_once()
        assert not await PaymentMethodRepository.from_session(session).list_by_customer(
            customer.id
        )

    @pytest.mark.parametrize("failure", ["other_org", "no_ip", "disabled"])
    async def test_reject_before_tokenizing(
        self,
        session: AsyncSession,
        recurring_checkout: Checkout,
        organization: Organization,
        organization_second: Organization,
        tokenize: Mock,
        failure: str,
    ) -> None:
        if failure == "other_org":
            recurring_checkout.organization = organization_second
        elif failure == "no_ip":
            recurring_checkout.customer_signals = {}
        else:
            await asaas_connection.update(
                session,
                organization,
                PaymentProviderUpdate(processor=PaymentProcessor.stripe),
            )
        await session.flush()
        with pytest.raises(BadRequest if failure == "no_ip" else NotPermitted):
            await subscription_card.prepare(session, recurring_checkout.id, "visa")
        tokenize.assert_not_called()

    @pytest.mark.parametrize("recurring_checkout", [None], indirect=True)
    async def test_never_save_a_one_time_card(
        self, session: AsyncSession, recurring_checkout: Checkout, tokenize: Mock
    ) -> None:
        with pytest.raises(NotPermitted):
            await subscription_card.prepare(session, recurring_checkout.id, "visa")
        tokenize.assert_not_called()


@pytest.mark.anyio
@pytest.mark.auth(CUSTOMER_AUTH_SUBJECT)
@pytest.mark.api_version(V2027_01)
class TestPortalRenewal:
    @pytest.mark.parametrize(
        "scenario", ["replace", "same_token", "free", "expired", "automatic"]
    )
    async def test_discounted_renewal(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        customer: Customer,
        recurring_checkout: Checkout,
        organization: Organization,
        tokenize: Mock,
        client: httpx2.AsyncClient,
        redis: Redis,
        http_mocks: dict[tuple[str, str], Mock],
        scenario: str,
        mocker: MockerFixture,
    ) -> None:
        checkout = recurring_checkout
        method = await subscription_card.prepare(session, checkout.id, "visa")
        checkout.status = CheckoutStatus.succeeded
        assert checkout.product is not None
        assert checkout.product_price is not None
        mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", True)
        if scenario in {"automatic", "free"}:
            checkout.payment_processor_metadata = {
                **checkout.payment_processor_metadata,
                "asaas_auto_renew": "true",
            }
        checkout.product.is_tax_applicable = False
        discount = await create_discount(
            save_fixture,
            organization=organization,
            type=DiscountType.percentage,
            basis_points=10000 if scenario == "free" else 5000,
            duration=DiscountDuration.forever,
        )
        sub = await create_active_subscription(
            save_fixture,
            product=checkout.product,
            customer=customer,
            currency="brl",
            payment_method=method,
            discount=discount,
        )
        sub.checkout = checkout
        await create_billing_entry(
            save_fixture,
            type=BillingEntryType.cycle,
            customer=customer,
            product_price=checkout.product_price,
            amount=2990,
            currency="brl",
            subscription=sub,
        )
        jobs = mocker.patch("polar.order.service.enqueue_job")
        wallet = mocker.patch(
            "polar.order.service.wallet_service.get_billing_wallet_balance"
        )
        order = await order_service.create_subscription_order(
            session, sub, OrderBillingReasonInternal.subscription_cycle
        )
        await session.flush()
        wallet.assert_not_awaited()
        assert not any(
            call.args[0] == "order.trigger_payment" for call in jobs.call_args_list
        )
        assert order.invoice_number
        assert order.payment_processor_metadata["processor"] == "asaas"
        attempt = await PaymentRepository.from_session(
            session
        ).get_pending_asaas_renewal(order.id)
        if scenario == "automatic":
            assert attempt is not None
            assert attempt.amount == 1495
            assert attempt.trigger == PaymentTrigger.subscription_cycle
            assert sub.status == SubscriptionStatus.active
            return
        assert attempt is None
        if scenario == "free":
            assert order.status == OrderStatus.paid
            assert order.due_amount == 0
            assert sub.status == SubscriptionStatus.active
            return
        assert order.due_amount == 1495
        assert sub.past_due_at is not None
        assert order.next_payment_attempt_at == sub.past_due_deadline
        stripe_card = await create_payment_method(save_fixture, customer)
        await order_service.schedule_retry_for_past_due_orders(
            session, customer, stripe_card
        )
        assert sub.payment_method_id == method.id
        assert not any(
            call.args[0] == "order.trigger_payment" for call in jobs.call_args_list
        )
        path = f"/v1/customer-portal/orders/{order.id}/pay-asaas"
        if scenario == "expired":
            assert sub.past_due_deadline
            with time_machine.travel(sub.past_due_deadline + timedelta(seconds=1)):
                await order_service.process_dunning_order(session, order)
            assert sub.status == SubscriptionStatus.canceled
            assert order.next_payment_attempt_at is None
            tokenize.assert_called_once()
            return
        tokenize.return_value = httpx2.Response(
            200,
            json={
                "creditCardBrand": "MASTERCARD",
                "creditCardNumber": "8275",
                "creditCardToken": TOKEN
                if scenario == "same_token"
                else "replacement-secret",
            },
        )
        response = await client.post(path, json={"replacement": "mastercard"})
        if scenario == "same_token":
            assert response.status_code == 403
            assert (
                await PaymentRepository.from_session(session).get_pending_asaas_renewal(
                    order.id
                )
                is None
            )
            return
        assert response.status_code == 202
        assert "replacement-secret" not in response.text
        assert (
            response.json()["payment_processor_metadata"]["intent_status"]
            == "processing"
        )
        attempt = await PaymentRepository.from_session(
            session
        ).get_pending_asaas_renewal(order.id)
        assert attempt is not None
        assert attempt.amount == 1495
        assert attempt.method_metadata["last4"] == "8275"
        duplicate = await client.post(path, json={"replacement": "visa"})
        assert duplicate.status_code == 409
        assert tokenize.call_count == 2
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                session.bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ),
        )
        confirmed = {
            "id": "pay_recovered",
            "customer": "cus_test",
            "value": 14.95,
            "netValue": 14,
            "billingType": "CREDIT_CARD",
            "status": "CONFIRMED",
            "externalReference": str(attempt.id),
            "deleted": False,
            "creditCard": {"creditCardNumber": "8275", "creditCardBrand": "MASTERCARD"},
        }
        url = f"{SANDBOX_API_BASE_URL}/payments"
        http_mocks["GET", url] = Mock(
            side_effect=[
                httpx2.Response(200, json={"totalCount": 0, "data": []}),
                httpx2.Response(200, json={"totalCount": 1, "data": [confirmed]}),
            ]
        )
        post = http_mocks["POST", url] = Mock(
            return_value=httpx2.Response(200, json=confirmed)
        )
        invoice = order.invoice_number
        await renewal(attempt.id)
        await renewal(attempt.id)
        await renewal(attempt.id)
        post.assert_called_once()
        assert (
            json.loads(post.call_args.args[0].content)["creditCardToken"]
            == "replacement-secret"
        )
        recovered = await OrderRepository.from_session(session).get_by_id(order.id)
        assert recovered is not None
        assert recovered.paid
        assert recovered.invoice_number == invoice
        assert recovered.next_payment_attempt_at is None
        active = await SubscriptionRepository.from_session(session).get_by_id(sub.id)
        assert active is not None
        assert active.status == SubscriptionStatus.active
        assert active.past_due_at is None


@pytest.mark.anyio
@pytest.mark.auth
@pytest.mark.usefixtures("user_organization")
@pytest.mark.api_version(V2027_01)
class TestPlanChange:
    @pytest.mark.parametrize(
        "scenario",
        ["paid", "declined", "no_consent", "even", "downgrade", "revoke", "end_cycle"],
    )
    async def test_invoice(
        self,
        scenario: str,
        session: AsyncSession,
        save_fixture: SaveFixture,
        customer: Customer,
        organization: Organization,
        recurring_checkout: Checkout,
        tokenize: Mock,
        client: httpx2.AsyncClient,
        redis: Redis,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", True)
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                session.bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ),
        )
        checkout = recurring_checkout
        method = await subscription_card.prepare(session, checkout.id, "visa")
        checkout.status = CheckoutStatus.succeeded
        if scenario != "no_consent":
            checkout.payment_processor_metadata = {
                **checkout.payment_processor_metadata,
                "asaas_auto_renew": "true",
            }
        assert checkout.product is not None
        previous = checkout.product.id
        now = utc_now()
        sub = await create_active_subscription(
            save_fixture,
            customer=customer,
            product=checkout.product,
            currency="brl",
            payment_method=method,
            current_period_start=now - timedelta(days=15),
            current_period_end=now + timedelta(days=15),
        )
        sub.checkout = checkout
        downgrade = scenario in {"downgrade", "revoke", "end_cycle"}
        price = 790 if downgrade else 2990 if scenario == "even" else 4990
        target = await create_product(
            save_fixture,
            organization=organization,
            recurring_interval=SubscriptionRecurringInterval.month,
            prices=[(price, "brl")],
        )
        target.is_tax_applicable = scenario == "paid"
        if scenario == "paid":
            customer.billing_address = Address.model_validate({"country": "BR"})
            sub.tax_behavior = TaxBehavior.exclusive
            calculate = mocker.patch(
                "polar.order.amounts.tax_calculation_service.calculate",
                return_value=(
                    {
                        "processor_id": "tax_calculation",
                        "amount": 100,
                        "currency": "brl",
                        "tax_behavior": TaxBehavior.exclusive,
                        "tax_breakdown": [],
                    },
                    TaxProcessor.stripe,
                ),
            )
            record = mocker.patch(
                "polar.order.service.tax_calculation_service.record",
                return_value=("tax_record", TaxProcessor.stripe),
            )
        await session.flush()
        path = f"/v1/subscriptions/{sub.id}"
        body = {"product_id": str(target.id), "proration_behavior": "invoice"}
        if downgrade:
            preview = await client.post(f"{path}/change-preview", json=body)
            assert preview.json()["proration_amount"] == -1100
            assert preview.json()["due_amount"] == 0
        response = await client.patch(path, json=body)
        if scenario == "no_consent":
            assert response.status_code == 402, response.text
            return
        assert response.status_code == 200, response.text
        orders = OrderRepository.from_session(session)
        (order,) = await orders.get_all_by_subscription(sub.id)
        assert order.billing_reason == OrderBillingReasonInternal.subscription_update
        attempt = await PaymentRepository.from_session(
            session
        ).get_pending_asaas_renewal(order.id)
        if scenario == "even" or downgrade:
            assert response.json()["product_id"] == str(target.id)
            assert order.paid
            assert order.total_amount == 0
            assert order.applied_balance_amount == 0
            assert attempt is None
            if scenario in {"revoke", "end_cycle"}:
                entries = BillingEntryRepository.from_session(session)
                (credit,) = await entries.get_pending_by_subscription(sub.id)
                assert credit.amount == 1100
                if scenario == "revoke":
                    assert (await client.delete(path)).status_code == 200
                else:
                    scheduled = await client.patch(
                        path, json={"cancel_at_period_end": True}
                    )
                    assert scheduled.status_code == 200
                    assert await entries.get_pending_by_subscription(sub.id)
                    with time_machine.travel(sub.current_period_end, tick=False):
                        await subscription_cycle(sub.id)
                assert (await client.get(path)).json()["status"] == "canceled"
                assert not await entries.get_pending_by_subscription(sub.id)
                expired = await entries.get_by_id(credit.id, include_deleted=True)
                assert expired is not None
                assert expired.deleted_at is not None
                assert expired.amount == 1100
                assert expired.order_item_id is None
                assert len(await orders.get_all_by_subscription(sub.id)) == 1
                return
            if scenario == "downgrade":
                for expected_count, due in enumerate((0, 480), start=2):
                    active = await SubscriptionRepository.from_session(
                        session
                    ).get_by_id(sub.id)
                    assert active is not None
                    await session.refresh(
                        active, attribute_names=["current_period_end"]
                    )
                    period_end = active.current_period_end
                    assert period_end is not None
                    with time_machine.travel(period_end, tick=False):
                        await subscription_cycle(sub.id)
                        for _ in range(2):
                            await create_subscription_order(
                                sub.id,
                                OrderBillingReasonInternal.subscription_cycle,
                                force=True,
                            )
                    invoices = await orders.get_all_by_subscription(sub.id)
                    assert len(invoices) == expected_count
                    cycle = max(invoices, key=lambda item: item.created_at)
                    assert cycle.due_amount == due
                    assert cycle.applied_balance_amount == 0
                    payment = await PaymentRepository.from_session(
                        session
                    ).get_pending_asaas_renewal(cycle.id)
                    assert (payment.amount if payment else 0) == due
            return
        assert response.json()["product_id"] == str(previous)
        assert response.json()["pending_update"]["product_id"] == str(target.id)
        assert order.due_amount == (1100 if scenario == "paid" else 1000)
        assert attempt is not None
        assert (await client.patch(path, json=body)).status_code == 409
        assert (await client.delete(path)).status_code == 409
        subscriptions = SubscriptionRepository.from_session(session)
        waiting = await subscriptions.get_by_id(sub.id)
        assert waiting is not None
        waiting.scheduler_locked_at = utc_now()
        await session.flush()
        await subscription_cycle(sub.id, force=True)
        held = (await client.get(path)).json()
        assert held["product_id"] == str(previous)
        assert held["pending_update"]["product_id"] == str(target.id)
        url = f"{SANDBOX_API_BASE_URL}/payments"
        pending = {
            "id": "pay_update",
            "customer": "cus_test",
            "value": order.due_amount / 100,
            "billingType": "CREDIT_CARD",
            "externalReference": str(attempt.id),
            "deleted": False,
            "status": "PENDING",
        }
        lookup = http_mocks["GET", url] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 0, "data": []})
        )
        create = http_mocks["POST", url] = Mock(
            return_value=httpx2.Response(200, json=pending)
        )
        pay = http_mocks["POST", f"{url}/pay_update/payWithCreditCard"] = Mock(
            return_value=httpx2.Response(
                400, json={"errors": [{"code": "invalid_creditCard"}]}
            )
            if scenario == "declined"
            else httpx2.Response(200)
        )
        await renewal(attempt.id)
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [pending]}
        )
        await renewal(attempt.id)
        if scenario == "paid":
            assert calculate.call_args.args[1:3] == ("brl", 1000)
            assert json.loads(create.call_args.args[0].content)["value"] == 11
            record.assert_not_awaited()
            pending.update(
                status="CONFIRMED",
                netValue=10.5,
                creditCard={"creditCardNumber": "2220", "creditCardBrand": "VISA"},
            )
            lookup.return_value = httpx2.Response(
                200, json={"totalCount": 1, "data": [pending]}
            )
            await renewal(attempt.id)
        await renewal(attempt.id)
        create.assert_called_once()
        pay.assert_called_once()
        (order,) = await orders.get_all_by_subscription(sub.id)
        assert order.payment_lock_acquired_at is None
        if scenario == "paid":
            record.assert_awaited_once()
            assert record.call_args.kwargs["tax_amount"] == 100
            assert order.tax_transaction_processor_id == "tax_record"
        assert order.status == (
            OrderStatus.paid if scenario == "paid" else OrderStatus.void
        )
        result = (await client.get(path)).json()
        assert result["status"] == "active"
        assert result["product_id"] == str(
            target.id if scenario == "paid" else previous
        )
        assert result["pending_update"] is None
        settled = await subscriptions.get_by_id(sub.id)
        assert settled is not None
        await session.refresh(settled, attribute_names=["scheduler_locked_at"])
        assert settled.scheduler_locked_at is None


@pytest.mark.anyio
class TestRenewal:
    @pytest.fixture
    async def renewal_order(
        self,
        recurring_checkout: Checkout,
        customer: Customer,
        session: AsyncSession,
        save_fixture: SaveFixture,
        tokenize: Mock,
        redis: Redis,
        mocker: MockerFixture,
    ) -> Order:
        mocker.patch.object(RedisMiddleware, "get", return_value=redis)
        mocker.patch.object(
            SQLAlchemyMiddleware,
            "get_async_session",
            side_effect=async_sessionmaker(
                session.bind,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ),
        )
        checkout = recurring_checkout
        method = await subscription_card.prepare(session, checkout.id, "visa")
        checkout.status = CheckoutStatus.succeeded
        assert checkout.product is not None
        subscription = await create_active_subscription(
            save_fixture,
            customer=customer,
            product=checkout.product,
            payment_method=method,
            currency="brl",
        )
        subscription.checkout = checkout
        return await create_order(
            save_fixture,
            customer=customer,
            subscription=subscription,
            product=checkout.product,
            status=OrderStatus.pending,
            invoice_number="INV-1",
            currency="brl",
            subtotal_amount=2990,
            discount_amount=490,
            billing_reason=OrderBillingReasonInternal.subscription_cycle,
        )

    @pytest.fixture
    async def automatic_attempt(
        self,
        session: AsyncSession,
        renewal_order: Order,
        recurring_checkout: Checkout,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> Payment:
        mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", True)
        checkout = recurring_checkout
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "asaas_auto_renew": "true",
        }
        order = renewal_order
        sub = order.subscription
        assert sub is not None
        await session.flush()
        token = await subscription_card.get_for_subscription(
            session,
            sub.id,
            organization_id=order.organization_id,
            customer_id=order.customer_id,
        )
        async with order_service.acquire_payment_lock(session, order):
            attempt = await subscription_card.queue_renewal(
                session, order, token, PaymentTrigger.subscription_cycle
            )
        await session.flush()
        pending = {
            "id": "pay_cycle",
            "customer": "cus_test",
            "externalReference": str(attempt.id),
            "billingType": "CREDIT_CARD",
            "value": 25,
            "status": "PENDING",
            "deleted": False,
        }
        url = f"{SANDBOX_API_BASE_URL}/payments"
        http_mocks["GET", url] = Mock(
            return_value=httpx2.Response(200, json={"totalCount": 0, "data": []})
        )
        http_mocks["POST", url] = Mock(return_value=httpx2.Response(200, json=pending))
        http_mocks["POST", f"{url}/pay_cycle/payWithCreditCard"] = Mock(
            return_value=httpx2.Response(200)
        )
        return attempt

    @pytest.mark.parametrize(
        "scenario",
        [
            "success",
            "creation_timeout",
            "debit_timeout",
            "challenge",
            "capture_refused",
            "disabled",
            "wrong_amount",
            "cancel_after_creation",
            "no_consent",
            "webhook",
        ],
    )
    async def test_automatic(
        self,
        scenario: str,
        session: AsyncSession,
        renewal_order: Order,
        recurring_checkout: Checkout,
        automatic_attempt: Payment,
        redis: Redis,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        attempt = automatic_attempt
        checkout = recurring_checkout
        order = renewal_order
        url = f"{SANDBOX_API_BASE_URL}/payments"
        lookup = http_mocks["GET", url]
        create = http_mocks["POST", url]
        pay = http_mocks["POST", f"{url}/pay_cycle/payWithCreditCard"]
        pending = create.return_value.json()
        assert not await redis.get(f"asaas:buyer:{attempt.id}")
        if scenario == "no_consent":
            checkout.payment_processor_metadata = {
                "asaas_customer_id": "cus_test",
            }
            await session.flush()
        if scenario == "creation_timeout":
            create.side_effect = httpx2.ReadTimeout("timeout")
        if scenario == "debit_timeout":
            pay.side_effect = httpx2.ReadTimeout("timeout")
        await renewal(attempt.id)
        if scenario == "no_consent":
            create.assert_not_called()
            pay.assert_not_called()
            return
        body = json.loads(create.call_args.args[0].content)
        assert body == {
            **{
                k: pending[k]
                for k in ("customer", "billingType", "value", "externalReference")
            },
            "dueDate": utc_now().date().isoformat(),
        }
        if scenario == "creation_timeout":
            with pytest.raises(Retry):
                await renewal(attempt.id)
        if scenario == "wrong_amount":
            pending["value"] = 12
        if scenario == "challenge":
            pending["threeDSecureChallengeUrl"] = "https://issuer.invalid/secret"
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [pending]}
        )
        if scenario == "wrong_amount":
            with pytest.raises(AsaasClientError):
                await renewal(attempt.id)
            pay.assert_not_called()
            return
        if scenario == "challenge":
            with pytest.raises(Retry):
                await renewal(attempt.id)
            pay.assert_not_called()
            await session.refresh(order)
            assert not order.paid
            assert order.payment_lock_acquired_at is not None
            assert "issuer.invalid" not in str(order.payment_processor_metadata)
            return
        if scenario == "disabled":
            mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", False)
        if scenario == "cancel_after_creation":
            assert order.subscription is not None
            order.subscription.status = SubscriptionStatus.canceled
            await session.flush()
        if scenario == "webhook":
            await process_renewal(
                session,
                redis,
                attempt.id,
                connection_id=checkout.asaas_connection_id,
                provider_id="pay_cycle",
            )
            pay.assert_not_called()
        await renewal(attempt.id)
        if scenario in {"disabled", "cancel_after_creation"}:
            pay.assert_not_called()
            await session.refresh(order)
            assert order.payment_lock_acquired_at is None
            return
        assert json.loads(pay.call_args.args[0].content) == {"creditCardToken": TOKEN}
        if scenario == "capture_refused":
            mocker.patch("polar.external_event.service.enqueue_job")
            event = await external_event_service.enqueue(
                session,
                ExternalEventSource.asaas,
                "asaas.webhook.payment",
                str(uuid4()),
                {
                    "checkout_id": str(attempt.id),
                    "connection_id": str(checkout.asaas_connection_id),
                    "payment_id": "pay_cycle",
                    "event": "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED",
                },
            )
            await payment_webhook(event.id)
            await renewal(attempt.id)
            await session.refresh(attempt)
            await session.refresh(order)
            assert attempt.is_failed
            assert order.status == OrderStatus.pending
            assert order.payment_lock_acquired_at is None
            pay.assert_called_once()
            return
        with pytest.raises(Retry):
            await renewal(attempt.id)
        await session.refresh(attempt)
        assert attempt.processor_id == "pay_cycle"
        assert attempt.processor_metadata["debit_submitted"]
        assert attempt.status == PaymentStatus.pending
        confirmed = {
            **pending,
            "status": "CONFIRMED",
            "netValue": 24,
            "creditCard": {"creditCardBrand": "VISA", "creditCardNumber": "2220"},
        }
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [confirmed]}
        )
        mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", False)
        await renewal(attempt.id)
        await session.refresh(order)
        assert order.paid
        assert order.invoice_number == "INV-1"
        assert order.payment_lock_acquired_at is None
        if scenario == "webhook":
            with pytest.raises(Retry):
                await process_renewal(
                    session,
                    redis,
                    attempt.id,
                    connection_id=checkout.asaas_connection_id,
                    provider_id="pay_cycle",
                    event_type="PAYMENT_REFUNDED",
                )
        await renewal(attempt.id)
        create.assert_called_once()
        pay.assert_called_once()

    async def test_other_merchant_cannot_settle_pending_renewal(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        organization_second: Organization,
        renewal_order: Order,
        automatic_attempt: Payment,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        account = uuid4()
        secret = SecretStr("second-merchant-test-webhook-secret")
        http_mocks["GET", f"{SANDBOX_API_BASE_URL}/myAccount/status"] = Mock(
            return_value=httpx2.Response(200, json={"id": str(account)})
        )
        await asaas_connection.update(
            session,
            organization_second,
            PaymentProviderUpdate(
                processor=PaymentProcessor.asaas,
                api_key=SecretStr("$aact_hmlg_second"),
                webhook_secret=secret,
            ),
        )
        url = f"{SANDBOX_API_BASE_URL}/payments"
        await renewal(automatic_attempt.id)
        pending = http_mocks["POST", url].return_value.json()
        lookup = http_mocks["GET", url]
        lookup.reset_mock()
        enqueue = mocker.patch("polar.external_event.service.enqueue_job")
        response = await client.post(
            "/v1/integrations/asaas/webhook",
            headers={"asaas-access-token": secret.get_secret_value()},
            json={
                "id": "evt_other_merchant",
                "event": "PAYMENT_CONFIRMED",
                "account": {"id": str(account)},
                "payment": {**pending, "status": "CONFIRMED"},
            },
        )
        assert response.status_code == 200
        enqueue.assert_called_once()
        await payment_webhook(enqueue.call_args.args[1])
        lookup.assert_not_called()
        attempt = await PaymentRepository.from_session(
            session
        ).get_pending_asaas_renewal(renewal_order.id)
        assert attempt is not None
        assert attempt.id == automatic_attempt.id
        order = await OrderRepository.from_session(session).get_by_id(renewal_order.id)
        assert order is not None
        assert order.payment_lock_acquired_at is not None
        assert not order.paid

        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [pending]}
        )
        await renewal(automatic_attempt.id)
        debit = http_mocks["POST", f"{url}/pay_cycle/payWithCreditCard"]
        debit.assert_called_once()
        assert debit.call_args.args[0].headers["access_token"] == "$aact_hmlg_test"

    @pytest.mark.auth(CUSTOMER_AUTH_SUBJECT)
    @pytest.mark.api_version(V2027_01)
    @pytest.mark.parametrize("scenario", ["saved", "replacement", "token_collision"])
    async def test_declined_renewal_recovery(
        self,
        client: httpx2.AsyncClient,
        session: AsyncSession,
        renewal_order: Order,
        recurring_checkout: Checkout,
        automatic_attempt: Payment,
        tokenize: Mock,
        scenario: str,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        order = renewal_order
        sub = order.subscription
        assert sub is not None
        url = f"{SANDBOX_API_BASE_URL}/payments"
        lookup = http_mocks["GET", url]
        create = http_mocks["POST", url]
        pay = http_mocks["POST", f"{url}/pay_cycle/payWithCreditCard"]
        pay.return_value = httpx2.Response(
            400, json={"errors": [{"code": "invalid_creditCard"}]}
        )
        await renewal(automatic_attempt.id)
        pending = create.return_value.json()
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [pending]}
        )
        await renewal(automatic_attempt.id)
        await renewal(automatic_attempt.id)
        await session.refresh(sub)
        await session.refresh(order)
        assert sub.status == SubscriptionStatus.past_due
        assert order.status == OrderStatus.pending
        assert order.payment_lock_acquired_at is None
        assert order.next_payment_attempt_at == sub.past_due_deadline
        pay.assert_called_once()
        assert json.loads(pay.call_args.args[0].content) == {"creditCardToken": TOKEN}

        replacement = "mastercard" if scenario != "saved" else None
        expected_token = "replacement-secret" if scenario == "replacement" else TOKEN
        card = {"creditCardBrand": "MASTERCARD", "creditCardNumber": "8275"}
        tokenize.return_value = httpx2.Response(
            200, json={**card, "creditCardToken": expected_token}
        )
        queued = mocker.patch("polar.integrations.asaas.subscription_card.enqueue_job")
        path = f"/v1/customer-portal/orders/{order.id}/pay-asaas"
        response = await client.post(path, json={"replacement": replacement})
        payments = PaymentRepository.from_session(session)
        if scenario == "token_collision":
            assert response.status_code == 403
            assert "could not be distinguished" in response.text
            queued.assert_not_called()
            assert await payments.get_pending_asaas_renewal(order.id) is None
            pay.assert_called_once()
            replacement = None
            response = await client.post(path, json={})
        assert response.status_code == 202
        assert expected_token not in response.text
        assert (
            await client.post(path, json={"replacement": replacement})
        ).status_code == 409
        retry = await payments.get_pending_asaas_renewal(order.id)
        assert retry is not None
        queued.assert_called_once_with("asaas.renewal", retry.id)
        assert retry.trigger == PaymentTrigger.retry_customer
        assert retry.processor_id == pending["id"]
        assert retry.processor_metadata["charge_reference"] == str(automatic_attempt.id)
        pay.return_value = httpx2.Response(200)
        await renewal(retry.id)
        assert json.loads(pay.call_args.args[0].content) == {
            "creditCardToken": expected_token
        }
        if not replacement:
            card = {"creditCardBrand": "VISA", "creditCardNumber": "2220"}
        confirmed = {
            **pending,
            "status": "CONFIRMED",
            "netValue": 24,
            "creditCard": card,
        }
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [confirmed]}
        )
        mocker.patch("polar.external_event.service.enqueue_job")
        event = await external_event_service.enqueue(
            session,
            ExternalEventSource.asaas,
            "asaas.webhook.payment",
            str(uuid4()),
            {
                "checkout_id": str(automatic_attempt.id),
                "connection_id": str(recurring_checkout.asaas_connection_id),
                "payment_id": pending["id"],
                "event": "PAYMENT_CONFIRMED",
            },
        )
        await payment_webhook(event.id)
        await session.refresh(retry)
        assert retry.is_succeeded
        assert retry.method_metadata["last4"] == card["creditCardNumber"]
        await renewal(retry.id)
        await renewal(automatic_attempt.id)
        attempts = await payments.get_all_by_order(order.id)
        assert {p.id: p.status for p in attempts} == {
            automatic_attempt.id: PaymentStatus.failed,
            retry.id: PaymentStatus.succeeded,
        }
        create.assert_called_once()
        assert pay.call_count == 2
        orders = OrderRepository.from_session(session)
        (paid,) = await orders.get_all_by_subscription(sub.id)
        assert paid.paid
        assert paid.invoice_number == order.invoice_number
        assert paid.next_payment_attempt_at is None
        assert paid.payment_lock_acquired_at is None
        active = await SubscriptionRepository.from_session(session).get_by_id(sub.id)
        assert active is not None
        assert active.status == SubscriptionStatus.active
        assert active.past_due_at is None
        if scenario == "saved":
            tokenize.assert_called_once()
            return

        jobs = mocker.patch("polar.subscription.service.enqueue_job")
        period_end = active.current_period_end
        assert period_end is not None
        with time_machine.travel(period_end, tick=False):
            await subscription_cycle(active.id)
            (job,) = [
                call
                for call in jobs.call_args_list
                if call.args[0] == "order.create_subscription_order"
            ]
            await create_subscription_order(*job.args[1:], **job.kwargs, force=True)
        (invoice,) = await orders.get_all_by_subscription(
            sub.id, status=OrderStatus.pending
        )
        assert invoice.invoice_number != paid.invoice_number
        following = await payments.get_pending_asaas_renewal(invoice.id)
        assert following is not None
        assert following.trigger == PaymentTrigger.subscription_cycle
        next_charge = {
            **pending,
            "id": "pay_next",
            "externalReference": str(following.id),
            "value": 29.90,
        }
        settled = {
            **next_charge,
            "status": "CONFIRMED",
            "creditCard": card,
            "netValue": 28.52,
        }
        lookup.side_effect = [
            httpx2.Response(200, json={"totalCount": len(data), "data": data})
            for data in ([], [next_charge], [settled])
        ]
        create.return_value = httpx2.Response(200, json=next_charge)
        capture = http_mocks["POST", f"{url}/pay_next/payWithCreditCard"] = Mock(
            return_value=httpx2.Response(200)
        )
        await renewal(following.id)
        await renewal(following.id)
        assert json.loads(capture.call_args.args[0].content) == {
            "creditCardToken": expected_token
        }
        await renewal(following.id)
        await session.refresh(invoice)
        assert invoice.paid
        assert create.call_count == 2
        assert tokenize.call_count == 2
        capture.assert_called_once()

    @pytest.mark.parametrize(
        "scenario",
        [
            "success",
            "timeout",
            "declined",
            "expired",
            "wrong_customer",
            "wrong_payment",
            "canceled",
            "webhook",
            "risk_declined",
        ],
    )
    async def test_dispatch(
        self,
        scenario: str,
        recurring_checkout: Checkout,
        renewal_order: Order,
        session: AsyncSession,
        redis: Redis,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
        jobs = mocker.patch("polar.order.service.enqueue_job")
        checkout = recurring_checkout
        order = renewal_order
        subscription = order.subscription
        assert subscription is not None
        with pytest.raises(NotPermitted):
            await request_renewal(session, redis, order, buyer_ip=None)
        attempt = await request_renewal(session, redis, order, buyer_ip="192.0.2.8")
        assert attempt.id != checkout.id
        assert attempt.amount == 2500
        assert attempt.checkout_id is None
        with pytest.raises(PaymentAlreadyInProgress):
            await request_renewal(session, redis, order, buyer_ip="192.0.2.8")
        await session.flush()
        if scenario == "expired":
            await redis.delete(f"asaas:buyer:{attempt.id}")
        if scenario == "canceled":
            subscription.status = SubscriptionStatus.canceled
            await session.flush()
        matched = {
            "id": "pay_renewal",
            "customer": "cus_test",
            "value": 25,
            "netValue": 24,
            "billingType": "CREDIT_CARD",
            "status": "CONFIRMED",
            "externalReference": str(attempt.id),
            "deleted": False,
            "creditCard": {"creditCardNumber": "2220", "creditCardBrand": "VISA"},
        }
        url = f"{SANDBOX_API_BASE_URL}/payments"
        empty = httpx2.Response(200, json={"totalCount": 0, "data": []})
        lookup = http_mocks["GET", url] = Mock(return_value=empty)
        http_mocks["GET", f"{url}/pay_renewal"] = Mock(
            return_value=httpx2.Response(404)
        )
        post = http_mocks["POST", url] = Mock(
            return_value=httpx2.Response(
                400 if scenario == "declined" else 200, json=matched
            ),
            side_effect=httpx2.ReadTimeout("timeout")
            if scenario == "timeout"
            else None,
        )
        await renewal(attempt.id)
        if scenario in {"expired", "canceled", "declined"}:
            await renewal(attempt.id)
            await session.refresh(attempt)
            await session.refresh(order)
            await session.refresh(subscription)
            assert attempt.status == PaymentStatus.failed
            assert order.payment_lock_acquired_at is None
            if scenario == "declined":
                post.assert_called_once()
                assert subscription.status == SubscriptionStatus.past_due
                assert order.next_payment_attempt_at == subscription.past_due_deadline
            else:
                post.assert_not_called()
            return
        post.assert_called_once()
        body = json.loads(post.call_args.args[0].content)
        assert body["remoteIp"] == "192.0.2.8"
        assert body["creditCardToken"] == TOKEN
        assert body["externalReference"] == str(attempt.id)
        assert body["value"] == 25
        with pytest.raises(Retry):
            await renewal(attempt.id)
        assert not order.paid
        assert order.payment_lock_acquired_at is not None
        if scenario == "wrong_customer":
            matched["customer"] = "cus_other"
        if scenario == "wrong_payment":
            matched["id"] = "pay_unrelated"
        if scenario == "risk_declined":
            matched["status"] = "REPROVED_BY_RISK_ANALYSIS"
        lookup.return_value = httpx2.Response(
            200, json={"totalCount": 1, "data": [matched]}
        )
        if scenario == "wrong_customer":
            with pytest.raises(AsaasClientError):
                await renewal(attempt.id)
            assert order.status == OrderStatus.pending
            return
        if scenario == "wrong_payment":
            with pytest.raises(PolarTaskError, match="payment mismatch"):
                await renewal(attempt.id)
            await session.refresh(attempt)
            assert attempt.status == PaymentStatus.pending
            assert attempt.processor_id == "pay_renewal"
            post.assert_called_once()
            return
        if scenario == "webhook":
            mocker.patch("polar.external_event.service.enqueue_job")
            event = await external_event_service.enqueue(
                session,
                ExternalEventSource.asaas,
                "asaas.webhook.payment",
                str(uuid4()),
                {
                    "checkout_id": str(attempt.id),
                    "connection_id": str(checkout.asaas_connection_id),
                    "payment_id": "pay_renewal",
                    "event": "PAYMENT_CONFIRMED",
                },
            )
            await payment_webhook(event.id)
        else:
            await renewal(attempt.id)
        await renewal(attempt.id)
        await session.refresh(order)
        await session.refresh(attempt)
        post.assert_called_once()
        if scenario == "risk_declined":
            assert attempt.status == PaymentStatus.failed
            assert order.payment_lock_acquired_at is None
            assert not order.paid
            return
        assert order.status == OrderStatus.paid
        assert order.invoice_number == "INV-1"
        assert order.payment_lock_acquired_at is None
        assert attempt.processor_id == "pay_renewal"
        assert attempt.processor_metadata["net_amount"] == 2400
        assert (
            len(
                await PaymentRepository.from_session(session).get_all_by_order(order.id)
            )
            == 1
        )
        assert not any(call.args[0] == "order.balance" for call in jobs.call_args_list)


@pytest.mark.anyio
class TestSubscriptionCard:
    async def test_disabled_account_can_only_finish_an_existing_payment(
        self,
        session: AsyncSession,
        recurring_checkout: Checkout,
        tokenize: Mock,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        checkout = recurring_checkout
        method = await subscription_card.prepare(session, checkout.id, "visa")
        payment = await create_payment(
            save_fixture,
            organization,
            checkout=checkout,
            processor=PaymentProcessor.asaas,
            amount=checkout.total_amount,
            currency=checkout.currency,
        )
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "asaas_payment_id": payment.processor_id,
        }
        checkout.status = CheckoutStatus.confirmed
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(processor=PaymentProcessor.stripe),
        )
        assert (
            await subscription_card.for_fulfillment(session, checkout, payment, None)
            == method
        )

    @pytest.mark.parametrize("failure", ["customer", "amount", "missing_payment"])
    async def test_no_fulfillment_on_mismatch(
        self,
        session: AsyncSession,
        recurring_checkout: Checkout,
        tokenize: Mock,
        save_fixture: SaveFixture,
        organization: Organization,
        failure: str,
    ) -> None:
        checkout = recurring_checkout
        await subscription_card.prepare(session, checkout.id, "visa")
        checkout.status = CheckoutStatus.confirmed
        checkout.payment_processor_metadata = {
            "asaas_customer_id": "cus_other" if failure == "customer" else "cus_test",
            "asaas_payment_id": "pay_test",
        }
        payment = (
            None
            if failure == "missing_payment"
            else await create_payment(
                save_fixture,
                organization,
                checkout=checkout,
                processor=PaymentProcessor.asaas,
                processor_id="pay_test",
                amount=1 if failure == "amount" else checkout.total_amount,
                currency=checkout.currency,
            )
        )
        with pytest.raises(NotPermitted):
            await checkout_service.handle_success(session, checkout, payment)
        assert (
            await SubscriptionRepository.from_session(session).get_by_checkout_id(
                checkout.id
            )
            is None
        )
        assert (
            await OrderRepository.from_session(session).get_earliest_by_checkout_id(
                checkout.id
            )
            is None
        )

    @pytest.mark.parametrize(
        ("recurring_checkout", "trial"),
        [
            (SubscriptionRecurringInterval.month, False),
            (SubscriptionRecurringInterval.year, True),
        ],
        indirect=["recurring_checkout"],
    )
    async def test_pinned_method(
        self,
        session: AsyncSession,
        recurring_checkout: Checkout,
        customer: Customer,
        organization: Organization,
        organization_second: Organization,
        tokenize: Mock,
        trial: bool,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
    ) -> None:
        checkout = recurring_checkout
        if trial:
            checkout.trial_payment_setup_required = True
            checkout.trial_interval = TrialInterval.day
            checkout.trial_interval_count = 7
            checkout.trial_end = TrialInterval.day.get_end(checkout.created_at, 7)
            await session.flush()
        card = await subscription_card.prepare(session, checkout.id, "visa")
        replay = await subscription_card.prepare(session, checkout.id, "visa")
        assert replay.id == card.id
        tokenize.assert_called_once()
        payload = json.loads(tokenize.call_args.args[0].content)
        assert payload["customer"] == "cus_test"
        assert payload["remoteIp"] == "192.0.2.4"
        assert card.processor_id == str(checkout.id)
        assert card.customer_id == customer.id
        assert TOKEN not in str(card.method_metadata)
        assert TOKEN not in PaymentMethodCard.model_validate(card).model_dump_json()
        assert customer.default_payment_method_id is None
        assert (
            await payment_method_service.get_customer_payment_method(session, customer)
            is None
        )
        assert checkout.status == CheckoutStatus.open

        mocker.patch("polar.subscription.service.publish_checkout_event")
        checkout.status = CheckoutStatus.confirmed
        payment = None
        if not trial:
            payment = await create_payment(
                save_fixture,
                organization,
                checkout=checkout,
                processor=PaymentProcessor.asaas,
                amount=checkout.total_amount,
                currency=checkout.currency,
            )
            checkout.payment_processor_metadata = {
                **checkout.payment_processor_metadata,
                "asaas_payment_id": payment.processor_id,
            }
        await checkout_service.handle_success(session, checkout, payment)
        assert checkout.status == CheckoutStatus.succeeded
        with pytest.raises(NotConfirmedCheckout):
            await checkout_service.handle_success(session, checkout, payment)
        subscription = await SubscriptionRepository.from_session(
            session
        ).get_by_checkout_id(checkout.id)
        assert subscription is not None
        order = await OrderRepository.from_session(session).get_earliest_by_checkout_id(
            checkout.id
        )
        assert order is not None
        assert order.status == OrderStatus.paid
        assert order.total_amount == (0 if trial else 2990)
        assert order.subscription_id == subscription.id
        assert order.invoice_number is not None
        assert subscription.payment_method_id == card.id
        assert subscription.status == (
            SubscriptionStatus.trialing if trial else SubscriptionStatus.active
        )
        assert subscription.recurring_interval == (
            SubscriptionRecurringInterval.year
            if trial
            else SubscriptionRecurringInterval.month
        )
        await session.flush()
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(
                processor=PaymentProcessor.asaas,
                api_key=SecretStr("$aact_hmlg_rotated"),
            ),
        )
        token = await subscription_card.get_for_subscription(
            session,
            subscription.id,
            organization_id=organization.id,
            customer_id=customer.id,
        )
        assert token.connection_id == checkout.asaas_connection_id
        assert TOKEN not in token.token_encrypted.encrypted_value
        assert (await token.get_token()).get_secret_value() == TOKEN
        assert await token.connection.get_api_key() == "$aact_hmlg_rotated"
        for org_id, customer_id in (
            (organization_second.id, customer.id),
            (organization.id, uuid4()),
        ):
            with pytest.raises(NotPermitted):
                await subscription_card.get_for_subscription(
                    session,
                    subscription.id,
                    organization_id=org_id,
                    customer_id=customer_id,
                )
        if trial:
            subscription.payment_method = await create_payment_method(
                save_fixture, customer
            )
        else:
            await asaas_connection.update(
                session,
                organization,
                PaymentProviderUpdate(processor=PaymentProcessor.stripe),
            )
        await session.flush()
        with pytest.raises(NotPermitted):
            await subscription_card.get_for_subscription(
                session,
                subscription.id,
                organization_id=organization.id,
                customer_id=customer.id,
            )
