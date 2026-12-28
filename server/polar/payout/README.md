# Payout freeze: inventory and cutover

Phase 0 of Issue ([#27](https://github.com/wura-io/polar/issues/27)), removal
of Merchant of Record operations. Baseline: `58169f972e`. This is a code
inventory, not evidence that any environment is empty or safe to cut over.

## What changes

- Web `0.1.0` (`WithdrawModal`, `hooks/queries/payouts.ts`) and mobile `1.2.0`
  (`hooks/polar/finance.ts`) use the private client (`2027-01`). Authorized
  `GET /v1/payouts/estimate` and `POST /v1/payouts/` now return 410, including
  for previously issued user tokens. A cached grant cannot bypass this.
  Keep list, CSV and invoice access for historical records. Do not map
  `payouts:read/write` or `transactions:read/write` to a future sales report.
- Public API versions `2026-04`, `2026-10`, `2027-01` do not publish these
  private routes. The organization capability stays a boolean, always false.
  Repository SDKs: Python `1.10.0b1`, TypeScript `1.10.0-beta.1`. Verify
  actual deployed builds, OAuth clients and outstanding grants separately.
- No creation, release, transfer, reversal, cancellation, manual payment or
  retry. Backoffice refresh and signed `/v1/integrations/stripe/webhook-connect`
  events (`payout.updated`, `payout.paid`, `payout.failed`) reconcile existing
  attempts only. The `payout_status_update` trigger still derives payout status
  from attempts. A missing attempt needs investigation, not another POST.
- Payout account onboarding, rejection, deletion, `organization.sync_payout_account_website`,
  `payout_account.reject_stripe_account`, payout invoices, ledger helpers and
  upstream account-management scripts still exist. Do not run account cleanup
  or rejection scripts during reconciliation. This freeze does **not** prove
  direct ownership of Stripe charges or make the existing checkout safe to launch.

## Before any deployment or rollback

1. Inventory each environment separately. Reconcile pending, held, failed and
   in-transit payouts with the original provider and owner, including transfers
   without an attempt, attempts without a provider ID and partial payments.
   An absent local ID does not rule out a provider-side success. Preserve
   restricted backups, keys and invoice objects; test restore before any cut.
   Never issue a final payout, auto-reverse or write off an unresolved amount.
2. Prevent old versions from moving money **before** deploying: require an
   independently enforced provider permission restriction for transfers,
   reversals and payouts, or keep the old processes isolated. Do not revoke
   access needed for charge, refund or dispute reconciliation. Block old
   API/backoffice writers and isolate old schedulers, workers and replay tools.
   Confirm no in-flight requests remain. This code cannot stop a running old
   binary or undo a request already accepted by a provider.
3. Inspect `tasks` (outbox), `scheduled_crons`, delayed messages, retries,
   unacknowledged deliveries and dead letters in Redis/Dramatiq and any enabled
   SQS queues or schedules. Separate the seven legacy actors in `tasks.py`
   from safe work **before** resuming consumption. Never purge shared queues.
   Keep `subscription.cycle`, payment, refund, dispute and webhook processing
   available on protected workers. Deploy protected consumers before resuming
   producers. The new scheduler ignores the old hourly cursor; a stale message
   reaching the new worker fails without retry. Check dead-letter retention
   and preserve evidence separately; do not replay these messages.
4. Check the 410s, unchanged ledger, absence of new attempts and provider
   writes, and successful reconciliation. Roll back only to a build carrying
   the freeze. Keep the external restriction in place. Do not remove the
   legacy actor registrations while any producer, outbox or broker can replay.

## Read-only checks

Run on an authorized, isolated snapshot. Keep results private. These counts
include history; inspect soft-deleted records separately. Never sum attempts
with payouts or combine currencies. No rows in `tasks` does not mean the
broker is empty.

```sql
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT processor, status, currency, count(*), sum(amount), count(invoice_path)
FROM payouts GROUP BY 1, 2, 3;
SELECT processor, status, currency, count(*), sum(amount),
       count(*) FILTER (WHERE processor_id IS NULL) AS unlinked
FROM payout_attempts GROUP BY 1, 2, 3;
SELECT p.status, p.currency, count(*) AS transferred_without_attempt
FROM payouts p
WHERE EXISTS (SELECT 1 FROM transactions t
              WHERE t.payout_id = p.id AND t.transfer_id IS NOT NULL)
  AND NOT EXISTS (SELECT 1 FROM payout_attempts a WHERE a.payout_id = p.id)
GROUP BY 1, 2;
SELECT actor, queue_name, count(*), min(eta), max(eta)
FROM tasks GROUP BY 1, 2;
SELECT job_name, next_run_at FROM scheduled_crons WHERE job_name LIKE 'payout.%';
SELECT source, task_name, count(*) FROM external_events
WHERE handled_at IS NULL GROUP BY 1, 2;
SELECT processor, status, currency, count(*), sum(amount)
FROM refunds GROUP BY 1, 2, 3;
SELECT currency, count(*), sum(refunded_amount_v2)
FROM orders WHERE status = 'partially_refunded' GROUP BY 1;
SELECT payment_processor, status, currency, count(*), sum(amount)
FROM disputes GROUP BY 1, 2, 3;
SELECT count(*) AS unused_grants FROM account_credits
WHERE amount > used AND deleted_at IS NULL AND revoked_at IS NULL
  AND (expires_at IS NULL OR expires_at > now());
SELECT currency, count(*) AS nonzero_wallets FROM (
    SELECT wallet_id, currency FROM wallet_transactions
    GROUP BY 1, 2 HAVING sum(amount) <> 0
) AS balances GROUP BY 1;
SELECT environment, enabled, deleted_at IS NOT NULL AS archived, count(*)
FROM asaas_connections GROUP BY 1, 2, 3;
SELECT status, currency, count(*), count(legacy_stripe_subscription_id),
       min(current_period_end) FROM subscriptions GROUP BY 1, 2;
SELECT status, cutover_status, count(*) FROM merchant_migration_records
WHERE type = 'subscription' GROUP BY 1, 2;
ROLLBACK;
```

## Dependencies to preserve

- `organizations.account_id` is required and unique. `accounts` is referenced
  by organizations, payouts and transactions (`RESTRICT`), account credits
  (`CASCADE`) and users (`SET NULL`). `payout_accounts` is referenced by
  organizations (`SET NULL`) and payouts (`RESTRICT`). Attempts cascade from
  payouts. `transactions.payout_id` references payouts; `payout_transaction_id`
  points back to transactions. Preserve transfer and reversal IDs. Compare PDF
  references with objects in `POLAR_S3_PAYOUT_INVOICES_BUCKET_NAME`.
- Match `subscriptions` and migration cutover records against actual Stripe
  Billing and source-provider schedules. A legacy ID is not proof of a live
  schedule. Ensure one billing owner per cycle. Asaas renewals use the billing
  engine, not a second PSP subscription. Keep inactive connections needed by
  `checkouts.asaas_connection_id` and `asaas_card_tokens.connection_id`.
- Verify key ownership and availability, **not values**: global
  `POLAR_STRIPE_SECRET_KEY`, `POLAR_STRIPE_PUBLISHABLE_KEY`,
  `POLAR_STRIPE_WEBHOOK_SECRET`, `POLAR_STRIPE_CONNECT_WEBHOOK_SECRET`,
  `POLAR_STRIPE_ACCOUNT_RISK_WEBHOOK_SECRET`, encrypted Asaas keys and webhook
  secrets by organization/environment, migration credentials, KMS encryption
  and signing keys, token hash secrets and `POLAR_SECRET`. Verify the API and
  worker can still validate historical tokens and events. Do not export payloads.
