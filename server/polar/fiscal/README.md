# National NFS-e operations

The default production allowlist is empty. No municipality, tax classification or effective date
has been certified by the tests in this repository. Do not add an entry based on simulation.
Only use a profile where the buyer, timing, withholding and tax fields match the contract.

## Evidence matrix

| Case | Source and scope | Evidence |
| --- | --- | --- |
| BRL service, ME/EPP, IBGE 3550308, national code 010701 | Local fixture starting 2026-01-01, not a legal effective date | `tests/fiscal/test_service.py`: one-off, monthly, annual, post-trial, late payment and discount |
| Same obligation processed twice | PostgreSQL unique keys and row locks | `tests/fiscal/test_tasks.py`: independent transactions and workers, rejection, outage, refund review, substitution and webhook projection |
| Checkout and renewal | Polar subscription and order, not processor proceeds | `tests/checkout/test_asaas.py`, `automatic_sandbox`: simulated processor, real billing flow, mocked S3 writes |
| Connected checkout and renewal | Asaas Sandbox, Polar fiscal simulation, local MinIO | [Connected run](#connected-run): four paid orders, four distinct DPS, no duplicate after worker replay |
| A1, cancellation request and DPS | National XSD 1.02, synthetic CA, CRL and RSA leaf | `tests/fiscal/test_certificate.py`: signature verification, encrypted round trip and issuer mismatch |
| Production Restrita and production | No approved scenario | No live evidence. Local tests cannot establish municipal acceptance, revocation coverage or official DANFSe availability. |

Check [the issuer mandate](https://www.gov.br/nfse/pt-br/noticias/nfs-e-informa-diretrizes-sobre-a-obrigatoriedade-da-emissao-da-nfs-e-nacional-para-optantes-do-simples-nacional)
separately from the [IBS/CBS schedule](https://www.gov.br/receitafederal/pt-br/acesso-a-informacao/acoes-e-programas/reforma-tributaria-do-consumo/orientacoes-da-reforma-tributaria/cronograma).
For continuous obligations, check art. 27 III and paragraph 1 of the
[joint act](https://cgibs.gov.br/upload/arquivos/202612/14071000-ato-conjunto-rfb-cgibs-12-09-12-dou-958751507-0-1.pdf).
Don't extrapolate this timing to licensing under item V or separate delivery dates.
Check [municipal ISS rules](https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp116.htm)
and the current [official layouts](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/producao-restrita)
before approving a service. The bundled archive contains the schemas, not a rules engine.

## Connected run

On 2026-12-31, an isolated Polar instance used one Asaas Sandbox connection, a local
PostgreSQL database, Redis, Dramatiq and private MinIO storage. The API created three
BRL checkouts. Chromium submitted the native forms with an explicit service recipient
and affirmative consent for the two recurring products. No real A1 was used.

| Operation | Amount (BRL) | Asaas lookup by external reference | Polar |
| --- | ---: | --- | --- |
| One-time | 11.00 | 1 confirmed | 1 paid order, 1 simulated authorization |
| Monthly start | 12.90 | 1 confirmed | 1 paid order, 1 simulated authorization |
| Monthly renewal | 12.90 | 1 confirmed | 1 paid order, 1 simulated authorization |
| Annual start | 1,200.00 | 1 confirmed | 1 paid order, 1 simulated authorization, no monthly split |

- The renewal used Polar's `subscription.cycle` and `order.create_subscription_order`
  with the local force flags, not a second Asaas subscription. The worker scheduled the
  order after the grace period; the test advanced it explicitly rather than waiting a month.
  The unpaid obligation initially used 2027-01-31. Early settlement advanced competence to
  2026-12-31 before reservation. Running `fiscal.reconcile` picked up that same obligation.
- A Customer Portal API update from CPF to CNPJ affected only the renewal. The original
  retained its CPF. Chromium displayed both monthly orders on mobile and the one-time order
  on desktop, with the correct recipients, `SEM VALOR FISCAL` and both download controls.
  All four XML/PDF pairs downloaded through authenticated portal requests. Cross-customer
  requests returned 404 and unsigned object requests returned 403.
- Replaying `checkout.success`, `asaas.renewal`, `fiscal.prepare` and `fiscal.submit` left
  the same four orders, two active subscriptions and four distinct DPS. Each history had
  one authorization. Fresh Asaas reads still showed one confirmed charge per reference.
  The same organization token saw zero orders, subscriptions and invoices in production.
- This demonstrates payment reconciliation, not public webhook delivery. No webhook was
  registered or redirected. No paid benefit was attached. A second live Sandbox account,
  the annual renewal and wall-clock scheduler execution were not part of this connected run.

## Independent comparison

Reference: [Corvo self-hosted at ee64e253](https://github.com/corvo-technology/corvo-nfse/blob/ee64e253070406a84ca27110af2dfb6433f7d8e5/SELF_HOSTING.md).
Use only the HTTP boundary of an isolated instance with `NFSE_TEST_PROVIDER=fake`. No production
dependency or imported code, templates or fixtures.

Replay the fictitious cases above with the same competence, issuer, service and buyer.
Compare BRL 120 less BRL 20 with a BRL 100 service, and BRL 1,200 due annually with one
BRL 1,200 invoice. Repeat each request with the same idempotency key. Compare the number of
authorizations, net cents, `dCompet`, `opSimpNac`, `cTribNac`, `cLocPrestacao`, `tpRetISSQN`,
recipient kind and `vServ` minus `vDescIncond`. Ignore generated IDs, timestamps and signatures.
Compare rejection categories, duplicate submissions, cancellation and substitution transitions.
Record omitted fields as unverified, not matches. Resolve differences against Sefin, not the reference.

### Observed on 2026-12-31

The self-hosted API and worker both used `fake`. With the fictitious ME issuer and
profile from `tests/fixtures/fiscal.py`, an individual recipient and competence 2026-12-10:

- The discounted and annual DPS agreed on emitter and recipient identity, service description,
  municipality, national code, competence, test environment, Simples regime and ISS treatment.
  The service amounts less unconditional discounts were 10,000 and 120,000 cents.
  Repeating each POST with the same key returned the same invoice. Listing by `externalId`
  found one invoice each. Each event history contained one authorization.
- Corvo reported `queued -> processing -> authorized -> cancelling -> cancelled`.
  Polar reported `pending -> processing -> authorized -> canceled`. Polar keeps the
  authorization visible until cancellation succeeds. These are persisted states, not webhook counts.
- An invalid CPF failed before submission (`422`, `ERROR_INVALID_TAX_ID` in Corvo,
  recipient validation in Polar). The reference did not expose a documented way to force
  an asynchronous rejection. This comparison is **unverified**, not a successful rejection test.
- For substitution, Corvo accepted a description correction, linked the new DPS to the
  original key and marked the original `cancelled`. Polar corrected the name with the same
  CPF and marked the original `replaced`. Both authorized the new document and preserved
  the original competence and amounts. These are not equivalent correction permissions.

### Differences and corrections

Source: [Sefin restricted environment, Annex I v1.02, 2026-12-10](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/producao-restrita/anexo_i-sefin_adn-dps_nfse-snnfse_prodrest-v1-02-20261210.xlsx/@@download/file),
sheet `RN DPS_NFS-e 1.02`. XSD validation alone does not enforce these rules.

- **E0712, row 602:** The first run exposed a forbidden `indTotTrib=0` for ME/EPP.
  Polar now emits `pTotTribSN` from the service profile's `simples_rate_bps`. The
  comparison uses 600 basis points only as a fixture, matching Corvo's fictitious 6%.
  Before enabling issuance, configure the issuer's actual rate on the default profile
  and every override. Existing settings without rates remain readable. For a local
  `missing_simples_rate` rejection, correct the profile and retry the same document.
  If a legacy submission is still reconciling, verify the original DPS with Sefin
  first. A failed local check is not evidence that Sefin rejected it.
- **E0063, row 193:** For ME/EPP remaining ME/EPP, Polar now preserves the identified
  recipient's tax ID, `dCompet` and `vServ` on replacement, including retries. The
  reference refused the `customer` field with HTTP 400. Changing the recipient for a
  future renewal is a different operation and remains valid.
- **E1508, row 66:** Corvo's simulated outer `vLiq` was 120.00 despite a 20.00 discount.
  With no other deductions or withholding the correct amount is 100.00. Polar's simulated
  envelope omits `vLiq`; the comparison checks the embedded DPS, not outer XML parity.
- The fake Corvo export remained at 1.01 even with `FISCAL_DPS_LAYOUT=nt009-r1`.
  Polar validated its DPS against 1.02. Missing fields, official signatures and DANFSe
  rendering are not certified by this comparison.

### Reproduce offline

From a separate test workspace, use `POST /v1/invoices` twice per case with the same
idempotency key. Retrieve the authorized XML and the ordered `toStatus` values from
`/v1/invoices/{id}/events`. Cancel the discount and annual cases and substitute a separate
copy of the discount case. Keep only the following local exports in a private directory:

- `discount.xml`, `annual.xml`, `original.xml`, `replacement.xml` including the embedded DPS.
- `discount.json`, `annual.json`, `original.json` with `revision` (full commit),
  `invoices_after_replay` (count by external ID) and `events` (ordered statuses after the final action).
  For `original.json`, also include `replacement` (ordered substitute statuses) and
  `linked` (whether `substitutesInvoiceId` identified the original).
- `invalid.json` with the invalid CPF response `status` and `details` (field and code only).
  Only add `rejection.json` with `events` if a provider rejection was actually observed.

Run `NFSE_REFERENCE_DIR=/path/to/exports uv run pytest tests/fiscal/test_reference.py` from `server`.
The comparison reads local exports only. Never use production data.

## Deployment and homologation

1. Deploy the additive migration first. Existing checkout and subscription rows need no backfill.
   Register the new worker actors before enabling the feature. Keep the invoices bucket private.
2. On the API and workers, configure envelope encryption with KMS and set `POLAR_NFSE_ICP_BUNDLE`
   to a PEM file of trusted ICP-Brasil authorities and current CRLs. Refresh before `nextUpdate`.
   Never put private keys, PFX passwords, documents or download URLs in logs or test evidence.
3. Use an authorized Sandbox issuer in restricted mode with an unused series. Verify the
   [official endpoints](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/apis-prod-restrita-e-producao).
   With explicit permission, submit one covered order. Verify signature, transmission, DPS lookup,
   XML identity, PDF retrieval and one authorization after replay. Test cancellation and substitution separately.
   Record environment, XSD version, timestamp, outcome codes and redacted evidence references only.
4. After fiscal and technical approval, set `POLAR_NFSE_APPROVED_PROFILES` to a JSON array of
   approved SHA-256 hex digests. Each digest covers the UTF-8 JSON array of the normalized issuer
   and effective profile with sorted keys and compact separators, as in `service.approved`.
   Recheck at each legal change and remove expired approvals before the effective date.
5. Customer anonymization clears reusable recipient data, not fiscal evidence. Restrict retention to
   the applicable statutory period and any legal holds. Apply that policy to database snapshots,
   private objects and backups. Before restoring worker traffic, replay erasures and certificate
   revocations, check the DPS high-water mark against Sefin, and reconcile pending submissions.
   Don't enable production without an approved retention schedule and a tested restore procedure.
