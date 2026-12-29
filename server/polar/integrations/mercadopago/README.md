# Mercado Pago card adapter

Issue ([#29](https://github.com/wura-io/polar/issues/29)): native BRL credit
card checkout and subscription renewals. **Production is off by default.** The organization
is the seller and receives funds directly. Polar owns pricing, invoices,
subscription cycles, dunning, fulfillment and outgoing events. Mercado Pago
executes a single Orders payment. No gateway schedule, wallet, split or payout.

## Rollout and configuration

1. Apply Alembic revisions `730893f942e0` and `a70489e1a3bc` before deploying the application.
   Start with the fork's initial schema. A database from before the removal
   of MoR isn't compatible, even if it has the same connection revision.
   The checkout FK is nullable and `NOT VALID` to avoid scanning existing
   checkouts. It enforces new writes. Validate it separately after rollout.
2. Deploy workers with `mercadopago.dispatch`, `mercadopago.reconcile`, `mercadopago.refund` and
   `mercadopago.webhook`, then deploy the API and web app. Don't enable a
   seller while older workers can still consume payment messages.
3. After the [environment rollout](../../../../adr/0018-organization-environments.md#rollout-and-rollback),
   choose **Go to Sandbox**. Open the organization's payment provider settings and enter a Brazilian test
   seller's ID, application ID, public key and application access token.
   The connection form supports the `APP_USR-<app>-...-<seller>` token
   format verified in sandbox. Test checks the account, not card acceptance.
   Adding a connection preserves the current default. Select Mercado Pago as
   the Sandbox default or send `Polar-Environment: sandbox` and
   `payment_provider: "mercadopago"` when creating a BRL checkout with
   `Polar-Version: 2027-01`. Rotation preserves the original seller and
   application. A seller cannot be reused by another organization in the same mode.
4. Configure Orders, chargebacks and payment profile notifications at
   `https://<api-host>/v1/integrations/mercadopago/webhook/<seller_id>`.
   If the seller ID matches multiple connections, append `/<connection_id>`
   to identify the connection. Ambiguous deliveries are rejected.
   Enter the signing secret in the same settings form. Omitting it preserves
   the previous secret. Without a secret the endpoint rejects deliveries;
   the worker can still reconcile via authenticated reads.
5. For subscriptions, [request automatic payment approval](#request-automatic-payment-approval)
   before enabling the seller in Polar. One-time payments don't require this
   permission. Trial setup, plan changes and card replacement aren't enabled
   for this processor.

### Production gates

Deploy the updated API, workers and checkout UI before enabling production.
Never reuse sandbox credentials or migrate a sandbox connection to production.
Use the same JSON arrays of `"application_id:seller_id"` pairs on the API
and workers. Both production lists default to empty:

- `POLAR_MERCADOPAGO_PRODUCTION_SELLERS` allows connecting a Brazilian live
  seller and dispatching payments on that connection. Test checks `/users/me`
  without dispatching. In production the seller must not have the `test_user` tag.
- `POLAR_MERCADOPAGO_PRODUCTION_AUTOMATIC_PAYMENTS` additionally allows
  recurring charges for commercially approved pairs already on the first list.
  The sandbox list never enables production debits.

Removing a pair from the first list blocks new submissions, not authenticated
reads. An active connection stays selected for BRL; a blocked checkout must
not charge another processor. Use BRL as the organization's default currency
or specify `currency=brl` for BRL-only Checkout Links.

The seller sets the final price and handles taxes. Polar does not calculate
tax on these purchases or renewals. The PDF identifies the organization as
seller and is a commercial record, not a tax invoice.

Disabling a connection prevents new charges, including renewals. It does
not migrate subscriptions or prevent reconciliation of submitted payments.
Keep workers and credentials available until all open attempts are resolved.
Never roll back by dropping historical billing data.

## Data and trust boundaries

Only users with organization management permission can configure credentials.
The checkout receives the public key and a capability flag, not the access
token, webhook secret, saved profile or seller credentials. The hosted
fields send the card data directly to Mercado Pago. The cardholder's CPF is
used by the browser SDK and isn't added to the Polar confirmation payload.
Use API version `2027-01` for direct client confirmation; the hosted checkout
selects the processor without gateway logic in the merchant application.

`mercadopago_connections` encrypts credentials using Polar's key provider.
`mercadopago_charges` binds a payment to a connection and Polar customer.
The provider customer and order IDs support reconciliation. Card tokens
and reusable profiles are encrypted with the payment, connection and
customer IDs as context. Profile events carry a connection-scoped digest
instead of the profile ID. Background jobs receive only local IDs.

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

The worker commits `claimed_at` and clears the encrypted card token in an
independent transaction **before** dispatch. Replayed jobs only read the
provider. A crash between that commit and the POST can leave no remote
record. Escalate this case rather than assuming a failed payment. To
recheck a pending payment, enqueue `mercadopago.reconcile` with its Polar
payment UUID. Do not clear the claim or release the invoice lock manually.

The persisted payment UUID is both the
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

## Refunds

Use the order's refund action or `POST /v1/refunds/`. Enter a positive amount
in BRL centavos in the API. You can refund part of the purchase, the entire
purchase or the remaining amount. On API version `2027-01`, send a new UUIDv4
as `idempotency_key` for each refund. Reuse it with the same order and body
on retries. A different body with the same key returns HTTP 409. Without a
key, a new request after completion is a new refund.

HTTP 201 acknowledges the request, not settlement. Check the refund status.
Polar locks the order, allows one pending refund per payment and sends the
refund UUID as `X-Idempotency-Key` to the original seller's
[Orders endpoint](https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api/refund-order/post).
The worker persists its claim before sending the request. After a timeout
or crash, replay `mercadopago.refund` with the local refund UUID. A claimed
request only reads the order. Do not clear the claim or submit a second refund.

Orders doesn't return the idempotency key in its refund history. If the POST
response was lost, Polar matches a single new processed refund for that
transaction and amount. Avoid simultaneous manual refunds in Mercado Pago.
If there is no match or multiple matches, verify the history with the seller
before taking action. Polar also imports completed external refunds by ID.
Refunding a subscription invoice does not cancel the subscription.

## Chargebacks

An authenticated [order notification](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/payment-management/chargebacks/notifications)
triggers a fresh read of the seller's order. Polar matches the payment and
uses the order's `case_id` to [read the case](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/payment-management/chargebacks/management)
with the seller's `X-Caller-Id`. To reconcile a missed notification, enqueue
`mercadopago.reconcile` with the local payment UUID. This does not issue a refund.

- `coverage_applied: null` means unresolved. `documentation_status: pending`
  maps to `needs_response`; otherwise the dispute is `under_review`.
  Respond directly in Mercado Pago by the provider deadline. Polar doesn't
  submit evidence or accept a dispute for the seller.
- `coverage_applied: false` means lost. Polar records the loss, revokes
  one-time access or ends the subscription immediately.
- `coverage_applied: true` means won. One-time access remains. An active
  subscription ends after its paid period. A later recovery of a loss
  updates net sales but doesn't reactivate previously revoked access.

Only a won dispute allows new refunds. A chargeback isn't a second refund.
Polar records sales and adjustments, not provider settlement or payouts.

## Recurring credit cards

### Request automatic payment approval

Mercado Pago must [authorize the application for payments without CVV](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments/prerequisites).
Neither a successful one-time purchase nor a `READY` payment profile proves
permission to debit. Polar's settings cannot grant this permission.

Send this request privately to your Mercado Pago commercial or integration
contact. Replace the placeholders and omit the last line if there's no failed
attempt. Never send access tokens, webhook secrets, card data or buyer details.

```text
Please enable Automatic Payments via the Orders API for Brazil (BRL).
Application ID: <application_id>
Seller ID: <seller_id>
Environment: <test or production>

We need two flows on POST /v1/orders:
1. An initial payment with CVV and buyer consent to save the card
   (stored_credential.store_payment_method=true, reason=recurring).
2. Merchant-initiated renewals (MIT) without CVV, using payment_profile_id,
   payment_initiator=merchant, reason=recurring and processing_mode=automatic.

The seller receives funds directly. Polar schedules billing and retries,
without /preapproval or a Mercado Pago schedule. Can you confirm both
permissions for this application and environment?
Observed error: HTTP 403 action_not_allowed. X-Request-Id: <request_id>
```

For `403 action_not_allowed`, use `payment.processor_metadata.request_id`
when available. This is an application permission error, not a buyer card
decline. Don't switch processors or retry the purchase as a one-time charge.

### Verify approval in sandbox

1. After Mercado Pago confirms permission for the test application and seller,
   set `POLAR_MERCADOPAGO_SANDBOX_AUTOMATIC_PAYMENTS='["<application_id>:<seller_id>"]'`
   on both the API and workers. Replace the placeholders, keep other approved
   pairs and restart both processes. The default is `[]`.
2. Start a **new** fixed-price BRL monthly or yearly checkout. Confirm that
   the buyer can consent to renewals. Use a test card for the initial purchase.
3. Verify the first payment is `processed/accredited` and the profile becomes
   `READY`. Let Polar issue a renewal invoice. Verify a single accredited
   payment for that invoice without another card token, CVV or buyer action.
4. Confirm production approval separately before changing either
   [production list](#production-gates). If authorization fails, remove the
   affected pair from the automatic payments list and keep reconciliation active.

### Payment flow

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
Events only trigger authenticated reads. Polar persists notifications before
acknowledgment, deduplicates by connection, topic, resource and version,
and serializes settlement by attempt.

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
returned HTTP 403 `action_not_allowed`. In a separate test, the
[registration without a purchase](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/register-future-payment)
returned 201. A GET confirmed one `READY` credit card, `AUTO` sequencing and
no retry window. A first merchant-initiated recurring order using that profile
also returned 403 `action_not_allowed`. Searches by the two external references
found no orders. No automatic debit or subsequent renewal was verified.

Two captured sandbox orders were linked to an isolated PostgreSQL test database
with the fork schema. The Polar refunds API and worker ran against the real
gateway with local job dispatch. Orders confirmed BRL 2.01 plus BRL 8.00 on
one purchase and a single BRL 10.01 refund on the other. Authenticated reads
confirmed the amounts, and retries returned the same local refunds. This
didn't test the refund UI or delivery of a refund webhook.

The seller's sandbox chargeback search returned no cases. Signed notifications,
evidence deadlines, decisions, recovery and subscription effects were tested
with simulated provider responses only. No real chargeback was verified.

The native Polar checkout was also exercised through the dashboard, browser,
API, worker and PostgreSQL with that test seller. Two purchases were credited,
one was declined and one remained in processing. A mobile double click produced
one accredited payment and one benefit grant on the product with a benefit.
The invoice and receipt showed the organization as seller. Searching by
reference and fetching the matching order verified all three states without
another debit. Binding the same seller to another organization returned 409.

### Signed sandbox notifications

Mercado Pago delivered signed `order` notifications through Tailscale Funnel
for approved and declined checkouts. Polar returned HTTP 200. The declined
checkout produced no paid order. The `CONT` test card stayed `processing/in_process`
without an observed notification or fulfillment.

To isolate webhook settlement, a sandbox harness claimed two new Polar payment
attempts and submitted each order once instead of running the normal dispatch
job. Only the webhook worker applied the results:

- With [manual capture](https://www.mercadopago.com.br/developers/pt/docs/checkout-api-orders/payment-management/reserve-capture-cancel),
  version 1 linked the authorized order (`action_required/waiting_capture`)
  and left the payment pending. After capture, version 2 settled the payment.
- With `capture_mode=automatic_async`, the API immediately returned
  `processed/accredited`. The notification settled the pending Polar payment.

Each attempt produced one payment, one order and one `order.paid` event.
Locally signed replays in reverse version order left both `handled_at` values
unchanged. Invalid and expired signatures returned HTTP 401. These tests
didn't change Polar's default capture mode or verify a provider retry.

Standalone profile creation and adding a second test card returned HTTP 201.
An authenticated read confirmed both cards were `READY`. No `payment_profile`
delivery was observed. A separate profile description update returned HTTP 403.
Verify the test application subscribes to **Perfil de Pagamento** and check
its delivery history before attributing a missing notification to Polar.
No live or second test seller was used.

For [sandbox validation](https://www.mercadopago.com.br/developers/pt/docs/automatic-payments-orders/integration-test),
use fictitious `testuser{number}@testuser.com` buyers and test cards only.
Verify a lost purchase response and a single remote debit **before** MIT.
Then check approval, pending and decline, two isolated sellers, actual webhook
delivery and monthly/yearly invoices without buyer interaction. Test entities
expire after three months; an accelerated invoice is not a calendar-year test.
The local Polar integration tests use PostgreSQL, real billing services and
simulated Mercado Pago responses. Passing them does not establish commercial
authorization, real webhook delivery or end-to-end sandbox acceptance.
