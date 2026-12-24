# Questions to settle with evidence

| Uncertainty | Safe behavior | Evidence needed |
| --- | --- | --- |
| Missing refund description | Never infer a partial refund from amount alone or resend. Only accept a single unlabelled DONE that covers the entire verified, undisputed, REFUNDED payment and matches a submitted full request with no prior returns. | In sandbox both payment and refunds GETs omitted the description for a full card refund. Check partial refunds separately. |
| Crash between durable claim and POST | Treat as unresolved; do not dispatch again automatically | Verify provider history and job state before manual resolution |
| Notification before resource update | Retry reads, not the money movement | Capture ordering and verify one transition when the read catches up |
| Card replacement during renewal | Keep an in-flight attempt pinned | Check which token funded the existing payment and the next cycle |
| New payment method or status | Do not grant access by default | Confirm the current API contract and add sanitized fixtures |

Record environment, date, operation, expected and observed state, and a link to
the official source. Do not infer production availability from a sandbox approval.
