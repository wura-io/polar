# Reproducible validation

[Multi-organization acceptance](https://github.com/wura-io/polar/issues/8)

From `server/`, run the scoped suites for the change, for example:

```sh
uv run pytest tests/checkout/test_asaas.py tests/integrations/asaas tests/refund tests/dispute
```

Use the existing Docker instance (`local-environment`). Use `local-login` for
the dashboard and `local-logs` for errors. For external operations, agree on the
target account and exact change first. Do not expose the local stack or register
webhooks as a side effect of running tests.

Use two independent accounts with differently priced BRL products and a USD
control. Create a checkout via the Polar SDK and via a link. Check approval,
refusal, timeout, delayed receipt and refund. Replay a notification with the
same ID, another ID, then the wrong account. Verify order, payment, grant,
notification and balance counts. A synthetic POST against a real sandbox
payment tests reconciliation, not internet delivery from Asaas.

## Recurring card isolation

Run from `server/` without external credentials:

```sh
uv run pytest tests/test_sdk.py::TestSDK::test_recurring_checkout_account_isolation \
  tests/integrations/asaas/test_subscription_card.py::TestRenewal::test_other_merchant_cannot_settle_pending_renewal \
  tests/integrations/asaas/test_endpoints.py::TestWebhook
```

- Use two organizations concurrently, not one organization reconfigured
  between requests. Use distinct account IDs, keys and webhook secrets. Give
  their monthly products the same name but different BRL prices. Compare the
  SDK checkout and link redirect with `?currency=brl`: different checkout
  IDs, same merchant connection, correct price, native Polar URL and consent.
- On API 2026-04 the link creation input still requires `payment_processor:
  "stripe"`. This is a legacy field, not an override. On 2027-01 omit it
  for `products`. Assert the processor on the resulting **session**.
- Check USD on Stripe. Disable A only in a disposable setup: new BRL sessions
  use Stripe, old A sessions cannot initiate payment but can reconcile with
  A, and B still uses B. Never swap credentials on an existing checkout.
- Test both a wrong secret (403 at ingress) and a **valid** B notification
  referencing A's pending renewal (200 at ingress, ignored by the worker).
  Assert no lookup, no settlement, and no release of A's lock. The authorized
  worker must still be able to debit exactly once using A's credential.
- Python's open-enum decoder can accept `asaas` when the SDK's declared
  literal still says `stripe`. Check generated types separately, including
  TypeScript `PaymentProcessor` and the public checkout consent field.
  Follow `sdk/generator/AGENTS.md`; compare generated artifacts for unrelated
  changes before release. Run SDK tests with `redis-server` 8.2 on PATH
  (as in CI). Outpost starts isolated Unix sockets; Redis 6.2 caused Lua
  argument errors even though the card tests passed.

These tests simulate provider accounts. For actual acceptance, repeat with
two independently verified sandbox accounts and compare each account's
payment list, including absence of the other merchant's reference. A second
Polar organization pointing to the first account is not a valid substitute.

## Card recovery

First run the offline regression from `server/`:

```sh
uv run pytest tests/integrations/asaas/test_subscription_card.py -k declined_renewal_recovery
```

It covers saved-card retry, distinct replacement, and token collision followed
by a separate saved-card choice. The Asaas responses and webhook are simulated.

For a local sandbox run, record the prior flags and use an isolated test buyer.
Check the connection against `/myAccount/status`, confirm no other eligible
cycles are due and set `POLAR_ASAAS_SANDBOX_AUTO_RENEWALS=true` on API and worker.
Verify the effective setting in both processes after reloading. Use
`dev docker ports` for the web origin and database; do not assume host defaults.

1. Create a checkout for one fixed monthly BRL product with a test benefit,
   `currency: "brl"`, `allow_trial: true`, `trial_interval: "day"` and
   `trial_interval_count: 7`. Require a card and explicit consent. Check
   `is_payment_setup_required`, not `is_payment_required`: `total_amount` can
   be 2990 while the checkout says zero due today. Use the Polar URL.
2. Try the [declined Visa](https://docs.asaas.com/docs/testando-pagamento-com-cart%C3%A3o-de-cr%C3%A9dito).
   A setup 400 means stop and inspect the checkout, token, subscription and
   payments. In our run it stayed open with none of those records created.
   This is not evidence of dunning. Only after verifying that state, choose
   the approved Visa explicitly for a separate hybrid test.
3. Verify `trialing`, encrypted method, consent, one paid zero invoice, one
   grant and zero provider payments. To use the scheduler, PATCH `trial_end`
   to a near-future UTC timestamp, **not** `"now"` (synchronous billing).
   Wait for one period transition and a single matching unbilled entry.
4. A normal run sends a real debit. To isolate a simulated refusal instead,
   in a one-off development process **before** the grace job fires, call
   `order.create_subscription_order` with the exact subscription, boundary,
   `subscription_cycle_after_trial` and `force=True`. Intercept only this
   process's `subscription_card.enqueue_job` and `renewal.enqueue_job` so the
   live worker cannot race the test. Run `asaas.renewal` for that one attempt
   in separate transactions: allow one real creation, verify `PENDING`, then
   intercept the exact token-only debit **before sending** and return HTTP
   400 `invalid_creditCard` locally. Reject all other POSTs. Run the read
   follow-up against Asaas. Never inject a failure after a real POST or
   change database statuses by hand. Never install a global test override.
5. Confirm `past_due`, no lock, a dunning deadline and one `PENDING` charge
   by original reference and ID. `netValue` can already be populated while
   pending. It is not settlement evidence. Check access against the configured
   benefit grace period. Use a Polar customer session for this buyer and
   **Retry payment** in the portal. Never log session URLs or request bodies.
6. Choose Mastercard. A matching token but different card details must block
   the change, not silently pay with the saved card. Confirm no new attempt
   or lock. In this sandbox only, separately select **Use saved card** if
   authorized. Verify the actual brand and last four from Asaas. Stop on
   mismatch. Do not infer card identity from token equality.
7. Require one provider ID and one invoice for the recovery: the failed
   `subscription_cycle` and successful `retry_customer` are two local
   attempts. Verify the retry's `charge_reference` equals the first attempt
   ID. Re-read state after async settlement: `paid`, no lock or dunning,
   `active`, one grant. `due_amount` is not a payment-status indicator; it
   can still equal the invoice total after payment.
8. Shorten only this subscription's `current_billing_period_end` once. Check
   the next invoice, new reference, selected card, fees and absence of extra
   debits. Our BRL 29.90 trial run ended with three invoice numbers (including
   the zero invoice), two confirmed charges and BRL 57.04 net. Cancel the
   test subscription, check pending entries and grants, restore the prior
   flags and verify API, web, worker and scheduler health. Report simulated
   responses separately from sandbox results.
