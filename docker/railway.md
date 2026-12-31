# Railway: trusted checkout proxy

This runbook applies to the IPv6-only private network where `polar-web` serves
the public origin and rewrites `/api` to `polar-api`. It is not an AWS default.

## Why the buyer address matters

On `f5350c1104` the hosted checkout and SDK 1.1.0 both use `POST /api/v1/checkouts/client/{client_secret}/confirm`
for Sandbox. `/confirm-asaas` is for Production capture. Both depend on the
ASGI client address. With Gunicorn's loopback-only default, Uvicorn ignores
forwarding information from the private web service. Even an IPv4 buyer then
appears as the web service's IPv6 peer. Polar rejects the confirmation before
card tokenization. A customer webhook is not proof of payment.

## Configure `polar-api` only

1. Verify that the [Railway HTTP edge](https://docs.railway.com/networking/public-networking/specs-and-limits)
   replaces caller-supplied forwarding information. Keep `polar-web` listening
   on IPv4 only in this IPv6-only private network. Check that neither service
   has a TCP proxy, the API has no public domain, and untrusted clients cannot
   bypass the edge to reach the web listener. Recheck before enabling dual stack.
2. Save the current Railway **Start Command**. Wait for the web rollout to
   finish. From the API container, verify that the active web peer matches
   [private DNS](https://docs.railway.com/networking/private-networking/how-it-works).
   Compare in memory; do not print the addresses.
3. Prepend the following **single line** and a space to the existing API
   command, keeping `uv run gunicorn` and all its arguments after `--`:

   ```sh
   sh -ec 'web=$(getent hosts polar-web.railway.internal | grep -Eo "^f[cd][[:xdigit:]]{2}:[[:xdigit:]:]+" | sort -u | paste -sd, -); test -n "$web"; export FORWARDED_ALLOW_IPS="$web"; exec "$@"' --
   ```

   The prefix exports only the exact private IPv6 addresses returned for the
   web service. It refuses to start without a match. Gunicorn accepts addresses
   and networks, not hostnames. Do not use `*`, a private subnet, or an address
   copied from logs. Do not set a second override in Railway variables.
4. Deploy the API. This changes client address and scheme resolution for **all**
   requests from that peer, including authentication, rate limits and both
   checkout environments. No worker or checkout code change is needed.

**Rotation:** Gunicorn reads the list at startup. After any web redeploy,
restart or scale event, wait for the old replicas to drain, then restart
`polar-api` and repeat the checks. A stale list can reject the new proxy or
trust a reassigned address. A simultaneous deploy does not guarantee order.

## Verify and roll back

- Check `/healthz` internally and `/api/healthz` publicly. Health alone does
  not prove forwarding. Verify that the ASGI client matches the edge buyer
  rather than another proxy. Uvicorn uses the rightmost untrusted forwarded
  address, not a fixed hop count. A forged prefix must not win. An untrusted
  peer must not override its address. IPv6 and missing buyer addresses must
  still fail card validation.
- Use a new synthetic monthly BRL checkout with `environment=sandbox`, Asaas,
  the official `visa` selector and explicit renewal consent. For a Brazilian
  billing address, include `country`, `state` and `city`. Confirm once.
  On timeout, reconcile by reading the original attempt; never resend.
  Verify `succeeded`, one paid order and one active subscription. Only record
  address family, presence, trust decisions and sanitized outcomes.
- If forwarding is incorrect or the new deployment fails, restore the saved
  API start command and redeploy only `polar-api`. This restores loopback-only
  trust and the original card limitation. Never substitute a server address.
