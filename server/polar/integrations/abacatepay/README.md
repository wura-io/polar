# AbacatePay transparent cards

Issue ([#30](https://github.com/wura-io/polar/issues/30)) connects the
organization's own AbacatePay store to Polar checkout. The merchant receives the funds. Polar supplies
the final BRL amount (integer cents, minimum 100) and decides when to charge.
There is no gateway subscription, schedule, split or fallback account.

## Test the integration

1. Follow the [environment rollout](../../../../adr/0018-organization-environments.md#rollout-and-rollback).
   Choose **Go to Sandbox** in the dashboard. Before enabling a store, verify
   the API, web checkout and workers are updated and the workers recognize
   `abacatepay.initial_payment`, `abacatepay.renewal`, `abacatepay.webhook`
   and `abacatepay.refund`.
   Use the same encryption key on the API and workers (`POLAR_AWS_KMS_KEY_ID`
   in sandbox and production, `POLAR_ENCRYPTION_LOCAL_KEY` in development).
2. In the organization's payment provider settings, connect AbacatePay with
   the test API and public keys from **the same store**. Use a separate webhook
   secret (32-255 printable ASCII characters without spaces). Test API access,
   then save. The test does not verify the public key or enable card payments.
3. Register the displayed, connection-specific webhook URL in that store.
   Subscribe to `transparent.completed`, `transparent.refunded`,
   `transparent.disputed` and `transparent.lost`. Configure the same secret.
   Use a public HTTPS API base URL, and keep webhook secrets out of logs.
4. Open a fixed-price BRL checkout or link with a fictitious buyer. Use only
   test cards. For a paid monthly or yearly subscription, enable test renewals
   in the store settings and authorize them in checkout. Trials, metered
   prices and card setup without an initial payment are not supported.
5. A definitive card decline or invalid browser token reopens the checkout
   for a fresh token. After a renewal decline, the authenticated buyer can
   retry the **same** invoice in the portal with its saved card. This does
   not replace an invalid saved card.
   Disconnecting the store disables new debits on this connection; previously
   submitted attempts still reconcile against the original store.

The `2027-01` client confirmation accepts an `abacatepay` object with
`token`, `tax_id`, `cellphone` and `auto_renew`. A free one-time checkout uses
`abacatepay: null`. To test via the API, send `Polar-Environment: sandbox`
and `payment_provider: "abacatepay"` when creating a BRL checkout. A checkout
link uses the default provider in the environment where you created the link.

## Account and card access

Create an `AbacatePayClient` with the merchant's v2 key and the expected
`dev_mode`. Close it with `aclose()` in `finally`. Both environments use
`https://api.abacatepay.com/v2`; [the key](https://docs.abacatepay.com/pages/comecar/chaves-de-api)
selects test (`abc_dev_`) or production (`abc_prod_`).
On a production deployment, Production requires live keys and the organization's
Sandbox requires test keys. Non-production deployments require test keys.
Saving live credentials enables real BRL payments for that organization.
Do not connect a live store until AbacatePay has authorized card payments.

`verify_credentials()` reads `/stores/get` (`STORE:READ`), a page of card
history (`TRANSPARENT:READ`) and a [quote](https://docs.abacatepay.com/pages/transparents/quote)
for 100 cents (`TRANSPARENT:CREATE`). It returns the store ID and environment.
These probes do **not** prove the merchant can process a card. The documented
store response has no card activation flag. `CardAccess` defaults to disabled.
The worker checks the pinned connection before submitting a new charge.
Confirm merchant-initiated monthly and annual charges with AbacatePay separately
before enabling `off_session`. A successful quote or a saved token is not approval.

## Browser and saved cards

1. Build an immutable `Attempt` from the pinned store, Polar customer, price
   and unique attempt UUID. `renewal_consent` requires recorded authorization
   for that customer and subscription. It defaults to false.
2. Pass only `tokenization_options(...).model_dump()` to `AbacatePay.create`
   in [abacatepay.js](https://docs.abacatepay.com/pages/transparents/abacatepay-js).
   Both public keys start with `pk_`; confirm the store and environment in the
   dashboard. Mount the hosted form. Call `tokenize(customer)` on submit and
   wait for 3DS. Send only `{token}` back as `BrowserToken`, never PAN or CVV.
   `ctok_` is single-use, valid for 60 seconds and bound to the amount.
3. `charge` sends either `token` or `cardToken`, plus the customer's name,
   email, CPF/CNPJ and cellphone. The [card API](https://docs.abacatepay.com/pages/transparents/card)
   receives no coupon, fee override or installment request.
4. With consent, an approved or settled response can yield a `SavedCard`.
   If missing, call `reconcile(attempt, charge_id=charge.id)` to read
   `/transparents/get`. Never infer authorization or a token from a webhook.
   If the token is still absent, keep the payment result, block automatic
   renewal and investigate. Do not charge again to obtain a token.
5. A [saved card](https://docs.abacatepay.com/pages/pagamentos/one-click-buy)
   can pay a different amount without the buyer present. Use a **new** attempt
   for that cycle, with the same customer, store and environment. Check current
   consent and cancellation before dispatch. Never return the token to the browser.

## Lost responses and notifications

`charge(..., claim=...)` requires an atomic, durable, single-use dispatch claim
from the caller. Only the winner may return `True`, **after** committing the
claim. A replay reads the original attempt. The adapter has no database and
cannot serialize workers itself. The card API ignores `externalId` and documents
no replay-safe POST. `metadata.polarAttemptId` and `polarCustomerId` correlate
records; they do not prevent duplicate charges.

After a timeout, ambiguous response or worker crash, use only `reconcile`.
With no remote ID it scans `/transparents/list?method=CARD` from the attempt's
creation date in Sao Paulo, up to 100 pages, then fetches the unique match by
ID. An incomplete search or empty result is uncertain. Retry reads with bounded
backoff. Keep the claim and escalate unresolved cases, duplicate matches or
inconsistent facts. Never unlock or submit a replacement on absence alone.

For [webhooks](https://docs.abacatepay.com/pages/notificacoes/seguranca),
resolve the original store and secret independently of the body. Pass the
raw bytes, headers and query to `authenticate_webhook`. Redact the URL query
and headers in ingress logs. The secret authenticates the sender; the public
HMAC key checks integrity only. Persist minimal identifiers, deduplicate by
connection and delivery ID, then reconcile on the original account. Supply
the pinned charge ID when known. Never fulfill from an event name or body.

`PENDING` waits; `FAILED` and `CardDeclined` do not pay an order. `APPROVED`
is the [provider's success signal](https://docs.abacatepay.com/pages/pagamentos/cartao-de-credito);
`PAID` is settlement of the same sale. Apply success once per charge, even
when settlement is the first observation. `UNDER_DISPUTE` and `REFUNDED`
are adjustments, not new sales.

Net sales use the original checkout connection and environment. The payment
key includes the connection ID; only the raw charge ID goes to AbacatePay.
The approval or signed completion supplies the confirmation time. A later
settlement does not move the sale. Missing fees remain unknown. A lost dispute
covered by a full refund deducts the principal only once.

## Full refunds

Use **Refund order** or `POST /v1/refunds/` with the full amount paid after
discounts. Polar rejects partial returns. The original store must be
enabled and its API key needs `REFUND:CREATE`. Refunding a subscription
invoice does not cancel the subscription.

The worker verifies the charge, commits a dispatch claim and sends only
the charge ID to [`/transparents/refund`](https://docs.abacatepay.com/pages/vender/reembolsos).
Only `REFUNDED` on the verified charge completes the request. If the response
is lost, replay `abacatepay.refund` with the same Polar refund ID. A submitted
request only performs reads. Escalate unresolved requests instead of clearing
the claim. If the provider refuses a settled card refund, the request fails
and the order remains paid. Check the original store before arranging any
alternative refund through the provider.

## Verification and handoff

Run from `server/` without the shared database fixtures:

```sh
POLAR_ENV=testing POLAR_EMAIL_RENDERER_BINARY_PATH=/usr/bin/true \
  uv run pytest --confcutdir=tests/integrations/abacatepay tests/integrations/abacatepay
```

For the Polar lifecycle tests, run `uv run pytest tests/checkout/test_abacatepay.py`
with the usual PostgreSQL and Redis fixtures. They exercise encrypted attempts,
store isolation, deactivation, duplicate confirmations, lost responses, webhook
replays, adjustments, cancellation, renewal and recovery with mocked HTTP.
A separate adapter sandbox run on one store used `abacatepay.js` in
Chrome, a fictitious buyer and the prefilled test card:

1. A BRL 1.00 purchase was approved. The adapter retained no reusable token.
2. For BRL 2.00, the test discarded HTTP 200 before parsing the response and
   raised a read timeout. Listing by metadata found one match. The detail
   request recovered the approved charge and `cardToken`. Replaying the
   attempt returned the same charge without another POST.
3. After closing the browser, the recovered card paid BRL 3.00. The final
   listing showed one distinct charge per attempt, with three POSTs in total.

The Polar checkout rehearsal on one test store produced five approvals
and one decline across six distinct attempts. Monthly and yearly subscriptions
each produced two paid orders. A separate local replay used a signed fixture,
Redis, Dramatiq and a real sandbox charge lookup. Duplicate deliveries produced
one handled event, one successful payment and one paid order.

The refund worker returned the BRL 1.10 one-time purchase in the same sandbox
store. The API returned HTTP 200 (`COMPLETE`), then the charge lookup returned
`REFUNDED`. Three worker invocations produced one refund POST, one successful
Polar refund and an order with exactly 110 cents refunded.

AbacatePay [does not simulate disputes](https://docs.abacatepay.com/pages/notificacoes/webhooks).
Local tests used signed [card event examples](https://docs.abacatepay.com/pages/webhooks/events/transparent)
and simulated charge lookups. A win kept the order paid; a loss recorded
one full refund, even on replay. A separate refund event also reconciled
without sending a refund request.

In a separate end-to-end run, AbacatePay delivered `transparent.completed`
and `transparent.refunded` from its v2 sandbox to a public HTTPS tunnel.
Both requests returned HTTP 200. The worker handled both for the same
connection, attempt and charge. The BRL 1.17 purchase produced one order,
one payment and one full refund. The provider lookup confirmed `REFUNDED`.

The [browser SDK](https://docs.abacatepay.com/pages/transparents/abacatepay-js)
skips issuer 3DS in test mode. A simulated `THREE_DS_FAILED` blocked checkout
confirmation until a fresh token was issued. [Saved-card charges](https://docs.abacatepay.com/pages/pagamentos/one-click-buy)
do not repeat 3DS. This verifies the integration contract, not commercial
approval for fixed monthly or annual renewals. The second store was simulated.
No production payments were tested.
