# Account and API requests

[Connections](https://github.com/wura-io/polar/issues/2) |
[Account status](https://docs.asaas.com/reference/consultar-situacao-cadastral-da-conta) |
[Retries](https://docs.asaas.com/docs/retries-e-idempot%C3%AAncia)

Use `https://api-sandbox.asaas.com/v3` for sandbox. Never fall back to production.
Use `httpx2`, the repository TLS context, `access_token` from the connection and
an identifying `User-Agent`. Validate the key against `/myAccount/status` before
binding it. Rotation must preserve account identity. Reconciliation may read an
inactive historical connection; that is not permission to initiate new charges.

Keep money in integer cents in Polar. Convert at the BRL API boundary and verify
decimal precision on return. Check status and the documented error code, not an
error message substring. Respect rate limits; back off transient reads.

`externalReference` correlates a resource but does not enforce uniqueness.
For a timed-out card creation, query `/payments` by reference. Zero matches is
not proof of failure; multiple matches require investigation. Check the ID and
amount even when exactly one match is returned. Do not assume an idempotency header.
