import asyncio
import json
from uuid import uuid4

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncEngine

from polar.exceptions import BadRequest
from polar.fiscal import billing
from polar.fiscal.repository import FiscalRepository, SettingsRepository
from polar.fiscal.schemas import FiscalAction, FiscalRecipient
from polar.fiscal.service import fiscal as fiscal_service
from polar.fiscal.tasks import event, review
from polar.kit.db.postgres import create_async_sessionmaker
from polar.kit.utils import utc_now
from polar.models import Organization
from polar.models.fiscal import FiscalStatus
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture, save_fixture_factory
from tests.fixtures.fiscal import fiscal_configuration
from tests.fixtures.random_objects import (
    create_checkout,
    create_customer,
    create_order,
    create_organization,
    create_product,
)


@pytest.mark.anyio
class TestWorkers:
    async def test_concurrent_delivery(
        self, isolated_database_engine: AsyncEngine, mocker: MockerFixture
    ) -> None:
        sessions = create_async_sessionmaker(isolated_database_engine)
        async with sessions.begin() as session:
            save = save_fixture_factory(session)
            org = await create_organization(save)
            organizations = OrganizationRepository.from_session(session)
            await organizations.provision_sandboxes([org.id])
            sandbox = await organizations.get_sandbox(org.id)
            assert sandbox
            product = await create_product(
                save,
                organization=sandbox,
                recurring_interval=None,
                prices=[(1000, "brl")],
            )
            customer = await create_customer(save, organization=sandbox)
            checkout = await create_checkout(
                save,
                products=[product],
                product=product,
                currency="brl",
                customer=customer,
            )
            checkout.fiscal_recipient = {
                "name": "Pessoa Teste",
                "tax_id": "52998224725",
            }
            await fiscal_service.configure(
                session, sandbox, uuid4(), fiscal_configuration(product.id)
            )
            order = await create_order(
                save,
                customer=customer,
                checkout=checkout,
                product=product,
                currency="brl",
            )

        async def capture() -> None:
            async with sessions.begin() as session:
                await billing.capture(session, order)

        await asyncio.gather(capture(), capture())
        async with sessions.begin() as session:
            [document] = await FiscalRepository.from_session(session).affected(
                order.id, False
            )

        async def run_worker() -> None:
            async with sessions.begin() as session:
                await fiscal_service.prepare(session, document.id)
            async with sessions.begin() as session:
                await fiscal_service.submit(session, document.id)

        upload = mocker.patch("polar.integrations.aws.s3.S3Service.upload")
        await asyncio.gather(run_worker(), run_worker())
        async with sessions.begin() as session:
            [issued] = await FiscalRepository.from_session(session).affected(
                order.id, False
            )
            settings = await SettingsRepository.from_session(session).get(sandbox.id)
            assert settings
            assert settings.next_number == 99
            assert issued.status == FiscalStatus.authorized
            assert upload.call_count == 2
            assert len(issued.snapshot["xml_sha256"]) == 64

    async def test_rejection_retry_refund_and_replacement(
        self,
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
        order = await create_order(
            save_fixture, customer=customer, product=product, currency="brl"
        )
        repo = FiscalRepository.from_session(session)
        await billing.capture(session, order)
        assert not await repo.affected(order.id, False)
        actor = uuid4()
        config = fiscal_configuration(product.id)
        config.simulation = "reject"
        await fiscal_service.configure(session, sandbox, actor, config)
        await billing.capture(session, order)
        assert not await repo.affected(order.id, False)
        sale = await create_order(
            save_fixture, customer=customer, product=product, currency="brl"
        )
        await billing.capture(session, sale)
        [doc] = await repo.affected(sale.id, False)
        await fiscal_service.prepare(session, doc.id)
        assert doc.review == "missing_recipient"
        assert doc.dps_id is None
        recipient = FiscalRecipient(name="Teste Inicial", tax_id="52998224725")
        await fiscal_service.resolve(
            session,
            sandbox.id,
            doc.id,
            FiscalAction(
                action="retry", recipient=recipient, reason="Identificar tomador"
            ),
            actor,
        )
        await fiscal_service.prepare(session, doc.id)
        await fiscal_service.submit(session, doc.id)
        assert doc.status == FiscalStatus.rejected
        assert doc.review == "simulation_rejected"
        reserved = doc.dps_id
        config.simulation = "unavailable"
        await fiscal_service.configure(session, sandbox, actor, config)
        await fiscal_service.resolve(
            session,
            sandbox.id,
            doc.id,
            FiscalAction(action="retry", reason="Reenviar a mesma DPS"),
            actor,
        )
        await fiscal_service.prepare(session, doc.id)
        await fiscal_service.submit(session, doc.id)
        pending = await repo.lock(doc.id)
        assert pending
        assert pending.status == FiscalStatus.reconciling
        assert pending.dps_id == reserved
        config.simulation = "authorize"
        await fiscal_service.configure(session, sandbox, actor, config)
        pending.retry_at = utc_now()
        mocker.patch("polar.integrations.aws.s3.S3Service.upload")
        await fiscal_service.prepare(session, doc.id)
        await fiscal_service.submit(session, doc.id)
        await asyncio.ensure_future(review(sale.id, "refund"))
        original = await repo.lock(doc.id)
        assert original
        assert original.status == FiscalStatus.authorized
        assert original.review == "refund"
        assert original.dps_id == reserved
        different = FiscalRecipient(name="Outra Empresa", tax_id="12ABC34501DE35")
        with pytest.raises(BadRequest, match="E0063"):
            await fiscal_service.resolve(
                session,
                sandbox.id,
                doc.id,
                FiscalAction(
                    action="replace", recipient=different, reason="Trocar o tomador"
                ),
                actor,
            )
        assert original.review == "refund"
        assert await repo.affected(sale.id, False) == [original]
        corrected = FiscalRecipient(name="Teste Corrigido", tax_id="529.982.247-25")
        replacement = await fiscal_service.resolve(
            session,
            sandbox.id,
            doc.id,
            FiscalAction(
                action="replace", recipient=corrected, reason="Corrigir o tomador"
            ),
            actor,
        )
        with pytest.raises(BadRequest, match="E0063"):
            await fiscal_service.resolve(
                session,
                sandbox.id,
                replacement.id,
                FiscalAction(
                    action="retry", recipient=different, reason="Trocar o tomador"
                ),
                actor,
            )
        await fiscal_service.prepare(session, replacement.id)
        await fiscal_service.submit(session, replacement.id)
        assert replacement.status == FiscalStatus.authorized
        assert replacement.order_id == original.order_id
        assert replacement.replaces_id == original.id
        assert replacement.competence == original.competence
        assert replacement.snapshot["subtotal"] == original.snapshot["subtotal"]
        assert replacement.snapshot["recipient"]["tax_id"] == recipient.tax_id
        assert original.recipient_name == recipient.name
        assert replacement.recipient_name == corrected.name
        assert replacement.dps_id != reserved
        publish = mocker.patch("polar.webhook.service.publish_webhook_event")
        await event(replacement.id, "authorized", FiscalStatus.authorized)
        assert [
            json.loads(call.kwargs["payload"])["type"]
            for call in publish.call_args_list
        ] == [
            "fiscal.authorized",
            "fiscal.updated",
        ]
        payload = json.loads(publish.call_args.kwargs["payload"])
        assert payload["environment"] == "sandbox"
        assert str(payload["organization_id"]) == str(organization.id)
        assert corrected.tax_id not in str(payload)
