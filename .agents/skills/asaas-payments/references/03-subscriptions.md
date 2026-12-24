# Recurrence design

[Acceptance criteria](https://github.com/wura-io/polar/issues/5)

`SubscriptionCardService.prepare` is internal sandbox setup, **not** a public
recurring checkout. It needs a persisted customer and buyer IP on the locked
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

Before enabling recurring cards, prove that a tokenized payment for the matching
account and customer supports the intended off-session flow. Do not fabricate
`remoteIp`. Correlate each attempt to its order and cycle, not the initial checkout.
Reconcile an uncertain attempt before scheduling another. Do not apply Stripe
decline codes to Asaas.

The [card payment reference](https://docs.asaas.com/reference/criar-cobranca-com-cartao-de-credito)
requires `remoteIp` and specifies the payer's device. Confirm the off-session
rule with Asaas before enabling renewals. Do not silently replay a historical
checkout IP. The public checkout remains one-time only.

Sandbox evidence (2026-12-24): a fictitious card was tokenized for an existing
customer. One on-session `POST /payments` with `creditCardToken` instead of
the card and holder objects returned `CONFIRMED`. A separate GET verified
the payment and Polar fulfilled the one-time checkout once, even after the
verification worker restarted. This did not exercise off-session authorization.

Test monthly and annual periods, a zero-cost trial, a coupon expiring at renewal,
upgrade, scheduled cancellation and card replacement during a pending renewal.
Assert invoice counts, access, `customer.state_changed` and cancellation behavior.
