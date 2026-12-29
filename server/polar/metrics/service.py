import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

import logfire
from sqlalchemy import ColumnElement, FromClause, select, text
from sqlalchemy.ext.asyncio import AsyncMappingResult

from polar.auth.models import AuthSubject
from polar.auth.permission import OrganizationPermission
from polar.authz.service import (
    assert_organization_permission,
    assert_resource_permission,
    get_accessible_org_ids,
)
from polar.authz.types import AccessibleOrganizationID
from polar.config import settings
from polar.customer.repository import CustomerRepository
from polar.integrations.asaas.service import asaas_connection
from polar.kit.time_queries import TimeInterval, get_timestamp_series_cte
from polar.models import (
    MetricDashboard,
    Organization,
    Platform,
    Product,
    User,
)
from polar.models.product import ProductBillingType
from polar.organization.resolver import get_payload_organization
from polar.postgres import AsyncReadSession, AsyncSession
from polar.product.repository import ProductRepository
from polar.redis import Redis

from .cache import build_cache_key, get_cached_metrics, set_cached_metrics
from .metrics import (
    METRICS,
    METRICS_ACTIVITY,
    METRICS_POST_COMPUTE,
    METRICS_POSTGRES,
    ActivityQuery,
    MetricType,
    SQLMetric,
)
from .queries import (
    QUERY_TO_FUNCTION,
    QueryCallable,
)
from .repository import MetricDashboardRepository
from .schemas import (
    MetricDashboardCreate,
    MetricDashboardUpdate,
    MetricsPeriod,
    MetricsResponse,
    NetSales,
    NetSalesParams,
    NetSalesReport,
)


def _expand_metrics_with_dependencies(
    metrics: Sequence[str] | None,
) -> tuple[set[str], set[str], set[str]]:
    """
    Expand metrics to include all dependencies.

    Returns a tuple of:
    - pg_slugs: Set of PG-only metric slugs needed
    - activity_slugs: Set of Activity metric slugs needed
    - meta_slugs: Set of MetaMetric slugs needed
    """
    pg_by_slug = {m.slug: m for m in METRICS_POSTGRES}
    activity_by_slug = {m.slug: m for m in METRICS_ACTIVITY}
    meta_by_slug = {m.slug: m for m in METRICS_POST_COMPUTE}

    if metrics is None:
        return set(pg_by_slug), set(activity_by_slug), set(meta_by_slug)

    pg_slugs: set[str] = set()
    activity_slugs: set[str] = set()
    meta_slugs: set[str] = set()

    def resolve(slug: str, visited: set[str]) -> None:
        if slug in visited:
            return
        visited.add(slug)

        if slug in pg_by_slug:
            pg_slugs.add(slug)
        elif slug in activity_by_slug:
            activity_slugs.add(slug)
            if slug in ("average_order_value", "net_average_order_value"):
                activity_slugs.update(
                    {"orders", "net_revenue" if slug.startswith("net_") else "revenue"}
                )
            if slug == "cost_per_user":
                activity_slugs.update({"active_user_by_event", "costs"})
        elif slug in meta_by_slug:
            meta_slugs.add(slug)
            for dep in getattr(meta_by_slug[slug], "dependencies", []):
                resolve(dep, visited)

    for metric_slug in metrics:
        resolve(metric_slug, set())

    return pg_slugs, activity_slugs, meta_slugs


class _ActivityFilters(NamedTuple):
    org_ids: list[AccessibleOrganizationID]
    product_id: Sequence[uuid.UUID] | None
    customer_ids: list[uuid.UUID] | None
    external_customer_id: list[str] | None


class MetricsService:
    async def net_sales_activity(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        filters: NetSalesParams,
    ) -> AsyncMappingResult:
        filters = filters.model_copy(
            update={
                "organization_id": auth_subject.operational_id(filters.organization_id)
            }
        )
        await assert_organization_permission(
            session,
            auth_subject,
            filters.organization_id,
            OrganizationPermission.sales_read,
        )
        return await MetricDashboardRepository.from_session(
            session
        ).stream_net_sales_activity(
            filters,
            await asaas_connection.environment_for(session, filters.organization_id),
        )

    async def net_sales(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        filters: NetSalesParams,
    ) -> NetSalesReport:
        filters = filters.model_copy(
            update={
                "organization_id": auth_subject.operational_id(filters.organization_id)
            }
        )
        await assert_organization_permission(
            session,
            auth_subject,
            filters.organization_id,
            OrganizationPermission.sales_read,
        )
        rows = await MetricDashboardRepository.from_session(session).net_sales(
            filters,
            await asaas_connection.environment_for(session, filters.organization_id),
        )
        return NetSalesReport(
            start=filters.start,
            end=filters.end,
            items=[NetSales.model_validate(row) for row in rows],
        )

    # Dashboard CRUD

    async def list_dashboards(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
    ) -> Sequence[MetricDashboard]:
        repository = MetricDashboardRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.analytics_read
        )
        statement = repository.get_statement_by_org_ids(org_ids)
        if organization_id is not None:
            statement = statement.where(
                MetricDashboard.organization_id.in_(
                    auth_subject.operational_ids(organization_id)
                )
            )
        return await repository.get_all(statement)

    async def get_dashboard(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        id: uuid.UUID,
    ) -> MetricDashboard | None:
        repository = MetricDashboardRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.analytics_read
        )
        statement = repository.get_statement_by_org_ids(org_ids).where(
            MetricDashboard.id == id
        )
        return await repository.get_one_or_none(statement)

    async def create_dashboard(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        create_schema: MetricDashboardCreate,
    ) -> MetricDashboard:
        organization = await get_payload_organization(
            session, auth_subject, create_schema
        )
        await assert_organization_permission(
            session,
            auth_subject,
            organization.id,
            OrganizationPermission.analytics_manage,
        )

        repository = MetricDashboardRepository.from_session(session)
        dashboard = MetricDashboard(
            name=create_schema.name,
            metrics=create_schema.metrics,
            organization_id=organization.id,
        )
        return await repository.create(dashboard, flush=True)

    async def update_dashboard(
        self,
        session: AsyncSession,
        dashboard: MetricDashboard,
        update_schema: MetricDashboardUpdate,
        auth_subject: AuthSubject[Platform | User | Organization],
    ) -> MetricDashboard:
        await assert_resource_permission(
            session, auth_subject, dashboard, OrganizationPermission.analytics_manage
        )
        repository = MetricDashboardRepository.from_session(session)
        update_dict = update_schema.model_dump(exclude_unset=True)
        return await repository.update(dashboard, update_dict=update_dict)

    async def delete_dashboard(
        self,
        session: AsyncSession,
        dashboard: MetricDashboard,
        auth_subject: AuthSubject[Platform | User | Organization],
    ) -> None:
        await assert_resource_permission(
            session, auth_subject, dashboard, OrganizationPermission.analytics_manage
        )
        await session.delete(dashboard)
        await session.flush()

    async def get_metrics(
        self,
        session: AsyncSession | AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_date: date,
        end_date: date,
        timezone: ZoneInfo,
        interval: TimeInterval,
        organization_id: Sequence[uuid.UUID] | None = None,
        product_id: Sequence[uuid.UUID] | None = None,
        external_product_id: Sequence[str] | None = None,
        billing_type: Sequence[ProductBillingType] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        metrics: Sequence[str] | None = None,
        now: datetime | None = None,
        redis: Redis | None = None,
    ) -> MetricsResponse:
        pg_slugs, activity_slugs, meta_slugs = _expand_metrics_with_dependencies(
            metrics
        )

        if external_product_id is not None:
            product_id = await self._resolve_external_product_ids(
                session,
                auth_subject,
                organization_id=organization_id,
                product_id=product_id,
                external_product_id=external_product_id,
            )

        activity_filters = await self._resolve_activity_filters(
            session,
            auth_subject,
            organization_id=organization_id,
            product_id=product_id,
            billing_type=billing_type,
            customer_id=customer_id,
        )

        cache_key: str | None = None
        if redis is not None and now is None:
            cache_key = build_cache_key(
                start_date=start_date,
                end_date=end_date,
                timezone=timezone,
                interval=interval,
                organization_ids=activity_filters.org_ids,
                product_ids=activity_filters.product_id,
                customer_ids=activity_filters.customer_ids,
                external_customer_ids=activity_filters.external_customer_id,
                billing_type=billing_type,
                metrics=metrics,
            )
            with logfire.span("Get metrics cache", cache_key=cache_key) as span:
                cached = await get_cached_metrics(redis, cache_key)
                span.set_attribute("cache_hit", cached is not None)
            if cached is not None:
                return cached

        await session.execute(text(f"SET LOCAL TIME ZONE '{timezone.key}'"))
        await session.execute(text("SET LOCAL plan_cache_mode = 'force_custom_plan'"))
        start_timestamp = datetime(
            start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, timezone
        )
        end_timestamp = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, timezone
        )

        # Store original bounds before truncation for filtering queries
        original_start_timestamp = start_timestamp
        original_end_timestamp = end_timestamp

        # Truncate start_timestamp to the beginning of the interval period
        # This ensures the timestamp series aligns with how daily metrics are grouped
        if interval == TimeInterval.week:
            start_timestamp -= timedelta(days=start_timestamp.weekday())
        elif interval == TimeInterval.month:
            start_timestamp = start_timestamp.replace(day=1)
        elif interval == TimeInterval.year:
            start_timestamp = start_timestamp.replace(month=1, day=1)

        now_dt = now or datetime.now(tz=timezone)

        filtered_pg_metrics = [m for m in METRICS_POSTGRES if m.slug in pg_slugs]
        filtered_activity_metrics = [
            m for m in METRICS_ACTIVITY if m.slug in activity_slugs
        ]
        filtered_post_compute = [
            m for m in METRICS_POST_COMPUTE if m.slug in meta_slugs
        ]
        filtered_all_metrics = (
            [m for m in METRICS if m.slug in metrics] if metrics else list(METRICS)
        )
        required_queries = {m.query for m in filtered_pg_metrics}
        pg_query_fns: list[QueryCallable] = [
            fn for qt, fn in QUERY_TO_FUNCTION.items() if qt in required_queries
        ]

        pg_periods = await self._get_metrics_from_pg(
            session,
            auth_subject,
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
            original_start_timestamp=original_start_timestamp,
            original_end_timestamp=original_end_timestamp,
            interval=interval,
            organization_id=organization_id,
            product_id=product_id,
            billing_type=billing_type,
            customer_id=customer_id,
            query_fns=pg_query_fns,
            pg_metrics=filtered_pg_metrics,
            now=now_dt,
        )

        activity_periods, unavailable, active_users = await self._get_activity(
            session,
            activity_filters,
            interval,
            original_start_timestamp,
            original_end_timestamp,
            sorted(pg_periods),
            {m.query for m in filtered_activity_metrics},
        )

        periods: list[MetricsPeriod] = []
        all_timestamps = sorted(pg_periods)

        for ts in all_timestamps:
            period_dict: dict[str, object] = {"timestamp": ts}

            pg_period = pg_periods.get(ts)
            for pg_m in filtered_pg_metrics:
                period_dict[pg_m.slug] = (
                    getattr(pg_period, pg_m.slug, 0) if pg_period is not None else 0
                )

            for activity_metric in filtered_activity_metrics:
                period_dict[activity_metric.slug] = (
                    None
                    if activity_metric.slug in unavailable
                    else activity_periods[ts].get(activity_metric.slug, 0)
                )

            # Seed meta metric values to 0 before computing
            # in the event that one meta-metric depends on another
            for meta_metric in filtered_post_compute:
                period_dict[meta_metric.slug] = 0
            for meta_metric in filtered_post_compute:
                period = MetricsPeriod.model_validate(period_dict)
                if any(
                    period_dict.get(dep) is None for dep in meta_metric.dependencies
                ):
                    period_dict[meta_metric.slug] = None
                else:
                    period_dict[meta_metric.slug] = meta_metric.compute_from_period(
                        period
                    )

            if metrics is not None:
                all_resolved = pg_slugs | activity_slugs | meta_slugs
                period_dict = {
                    k: v
                    for k, v in period_dict.items()
                    if k == "timestamp" or k in all_resolved
                }

            periods.append(MetricsPeriod.model_validate(period_dict))

        totals: dict[str, int | float | None] = {}
        for metric in filtered_all_metrics:
            if metric.slug == "active_user_by_event":
                totals[metric.slug] = active_users
            elif metric.slug == "cost_per_user":
                costs = sum(p.costs or 0 for p in periods)
                totals[metric.slug] = costs / active_users if active_users else 0
            else:
                totals[metric.slug] = (
                    None
                    if metric.slug in unavailable
                    or any(getattr(p, metric.slug) is None for p in periods)
                    else metric.get_cumulative(periods)
                )

        if metrics is not None:
            requested = set(metrics)
            periods = [
                MetricsPeriod.model_validate(
                    {
                        k: v
                        for k, v in p.model_dump().items()
                        if k == "timestamp" or k in requested
                    }
                )
                for p in periods
            ]

        response = MetricsResponse.model_validate(
            {
                "periods": periods,
                "totals": totals,
                "metrics": {m.slug: m for m in filtered_all_metrics},
            }
        )

        if redis is not None and cache_key is not None:
            with logfire.span("Set metrics cache", cache_key=cache_key):
                await set_cached_metrics(redis, cache_key, response)

        return response

    async def _get_metrics_from_pg(
        self,
        session: AsyncSession | AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_timestamp: datetime,
        end_timestamp: datetime,
        original_start_timestamp: datetime,
        original_end_timestamp: datetime,
        interval: TimeInterval,
        organization_id: Sequence[uuid.UUID] | None = None,
        product_id: Sequence[uuid.UUID] | None = None,
        billing_type: Sequence[ProductBillingType] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        query_fns: list[QueryCallable],
        pg_metrics: list[type[SQLMetric]],
        now: datetime | None = None,
    ) -> dict[datetime, MetricsPeriod]:
        now_dt = now or datetime.now(tz=start_timestamp.tzinfo or ZoneInfo("UTC"))

        timestamp_series = get_timestamp_series_cte(
            start_timestamp, end_timestamp, interval
        )
        timestamp_column: ColumnElement[datetime] = timestamp_series.c.timestamp

        if query_fns:
            with logfire.span(
                "Build PG metrics query",
                num_query_functions=len(query_fns),
            ):
                queries = [
                    query_fn(
                        timestamp_series,
                        interval,
                        auth_subject,
                        pg_metrics,
                        now_dt,
                        bounds=(original_start_timestamp, original_end_timestamp),
                        organization_id=organization_id,
                        product_id=product_id,
                        billing_type=billing_type,
                        customer_id=customer_id,
                    )
                    for query_fn in query_fns
                ]

            from_query: FromClause = timestamp_series
            for query in queries:
                from_query = from_query.join(
                    query,
                    onclause=query.c.timestamp == timestamp_column,
                )

            statement = (
                select(
                    timestamp_column.label("timestamp"),
                    *queries,
                )
                .select_from(from_query)
                .order_by(timestamp_column.asc())
            )
        else:
            statement = (
                select(timestamp_column.label("timestamp"))
                .select_from(timestamp_series)
                .order_by(timestamp_column.asc())
            )

        periods: dict[datetime, MetricsPeriod] = {}
        with logfire.span("Stream PG metrics query"):
            result = await session.stream(
                statement,
                execution_options={"yield_per": settings.DATABASE_STREAM_YIELD_PER},
            )
            async for row in result:
                period = MetricsPeriod.model_validate(row._asdict())
                periods[period.timestamp] = period

        return periods

    async def _get_org_ids_for_subject(
        self,
        session: AsyncSession | AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
    ) -> list[AccessibleOrganizationID]:
        """Get accessible org IDs, optionally filtered to a subset."""
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.analytics_read
        )
        if organization_id is not None and len(organization_id) > 0:
            return [
                AccessibleOrganizationID(oid)
                for oid in auth_subject.operational_ids(organization_id)
                if oid in org_ids
            ]
        return list(org_ids)

    async def _resolve_external_product_ids(
        self,
        session: AsyncSession | AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None,
        product_id: Sequence[uuid.UUID] | None,
        external_product_id: Sequence[str],
    ) -> list[uuid.UUID]:
        org_ids = await self._get_org_ids_for_subject(
            session, auth_subject, organization_id=organization_id
        )
        product_repository = ProductRepository.from_session(session)
        resolved = await product_repository.get_version_ids_by_external_ids(
            org_ids, external_product_id
        )
        if product_id is not None:
            return [pid for pid in resolved if pid in product_id]
        return resolved

    async def _resolve_activity_filters(
        self,
        session: AsyncSession | AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
        product_id: Sequence[uuid.UUID] | None = None,
        billing_type: Sequence[ProductBillingType] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
    ) -> _ActivityFilters:
        activity_org_ids = await self._get_org_ids_for_subject(
            session, auth_subject, organization_id=organization_id
        )

        external_customer_id: list[str] | None = None
        if customer_id is not None:
            customer_repository = CustomerRepository.from_session(session)
            external_ids = [
                eid
                for eid in await customer_repository.get_readable_external_ids_by_ids(
                    set(activity_org_ids), customer_id
                )
                if eid
            ]
            if external_ids:
                external_customer_id = external_ids

        activity_product_id = product_id
        if billing_type is not None and activity_org_ids:
            product_stmt = select(Product.id).where(
                Product.organization_id.in_(activity_org_ids),
                Product.billing_type.in_(billing_type),
                ~Product.is_deleted,
            )
            billing_type_product_ids = list(await session.scalars(product_stmt))
            if product_id is not None:
                activity_product_id = [
                    pid for pid in product_id if pid in billing_type_product_ids
                ]
            else:
                activity_product_id = billing_type_product_ids

        activity_customer_ids: list[uuid.UUID] | None = (
            list(customer_id) if customer_id is not None else None
        )
        return _ActivityFilters(
            org_ids=activity_org_ids,
            product_id=activity_product_id,
            customer_ids=activity_customer_ids,
            external_customer_id=external_customer_id,
        )

    async def _get_activity(
        self,
        session: AsyncSession | AsyncReadSession,
        filters: _ActivityFilters,
        interval: TimeInterval,
        start: datetime,
        end: datetime,
        timestamps: Sequence[datetime],
        queries: set[ActivityQuery],
    ) -> tuple[dict[datetime, dict[str, int | float]], set[str], int]:
        buckets: dict[datetime, dict[str, int | float]] = {
            ts: defaultdict(int) for ts in timestamps
        }
        unavailable: set[str] = set()
        active_users = 0
        if not queries or not filters.org_ids or filters.product_id == []:
            return buckets, unavailable, active_users
        rows = await MetricDashboardRepository.from_session(session).activity(
            filters.org_ids,
            filters.product_id,
            filters.customer_ids,
            await asaas_connection.environment_for(session, filters.org_ids[0]),
            interval,
            start,
            end,
            sales=bool(queries & {ActivityQuery.events, ActivityQuery.revenue}),
            subscriptions=ActivityQuery.events in queries,
            costs=ActivityQuery.costs in queries,
            cancellations=ActivityQuery.cancellations in queries,
        )
        opening: dict[str, int | float] = defaultdict(int)
        for row in rows:
            values = opening if row.bucket is None else buckets[row.bucket]
            if "costs" in row:
                if row.is_total:
                    active_users = row.active_user_by_event
                    continue
                values["costs"] = float(row.costs)
                values["active_user_by_event"] = row.active_user_by_event
            elif "new_subscriptions" in row:
                values["new_subscriptions"] = row.new_subscriptions
            elif "canceled_subscriptions" in row:
                values["canceled_subscriptions"] += row.canceled_subscriptions
                if row.reason:
                    values[f"canceled_subscriptions_{row.reason}"] = (
                        row.canceled_subscriptions
                    )
            else:
                # The versioned metrics API is USD-only. Never relabel BRL or missing fees as USD.
                if row.unpriced or row.unknown_fee:
                    unavailable.update(
                        m.slug
                        for m in METRICS_ACTIVITY
                        if m.query in (ActivityQuery.events, ActivityQuery.revenue)
                        and m.type == MetricType.currency
                        and (row.unpriced or "net_" in m.slug)
                    )
                values["orders"] += row.orders
                if row.category == "one_time_products":
                    values[row.category] += row.orders
                elif row.category == "renewed_subscriptions":
                    values[row.category] += row.subscriptions
                for key in ("revenue", "net_revenue"):
                    values[key] += int(row[key] or 0)
                    values[f"{row.category}_{key}"] += int(row[key] or 0)
        for values in buckets.values():
            for source, target in (
                ("revenue", "cumulative_revenue"),
                ("net_revenue", "net_cumulative_revenue"),
                ("costs", "cumulative_costs"),
            ):
                opening[source] += values[source]
                values[target] = opening[source]
            if values["orders"]:
                values["average_order_value"] = values["revenue"] / values["orders"]
                values["net_average_order_value"] = (
                    values["net_revenue"] / values["orders"]
                )
            if values["active_user_by_event"]:
                values["cost_per_user"] = (
                    values["costs"] / values["active_user_by_event"]
                )
        return buckets, unavailable, active_users


metrics = MetricsService()
