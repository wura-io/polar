import re
from collections.abc import Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx2
from pydantic import SecretStr, ValidationError

from polar.exceptions import BadRequest, PolarError
from polar.kit.http import TLS13_CONTEXT

from .schemas import (
    Attempt,
    BrowserToken,
    CardAccess,
    CardPayment,
    Charge,
    Customer,
    PaymentList,
    Quote,
    SavedCard,
    Store,
    TokenizationOptions,
)
from .webhooks import Notification


class ProviderError(PolarError):
    def __init__(self) -> None:
        super().__init__("Unable to obtain a valid AbacatePay response.", 502)


class UncertainCharge(PolarError):
    def __init__(self) -> None:
        super().__init__("AbacatePay charge requires reconciliation.", 502)


class VerificationError(PolarError):
    def __init__(self) -> None:
        super().__init__("AbacatePay payment verification failed.", 502)


class CardDeclined(BadRequest): ...


class InvalidCardToken(BadRequest): ...


class CardsUnavailable(BadRequest): ...


class RequestRejected(BadRequest): ...


def _require_access(attempt: Attempt, access: CardAccess) -> None:
    if (
        not access.transparent
        or access.store != attempt.store
        or (attempt.renewal_consent and not access.off_session)
    ):
        raise CardsUnavailable("AbacatePay cards not enabled for this operation.")


def _check_error(response: httpx2.Response, error: object) -> None:
    if response.status_code in (401, 403):
        if error == "Insufficient permissions":
            raise RequestRejected("Insufficient AbacatePay API permissions.")
        raise RequestRejected("AbacatePay rejected the API key.")
    if response.status_code == 400:
        if error in (
            "Cobrança está em disputa e não pode ser reembolsada.",
            "Saldo insuficiente para realizar o reembolso.",
            "Não é possível reembolsar pelo cartão porque essa venda já foi liquidada. Faça um Pix para o comprador final.",
            "Não foi possível reembolsar porque a liquidação desta cobrança já está em andamento.",
            "Não é possível reembolsar esta cobrança porque o prazo de reembolso expirou.",
        ):
            raise RequestRejected("AbacatePay rejected the refund.")
        if error == "Não foi possível processar o pagamento com este cartão":
            raise CardDeclined("AbacatePay declined the card.")
        if error in (
            "Invalid or expired card token",
            "amount does not match the tokenized amount",
            "Card token not found",
        ):
            raise InvalidCardToken("Request a new AbacatePay browser token.")
        if error in (
            "CARD_TRANSPARENTS is not available for this store",
            "Store is not configured for Rinne card payments",
        ):
            raise CardsUnavailable("AbacatePay card payments are not enabled.")
        if (
            error
            == "Card payments are temporarily unavailable. Please try again later."
        ):
            raise PolarError("AbacatePay cards are temporarily unavailable.", 503)
    if response.status_code == 422:
        raise RequestRejected("AbacatePay rejected the request parameters.")
    if response.status_code == 429:
        raise PolarError("AbacatePay rate limit reached.", 429)
    raise ProviderError()


class AbacatePayClient:
    def __init__(
        self,
        api_key: SecretStr,
        *,
        dev_mode: bool,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        key = api_key.get_secret_value()
        prefix = "abc_dev_" if dev_mode else "abc_prod_"
        if not re.fullmatch(prefix + r"[!-~]+", key):
            raise BadRequest("Invalid AbacatePay key for this environment.")
        self._dev_mode = dev_mode
        self._http = httpx2.AsyncClient(
            base_url="https://api.abacatepay.com/v2",
            verify=TLS13_CONTEXT,
            headers={"Authorization": f"Bearer {key}", "User-Agent": "Polar"},
            timeout=httpx2.Timeout(30, connect=5),
            follow_redirects=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(
        self,
        path: str,
        *,
        params: dict[str, str] | None = None,
        payload: dict[str, object] | None = None,
    ) -> dict[str, object]:
        try:
            response = await self._http.request(
                "GET" if payload is None else "POST", path, params=params, json=payload
            )
            body = response.json()
        except httpx2.RequestError, ValueError:
            raise ProviderError() from None
        if not isinstance(body, dict):
            raise ProviderError()
        if (
            not response.is_success
            or body.get("success") is not True
            or body.get("error") is not None
        ):
            _check_error(response, body.get("error"))
        return body

    async def _store(self) -> Store:
        data = (await self._request("/stores/get")).get("data")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("id"), str)
            or not data["id"]
            or ("devMode" in data and data["devMode"] is not self._dev_mode)
        ):
            raise VerificationError()
        return Store(id=data["id"], dev_mode=self._dev_mode)

    async def verify_credentials(self) -> Store:
        store = await self._store()
        listing = await self._request(
            "/transparents/list", params={"method": "CARD", "limit": "1"}
        )
        try:
            PaymentList.model_validate(listing)
        except ValidationError:
            raise ProviderError() from None
        response = await self._request("/transparents/quote", params={"amount": "100"})
        try:
            quote = Quote.model_validate(response.get("data"))
        except ValidationError:
            raise ProviderError() from None
        if not any(
            item.installmentCount == 1 and item.total == 100
            for item in quote.installments
        ):
            raise CardsUnavailable("No AbacatePay single-payment card option.")
        return store

    @staticmethod
    def tokenization_options(
        attempt: Attempt, access: CardAccess, public_key: str
    ) -> TokenizationOptions:
        _require_access(attempt, access)
        return TokenizationOptions(publicKey=public_key, amount=attempt.amount)

    async def charge(
        self,
        attempt: Attempt,
        customer: Customer,
        card: BrowserToken | SavedCard,
        *,
        access: CardAccess,
        claim: Callable[[Attempt], Awaitable[bool]],
    ) -> Charge:
        _require_access(attempt, access)
        if isinstance(card, SavedCard) and (
            not attempt.renewal_consent
            or card.store != attempt.store
            or card.customer_id != attempt.customer_id
        ):
            raise BadRequest(
                "AbacatePay saved card is not authorized for this attempt."
            )
        if await self._store() != attempt.store:
            raise VerificationError()
        # The caller must atomically consume a durable dispatch claim before the POST.
        if await claim(attempt) is not True:
            return await self.reconcile(attempt)
        token_field = "cardToken" if isinstance(card, SavedCard) else "token"
        try:
            response = await self._request(
                "/transparents/create",
                payload={
                    "method": "CARD",
                    "data": {
                        "amount": attempt.amount,
                        "customer": customer.model_dump(),
                        "metadata": attempt.metadata,
                        token_field: card.token.get_secret_value(),
                    },
                },
            )
            payment = CardPayment.model_validate(response.get("data"))
        except ProviderError, ValidationError:
            pass
        else:
            return self._verified(attempt, payment)
        try:
            return await self.reconcile(attempt)
        except VerificationError, UncertainCharge:
            raise
        except PolarError:
            raise UncertainCharge() from None

    @staticmethod
    def _verified(attempt: Attempt, payment: CardPayment) -> Charge:
        if (
            payment.devMode != attempt.store.dev_mode
            or payment.amount != attempt.amount
            or payment.currency != attempt.currency
            or not attempt.metadata.items() <= payment.metadata.items()
        ):
            raise VerificationError()
        saved_card = None
        if attempt.renewal_consent and payment.status.successful and payment.cardToken:
            saved_card = SavedCard(
                store=attempt.store,
                customer_id=attempt.customer_id,
                token=payment.cardToken,
            )
        return Charge(
            id=payment.id,
            status=payment.status,
            updated_at=payment.updatedAt,
            fee=payment.platformFee,
            saved_card=saved_card,
        )

    async def refund(self, charge: Charge) -> None:
        if not charge.status.successful:
            raise RequestRejected("AbacatePay charge is not refundable.")
        await self._request("/transparents/refund", payload={"id": charge.id})

    async def _find_id(self, attempt: Attempt) -> str:
        # CARD ignores externalId. Search the metadata, including later pages for conflicts.
        params = {
            "method": "CARD",
            "startDate": attempt.created_at.astimezone(ZoneInfo("America/Sao_Paulo"))
            .date()
            .isoformat(),
        }
        matches: set[str] = set()
        cursors: set[str] = set()
        while True:
            response = await self._request("/transparents/list", params=params)
            try:
                page = PaymentList.model_validate(response)
            except ValidationError:
                raise UncertainCharge() from None
            for entry in page.data:
                if entry.metadata and entry.metadata.get("polarAttemptId") == str(
                    attempt.id
                ):
                    matches.add(entry.id)
            if len(matches) > 1:
                raise VerificationError()
            if not page.pagination.hasMore:
                break
            cursor = page.pagination.next
            if not cursor or cursor in cursors or len(cursors) >= 99:
                raise UncertainCharge()
            cursors.add(cursor)
            params["after"] = cursor
        if not matches:
            raise UncertainCharge()
        return matches.pop()

    async def reconcile(
        self,
        attempt: Attempt,
        *,
        charge_id: str | None = None,
        notification: Notification | None = None,
    ) -> Charge:
        if notification is not None:
            event = notification.delivery.transparent
            if (
                notification.store != attempt.store
                or event.metadata.polarAttemptId != attempt.id
                or event.metadata.polarCustomerId != attempt.customer_id
                or event.amount != attempt.amount
                or event.devMode != attempt.store.dev_mode
                or (charge_id is not None and charge_id != event.id)
            ):
                raise VerificationError()
            charge_id = event.id
        if await self._store() != attempt.store:
            raise VerificationError()
        if charge_id is None:
            charge_id = await self._find_id(attempt)
        response = await self._request("/transparents/get", params={"id": charge_id})
        try:
            payment = CardPayment.model_validate(response.get("data"))
        except ValidationError:
            raise VerificationError() from None
        if payment.id != charge_id:
            raise VerificationError()
        return self._verified(attempt, payment)
