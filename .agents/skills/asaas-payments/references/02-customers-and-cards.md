# Customers and cards

[Card issue](https://github.com/wura-io/polar/issues/3) |
[Card charges](https://docs.asaas.com/docs/cobrancas-via-cartao-de-credito) |
[Tokenization](https://docs.asaas.com/reference/tokenizacao-de-cartao-de-credito)

`AsaasSandboxCards.customer` scopes the customer reference to the organization
and Polar customer. Do not identify a buyer by email alone. In a read-only
reconciliation, use the pinned provider ID or a lookup with `create=False`.

Check `Checkout.supports_asaas_card`, provider and method before charging.
Only the test selector crosses the browser boundary in the sandbox flow.
Use the buyer IP as `remoteIp`, not a backend IP. Verify `CREDIT_CARD`, amount,
customer, checkout reference and payment ID. Authorization or risk review is not
capture. A tokenization refusal can leave the checkout open. For one-time
and initial subscription charges, `asaas.initial_payment` consumes the dispatch
permission before the POST. A declined charge fails that checkout; start a new
one. On an unknown outcome, reconcile the original reference instead of retrying.

The official tokenization reference lists both environments without prior
enablement. Verify key permissions and PCI scope independently. A token belongs
to its original customer; bind it to the correct account and environment as well.
Never infer token portability from matching card brand or last four digits.
