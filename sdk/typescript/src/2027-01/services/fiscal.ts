import type { ClientBase, RequestOptions } from "../../base";
import type {
  Extension,
  FiscalDownload,
  FiscalInvoice,
  FiscalStatus,
  ListResourceFiscalInvoice,
} from "../models";

import {
  HTTPValidationError,
  InvalidRequestedEnvironment,
  ResourceNotFound,
  SandboxUnavailable,
} from "../errors";

export const listInvoicesFiscal = (client: ClientBase) => {
  /**
   * **Scopes**: `orders:read`
   *
   * @param query - Query parameters
   * @param requestOptions - Request options
   * @returns {ListResourceFiscalInvoice}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {InvalidRequestedEnvironment} Send Polar-Environment exactly once with 'production' or 'sandbox'.
   * @throws {SandboxUnavailable} Sandbox is unavailable for this operation.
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
  ): Promise<ListResourceFiscalInvoice> => {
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
    const request = client.buildRequest("GET", "/v1/fiscal/", pathParams, queryParams, undefined);
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<ListResourceFiscalInvoice>(response, "json", {
      400: InvalidRequestedEnvironment,
      409: SandboxUnavailable,
      422: HTTPValidationError,
    });
  };
};
/**
 * **Scopes**: `orders:read`
 *
 * @param query - Query parameters
 * @param requestOptions - Request options
 * @returns {AsyncGenerator<FiscalInvoice>} A generator that yields items of type FiscalInvoice.
 * @throws {PolarNetworkError} When a network error occurs
 * @throws {PolarRateLimitError} When the rate limit is exceeded
 * @throws {PolarServerError} When the server returns a 5xx error
 * @throws {InvalidRequestedEnvironment} Send Polar-Environment exactly once with 'production' or 'sandbox'.
 * @throws {SandboxUnavailable} Sandbox is unavailable for this operation.
 * @throws {HTTPValidationError} Validation Error
 */
export const iterListInvoicesFiscal = (client: ClientBase) => {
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
  ): AsyncGenerator<FiscalInvoice> {
    let page: number;
    page = query?.page ?? 1;
    let limit: number | undefined;
    limit = query?.limit;

    while (true) {
      const response = await listInvoicesFiscal(client)({ ...query, page, limit }, requestOptions);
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
export const getInvoiceFiscal = (client: ClientBase) => {
  /**
   * **Scopes**: `orders:read`
   *
   * @param document_id
   * @param requestOptions - Request options
   * @returns {FiscalInvoice}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {InvalidRequestedEnvironment} Send Polar-Environment exactly once with 'production' or 'sandbox'.
   * @throws {ResourceNotFound} Not Found
   * @throws {SandboxUnavailable} Sandbox is unavailable for this operation.
   * @throws {HTTPValidationError} Validation Error
   */
  return async (document_id: string, requestOptions?: RequestOptions): Promise<FiscalInvoice> => {
    const pathParams = {
      document_id: document_id,
    };
    const queryParams = {};
    const request = client.buildRequest(
      "GET",
      "/v1/fiscal/{document_id}",
      pathParams,
      queryParams,
      undefined,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<FiscalInvoice>(response, "json", {
      400: InvalidRequestedEnvironment,
      404: ResourceNotFound,
      409: SandboxUnavailable,
      422: HTTPValidationError,
    });
  };
};
export const downloadInvoiceFiscal = (client: ClientBase) => {
  /**
   * **Scopes**: `orders:read`
   *
   * @param document_id
   * @param extension
   * @param requestOptions - Request options
   * @returns {FiscalDownload}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {InvalidRequestedEnvironment} Send Polar-Environment exactly once with 'production' or 'sandbox'.
   * @throws {ResourceNotFound} Not Found
   * @throws {SandboxUnavailable} Sandbox is unavailable for this operation.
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
      "/v1/fiscal/{document_id}/{extension}",
      pathParams,
      queryParams,
      undefined,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<FiscalDownload>(response, "json", {
      400: InvalidRequestedEnvironment,
      404: ResourceNotFound,
      409: SandboxUnavailable,
      422: HTTPValidationError,
    });
  };
};

export function createFiscalService(client: ClientBase) {
  return {
    listInvoices: listInvoicesFiscal(client),
    getInvoice: getInvoiceFiscal(client),
    downloadInvoice: downloadInvoiceFiscal(client),
    iterListInvoices: iterListInvoicesFiscal(client),
  };
}

export type Fiscal = ReturnType<typeof createFiscalService>;
