# Incoming notifications

[FAQ](https://docs.asaas.com/docs/faq-de-webhooks) |
[Events](https://docs.asaas.com/docs/webhook-para-cobrancas) |
[Paused queues](https://docs.asaas.com/docs/fila-pausada)

1. `POST /v1/integrations/asaas/webhook`: resolve `account.id` in the current
   environment. Compare one `asaas-access-token` to the connection secret in
   constant time. Never trust the payload's account or checkout reference alone.
2. Ignore unknown extra fields. For relevant events store minimal identifiers
   with `ExternalEventService.enqueue`. Deduplicate by connection and event ID;
   IDs may contain `&`. Let middleware persist before HTTP **200**. Other 2xx
   codes do not count. The delivery timeout is 10 seconds.
3. In the worker check the checkout binding, lock the resource and fetch current
   provider state. A redirect, event name, or stale payload is not proof of payment.
   Confirmed and received card events may both arrive: update net and fee without
   fulfilling twice. Refunds and disputes must still reconcile after checkout success.
4. If deliveries stop, check the Asaas queue and unhandled Polar events separately.
   After 15 consecutive failures the queue can pause. Fix the cause, verify delivery,
   then coordinate reactivation. Reconcile missing resources before assuming a complete history.
