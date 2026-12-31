import json
import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
import time_machine
from lxml import etree as xml
from pydantic import ValidationError
from pytest_mock import MockerFixture

from polar.enums import SubscriptionRecurringInterval
from polar.fiscal import billing
from polar.fiscal.dps import NS
from polar.fiscal.repository import FiscalRepository
from polar.fiscal.schemas import FiscalAction, FiscalRecipient
from polar.fiscal.sefin import Rejection, simulate
from polar.fiscal.service import fiscal
from polar.models import Organization
from polar.models.order import OrderBillingReasonInternal
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.fiscal import fiscal_configuration
from tests.fixtures.random_objects import (
    create_checkout,
    create_customer,
    create_order,
    create_product,
    create_subscription,
)

pytestmark = pytest.mark.skipif(
    not os.getenv("NFSE_REFERENCE_DIR"),
    reason="Requires independent Corvo fake-provider exports",
)


def fiscal_fields(data: bytes) -> dict[str, str | Decimal]:
    root = xml.fromstring(data, xml.XMLParser(no_network=True, resolve_entities=False))
    [info] = root.findall(f".//{{{NS}}}infDPS")
    fields: dict[str, str | Decimal] = {}
    for name in (
        "tpAmb",
        "cLocEmi",
        "dCompet",
        "opSimpNac",
        "regApTribSN",
        "regEspTrib",
        "cTribNac",
        "cLocPrestacao",
        "tribISSQN",
        "tpRetISSQN",
        "xDescServ",
    ):
        value = info.findtext(f".//{{{NS}}}{name}")
        assert value, f"Missing DPS field: {name}"
        fields[name] = value
    assert info.findtext(f"{{{NS}}}prest/{{{NS}}}CNPJ") == "12ABC34501DE35"
    assert info.findtext(f"{{{NS}}}toma/{{{NS}}}CPF") == "52998224725"
    assert info.find(f".//{{{NS}}}indTotTrib") is None
    fields["pTotTribSN"] = Decimal(info.findtext(f".//{{{NS}}}pTotTribSN") or "")
    fields["gross"] = Decimal(info.findtext(f".//{{{NS}}}vServ") or "")
    if (discount := info.findtext(f".//{{{NS}}}vDescIncond")) is not None:
        fields["discount"] = Decimal(discount)
    return fields


@pytest.mark.anyio
@time_machine.travel("2026-12-10T12:00:00-03:00", tick=False)
@pytest.mark.parametrize(
    ("case", "subtotal", "discount"),
    [("discount", 12000, 2000), ("annual", 120000, 0), ("original", 12000, 2000)],
)
async def test_reference(
    case: str,
    subtotal: int,
    discount: int,
    session: AsyncSession,
    organization: Organization,
    save_fixture: SaveFixture,
    mocker: MockerFixture,
) -> None:
    directory = Path(os.environ["NFSE_REFERENCE_DIR"])
    evidence = json.loads((directory / f"{case}.json").read_text())
    assert evidence["revision"] == "ee64e253070406a84ca27110af2dfb6433f7d8e5"
    organizations = OrganizationRepository.from_session(session)
    await organizations.provision_sandboxes([organization.id])
    sandbox = await organizations.get_sandbox(organization.id)
    assert sandbox
    annual = case == "annual"
    product = await create_product(
        save_fixture,
        organization=sandbox,
        recurring_interval=SubscriptionRecurringInterval.year if annual else None,
        prices=[(subtotal, "brl")],
    )
    actor = uuid4()
    await fiscal.configure(session, sandbox, actor, fiscal_configuration(product.id))
    customer = await create_customer(save_fixture, organization=sandbox)
    checkout = await create_checkout(
        save_fixture,
        product=product,
        products=[product],
        customer=customer,
        currency="brl",
    )
    checkout.fiscal_recipient = FiscalRecipient(
        name="Pessoa Teste", tax_id="52998224725"
    ).model_dump()
    subscription = None
    reason = OrderBillingReasonInternal.purchase
    if annual:
        subscription = await create_subscription(
            save_fixture, product=product, customer=customer, currency="brl"
        )
        reason = OrderBillingReasonInternal.subscription_create
    order = await create_order(
        save_fixture,
        customer=customer,
        product=product,
        checkout=checkout,
        subscription=subscription,
        billing_reason=reason,
        currency="brl",
        subtotal_amount=subtotal,
        discount_amount=discount,
    )
    repo = FiscalRepository.from_session(session)
    upload = mocker.patch("polar.integrations.aws.s3.S3Service.upload")
    await billing.capture(session, order)
    await billing.capture(session, order)
    documents = await repo.affected(order.id, False)
    assert len(documents) == evidence["invoices_after_replay"] == 1
    [doc] = documents
    statuses: list[str] = [doc.status]
    await fiscal.prepare(session, doc.id)
    statuses.append(doc.status)
    await fiscal.submit(session, doc.id)
    statuses.append(doc.status)
    await fiscal.submit(session, doc.id)
    assert upload.call_count == 2
    assert doc.amount == subtotal - discount
    assert fiscal_fields(upload.call_args_list[0].args[0]) == fiscal_fields(
        (directory / f"{case}.xml").read_bytes()
    )
    with pytest.raises(Rejection, match="simulation_rejected"):
        simulate(doc, "reject")
    if case == "original":
        replacement = await fiscal.resolve(
            session,
            sandbox.id,
            doc.id,
            FiscalAction(
                action="replace",
                recipient=FiscalRecipient(
                    name="Pessoa Teste Corrigida", tax_id="52998224725"
                ),
                reason="Correcao de dados do servico",
            ),
            actor,
        )
        assert doc.status == "authorized"
        await fiscal.prepare(session, replacement.id)
        await fiscal.submit(session, replacement.id)
        assert replacement.replaces_id == doc.id
        assert evidence["linked"] is True
        assert evidence["events"] == ["queued", "processing", "authorized", "cancelled"]
        assert evidence["replacement"] == ["queued", "processing", "authorized"]
        assert doc.status == "replaced"
        assert replacement.status == "authorized"
        # The two APIs allow different corrections; compare the invariant fields only.
        corrected = fiscal_fields(upload.call_args_list[2].args[0])
        reference = fiscal_fields((directory / "replacement.xml").read_bytes())
        del corrected["xDescServ"], reference["xDescServ"]
        assert corrected == reference
        return
    await fiscal.resolve(
        session,
        sandbox.id,
        doc.id,
        FiscalAction(action="cancel", reason="Servico de teste nao prestado"),
        actor,
    )
    await fiscal.prepare(session, doc.id)
    await fiscal.submit(session, doc.id)
    statuses.append(doc.status)
    # Corvo has an intermediate cancellation state; Polar retains authorization until confirmed.
    names = {"queued": "pending", "cancelled": "canceled"}
    assert (
        statuses
        == [
            names.get(event, event)
            for event in evidence["events"]
            if event != "cancelling"
        ]
        == ["pending", "processing", "authorized", "canceled"]
    )


def test_provider_rejection() -> None:
    path = Path(os.environ["NFSE_REFERENCE_DIR"]) / "rejection.json"
    if not path.exists():
        pytest.skip("No asynchronous provider rejection observed in the reference run")
    assert json.loads(path.read_text())["events"][-1] == "rejected"


def test_invalid_recipient() -> None:
    evidence = json.loads(
        (Path(os.environ["NFSE_REFERENCE_DIR"]) / "invalid.json").read_text()
    )
    assert evidence["status"] == 422
    assert {"field": "customer.taxId", "code": "ERROR_INVALID_TAX_ID"} in evidence[
        "details"
    ]
    with pytest.raises(ValidationError) as exc:
        FiscalRecipient(name="Pessoa Teste", tax_id="52998224726")
    assert exc.value.errors()[0]["loc"] == ("tax_id",)
