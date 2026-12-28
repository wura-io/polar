# Pix design

[Issue](https://github.com/wura-io/polar/issues/6) |
[Dynamic QR](https://docs.asaas.com/docs/cobrancas-via-pix) |
[Automatic Pix](https://docs.asaas.com/docs/pix-automatico-implementacao)

For one-time Pix, create a `PIX` charge and fetch `/payments/{id}/pixQrCode`.
Display `encodedImage`, `payload` and expiry in Polar. Re-fetch after a change.
Verify settlement against the API, not QR generation. Test expiry, payment after
the checkout window and duplicate `PAYMENT_RECEIVED`.

Pix per invoice is not automatic debit. For Pix Automatic, separate initial
payment from consent. An initial payment can succeed even if authorization
is refused. Only an active authorization can fund future cycles. Evaluate
`paymentCreationMode: MANUAL` to keep Polar scheduling. Confirm eligibility,
business-day lead time, revocation and retry policy before enabling renewals.
