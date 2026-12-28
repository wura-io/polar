# ADR-0017: Route payments to the seller's provider account

Keep billing and sales reporting separate from settlement.

**Status**: Proposed

**Area**: Cross-cutting

**Date**: 2026-12-28

## Context

The hosted upstream sells on behalf of merchants. This distribution provides billing software. A platform-owned payment account or a fallback to a global key would change who receives the buyer's money.

## Decision

Pin charges, refunds and reconciliation to the seller's connection and environment. Reject unsupported payment routes before dispatch. Use PostgreSQL payment evidence for sales and sealed usage for billing. Don't provision upstream infrastructure from the fork.

## Consequences

- Orders describe what was sold. A confirmed payment establishes the sale. Provider settlement is not a second sale.
- Initialize the fork with an empty database and separate queues. The initial revision creates only the fork's schema. It does not upgrade an upstream database. Never replay money movement to fill a reporting gap.
- A missing fee, exchange rate or effective date can make a metric unavailable. Don't convert currencies at parity.
- Operators provide KMS, storage, durable queues and database backups independently of the infrastructure tool. ADR-0006, ADR-0008 and ADR-0010 still apply.

## References

- Issue ([#27](https://github.com/wura-io/polar/issues/27)), direct payments and net sales.
