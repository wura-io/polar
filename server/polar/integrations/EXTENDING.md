# Adding a payment gateway to Polar

Use this handbook to take a new payment processor from an API evaluation to a
controlled rollout. Start with one payment method, one currency and one merchant
in a sandbox. Prove that a lost response can't charge the buyer twice before
you add automatic renewals.

**Polar decides what the customer owes and what they receive. The gateway
executes the financial operation and supplies evidence of its outcome.** Keep
the merchant API, checkout, orders, invoices, subscriptions, benefits and
outgoing webhooks in Polar.

There is no `PaymentGateway` base class or registry to implement. The current
interfaces are models, service methods and worker contracts. Some still assume
a specific processor. This guide names those assumptions so you can change the
right boundary instead of copying an existing integration.

## Contents

1. [Define the contract](#1-define-the-contract)
2. [Find the extension points](#2-find-the-extension-points)
3. [Bind accounts and store credentials](#3-bind-accounts-and-store-credentials)
4. [Route and confirm a checkout](#4-route-and-confirm-a-checkout)
5. [Dispatch a payment safely](#5-dispatch-a-payment-safely)
6. [Reconcile notifications and polling](#6-reconcile-notifications-and-polling)
7. [Add subscriptions and recovery](#7-add-subscriptions-and-recovery)
8. [Handle refunds and disputes](#8-handle-refunds-and-disputes)
9. [Update the UI and API clients](#9-update-the-ui-and-api-clients)
10. [Prove the integration works](#10-prove-the-integration-works)
11. [Roll out and operate the gateway](#11-roll-out-and-operate-the-gateway)

## 1. Define the contract

A **processor** identifies the payment system. A **connection** identifies
the account and environment you're authorized to use. A **payment method**
identifies how the customer pays. A **payment attempt** is one effort to
collect a particular amount. Don't add a processor enum member for each
method, account or attempt.

Before writing code, fill out this table for each method. Link the provider's
versioned documentation and record what you actually observed in its sandbox.
Mark unknown capabilities as unsupported until you can verify them.

| Decision | Questions to answer |
| --- | --- |
| Funds and liability | Who sells to the buyer, receives funds, pays fees, remits taxes, issues refunds and bears chargebacks? Is settlement direct to the merchant or through a platform balance? |
| Eligibility | Which environments, countries, currencies, amount limits, price types and billing intervals work? What happens below the minimum? |
| Collection | Can the native checkout use a hosted field, a single-use token, a saved mandate or an asynchronous payment instruction? What requires the buyer to return? |
| Finality | Which facts prove authorization, capture, cancellation, expiry and settlement? Can an expired or declined payment succeed later? |
| Identity | Are customer, charge, refund and event IDs unique globally or only within one account? How do you verify account ownership? |
| Retry safety | Which operations support idempotency keys? For how long, with what scope and payload rules? Can you look up an operation after a timeout? |
| Notifications | How are deliveries authenticated? What response acknowledges them? How do retries, ordering, replay and missed-event recovery work? |
| Recurrence | Can Polar initiate subsequent charges? What consent, token lifetime, issuer authentication and cancellation rules apply? |
| Adjustments | Can you void an authorization, refund a capture in full or in part, and observe a dispute, reversal or refund made outside Polar? |

For example, a bank transfer may support a one-time instruction and delayed
confirmation but no reusable mandate. Implement the instruction, expiry and
reconciliation paths. Don't advertise automatic renewal or invent a card token
to fit a card-oriented API. A second method on an existing processor may need
only a new confirmation variant and state mapping.

Document the first supported combination and the fallback for every other
combination. Distinguish **not selected** from **selected but unavailable**.
An organization without a matching configuration can use the default route.
A disabled credential on an existing payment is not permission to try another
merchant account.

## 2. Find the extension points

Read the [server conventions](../../AGENTS.md) and [architecture decisions](../../../adr/README.md).
Trace one purchase and one renewal separately. They meet at an order, but only
the purchase starts with a checkout to fulfill.

| Boundary | Existing code | What to extend |
| --- | --- | --- |
| Processor identity | [PaymentProcessor](../enums.py), [Checkout](../models/checkout.py), [Payment](../models/payment.py), [PaymentMethod](../models/payment_method.py) | Add a stable processor value. Audit explicit comparisons, defaults and branches that assume there are only two processors. |
| Account selection | [CheckoutService](../checkout/service.py), [CheckoutLinkService](../checkout_link/service.py), [current account resolver](asaas/service.py) | Select once for a new session. Persist the destination. Resolve historical operations from their origin. |
| Confirmation | [CheckoutConfirm](../checkout/schemas.py), [checkout endpoints](../checkout/endpoints.py), [checkout tasks](../checkout/tasks.py) | Accept only the selected method's input. Convert verified outcomes into checkout transitions. |
| Financial attempts | [PaymentRepository](../payment/repository.py), [PaymentService](../payment/service.py), [payment method service](../payment_method/service.py) | Persist an attempt and safe display fields. `upsert_from_stripe_*` methods expect Stripe objects. |
| Existing invoices | [OrderService](../order/service.py), [order tasks](../order/tasks.py), [order amounts](../order/amounts.py) | Dispatch the appropriate attempt, keep the order locked and settle or fail it through the existing handlers. |
| Billing | [scheduler](../subscription/scheduler.py), [SubscriptionService](../subscription/service.py), [billing entries](../billing_entry/service.py) | Reuse cycles, pending updates, proration, dunning and access changes. |
| Event delivery | [ExternalEvent](../models/external_event.py), [ExternalEventService](../external_event/service.py), [outgoing webhooks](../webhook/service.py) | Persist incoming notifications. Let Polar's domain transitions emit merchant events. |
| Adjustments | [RefundService](../refund/service.py), [DisputeService](../dispute/service.py) | Extend the merchant request and provider reconciliation paths independently. |

Two examples illustrate different choices. [Stripe's payment handler](stripe/payment.py)
resolves provider objects and queues Polar actors. The [Asaas reconciler](asaas/reconciliation.py)
fetches the charge and invokes the checkout service in the worker. Neither
provider's object model is the interface for the next gateway.

### Organize the adapter

Create `server/polar/integrations/<provider>/`. Add files as responsibilities
appear. A typical layout is:

```text
<provider>/
  __init__.py
  client.py          HTTP transport, authentication, timeouts, response parsing
  schemas.py         typed inputs, provider responses and notification envelopes
  service.py         account verification, eligibility and operation orchestration
  repository.py      queries for provider-owned records
  endpoints.py       settings and inbound notifications
  tasks.py           thin, named Dramatiq actors
  reconciliation.py  verify provider facts and translate them into Polar transitions
```

Keep provider status strings, SDK exceptions and wire formats inside the adapter.
For each capability, define the minimum input and output your caller needs:

| Operation | Inputs from Polar | Result the caller needs |
| --- | --- | --- |
| Verify a connection | Environment and proposed credentials | Stable remote account identity and available permissions |
| Select a destination | Organization, currency and checkout context | Processor and binding, or an explicit unsupported result |
| Submit an operation | Bound account, immutable attempt reference, amount, currency and authorized method | Remote ID if known, outcome, safe next action or uncertainty |
| Read an operation | Original binding and remote ID or correlation reference | Verifiable identity, money, current state and adjustments |
| Accept a notification | Original request and authentication material | Authenticated account, delivery identity, event type and resource reference |

These are design contracts, **not** methods to import. Extract a shared
function when multiple callers make the same decision. For example, today's
`resolve_checkout(session, organization_id, currency)` lives in a provider
module and returns a processor plus an optional connection ID. When adding
another selectable account, move selection policy to a shared owner. Don't
chain resolvers that each return Stripe when they don't match: the first
default would hide every later provider.

Register routes in [api.py](../api.py) and import the actor module in
[tasks.py](../tasks.py). Define ORM models under [models](../models/__init__.py)
and register them there. Use `RepositoryBase.from_session` through the concrete
repository. Keep queries in repositories, eager-load required relationships
and pass related ORM objects when creating records. Use `AsyncReadSession` for
reads and `AsyncSession` for writes and row locks.

## 3. Bind accounts and store credentials

1. Derive the environment on the server. Configure trusted API origins, TLS,
   request timeouts and environment-specific credentials. Never send a key to
   a URL supplied by the buyer or a webhook.
2. Verify the proposed credentials with a read-only account request. Persist
   the returned identity, not the merchant's typed account name. A successful
   connection test doesn't prove permission to capture or refund.
3. Authorize settings reads and writes separately. See the
   [organization settings routes](asaas/endpoints.py) for `AuthorizeOrgManageUserRead`
   and `AuthorizeOrgManageUser`. For user-scoped queries use
   `select_accessible_org_ids` or `get_accessible_org_ids`, not raw membership.
4. Serialize concurrent account changes. Enforce ownership and routing
   uniqueness in the database as well as the service. If merchants can share
   a platform account, identify the subaccount or other authoritative tenant
   boundary explicitly. Reject ambiguous bindings.
5. Rotate credentials in place only after verifying the same remote identity.
   Switching destinations creates a new binding for future work. Retain enough
   history to verify late captures, refunds and disputes for the original one.

The [connection model](../models/asaas_connection.py) illustrates a dedicated
merchant account. It isn't a universal schema. For a platform credential,
store the credential in server configuration and persist the merchant's
authorized routing identity, not copies of the platform key.

### Protect secrets at every boundary

Follow [ADR-0008](../../../adr/0008-encrypt-secrets-at-rest.md) and the
[encryption helpers](../kit/encryption.py). Use row-bound `EncryptedStringType`
for recoverable secrets, a keyed hash for lookup by value, or both when both
operations are necessary. `SecretStr` masks representations; it doesn't encrypt
a database column. Expose only safe settings such as status and an account suffix.

Keep credentials, reusable tokens, raw payment details and challenge URLs out
of public metadata, jobs, exception bodies, traces and logs. Check validation
failures too: a union error can echo the rejected input. Mark only approved
operational identifiers with `LoggableField`. See
[ADR-0013](../../../adr/0013-minimize-personal-data-in-telemetry.md).

### Check identifier scope before planning a migration

| Record | Current uniqueness | Consequence |
| --- | --- | --- |
| [Payment](../models/payment.py) and [Refund](../models/refund.py) | `processor_id` alone, within each table | A lookup filtered by processor doesn't prevent an insert collision across processors or accounts. |
| [PaymentMethod](../models/payment_method.py) | `(processor, processor_id, customer_id)` | A method ID isn't a global customer identity or authorization to charge. |
| [Dispute](../models/dispute.py) | `(payment_processor, payment_processor_id)` for processor disputes | Check whether two accounts can receive the same dispute ID. |
| [ExternalEvent](../models/external_event.py) | `(source, external_id)` | Scope account-local event IDs to the binding. |

If IDs can collide, design a reversible internal namespace or a separate
mapping to the original remote ID. Use the same mapping for writes, lookups,
webhooks, refunds and support tools. Never send a synthetic ID to the provider.
Test two accounts that both return `42`. If the schema needs to change,
ship additive migrations separately under
[ADR-0006](../../../adr/0006-migration-and-backfill-safety.md).

## 4. Route and confirm a checkout

Follow `CheckoutService.create`, `checkout_link_create`, `_update_checkout`,
`confirm` and `_confirm_inner` in [checkout/service.py](../checkout/service.py).

1. Resolve the organization, product, price and presentment currency using
   Polar's existing validation. Apply the same selection policy to direct
   sessions and sessions opened from a link. A reusable link isn't an attempt.
2. Persist `Checkout.payment_processor` and the account binding on the session.
   The current `asaas_connection_id` is provider-specific. Don't put another
   provider's ID in it. Reject a currency or product edit that would silently
   move the checkout to a different destination. Ask for a new session.
3. Expose only supported `payment_method_types`. Check recurring eligibility,
   method setup, trial, discount, seat and usage-based cases independently.
   Recheck on the server at confirmation, even if the UI hides the option.
4. Extend `CheckoutConfirm` and `get_checkout_confirm_discriminator_value`
   when the new method needs distinct input. Reject mixed credentials,
   wrong-processor tokens and raw card fields without reflecting their values.
   Preserve existing variants. The processor, account and amount come from
   Polar, not from this payload.
5. Use the final `checkout.total_amount` and currency. Keep amounts in integer
   minor units. Convert once at the gateway boundary using the currency's
   exponent and exact decimal arithmetic. Don't assume every currency has
   two fractional digits. Compare gross to gross, not to net proceeds.
6. Distinguish no payment, setup only and payment now. A free order needs no
   debit. A trial can still require a reusable method and explicit consent.
   Don't manufacture a successful zero-value gateway charge.

### Decide when the buyer gets access

`confirmed` means the checkout was submitted. It does **not** mean paid.
Use the following mapping as a starting point. Document the exact provider
states and evidence for each row in the new integration.

| Observed outcome | Polar action |
| --- | --- |
| Awaiting buyer, risk review, authorization only or unknown outcome | Keep the checkout confirmed. Persist a safe action or schedule verification. Don't fulfill. |
| Verified capture or equivalent final payment | Create or resolve the matching `Payment` and call `checkout_service.handle_success(session, checkout, payment=payment)` once under serialization, or enqueue `checkout.success` for the same transition. |
| Verified setup without a charge | Use the setup path with the validated `payment_method`. Let checkout fulfillment decide what order and subscription are due. |
| Definitive failure | Call `checkout_service.handle_failure`. Set `reopen=False` if reusing the session could collide with an existing charge. |
| Already fulfilled, later settlement or adjustment | Update the existing payment's settlement information or reconcile the adjustment. Don't fulfill again. |

`handle_success` requires a confirmed checkout. It is not a duplicate-event
filter. Lock and re-read first. Choose one fulfillment path; don't both call
the service and enqueue its actor. Don't independently create a subscription,
assign invoice numbers, grant benefits or emit `order.paid`.

For buyer authentication, bind the action to the checkout, payment and
account. Validate the destination against the provider's documented redirect
policy. Expire it, consume it once under a lock and prevent caching and
referrer leaks. A browser return, QR display or success screen proves nothing
about settlement. Poll or process a verified notification even if the buyer
never returns. See [challenge handling](asaas/challenge.py) for one example.

## 5. Dispatch a payment safely

Three protections solve different problems:

- An **order lock** prevents concurrent attempts on one invoice.
- A **dispatch claim** records that a particular operation may already have
  left Polar. It must survive a crash after the provider accepts the request.
- A **provider idempotency key**, where supported, makes a documented replay
  safe within the provider's scope and retention period. A searchable merchant
  reference alone doesn't do this.

Give every logical operation a stable reference. A checkout ID can work for a
single-use purchase. Use a new attempt ID for a legitimate retry on an existing
order and a refund ID for a refund. Keep the same ID across worker redelivery.
If creating an authorization and capturing it require separate writes, protect
each write independently.

```text
Request or billing task                 Dispatch worker              Reconciler
-----------------------                 ---------------              ----------
validate and lock
persist pending work
enqueue by Polar ID
commit at boundary  ----------------->  recheck eligibility
                                        consume durable claim
                                        send once
                                        response or timeout  ----->  read current state
Webhook or scheduled verification  ------------------------------>  verify ownership
                                                                     lock and re-read
                                                                     apply transition
```

Use `enqueue_job` and the [worker queue](../worker/_enqueue.py). Never call
`session.commit()` in application code. A flush isn't a durable claim. Prefer
separate request or actor boundaries for independently committed work
([ADR-0003](../../../adr/0003-request-scoped-unit-of-work.md)).
The [initial dispatch worker](asaas/tasks.py) uses a narrowly scoped
[`SQLAlchemyMiddleware.transaction()`](../worker/_sqlalchemy.py) for a claim
that must survive failure of the outer task. Treat this as an explicit
transaction-boundary decision, not a way to commit part of fulfillment.
An independent session can't see the outer session's uncommitted rows and
can block on its locks.

### Worked example: the provider accepted a debit but the response was lost

Order `O` has 1,250 minor units due. Attempt `A` owns the payment lock. The
worker submits `A`, loses the connection and restarts. A webhook also arrives.

1. The second worker sees that `A` was claimed. It verifies `A` instead of
   submitting `A` again or creating `B`.
2. Both paths query the same account. Verify the remote ID if known, reference
   `A`, customer, method, amount `1250`, currency and final state.
3. If exactly one charge matches, serialize settlement against `O` and `A`.
   The loser observes the recorded result and exits. There is one successful
   payment, one paid invoice and one set of downstream effects.
4. If the provider returns no result, account for read lag. Retry reads with
   bounded backoff. If multiple records match or a field differs, stop and
   investigate. Never pick the first or most recent record.

The worker could also have crashed **after claiming but before sending**.
These cases look identical locally. Without a documented idempotent replay or
authoritative proof that the first operation can't settle, escalate instead
of submitting a new debit. Apply the same rule to captures and refunds.

## 6. Reconcile notifications and polling

An incoming gateway webhook and an outgoing Polar webhook have different
owners. Never forward a gateway payload to the merchant.

### Ingress

1. Add a private integration route. `APITag.private` controls API exposure,
   not authentication. Verify the provider's exact signature over the original
   bytes, timestamp and replay window where applicable. For a shared token,
   reject missing or duplicate headers and compare in constant time. Treat
   account information as a lookup hint until authentication succeeds.
2. Resolve the authenticated account in the correct environment. Verify it
   against the pinned binding again in the worker. A valid notification from
   merchant B must not settle merchant A's order or release A's lock.
3. Add an `ExternalEventSource` and corresponding polymorphic event subclass
   in [models/external_event.py](../models/external_event.py). Choose a stable
   event identity, not the payment ID: one charge can produce many events.
4. Persist the minimum data needed to recover. Acknowledge only through the
   normal successful request boundary. Use the provider's required status
   code and response deadline. Keep remote reads out of the ingress request.

This example uses the existing service signature. `source`, `task_name` and
the verified identifiers are inputs from your adapter. The connection ID is
a Polar UUID; the provider event ID is opaque.

```python
from polar.external_event.service import external_event as external_event_service

await external_event_service.enqueue(
    session,
    source,
    task_name,
    external_id=f"{connection_id}:{provider_event_id}",
    data={
        "connection_id": str(connection_id),
        "payment_id": provider_payment_id,
        "event": event_type,
    },
)
```

`enqueue` queues the actor with the **Polar event ID** only on first insert.
For a provider without stable event IDs, define a deduplication strategy from
documented event identity fields. Don't collapse different state changes into
one event. See [signed ingress](stripe/endpoints.py) and
[account-scoped ingress](asaas/service.py).

### Worker

Use `SQLAlchemyMiddleware.get()` and
`async with external_event_service.handle(session, source, event_id) as event:`.
The context marks the event handled on normal exit. An early `return` inside
the block counts as success. Use it only for a deliberate no-op or after
scheduling durable follow-up work. If a read isn't visible yet, retry the read.
Raising `Retry` rolls back the task's uncommitted changes, including any new
buyer action you meant to expose.

Have polling, webhook handling and repair jobs converge on the same verifier.
Fetch authoritative state with the original account, verify the immutable
facts and recheck the local state under a lock before applying changes.
Follow a consistent lock order. If you wait on a lock, reload relationships
that could have changed while waiting, as in [Stripe's `resolve_checkout`](stripe/payment.py).

Duplicate IDs test ingress deduplication. Different IDs describing the same
capture test settlement idempotency. Test both. A late pending event must
not regress a success, and an already-paid order still needs refunds and
disputes processed. Preserve paired outgoing events such as `order.updated`
and `order.paid` through the domain service
([ADR-0011](../../../adr/0011-specialized-webhooks-also-emit-updated.md)).

## 7. Add subscriptions and recovery

Only add this path if the method supports it. Separate buyer-initiated renewal
from merchant-initiated, off-session charging. A saved token proves neither
customer consent nor permission to charge without the buyer.

### Save and replace a method

Store safe display metadata on `PaymentMethod` and an encrypted reusable
credential or vault reference bound to the customer, processor and account.
Check the binding again before each use. Record the authorized terms and
scope. Never infer ownership from a token string, last four digits or email.
Sandbox tokens have been observed to repeat across customers.

Audit setup-only trials, first payment, card replacement, deletion and
alternative-method selection in [payment_method/service.py](../payment_method/service.py).
Don't silently reassign an unrelated method or another processor's default.
Block replacement during an unresolved debit. A replacement may need new
consent. Inspect the [customer portal payment route](../customer_portal/endpoints/order.py)
for ownership, retry limits and restricted recovery access.

### Collect an existing invoice

1. Follow `subscription_cycle` in [subscription/tasks.py](../subscription/tasks.py)
   through `SubscriptionService.cycle`, `OrderService.create_subscription_order`,
   `build_subscription_order` and `_create_order`. Polar owns the clock, prices,
   discounts, billing entries and invoice. Don't also start provider-managed
   recurring billing for the same subscription.
2. Use the subscription's original binding and `order.due_amount`, not the
   current product price or the organization's latest default. Check
   `can_accept_payments` for purchases and `can_renew_subscriptions` for
   renewals. Recheck cancellation, grace deadline, mandate and feature gates
   at dispatch. Zero due means no provider debit.
3. `OrderService.trigger_payment` currently expects a Stripe method and may
   return a Stripe PaymentIntent. It isn't a generic dispatcher. Route before
   that call. For an asynchronous adapter, create the pending attempt and
   enqueue its ID inside `order_service.acquire_payment_lock(session, order)`.
   See [queue_renewal](asaas/subscription_card.py) for an example.
4. Persist `PaymentTrigger` accurately. A worker replay isn't a customer retry.
   Review the counting and non-counting trigger sets in [models/payment.py](../models/payment.py).
   The current `is_non_recoverable` treats non-Stripe payments conservatively.
   Don't apply Stripe decline codes or automated retries to another gateway.
5. On verified success, call `order_service.handle_payment(session, order, payment)`
   for the existing invoice. On definitive failure, record the attempt and call
   `handle_payment_failure` with the appropriate dunning policy. Don't call
   checkout fulfillment again. A challenge isn't a decline: require buyer
   action and keep the operation unresolved until verified.

The order lock survives successful exit from the acquisition context; an
exception releases it. Don't let an ambiguous network result escape as a
definitive failure that permits a second attempt. Extend `process_stale_payment_lock`
in [order/tasks.py](../order/tasks.py) so it reconciles pending work before
releasing anything. A stale lock is evidence of delay, not proof of nonpayment.

### Plan changes, taxes and balances

- **Immediate upgrade:** invoice the change and keep the existing paid plan
  until collection succeeds. Bind the attempt to the pending update and the
  invoiced prices. A catalog edit during collection must not change the deal.
  A refused upgrade must not put the paid plan into dunning. Block conflicting
  changes only for the matching pending update; test a cycle boundary too.
- **Downgrade:** use Polar's proration and credit rules. For direct settlement,
  a subscription-scoped credit can reduce future invoices without moving
  wallet funds. For example, a credit of 1,100 against two invoices of 790
  leaves 310 after the first and 480 due on the second. Test duplicate jobs.
  Define what happens at cancellation. The current direct-settlement path
  retains credit while cancellation is scheduled and expires it on revocation.
- **Tax:** `TaxProcessor` is separate from `PaymentProcessor`. Use
  [compute_order_amounts](../order/amounts.py) and the existing tax lifecycle.
  Check inclusive and exclusive pricing, rounding, recording on payment and
  reversal on refund. A 1,000 subtotal plus 100 exclusive tax requires a
  1,100 capture even if fees reduce the merchant's proceeds.
- **Balances:** `handle_payment` enqueues `order.balance` for Stripe payments.
  Don't fabricate a Stripe transaction, a platform receivable or a wallet
  debit for funds collected directly by the merchant. If Polar holds funds,
  design and test the ledger, fee, reversal and payout paths before launch.

## 8. Handle refunds and disputes

Support both directions: a merchant initiates a refund in Polar, or an
adjustment starts at the provider. They can race. Both must converge on the
same [refund record](../models/refund.py) and order totals.

1. Start at `RefundService.user_create` and `create`. Authorize the merchant,
   lock the relevant records, resolve the original successful payment and
   verify the original destination. Check prior and pending refunds, active
   disputes, refundable subtotal and refundable tax.
2. Reject unsupported partial refunds before dispatch. Persist a pending
   refund and protect its POST independently of the charge. A provider's
   acceptance isn't a completed return of funds.
3. Match by stable refund ID or verified operation reference. If the provider
   drops your reference, establish a narrowly tested matching rule or send
   the case to review. Amount alone is ambiguous for two equal partial refunds.
4. On completion, apply the existing refund lifecycle exactly once. Check
   tax reversal, remaining refundable amount, merchant events and benefits.
   Refunding a subscription payment doesn't by itself cancel the subscription.
   Keep cancellation and supported benefit revocation separate.
5. Map dispute opening, changes, win, loss and reversal through
   [DisputeService](../dispute/service.py). Audit manual acceptance, automatic
   acceptance and backoffice actions. Don't expose an operation implemented
   only for another processor. If a loss also appears as a refund, reconcile
   one economic loss, not two returns of funds.

Test adjustments after the merchant disables the account. Separate permission
to read history from permission to submit a new refund. Never use the new
default account to refund an old payment.

## 9. Update the UI and API clients

The merchant should still create a Polar checkout with a Polar token. Keep
processor credentials and gateway-specific operational endpoints private.

| Surface | Check |
| --- | --- |
| [Organization settings](../../../clients/apps/web/src/components/Settings/PaymentProviders.tsx) | Test, connect, rotate and disable. Show the environment and safe account identity. Don't cache credentials in query data or mutation variables. |
| [Checkout form](../../../clients/packages/checkout/src/components/CheckoutForm.tsx) | Render by actual session processor and allowed methods. Load only the selected provider's browser SDK. Reset consent when the offer changes. |
| [Confirmation](../../../clients/apps/web/src/components/Checkout/CheckoutConfirmation.tsx) | Handle waiting, challenge, expiry, refusal and delayed success. Refresh from Polar after a return. Test refresh, back navigation and two tabs. |
| [Customer portal](../../../clients/apps/web/src/components/CustomerPortal/OrderPayment/OrderPayment.tsx) | Offer only supported recovery and replacement actions. Don't reveal unrelated customer or subscription data to a recovery token. |
| [Refund UI](../../../clients/apps/web/src/components/Refunds/RefundModal.tsx) and [backoffice](../backoffice/orders/endpoints.py) | Keep available actions consistent with server-side restrictions. Explain pending adjustments. |

Follow the [frontend guide](../../../clients/AGENTS.md). Use Orbit primitives
and add translatable strings to `en.ts`. Prefer hosted fields or another
approved tokenization flow when collecting cards. Tokenization doesn't
eliminate PCI obligations. Never accept raw card details in a generic Polar
confirmation payload. Sandbox success doesn't certify real issuer authentication
or merchant-initiated transactions.

For API changes, use `APITag.public` or `APITag.private` deliberately. Use
status-coded `PolarError` subclasses for business conflicts and document
endpoint-specific responses. Review enum expansion and discriminated unions
across supported API versions. An old client may reject a new enum value even
when a permissive decoder accepts it. Keep legacy checkout-link fields from
overriding the selected session. Don't change a public schema just to store
internal reconciliation data.

From the repository root, regenerate the surfaces you changed:

```sh
(cd clients/packages/client && pnpm run generate)
(cd sdk/generator && just openapi && just docs-openapi)
```

Follow the [SDK generator guide](../../../sdk/generator/AGENTS.md) for the
versioned Python, TypeScript and internal Python builds. Edit templates, not
generated outputs. Inspect the diff for unrelated schema drift and private
fields. Test installed clients against the fork using `baseUrl` in TypeScript
and `base_url` in Python, without `/v1` or a trailing slash. Use a Polar
organization token, never a gateway key. Regeneration isn't publication.

## 10. Prove the integration works

Use real database transactions for locks and conflicts. Mock the gateway
transport, not the service you're testing. Reuse the fixtures under
[tests/fixtures](../../tests/fixtures/). For concurrency, use independent
sessions: a single transaction can't prove another worker can see a claim.

| Exercise | Required observation |
| --- | --- |
| Existing processor, unconfigured merchant and unsupported currency | The documented default still works. No call reaches the new provider. |
| Direct checkout and link, price or currency edit, tampered input | Same policy, pinned account and server-computed amount. Wrong method and mixed credentials fail safely. |
| Free checkout, trial, first charge and recurring invoice | No debit for zero due. Exactly one invoice per intended billing operation. No duplicate subscription or benefit grant. |
| Double submit, worker crash, timeout after acceptance | At most one effective debit. Uncertainty triggers verification, not another charge. |
| Bad signature, missing or repeated secret, duplicate and reordered events | No unauthorized mutation. Duplicate event IDs deduplicate. Different IDs can't repeat fulfillment. |
| Webhook before response, delayed reads, no webhook | Polling and events converge. No premature access or permanent unexplained lock. |
| Definitive decline, challenge abandonment, method replacement | No blind retry. Customer recovery pays the existing invoice and clears only its lock. |
| Upgrade refusal, downgrade credit, cancellation and cycle race | Correct plan, credit, tax, access and next billing date after replay. |
| Refund from each side, duplicate request, disputed payment | One adjustment per economic event. Correct refundable amount, tax reversal and access policy. |
| Provider disabled with an in-flight charge | No new debit. Historical reconciliation still reaches the original account. |

### Two-account rehearsal

Use two independently verified sandbox accounts at the same time, not one
organization reconfigured between requests. Give the organizations different
keys and webhook secrets, the same product name and buyer email, and different
prices. Add a control currency or merchant routed to an existing processor.

1. Create sessions via SDK and link. Confirm both and verify each remote
   charge's account, customer, currency, amount and reference independently.
2. Attempt cross-account reads and deliver a valid B event referencing A.
   Verify no data disclosure, settlement, customer reassignment or lock release.
   A platform key may see both accounts; the adapter must still enforce scope.
3. Replay an event ID within A and reuse it in B. Rotate A's key, try swapping
   its identity and disable A. Verify B remains usable.
4. Exercise renewals and refunds where supported. Compare provider history
   with Polar payments, invoices, grants, tax and wallet changes. Close test
   subscriptions, verify refund outcomes and restore the original settings.

Useful regression examples: [SDK isolation](../../tests/test_sdk.py),
[webhook authentication](../../tests/integrations/asaas/test_endpoints.py),
[Stripe payment handling](../../tests/integrations/stripe/test_payment.py)
and [plan changes and recovery](../../tests/integrations/asaas/test_subscription_card.py).

Run the affected suites from `server/`. Include your new integration tests
alongside these existing controls:

```sh
just test tests/integrations/stripe tests/integrations/asaas tests/checkout tests/test_sdk.py
just test tests/order tests/subscription tests/payment_method tests/refund tests/dispute tests/tax
just lint
just typecheck
uv run task check_migrations
```

Run the affected checkout and web tests in both React compiler modes. Record
separately what used mocks, a local API, real sandbox requests and actual
provider delivery. A synthetic webhook for a real payment tests the handler,
not public ingress. A simulated tax response doesn't test a live tax account.
Keep sanitized evidence of counts, state transitions and unresolved cases.

## 11. Roll out and operate the gateway

1. **Schema first.** Apply backward-compatible migrations independently. Check
   the Alembic head and old code against the expanded schema. Keep existing
   rows readable without a new binding.
2. **Readers before writers.** Deploy consumers that understand new enum
   values, event types and actor names before producing them. Keep old actors
   available while jobs are queued. Deploy the API and UI with dispatch off.
3. **Enable one capability at a time.** Verify inbound delivery and read-only
   reconciliation first. Then opt in a sandbox merchant for purchases. Gate
   automatic debits separately. Require production-specific evidence for the
   actual capture, authentication, consent and settlement model.
4. **Observe outcomes.** Track pending age, claimed operations without a
   remote ID, verification mismatches, webhook lag, failed deliveries, stale
   locks, refunds awaiting confirmation and discrepancies between captured
   totals and paid invoices. Use low-cardinality labels such as processor,
   environment, operation and result. Keep identifiers out of metric labels.
5. **Roll back dispatch, not history.** Stop new submissions and automatic
   debits. Keep the original account bindings, verifier, webhook ingress and
   compatible workers running. Drain unresolved work before removing code.
   Don't move an in-flight payment to a fallback processor.

### When a payment is stuck

Start with the Polar checkout, order, attempt or refund ID. Inspect its binding,
dispatch claim, external events and lock. Read the original account's history
over the relevant time range, including pagination and any separate refund
history. Compare the expected customer, reference, gross amount and currency.

| Finding | Next step |
| --- | --- |
| One verified final result, Polar still pending | Run the same idempotent reconciler. For an unhandled event, `ExternalEventService.resend` requeues its actor. Verify the resulting invoice and access. |
| Provider still processing, or lookup visibility is delayed | Schedule bounded read retries. Keep the attempt protected. |
| No authoritative result after the retry window | Escalate with sanitized evidence. Don't clear the claim or send a replacement debit on a guess. |
| Multiple matches, wrong account or amount mismatch | Stop dispatch for the affected route. Investigate before applying money or access changes. |
| Polar paid but merchant reports no notification | Inspect outgoing Polar deliveries separately. Replaying a charge isn't a notification repair. |

### Lessons worth keeping

- **The happy path rarely identifies the right abstraction.** A setup-only
  trial, a delayed transfer and a renewal all need different evidence. Share
  the verified outcome and domain transition, not the gateway's request shape.
- **A default is a routing decision, not a recovery strategy.** Changing
  settings must never change who receives an existing payment.
- **Pending is a real financial state.** A worker timeout, stale lock or
  browser exit doesn't prove that no funds moved.
- **A successful checkout isn't the end of reconciliation.** Fees, refunds,
  disputes and reversals can arrive much later and in a different order.
- **Test the negative space.** Count calls that must never happen: a second
  debit, a different merchant's lookup, a wallet adjustment, a duplicate
  invoice or a benefit granted before capture.
