# Test Asaas cards on a self-hosted Polar instance

**Sandbox only.** Use the test card selector in Polar checkout. Never enter a
real card, CVV or production key. Asaas processes payments for the connected
organization. Polar creates the orders, invoices and subscriptions and controls
access. Do not also schedule a subscription in Asaas.

## Prepare the environment

1. Follow the [environment rollout](../../../../adr/0018-organization-environments.md#rollout-and-rollback).
   Open **Go to Sandbox** and check the yellow banner. You don't need a second
   installation. Verify that workers recognize `asaas.initial_payment`,
   `checkout.verify_asaas_card`, `asaas.webhook.payment`, `asaas.renewal` and
   `asaas.refund` before connecting a merchant.
2. Keep `POLAR_ENV` unchanged. A production deployment can run Sandbox
   checkouts without enabling real Asaas cards. Set `POLAR_AWS_KMS_KEY_ID` on the API and workers.
   Both need access to the same KMS key to encrypt and decrypt credentials
   and card tokens. Local development uses `POLAR_ENCRYPTION_LOCAL_KEY` instead.
   Do not change or discard the key while encrypted records depend on it.
3. Check that the trusted proxy forwards the current buyer's IPv4 address.
   Do not substitute the worker's address or a previous checkout's address.
4. Choose the renewal mode on **both** the API and workers. Restart both after
   changes. Check for existing subscriptions due before enabling automatic
   charges. Both flags default to `false`.

| Mode | Setting | Expected behavior |
| --- | --- | --- |
| One-time only | Both flags off | No Asaas subscription checkout |
| Automatic | `POLAR_ASAAS_SANDBOX_AUTO_RENEWALS=true` | Buyer must consent before confirmation, including for a trial |
| Manual | `POLAR_ASAAS_LOCAL_MANUAL_RENEWALS=true` | Development and automated tests only; buyer pays each invoice in the portal |

Automatic mode takes precedence for new checkouts. A previously saved card
without consent does not authorize an automatic renewal.

## Connect one organization

1. In **Settings > Payments > Payment providers**, connect an Asaas sandbox
   key for that organization. Test the connection and verify the account
   suffix. Testing the key checks account identity, not charge permissions.
   Verify access to customer and payment reads and writes, card tokenization
   and refunds separately.
2. Generate a separate random webhook token (32-255 printable ASCII characters,
   no spaces) per account. Save the same token in Polar and Asaas. If omitted
   on first connection, Polar generates a secret that cannot be read back.
   Set a new shared token before enabling delivery. Never use the API key.
3. Configure an Asaas API v3 payment webhook to POST to
   `https://<polar-api-host>/v1/integrations/asaas/webhook`. Include creation,
   confirmation, receipt, capture refusal, 3DS failure, refund and chargeback
   events. Use HTTPS and exactly one `asaas-access-token` header. Do not
   expose a development server or repoint another merchant's webhook.
4. Verify HTTP 200 in the Asaas delivery log, then verify `handled_at` on the
   corresponding Polar external event and the order state. An acknowledgement
   alone does not prove settlement. These incoming notifications are separate
   from Polar's outgoing merchant webhooks.

## Run the acceptance checks

Use a fixed BRL price. For subscriptions, use a monthly or yearly plan with
card setup required and no metered prices. Use the [TypeScript](../../../../sdk/typescript/README.md#test-a-wura-checkout)
or [Python](../../../../sdk/python/README.md#test-a-wura-checkout) client with a **Polar**
organization token and the API base URL, without `/v1` or a trailing slash.
Use `baseUrl` or `base_url` respectively. Set `environment` to `sandbox` on
the client. Use a Sandbox product ID and request `payment_provider` `asaas`
if another provider is the default. Open `checkout.url`, not an Asaas
invoice. For a multi-currency checkout link, select BRL with `?currency=brl`.

- Check the processor on the new session. Other currencies and organizations
  without an enabled connection return `unconfigured`. Only free purchases
  can complete without a connection. No checkout falls back to Stripe.
- Complete an approved test purchase. `confirmed` means processing. Wait for
  `succeeded`, one paid order and the expected access. Try a declined card:
  a failed charge must not grant access. Start a fresh checkout after failure.
- Run a trial and a paid renewal. Expect no debit at trial signup and one
  payment per positive invoice. Test recovery in the authenticated portal.
  A denied upgrade must leave the previously paid plan intact.
- Initiate a **full** refund and wait for confirmation. A subscription refund
  does not cancel the subscription. Cancel separately to stop future renewals.
  Unused downgrade credit expires when access ends, not at scheduling.
- Repeat with a different organization, account, token and price. Verify that
  a cross-account notification cannot settle the other order. Follow the
  [rehearsal and cleanup procedure](../../../../.agents/skills/asaas-payments/references/13-card-rehearsal.md).

## Stop or recover safely

If a request times out or a worker stops, **do not resend the debit or refund**.
Check the original account, amount, customer and reference (checkout ID for
the first payment, payment attempt ID for a renewal; a recovery can reuse the
original reference). Compare provider history with the locked order and last
processed event. A missing result is not a decline. Retry reads and inspect
the worker queue before intervening. See the [pending payment runbook](../EXTENDING.md#when-a-payment-is-stuck).

To stop automatic dispatch, disable the automatic flag on both services.
If Asaas is the default and other providers are connected, select another
default before disconnecting it. Disconnecting Asaas blocks new charges
and refund requests on the disabled connection. Keep its credentials, webhook,
workers and encryption key available for reconciliation. Do not drop the
tables or redirect existing subscriptions to another account.

## Production is not enabled

The sandbox uses fictitious card details. Two-account tests do not verify
production issuer challenges, off-session authorization, PCI scope, or a real
saved-card decline. Before any live trial, validate secure card capture, 3DS
and step-up recovery, replacement-token behavior, refund and dispute evidence, delivery retries and queue recovery on the target deployment.
See [card evidence](../../../../.agents/skills/asaas-payments/references/12-card-evidence.md)
and [open questions](../../../../.agents/skills/asaas-payments/references/10-known-gaps.md).
Changing the environment or a flag cannot enable live Asaas cards.
