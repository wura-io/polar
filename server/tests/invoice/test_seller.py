import pytest

from polar.invoice.generator import Invoice
from polar.kit.address import Address, CountryAlpha2
from polar.models import Customer, Product
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import create_order


@pytest.mark.anyio
class TestSeller:
    async def test_merchant_identified(
        self, save_fixture: SaveFixture, product: Product, customer: Customer
    ) -> None:
        order = await create_order(
            save_fixture,
            customer=customer,
            product=product,
            billing_address=Address(country=CountryAlpha2("US")),
            billing_name="Buyer",
            invoice_number="ORDER-1",
        )
        document = Invoice.from_order(order)
        assert document.seller_name == order.organization.display_name
        assert document.seller_address is None
        assert document.statement_descriptor is None
        assert "Not a tax invoice" in (document.seller_additional_info or "")
