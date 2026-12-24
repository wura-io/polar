# Questions to settle with evidence

| Uncertainty | Safe behavior | Evidence needed |
| --- | --- | --- |
| [Partial card refunds](https://github.com/wura-io/polar/issues/4) | Disabled for initiation in Polar. On 2026-12-24 a same-day sandbox request returned HTTP 400 `invalid_action`; no money was returned. Do not assume a fixed waiting period or schedule a retry. | Confirm the [provider rules](https://docs.asaas.com/reference/estornar-cobranca) and test an older sandbox payment. Before re-enabling, verify reference matching, cumulative totals, tax, benefits and replay safety with two equal partial refunds. |
| Missing refund description | Never infer a partial refund from amount alone or resend. Only accept a single unlabelled DONE that covers the entire verified, undisputed, REFUNDED payment and matches a submitted full request with no prior returns. | In sandbox both payment and refunds GETs omitted the description for a full card refund. Check partial refunds separately. |
| Crash between durable claim and POST | Treat as unresolved; do not dispatch again automatically | Verify provider history and job state before manual resolution |
| Notification before resource update | Retry reads, not the money movement | Capture ordering and verify one transition when the read catches up |
| Off-session card debit | Keep the public recurring checkout blocked. The local rehearsal uses the current buyer IP and manual renewal. Never use the server or a past checkout IP. | Obtain the Asaas rule for `remoteIp` with `creditCardToken` on `/payments` when no buyer is present. Test an authorized sandbox cycle without creating a second schedule. |
| Card replacement during renewal | Block replacement while any attempt is pending. Reject a repeated token for different card details. | Validate distinct Visa and Mastercard tokens in the sandbox, the card actually charged and the next cycle. |
| Subscription parity | No immediate paid plan changes or merchant-initiated subscription refunds. One-time refunds remain full only. | Validate proration, account isolation, access events, full refunds and webhook delivery before broader rollout. |
| New payment method or status | Do not grant access by default | Confirm the current API contract and add sanitized fixtures |

Record environment, date, operation, expected and observed state, and a link to
the official source. Do not infer production availability from a sandbox approval.
