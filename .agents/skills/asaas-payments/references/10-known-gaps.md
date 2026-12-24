# Questions to settle with evidence

| Uncertainty | Safe behavior | Evidence needed |
| --- | --- | --- |
| Refund description missing or altered | Do not infer the request from amount or resend | Compare the response and subsequent GET after a partial refund, including two equal amounts |
| Crash between durable claim and POST | Treat as unresolved; do not dispatch again automatically | Verify provider history and job state before manual resolution |
| Notification before resource update | Retry reads, not the money movement | Capture ordering and verify one transition when the read catches up |
| Card replacement during renewal | Keep an in-flight attempt pinned | Check which token funded the existing payment and the next cycle |
| New payment method or status | Do not grant access by default | Confirm the current API contract and add sanitized fixtures |

Record environment, date, operation, expected and observed state, and a link to
the official source. Do not infer production availability from a sandbox approval.
