# AbacatePay transparent cards

Phase 1 of Issue ([#30](https://github.com/wura-io/polar/issues/30)) is an internal
adapter, not a checkout option. The merchant receives the funds. Polar supplies
the final BRL amount (integer cents, minimum 100) and decides when to charge.
There is no gateway subscription, schedule, split or fallback account.

## Account and card access

Create an `AbacatePayClient` with the merchant's v2 key and the expected
`dev_mode`. Close it with `aclose()` in `finally`. Both environments use
`https://api.abacatepay.com/v2`; [the key](https://docs.abacatepay.com/pages/comecar/chaves-de-api)
selects test (`abc_dev_`) or production (`abc_prod_`).

`verify_credentials()` reads `/stores/get` (`STORE:READ`), a page of card
history (`TRANSPARENT:READ`) and a [quote](https://docs.abacatepay.com/pages/transparents/quote)
for 100 cents (`TRANSPARENT:CREATE`). It returns the store ID and environment.
These probes do **not** prove the merchant can process a card. The documented
store response has no card activation flag. `CardAccess` defaults to disabled.
Set `transparent` only after verifying activation for that store and environment.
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

## Verification and handoff

Run from `server/` without the shared database fixtures:

```sh
POLAR_ENV=testing POLAR_EMAIL_RENDERER_BINARY_PATH=/usr/bin/true \
  uv run pytest --confcutdir=tests/integrations/abacatepay tests/integrations/abacatepay
```

The automated tests use synthetic HTTP responses, signed local payloads and
simulated claims. A separate sandbox run on one store used `abacatepay.js` in
Chrome, a fictitious buyer and the prefilled test card:

1. A BRL 1.00 purchase was approved. The adapter retained no reusable token.
2. For BRL 2.00, the test discarded HTTP 200 before parsing the response and
   raised a read timeout. Listing by metadata found one match. The detail
   request recovered the approved charge and `cardToken`. Replaying the
   attempt returned the same charge without another POST.
3. After closing the browser, the recovered card paid BRL 3.00. The final
   listing showed one distinct charge per attempt, with three POSTs in total.

The timeout and dispatch claim were simulated, not a real worker crash.
Cross-store isolation, declines and webhook delivery still need sandbox checks.
Test mode does not exercise issuer 3DS or establish approval for recurring use.

Phase 2 owns organization bindings, encrypted credentials and saved cards,
consent records, the browser form, durable dispatch and event deduplication,
order locks, fulfillment, cancellation, recovery and end-to-end billing tests.
No public API, SDK or shared Polar model is changed here.
