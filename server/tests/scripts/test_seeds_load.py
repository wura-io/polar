from collections.abc import Sequence
from time import monotonic
from typing import Any
from uuid import UUID

import pytest
import typer
from pytest_mock import MockerFixture
from sqlalchemy import delete, func, select
from sqlalchemy import event as sqlalchemy_event
from typer.testing import CliRunner

from polar.config import settings
from polar.event.repository import EventRepository
from polar.kit.db.postgres import AsyncSession
from polar.models import (
    Benefit,
    Checkout,
    CheckoutLink,
    CheckoutLinkProduct,
    Customer,
    CustomerSeat,
    Discount,
    Dispute,
    Event,
    File,
    Member,
    Meter,
    Order,
    Organization,
    Payment,
    Product,
    ProductBenefit,
    ProductPrice,
    SeatStatus,
    Subscription,
    SupportCase,
    Task,
    UserOrganization,
)
from polar.models.subscription import SubscriptionStatus
from polar.redis import Redis
from scripts.seeds_load import (
    EXPECTED_ORGANIZATION_SLUGS,
    SIMPLE_COMPLEMENT_EVENT_PREFIX,
    cli,
    create_seed_data,
    create_simple_complement_seed_data,
    create_simple_seed_data,
    create_single_org_seed,
)


@pytest.mark.parametrize("phase", ["simple", "simple-complement"])
def test_new_org_rejects_explicit_non_all_phase(phase: str) -> None:
    result = CliRunner().invoke(cli, ["--new-org", "extra-org", "--phase", phase])

    assert result.exit_code == 2
    assert result.exception is not None
    error = result.exception.__context__
    assert isinstance(error, typer.BadParameter)
    assert str(error) == "--new-org cannot be combined with --phase"


@pytest.mark.anyio
class TestSeedsLoad:
    @pytest.mark.parametrize("outbox_enabled", [False, True])
    async def test_single_organization_seed_compatibility(
        self,
        session: AsyncSession,
        redis: Redis,
        mocker: MockerFixture,
        outbox_enabled: bool,
    ) -> None:
        mocker.patch.object(settings, "TASKS_OUTBOX_ENABLED", outbox_enabled)

        await create_single_org_seed(session, redis, "extra-org")

        organization = await session.scalar(
            select(Organization).where(Organization.slug == "extra-org")
        )
        assert organization is not None
        review_task = (
            await session.scalars(
                select(Task).where(Task.actor == "organization_review.run_agent")
            )
        ).one_or_none()
        assert review_task is None
        assert (
            await session.scalar(
                select(func.count(Product.id)).where(
                    Product.organization_id == organization.id
                )
            )
            == 5
        )
        customer_count = await session.scalar(
            select(func.count(Customer.id)).where(
                Customer.organization_id == organization.id
            )
        )
        assert customer_count is not None
        assert 5 <= customer_count <= 10
        postgres_event_ids = (
            (
                await session.execute(
                    select(Event.id).where(Event.organization_id == organization.id)
                )
            )
            .scalars()
            .all()
        )
        assert postgres_event_ids

    async def test_simple_seed_query_budget_and_fixtures(
        self,
        session: AsyncSession,
        redis: Redis,
        mocker: MockerFixture,
    ) -> None:
        sql_count = 0

        def count_queries(*args: Any) -> None:
            nonlocal sql_count
            sql_count += 1

        bind = session.sync_session.bind
        assert bind is not None
        sqlalchemy_event.listen(bind, "before_cursor_execute", count_queries)
        started_at = monotonic()
        try:
            created = await create_simple_seed_data(session, redis)
        finally:
            sqlalchemy_event.remove(bind, "before_cursor_execute", count_queries)
        elapsed = monotonic() - started_at + sql_count * 0.075

        assert created is True
        assert sql_count <= 650, sql_count
        assert elapsed <= 60, elapsed

        organizations = (await session.execute(select(Organization))).scalars().all()
        assert {organization.slug for organization in organizations} == (
            EXPECTED_ORGANIZATION_SLUGS
        )
        assert await session.scalar(select(func.count(UserOrganization.user_id))) == 8
        expected_product_count = 30
        assert await session.scalar(select(func.count(Product.id))) == (
            expected_product_count
        )
        assert await session.scalar(select(func.count(ProductPrice.id))) == (
            expected_product_count
        )
        assert await session.scalar(select(func.count(Benefit.id))) == 3
        assert await session.scalar(select(func.count(File.id))) == 1
        assert await session.scalar(select(func.count(Meter.id))) == 1
        assert await session.scalar(select(func.count(Discount.id))) == 7
        assert await session.scalar(select(func.count(CheckoutLink.id))) == 8
        assert (await session.scalar(select(func.count(ProductBenefit.id))) or 0) > 0
        assert (
            await session.scalar(select(func.count(CheckoutLinkProduct.id))) or 0
        ) > 0
        assert (await session.scalar(select(func.count(Customer.id))) or 0) > 0
        assert (await session.scalar(select(func.count(Subscription.id))) or 0) > 0
        assert (await session.scalar(select(func.count(Member.id))) or 0) > 0
        assert await session.scalar(select(func.count(CustomerSeat.id))) == 5
        assert (
            await session.scalar(
                select(func.count(CustomerSeat.id)).where(
                    CustomerSeat.status == SeatStatus.claimed
                )
            )
            == 2
        )
        assert (
            await session.scalar(
                select(func.count(CustomerSeat.id)).where(
                    CustomerSeat.status == SeatStatus.pending
                )
            )
            == 3
        )

        acme = next(
            organization
            for organization in organizations
            if organization.slug == "acme-corp"
        )
        acme_statuses = set(
            (
                await session.execute(
                    select(Subscription.status).where(
                        Subscription.organization_id == acme.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert {SubscriptionStatus.active, SubscriptionStatus.trialing}.issubset(
            acme_statuses
        )

        assert await session.scalar(select(func.count(Event.id))) == 0
        assert await session.scalar(select(func.count(Checkout.id))) == 0
        assert await session.scalar(select(func.count(SupportCase.id))) == 0
        assert await session.scalar(select(func.count(Order.id))) == 0
        assert await session.scalar(select(func.count(Payment.id))) == 0
        assert await session.scalar(select(func.count(Dispute.id))) == 0
        assert (
            await session.scalar(
                select(func.count(Customer.id)).where(
                    Customer.email.like("compass_%@acme-corp.com")
                )
            )
            == 0
        )
        assert await create_simple_seed_data(session, redis) is False

    async def test_simple_complement_seed_requires_simple_seed(
        self, session: AsyncSession, redis: Redis
    ) -> None:
        with pytest.raises(RuntimeError, match="requires the simple seed"):
            await create_simple_complement_seed_data(session, redis)

    async def test_create_seed_data_default_all_compatibility(
        self,
        session: AsyncSession,
        redis: Redis,
        mocker: MockerFixture,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        sql_count = 0
        event_insert_count = 0
        history_insert_batch_count = 0
        original_insert_batch = EventRepository.insert_batch

        async def track_insert_batch(
            repository: EventRepository,
            events: Sequence[dict[str, Any]],
            *,
            render_nulls: bool = False,
        ) -> tuple[Sequence[UUID], int]:
            nonlocal history_insert_batch_count
            if any(
                str(event.get("external_id", "")).startswith(
                    SIMPLE_COMPLEMENT_EVENT_PREFIX
                )
                for event in events
            ):
                history_insert_batch_count += 1
            return await original_insert_batch(
                repository, events, render_nulls=render_nulls
            )

        def count_queries(*args: Any) -> None:
            nonlocal sql_count, event_insert_count
            sql_count += 1
            if args[2].startswith("INSERT INTO events"):
                event_insert_count += 1

        mocker.patch.object(EventRepository, "insert_batch", track_insert_batch)
        bind = session.sync_session.bind
        assert bind is not None
        sqlalchemy_event.listen(bind, "before_cursor_execute", count_queries)
        try:
            await create_seed_data(session, redis)
        finally:
            sqlalchemy_event.remove(bind, "before_cursor_execute", count_queries)

        postgres_event_ids = (
            (
                await session.execute(
                    select(Event.id).where(
                        Event.external_id.startswith(SIMPLE_COMPLEMENT_EVENT_PREFIX)
                    )
                )
            )
            .scalars()
            .all()
        )
        assert postgres_event_ids
        assert history_insert_batch_count <= 7
        assert event_insert_count <= history_insert_batch_count * 2
        assert sql_count <= 1800, sql_count
        output = capsys.readouterr().out
        assert "seed.phase.simple status=pending" in output
        assert "seed.phase.simple status=success" in output
        assert "seed.phase.simple_complement status=pending" in output
        assert "seed.phase.simple_complement status=success" in output
        assert "seed.phase.all status=success" in output

        with pytest.raises(typer.Exit) as exception_info:
            await create_seed_data(session, redis)
        assert exception_info.value.exit_code == 2

        await session.execute(
            delete(Event).where(
                Event.external_id.startswith(SIMPLE_COMPLEMENT_EVENT_PREFIX)
            )
        )
        await session.commit()

        with pytest.raises(typer.Exit) as legacy_exception_info:
            await create_seed_data(session, redis)
        assert legacy_exception_info.value.exit_code == 2
        assert (
            await session.scalar(
                select(func.count(Event.id)).where(
                    Event.external_id.startswith(SIMPLE_COMPLEMENT_EVENT_PREFIX)
                )
            )
            == 0
        )
