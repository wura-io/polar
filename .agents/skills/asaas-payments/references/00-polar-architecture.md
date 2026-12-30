# Fork contract

[Epic and diagram](https://github.com/wura-io/polar/issues/1).
Paths below are relative to the repository root.

- A merchant uses the Polar SDK, products and prices. The buyer stays on
  Polar checkout. Do not redirect to an Asaas checkout, invoice or payment link.
- `server/polar/integrations/asaas/service.py` selects the connection per
  organization and environment. New BRL sessions can select Asaas; reject paid checkouts
  for unsupported currencies and unconfigured organizations. Check method support
  separately. A link creates a new session; an existing session stays pinned.
- Each organization receives directly. No central collection, split, Stripe
  receivable, Polar payout balance or wallet debit for an Asaas transaction.
- `server/polar/checkout/service.py` owns confirmation and fulfillment. Use
  `handle_success` exactly once; do not separately create a second order, grant
  benefits, or emit a duplicate `order.paid`.
- Extend [Polar billing](../../polar-billing.md), not a second billing engine.
  Read `server/polar/integrations/asaas/` and its tests before inferring support.
  Follow the [sandbox setup](../../../../server/polar/integrations/asaas/README.md)
  for fixed BRL purchases and monthly or yearly card subscriptions with buyer consent.
  Pix and boleto remain roadmap items.
