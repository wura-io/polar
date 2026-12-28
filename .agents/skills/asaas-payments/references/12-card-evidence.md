# Card evidence and production gates

Reviewed 2026-12-25. The [Asaas SDK](https://docs.asaas.com/docs/sdks)
wraps the REST API; it does not change its requirements. The Wura SDKs call
Polar, **not Asaas**. Neither a generated type nor HTTP 200 in sandbox
authorizes production processing.

## What the contracts establish

| Operation | Evidence | Decision for the fork |
| --- | --- | --- |
| Tokenize | [REST](https://docs.asaas.com/reference/tokenizacao-de-cartao-de-credito), [Java 1.0.3](https://github.com/asaasdev/asaas-api-sdk-java/blob/v1.0.3/src/main/java/com/asaas/apisdk/models/CreditCardTokenizeRequestDto.java), [changelog](https://docs.asaas.com/changelog/tokeniza%C3%A7%C3%A3o-de-cart%C3%B5es-dispon%C3%ADvel-sem-solicita%C3%A7%C3%A3o-pr%C3%A9via) | Available without prior activation. Requires `CREDIT_CARD:WRITE`, the customer and current device IP. No charge. Same-customer reuse is documented; uniqueness across cards or customers is not. |
| Create and charge in one call | [REST](https://docs.asaas.com/reference/criar-cobranca-com-cartao-de-credito), [Java](https://github.com/asaasdev/asaas-api-sdk-java/blob/v1.0.3/src/main/java/com/asaas/apisdk/models/PaymentSaveWithCreditCardRequestDto.java) | `remoteIp` is required even if a token replaces the card data. Processing is immediate, not scheduled by `dueDate`. Never use a server or stale IP. |
| Pay an existing charge | [REST](https://docs.asaas.com/reference/pagar-uma-cobranca-com-cartao-de-credito), [Java](https://github.com/asaasdev/asaas-api-sdk-java/blob/v1.0.3/src/main/java/com/asaas/apisdk/models/PaymentPayWithCreditCardRequestDto.java) | `PAYMENT:WRITE`. REST permits a same-customer token instead of card and holder fields. The Java DTO marks those objects non-null. Neither declares a root `remoteIp`. The POST is **not idempotent**. Query by ID and reference after ambiguity; do not resend on `PENDING`. |
| Scheduled renewals | [Asaas-managed subscriptions](https://docs.asaas.com/docs/criando-assinatura-com-cartao-de-credito) | This documents Asaas scheduling, not a merchant-initiated transaction (MIT) exemption for Polar's scheduler. Never schedule the same subscription in both systems. |
| 3DS | [Asaas guide](https://docs.asaas.com/docs/criar-cobran%C3%A7a-com-3ds) | Production enablement is through support. 3DS requires device information including `deviceInfo.remoteIp`. A `threeDSecureChallengeUrl` needs buyer interaction, not automatic settlement. Sandbox auto-approves 3DS requests and cannot exercise the challenge. |
| Native capture | [PCI-DSS guide](https://docs.asaas.com/docs/pci-dss-1) | Controlling the checkout page can put systems in scope. Server-side tokenization does not remove the server from scope. Determine the applicable assessment with the acquirer or assessor. Never persist CVV, even encrypted. The sandbox fixture selector is not a real card collection integration. |

## Sandbox guardrails

As of 2026-12-26, only fictitious card selectors are supported. Checkout
rejects explicit raw card fields before union validation can echo them.
This is not a general PII filter. Do not send card data in custom fields,
metadata or logs. Require a current backend-observed IPv4 address for buyer
actions. Do not trust an arbitrary forwarded header. Verify the trusted
proxy configuration before deployment. No buyer IP is synthesized for MIT.

`TestAsaasCheckout.test_card_challenge` simulates a verified response carrying
`threeDSecureChallengeUrl`. Only an action marker goes to the checkout JSON.
The private Polar redirect consumes an encrypted, checkout/account/payment-bound
HTTPS URL once (local five-minute limit), with no caching or referrer.
The redirect grants no access. A confirmed read without an outstanding
challenge is required. A verified unpaid charge plus a capture refusal or
challenge failure fails the checkout. Do not apply a delayed refusal to an
unrelated recovery attempt sharing the same reference.

`TestRenewal.test_automatic` checks that a challenge does not authorize an
unattended debit. A still-ambiguous attempt remains locked for reconciliation,
not another POST. A confirmed refusal leaves the cycle invoice unpaid.

This prepares response handling, **not** a production 3DS request. Sandbox
auto-approval cannot verify the live issuer round trip. Before enabling it,
agree the PCI scope and capture architecture, validate device fields and
the HTTPS `threeDSecure.callbackUrl`, and test issuer origins, expiry,
embedded browser behavior and step-up on saved cards. Never grant access
from the callback alone.

## What must still be demonstrated

1. Ask Asaas whether `payWithCreditCard` with only `creditCardToken` is
   eligible for unattended merchant-initiated recurring payments in the
   target account. Request any required indicators, consent evidence,
   initial authentication, step-up and reauthorization rules in writing.
2. Ask whether re-tokenizing another card can retarget an existing token,
   how to select a specific card, and how to simulate a **later** refusal
   after successful setup. The [sandbox card guide](https://docs.asaas.com/docs/testando-pagamento-com-cart%C3%A3o-de-cr%C3%A9dito)
   lists declined fixtures, not a way to change a saved token's outcome.
   A failed setup is not a failed renewal. Keep the ambiguity guard and
   [rehearse both branches](09-sandbox-validation.md#card-recovery).
3. Verify two independent sandbox accounts and actual provider delivery to
   the configured HTTPS endpoint. Use distinct secrets. Authenticate
   [`asaas-access-token`](https://docs.asaas.com/docs/receba-eventos-do-asaas-no-seu-endpoint-de-webhook),
   deduplicate by connection plus [event ID](https://docs.asaas.com/docs/como-implementar-idempotencia-em-webhooks),
   persist and return [HTTP 200 within 10 seconds](https://docs.asaas.com/docs/faq-de-webhooks).
   Check provider delivery logs and local settlement separately. Test
   `PAYMENT_CREDIT_CARD_CAPTURE_REFUSED` and challenge failure as distinct
   [events](https://docs.asaas.com/docs/webhook-para-cobrancas). A refusal
   notification is not authorization to debit again. A synthetic webhook
   proves neither delivery nor the provider's event order.

## Verify a Wura SDK release

- Use the [fork releases](https://github.com/wura-io/polar/releases). The
  wheel and npm tarball keep upstream import paths. Pin the exact artifact,
  verify `SHA256SUMS`, and set `server_url` / `serverUrl` to the fork API
  without `/v1`. The legacy `base_url` / `baseUrl` options still work; do not
  combine both. The built-in environments point to upstream Polar.
- Regenerate from all server API versions per `sdk/generator/AGENTS.md`.
  Keep TS, Python and internal Python on the same release. Do not trigger
  upstream npm or PyPI publishing for a GitHub-only fork release.
- Check `PaymentProcessor` includes both providers in every version. Use
  `2027-01` for `CheckoutConfirmAsaas`, public checkout consent and link
  creation without a legacy processor. The merchant checkout response is
  not the public checkout form. Do not hard-code consent. Private provider
  configuration, webhook ingress and portal retry routes are not SDK APIs.
- Test the installed artifacts against a local endpoint with fake credentials.
  Assert the version header, path, BRL request and native checkout URL.
  Run the [account matrix](09-sandbox-validation.md#recurring-card-isolation)
  against the backend. Keep Stripe and USD controls.
