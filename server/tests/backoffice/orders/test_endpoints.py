import uuid
from collections.abc import AsyncGenerator

import httpx2
import pytest
from pytest_mock import MockerFixture

from polar.backoffice.app import app as backoffice_app
from polar.backoffice.dependencies import get_admin
from polar.enums import PaymentProcessor
from polar.kit.address import Address, CountryAlpha2
from polar.models import Customer, Order, Organization, Product
from polar.models.backoffice_user_session import BackofficeUserSession
from polar.models.dispute import DisputeStatus
from polar.models.payment import PaymentStatus
from polar.payment.repository import PaymentRepository
from polar.postgres import AsyncSession, get_db_read_session, get_db_session
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_dispute,
    create_dispute_case,
    create_order_and_payment,
    create_payment,
    create_refund,
)


@pytest.fixture
async def backoffice_client(
    session: AsyncSession, backoffice_user_session: BackofficeUserSession
) -> AsyncGenerator[httpx2.AsyncClient]:
    overrides = {
        get_db_session: lambda: session,
        get_db_read_session: lambda: session,
        get_admin: lambda: backoffice_user_session,
    }
    backoffice_app.dependency_overrides.update(overrides)
    try:
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=backoffice_app), base_url="http://test"
        ) as client:
            yield client
    finally:
        for dependency in overrides:
            backoffice_app.dependency_overrides.pop(dependency, None)


@pytest.fixture
async def order(
    save_fixture: SaveFixture, customer: Customer, product: Product
) -> Order:
    order, _ = await create_order_and_payment(
        save_fixture,
        product=product,
        customer=customer,
        subtotal_amount=10000,
    )
    return order


@pytest.mark.anyio
class TestRefund:
    @pytest.mark.parametrize(
        "processor", [PaymentProcessor.asaas, PaymentProcessor.abacatepay]
    )
    async def test_direct_full_refunds_only(
        self,
        processor: PaymentProcessor,
        backoffice_client: httpx2.AsyncClient,
        order: Order,
        session: AsyncSession,
    ) -> None:
        payment = await PaymentRepository.from_session(session).get_succeeded_by_order(
            order.id
        )
        assert payment is not None
        payment.processor = processor
        await session.flush()
        response = await backoffice_client.get(f"/orders/{order.id}/refund")
        assert response.status_code == 200
        assert "Only full refunds" in response.text
        assert "readonly" in response.text
        assert "customer_request" in response.text
        assert "tax_refund" not in response.text
        assert "vat_reverse_charge_correction" not in response.text


@pytest.mark.anyio
class TestGet:
    async def test_shows_disputes_and_why_a_payment_failed(
        self,
        save_fixture: SaveFixture,
        backoffice_client: httpx2.AsyncClient,
        order: Order,
    ) -> None:
        payment = await create_payment(save_fixture, order.organization, order=order)
        await create_payment(
            save_fixture,
            order.organization,
            order=order,
            status=PaymentStatus.failed,
            decline_message="Your card has insufficient funds.",
            risk_level="elevated",
            risk_score=70,
        )
        await create_dispute(save_fixture, order, payment)

        response = await backoffice_client.get(f"/orders/{order.id}")

        assert response.status_code == 200
        assert "Disputed" in response.text
        assert "Needs response" in response.text
        assert "Your card has insufficient funds." in response.text
        assert "Elevated · 70" in response.text

    async def test_prevented_dispute_is_listed_without_disputed_badge(
        self,
        save_fixture: SaveFixture,
        backoffice_client: httpx2.AsyncClient,
        order: Order,
    ) -> None:
        payment = await create_payment(save_fixture, order.organization, order=order)
        await create_dispute(
            save_fixture, order, payment, status=DisputeStatus.prevented
        )

        response = await backoffice_client.get(f"/orders/{order.id}")

        assert response.status_code == 200
        assert "Disputes" in response.text
        assert "Disputed" not in response.text

    async def test_dispute_waiting_on_the_merchant_says_so(
        self,
        save_fixture: SaveFixture,
        backoffice_client: httpx2.AsyncClient,
        organization: Organization,
        customer: Customer,
        product: Product,
    ) -> None:
        case = await create_dispute_case(save_fixture, organization, customer, product)

        response = await backoffice_client.get(f"/orders/{case.dispute.order_id}")

        assert response.status_code == 200
        assert "Waiting on merchant" in response.text
        assert "Needs response" not in response.text


@pytest.mark.anyio
class TestCreditNote:
    async def test_credit_note_actions(
        self,
        backoffice_client: httpx2.AsyncClient,
        order: Order,
        save_fixture: SaveFixture,
        mocker: MockerFixture,
    ) -> None:
        order.billing_name = "Original customer"
        order.billing_address = Address(country=CountryAlpha2("FR"))
        await save_fixture(order)
        payment = await create_payment(save_fixture, order.organization, order=order)
        refund = await create_refund(save_fixture, order, payment)
        mocker.patch(
            "polar.credit_note.service.render_credit_note_pdf", return_value=b"pdf"
        )
        mocker.patch("polar.credit_note.service.S3Service.upload")
        mocker.patch(
            "polar.credit_note.service.S3Service.generate_presigned_download_url",
            return_value=("https://example.com/credit-note.pdf", None),
        )
        path = f"/orders/{order.id}/refunds/{refund.id}/credit-note"
        response = await backoffice_client.get(f"/orders/{order.id}")
        assert response.status_code == 200
        assert "Refunds" in response.text
        assert "Generate credit note" in response.text
        assert "Download credit note" not in response.text
        response = await backoffice_client.post(path)
        assert response.status_code == 303
        response = await backoffice_client.get(f"/orders/{order.id}")
        assert "Download credit note" in response.text
        assert "Generate credit note" not in response.text
        response = await backoffice_client.get(f"{path}/download")
        assert response.status_code == 303
        assert response.headers["location"] == "https://example.com/credit-note.pdf"
        response = await backoffice_client.post(
            f"/orders/{uuid.uuid4()}/refunds/{refund.id}/credit-note"
        )
        assert response.status_code == 404
