import csv
from datetime import UTC, datetime

import pytest
from httpx2 import AsyncClient

from polar.models import Customer, Organization, Product, UserOrganization
from polar.models.dispute import DisputeStatus
from polar.models.payment import PaymentStatus
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_dispute,
    create_order,
    create_payment,
    create_refund,
)


@pytest.mark.anyio
@pytest.mark.auth
class TestNetSales:
    async def test_effective_periods(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        organization_second: Organization,
        user_organization: UserOrganization,
        customer: Customer,
        product: Product,
    ) -> None:
        order = await create_order(
            save_fixture,
            product=product,
            customer=customer,
            subtotal_amount=12000,
            discount_amount=2000,
        )
        payment = await create_payment(
            save_fixture, organization, order=order, amount=10000
        )
        await create_payment(
            save_fixture, organization, order=order, status=PaymentStatus.failed
        )
        payment.confirmed_at = datetime(2026, 1, 31, 23, tzinfo=UTC)
        payment.processor_metadata = {"fee_amount": 300}
        for i, amount in enumerate([1500, 500]):
            refund = await create_refund(
                save_fixture, order, payment, amount=amount, processor_id=f"refund_{i}"
            )
            refund.effective_at = datetime(2026, 2, 1, i, tzinfo=UTC)
        refund.gateway_fee_at = datetime(2026, 2, 2, tzinfo=UTC)
        refund.gateway_fee_amount = 100
        dispute = await create_dispute(
            save_fixture, order, payment, status=DisputeStatus.won, amount=3000
        )
        dispute.lost_at = datetime(2026, 2, 2, tzinfo=UTC)
        dispute.recovered_at = datetime(2026, 3, 1, tzinfo=UTC)
        await session.flush()
        for start, end, sales, result in [
            (1, 2, 10000, 9700),
            (2, 3, -5000, -4900),
            (1, 3, 5000, 4800),
            (3, 4, 3000, 3000),
            (1, 4, 8000, 7800),
        ]:
            params = {
                "organization_id": str(organization.id),
                "start": f"2026-{start:02}-01T00:00:00Z",
                "end": f"2026-{end:02}-01T00:00:00Z",
            }
            response = await client.get("/v1/metrics/net-sales", params=params)
            assert response.status_code == 200, response.text
            (item,) = response.json()["items"]
            assert item["net_sales"] == sales
            assert item["after_fees"] == result
        export = await client.get("/v1/metrics/net-sales/export", params=params)
        assert export.status_code == 200
        (row,) = csv.DictReader(export.text.splitlines())
        assert row["net_sales"] == "8000"
        assert row["discounts"] == "2000"
        assert row["sales_count"] == row["sales_with_fee"] == "1"
        assert row["fee_refunds"] == "100"
        assert row["net_gateway_fees"] == "200"
        assert row["after_fees"] == "7800"
        activity = await client.get("/v1/metrics/net-sales/activity", params=params)
        assert activity.status_code == 200
        entries = list(csv.DictReader(activity.text.splitlines()))
        assert {entry["order_id"] for entry in entries} == {str(order.id)}
        assert {entry["payment_id"] for entry in entries} == {str(payment.id)}
        assert sum(int(entry["principal"]) for entry in entries) == 8000
        assert sum(int(entry["fee"]) for entry in entries) == 200
        assert [
            entry["operation_id"] for entry in entries if entry["kind"] == "reversal"
        ] == [str(dispute.id)]
        refund.gateway_fee_at = None
        await save_fixture(refund)
        params["start"] = "2026-03-01T00:00:00Z"
        response = await client.get("/v1/metrics/net-sales", params=params)
        (march,) = response.json()["items"]
        assert march["confirmed_sales"] == 0
        assert march["refunds"] == 0
        assert march["chargeback_losses"] == 0
        assert march["net_sales"] == 3000
        assert march["after_fees"] is None
        params["organization_id"] = str(organization_second.id)
        assert (
            await client.get("/v1/metrics/net-sales", params=params)
        ).status_code == 403
        assert (
            await client.get("/v1/metrics/net-sales/export", params=params)
        ).status_code == 403
        assert (
            await client.get("/v1/metrics/net-sales/activity", params=params)
        ).status_code == 403

    async def test_partial_fee_evidence_by_currency(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        customer: Customer,
        product: Product,
    ) -> None:
        for currency, amount, fee in [
            ("brl", 7000, 200),
            ("brl", 3000, None),
            ("usd", 2000, 0),
        ]:
            order = await create_order(
                save_fixture,
                product=product,
                customer=customer,
                subtotal_amount=amount,
                currency=currency,
            )
            payment = await create_payment(
                save_fixture,
                organization,
                order=order,
                amount=amount,
                currency=currency,
            )
            payment.confirmed_at = datetime(2026, 2, 1, tzinfo=UTC)
            if fee is not None:
                payment.processor_metadata = {"fee_amount": fee}
        await session.flush()
        response = await client.get(
            "/v1/metrics/net-sales",
            params={
                "organization_id": str(organization.id),
                "start": "2026-02-01T00:00:00Z",
                "end": "2026-03-01T00:00:00Z",
            },
        )
        assert response.status_code == 200
        brl, usd = response.json()["items"]
        assert (brl["currency"], brl["net_sales"]) == ("brl", 10000)
        assert (brl["sales_with_fee"], brl["sales_count"]) == (1, 2)
        assert brl["known_gateway_fees"] == 200
        assert brl["after_fees"] is None
        assert (usd["currency"], usd["net_sales"], usd["after_fees"]) == (
            "usd",
            2000,
            2000,
        )

    @pytest.mark.parametrize(
        ("confirmed", "fee", "net", "after"),
        [(False, None, None, None), (True, None, 0, None), (True, 300, 0, -300)],
    )
    async def test_linked_loss_and_incomplete_evidence(
        self,
        client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user_organization: UserOrganization,
        customer: Customer,
        product: Product,
        confirmed: bool,
        fee: int | None,
        net: int | None,
        after: int | None,
    ) -> None:
        order = await create_order(
            save_fixture, product=product, customer=customer, subtotal_amount=10000
        )
        payment = await create_payment(
            save_fixture, organization, order=order, amount=10000
        )
        dispute = await create_dispute(
            save_fixture, order, payment, status=DisputeStatus.lost, amount=10000
        )
        refund = await create_refund(
            save_fixture, order, payment, amount=10000, dispute=dispute
        )
        refund.effective_at = dispute.lost_at = datetime(2026, 2, 1, tzinfo=UTC)
        params = {
            "organization_id": str(organization.id),
            "start": "2026-01-01T00:00:00Z",
            "end": "2026-04-01T00:00:00Z",
        }
        if confirmed:
            payment.confirmed_at = datetime(2026, 1, 1, tzinfo=UTC)
        if fee:
            payment.processor_metadata = {"fee_amount": fee}
        await session.flush()
        response = await client.get("/v1/metrics/net-sales", params=params)
        assert response.status_code == 200, response.text
        (item,) = response.json()["items"]
        assert item["net_sales"] == net, item
        assert item["after_fees"] == after
        assert item["chargeback_losses"] == 0
