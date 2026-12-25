# Questions to settle with evidence

| Uncertainty | Safe behavior | Evidence needed |
| --- | --- | --- |
| [Partial card refunds](https://github.com/wura-io/polar/issues/4) | Disabled for initiation in Polar. On 2026-12-24 a same-day sandbox request returned HTTP 400 `invalid_action`; no money was returned. Do not assume a fixed waiting period or schedule a retry. | Confirm the [provider rules](https://docs.asaas.com/reference/estornar-cobranca) and test an older sandbox payment. Before re-enabling, verify reference matching, cumulative totals, tax, benefits and replay safety with two equal partial refunds. |
| Missing refund description | Never infer a partial refund from amount alone or resend. Only accept a single unlabelled DONE that covers the entire verified, undisputed, REFUNDED payment and matches a submitted full request with no prior returns. | In sandbox both payment and refunds GETs omitted the description for a full card refund. Check partial refunds separately. |
| Crash between durable claim and POST | Treat as unresolved; do not dispatch again automatically | Verify provider history and job state before manual resolution |
| Notification before resource update | Retry reads, not the money movement | Capture ordering and verify one transition when the read catches up |
| Off-session card debit | [Monthly Polar renewal](03-subscriptions.md#verified-sandbox-cycle-2026-12-25) and saved-card recovery verified in sandbox; the initial debit refusal was simulated. Never use the server or a past checkout IP. | Reproduce a real saved-token refusal. Confirm merchant-initiated payment and 3DS rules with Asaas before production. |
| Merchant isolation and SDKs | [Two simulated accounts](09-sandbox-validation.md#recurring-card-isolation) and a real single-account rehearsal. The checked-in 1.9.0 SDK types predate Asaas. | Verify two independent sandbox accounts and real webhook delivery. Regenerate and release the public SDKs before relying on the new types. |
| Card replacement during renewal | Block replacement while any attempt is pending. On 2026-12-25 the sandbox returned the same token for Visa and Mastercard on one customer. Two test customers also had equal Visa token values. Never use a token as a customer identifier, deduplication key or proof of portability. Preserve the 403 for ambiguous replacement. | [Reproduce safely](09-sandbox-validation.md#card-recovery). Confirm token semantics with Asaas and verify a distinct replacement on two charges. A [similar community report](https://docs.asaas.com/discuss/6b04bc574d926a7750e0f00c) is not a production guarantee. |
| Subscription parity | No immediate paid plan changes or merchant-initiated subscription refunds. One-time refunds remain full only. | Validate proration, account isolation, access events, full refunds and webhook delivery before broader rollout. |
| New payment method or status | Do not grant access by default | Confirm the current API contract and add sanitized fixtures |

Record environment, date, operation, expected and observed state, and a link to
the official source. Do not infer production availability from a sandbox approval.
