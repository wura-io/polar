# Card sandbox rehearsal, 2026-12-25

One sandbox account, Polar local API, scheduler, worker, native checkout and
installed Wura artifacts. No live money. These results do not certify production.
Keep identifiers, URLs, webhook bodies, credentials and buyer details out of
shared evidence. Use new fixtures, not historical payment IDs.

## Prepare and check routing

1. Confirm the target sandbox account with `/myAccount/status`. Verify the
   organization, pinned connection and environment. Check for unrelated due
   subscriptions before enabling [sandbox renewals](09-sandbox-validation.md).
   Record the effective setting on API and worker, not just the env file.
2. Use the [installed packages](12-card-evidence.md#verify-a-wura-sdk-release)
   (Python `1.10.0b1`, TS `1.10.0-beta.1`, API `2027-01`) with an expiring,
   scoped local token. Both created native sessions and read the public form.
   Check `asaas_auto_renew_required` there. An SDK merchant response is not
   the public form. No-consent confirmation returned 400 and left the session
   open without a provider payment. In the browser the button was disabled
   before consent. Reconfirming a successful purchase returned 403.
3. Exercise the same link with BRL (Asaas), USD (Stripe), and a currency with
   no price (EUR returned 422). A routing check is not a Stripe payment test.
   Test a missing key, invalid format and rejected sandbox credential via
   the connection test, not by overwriting a working credential.
4. In an isolated transaction, switch the organization to Stripe. New BRL
   sessions resolve to Stripe; the old session retains its Asaas connection.
   Verify disabled credentials are unavailable for dispatch but available
   for reconciliation. Roll back the fixture and verify the original binding.
   This is not [two-account acceptance](09-sandbox-validation.md#recurring-card-isolation).

## External ingress

- Only with explicit sandbox authorization, use a dedicated temporary
  [webhook](https://docs.asaas.com/reference/criar-novo-webhook), API v3,
  `NON_SEQUENTIALLY`. Never repoint an existing webhook. Do not expose the
  development server. Use a restricted HTTPS receiver with a random route,
  a disposable token, one POST path, size limit and account/reference
  allowlist. Include renewal attempt UUIDs as well as checkout UUIDs.
- In this run the receiver checked the temporary token, then forwarded the
  unmodified body to `/v1/integrations/asaas/webhook` with the local connection
  secret in exactly one `asaas-access-token` header. It relayed Polar's HTTP
  status. This proves external sandbox delivery through a relay, not deployment
  ingress, provider timeout/backoff, or delivery **from** Polar to merchants.
  Public DNS can resolve a temporary hostname before the local resolver.
- Subscribe to creation, confirmation, receipt, refusal, refund and dispute
  events. Verify a real callback's ID was persisted, then check `handled_at`
  separately. An HTTP 200 did not prevent a worker exception. The worker
  retried the persisted event successfully after the eager-loading fix.
- Captured 27 deliveries and replayed 19 bodies locally in reverse order.
  Four additional synthetic events, each submitted twice, covered a late
  confirmation, forged receipt amounts, unrelated payment and stale dispute.
  Result: 31 distinct persisted and handled events. An invented receipt did
  not change `CONFIRMED`, fees or access. Absent, duplicate or incorrect
  headers and an unknown account returned 403 without persistence.
  No genuine `PAYMENT_RECEIVED` or provider retry/pause was observed.

## Billing and access

- Use two buyers, BRL fixed monthly 2990 and annual 4990 prices in cents,
  and a shared benefit. Confirm tax configuration before dispatch: sending
  `is_tax_applicable` in the public product creation body did **not** disable
  tax. A missing Stripe Tax credential failed before payment. Check the
  checkout and provider reference first. Use a fresh tax-free local fixture
  for card-only tests; test taxes separately with a configured processor.
- Start monthly through the browser and annual with a seven-day card-required
  trial. Set single-use discounts (10000 and 5000 basis points respectively).
  Verify charge previews, then move only these billing boundaries via the API.
  Wait for scheduler entries and use `order.create_subscription_order` with
  the exact cutoff, original reason and `force=True` only to skip the grace
  period. Do not advance the cycle twice. One free monthly invoice, no
  payment; one post-trial debit of 2495. The next previews restored full price.
- Before the [P0 changes](#immediate-plan-changes-and-subscription-refunds-2026-12-26), immediate monthly-to-annual `invoice` returned 402 without switching plans
  or creating a charge. `next_period` in both directions preserved the
  current plan, moved `applies_at` with the billing boundary, then billed
  4990 and 2990 respectively. Verify one active grant, the new interval,
  exact amount and no wallet or Stripe ledger entry. Test scheduled cancel,
  undo and immediate cancellation separately.
- Before the P0 changes, full merchant refunds for subscription orders returned
  403. An external Asaas refund of 4990 reconciled through the webhook but
  left the subscription and its benefit active. Do not infer cancellation
  from an ordinary refund. This run uncovered an absent subscription link
  on external refunds; the fix applies to new rows, not existing history.

## Chargebacks and refunds

Use different paid orders for each outcome. Check the provider by ID and
`externalReference` and the Polar state **between** operations. Sandbox
only, `CHARGEBACK:WRITE`, `POST /v3/sandbox/payment/{id}/chargeback`:
[start](https://docs.asaas.com/reference/simular-inicio-chargeback), then
[`/dispute`](https://docs.asaas.com/reference/simular-contestacao-chargeback),
then either [`/dispute/win`](https://docs.asaas.com/reference/simular-vitoria-chargeback)
or [`/dispute/lose`](https://docs.asaas.com/reference/simular-derrota-chargeback).

- `REQUESTED` -> `needs_response`, `IN_DISPUTE` -> `under_review`. Use a
  fresh worker session per event. A spy retaining an ORM object can hide a
  `lazy="raise"` failure. Load the order, organization and customer on update.
- Win: `REVERSED` with `PAYMENT_CONFIRMED`; one paid order, one won dispute,
  benefit retained. Loss: another `PAYMENT_CHARGEBACK_REQUESTED` and
  `PAYMENT_REFUNDED`, with `chargeback.status=DONE` and one unlabelled
  completed refund in the read API. One-time access was revoked. The renewal
  loss after the fix also canceled the subscription and revoked access.
  Never add the dispute value to the completed refund total.
- A regular one-time full Polar refund went pending -> succeeded without
  a returned description. A second initiation returned 422; an attempted
  partial through Polar returned 403. On two separate older sandbox charges
  (created one and two calendar dates earlier), a single partial request
  each returned 400 `invalid_action`, including a next-day message. Reads
  showed no refunds. Do not retry based on the date or message alone.

## Reconcile and close

This run had nine orders, nine invoice numbers, two zero invoices, seven
distinct provider charges and four completed returns. Gross BRL 224.35;
original `netValue` sum 214.24; gross minus original net 10.11. Returned
gross 139.60 **includes** two lost disputes totaling 59.80. Original net
is not the available balance after refunds. Verify each customer, reference,
currency, gross, net, benefit and lock individually before reporting totals.

Both subscriptions ended with zero active grants. Only the won one-time
order retained access. No pending payment, unbilled entry, payment lock or
unhandled event remained. Expire unused checkouts, archive test products,
revoke the temporary SDK credential, disable the temporary webhook, rotate
its disposable token, close the receiver, restore the original flags and
verify the API, worker and scheduler. Do not delete financial evidence.

Offline regressions from `server/`:

```sh
uv run pytest tests/integrations/asaas/test_tasks.py::TestAdjustments \
  tests/integrations/asaas/test_tasks.py::TestProcessRefund \
  tests/integrations/asaas/test_subscription_card.py::TestRenewal \
  tests/test_sdk.py::TestSDK::test_recurring_checkout_account_isolation
```

Provider timeouts, refusal of a previously saved card, distinct replacement
and the second account are simulated in these tests. Never regenerate a
payment or refund POST to emulate a lost response on a real account.

## Immediate plan changes and subscription refunds (2026-12-26)

Separate run, not included in the earlier totals. One verified sandbox
account, two new subscriptions, fixed tax-free BRL products, one shared
benefit, native Polar confirmation with automatic renewal consent. Values
in cents. Shorten only the test billing periods and skip the invoice grace
period as above. Verify each Asaas reference independently and compare the
customer, amount and final refund array with the Polar order.

| Direction | Initial | Change preview | Update invoice | Next cycle | Full returns |
| --- | ---: | ---: | ---: | ---: | ---: |
| Monthly to annual | 2990 | +2000 | 2000 | 4990 | 9980 |
| Annual to monthly | 4990 | -2000 | 0 | 990 | 5980 |

1. Preview and PATCH with `proration_behavior=invoice`. The paid upgrade
   kept the old product while pending; a second request returned 409.
   Verify the target and one active grant after settlement. A local DB
   interruption delayed the renewal; reconciliation found one payment.
2. The downgrade consumed 2990 of the 4990 credit and carried 2000 as a
   pending credit on this subscription. No payment for the zero invoice.
   Verify the next monthly invoice used it once: 2990 - 2000 = 990.
   A larger credit across two cycles and duplicate invoice jobs were tested
   offline, not against the provider.
3. POST a full refund per positive order. Five HTTP 201 pending responses
   became five succeeded refunds, each linked to its subscription, and five
   unique Asaas charges each had one DONE return. A duplicate request
   returned 422. Verify access **before** explicitly canceling.
4. Final totals: six invoice numbers, 15960 charged and returned, no wallet
   use, open payment locks, pending payments, unbilled entries or active
   grants. Both subscriptions were canceled, the temporary product archived
   and the original local configuration restored. This run used provider
   reads, not a second external webhook delivery rehearsal.

Deploy compatible workers and API before enabling sandbox opt-in. Older
workers do not recognize plan invoices. Keep new changes disabled while
versions are mixed. Do not roll back with an unresolved plan charge.

## Two independent sandbox accounts (2026-12-28)

Verified two different account IDs via `/myAccount/status`. Used disposable
Polar organizations in an isolated PostgreSQL test transaction, real Asaas
HTTPS requests, Polar's Python SDK against the ASGI app, and direct execution
of worker actors. The cycle clock was advanced locally. No production keys,
real cards, public tunnels or new webhook registrations.

- Same product name and buyer email, monthly BRL prices of 2990 and 4990
  cents. Each SDK session and checkout link pinned its own connection. USD
  routed to Stripe. Swapping an active account failed. Disabling A blocked
  its old checkout, routed a new one to Stripe and left B usable.
- Initial and renewal charges belonged to distinct customers across accounts.
  Looking up the other account's customer or payment returned 404; listing
  by its external reference returned no results. Duplicate cycle and invoice
  jobs did not create a second debit.
- Synthetic notifications used real payment IDs. A mismatched secret returned
  403. A correctly authenticated event for the wrong merchant did not settle
  the checkout or renewal. The same event ID was accepted once per connection.
  This is not evidence of simultaneous external delivery to both merchants.
- Across three runs, six charges per account totaled 17940 and 29940 cents.
  Each of the twelve charges had exactly one completed full refund on the
  final provider read. The first run lost its test queue context before
  refunds. In the second, a refund remained unconfirmed; manual cleanup
  followed checks of both the payment and its empty provider refund history.
  Never automatically replay an uncertain POST. The final run used the Polar
  refund endpoint and actor for all four payments, then canceled both plans.
- The Stripe control tested routing, not a Stripe debit. Separate automated
  tests simulate Stripe Tax calculation, recording and reversal on Asaas
  payments. No configured Stripe test credential was available.
