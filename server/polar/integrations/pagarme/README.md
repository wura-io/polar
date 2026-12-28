# Pagar.me Core v5: credit cards in BRL

Phase 1 is an isolated adapter, not a selectable checkout route. One merchant's
key pays that merchant directly. Each debit is one closed order with one item
and one installment. No split, gateway subscription, schedule or automatic
recovery. Polar supplies the final positive amount in centavos and decides
when to charge.

## Account and wallet

1. `async with connect(credentials) as client` uses [Basic authentication](https://docs.pagar.me/reference/autentica%C3%A7%C3%A3o-2)
   with the secret key and an empty password. Both environments use the same
   origin. Test keys start with `sk_test_` and `pk_test_`. Never infer the
   environment from the buyer. The public key is format-checked only.
2. `GET /hooks?size=1` checks access and compares the returned
   [hook account](https://docs.pagar.me/reference/listar-webhooks) with the
   expected `acc_` ID. This requires an existing delivery record, not just a
   configured endpoint. Without one, identity is unproven and connection
   fails closed. This is an adapter limitation, not a Pagar.me requirement.
   It does not prove the public key belongs to the account, the commercial
   model, or permission to capture.
3. Resolve an existing [customer](https://docs.pagar.me/reference/clientes-1)
   in that account on the server. Never let a browser choose the wallet.
   Gateway requires at least a name. For PSP, [orders](https://docs.pagar.me/reference/criar-pedido-2)
   require full buyer details. The adapter checks name, email, document,
   individual/company type, address and phone before dispatch. Pagar.me
   validates the values and any additional acquirer requirements. Customer
   provisioning is not part of this adapter. Creating a customer with an
   [existing email](https://docs.pagar.me/reference/criar-cliente-1) can
   update that customer; email alone does not prove ownership.
4. Expose only `credentials.tokenization_url` to the browser. The browser
   [posts directly](https://docs.pagar.me/reference/criar-token-cart%C3%A3o-1)
   with `Content-Type: application/json`, `type: "card"` and the provider's
   `card` object, without Authorization. Send only `{"token": "token_..."}`
   back as `CardToken`. Never forward the card form or full token response.
   The [token](https://docs.pagar.me/reference/tokeniza%C3%A7%C3%A3o-1) is
   single-use and expires after 60 seconds. Billing address is separate.
5. `save_card(customer, token, address)` exchanges the token at
   [POST /customers/{id}/cards](https://docs.pagar.me/reference/criar-cart%C3%A3o).
   Only Gateway supports direct `card_token` in orders. Both models support
   [wallets](https://docs.pagar.me/docs/wallets), so both use `card_id` here,
   including one-time orders. This creates a remote wallet entry, not
   permission to renew. Before each debit the adapter checks the customer
   and [active credit card](https://docs.pagar.me/reference/obter-cart%C3%A3o)
   in the bound account. Never log credentials, token payloads or card data.

## Dispatch and recovery

- Persist a unique attempt UUID, immutable amount, currency, account, customer,
  card and cycle before dispatch. Only the worker that acquired a durable
  dispatch claim may call `submit(attempt)`. Redelivery calls `reconcile`,
  **not** `submit`. This stateless adapter cannot serialize two workers.
- The UUID is both `code` and `Idempotency-Key`. The documented
  [retention](https://docs.pagar.me/docs/o-que-%C3%A9) is 24 hours in production
  and five minutes in sandbox. A 5xx need not retain the key. Do not rely on
  it to resolve a lost response or allow a changed payload.
- Timeout, conflict, server error or unreadable order creation response leads
  to a [lookup by code](https://docs.pagar.me/reference/listar-pedidos), never
  another POST. If known, pass the original `OrderRef` to `reconcile`.
  `OutcomeUnknown.order` preserves that reference when available. Keep the
  claim and retry reads with bounded backoff. Escalate absent, conflicting
  (`Mismatch`) or multiple matches. Do not switch accounts or issue a new debit.
- Read the [order](https://docs.pagar.me/reference/obter-pedido) and
  [charge](https://docs.pagar.me/reference/obter-cobran%C3%A7a). Only `paid`
  with matching IDs, customer, amounts, BRL, card and successful full capture
  confirms payment. Authorization alone never does. `pending` needs another
  read; `review` covers unrecognized or inconsistent states and adjustments.
  `failed` and `canceled` are not successful. HTTP rejection is not an issuer
  decline. Multiple charges, including [reprocessing](https://docs.pagar.me/docs/pagamentos),
  require review.

## External recurrence and notifications

Omit `recurrence_cycle` for purchases. After explicit consent, send `first`
for a fixed subscription. Store the verified paid result's `origin`. Each
renewal uses a new attempt UUID, `subsequent`, the same card and amount, and
the **first** `payment_origin.charge_id`, not the most recent charge. No CVV
is sent by the adapter. A change of card or amount requires a new first
payment. See [external recurrence for PSP and Gateway](https://docs.pagar.me/docs/api-v5-identificador-de-recorr%C3%AAncia-para-assinaturas-externas)
and [credit card parameters](https://docs.pagar.me/reference/cart%C3%A3o-de-cr%C3%A9dito-1).

Configure HTTPS delivery with Basic user `polar` and a distinct random
password per account and environment, unrelated to the API key. Pass all
Authorization header values to `authenticate`. It checks one credential
and the [delivery envelope](https://docs.pagar.me/reference/exemplo-de-webhook-1),
not a legacy postback signature. Persist only the returned notification;
deduplicate by connection and hook ID. Resolve the attempt from trusted
local records. `reconcile_notification` checks the resource against current
API evidence, never trusts the event's status, and never debits.

## Evidence and remaining gates

Transport tests simulate acceptance followed by a timeout, delayed reads,
declines, account mismatches, both account modes, origin continuity and
reordered events. Response schemas were also checked against published v5
examples. No live sandbox credentials were available. No transaction or
webhook delivery was performed.

Before production, confirm contract activation, card verification, consent,
PCI scope, antifraud/3DS and off-session eligibility with Pagar.me and the
acquirer. Verify Basic delivery, account bootstrap, key pairing, first-charge
CVV behavior via the wallet, suppression of offline retries and the returned
cycle/origin fields with two sandbox merchants. Test timeout recovery before
monthly and annual renewals. Sandbox cannot certify real issuer behavior.

Phase 2 owns credential storage and rotation, routing, browser UI, buyer and
mandate binding, cancellation checks, durable claims, locks, webhook ingress,
event persistence, reconciliation jobs and once-only order fulfillment.
There is no public API or SDK change.
