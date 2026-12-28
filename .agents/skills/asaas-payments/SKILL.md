---
name: asaas-payments
description: Implement, debug or review Asaas payments in the Polar fork. Use for Asaas account binding, native checkout, cards, Pix, boleto, webhooks, refunds, disputes, renewals or Stripe parity changes involving Asaas. Not for Stripe-only work.
---

# Asaas in Polar

Read [the fork contract](references/00-polar-architecture.md) and the relevant
area AGENTS.md first. This is a second processor, not a migration from Stripe.
Distinguish code that exists from roadmap items. Confirm details against the
[official API](https://docs.asaas.com/llms.txt) and [changelog](https://docs.asaas.com/changelog)
before relying on a field, status, permission or retry guarantee.

## Choose the relevant reference

| Task | Read |
| --- | --- |
| Account selection, errors, ambiguous requests | [API fundamentals](references/01-api-fundamentals.md) |
| Buyer identity, card payment or token | [Customers and cards](references/02-customers-and-cards.md) |
| Trial, renewal, dunning or cancellation | [Subscriptions](references/03-subscriptions.md) |
| Card production gates, SDK contracts and release verification | [Card evidence](references/12-card-evidence.md) |
| Reproduce live card deliveries, disputes and plan changes | [Card sandbox rehearsal](references/13-card-rehearsal.md) |
| Incoming events or stuck payment | [Webhooks](references/04-webhooks.md) |
| Return of funds or dispute | [Refunds and chargebacks](references/05-refunds-and-chargebacks.md) |
| QR code or consent | [Pix](references/06-pix.md) |
| Bank slip | [Boleto](references/07-boleto.md) |
| Credentials, logging or PCI scope | [Security](references/08-security.md) |
| Verification | [Sandbox](references/09-sandbox-validation.md), [known gaps](references/10-known-gaps.md), [Stripe parity](references/11-stripe-parity.md) |

## Workflow

1. Trace the operation from the Polar API or scheduler to the provider request,
   worker, order and benefit. Identify the organization, pinned connection,
   customer, business operation ID, amount in cents and currency at each boundary.
2. Identify the transaction that records intent, what serializes concurrent
   attempts and what survives a crash after the provider accepts the request.
   Never retry an uncertain money-moving POST just because a job is retried.
3. Reuse Polar's repositories, domain services and Dramatiq actors. Do not
   hand-commit a session, add a parallel ledger, or change public schemas just
   to expose provider details. Follow ADRs 0002, 0003, 0006, 0008, 0011 and 0013.
4. Exercise failure and replay paths as well as success. Run `billing-review`
   and the relevant `polar-code-review` lenses before opening a PR.
5. Report what was simulated, what was verified against the sandbox, outstanding
   unknowns, and required deployment order. Never publish credentials or buyer data.

Use [evals](evals/evals.json) as prompts to check this guidance, not as proof of
an integration test. See [attribution](ATTRIBUTION.md) for provenance.
