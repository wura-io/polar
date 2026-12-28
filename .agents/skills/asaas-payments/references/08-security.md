# Security review

[PCI DSS](https://docs.asaas.com/docs/pci-dss-1) |
[Secrets](../../../../adr/0008-encrypt-secrets-at-rest.md)

Use the typed auth dependencies and resource permissions already required by
Polar. Keep API keys, webhook secrets and reusable charge tokens encrypted and
server-side. Never log raw payloads, tokens, PAN, CVV, taxpayer IDs or provider
error bodies. Check telemetry and validation errors, not just successful JSON.

Verify that input cannot select another organization's credentials, override
the amount, use a Stripe confirmation on Asaas or use a sandbox key in production.
Test key rotation, deactivation and old sessions. Tokenization alone does not
remove PCI responsibilities for a page collecting card data.
