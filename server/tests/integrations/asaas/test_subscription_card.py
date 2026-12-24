import json
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import pytest
from dramatiq import Retry
from pydantic import SecretStr
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import async_sessionmaker

from polar.checkout.service import NotConfirmedCheckout
from polar.checkout.service import checkout as checkout_service
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import BadRequest, NotPermitted
from polar.external_event.service import external_event as external_event_service
from polar.integrations.asaas.card import AsaasCardDeclined
from polar.integrations.asaas.client import SANDBOX_API_BASE_URL, AsaasClientError
from polar.integrations.asaas.renewal import request_renewal
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.integrations.asaas.subscription_card import subscription_card
from polar.integrations.asaas.tasks import payment_webhook, renewal
from polar.kit.trial import TrialInterval
from polar.models import Checkout, Customer, Organization
from polar.models.checkout import CheckoutStatus
from polar.models.external_event import ExternalEventSource
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus
from polar.models.subscription import SubscriptionStatus
from polar.order.repository import OrderRepository
from polar.order.service import PaymentAlreadyInProgress
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.payment_method.schemas import PaymentMethodCard
from polar.payment_method.service import payment_method as payment_method_service
from polar.postgres import AsyncSession
from polar.redis import Redis
from polar.subscription.repository import SubscriptionRepository
from polar.worker import RedisMiddleware, SQLAlchemyMiddleware
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_checkout,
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
class TestRenewal:
    @pytest.mark.parametrize(
        "scenario",
        [
            "success",
            "timeout",
            "declined",
            "expired",
            "wrong_customer",
            "canceled",
            "webhook",
            "risk_declined",
        ],
    )
    async def test_dispatch(
        self,
        scenario: str,
        recurring_checkout: Checkout,
        customer: Customer,
        session: AsyncSession,
        save_fixture: SaveFixture,
        tokenize: Mock,
        redis: Redis,
        http_mocks: dict[tuple[str, str], Mock],
        mocker: MockerFixture,
    ) -> None:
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
        jobs = mocker.patch("polar.order.service.enqueue_job")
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
        order = await create_order(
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
