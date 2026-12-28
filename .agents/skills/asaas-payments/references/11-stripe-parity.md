# Review both paths

| Boundary | Shared contract | Difference to preserve |
| --- | --- | --- |
| SDK and checkout link | Products, optional currency, Polar URL | New sessions resolve provider; existing sessions do not switch |
| Browser | Native form and completion | No Stripe.js dependency on the Asaas path |
| Success | One payment, paid order and applicable grants | Only Stripe enqueues `order.balance` |
| Refund | Same API and statuses, tax and access rules | No Stripe balance transaction for Asaas |
| Dispute | Polar lifecycle and events | No Stripe accept or auto-accept for Asaas |
| Renewal | Polar cycle owns order and invoice | Never apply Stripe-specific retry codes to Asaas |

Check free checkouts and unsupported recurring scenarios as well as successful
payments. Keep unsupported cases explicit. Run the affected existing Stripe
tests alongside provider-specific tests; never take passing card tests as
evidence for recurring payments, Pix or boleto.
