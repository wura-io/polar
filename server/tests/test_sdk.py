from collections.abc import AsyncGenerator
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient, Response
from polar_sdk.v2026_04 import PolarAsync
from pydantic import SecretStr
from pytest_mock import MockerFixture

from polar.auth.scope import Scope
from polar.checkout.service import checkout as checkout_service
from polar.config import Environment, settings
from polar.enums import PaymentProcessor, SubscriptionRecurringInterval
from polar.exceptions import BadRequest
from polar.integrations.asaas.card import AsaasAccountKey
from polar.integrations.asaas.client import (
    PRODUCTION_API_BASE_URL,
    SANDBOX_API_BASE_URL,
)
from polar.integrations.asaas.schemas import PaymentProviderUpdate
from polar.integrations.asaas.service import asaas_connection
from polar.kit.encryption import get_key_provider
from polar.kit.utils import utc_now
from polar.models import (
    Benefit,
    Checkout,
    Customer,
    Organization,
    Product,
    User,
    UserOrganization,
)
from polar.postgres import AsyncSession
from tests.fixtures.auth import AuthSubjectFixture
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_active_subscription,
    create_checkout,
    create_order,
    create_product,
    create_subscription,
)


@pytest.fixture
async def polar(app: FastAPI) -> AsyncGenerator[PolarAsync]:
    sdk = PolarAsync("", base_url="http://test")
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer ", "Polar-Version": sdk.version},
    ) as client:
        await sdk._client._client.aclose()
        sdk._client._client = client
        yield sdk


@pytest.mark.anyio
@pytest.mark.auth
class TestSDK:
    """
    Those tests are here to ensure we do not introduce changes to the API that would break the SDK.

    Basically, we just run queries against our ASGI app to see if the SDK is able to parse the response without errors.
    """

    async def test_get_organization(
        self,
        polar: PolarAsync,
        organization: Organization,
        user_organization: UserOrganization,
    ) -> None:
        response = await polar.organizations.get(str(organization.id))
        assert response is not None

    async def test_list_products(
        self,
        polar: PolarAsync,
        product: Product,
        product_second: Product,
        user_organization: UserOrganization,
    ) -> None:
        products = [product, product_second]

        response = await polar.products.list()

        assert len(response.items) == len(products)

    async def test_list_benefits(
        self,
        polar: PolarAsync,
        benefits: list[Benefit],
        user_organization: UserOrganization,
    ) -> None:
        response = await polar.benefits.list()

        assert len(response.items) == len(benefits)

    async def test_list_orders(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        product_one_time: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        subscription = await create_subscription(
            save_fixture, product=product, customer=customer
        )
        orders = [
            await create_order(
                save_fixture,
                product=product_one_time,
                customer=customer,
            ),
            await create_order(
                save_fixture,
                product=product,
                customer=customer,
                subscription=subscription,
            ),
        ]

        response = await polar.orders.list()

        assert len(response.items) == len(orders)

    async def test_list_subscriptions(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        subscriptions = [
            await create_subscription(
                save_fixture, product=product, customer=customer, started_at=utc_now()
            ),
            await create_subscription(
                save_fixture, product=product, customer=customer, started_at=utc_now()
            ),
        ]

        response = await polar.subscriptions.list()

        assert len(response.items) == len(subscriptions)

    async def test_cancel_subscription(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        subscription = await create_active_subscription(
            save_fixture, product=product, customer=customer
        )

        response = await polar.subscriptions.update(
            str(subscription.id),
            cancel_at_period_end=True,
        )

        assert response is not None

    @pytest.mark.auth(
        AuthSubjectFixture(subject="user", scopes={Scope.checkouts_write})
    )
    async def test_create_checkout(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        response = await polar.checkouts.create(
            products=[str(product.id)],
            external_customer_id="EXTERNAL_CUSTOMER_ID",
        )
        assert response is not None

        assert response.product_id == str(product.id)
        assert response.external_customer_id == "EXTERNAL_CUSTOMER_ID"

    @pytest.mark.parametrize("live", [True, False])
    async def test_recurring_checkout_account_isolation(
        self,
        live: bool,
        polar: PolarAsync,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        organization_second: Organization,
        user: User,
        user_organization: UserOrganization,
        mocker: MockerFixture,
        http_mocks: dict[tuple[str, str], Mock],
    ) -> None:
        if live:
            mocker.patch(
                "polar.kit.encryption.get_key_provider", return_value=get_key_provider()
            )
            mocker.patch.object(settings, "ENV", Environment.production)
        else:
            mocker.patch.object(settings, "ASAAS_SANDBOX_AUTO_RENEWALS", True)
        await save_fixture(
            UserOrganization(user=user, organization=organization_second)
        )
        base = PRODUCTION_API_BASE_URL if live else SANDBOX_API_BASE_URL
        status = http_mocks["GET", f"{base}/myAccount/status"] = Mock()
        merchants = []
        for org, amount in ((organization, 2990), (organization_second, 4990)):
            status.return_value = Response(200, json={"id": str(uuid4())})
            key = AsaasAccountKey(
                org.id,
                f"$aact_{'prod' if live else 'hmlg'}_{org.id}",
                asaas_connection.environment,
            )
            await asaas_connection.update(
                session,
                org,
                PaymentProviderUpdate(processor=PaymentProcessor.asaas, api_key=key),
            )
            product = await create_product(
                save_fixture,
                organization=org,
                recurring_interval=SubscriptionRecurringInterval.month,
                prices=[(590, "usd"), (amount, "brl")],
            )
            merchants.append((product, amount, key))

        pinned: list[tuple[Checkout, SecretStr]] = []
        for product, amount, key in merchants:
            products = [str(product.id)]
            checkout = await polar.checkouts.create(products=products, currency="brl")
            assert checkout.organization_id == str(product.organization_id)
            assert (
                PaymentProcessor(checkout.payment_processor) == PaymentProcessor.asaas
            )
            assert checkout.total_amount == amount
            assert checkout.url == settings.generate_frontend_url(
                f"/checkout/{checkout.client_secret}"
            )
            link = await polar.checkout_links.create(products=products)
            path = f"/v1/checkout-links/{link.client_secret}/redirect"
            redirect = await client.get(path, params={"currency": "brl"})
            assert redirect.status_code == 307
            linked = await checkout_service.get_by_client_secret(
                session, redirect.headers["location"].rsplit("/", 1)[1]
            )
            direct = await checkout_service.get_by_client_secret(
                session, checkout.client_secret
            )
            assert linked.id != direct.id
            assert linked.asaas_live is live
            assert direct.asaas_live is live
            assert linked.asaas_connection_id == direct.asaas_connection_id
            assert linked.asaas_auto_renew_required
            assert direct.asaas_auto_renew_required
            assert linked.total_amount == amount
            assert await asaas_connection.get_checkout_key(session, linked) == key
            pinned.append((direct, key))
            usd = await polar.checkouts.create(products=products, currency="usd")
            assert usd.payment_processor == "unconfigured"
            assert usd.total_amount == 590

        (first, first_key), (second, second_key) = pinned
        assert first.asaas_connection_id != second.asaas_connection_id
        await asaas_connection.update(
            session,
            organization,
            PaymentProviderUpdate(processor=PaymentProcessor.stripe),
        )
        with pytest.raises(BadRequest, match="disabled"):
            await asaas_connection.get_checkout_key(session, first)
        assert (
            await asaas_connection.get_checkout_key(session, first, reconcile=True)
            == first_key
        )
        assert await asaas_connection.get_checkout_key(session, second) == second_key
        control = await polar.checkouts.create(
            products=[str(first.product_id)], currency="brl"
        )
        assert control.payment_processor == "unconfigured"
        assert control.total_amount == 2990

    async def test_create_checkout_link(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        response = await polar.checkout_links.create(
            product_id=str(product.id),
        )
        assert response is not None

        assert len(response.products) == 1

    async def test_client_get_checkout(
        self,
        save_fixture: SaveFixture,
        polar: PolarAsync,
        product: Product,
        customer: Customer,
        user_organization: UserOrganization,
    ) -> None:
        checkout = await create_checkout(save_fixture, products=[product])
        response = await polar.checkouts.client_get(checkout.client_secret)
        assert response is not None

        assert response.product_id == str(product.id)
