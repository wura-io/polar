from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from pytest_mock import MockerFixture
from starlette.types import Receive, Scope, Send

from polar.auth.middlewares import AuthSubjectMiddleware
from polar.customer_session.service import customer_session as customer_session_service
from polar.kit.utils import utc_now
from polar.kit.visibility import Visibility
from polar.models import Organization, Platform, Product
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_benefit,
    create_customer,
    create_product,
    set_product_benefits,
)


@pytest.fixture
async def portal_client(
    app: FastAPI, session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    authenticated = AuthSubjectMiddleware(app)

    async def with_session(scope: Scope, receive: Receive, send: Send) -> None:
        scope.setdefault("state", {})["async_session"] = session
        session.expunge_all()
        await authenticated(scope, receive, send)

    async with AsyncClient(
        transport=ASGITransport(app=with_session), base_url="http://test"
    ) as client:
        yield client


@pytest.mark.anyio
class TestGetOrganization:
    async def test_session_binds_portal_catalog(
        self,
        portal_client: AsyncClient,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
    ) -> None:
        repository = OrganizationRepository.from_session(session)
        await repository.provision_sandboxes([organization.id])
        sandbox = await repository.get_sandbox(organization.id)
        assert sandbox is not None
        test_product = await create_product(
            save_fixture, organization=sandbox, recurring_interval=None
        )
        path = f"/v1/customer-portal/organizations/{organization.slug}"
        for owner, visible, hidden in (
            (organization, product, test_product),
            (sandbox, test_product, product),
        ):
            customer = await create_customer(
                save_fixture, organization=owner, stripe_customer_id=None
            )
            token, _ = await customer_session_service.create_customer_session(
                session, customer
            )
            headers = {"Authorization": f"Bearer {token}"}
            response = await portal_client.get(path, headers=headers)
            assert response.status_code == 200, response.text
            assert response.json()["organization"]["id"] == str(organization.id)
            assert str(sandbox.id) not in response.text
            assert str(visible.id) in response.text
            assert str(hidden.id) not in response.text
            environment = "sandbox" if owner is sandbox else "production"
            opposite = "production" if owner is sandbox else "sandbox"
            result = await portal_client.get(
                path, headers={**headers, "Polar-Environment": environment}
            )
            assert result.json() == response.json()
            assert (
                await portal_client.get(
                    path, headers={**headers, "Polar-Environment": opposite}
                )
            ).status_code == 409

    async def test_resolves_only_polar_slugs(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        organization_second.platform = Platform(name="Partner")
        await save_fixture(organization_second)
        path = "/v1/customer-portal/organizations"
        response = await client.get(f"{path}/{organization_second.slug}")
        assert response.status_code == 404

        organization_second.slug = organization.slug
        await save_fixture(organization_second)
        response = await client.get(f"{path}/{organization.slug}")
        assert response.status_code == 200
        assert response.json()["organization"]["id"] == str(organization.id)

    async def test_resolves_a_reserved_old_slug(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        organization.slug_history = [
            {"slug": "old-slug", "changed_at": utc_now().isoformat()}
        ]
        await save_fixture(organization)

        response = await client.get("/v1/customer-portal/organizations/old-slug")

        assert response.status_code == 200
        assert response.json()["organization"]["slug"] == organization.slug

    async def test_ignores_a_released_old_slug(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
    ) -> None:
        now = utc_now().isoformat()
        organization.slug_history = [
            {"slug": "old-slug", "changed_at": now, "released_at": now}
        ]
        await save_fixture(organization)

        response = await client.get("/v1/customer-portal/organizations/old-slug")

        assert response.status_code == 404

    async def test_resolves_the_most_recent_reservation(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        mocker: MockerFixture,
        organization: Organization,
        organization_second: Organization,
    ) -> None:
        capture_message = mocker.patch("sentry_sdk.capture_message")
        now = utc_now()
        organization.slug_history = [
            {"slug": "old-slug", "changed_at": (now - timedelta(days=1)).isoformat()}
        ]
        organization_second.slug_history = [
            {"slug": "old-slug", "changed_at": now.isoformat()}
        ]
        await save_fixture(organization)
        await save_fixture(organization_second)

        response = await client.get("/v1/customer-portal/organizations/old-slug")

        assert response.status_code == 200
        assert response.json()["organization"]["id"] == str(organization_second.id)
        capture_message.assert_called_once()

    async def test_excludes_non_public_benefits(
        self,
        client: AsyncClient,
        save_fixture: SaveFixture,
        organization: Organization,
        product: Product,
    ) -> None:
        public_benefit = await create_benefit(
            save_fixture, organization=organization, description="Public benefit"
        )
        private_benefit = await create_benefit(
            save_fixture, organization=organization, description="Private benefit"
        )
        private_benefit.visibility = Visibility.private
        await save_fixture(private_benefit)
        await set_product_benefits(
            save_fixture,
            product=product,
            benefits=[public_benefit, private_benefit],
        )

        response = await client.get(
            f"/v1/customer-portal/organizations/{organization.slug}"
        )

        assert response.status_code == 200

        json = response.json()
        product_data = next(
            item for item in json["products"] if item["id"] == str(product.id)
        )
        benefit_ids = {benefit["id"] for benefit in product_data["benefits"]}
        assert str(public_benefit.id) in benefit_ids
        assert str(private_benefit.id) not in benefit_ids
