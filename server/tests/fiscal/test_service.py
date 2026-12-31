from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from httpx2 import AsyncClient
from lxml import etree as xml
from pydantic import ValidationError
from pytest_mock import MockerFixture

from polar.enums import SubscriptionRecurringInterval
from polar.fiscal import billing
from polar.fiscal.dps import NS, build_dps
from polar.fiscal.repository import FiscalRepository
from polar.fiscal.schemas import FiscalAction, FiscalConfiguration, FiscalRecipient
from polar.fiscal.service import fiscal
from polar.kit.utils import utc_now
from polar.models import OrderItem, Organization, UserOrganization
from polar.models.fiscal import FiscalStatus
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from polar.version import V2027_01
from tests.fixtures.database import SaveFixture
from tests.fixtures.fiscal import fiscal_configuration
from tests.fixtures.random_objects import (
    create_checkout,
    create_customer,
    create_order,
    create_product,
    create_subscription,
)


@pytest.fixture
def configuration() -> FiscalConfiguration:
    return fiscal_configuration(uuid4())


class TestRecipient:
    def test_checksum(self) -> None:
        assert (
            FiscalRecipient(name="Empresa Exemplo", tax_id="12.abc.345/01de-35").tax_id
            == "12ABC34501DE35"
        )
        with pytest.raises(ValidationError):
            FiscalRecipient(name="Empresa Exemplo", tax_id="12ABC34501DE34")


@pytest.mark.anyio
class TestIssuance:
    @pytest.mark.parametrize("uncertain", [False, True])
    async def test_missing_rate_on_legacy_dps(
        self,
        uncertain: bool,
        session: AsyncSession,
        organization: Organization,
        save_fixture: SaveFixture,
        mocker: MockerFixture,
    ) -> None:
        organizations = OrganizationRepository.from_session(session)
        await organizations.provision_sandboxes([organization.id])
        sandbox = await organizations.get_sandbox(organization.id)
        assert sandbox
        product = await create_product(
            save_fixture,
            organization=sandbox,
            recurring_interval=None,
            prices=[(1000, "brl")],
        )
        customer = await create_customer(save_fixture, organization=sandbox)
        checkout = await create_checkout(
            save_fixture,
            product=product,
            products=[product],
            currency="brl",
            customer=customer,
        )
        checkout.fiscal_recipient = FiscalRecipient(
            name="Pessoa Teste", tax_id="52998224725"
        ).model_dump()
        actor = uuid4()
        config = fiscal_configuration(product.id)
        row = await fiscal.configure(session, sandbox, actor, config)
        # This order predates the Simples rate field.
        legacy = row.configuration["default_profile"].copy()
        del legacy["simples_rate_bps"]
        row.configuration = {**row.configuration, "default_profile": legacy}
        order = await create_order(
            save_fixture,
            customer=customer,
            checkout=checkout,
            product=product,
            currency="brl",
        )
        await billing.capture(session, order)
        [doc] = await FiscalRepository.from_session(session).affected(order.id, False)
        upload = mocker.patch("polar.integrations.aws.s3.S3Service.upload")
        await fiscal.prepare(session, doc.id)
        if uncertain:
            doc.status = FiscalStatus.reconciling
            await session.flush()
        await fiscal.submit(session, doc.id)
        assert doc.review == "missing_simples_rate"
        upload.assert_not_called()
        if uncertain:
            assert doc.status == FiscalStatus.reconciling
            assert doc.retry_at is None
            return
        assert doc.status == FiscalStatus.rejected
        reserved = doc.dps_id
        assert reserved is not None

        config.products[product.id] = config.default_profile.model_copy(
            update={"simples_rate_bps": 725}
        )
        await fiscal.configure(session, sandbox, actor, config)
        await fiscal.resolve(
            session,
            sandbox.id,
            doc.id,
            FiscalAction(action="retry", reason="Corrigir aliquota do Simples"),
            actor,
        )
        await fiscal.prepare(session, doc.id)
        await fiscal.submit(session, doc.id)
        [issued] = await FiscalRepository.from_session(session).affected(
            order.id, False
        )
        assert issued.status == FiscalStatus.authorized
        assert issued.dps_id == reserved
        root = xml.fromstring(upload.call_args_list[0].args[0])
        assert root.findtext(f".//{{{NS}}}pTotTribSN") == "7.25"

    @pytest.mark.auth
    @pytest.mark.api_version(V2027_01)
    async def test_simples_rate_required_for_activation(
        self,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        client: AsyncClient,
        configuration: FiscalConfiguration,
    ) -> None:
        organizations = OrganizationRepository.from_session(session)
        await organizations.provision_sandboxes([organization.id])
        child = await organizations.get_sandbox(organization.id)
        assert child
        product = await create_product(
            save_fixture,
            organization=child,
            recurring_interval=None,
            prices=[(1000, "brl")],
        )
        path = f"/v1/organizations/{organization.id}/fiscal/"
        headers = {"Polar-Environment": "sandbox"}
        data = configuration.model_dump(mode="json")
        profile = data["default_profile"]
        del profile["simples_rate_bps"]
        data["products"] = {str(product.id): None}
        data["enabled"] = False
        assert (await client.put(path, headers=headers, json=data)).status_code == 200
        data["enabled"] = True
        assert (await client.put(path, headers=headers, json=data)).status_code == 400
        override = profile.copy()
        data["products"][str(product.id)] = override
        profile["simples_rate_bps"] = 615
        assert (await client.put(path, headers=headers, json=data)).status_code == 400
        override["simples_rate_bps"] = 10000
        assert (await client.put(path, headers=headers, json=data)).status_code == 422
        override["simples_rate_bps"] = 725
        saved = await client.put(path, headers=headers, json=data)
        assert saved.status_code == 200
        assert (
            saved.json()["configuration"]["products"][str(product.id)][
                "simples_rate_bps"
            ]
            == 725
        )

    @pytest.mark.auth
    @pytest.mark.api_version(V2027_01)
    async def test_purchase_timeout_replay_and_isolation(
        self,
        session: AsyncSession,
        organization: Organization,
        user_organization: UserOrganization,
        save_fixture: SaveFixture,
        client: AsyncClient,
        configuration: FiscalConfiguration,
        mocker: MockerFixture,
    ) -> None:
        organizations = OrganizationRepository.from_session(session)
        await organizations.provision_sandboxes([organization.id])
        child = await organizations.get_sandbox(organization.id)
        assert child
        product = await create_product(
            save_fixture,
            organization=child,
            recurring_interval=None,
            prices=[(12000, "brl")],
        )
        customer = await create_customer(save_fixture, organization=child)
        checkout = await create_checkout(
            save_fixture,
            products=[product],
            product=product,
            currency="brl",
            customer=customer,
        )
        checkout.fiscal_recipient = FiscalRecipient(
            name="Tomador Exemplo", tax_id="529.982.247-25"
        ).model_dump()
        configuration.products = {product.id: None}
        configuration.simulation = "timeout"
        data = configuration.model_dump(mode="json")
        path = f"/v1/organizations/{organization.id}/fiscal/"
        headers = {"Polar-Environment": "sandbox"}
        assert (await client.put(path, json=data)).status_code == 400
        enabled = await client.put(path, headers=headers, json=data)
        assert enabled.status_code == 200, enabled.text
        order = await create_order(
            save_fixture,
            customer=customer,
            product=product,
            checkout=checkout,
            currency="brl",
            subtotal_amount=12000,
            discount_amount=2000,
        )
        await billing.capture(session, order)
        await billing.capture(session, order)
        listed = await client.get(
            "/v1/fiscal/",
            headers=headers,
            params={"organization_id": str(organization.id)},
        )
        assert listed.status_code == 200, listed.text
        [invoice] = listed.json()["items"]
        assert invoice["amount"] == 10000
        assert invoice["recipient_name"] == "Tomador Exemplo"
        assert "52998224725" not in listed.text
        document_id = UUID(invoice["id"])
        assert (await client.get("/v1/fiscal/")).json()["items"] == []
        await fiscal.prepare(session, document_id)
        await fiscal.submit(session, document_id)
        doc = await FiscalRepository.from_session(session).lock(document_id)
        assert doc is not None
        assert doc.status == FiscalStatus.reconciling, doc.history
        assert doc.dps_id == "DPS3550308212ABC34501DE3500015000000000000098"
        checkout.fiscal_recipient = None
        assert doc.recipient_name == "Tomador Exemplo"
        doc.retry_at = utc_now()
        upload = mocker.patch("polar.integrations.aws.s3.S3Service.upload")
        await fiscal.prepare(session, document_id)
        await fiscal.submit(session, document_id)
        await fiscal.submit(session, document_id)
        authorized = await FiscalRepository.from_session(session).lock(document_id)
        assert authorized is not None
        assert authorized.status == FiscalStatus.authorized
        assert upload.call_count == 2
        assert b"SEM VALOR FISCAL" in upload.call_args_list[0].args[0]
        assert upload.call_args_list[1].args[0].startswith(b"%PDF-")
        assert (await client.get(f"/v1/fiscal/{document_id}/xml")).status_code == 404
        detail = await client.get(f"/v1/fiscal/{document_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["status"] == "authorized"
        assert (await client.get(path, headers=headers)).json()["next_number"] == 99
        await fiscal.resolve(
            session,
            child.id,
            document_id,
            FiscalAction(action="cancel", reason="Servico nao prestado"),
            user_organization.user_id,
        )
        await fiscal.prepare(session, document_id)
        await fiscal.submit(session, document_id)
        canceled = await FiscalRepository.from_session(session).lock(document_id)
        assert canceled is not None
        assert canceled.status == FiscalStatus.canceled
        assert order.status == OrderStatus.paid

    @pytest.mark.parametrize(
        ("interval", "amount", "reason"),
        [
            (
                SubscriptionRecurringInterval.month,
                10000,
                OrderBillingReasonInternal.subscription_cycle,
            ),
            (
                SubscriptionRecurringInterval.year,
                120000,
                OrderBillingReasonInternal.subscription_cycle,
            ),
            (
                SubscriptionRecurringInterval.month,
                10000,
                OrderBillingReasonInternal.subscription_cycle_after_trial,
            ),
        ],
    )
    async def test_renewal_and_late_payment(
        self,
        session: AsyncSession,
        organization: Organization,
        save_fixture: SaveFixture,
        configuration: FiscalConfiguration,
        interval: SubscriptionRecurringInterval,
        amount: int,
        reason: OrderBillingReasonInternal,
    ) -> None:
        organizations = OrganizationRepository.from_session(session)
        await organizations.provision_sandboxes([organization.id])
        child = await organizations.get_sandbox(organization.id)
        assert child
        product = await create_product(
            save_fixture,
            organization=child,
            recurring_interval=interval,
            prices=[(amount, "brl")],
        )
        configuration.products = {product.id: None}
        row = await fiscal.configure(session, child, uuid4(), configuration)
        row.enabled_at = utc_now() - timedelta(days=10)
        customer = await create_customer(save_fixture, organization=child)
        subscription = await create_subscription(
            save_fixture, product=product, customer=customer, currency="brl"
        )
        subscription.fiscal_recipient = {
            "name": "Cliente Teste",
            "tax_id": "52998224725",
        }
        due = utc_now() - timedelta(days=3)
        order = await create_order(
            save_fixture,
            product=product,
            customer=customer,
            subscription=subscription,
            currency="brl",
            status=OrderStatus.pending,
            billing_reason=reason,
            subtotal_amount=amount,
            order_items=[
                OrderItem(
                    label="Renovacao",
                    amount=amount,
                    net_amount=amount,
                    start_timestamp=due,
                )
            ],
        )
        await billing.capture(session, order)
        [due_invoice] = await FiscalRepository.from_session(session).affected(
            order.id, False
        )
        assert due_invoice.snapshot["paid_at"] is None
        order.status = OrderStatus.paid
        await billing.capture(session, order)
        [doc] = await FiscalRepository.from_session(session).affected(order.id, False)
        assert doc.competence == due.astimezone(billing.BRAZIL).date()
        await session.refresh(doc)
        assert doc.snapshot["paid_at"] is not None
        await fiscal.prepare(session, doc.id)
        root = xml.fromstring(build_dps(doc, None))
        assert root.findtext(f".//{{{NS}}}vServ") == f"{amount // 100}.00"
        assert root.findtext(f".//{{{NS}}}CPF") == "52998224725"
