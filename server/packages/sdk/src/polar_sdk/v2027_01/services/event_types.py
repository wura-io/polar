from __future__ import annotations

import builtins
import typing

from polar_sdk.base import (
    AsyncServiceBase,
    BusinessEnvironment,
    RequestTimeout,
    SyncServiceBase,
    parse_response_json,
)
from polar_sdk.v2027_01.errors import (
    EventTypesUpdate404Error,
    HTTPValidationError,
    InvalidRequestedEnvironment,
    SandboxUnavailable,
)
from polar_sdk.v2027_01.inputs import (
    EventTypeUpdate,
)
from polar_sdk.v2027_01.literals import (
    EventSource,
    EventTypesSortProperty,
)
from polar_sdk.v2027_01.outputs import (
    EventType,
    EventTypeWithStats,
    ListResourceEventTypeWithStats,
)


class EventTypesSync(SyncServiceBase):
    def list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        customer_id: str | builtins.list[str] | None = None,
        external_customer_id: str | builtins.list[str] | None = None,
        query: str | None = None,
        root_events: bool = False,
        parent_id: str | None = None,
        source: EventSource | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[EventTypesSortProperty] | None = ["-last_seen"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceEventTypeWithStats:
        """
        List event types with aggregated statistics.

        **Scopes**: `events:read` `events:write`

        Args:
            organization_id: Filter by organization ID.
            customer_id: Filter by customer ID.
            external_customer_id: Filter by external customer ID.
            query: Query to filter event types by name or label.
            root_events: When true, only return event types with root events (parent_id IS NULL).
            parent_id: Filter by specific parent event ID.
            source: Filter by event source (system or user).
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/event-types/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "customer_id": customer_id,
                "external_customer_id": external_customer_id,
                "query": query,
                "root_events": root_events,
                "parent_id": parent_id,
                "source": source,
                "page": page,
                "limit": limit,
                "sorting": sorting,
            },
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(
            response, ListResourceEventTypeWithStats, method_errors
        )

    def iter_list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        customer_id: str | builtins.list[str] | None = None,
        external_customer_id: str | builtins.list[str] | None = None,
        query: str | None = None,
        root_events: bool = False,
        parent_id: str | None = None,
        source: EventSource | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[EventTypesSortProperty] | None = ["-last_seen"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.Generator[EventTypeWithStats, None, None]:
        """
        List event types with aggregated statistics.

        **Scopes**: `events:read` `events:write`

        Args:
            organization_id: Filter by organization ID.
            customer_id: Filter by customer ID.
            external_customer_id: Filter by external customer ID.
            query: Query to filter event types by name or label.
            root_events: When true, only return event types with root events (parent_id IS NULL).
            parent_id: Filter by specific parent event ID.
            source: Filter by event source (system or user).
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            A generator that yields items of type EventTypeWithStats.

        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        while True:
            response = self.list(
                organization_id=organization_id,
                customer_id=customer_id,
                external_customer_id=external_customer_id,
                query=query,
                root_events=root_events,
                parent_id=parent_id,
                source=source,
                page=page,
                limit=limit,
                sorting=sorting,
                request_timeout=request_timeout,
                request_access_token=request_access_token,
                request_environment=request_environment,
            )
            yield from response.items
            if page >= response.pagination.max_page:
                break
            page += 1

    def update(
        self,
        id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
        **kwargs: typing.Unpack[EventTypeUpdate],
    ) -> EventType:
        """
        Update an event type's label.

        **Scopes**: `events:write`

        Args:
            id: The event type ID.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.

            **kwargs: Request body parameters

        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            EventTypesUpdate404Error: Not Found
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="PATCH",
            url="/v1/event-types/{id}",
            path_params={
                "id": id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
            body=kwargs,
        )
        response = self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            404: EventTypesUpdate404Error,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(response, EventType, method_errors)


class EventTypesAsync(AsyncServiceBase):
    async def list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        customer_id: str | builtins.list[str] | None = None,
        external_customer_id: str | builtins.list[str] | None = None,
        query: str | None = None,
        root_events: bool = False,
        parent_id: str | None = None,
        source: EventSource | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[EventTypesSortProperty] | None = ["-last_seen"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceEventTypeWithStats:
        """
        List event types with aggregated statistics.

        **Scopes**: `events:read` `events:write`

        Args:
            organization_id: Filter by organization ID.
            customer_id: Filter by customer ID.
            external_customer_id: Filter by external customer ID.
            query: Query to filter event types by name or label.
            root_events: When true, only return event types with root events (parent_id IS NULL).
            parent_id: Filter by specific parent event ID.
            source: Filter by event source (system or user).
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/event-types/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "customer_id": customer_id,
                "external_customer_id": external_customer_id,
                "query": query,
                "root_events": root_events,
                "parent_id": parent_id,
                "source": source,
                "page": page,
                "limit": limit,
                "sorting": sorting,
            },
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = await self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(
            response, ListResourceEventTypeWithStats, method_errors
        )

    async def iter_list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        customer_id: str | builtins.list[str] | None = None,
        external_customer_id: str | builtins.list[str] | None = None,
        query: str | None = None,
        root_events: bool = False,
        parent_id: str | None = None,
        source: EventSource | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[EventTypesSortProperty] | None = ["-last_seen"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.AsyncGenerator[EventTypeWithStats, None]:
        """
        List event types with aggregated statistics.

        **Scopes**: `events:read` `events:write`

        Args:
            organization_id: Filter by organization ID.
            customer_id: Filter by customer ID.
            external_customer_id: Filter by external customer ID.
            query: Query to filter event types by name or label.
            root_events: When true, only return event types with root events (parent_id IS NULL).
            parent_id: Filter by specific parent event ID.
            source: Filter by event source (system or user).
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            An async generator that yields items of type EventTypeWithStats.

        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        while True:
            response = await self.list(
                organization_id=organization_id,
                customer_id=customer_id,
                external_customer_id=external_customer_id,
                query=query,
                root_events=root_events,
                parent_id=parent_id,
                source=source,
                page=page,
                limit=limit,
                sorting=sorting,
                request_timeout=request_timeout,
                request_access_token=request_access_token,
                request_environment=request_environment,
            )
            for item in response.items:
                yield item
            if page >= response.pagination.max_page:
                break
            page += 1

    async def update(
        self,
        id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
        **kwargs: typing.Unpack[EventTypeUpdate],
    ) -> EventType:
        """
        Update an event type's label.

        **Scopes**: `events:write`

        Args:
            id: The event type ID.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.

            **kwargs: Request body parameters

        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            EventTypesUpdate404Error: Not Found
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="PATCH",
            url="/v1/event-types/{id}",
            path_params={
                "id": id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
            body=kwargs,
        )
        response = await self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            404: EventTypesUpdate404Error,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(response, EventType, method_errors)
