# Reproducible validation

[Multi-organization acceptance](https://github.com/wura-io/polar/issues/8)

From `server/`, run the scoped suites for the change, for example:

```sh
uv run pytest tests/checkout/test_asaas.py tests/integrations/asaas tests/refund tests/dispute
```

Use the existing Docker instance (`local-environment`). Use `local-login` for
the dashboard and `local-logs` for errors. For external operations, agree on the
target account and exact change first. Do not expose the local stack or register
webhooks as a side effect of running tests.

Use two independent accounts with differently priced BRL products and a USD
control. Create a checkout via the Polar SDK and via a link. Check approval,
refusal, timeout, delayed receipt and refund. Replay a notification with the
same ID, another ID, then the wrong account. Verify order, payment, grant,
notification and balance counts. A synthetic POST against a real sandbox
payment tests reconciliation, not internet delivery from Asaas.
