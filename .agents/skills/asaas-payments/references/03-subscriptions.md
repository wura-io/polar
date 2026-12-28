# Recurrence design

[Acceptance criteria](https://github.com/wura-io/polar/issues/5)

`SubscriptionCardService.prepare` is internal sandbox setup, **not** permission
to debit a saved card automatically. It needs a persisted customer and buyer IP on the locked
checkout. The [tokenization endpoint](https://docs.asaas.com/reference/tokenizacao-de-cartao-de-credito)
requires `CREDIT_CARD:WRITE` and does not charge the customer. Use the checkout ID
as the local method reference, never the token. `AsaasCardToken` stores the
encrypted secret separately. Do not select it as a general customer default.
Changing the Stripe default must not change the processor of a subscription.

`for_fulfillment` verifies the stored binding before `handle_success` creates a
subscription or order. A disabled account can finish reconciliation of a verified
payment, not authorize a new charge. `get_for_subscription` resolves the current
key of the pinned account; it is not permission to debit a card.

Trace `server/polar/subscription/scheduler.py`, `SubscriptionService.cycle`,
order creation and payment attempts. Polar owns trial dates, discounts, taxes,
proration, invoicing, cancellation and dunning. Do not create an Asaas subscription
alongside a Polar schedule. One renewal order must not produce two charges.

## Two-step payment for sandbox renewals

On 2026-12-24, an isolated sandbox test with an existing fictitious Visa token
returned HTTP 200 `PENDING` from [create payment](https://docs.asaas.com/reference/criar-nova-cobranca)
and HTTP 200 `CONFIRMED` from [pay an existing payment](https://docs.asaas.com/reference/pagar-uma-cobranca-com-cartao-de-credito).
GET by ID and by reference verified the same single charge. Neither POST sent
`remoteIp`. This was not a scheduler test or production approval.

1. Reserve the order and persist a unique Polar attempt. Claim creation before
   POST `/payments` with customer, `CREDIT_CARD`, value, due date and the attempt
   UUID as `externalReference`. Do not send card data or a token in this call.
2. Check the unique match, customer, account, price and `PENDING` state. Persist
   the provider ID and a separate single-use debit claim before sending only
   `creditCardToken` to `/payments/{id}/payWithCreditCard`.
3. After an uncertain result, retry reads, never the claimed POST. `PENDING`
   after dispatch is not permission to try again. Webhooks reconcile only.
   Confirm by GET before fulfilling. Do not apply Stripe decline codes.

The [one-step card contract](https://docs.asaas.com/reference/criar-cobranca-com-cartao-de-credito)
still requires the current buyer IP. Never fabricate or replay an IP. 3DS
has its own device requirements; don't assume a challenge can run unattended.

## Sandbox opt-in and recovery

Deploy the token schema and worker first, then API and checkout. Keep
`POLAR_ASAAS_SANDBOX_AUTO_RENEWALS` off until all instances have the new code.
Set it on API and workers together in sandbox or local testing, never production.
It takes precedence over the manual rehearsal for new checkouts only. The buyer
must confirm `asaas_auto_renew: true` when `asaas_auto_renew_required` is true.
Older manual subscriptions have no consent and must stay manual.

Use a new fixed monthly or annual BRL subscription. The initial payment and
tokenization still use the current device IP. The Polar cycle produces one
invoice, skips zero due and queues a `subscription_cycle` payment for a positive
balance. Disable the flag to stop new automatic sends, not reconciliation.

A definitive `invalid_creditCard` followed by a verified pending charge enters
Polar dunning. An authorized portal retry creates a new local attempt but uses
the same Asaas charge and original external reference. Never treat a timeout,
unrecognized error or delayed notification as a definitive refusal. Investigate
unresolved and overdue charges before considering a manual intervention.

### Verified sandbox cycle (2026-12-25)

The native checkout required consent, tokenized a fictitious card and confirmed
the initial monthly payment. We shortened only this subscription's first period
through the Polar API. The scheduler advanced it once. We used `force=True` on
`order.create_subscription_order` for that existing cycle to skip the invoice
grace period, not to dispatch a payment. The renewal worker paid by token.

Independent reads by reference and ID confirmed two distinct BRL 29.90 payments
(`CONFIRMED`, BRL 1.38 fee each). Polar recorded two paid orders, two invoice
numbers, one active grant and no balance use. Immediate cancellation revoked the
grant. This did not test inbound webhook delivery, refusal, portal recovery or
production authorization.

### Declined renewal and card replacement

`TestRenewal.test_declined_renewal_recovery` exercises the authenticated portal
endpoint with simulated Asaas responses. A rejected automatic debit and a
successful customer retry produce two local attempts against one charge and
one invoice. The webhook references the first attempt. The next Polar cycle
uses the replacement token without tokenizing again.

**Hybrid rehearsal (2026-12-25):** The declined Visa failed at tokenization,
before any subscription. A valid Visa started the trial. Only the first
`payWithCreditCard` response was simulated (no outbound debit). The actual
pending charge, portal retry, subsequent automatic charge and Asaas reads
were real sandbox operations. The sandbox returned the saved Visa token for
the Mastercard fixture, so Polar rejected replacement with 403. An explicit
saved-card retry paid the original charge. Asaas reported Visa on both paid
cycles. The same grant was restored, then revoked on immediate cancellation.
Neither a real off-session refusal nor a successful switch to Mastercard has
been verified. See the [replay procedure](09-sandbox-validation.md#card-recovery).

## Local manual renewal rehearsal

Deploy the token schema, renewal worker and portal before the initial payment
worker. Only then opt in with `POLAR_ASAAS_LOCAL_MANUAL_RENEWALS=true` on both
the local worker and API. Default is off; only development and automated tests
honor it. It is not a switch for unattended charges. Use a new fixed-price BRL
monthly or yearly subscription with a test card, not an upgrade or metered plan.

- Confirm with the current device IP. A trial requiring a card uses tokenization
  and `checkout.success`, without creating a provider payment. Otherwise the
  checkout records a short-lived dispatch permission with the encrypted card
  binding before `asaas.initial_payment` can run. The actor consumes it once.
  The checkout ID identifies the first charge only. A replay or timeout permits
  reads only, even after opting out. An empty lookup does not mean failure.
- Polar calculates and invoices the next cycle. Zero due needs no card. Positive
  balances enter the existing grace period, without a Stripe fallback, wallet
  credit or provider subscription. On expiry Polar applies its cancellation
  policy. Changes of plan with a nonzero immediate charge are unsupported.
- An authenticated billing user pays the invoice in the portal. This is a
  `retry_customer` payment, **not** an automatic `subscription_cycle` debit.
  The pending payment UUID is the external reference. The order lock and a
  durable claim protect the POST; the current portal IP expires from Redis
  after 120 seconds. Reconcile by reference and verify the account, customer,
  amount and card before settling. Investigate unresolved claims manually.
- Replacement during payment is blocked, including on other pending orders
  for the same subscription. The replacement must have a distinct token and
  is saved for this and future invoices, not as a customer default.
- Do not infer refund support for subscriptions from one-time refunds. Polar
  still blocks merchant-initiated Asaas subscription refunds.

The checkout, recovery and replacement paths have been exercised with simulated
provider responses. They are not evidence of sandbox off-session support.

Sandbox evidence (2026-12-24): a fictitious card was tokenized for an existing
customer. One on-session `POST /payments` with `creditCardToken` instead of
the card and holder objects returned `CONFIRMED`. A separate GET verified
the payment and Polar fulfilled the one-time checkout once, even after the
verification worker restarted. This did not exercise off-session authorization.

Test monthly and annual periods, a zero-cost trial, a coupon expiring at renewal,
upgrade, scheduled cancellation and card replacement during a pending renewal.
Assert invoice counts, access, `customer.state_changed` and cancellation behavior.
