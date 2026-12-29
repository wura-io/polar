# ADR-0018: One public organization, two business environments

Authorize the principal first. Select exactly one operational organization per principal.

**Status**: Proposed

**Area**: Cross-cutting

**Date**: 2026-12-29

## Context

The installation must process real and test purchases concurrently, even with the same
credential, API URL and external IDs. Most business data is already partitioned by
`organization_id`, but deployment settings, provider selection and some deliveries
assume one environment per process.

## Decision

Keep the public organization as Production and create one private, empty Sandbox row
linked by immutable `sandbox_of_id` in the same transaction. Authorize public IDs,
membership, SSO, scopes and roles on the principal; map those IDs to operational IDs
for business queries and writes, and project the principal identity on output.

## Consequences

- The principal owns slugs, domains, platform identity, users and tokens. Neither
  renaming nor blocking it requires updating a copy. Never issue a child credential.
- `Polar-Environment` selects data, not permissions. Omission means Production for
  authenticated business requests. Reject ambiguous headers, missing pairs and
  unsupported operations. A token with write access can write to both environments.
- A bound checkout, portal session, worker or callback follows its stored resource and
  original provider connection, not a dashboard preference or `POLAR_ENV`.
- Raw organization queries, external-ID filters, exports, caches and streams must
  distinguish public and operational IDs. Platform fan-out, transactional email,
  grants and payment dispatch need independent checks before enabling those flows.
- Provisioning does not classify historical transactions. A legacy test connection
  on a principal requires review, never automatic promotion or migration.

## Rollout and rollback

1. Reject `Polar-Environment` at ingress during the transition. Verify that the
   proxy preserves duplicate headers or rejects them. An old API may silently
   execute a Sandbox request against Production. Keep old SDKs on Production.
2. Rehearse `ef28f84c1552` on a representative copy. Schedule a maintenance
   window: adding the constraints and partial index scans `organizations` under
   lock. The five-second lock timeout limits acquisition, not execution.
3. Pause organization creation before deploying the first pairing writer.
   Replace all API, worker, scheduler and backoffice processes before resuming.
   Drain old workers first. Do not allow old readers to discover private rows.
4. From `server/`, run `uv run -m scripts.provision_organization_sandboxes`
   without flags. Review skipped principals against their original gateway
   accounts and history. Keep them unpaired until resolved. With approval, use
   `--execute` and repeat the dry run. Expect zero eligible rows; skipped rows
   produce a nonzero exit even if all eligible batches succeeded.
5. Before enabling clients, verify identical-token read/write isolation, revocation,
   missing-pair rejection, public IDs, cache separation and no live deliveries.
   Verify the dashboard's environment probe, the checkout banner (including
   embeds), session-bound portal access and a signed webhook replay to a test
   destination. Sandbox endpoints must not inherit platform destinations.
   Enable the dashboard and SDK clients only after the API and workers pass
   these checks. Use version `2027-01` for the webhook environment field.
6. To suspend new tests, reject Sandbox at ingress, including malformed and
   repeated selectors. Never strip the header. Keep aware readers, workers,
   bound callbacks and reconciliation running. Do not undo the schema after
   pairing; downgrade refuses to orphan existing test records.

## Alternatives considered

- **Switch the deployment or provider keys**: simultaneous clients and retries would race.
- **Add environment columns to every resource**: would require changing every organization
  uniqueness constraint, relation and query, including historical records.

## References

- Issue ([#43](https://github.com/wura-io/polar/issues/43)) - organization environments.
- [ADR-0003](0003-request-scoped-unit-of-work.md), [ADR-0005](0005-auth-subject-and-scopes.md),
  [ADR-0014](0014-agent-auth-subject.md), [ADR-0017](0017-direct-provider-payments.md).
