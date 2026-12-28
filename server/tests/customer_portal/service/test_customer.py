from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError
from pytest_mock import MockerFixture

from polar.customer_portal.schemas.customer import (
    CustomerPaymentMethodCreate,
    CustomerPortalCustomerUpdate,
)
from polar.customer_portal.service.customer import (
    CustomerNotReady,
)
from polar.customer_portal.service.customer import (
    customer as customer_service,
)
from polar.event.system import SystemEvent
from polar.integrations.stripe.service import StripeService
from polar.kit.address import Address, AddressInput, CountryAlpha2, CountryAlpha2Input
from polar.models import Customer, Organization, PaymentMethod, Product
from polar.models.checkout import CheckoutStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_checkout,
    create_customer,
    create_payment_method,
)


@pytest.fixture
def stripe_service_mock() -> MagicMock:
    mock = MagicMock(spec=StripeService)
    return mock


@pytest.mark.anyio
class TestAddPaymentMethod:
    async def test_no_central_setup_intent(
        self, session: AsyncSession, customer: Customer, mocker: MockerFixture
    ) -> None:
        setup = mocker.patch("stripe.SetupIntent.create_async")
        with pytest.raises(CustomerNotReady):
            await customer_service.add_payment_method(
                session,
                customer,
                CustomerPaymentMethodCreate(
                    confirmation_token_id="ct_test",
                    set_default=True,
                    return_url="https://example.com/return",
                ),
            )
        setup.assert_not_awaited()


@pytest.mark.anyio
class TestDeletePaymentMethod:
    async def test_default_sends_customer_update_events(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        customer: Customer,
        payment_method: PaymentMethod,
        stripe_service_mock: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        customer.default_payment_method = payment_method
        await save_fixture(customer)
        mocker.patch(
            "polar.payment_method.service.stripe_service", new=stripe_service_mock
        )
        enqueue_job_mock = mocker.patch("polar.customer.repository.enqueue_job")

        await customer_service.delete_payment_method(session, payment_method)

        assert payment_method.deleted_at is not None
        assert customer.default_payment_method_id is None
        enqueue_job_mock.assert_any_call(
            "customer.webhook", WebhookEventType.customer_updated, customer.id
        )
        enqueue_job_mock.assert_any_call(
            "customer.event", customer.id, SystemEvent.customer_updated, {}
        )

    async def test_non_default_does_not_send_customer_update_events(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        customer: Customer,
        payment_method: PaymentMethod,
        stripe_service_mock: MagicMock,
        mocker: MockerFixture,
    ) -> None:
        default_payment_method = await create_payment_method(save_fixture, customer)
        customer.default_payment_method = default_payment_method
        await save_fixture(customer)
        mocker.patch(
            "polar.payment_method.service.stripe_service", new=stripe_service_mock
        )
        enqueue_job_mock = mocker.patch("polar.customer.repository.enqueue_job")

        await customer_service.delete_payment_method(session, payment_method)

        assert payment_method.deleted_at is not None
        assert customer.default_payment_method_id == default_payment_method.id
        assert default_payment_method.deleted_at is None
        enqueue_job_mock.assert_not_called()


@pytest.mark.anyio
class TestUpdate:
    async def test_explicit_null_billing_address(self) -> None:
        with pytest.raises(ValidationError):
            CustomerPortalCustomerUpdate.model_validate({"billing_address": None})

    async def test_billing_name_update(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        customer = await create_customer(
            save_fixture,
            organization=organization,
        )

        updated_customer = await customer_service.update(
            session,
            customer,
            CustomerPortalCustomerUpdate(
                billing_name="Polar Software Inc.",
            ),
        )

        assert updated_customer.billing_name == "Polar Software Inc."

    async def test_valid(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
    ) -> None:
        customer = await create_customer(save_fixture, organization=organization)

        updated_customer = await customer_service.update(
            session,
            customer,
            CustomerPortalCustomerUpdate(
                billing_name="Polar Software Inc.",
                billing_address=AddressInput(country=CountryAlpha2Input("FR")),
            ),
        )

        assert updated_customer.billing_name == "Polar Software Inc."
        assert updated_customer.billing_address is not None
        assert updated_customer.billing_address.country == "FR"

    @pytest.mark.parametrize(
        (
            "billing_country",
            "checkout_ip_country",
            "default_payment_method",
            "expected_event",
        ),
        [
            pytest.param("SE", "UG", None, None, id="country unchanged"),
            pytest.param(
                "UG",
                "UG",
                ("card", {"country": "SE"}),
                None,
                id="checkout ip confirms",
            ),
            pytest.param(
                "UG", "SE", ("card", {"country": "UG"}), None, id="card confirms"
            ),
            pytest.param(
                "BE",
                "SE",
                ("bancontact", {}),
                None,
                id="implied payment method country confirms",
            ),
            pytest.param(
                "UG",
                "SE",
                ("card", {"country": "SE"}),
                "customer_portal.billing_country_mismatch",
                id="no match",
            ),
            pytest.param(
                "UG",
                None,
                None,
                "customer_portal.billing_country_unverified",
                id="no known country",
            ),
        ],
    )
    async def test_billing_country_mismatch_is_only_logged(
        self,
        billing_country: str,
        checkout_ip_country: str | None,
        default_payment_method: tuple[str, dict[str, str]] | None,
        expected_event: str | None,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        product: Product,
    ) -> None:
        log_mock = mocker.patch("polar.customer_portal.service.customer.log")
        customer = await create_customer(
            save_fixture,
            organization=organization,
            billing_address=Address(country=CountryAlpha2("SE")),
        )
        if default_payment_method is not None:
            type, method_metadata = default_payment_method
            customer.default_payment_method = await create_payment_method(
                save_fixture, customer, type=type, method_metadata=method_metadata
            )
            await save_fixture(customer)
        subscription = await create_active_subscription(
            save_fixture, product=product, customer=customer
        )
        if checkout_ip_country is not None:
            checkout = await create_checkout(
                save_fixture, products=[product], status=CheckoutStatus.succeeded
            )
            checkout.customer_signals = {"ip_country": checkout_ip_country}
            await save_fixture(checkout)
            subscription.checkout = checkout
            await save_fixture(subscription)

        updated_customer = await customer_service.update(
            session,
            customer,
            CustomerPortalCustomerUpdate(
                billing_address=AddressInput(
                    country=CountryAlpha2Input(billing_country)
                )
            ),
        )

        assert updated_customer.billing_address is not None
        assert updated_customer.billing_address.country == billing_country
        logged_events = [call.args[0] for call in log_mock.info.call_args_list]
        assert logged_events == ([expected_event] if expected_event else [])

    async def test_billing_country_confirmed_by_new_default_payment_method(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        product: Product,
    ) -> None:
        log_mock = mocker.patch("polar.customer_portal.service.customer.log")
        customer = await create_customer(
            save_fixture,
            organization=organization,
            billing_address=Address(country=CountryAlpha2("SE")),
        )
        await create_active_subscription(
            save_fixture,
            product=product,
            customer=customer,
            payment_method=await create_payment_method(
                save_fixture, customer, method_metadata={"country": "SE"}
            ),
        )
        payment_method = await create_payment_method(
            save_fixture, customer, method_metadata={"country": "UG"}
        )

        await customer_service.update(
            session,
            customer,
            CustomerPortalCustomerUpdate(
                billing_address=AddressInput(country=CountryAlpha2Input("UG")),
                default_payment_method_id=payment_method.id,
            ),
        )

        log_mock.info.assert_not_called()

    async def test_billing_country_not_confirmed_by_one_of_several_subscriptions(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        product: Product,
    ) -> None:
        log_mock = mocker.patch("polar.customer_portal.service.customer.log")
        customer = await create_customer(
            save_fixture,
            organization=organization,
            billing_address=Address(country=CountryAlpha2("SE")),
        )
        for country in ("SE", "UG"):
            await create_active_subscription(
                save_fixture,
                product=product,
                customer=customer,
                payment_method=await create_payment_method(
                    save_fixture, customer, method_metadata={"country": country}
                ),
            )

        await customer_service.update(
            session,
            customer,
            CustomerPortalCustomerUpdate(
                billing_address=AddressInput(country=CountryAlpha2Input("UG"))
            ),
        )

        log_mock.info.assert_called_once_with(
            "customer_portal.billing_country_mismatch",
            customer_id=str(customer.id),
            organization_id=str(organization.id),
            checkout_ip_countries=[],
            payment_method_countries=["SE"],
            unconfirmed_subscription_count=1,
            billing_country="UG",
            previous_billing_country="SE",
        )
