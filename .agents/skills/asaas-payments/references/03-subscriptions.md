# Recurrence design

[Acceptance criteria](https://github.com/wura-io/polar/issues/5)

Trace `server/polar/subscription/scheduler.py`, `SubscriptionService.cycle`,
order creation and payment attempts. Polar owns trial dates, discounts, taxes,
proration, invoicing, cancellation and dunning. Do not create an Asaas subscription
alongside a Polar schedule. One renewal order must not produce two charges.

Before enabling recurring cards, prove that a tokenized payment for the matching
account and customer supports the intended off-session flow. Do not fabricate
`remoteIp`. Correlate each attempt to its order and cycle, not the initial checkout.
Reconcile an uncertain attempt before scheduling another. Do not apply Stripe
decline codes to Asaas.

Test monthly and annual periods, a zero-cost trial, a coupon expiring at renewal,
upgrade, scheduled cancellation and card replacement during a pending renewal.
Assert invoice counts, access, `customer.state_changed` and cancellation behavior.
