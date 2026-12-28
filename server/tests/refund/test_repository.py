import pytest

from polar.enums import PaymentProcessor
from polar.models import Customer, Product
from polar.models.refund import RefundStatus
from polar.postgres import AsyncSession
from polar.refund.repository import RefundRepository
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_order_and_payment, create_refund


@pytest.mark.anyio
class TestClaimAsaasRequest:
    async def test_only_first_delivery_can_submit(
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
            subtotal_amount=1000,
        )
        payment.processor = PaymentProcessor.asaas
        refund = await create_refund(
            save_fixture,
            order,
            payment,
            processor=PaymentProcessor.asaas,
            status=RefundStatus.pending,
            processor_reason="requested",
        )
        repository = RefundRepository.from_session(session)
        assert await repository.claim_request(refund.id, PaymentProcessor.asaas)
        await session.flush()
        assert not await repository.claim_request(refund.id, PaymentProcessor.asaas)
