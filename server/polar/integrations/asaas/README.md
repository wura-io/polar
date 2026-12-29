# Asaas cards on a self-hosted Polar instance

**Production can move real money.** Use **Go to Sandbox** for tests. In
Sandbox, use only the test card selector and the organization's sandbox key.
Asaas processes payments for the connected
organization. Polar creates the orders, invoices and subscriptions and controls
access. Do not also schedule a subscription in Asaas.

## Prepare the environment

1. Follow the [environment rollout](../../../../adr/0018-organization-environments.md#rollout-and-rollback).
   For tests, open **Go to Sandbox** and check the yellow banner. You don't need a second
   installation. Verify that workers recognize `asaas.initial_payment`,
   `checkout.verify_asaas_card`, `asaas.webhook.payment`, `asaas.renewal` and
   `asaas.refund` before connecting a merchant.
2. Keep `POLAR_ENV` unchanged. A production deployment can run Sandbox
   checkouts without enabling real Asaas cards. Set `POLAR_AWS_KMS_KEY_ID` on the API and workers.
   Both need access to the same KMS key to encrypt and decrypt credentials
   and card tokens. Local development uses `POLAR_ENCRYPTION_LOCAL_KEY` instead.
   Do not change or discard the key while encrypted records depend on it.
3. Serve the checkout, portal, API and callback over HTTPS. Configure the ASGI
   server to trust only the reverse proxy. Strip forwarded headers from
   untrusted clients. Check that the proxy forwards the buyer's public IPv4.
   Do not substitute the worker's address or a previous checkout's address.
4. **Sandbox only:** choose the renewal mode on **both** the API and workers. Restart both after
   changes. Check for existing subscriptions due before enabling automatic
   charges. Both flags default to `false`.

| Mode | Setting | Expected behavior |
| --- | --- | --- |
| One-time only | Both flags off | No Asaas subscription checkout |
| Automatic | `POLAR_ASAAS_SANDBOX_AUTO_RENEWALS=true` | Buyer must consent before confirmation, including for a trial |
| Manual | `POLAR_ASAAS_LOCAL_MANUAL_RENEWALS=true` | Development and automated tests only; buyer pays each invoice in the portal |

Automatic mode takes precedence for new checkouts. A previously saved card
without consent does not authorize an automatic renewal. Neither test flag
enables a Production debit. Production subscriptions require explicit consent
to save the card and collect renewals, including after a trial.

## Connect one organization

1. In **Settings > Payments > Payment providers**, check the organization and
   environment. Use a Production key only in Production and a Sandbox key
   only in Sandbox. Test the connection and verify the account
   suffix. Testing the key checks account identity, not charge permissions.
   Verify access to customer and payment reads and writes, card tokenization
   and refunds separately. Rotation must keep the same account. Changing the
   default only affects new sessions. Never give a provider key to a client.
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

## Production data flow

Create the checkout with the Polar SDK, API or Checkout Link for the correct
organization. Open the returned checkout URL or embed it. Leave the SDK's
Sandbox selector unset for Production. The application does not collect card
data or call the private confirmation endpoint.

The native page collects the card number, expiry, security code, holder name,
email, CPF/CNPJ, phone, CEP and street number. It sends them directly to the
Polar API on submission, outside checkout autosave. The API resolves the
customer in the original account and calls [Asaas tokenization](https://docs.asaas.com/reference/tokenizacao-de-cartao-de-credito)
synchronously. Neither PAN nor security code belongs in storage or jobs.
The worker consumes an encrypted one-use dispatch record. For a subscription,
the reusable token is encrypted separately and bound to the customer and
connection. A one-time purchase does not create a reusable payment method.

**This is not hosted capture.** The page, API, TLS termination and systems
that can access card data are in scope for [PCI DSS](https://docs.asaas.com/docs/pci-dss-1).
Disable body recording, session replay, debug traces and sensitive header
logging throughout that path, including proxies and monitoring agents.
Review scripts, access controls and retention before accepting real traffic.
Tokenization does not certify the installation.

On-session charges use the current IP and browser details for
[3DS](https://docs.asaas.com/docs/criar-cobran%C3%A7a-com-3ds). Allow a new
tab from the embed. The bank link is single-use for five minutes. The return
page is not proof of payment. Check the original tab or authenticated portal.
If a link expires or a result is unclear, reconcile the charge before retrying.
Only verified `CONFIRMED` or `RECEIVED` payments can fulfill a paid order.

For an authorized positive renewal, Polar creates one pending charge and
submits the saved token against it, without inventing device data. This
requires an account that accepts off-session token payments. If interaction
is required, open the unpaid invoice in the portal. Authenticate a pending
challenge or, after a definite decline, pay with the saved card or replace
it for this and future invoices. Do not replace a card during a pending debit.
Permission errors do not cause a switch to another provider. Zero-due cycles
do not debit a card.

Production supports full and partial refund requests. Sandbox requests
must refund the full payment. Only a completed refund with a matching request
reference and amount confirms a Production request. If the provider omits
the reference, leave it pending for investigation. Disputes are tracked
separately; a chargeback alone is not a second refund.

## Run the Sandbox acceptance checks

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

In Sandbox, disable the automatic flag on both services to stop automatic dispatch.
If Asaas is the default and other providers are connected, select another
default before disconnecting it. Disconnecting Asaas blocks new charges
and refund requests on the disabled connection. Keep its credentials, webhook,
workers and encryption key available for reconciliation. Do not drop the
tables or redirect existing subscriptions to another account.

## Rollout and rollback

No new migration is required beyond the organization environment rollout.
Keep Production disconnected while updating workers, then API, then the
checkout, portal and dashboard. Verify the shared encryption key, Redis,
public HTTPS URLs, webhook delivery and Sandbox flows before connecting
Production. A successful account check is not a payment test.

To roll back, stop new submissions and disconnect the affected connection.
Keep compatible API and workers running for original webhooks and pending
payments, challenges, disputes and refunds. Revert the UI first. Do not
roll back to Sandbox-only processing while live obligations remain. Preserve
the original account, keys, tokens, attempt references and queues.

The automated tests use simulated HTTP responses for both environments.
They cover two merchants, checkout and link creation, consent, declines,
lost responses, challenge recovery, renewals, webhook replay, refunds and
chargebacks. They do not demonstrate real issuer behavior, account permissions,
live delivery, partial refund evidence or PCI compliance.
