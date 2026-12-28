# Boleto design

[Issue](https://github.com/wura-io/polar/issues/7) |
[Bank slips](https://docs.asaas.com/docs/cobrancas-via-boleto) |
[Identification field](https://docs.asaas.com/reference/obter-linha-digitavel-do-boleto)

For `BOLETO` use the charge ID to fetch `/payments/{id}/identificationField`.
Expose the digit line, barcode and due date through Polar checkout. Refresh
these after `PAYMENT_UPDATED` when the amount or due date changes. Issuance,
PDF download and overdue status do not establish payment.

Before launch define how late, duplicate, discounted and interest-bearing
settlements map to the order. Never silently accept an amount mismatch or
assume the checkout expiration cancels an issued slip.
