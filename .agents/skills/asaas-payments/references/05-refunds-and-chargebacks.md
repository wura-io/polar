# Money returned or disputed

[Issue](https://github.com/wura-io/polar/issues/4) |
[Refund API](https://docs.asaas.com/reference/estornar-cobranca) |
[Refund array](https://docs.asaas.com/docs/estornos) |
[Chargeback](https://docs.asaas.com/docs/contestando-um-chargeback)

- Until [partial refund validation](https://github.com/wura-io/polar/issues/4)
  is complete, initiate only full Asaas card refunds. Require the entire original
  payment, including tax. Reject smaller amounts, tax-only requests and the
  balance after a partial return. Never round a request up to a full refund.
  Block old unsent partial jobs, but keep reconciling submitted and external
  refunds, including partial returns. Stripe still supports partial refunds.
- Use Polar `POST /v1/refunds/` with existing permissions and tax allocation.
  Reserve the request before dispatch. Serialize per payment; include pending
  amounts in the safety check. Send the gross amount explicitly: omitting
  `value` may request a full refund. Never forward a merchant's private comment.
- `POST /payments/{id}/refund` requires `PAYMENT_REFUND:WRITE`. A timeout or
  worker crash after dispatch requires read-only recovery. A repeated partial
  refund can return money twice. Never match two refunds by amount alone.
- Only `refunds[].status == DONE` changes returned money. Pending or unknown
  states reserve capacity; `CANCELLED` is not a return. Reconcile a Polar
  request first, then apply only the remaining increase in the cumulative
  completed total. Preserve tax, metadata, reason and access choices.
- Use `RefundService` for order updates and notifications. Do not reverse
  Stripe transactions or debit a Polar wallet. Verify the benefit decision
  occurs only once, after completion.
- A dispute is not a refund. Verify `chargeback.payment` and amount. Follow
  `DisputeService.reconcile_asaas`; do not concede through Stripe. Distinguish
  `DISPUTE_LOST` awaiting finalization from `DONE`, and `REVERSED` from a loss.
