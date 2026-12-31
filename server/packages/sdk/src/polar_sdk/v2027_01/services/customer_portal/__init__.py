from __future__ import annotations

import typing

from polar_sdk.base import (
    AsyncServiceBase,
    BusinessEnvironment,
    RequestTimeout,
    SyncServiceBase,
    parse_response_json,
    parse_response_none,
)
from polar_sdk.v2027_01.errors import (
    HTTPValidationError,
    ResourceNotFound,
)
from polar_sdk.v2027_01.inputs import (
    FiscalRecipient,
)
from polar_sdk.v2027_01.literals import (
    Extension,
    FiscalStatus,
)
from polar_sdk.v2027_01.outputs import (
    CustomerFiscalInvoice,
    FiscalDownload,
    ListResourceCustomerFiscalInvoice,
)

from .benefit_grants import BenefitGrantsAsync, BenefitGrantsSync
from .customer_meters import CustomerMetersAsync, CustomerMetersSync
from .customer_session import CustomerSessionAsync, CustomerSessionSync
from .customers import CustomersAsync, CustomersSync
from .downloadables import DownloadablesAsync, DownloadablesSync
from .license_keys import LicenseKeysAsync, LicenseKeysSync
from .members import MembersAsync, MembersSync
from .orders import OrdersAsync, OrdersSync
from .organizations import OrganizationsAsync, OrganizationsSync
from .seats import SeatsAsync, SeatsSync
from .subscriptions import SubscriptionsAsync, SubscriptionsSync


class CustomerPortalSync(SyncServiceBase):
    benefit_grants: BenefitGrantsSync
    customers: CustomersSync
    customer_meters: CustomerMetersSync
    seats: SeatsSync
    customer_session: CustomerSessionSync
    downloadables: DownloadablesSync
    license_keys: LicenseKeysSync
    members: MembersSync
    orders: OrdersSync
    organizations: OrganizationsSync
    subscriptions: SubscriptionsSync

    def __init__(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        super().__init__(*args, **kwargs)
        self.benefit_grants = BenefitGrantsSync.from_service(self)
        self.customers = CustomersSync.from_service(self)
        self.customer_meters = CustomerMetersSync.from_service(self)
        self.seats = SeatsSync.from_service(self)
        self.customer_session = CustomerSessionSync.from_service(self)
        self.downloadables = DownloadablesSync.from_service(self)
        self.license_keys = LicenseKeysSync.from_service(self)
        self.members = MembersSync.from_service(self)
        self.orders = OrdersSync.from_service(self)
        self.organizations = OrganizationsSync.from_service(self)
        self.subscriptions = SubscriptionsSync.from_service(self)

    def list_fiscal_invoices(
        self,
        *,
        organization_id: str | None = None,
        customer_id: str | None = None,
        order_id: str | None = None,
        subscription_id: str | None = None,
        competence: str | None = None,
        status: FiscalStatus | None = None,
        page: int = 1,
        limit: int = 10,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceCustomerFiscalInvoice:
        """
        Args:
            organization_id:
            customer_id:
            order_id:
            subscription_id:
            competence:
            status:
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/customer-portal/fiscal/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "customer_id": customer_id,
                "order_id": order_id,
                "subscription_id": subscription_id,
                "competence": competence,
                "status": status,
                "page": page,
                "limit": limit,
            },
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = self.client.send_request(request)
        method_errors = {
            422: HTTPValidationError,
        }
        return parse_response_json(
            response, ListResourceCustomerFiscalInvoice, method_errors
        )

    def iter_list_fiscal_invoices(
        self,
        *,
        organization_id: str | None = None,
        customer_id: str | None = None,
        order_id: str | None = None,
        subscription_id: str | None = None,
        competence: str | None = None,
        status: FiscalStatus | None = None,
        page: int = 1,
        limit: int = 10,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.Generator[CustomerFiscalInvoice, None, None]:
        """
        Args:
            organization_id:
            customer_id:
            order_id:
            subscription_id:
            competence:
            status:
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            A generator that yields items of type CustomerFiscalInvoice.

        Raises:
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        while True:
            response = self.list_fiscal_invoices(
                organization_id=organization_id,
                customer_id=customer_id,
                order_id=order_id,
                subscription_id=subscription_id,
                competence=competence,
                status=status,
                page=page,
                limit=limit,
                request_timeout=request_timeout,
                request_access_token=request_access_token,
                request_environment=request_environment,
            )
            yield from response.items
            if page >= response.pagination.max_page:
                break
            page += 1

    def download_fiscal_invoice(
        self,
        document_id: str,
        extension: Extension,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> FiscalDownload:
        """
        Args:
            document_id:
            extension:
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            ResourceNotFound: Not Found
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/customer-portal/fiscal/{document_id}/{extension}",
            path_params={
                "document_id": document_id,
                "extension": extension,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = self.client.send_request(request)
        method_errors = {
            404: ResourceNotFound,
            422: HTTPValidationError,
        }
        return parse_response_json(response, FiscalDownload, method_errors)

    def update_fiscal_recipient(
        self,
        subscription_id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
        **kwargs: typing.Unpack[FiscalRecipient],
    ) -> None:
        """
        Args:
            subscription_id:
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.

            **kwargs: Request body parameters

        Raises:
            ResourceNotFound: Not Found
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="PUT",
            url="/v1/customer-portal/fiscal/subscriptions/{subscription_id}/recipient",
            path_params={
                "subscription_id": subscription_id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
            body=kwargs,
        )
        response = self.client.send_request(request)
        method_errors = {
            404: ResourceNotFound,
            422: HTTPValidationError,
        }
        return parse_response_none(response, method_errors)


class CustomerPortalAsync(AsyncServiceBase):
    benefit_grants: BenefitGrantsAsync
    customers: CustomersAsync
    customer_meters: CustomerMetersAsync
    seats: SeatsAsync
    customer_session: CustomerSessionAsync
    downloadables: DownloadablesAsync
    license_keys: LicenseKeysAsync
    members: MembersAsync
    orders: OrdersAsync
    organizations: OrganizationsAsync
    subscriptions: SubscriptionsAsync

    def __init__(self, *args: typing.Any, **kwargs: typing.Any) -> None:
        super().__init__(*args, **kwargs)
        self.benefit_grants = BenefitGrantsAsync.from_service(self)
        self.customers = CustomersAsync.from_service(self)
        self.customer_meters = CustomerMetersAsync.from_service(self)
        self.seats = SeatsAsync.from_service(self)
        self.customer_session = CustomerSessionAsync.from_service(self)
        self.downloadables = DownloadablesAsync.from_service(self)
        self.license_keys = LicenseKeysAsync.from_service(self)
        self.members = MembersAsync.from_service(self)
        self.orders = OrdersAsync.from_service(self)
        self.organizations = OrganizationsAsync.from_service(self)
        self.subscriptions = SubscriptionsAsync.from_service(self)

    async def list_fiscal_invoices(
        self,
        *,
        organization_id: str | None = None,
        customer_id: str | None = None,
        order_id: str | None = None,
        subscription_id: str | None = None,
        competence: str | None = None,
        status: FiscalStatus | None = None,
        page: int = 1,
        limit: int = 10,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> ListResourceCustomerFiscalInvoice:
        """
        Args:
            organization_id:
            customer_id:
            order_id:
            subscription_id:
            competence:
            status:
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/customer-portal/fiscal/",
            path_params={},
            query_params={
                "organization_id": organization_id,
                "customer_id": customer_id,
                "order_id": order_id,
                "subscription_id": subscription_id,
                "competence": competence,
                "status": status,
                "page": page,
                "limit": limit,
            },
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = await self.client.send_request(request)
        method_errors = {
            422: HTTPValidationError,
        }
        return parse_response_json(
            response, ListResourceCustomerFiscalInvoice, method_errors
        )

    async def iter_list_fiscal_invoices(
        self,
        *,
        organization_id: str | None = None,
        customer_id: str | None = None,
        order_id: str | None = None,
        subscription_id: str | None = None,
        competence: str | None = None,
        status: FiscalStatus | None = None,
        page: int = 1,
        limit: int = 10,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> typing.AsyncGenerator[CustomerFiscalInvoice, None]:
        """
        Args:
            organization_id:
            customer_id:
            order_id:
            subscription_id:
            competence:
            status:
            page: Page number, defaults to 1.
            limit: Size of a page, defaults to 10. Maximum is 100.
            request_timeout: Timeout override for each request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for each request.
            request_environment: Select business data for each request without changing the API URL.


        Returns:
            An async generator that yields items of type CustomerFiscalInvoice.

        Raises:
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        while True:
            response = await self.list_fiscal_invoices(
                organization_id=organization_id,
                customer_id=customer_id,
                order_id=order_id,
                subscription_id=subscription_id,
                competence=competence,
                status=status,
                page=page,
                limit=limit,
                request_timeout=request_timeout,
                request_access_token=request_access_token,
                request_environment=request_environment,
            )
            for item in response.items:
                yield item
            if page >= response.pagination.max_page:
                break
            page += 1

    async def download_fiscal_invoice(
        self,
        document_id: str,
        extension: Extension,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
    ) -> FiscalDownload:
        """
        Args:
            document_id:
            extension:
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.


        Raises:
            ResourceNotFound: Not Found
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="GET",
            url="/v1/customer-portal/fiscal/{document_id}/{extension}",
            path_params={
                "document_id": document_id,
                "extension": extension,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
        )
        response = await self.client.send_request(request)
        method_errors = {
            404: ResourceNotFound,
            422: HTTPValidationError,
        }
        return parse_response_json(response, FiscalDownload, method_errors)

    async def update_fiscal_recipient(
        self,
        subscription_id: str,
        *,
        request_timeout: RequestTimeout | None = None,
        request_access_token: str | None = None,
        request_environment: BusinessEnvironment | None = None,
        **kwargs: typing.Unpack[FiscalRecipient],
    ) -> None:
        """
        Args:
            subscription_id:
            request_timeout: Timeout override for this request, in seconds or as an HTTPX or HTTPX2 Timeout instance.
            request_access_token: Access token override for this request.
            request_environment: Select business data for this request without changing the API URL.

            **kwargs: Request body parameters

        Raises:
            ResourceNotFound: Not Found
            HTTPValidationError: Validation Error
            PolarNetworkError: Raised when a network error occurs while making the request.
            PolarRateLimitError: Raised when the rate limit is exceeded.
            PolarServerError: Raised when the server returns a 5xx error response.
        """
        request = self.client.build_request(
            method="PUT",
            url="/v1/customer-portal/fiscal/subscriptions/{subscription_id}/recipient",
            path_params={
                "subscription_id": subscription_id,
            },
            query_params={},
            request_timeout=request_timeout,
            request_access_token=request_access_token,
            request_environment=request_environment,
            body=kwargs,
        )
        response = await self.client.send_request(request)
        method_errors = {
            404: ResourceNotFound,
            422: HTTPValidationError,
        }
        return parse_response_none(response, method_errors)
