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
    HTTPValidationError,
    InvalidRequestedEnvironment,
    ResourceNotFound,
    SandboxUnavailable,
)
from polar_sdk.v2027_01.literals import (
    DisputeSortProperty,
    DisputeStatus,
)
from polar_sdk.v2027_01.outputs import (
    Dispute,
    ListResourceDispute,
)


class DisputesSync(SyncServiceBase):
    def list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        order_id: str | builtins.list[str] | None = None,
        status: DisputeStatus | builtins.list[DisputeStatus] | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[DisputeSortProperty] | None = ["-created_at"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceDispute:
        """
        List disputes.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            organization_id: Filter by organization ID.
            order_id: Filter by order ID.
            status: Filter by dispute status.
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
            url="/v1/disputes/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "order_id": order_id,
                "status": status,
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
        return parse_response_json(response, ListResourceDispute, method_errors)

    def iter_list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        order_id: str | builtins.list[str] | None = None,
        status: DisputeStatus | builtins.list[DisputeStatus] | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[DisputeSortProperty] | None = ["-created_at"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.Generator[Dispute, None, None]:
        """
        List disputes.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            organization_id: Filter by organization ID.
            order_id: Filter by order ID.
            status: Filter by dispute status.
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            A generator that yields items of type Dispute.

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
                order_id=order_id,
                status=status,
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

    def get(
        self,
        id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> Dispute:
        """
        Get a dispute by ID.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            id: The dispute ID.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            ResourceNotFound: Dispute not found.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/disputes/{id}",
            path_params={
                "id": id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            404: ResourceNotFound,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(response, Dispute, method_errors)


class DisputesAsync(AsyncServiceBase):
    async def list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        order_id: str | builtins.list[str] | None = None,
        status: DisputeStatus | builtins.list[DisputeStatus] | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[DisputeSortProperty] | None = ["-created_at"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceDispute:
        """
        List disputes.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            organization_id: Filter by organization ID.
            order_id: Filter by order ID.
            status: Filter by dispute status.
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
            url="/v1/disputes/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "order_id": order_id,
                "status": status,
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
        return parse_response_json(response, ListResourceDispute, method_errors)

    async def iter_list(
        self,
        *,
        organization_id: str | builtins.list[str] | None = None,
        order_id: str | builtins.list[str] | None = None,
        status: DisputeStatus | builtins.list[DisputeStatus] | None = None,
        page: int = 1,
        limit: int = 10,
        sorting: builtins.list[DisputeSortProperty] | None = ["-created_at"],
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.AsyncGenerator[Dispute, None]:
        """
        List disputes.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            organization_id: Filter by organization ID.
            order_id: Filter by order ID.
            status: Filter by dispute status.
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            sorting: Sorting criterion. Several criteria can be used simultaneously and will be applied in order. Add a minus sign `-` before the criteria name to sort by descending order.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            An async generator that yields items of type Dispute.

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
                order_id=order_id,
                status=status,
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

    async def get(
        self,
        id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> Dispute:
        """
        Get a dispute by ID.

        **Scopes**: `disputes:read` `disputes:write`

        Args:
            id: The dispute ID.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            InvalidRequestedEnvironment: Send Polar-Environment exactly once with 'production' or 'sandbox'.
            ResourceNotFound: Dispute not found.
            SandboxUnavailable: Sandbox is unavailable for this operation.
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/disputes/{id}",
            path_params={
                "id": id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = await self.client.send_request(request)
        method_errors = {
            400: InvalidRequestedEnvironment,
            404: ResourceNotFound,
            409: SandboxUnavailable,
            422: HTTPValidationError,
        }
        return parse_response_json(response, Dispute, method_errors)
