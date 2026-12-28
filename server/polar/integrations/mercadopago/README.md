# Mercado Pago card adapter

Phase 1 of Issue ([#29](https://github.com/wura-io/polar/issues/29)), native
card purchases and subscriptions. This package is not registered with Polar.
It submits one online order at a time to the seller's account. It does not
schedule payments, create gateway subscriptions, split proceeds or grant access.

## Account and browser boundary

- Build `Credentials` on the server for the original seller, application and
  environment. Use one client per binding. `verify_account()` checks `/users/me`
  for the expected seller, Brazilian site (`MLB`) and `test_user` tag in test
  mode. The adapter also checks the application ID on returned orders. The
  account read alone does **not** verify the application, public key, webhook
  secret or permission to charge without CVV.
- [Test credentials](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/resources/credentials)
  can also start with `APP_USR`. Use the **Test** selector and the corresponding
  test seller ID, not a prefix check. The browser token's `live_mode` flag
  alone does not identify a test seller either.
- Initialize [MercadoPago.js Fields](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/payment-integration/websites/cards)
  with the corresponding public key. Send only `{"token": "<token.id>",
  "payment_method_id": "visa"}` to `CardToken` after `mp.fields.createCardToken`.
  Use a fresh token per purchase (single use, valid for seven days). Never
  forward PAN or CVV to Polar. Never log token payloads, validation inputs,
  provider responses or authorization headers. The seller, amount, currency,
  consent record and reusable identifiers come from trusted server state.

## Dispatch and recovery

Persist an immutable `Attempt` **before** dispatch. Its UUID is both the
`X-Idempotency-Key` and `external_reference`. `created_at` is the time of
the dispatch claim, not subscription creation. Supply positive integer BRL
centavos, `currency="brl"` and a supported credit card brand. `charge` uses
one installment, a browser token and the checkout email.

For HTTP 402, the client retrieves the order by `data.id` if available.
Without an ID, on a lost or invalid response or on an idempotency conflict,
the client performs a read-only
[search](https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api/search-order/get)
by reference from five minutes before the claim through one day after it.
Exactly one result is required. `reconcile` reads that order, or a known
order ID, from the original account. No second debit is sent.

Only `State.paid` indicates full capture: both order and payment must be
`processed/accredited`, with matching requested and paid amounts. Orders
returns `currency` on the order; the adapter requires `BRA` and `BRL` and
rejects a conflicting `currency_id` when present.
An authorization, challenge, pending review, reversal or unknown state is
not a successful payment. Preserve the provider's transaction `status_detail`
for decline handling.

After `UncertainPayment`, a crash or an inconclusive read, **only call
`reconcile`**. Keep the original lock, retry reads with bounded backoff and
escalate missing, multiple or conflicting results. A new call to `charge`
is a dispatch, not a recovery operation. The stateless adapter cannot enforce
durable exclusion across workers. Do not assume an idempotency retention time.

## Recurring credit cards

[Commercial approval](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments/prerequisites)
is required. Submit the application ID to Mercado Pago. Confirm coverage for
each Brazilian seller, environment and connected-account model before setting
`automatic_payments_enabled=True` on that binding. It defaults to false.
There is no inferred entitlement from a successful purchase.

1. After recording buyer consent, call `create_customer`. A duplicate email
   is accepted only with the provider's `101` response and customer ID.
2. For the [first payment](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/register-first-payment),
   set `attempt.recurring=RecurringCard(customer=customer)` at construction.
   Call `charge` with consent and the fresh token. The customer-initiated
   order requests storage. Keep the approved order's `profile_id` with its
   original customer and account, **not** the token. A missing profile does
   not justify a second first payment.
3. Profile creation is asynchronous (about 25 seconds per the guide). On
   `payment_profile.updated`, read `get_profile` for the bound customer.
   Do not enable renewal until ready. No standalone trial setup is wired.
4. For each Polar invoice, build a new attempt with the saved `RecurringCard`
   including its `profile_id`. `charge_saved` requires current consent and
   rechecks a single `READY` credit card with no profile retry window.
   [MIT via Orders](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/process-recurring-payments)
   uses `automatic`, `stored_credential.payment_initiator=merchant`,
   `reason=recurring` and `first_payment=false`. No CVV, token, schedule or
   retry count is sent. The [profile guide](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/manage-profiles)
   discontinues `sequence_control`; the adapter never sends it and rejects
   legacy manual profiles. Confirm synchronous MIT without provider retries
   with Mercado Pago before rollout.

## Notifications and validation

Pass the original multi-value headers, query parameters, body and the bound
application secret to `verify_webhook` for
[orders](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/notifications/orders)
and [profiles](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/configure-notifications/profiles).
The HMAC covers the lowercased query `data.id`, request ID and timestamp, not
the JSON. The adapter requires all three and allows five minutes of clock
skew. Confirm signed profile IDs and retry timestamps on actual deliveries.
Use events only to trigger authenticated reads. Phase 2 must resolve the
binding, persist notifications before acknowledgment, deduplicate by binding,
topic, resource and version, and serialize settlement by attempt.

The unit suite uses `httpx2.MockTransport` and synthetic signatures.

### Sandbox observations (2026-12-28)

With one verified Brazilian test seller, MercadoPago.js Fields in an isolated
browser tokenized the provider's fictitious credit card. The API credited the
purchase. After deliberately discarding its successful response, the first
search returned zero results. A later search found exactly one order and a
GET verified the capture without a second POST. The `FUND` case returned
HTTP 402 with the order in `data`, confirmed as `failed/insufficient_amount`
on the payment. `CONT` returned `processing/in_process`.

Test customer creation succeeded. The initial order requesting card storage
returned HTTP 403 `action_not_allowed` for this application. No profile or
MIT was verified. Request Automatic Payments authorization before retrying.
There was no webhook secret, second seller or end-to-end Polar run.

For [sandbox validation](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/integration-test),
use fictitious `testuser{number}@testuser.com` buyers and test cards only.
Verify a lost purchase response and a single remote debit **before** MIT.
Then check approval, pending and decline, two isolated sellers, actual webhook
delivery and monthly/yearly invoices without buyer interaction. Test entities
expire after three months; an accelerated invoice is not a calendar-year test.
Polar routing, credential storage, checkout UI, durable claims, billing cycles,
cancellation, dunning and fulfillment remain phase 2 work.
