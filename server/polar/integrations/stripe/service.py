import json
import ssl
from collections.abc import AsyncGenerator, Sequence
from typing import Any, Final, Unpack, cast

import httpx2
import structlog
from stripe.params._customer_modify_params import CustomerModifyParams
from stripe.params._setup_intent_retrieve_params import SetupIntentRetrieveParams

from polar.config import settings
from polar.integrations.stripe import stripe_lib
from polar.logfire import instrument_httpx
from polar.logging import Logger

#: Stripe PaymentIntent metadata key carrying the
#: :class:`polar.models.payment.PaymentTrigger`. Producers (in
#: ``polar.order.service``) and the consumer in ``polar.integrations.stripe.payment``
#: must agree on this string.
STRIPE_METADATA_PAYMENT_TRIGGER = "payment_trigger"
#: Set on PaymentIntents charged with a recurring shared payment token, so
#: webhooks keep the token instead of the single-use PaymentMethod Stripe clones.
STRIPE_METADATA_SHARED_PAYMENT_TOKEN = "shared_payment_token_id"
SEPA_PAYMENT_METHOD_TYPES: Final = ("bancontact", "ideal", "sepa_debit", "sofort")


stripe_lib.api_key = settings.STRIPE_SECRET_KEY
stripe_lib.api_version = "2026-11-18.endive"

# HTTPXClient takes no SSL context: swap in clients that require TLS 1.3 and
# keep Stripe's bundled roots.
_stripe_ssl_context = ssl.create_default_context(cafile=stripe_lib.ca_bundle_path)
_stripe_ssl_context.minimum_version = ssl.TLSVersion.TLSv1_3
stripe_http_client = stripe_lib.HTTPXClient(allow_sync_methods=True)
stripe_http_client._client_async = httpx2.AsyncClient(verify=_stripe_ssl_context)
stripe_http_client._client = httpx2.Client(verify=_stripe_ssl_context)
instrument_httpx(stripe_http_client._client_async)
stripe_lib.default_http_client = stripe_http_client

FX_QUOTES_API_VERSION = "2026-02-25.preview"
SHARED_PAYMENT_TOKENS_API_VERSION = "2026-09-30.preview"
stripe_client = stripe_lib.StripeClient(
    settings.STRIPE_SECRET_KEY, http_client=stripe_http_client
)

log: Logger = structlog.get_logger()


class StripeService:
    async def get_charge(
        self,
        id: str,
        *,
        stripe_account: str | None = None,
        expand: list[str] | None = None,
    ) -> stripe_lib.Charge:
        return await stripe_lib.Charge.retrieve_async(
            id, stripe_account=stripe_account, expand=expand or []
        )

    async def get_refund(
        self,
        id: str,
        *,
        stripe_account: str | None = None,
        expand: list[str] | None = None,
    ) -> stripe_lib.Refund:
        return await stripe_lib.Refund.retrieve_async(
            id, stripe_account=stripe_account, expand=expand or []
        )

    async def get_dispute(
        self,
        id: str,
        *,
        stripe_account: str | None = None,
        expand: list[str] | None = None,
    ) -> stripe_lib.Dispute:
        return await stripe_lib.Dispute.retrieve_async(
            id, stripe_account=stripe_account, expand=expand or []
        )

    async def get_confirmation_token(
        self,
        id: str,
        *,
        expand: list[str] | None = None,
    ) -> stripe_lib.ConfirmationToken:
        return await stripe_lib.ConfirmationToken.retrieve_async(
            id, expand=expand or []
        )

    async def get_shared_payment_granted_token(self, id: str) -> dict[str, Any]:
        """Preview-only endpoint (no typed SDK), hence raw_request."""
        response = await stripe_client.raw_request_async(
            "get",
            f"/v1/shared_payment/granted_tokens/{id}",
            stripe_version=SHARED_PAYMENT_TOKENS_API_VERSION,
        )
        return cast(dict[str, Any], json.loads(response.body))

    def get_shared_payment_granted_token_sync(self, id: str) -> dict[str, Any]:
        """Sync twin of `get_shared_payment_granted_token`, for the OAuth2
        grants: they run in a thread, outside the event loop."""
        response = stripe_client.raw_request(
            "get",
            f"/v1/shared_payment/granted_tokens/{id}",
            stripe_version=SHARED_PAYMENT_TOKENS_API_VERSION,
        )
        return cast(dict[str, Any], json.loads(response.body))

    async def get_payment_intent(self, id: str) -> stripe_lib.PaymentIntent:
        return await stripe_lib.PaymentIntent.retrieve_async(id)

    async def get_setup_intent(
        self, id: str, **params: Unpack[SetupIntentRetrieveParams]
    ) -> stripe_lib.SetupIntent:
        return await stripe_lib.SetupIntent.retrieve_async(id, **params)

    async def update_customer(
        self, id: str, **params: Unpack[CustomerModifyParams]
    ) -> stripe_lib.Customer:
        return await stripe_lib.Customer.modify_async(id, **params)

    async def list_payment_methods(
        self, customer: str
    ) -> AsyncGenerator[stripe_lib.PaymentMethod]:
        payment_methods = await stripe_lib.Customer.list_payment_methods_async(customer)
        async for payment_method in payment_methods.auto_paging_iter():
            yield payment_method

    async def get_payment_method(
        self, payment_method_id: str
    ) -> stripe_lib.PaymentMethod:
        return await stripe_lib.PaymentMethod.retrieve_async(payment_method_id)

    async def delete_payment_method(
        self, payment_method_id: str
    ) -> stripe_lib.PaymentMethod:
        log.info(
            "stripe.payment_method.delete",
            payment_method_id=payment_method_id,
        )
        return await stripe_lib.PaymentMethod.detach_async(payment_method_id)

    async def get_usd_base_rates(self, currencies: Sequence[str]) -> dict[str, float]:
        """Presentment→USD mid rates (`base_rate`) from Stripe FX Quotes.

        `lock_duration=none` is the free unlocked quote. The endpoint is
        preview-only, so this sends an explicit `.preview` Stripe-Version.
        """
        needed = sorted(
            {currency.lower() for currency in currencies if currency.lower() != "usd"}
        )
        if not needed:
            return {}
        try:
            response = await stripe_client.raw_request_async(
                "post",
                "/v1/fx_quotes",
                to_currency="usd",
                from_currencies=needed,
                lock_duration="none",
                stripe_version=FX_QUOTES_API_VERSION,
            )
        except stripe_lib.StripeError as e:
            log.warning("stripe.fx_quotes.failed", error=str(e))
            return {}
        quotes = json.loads(response.body).get("rates") or {}
        rates: dict[str, float] = {}
        for currency in needed:
            quote = quotes.get(currency) or {}
            rate = (quote.get("rate_details") or {}).get("base_rate")
            if rate is not None:
                rates[currency] = float(rate)
        return rates


stripe = StripeService()
