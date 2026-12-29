import type { ClientBase, RequestOptions } from "../../base";
import type {
  CustomerSession,
  CustomerSessionCustomerExternalIDCreate,
  CustomerSessionCustomerIDCreate,
} from "../models";

import {
  AmbiguousExternalCustomerID,
  HTTPValidationError,
  HostedPortalUnavailable,
  InvalidRequestedEnvironment,
} from "../errors";

export const createCustomerSessions = (client: ClientBase) => {
  /**
   * Create a customer session.
   *
   * Pass `member_id` or `external_member_id` to create a member session for a
   * specific member of a team customer. If you omit both, Polar creates a member
   * session for the customer's owner.
   *
   * **Scopes**: `customer_sessions:write`
   *
   * @param body - Request body
   * @param requestOptions - Request options
   * @returns {CustomerSession}
   * @throws {PolarNetworkError} When a network error occurs
   * @throws {PolarRateLimitError} When the rate limit is exceeded
   * @throws {PolarServerError} When the server returns a 5xx error
   * @throws {InvalidRequestedEnvironment} Send Polar-Environment exactly once with 'production' or 'sandbox'.
   * @throws {HostedPortalUnavailable} Hosted portal unavailable.
   * @throws {AmbiguousExternalCustomerID} The external customer ID matches customers in several accessible organizations.
   * @throws {HTTPValidationError} Validation Error
   */
  return async (
    body: CustomerSessionCustomerIDCreate | CustomerSessionCustomerExternalIDCreate,
    requestOptions?: RequestOptions,
  ): Promise<CustomerSession> => {
    const pathParams = {};
    const queryParams = {};
    const request = client.buildRequest(
      "POST",
      "/v1/customer-sessions/",
      pathParams,
      queryParams,
      body,
    );
    const response = await client.sendRequest(request, requestOptions);
    return client.parseResponse<CustomerSession>(response, "json", {
      400: InvalidRequestedEnvironment,
      403: HostedPortalUnavailable,
      409: AmbiguousExternalCustomerID,
      422: HTTPValidationError,
    });
  };
};

export function createCustomerSessionsService(client: ClientBase) {
  return {
    create: createCustomerSessions(client),
  };
}

export type CustomerSessions = ReturnType<typeof createCustomerSessionsService>;
