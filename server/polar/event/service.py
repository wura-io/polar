import math
import uuid
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import logfire
import structlog
from opentelemetry import trace
from sqlalchemy import select

from polar.auth.exceptions import SandboxUnavailable
from polar.auth.models import (
    AuthSubject,
    is_agent,
    is_organization,
    is_platform,
    is_user,
)
from polar.auth.permission import OrganizationPermission
from polar.authz.repository import select_accessible_org_ids
from polar.authz.service import get_accessible_org_ids
from polar.authz.types import AccessibleOrganizationID
from polar.customer.repository import CustomerRepository
from polar.event_type.repository import EventTypeRepository
from polar.event_type.schemas import EventTypeWithStats
from polar.event_type.service import event_type_service
from polar.exceptions import (
    PolarError,
    PolarRequestValidationError,
    ValidationError,
)
from polar.kit.metadata import MetadataQuery, get_nested_metadata_value
from polar.kit.pagination import PaginationParams
from polar.kit.sorting import Sorting
from polar.kit.time_queries import TimeInterval
from polar.kit.utils import generate_uuid
from polar.logging import Logger
from polar.meter.aggregation import LastAggregation, PropertyAggregation
from polar.meter.filter import Filter
from polar.meter.repository import MeterRepository
from polar.models import (
    Agent,
    Customer,
    Event,
    Member,
    Organization,
    Platform,
    User,
)
from polar.models.event import EventSource
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncReadSession, AsyncSession
from polar.redis import Redis
from polar.reducer.service import reducer as reducer_service
from polar.worker import enqueue_events, enqueue_job

from .repository import EventRepository, TimeseriesStats
from .schemas import (
    CustomerStat,
    EventCreate,
    EventCreateCustomer,
    EventHistogram,
    EventHistogramBucket,
    EventName,
    EventsIngest,
    EventsIngestResponse,
    EventStatistics,
    ListCustomerStats,
    ListPropertyGroupStats,
    ListStatisticsTimeseries,
    ListVarianceEvents,
    PropertyGroupStat,
    StatisticsPeriod,
    VarianceEvent,
)
from .sorting import EventNamesSortProperty, EventSortProperty
from .system import SYSTEM_EVENT_LABELS, SystemEvent

log: Logger = structlog.get_logger()

HISTOGRAM_MAX_BUCKETS = 150
HISTOGRAM_STEPS_SECONDS = (
    60,
    2 * 60,
    5 * 60,
    10 * 60,
    15 * 60,
    30 * 60,
    3600,
    2 * 3600,
    3 * 3600,
    6 * 3600,
    12 * 3600,
    86400,
    2 * 86400,
    7 * 86400,
    14 * 86400,
    30 * 86400,
    90 * 86400,
)


class EventError(PolarError): ...


class EventIngestValidationError(EventError):
    def __init__(self, errors: list[ValidationError]) -> None:
        self.errors = errors
        super().__init__("Event ingest validation failed.")


class MemberOwner(NamedTuple):
    organization_id: uuid.UUID
    customer_id: uuid.UUID


class EventService:
    def __init__(self) -> None:
        self._event_type_ids: dict[tuple[uuid.UUID, str], uuid.UUID] = {}

    async def list(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        filter: Filter | None = None,
        start_timestamp: datetime | None = None,
        end_timestamp: datetime | None = None,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        meter_id: uuid.UUID | None = None,
        name: Sequence[str] | None = None,
        source: Sequence[EventSource] | None = None,
        event_type_id: uuid.UUID | None = None,
        metadata: MetadataQuery | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[EventSortProperty]] = (
            (EventSortProperty.timestamp, True),
        ),
        query: str | None = None,
        parent_id: uuid.UUID | None = None,
        depth: int | None = None,
        aggregate_fields: Sequence[str] = (),
        cursor_pagination: bool = False,
    ) -> tuple[Sequence[Event], int]:
        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return [], 0

        (
            query_filters,
            numeric_metadata_property,
        ) = await self._resolve_filters(
            session,
            auth_subject,
            organization_ids,
            filter=filter,
            meter_id=meter_id,
        )

        repository = EventRepository.from_session(session)
        descending = sorting[0][1] if sorting else True
        offset = (pagination.page - 1) * pagination.limit

        event_uuids, total_count = await repository.get_event_ids_and_count(
            organization_id=list(organization_ids),
            limit=pagination.limit,
            offset=offset,
            descending=descending,
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            name=name,
            source=source,
            event_type_id=event_type_id,
            filters=query_filters,
            metadata=metadata,
            query=query,
            numeric_metadata_property=numeric_metadata_property,
            depth=depth,
            parent_id=parent_id,
        )

        if not event_uuids:
            return [], 0 if cursor_pagination else total_count

        events = await repository.get_by_ids_with_eager(
            event_uuids, list(organization_ids)
        )

        await self._aggregate_events(
            session, events, list(organization_ids), aggregate_fields
        )

        if cursor_pagination:
            has_next_page = 1 if (offset + len(events)) < total_count else 0
            return events, has_next_page

        return events, total_count

    async def get(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        id: uuid.UUID,
        aggregate_fields: Sequence[str] = (),
    ) -> Event | None:
        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id=None
        )
        if not organization_ids:
            return None

        repository = EventRepository.from_session(session)
        events = await repository.get_by_ids_with_eager([id], list(organization_ids))
        if not events:
            return None
        await self._aggregate_events(
            session, events, list(organization_ids), aggregate_fields
        )
        return events[0]

    async def _aggregate_events(
        self,
        session: AsyncReadSession,
        events: Sequence[Event],
        organization_ids: Sequence[uuid.UUID],
        aggregate_fields: Sequence[str],
    ) -> None:
        repository = EventRepository.from_session(session)
        all_aggregates = await repository.get_batch_descendant_aggregates(
            organization_ids, [e.id for e in events], aggregate_fields
        )
        empty_sums = {f.replace(".", "_"): 0.0 for f in aggregate_fields}

        for event in events:
            child_count, sums = all_aggregates.get(event.id, (0, empty_sums))
            event.child_count = child_count  # type: ignore[attr-defined]
            if aggregate_fields:
                event_metadata = event.user_metadata or {}
                for field_path in aggregate_fields:
                    key = field_path.replace(".", "_")
                    descendant_value = sums.get(key, 0.0)
                    parts = field_path.split(".")
                    own_value = get_nested_metadata_value(event_metadata, field_path)
                    try:
                        own_value = float(own_value)
                    except TypeError, ValueError:
                        own_value = 0.0
                    total_value = descendant_value + own_value
                    target = event_metadata
                    for part in parts[:-1]:
                        if part not in target or not isinstance(target[part], dict):
                            target[part] = {}
                        target = target[part]
                    target[parts[-1]] = round(total_value, 12)
                event.user_metadata = event_metadata
                if "_cost" in event.user_metadata:
                    cost_obj = event.user_metadata.get("_cost")
                    if cost_obj is None or cost_obj.get("amount") is None:
                        del event.user_metadata["_cost"]
                    elif "currency" not in cost_obj:
                        cost_obj["currency"] = "usd"
            session.expunge(event)

    async def list_statistics_timeseries(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_date: date,
        end_date: date,
        timezone: ZoneInfo,
        interval: TimeInterval,
        filter: Filter | None = None,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        meter_id: uuid.UUID | None = None,
        name: Sequence[str] | None = None,
        source: Sequence[EventSource] | None = None,
        event_type_id: uuid.UUID | None = None,
        metadata: MetadataQuery | None = None,
        sorting: Sequence[Sorting[EventSortProperty]] = (
            (EventSortProperty.timestamp, True),
        ),
        query: str | None = None,
        aggregate_fields: Sequence[str] = ("_cost.amount",),
        hierarchy_stats_sorting: Sequence[tuple[str, bool]] = (("total", True),),
    ) -> ListStatisticsTimeseries:
        start_timestamp = datetime(
            start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, timezone
        )
        end_timestamp = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, timezone
        )

        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return ListStatisticsTimeseries(periods=[], totals=[])

        (
            query_filters,
            numeric_metadata_property,
        ) = await self._resolve_filters(
            session,
            auth_subject,
            organization_ids,
            filter=filter,
            meter_id=meter_id,
        )

        repository = EventRepository.from_session(session)
        rows = await repository.get_timeseries(
            organization_id=list(organization_ids),
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp + timedelta(microseconds=1),
            aggregate_fields=aggregate_fields,
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            name=name,
            source=source,
            event_type_id=event_type_id,
            filters=query_filters,
            metadata=metadata,
            query=query,
            numeric_metadata_property=numeric_metadata_property,
            interval=interval,
            timezone=timezone,
        )
        event_types_by_name = await EventTypeRepository.from_session(
            session
        ).get_by_names_and_organization(
            list({row.name for row in rows}), list(organization_ids)
        )

        def _row_to_stats(row: TimeseriesStats) -> EventStatistics:
            org_id = row.organization_id
            et = event_types_by_name.get((org_id, row.name))
            return EventStatistics(
                name=row.name,
                label=et.label if et else row.name,
                event_type_id=et.id if et else uuid.UUID(int=0),
                occurrences=row.occurrences,
                customers=row.customers,
                totals=row.totals,
                averages=row.averages,
                p10=row.p10,
                p90=row.p90,
                p99=row.p99,
            )

        zero_values: dict[str, Decimal] = {
            f.replace(".", "_"): Decimal(0) for f in aggregate_fields
        }

        def _sort_stats(stats: list[EventStatistics]) -> list[EventStatistics]:
            for criterion, is_desc in reversed(hierarchy_stats_sorting):
                sort_key = self._get_stats_sort_key(criterion, aggregate_fields)
                stats.sort(key=sort_key, reverse=is_desc)
            return stats

        timestamps = await repository.get_timestamp_series(
            start_timestamp, end_timestamp, interval, timezone
        )

        type _EventKey = tuple[uuid.UUID, str]  # (organization_id, name)

        buckets_by_ts: dict[datetime, list[TimeseriesStats]] = {}
        all_event_keys: set[_EventKey] = set()
        for bucket in rows:
            if bucket.bucket is None:
                continue
            buckets_by_ts.setdefault(bucket.bucket, []).append(bucket)
            all_event_keys.add((bucket.organization_id, bucket.name))

        periods = []
        for i, period_start in enumerate(timestamps):
            period_end = timestamps[i + 1] if i + 1 < len(timestamps) else end_timestamp

            period_buckets = buckets_by_ts.get(period_start, [])
            stats_by_key: dict[_EventKey, EventStatistics] = {
                (b.organization_id, b.name): _row_to_stats(b) for b in period_buckets
            }

            complete_stats: list[EventStatistics] = []
            for event_key in all_event_keys:
                if event_key in stats_by_key:
                    complete_stats.append(stats_by_key[event_key])
                else:
                    org_id = event_key[0]
                    event_name = event_key[1]
                    et = event_types_by_name.get((org_id, event_name))
                    complete_stats.append(
                        EventStatistics(
                            name=event_name,
                            label=et.label if et else event_name,
                            event_type_id=et.id if et else uuid.UUID(int=0),
                            occurrences=0,
                            customers=0,
                            totals=zero_values,
                            averages=zero_values,
                            p10=zero_values,
                            p90=zero_values,
                            p99=zero_values,
                        )
                    )

            periods.append(
                StatisticsPeriod(
                    timestamp=period_start,
                    period_start=period_start,
                    period_end=period_end,
                    stats=_sort_stats(complete_stats),
                )
            )

        totals = _sort_stats([_row_to_stats(b) for b in rows if b.bucket is None])

        return ListStatisticsTimeseries(periods=periods, totals=totals)

    async def list_event_type_stats(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        filter: Filter | None = None,
        start_timestamp: datetime | None = None,
        end_timestamp: datetime | None = None,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        source: Sequence[EventSource] | None = None,
        metadata: MetadataQuery | None = None,
        query: str | None = None,
    ) -> Sequence[EventTypeWithStats]:
        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return []

        (
            query_filters,
            _,
        ) = await self._resolve_filters(
            session, auth_subject, organization_ids, filter=filter
        )

        stats = await EventRepository.from_session(session).get_event_type_stats(
            organization_id=list(organization_ids),
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp,
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            source=source,
            filters=query_filters,
            metadata=metadata,
            query=query,
        )
        return await event_type_service.build_with_stats(session, stats)

    async def get_histogram(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_timestamp: datetime,
        end_timestamp: datetime,
        filter: Filter | None = None,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        name: Sequence[str] | None = None,
        source: Sequence[EventSource] | None = None,
        metadata: MetadataQuery | None = None,
        query: str | None = None,
        meter_id: uuid.UUID | None = None,
    ) -> EventHistogram:
        span = (end_timestamp - start_timestamp).total_seconds()
        step = next(
            (
                step
                for step in HISTOGRAM_STEPS_SECONDS
                if math.ceil(span / step) <= HISTOGRAM_MAX_BUCKETS
            ),
            HISTOGRAM_STEPS_SECONDS[-1],
        )

        counts: dict[int, int] = {}
        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if organization_ids:
            (
                query_filters,
                numeric_metadata_property,
            ) = await self._resolve_filters(
                session,
                auth_subject,
                organization_ids,
                filter=filter,
                meter_id=meter_id,
            )
            counts = await EventRepository.from_session(
                session
            ).get_filtered_bucket_counts(
                numeric_metadata_property=numeric_metadata_property,
                organization_id=list(organization_ids),
                start_timestamp=start_timestamp,
                end_timestamp=end_timestamp,
                step_seconds=step,
                customer_id=customer_id or (),
                external_customer_id=external_customer_id or (),
                name=name,
                source=source,
                filters=query_filters,
                metadata=metadata,
                query=query,
            )

        buckets: list[EventHistogramBucket] = []
        for index in range(max(1, math.ceil(span / step))):
            bucket_start = start_timestamp + timedelta(seconds=index * step)
            buckets.append(
                EventHistogramBucket(
                    start=bucket_start,
                    end=min(end_timestamp, bucket_start + timedelta(seconds=step)),
                    count=counts.get(index, 0),
                )
            )
        return EventHistogram(interval_seconds=step, buckets=buckets)

    async def list_property_group_stats(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        property: str,
        start_date: date,
        end_date: date,
        timezone: ZoneInfo,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        aggregate_fields: Sequence[str] = ("_cost.amount",),
        limit: int = 200,
    ) -> ListPropertyGroupStats:
        start_timestamp = datetime(
            start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, timezone
        )
        end_timestamp = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, timezone
        )

        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return ListPropertyGroupStats(items=[])
        repository = EventRepository.from_session(session)
        rows = await repository.get_property_group_stats(
            organization_id=list(organization_ids),
            property=property,
            aggregate_fields=tuple(aggregate_fields),
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp + timedelta(microseconds=1),
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            limit=limit,
        )

        items = [
            PropertyGroupStat(
                value=row.value,
                occurrences=row.occurrences,
                customers=row.customers,
                totals={
                    f.replace(".", "_"): row[f"total_{i}"]
                    for i, f in enumerate(aggregate_fields)
                },
            )
            for row in rows
        ]
        return ListPropertyGroupStats(items=items)

    async def list_customer_stats(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_date: date,
        end_date: date,
        timezone: ZoneInfo,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        aggregate_fields: Sequence[str] = ("_cost.amount",),
        limit: int = 200,
    ) -> ListCustomerStats:
        start_timestamp = datetime(
            start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, timezone
        )
        end_timestamp = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, timezone
        )

        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return ListCustomerStats(items=[])
        repository = EventRepository.from_session(session)
        rows = await repository.get_customer_stats(
            organization_id=list(organization_ids),
            aggregate_fields=tuple(aggregate_fields),
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp + timedelta(microseconds=1),
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            limit=limit,
        )

        items = [
            CustomerStat(
                customer_id=row.customer_id,
                external_customer_id=row.external_customer_id,
                name=row.name,
                email=row.email,
                occurrences=row.occurrences,
                share=round(row.share, 6),
                totals={
                    f.replace(".", "_"): row[f"total_{i}"]
                    for i, f in enumerate(aggregate_fields)
                },
            )
            for row in rows
        ]
        return ListCustomerStats(items=items)

    async def list_variance_events(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        start_date: date,
        end_date: date,
        timezone: ZoneInfo,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        name: Sequence[str] | None = None,
        aggregate_fields: Sequence[str] = ("_cost.amount",),
        limit: int = 100,
    ) -> ListVarianceEvents:
        start_timestamp = datetime(
            start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, timezone
        )
        end_timestamp = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, timezone
        )

        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return ListVarianceEvents(items=[])
        repository = EventRepository.from_session(session)
        rows = await repository.get_variance_events(
            organization_id=list(organization_ids),
            aggregate_fields=tuple(aggregate_fields),
            start_timestamp=start_timestamp,
            end_timestamp=end_timestamp + timedelta(microseconds=1),
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            name=name,
            limit=limit,
        )

        items = [
            VarianceEvent(
                event_id=row.event_id,
                name=row.name,
                customer_id=row.customer_id,
                external_customer_id=row.external_customer_id,
                timestamp=row.timestamp,
                values={
                    f.replace(".", "_"): row[f"total_{i}"]
                    for i, f in enumerate(aggregate_fields)
                },
                averages={
                    f.replace(".", "_"): row[f"avg_{i}"]
                    for i, f in enumerate(aggregate_fields)
                },
                p99={
                    f.replace(".", "_"): row[f"p99_{i}"]
                    for i, f in enumerate(aggregate_fields)
                },
            )
            for row in rows
        ]
        return ListVarianceEvents(items=items)

    async def list_names(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        source: Sequence[EventSource] | None = None,
        query: str | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[EventNamesSortProperty]] = (
            (EventNamesSortProperty.last_seen, True),
        ),
    ) -> tuple[Sequence[EventName], int]:
        organization_ids = await self._get_organization_ids_for_subject(
            session, auth_subject, organization_id
        )
        if not organization_ids:
            return [], 0
        events = EventRepository.from_session(session)

        ordering: list[tuple[str, bool]] = []
        for criterion, is_desc in sorting:
            if criterion == EventNamesSortProperty.event_name:
                ordering.append(("name", is_desc))
            elif criterion == EventNamesSortProperty.first_seen:
                ordering.append(("first_seen", is_desc))
            elif criterion == EventNamesSortProperty.last_seen:
                ordering.append(("last_seen", is_desc))
            elif criterion == EventNamesSortProperty.occurrences:
                ordering.append(("occurrences", is_desc))

        stats = await events.get_event_type_stats(
            organization_id=list(organization_ids),
            customer_id=customer_id or (),
            external_customer_id=external_customer_id or (),
            source=source,
            sorting=ordering,
        )

        if query:
            stats = [row for row in stats if query.casefold() in row.name.casefold()]
        total_count = len(stats)
        start = (pagination.page - 1) * pagination.limit
        end = start + pagination.limit
        paginated_stats = [row[1:] for row in stats[start:end]]

        event_type_repository = EventTypeRepository.from_session(session)
        event_types_by_name = await event_type_repository.get_by_names_and_organization(
            [name for name, *_ in paginated_stats], list(organization_ids)
        )
        labels_by_name: dict[str, set[str]] = {}
        for (_, name), event_type in event_types_by_name.items():
            labels_by_name.setdefault(name, set()).add(event_type.label)
        # Fall back to the event name when accessible orgs disagree on the label
        event_type_labels = {
            name: next(iter(labels))
            for name, labels in labels_by_name.items()
            if len(labels) == 1
        }

        def _resolve_label(name: str, event_source: EventSource) -> str:
            fallback = event_type_labels.get(name, name)
            if event_source == EventSource.system:
                return SYSTEM_EVENT_LABELS.get(name, fallback)
            return fallback

        event_names = [
            EventName(
                name=name,
                label=_resolve_label(name, event_source),
                source=event_source,
                occurrences=occurrences,
                first_seen=first_seen,
                last_seen=last_seen,
            )
            for name, event_source, occurrences, first_seen, last_seen in paginated_stats
        ]

        return event_names, total_count

    @staticmethod
    def _get_stats_sort_key(
        criterion: str, aggregate_fields: Sequence[str]
    ) -> Callable[[EventStatistics], Any]:
        if criterion == "name":
            return lambda s: s.name
        if criterion == "occurrences":
            return lambda s: s.occurrences
        agg_label = aggregate_fields[0].replace(".", "_") if aggregate_fields else ""
        field_map: dict[str, Callable[[EventStatistics], Any]] = {
            "total": lambda s: s.totals.get(agg_label, Decimal(0)),
            "average": lambda s: s.averages.get(agg_label, Decimal(0)),
            "p10": lambda s: s.p10.get(agg_label, Decimal(0)),
            "p90": lambda s: s.p90.get(agg_label, Decimal(0)),
            "p95": lambda s: s.p90.get(agg_label, Decimal(0)),
            "p99": lambda s: s.p99.get(agg_label, Decimal(0)),
        }
        return field_map.get(criterion, lambda s: 0)

    async def _resolve_filters(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        organization_ids: set[AccessibleOrganizationID],
        *,
        filter: Filter | None = None,
        meter_id: uuid.UUID | None = None,
    ) -> tuple[Sequence[Filter], str | None]:
        query_filters: list[Filter] = []
        if filter is not None:
            query_filters.append(filter)

        numeric_metadata_property: str | None = None
        if meter_id is not None:
            meter_repository = MeterRepository.from_session(session)
            meter = await meter_repository.get_readable_by_id(
                meter_id, organization_ids
            )
            if meter is None:
                raise PolarRequestValidationError(
                    [
                        {
                            "type": "meter_id",
                            "msg": "Meter not found.",
                            "loc": ("query", "meter_id"),
                            "input": meter_id,
                        }
                    ]
                )
            query_filters.append(meter.filter)
            if isinstance(meter.aggregation, PropertyAggregation | LastAggregation):
                prop = meter.aggregation.property
                if prop not in Event._filterable_fields:
                    numeric_metadata_property = prop

        return query_filters, numeric_metadata_property

    async def ingest(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        ingest: EventsIngest,
        *,
        redis: Redis | None = None,
    ) -> EventsIngestResponse:
        validate_organization_id = await self._get_organization_validation_function(
            session, auth_subject
        )
        customer_ids_in_batch = {
            e.customer_id for e in ingest.events if isinstance(e, EventCreateCustomer)
        }
        validate_customer_id = await self._get_customer_validation_function(
            session, auth_subject, customer_ids_in_batch
        )
        member_ids_in_batch = {
            e.member_id
            for e in ingest.events
            if isinstance(e, EventCreateCustomer) and e.member_id is not None
        }
        validate_member_id = await self._get_member_validation_function(
            session, auth_subject, member_ids_in_batch
        )

        valid_events: list[tuple[EventCreate, uuid.UUID]] = []
        errors: list[ValidationError] = []
        for index, event_create in enumerate(ingest.events):
            try:
                organization_id = validate_organization_id(
                    index, event_create.organization_id
                )
                if isinstance(event_create, EventCreateCustomer):
                    validate_customer_id(
                        index, event_create.customer_id, organization_id
                    )
                    if event_create.member_id is not None:
                        validate_member_id(
                            index,
                            event_create.member_id,
                            MemberOwner(organization_id, event_create.customer_id),
                        )
            except EventIngestValidationError as e:
                errors.extend(e.errors)
                continue
            valid_events.append((event_create, organization_id))

        event_type_repository = EventTypeRepository.from_session(session)
        event_type_keys = {
            (organization_id, event_create.name)
            for event_create, organization_id in valid_events
        }
        event_type_ids = {
            key: self._event_type_ids[key]
            for key in event_type_keys & self._event_type_ids.keys()
        }
        uncached_keys = event_type_keys - event_type_ids.keys()
        event_types = await event_type_repository.get_by_names_and_organization(
            list({name for _, name in uncached_keys}),
            list({organization_id for organization_id, _ in uncached_keys}),
        )
        for key, event_type in event_types.items():
            self._event_type_ids[key] = event_type_ids[key] = event_type.id
        for organization_id, name in event_type_keys - event_type_ids.keys():
            event_type = await event_type_repository.get_or_create(
                name, organization_id
            )
            event_type_ids[(organization_id, name)] = event_type.id

        events: list[dict[str, Any]] = []
        for event_create, organization_id in valid_events:
            event_dict = event_create.model_dump(
                exclude={"organization_id", "parent_id"}, by_alias=True
            )
            event_dict["source"] = EventSource.user
            event_dict["organization_id"] = organization_id
            event_dict["event_type_id"] = event_type_ids[
                (organization_id, event_create.name)
            ]

            if event_create.parent_id is not None:
                event_dict["pending_parent_external_id"] = event_create.parent_id

            events.append(event_dict)

        if len(errors) > 0:
            raise PolarRequestValidationError(errors)

        if is_organization(auth_subject):
            owner = auth_subject.subject
            if auth_subject.sandbox_ids is not None:
                sandbox = await OrganizationRepository.from_session(
                    session
                ).get_sandbox(owner.id)
                if sandbox is None or sandbox.id != auth_subject.operational_id(
                    owner.id
                ):
                    raise SandboxUnavailable()
                owner = sandbox
            await self._route_by_metadata_key(session, owner, events)

        repository = EventRepository.from_session(session)
        event_ids, duplicates_count = await repository.insert_staged_batch(events)

        trace.get_current_span().set_attributes(
            {"inserted_events": len(event_ids), "skipped_duplicates": duplicates_count}
        )

        # Rollup reducer buckets in redis
        if redis is not None and event_ids:
            inserted_ids = set(event_ids)
            events_by_organization: dict[uuid.UUID, list[Event]] = defaultdict(list)
            for event in events:
                if event["id"] in inserted_ids:
                    events_by_organization[event["organization_id"]].append(
                        Event(**event)
                    )
            with logfire.span(
                "rollup_reducer_buckets",
                organization_count=len(events_by_organization),
                event_count=len(inserted_ids),
            ) as span:
                bucket_count = 0
                for (
                    organization_id,
                    organization_events,
                ) in events_by_organization.items():
                    bucket_count += await reducer_service.rollup(
                        session, redis, organization_id, organization_events
                    )
                span.set_attribute("rolled_up_buckets", bucket_count)

        return EventsIngestResponse(
            inserted=len(event_ids), duplicates=duplicates_count
        )

    async def move_staged_events(self, session: AsyncSession, limit: int) -> int:
        """Move up to `limit` ingested events from `staged_events` to `events` and
        return how many were moved."""
        repository = EventRepository.from_session(session)
        moved_count, event_ids = await repository.move_staged_events(limit)
        trace.get_current_span().set_attributes(
            {"moved_events": moved_count, "inserted_events": len(event_ids)}
        )
        if event_ids:
            # Parent resolution and root_id propagation run out-of-band in the
            # `event.ingested` task.
            enqueue_events(*event_ids)
        return moved_count

    async def create_event(self, session: AsyncSession, event: Event) -> Event:
        repository = EventRepository.from_session(session)
        if (
            event.source == EventSource.system
            and event.parent_id is None
            and event.root_id is None
        ):
            if event.id is None:
                event.id = generate_uuid()
            event.root_id = event.id
        event = await repository.create(event, flush=True)
        if event.source == EventSource.system:
            await reducer_service.handle_system_event(session, event)

        enqueue_events(event.id)

        log.debug(
            "Event created",
            id=event.id,
            organization_id=event.organization_id,
            event_type_id=event.event_type_id,
        )
        return event

    async def _build_ancestors_batch(
        self, session: AsyncSession, event_ids: Sequence[uuid.UUID]
    ) -> Mapping[uuid.UUID, Sequence[str]]:
        repository = EventRepository.from_session(session)
        return await repository.get_ancestors_batch(event_ids)

    async def ingested(
        self, session: AsyncSession, event_ids: Sequence[uuid.UUID]
    ) -> None:
        repository = EventRepository.from_session(session)

        # Resolve parent links and propagate root_id here so it's off the
        # ingestion hot path. `resolved_ids` includes pre-existing orphan
        # events whose root_id was just set because an ancestor arrived in
        # this batch — they also need downstream processing.
        resolved_ids = await repository.resolve_pending_parents(event_ids)
        candidate_ids = {*event_ids, *resolved_ids}
        if not candidate_ids:
            return

        # Only process events whose chain is complete (root_id set). Events
        # still pending a parent stay out of meters until a future
        # batch resolves their root.
        statement = (
            repository.get_base_statement()
            .where(Event.id.in_(candidate_ids), Event.root_id.is_not(None))
            .options(*repository.get_eager_options())
        )
        with logfire.span("load_events", event_count=len(candidate_ids)):
            events = await repository.get_all(statement)
        if not events:
            return

        customers: set[Customer] = set()
        organization_ids: set[uuid.UUID] = set()
        customers_with_user_events: set[uuid.UUID] = set()
        user_events_with_customers: list[Event] = []
        for event in events:
            organization_ids.add(event.organization_id)
            if event.customer and not event.customer.is_deleted:
                if event.source == EventSource.user:
                    user_events_with_customers.append(event)
                elif event.name in (
                    SystemEvent.meter_credited,
                    SystemEvent.meter_reset,
                ):
                    customers.add(event.customer)
                first_user_event_at = event.customer.first_user_event_at
                if event.source == EventSource.user and (
                    first_user_event_at is None or event.timestamp < first_user_event_at
                ):
                    customers_with_user_events.add(event.customer.id)

        if user_events_with_customers:
            meter_repository = MeterRepository.from_session(session)
            filters_by_org = await meter_repository.get_active_filters_by_organizations(
                {event.organization_id for event in user_events_with_customers}
            )
            for event in user_events_with_customers:
                assert event.customer is not None
                if event.customer in customers:
                    continue
                if any(
                    meter_filter.matches(event)
                    for meter_filter in filters_by_org.get(event.organization_id, ())
                ):
                    customers.add(event.customer)

        span = trace.get_current_span()
        span.set_attribute(
            "organization_ids", [str(org_id) for org_id in organization_ids]
        )

        for customer in customers:
            enqueue_job("customer_meter.update_customer", customer.id)

        for customer_id in customers_with_user_events:
            enqueue_job("customer.resolve_first_user_event_at", customer_id)

    async def _route_by_metadata_key(
        self,
        session: AsyncSession,
        organization: Organization,
        events: Sequence[dict[str, Any]],
    ) -> None:
        key = organization.usage_routing_metadata_key
        if key is None:
            return
        targets = {
            target
            for event in events
            if isinstance(target := event["user_metadata"].get(key), str)
        }
        if not targets:
            return
        customer_repository = CustomerRepository.from_session(session)
        customers = (
            await customer_repository.get_all_by_organization_and_ids_or_external_ids(
                organization.id, [], targets
            )
        )
        routed = {customer.external_id for customer in customers}
        for event in events:
            target = event["user_metadata"].get(key)
            if target in routed:
                event["customer_id"] = None
                event["external_customer_id"] = target

    async def _get_organization_validation_function(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
    ) -> Callable[[int, uuid.UUID | None], uuid.UUID]:
        if is_organization(auth_subject):

            def _validate_organization_id_by_organization(
                index: int, organization_id: uuid.UUID | None
            ) -> uuid.UUID:
                if organization_id is not None:
                    raise EventIngestValidationError(
                        [
                            {
                                "type": "organization_token",
                                "msg": (
                                    "Setting organization_id is disallowed "
                                    "when using an organization token."
                                ),
                                "loc": ("body", "events", index, "organization_id"),
                                "input": organization_id,
                            }
                        ]
                    )
                return auth_subject.operational_id(auth_subject.subject.id)

            return _validate_organization_id_by_organization

        allowed_organizations = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.events_ingest
        )
        default_organization_id = None
        if is_agent(auth_subject):
            default_organization_id = auth_subject.subject.organization_id
        elif is_platform(auth_subject):
            default_organization_id = auth_subject.scoped_organization_id

        def _validate_organization_id_by_user(
            index: int, organization_id: uuid.UUID | None
        ) -> uuid.UUID:
            if organization_id is None:
                organization_id = default_organization_id
            if organization_id is None:
                raise EventIngestValidationError(
                    [
                        {
                            "type": "missing",
                            "msg": "organization_id is required.",
                            "loc": ("body", "events", index, "organization_id"),
                            "input": None,
                        }
                    ]
                )
            if not auth_subject.operational_ids([organization_id]).intersection(
                allowed_organizations
            ):
                raise EventIngestValidationError(
                    [
                        {
                            "type": "organization_id",
                            "msg": "Organization not found.",
                            "loc": ("body", "events", index, "organization_id"),
                            "input": organization_id,
                        }
                    ]
                )

            return auth_subject.operational_id(organization_id)

        return _validate_organization_id_by_user

    async def _get_customer_validation_function(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        customer_ids: set[uuid.UUID],
    ) -> Callable[[int, uuid.UUID, uuid.UUID], uuid.UUID]:
        if not customer_ids:
            allowed_customers: dict[uuid.UUID, uuid.UUID] = {}
        else:
            statement = select(Customer.id, Customer.organization_id).where(
                ~Customer.is_deleted,
                Customer.id.in_(customer_ids),
            )
            if (
                is_platform(auth_subject)
                or is_user(auth_subject)
                or is_agent(auth_subject)
            ):
                statement = statement.where(
                    Customer.organization_id.in_(
                        select_accessible_org_ids(auth_subject)
                    )
                )
            else:
                statement = statement.where(
                    Customer.organization_id
                    == auth_subject.operational_id(auth_subject.subject.id)
                )
            result = await session.execute(statement)
            allowed_customers = {
                customer_id: organization_id
                for customer_id, organization_id in result.tuples().all()
            }

        def _validate_customer_id(
            index: int, customer_id: uuid.UUID, organization_id: uuid.UUID
        ) -> uuid.UUID:
            if allowed_customers.get(customer_id) != organization_id:
                raise EventIngestValidationError(
                    [
                        {
                            "type": "customer_id",
                            "msg": "Customer not found.",
                            "loc": ("body", "events", index, "customer_id"),
                            "input": customer_id,
                        }
                    ]
                )

            return customer_id

        return _validate_customer_id

    async def _get_member_validation_function(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        member_ids: set[uuid.UUID],
    ) -> Callable[[int, uuid.UUID, MemberOwner], uuid.UUID]:
        if not member_ids:
            allowed_members: dict[uuid.UUID, MemberOwner] = {}
        else:
            statement = select(
                Member.id, Member.organization_id, Member.customer_id
            ).where(
                ~Member.is_deleted,
                Member.id.in_(member_ids),
            )
            if (
                is_platform(auth_subject)
                or is_user(auth_subject)
                or is_agent(auth_subject)
            ):
                statement = statement.where(
                    Member.organization_id.in_(select_accessible_org_ids(auth_subject))
                )
            else:
                statement = statement.where(
                    Member.organization_id
                    == auth_subject.operational_id(auth_subject.subject.id)
                )
            result = await session.execute(statement)
            allowed_members = {
                member_id: MemberOwner(organization_id, customer_id)
                for member_id, organization_id, customer_id in result.tuples().all()
            }

        def _validate_member_id(
            index: int, member_id: uuid.UUID, owner: MemberOwner
        ) -> uuid.UUID:
            if allowed_members.get(member_id) != owner:
                raise EventIngestValidationError(
                    [
                        {
                            "type": "member_id",
                            "msg": "Member not found.",
                            "loc": ("body", "events", index, "member_id"),
                            "input": member_id,
                        }
                    ]
                )

            return member_id

        return _validate_member_id

    async def _get_organization_ids_for_subject(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization | Agent],
        organization_id: Sequence[uuid.UUID] | None,
    ) -> set[AccessibleOrganizationID]:
        """Get accessible org IDs, optionally filtered to a subset."""
        organization_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.analytics_read
        )
        if organization_id is not None:
            return {
                AccessibleOrganizationID(oid)
                for oid in auth_subject.operational_ids(organization_id)
                if oid in organization_ids
            }
        return set(organization_ids)


event = EventService()
