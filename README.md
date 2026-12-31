# Polar

This fork orchestrates payments and manages billing. Each organization sells
its own products, connects its provider account and handles customer support.
The provider handles settlement. Polar never holds funds, calculates sales tax,
charges a platform commission or pays out merchants.

- [Asaas cards: Production, Sandbox and renewals](server/polar/integrations/asaas/README.md)
- [Railway: trusted checkout proxy](docker/railway.md)
- [AbacatePay stores and card access](server/polar/integrations/abacatepay/README.md)
- [Mercado Pago sellers and production gates](server/polar/integrations/mercadopago/README.md)
- [Net sales, provider fees and incomplete evidence](docs/features/finance/net-sales.mdx)
- [Local development](DEVELOPMENT.md)

## Production and Sandbox

Choose **Go to Sandbox** in the dashboard and check for the yellow banner
before creating test data. **Exit Sandbox** returns to Production. Both use
the same login, public organization and permissions. Token revocation affects
both. Products, customers, payment connections and webhook destinations are
separate. Nothing is copied when you switch.

For API requests, use the same organization token and API URL, including
`/api` if your installation uses it. The dashboard does not select the
environment for your application. To list test products:

```sh
curl --fail-with-body "$POLAR_API_URL/v1/products/" \
  -H "Authorization: Bearer $POLAR_ACCESS_TOKEN" \
  -H "Polar-Version: 2027-01" \
  -H "Polar-Environment: sandbox"
```

**Omitting the environment selects Production.** Never retry a failed Sandbox
request without the header. Older clients may omit it and older servers may
ignore it. Follow the [rollout and rollback plan](adr/0018-organization-environments.md#rollout-and-rollback)
before enabling Sandbox on an existing installation.

Connect providers under **Settings > Payments > Payment providers** in each
environment. New BRL checkouts use that environment's default unless you set
`payment_provider` explicitly. An unavailable provider never falls back to
another one. Existing checkouts keep their original connection. Asaas supports
fixed BRL purchases and authorized monthly or yearly card subscriptions.
Production can move real money. Sandbox only accepts test cards. The live
path has been tested with simulated responses, not certified against real
accounts. A Stripe server key does not enable paid checkout. Free purchases
without payment setup don't require a provider.

## Contributions

> [!IMPORTANT]
> We're not accepting contributions from outside collaborators at this time. See [`CONTRIBUTING.md`](./CONTRIBUTING.md) for how to report bugs, request features or disclose security issues.

Our [`DEVELOPMENT.md`](./DEVELOPMENT.md) file contains everything you need to know to configure your development environment.

### Contributors

<a href="https://github.com/polarsource/polar/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=polarsource/polar" />
</a>

<sub>♥️🙏 To our `pyproject.toml` friends: [FastAPI](https://github.com/tiangolo/fastapi), [Pydantic](https://github.com/pydantic/pydantic), [Dramatiq](https://github.com/Bogdanp/dramatiq), [SQLAlchemy](https://github.com/sqlalchemy/sqlalchemy), [Githubkit](https://github.com/yanyongyu/githubkit), [sse-starlette](https://github.com/sysid/sse-starlette), [Uvicorn](https://github.com/encode/uvicorn), [httpx-oauth](https://github.com/frankie567/httpx-oauth), [jinja](https://github.com/pallets/jinja), [blinker](https://github.com/pallets-eco/blinker), [pyjwt](https://github.com/jpadilla/pyjwt), [Sentry](https://github.com/getsentry/sentry) + more</sub><br />
<sub>♥️🙏 To our `package.json` friends: [Next.js](https://github.com/vercel/next.js/), [TanStack Query](https://github.com/TanStack/query), [tailwindcss](https://github.com/tailwindlabs/tailwindcss), [openapi-typescript-codegen](https://github.com/ferdikoomen/openapi-typescript-codegen), [axios](https://github.com/axios/axios), [radix-ui](https://github.com/radix-ui/primitives), [cmdk](https://github.com/pacocoursey/cmdk), [framer-motion](https://github.com/framer/motion) + more</sub><br />
<sub>♥️🙏 To [IPinfo](https://ipinfo.io) that provides IP address data to help us geolocate customers during checkout.</sub>

## License

Licensed under [Apache License, Version 2.0](https://www.apache.org/licenses/LICENSE-2.0).
