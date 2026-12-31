from uuid import uuid4

import pytest
from httpx2 import AsyncClient

from polar.fiscal.repository import FiscalRepository
from polar.kit.utils import utc_now
from polar.models import Customer, FiscalDocument, Product
from polar.models.fiscal import FiscalStatus
from polar.postgres import AsyncSession
from polar.version import V2027_01
from tests.fixtures.auth import CUSTOMER_AUTH_SUBJECT
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_customer,
    create_order,
    create_subscription,
)


@pytest.mark.anyio
@pytest.mark.api_version(V2027_01)
@pytest.mark.auth(CUSTOMER_AUTH_SUBJECT)
class TestCustomerAccess:
    async def test_documents_and_future_recipient(
        self,
        client: AsyncClient,
        customer: Customer,
        product: Product,
        save_fixture: SaveFixture,
        session: AsyncSession,
    ) -> None:
        other = await create_customer(
            save_fixture,
            organization=customer.organization,
            stripe_customer_id=None,
            email="other@example.org",
        )
        repo = FiscalRepository.from_session(session)
        ids = []
        for buyer in (customer, other):
            sub = await create_subscription(
                save_fixture, product=product, customer=buyer
            )
            order = await create_order(
                save_fixture,
                customer=buyer,
                product=product,
                subscription=sub,
                currency="brl",
            )
            document = await repo.create(
                FiscalDocument(
                    organization_id=buyer.organization_id,
                    customer_id=buyer.id,
                    order_id=order.id,
                    subscription_id=sub.id,
                    obligation=str(uuid4()),
                    competence=utc_now().date(),
                    amount=1000,
                    status=FiscalStatus.authorized,
                    number="11",
                    access_key="1" * 50,
                    history=[{"event": "private reason"}],
                    snapshot={
                        "environment": "production",
                        "recipient": {"name": "Original", "tax_id": "52998224725"},
                    },
                ),
                flush=True,
            )
            ids.append((document.id, sub.id))
        [(own, subscription), (foreign, other_subscription)] = ids
        base = "/v1/customer-portal/fiscal/"
        listed = await client.get(base)
        assert listed.status_code == 200, listed.text
        [invoice] = listed.json()["items"]
        assert invoice["id"] == str(own)
        assert "history" not in invoice
        assert "52998224725" not in listed.text
        for extension in ("xml", "pdf"):
            assert (await client.get(f"{base}{foreign}/{extension}")).status_code == 404
            link = await client.get(f"{base}{own}/{extension}")
            assert link.status_code == 200
            assert f"{own}.{extension}" in link.json()["url"]
            assert "no-store" in link.headers["cache-control"]
        data = {"name": "Future", "tax_id": "12ABC34501DE35"}
        assert (
            await client.put(
                f"{base}subscriptions/{other_subscription}/recipient", json=data
            )
        ).status_code == 404
        assert (
            await client.put(f"{base}subscriptions/{subscription}/recipient", json=data)
        ).status_code == 204
        assert (await client.get(base)).json()["items"][0][
            "recipient_name"
        ] == "Original"
