import type { ClientBase, RequestOptions } from "../../../base";
import type { NoConfig, References } from "../../../references";
import type {
  CustomerFiscalInvoice,
  Extension,
  FiscalDownload,
  FiscalRecipient,
  FiscalStatus,
  ListResourceCustomerFiscalInvoice,
} from "../../models";

import { HTTPValidationError, ResourceNotFound } from "../../errors";
import { createBenefitGrantsService } from "./benefit_grants";
import { createCustomerMetersService } from "./customer_meters";
import { createCustomerSessionService } from "./customer_session";
import { createCustomersService } from "./customers";
import { createDownloadablesService } from "./downloadables";
import { createLicenseKeysService } from "./license_keys";
import { createMembersService } from "./members";
import { createOrdersService } from "./orders";
import { createOrganizationsService } from "./organizations";
import { createSeatsService } from "./seats";
import { createSubscriptionsService } from "./subscriptions";

export const listFiscalInvoicesCustomerPortal = (client: ClientBase) => {
  /**
   *
   * @param query - Query parameters
   * @param requestOptions - Request options
   * @returns {ListResourceCustomerFiscalInvoice}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {HTTPValidationError} Validation Error
   */
  return async (
    query?: {
      organization_id?: string | null;
      customer_id?: string | null;
      order_id?: string | null;
      subscription_id?: string | null;
      competence?: string | null;
      status?: FiscalStatus | null;
      page?: number;
      limit?: number;
    },
    requestOptions?: RequestOptions,
  ): Promise<ListResourceCustomerFiscalInvoice> => {
    const pathParams = {};
    const queryParams = {
      organization_id: query?.organization_id,
      customer_id: query?.customer_id,
      order_id: query?.order_id,
      subscription_id: query?.subscription_id,
      competence: query?.competence,
      status: query?.status,
      page: query?.page ?? 1,
      limit: query?.limit ?? 10,
    };
    const request = client.buildRequest(
      "GET",
      "/v1/customer-portal/fiscal/",
      pathParams,
      queryParams,
      undefined,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<ListResourceCustomerFiscalInvoice>(response, "json", {
      422: HTTPValidationError,
    });
  };
};
/**
 *
 * @param query - Query parameters
 * @param requestOptions - Request options
 * @returns {AsyncGenerator<CustomerFiscalInvoice>} A generator that yields items of type CustomerFiscalInvoice.
 * @throws {PolarNetworkError} When a network error occurs
 * @throws {PolarRateLimitError} When the rate limit is exceeded
 * @throws {PolarServerError} When the server returns a 5xx error
 * @throws {HTTPValidationError} Validation Error
 */
export const iterListFiscalInvoicesCustomerPortal = (client: ClientBase) => {
  return async function* (
    query?: {
      organization_id?: string | null;
      customer_id?: string | null;
      order_id?: string | null;
      subscription_id?: string | null;
      competence?: string | null;
      status?: FiscalStatus | null;
      page?: number;
      limit?: number;
    },
    requestOptions?: RequestOptions,
  ): AsyncGenerator<CustomerFiscalInvoice> {
    let page: number;
    page = query?.page ?? 1;
    let limit: number | undefined;
    limit = query?.limit;

    while (true) {
      const response = await listFiscalInvoicesCustomerPortal(client)(
        { ...query, page, limit },
        requestOptions,
      );
      for (const item of response.items) {
        yield item;
      }
      if (page >= response.pagination.max_page) {
        break;
      }
      page++;
    }
  };
};
export const downloadFiscalInvoiceCustomerPortal = (client: ClientBase) => {
  /**
   *
   * @param document_id
   * @param extension
   * @param requestOptions - Request options
   * @returns {FiscalDownload}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {ResourceNotFound} Not Found
   * @throws {HTTPValidationError} Validation Error
   */
  return async (
    document_id: string,
    extension: Extension,
    requestOptions?: RequestOptions,
  ): Promise<FiscalDownload> => {
    const pathParams = {
      document_id: document_id,
      extension: extension,
    };
    const queryParams = {};
    const request = client.buildRequest(
      "GET",
      "/v1/customer-portal/fiscal/{document_id}/{extension}",
      pathParams,
      queryParams,
      undefined,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<FiscalDownload>(response, "json", {
      404: ResourceNotFound,
      422: HTTPValidationError,
    });
  };
};
export const updateFiscalRecipientCustomerPortal = (client: ClientBase) => {
  /**
   *
   * @param subscription_id
   * @param body - Request body
   * @param requestOptions - Request options
   * @returns {void}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {ResourceNotFound} Not Found
   * @throws {HTTPValidationError} Validation Error
   */
  return async (
    subscription_id: string,
    body: FiscalRecipient,
    requestOptions?: RequestOptions,
  ): Promise<void> => {
    const pathParams = {
      subscription_id: subscription_id,
    };
    const queryParams = {};
    const request = client.buildRequest(
      "PUT",
      "/v1/customer-portal/fiscal/subscriptions/{subscription_id}/recipient",
      pathParams,
      queryParams,
      body,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<void>(response, "none", {
      404: ResourceNotFound,
      422: HTTPValidationError,
    });
  };
};

export function createCustomerPortalService<R extends References = NoConfig>(client: ClientBase) {
  return {
    listFiscalInvoices: listFiscalInvoicesCustomerPortal(client),
    downloadFiscalInvoice: downloadFiscalInvoiceCustomerPortal(client),
    updateFiscalRecipient: updateFiscalRecipientCustomerPortal(client),
    iterListFiscalInvoices: iterListFiscalInvoicesCustomerPortal(client),
    benefitGrants: createBenefitGrantsService(client),
    customers: createCustomersService(client),
    customerMeters: createCustomerMetersService(client),
    seats: createSeatsService(client),
    customerSession: createCustomerSessionService(client),
    downloadables: createDownloadablesService(client),
    licenseKeys: createLicenseKeysService<R>(client),
    members: createMembersService(client),
    orders: createOrdersService(client),
    organizations: createOrganizationsService(client),
    subscriptions: createSubscriptionsService(client),
  };
}

export type CustomerPortal<R extends References = NoConfig> = ReturnType<
  typeof createCustomerPortalService<R>
>;
