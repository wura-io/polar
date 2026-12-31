import re
from decimal import Decimal
from ipaddress import IPv4Address
from typing import Literal
from uuid import UUID

import httpx2
import structlog
from pydantic import BaseModel, Field, SecretStr, ValidationError

from polar.exceptions import BadRequest
from polar.kit.http import TLS13_CONTEXT
from polar.kit.utils import utc_now
from polar.logging import Logger
from polar.models.asaas_connection import AsaasEnvironment

from .capture import SANDBOX_NUMBERS, AsaasCardInput, AsaasDevice
from .client import AsaasClientError, api_base_url

log: Logger = structlog.get_logger()

CAPTURE_FAILURE_EVENTS = {
    "PAYMENT_CREDIT_CARD_CAPTURE_REFUSED",
    "PAYMENT_CREDIT_CARD_THREE_D_SECURE_CHALLENGE_FAILED",
}


def valid_buyer_ip(value: str | None) -> bool:
    if not isinstance(value, str):
        return False
    try:
        address = IPv4Address(value)
    except ValueError:
        return False
    return not (address.is_unspecified or address.is_multicast or address.is_reserved)


class AsaasAccessDenied(AsaasClientError):
    def __init__(self) -> None:
        super().__init__("Asaas denied payment access. Check account permissions.", 502)


class AsaasCardDeclined(AsaasClientError):
    def __init__(self) -> None:
        super().__init__("Asaas declined the card payment.", status_code=400)


TokenizationErrorCode = Literal[
    "card_tokenization_declined",
    "card_tokenization_invalid",
    "card_tokenization_unknown",
]


class AsaasTokenizationError(AsaasClientError):
    def __init__(
        self, code: TokenizationErrorCode, message: str, status_code: int
    ) -> None:
        self.code = code
        super().__init__(message, status_code)


class AsaasCard(BaseModel):
    creditCardNumber: str = Field(pattern=r"^\d{4}$")
    creditCardBrand: str = Field(pattern=r"^[A-Za-z][A-Za-z_ -]{0,39}$")


class AsaasTokenizedCard(AsaasCard):
    creditCardToken: SecretStr = Field(min_length=1, exclude=True, repr=False)


class AsaasRefund(BaseModel):
    status: str
    value: Decimal = Field(gt=0, decimal_places=2, max_digits=18)
    description: str | None = None


class AsaasChargeback(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    payment: str
    status: str
    value: Decimal = Field(gt=0, decimal_places=2, max_digits=18)
    reason: str | None = None


class AsaasPayment(BaseModel):
    id: str = Field(pattern=r"^pay_[A-Za-z0-9_]+$")
    customer: str
    externalReference: UUID
    value: Decimal
    currency: Literal["BRL"] = "BRL"
    netValue: Decimal | None = Field(default=None, decimal_places=2)
    billingType: Literal["CREDIT_CARD"]
    status: str
    deleted: bool
    threeDSecureChallengeUrl: SecretStr | None = Field(
        default=None, exclude=True, repr=False
    )
    creditCard: AsaasCard | None = None
    refunds: list[AsaasRefund] | None = None
    chargeback: AsaasChargeback | None = None

    @property
    def refunded_amount(self) -> int:
        return sum(
            int(refund.value * 100)
            for refund in self.refunds or ()
            if refund.status == "DONE"
        )

    def verify(
        self,
        checkout_id: UUID,
        customer_id: str,
        amount: int,
        *,
        allow_deleted: bool = False,
    ) -> None:
        if (
            (self.deleted and not allow_deleted)
            or self.externalReference != checkout_id
            or self.customer != customer_id
            or self.value * 100 != amount
        ):
            raise AsaasClientError("Asaas payment mismatch", status_code=502)


class AsaasPaymentList(BaseModel):
    totalCount: int = Field(strict=True)
    data: list[AsaasPayment]


class AsaasAccountKey(SecretStr):
    def __init__(
        self, organization_id: UUID, value: str, environment: AsaasEnvironment
    ):
        super().__init__(value)
        self.organization_id = organization_id
        self.environment = environment


class AsaasCards:
    def __init__(self, organization_id: UUID, api_key: AsaasAccountKey) -> None:
        key = api_key.get_secret_value()
        if api_key.organization_id != organization_id:
            raise AsaasClientError("Asaas account mismatch", status_code=503)
        self.live = api_key.environment == AsaasEnvironment.production
        self.organization_id = organization_id
        self.client = httpx2.AsyncClient(
            base_url=api_base_url(key, api_key.environment),
            verify=TLS13_CONTEXT,
            headers={"access_token": key, "User-Agent": "Polar"},
            timeout=httpx2.Timeout(65, connect=5),
        )

    async def customer(
        self,
        customer_id: UUID,
        *,
        create: bool = True,
        card: AsaasCardInput | None = None,
    ) -> str:
        if create and self.live != (card is not None):
            raise BadRequest("Invalid Asaas customer environment.")
        try:
            return await self._customer(customer_id, create, card)
        except httpx2.HTTPError, ValueError, KeyError, TypeError:
            raise AsaasClientError(
                "Unable to verify Asaas customer. Check customer permissions and details.",
                502,
            ) from None

    async def _customer(
        self, customer_id: UUID, create: bool, card: AsaasCardInput | None
    ) -> str:
        reference = f"polar:{self.organization_id}:{customer_id}"
        response = await self.client.get(
            "/customers", params={"externalReference": reference}
        )
        response.raise_for_status()
        page = response.json()
        matches = page["data"]
        if (
            not isinstance(matches, list)
            or page.get("hasMore")
            or page.get("totalCount", len(matches)) != len(matches)
        ):
            raise AsaasClientError("Ambiguous Asaas customer", status_code=502)
        if not matches and create:
            response = await self.client.post(
                "/customers",
                json={
                    **(
                        card.holder()
                        if card
                        else {"name": "Cliente Teste Polar", "cpfCnpj": "52998224725"}
                    ),
                    "externalReference": reference,
                    "notificationDisabled": True,
                },
            )
            response.raise_for_status()
            matches = [response.json()]
        if (
            len(matches) != 1
            or not isinstance(matches[0], dict)
            or matches[0].get("externalReference") != reference
            or not isinstance(matches[0].get("id"), str)
            or not matches[0]["id"].strip()
        ):
            raise AsaasClientError("Ambiguous Asaas customer", status_code=502)
        return str(matches[0]["id"])

    async def find_payment(
        self, checkout_id: UUID, *, payment_id: str | None = None
    ) -> AsaasPayment | None:
        response = await self.client.get(
            "/payments", params={"externalReference": str(checkout_id)}
        )
        response.raise_for_status()
        try:
            result = AsaasPaymentList.model_validate_json(response.content)
        except ValidationError:
            raise AsaasClientError("Invalid Asaas payment", status_code=502) from None
        if result.totalCount == 0 and not result.data:
            if payment_id is None:
                return None
            # Deleted charges may no longer appear in the listing.
            response = await self.client.get(f"/payments/{payment_id}")
            if response.status_code == 404:
                return None
            response.raise_for_status()
            try:
                return AsaasPayment.model_validate_json(response.content)
            except ValidationError:
                raise AsaasClientError(
                    "Invalid Asaas payment", status_code=502
                ) from None
        if result.totalCount != 1 or len(result.data) != 1:
            raise AsaasClientError("Ambiguous Asaas payment", status_code=502)
        return result.data[0]

    async def request_refund(
        self, charge: AsaasPayment, amount: int, reference: str
    ) -> bool | None:
        try:
            response = await self.client.post(
                f"/payments/{charge.id}/refund",
                json={"value": amount / 100, "description": reference},
            )
        except httpx2.RequestError:
            return None
        if response.status_code in {400, 401, 403, 404}:
            try:
                code = response.json()["errors"][0]["code"]
            except ValueError, KeyError, IndexError, TypeError:
                code = None
            log.warning(
                "asaas.refund.rejected",
                status_code=response.status_code,
                error_code=code
                if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,64}", code)
                else "unknown",
            )
            return False
        return True if response.is_success else None

    def _test_card(
        self,
        test_card: Literal["visa", "visa_declined", "mastercard"],
        expiry_year: int,
    ) -> dict[str, dict[str, str]]:
        if self.live:
            raise BadRequest("Test cards require an Asaas sandbox connection.")
        # Official Asaas sandbox fixtures. The browser never sends a PAN or CVV.
        return {
            "creditCard": {
                "holderName": "Cliente Teste Polar",
                "number": SANDBOX_NUMBERS[test_card],
                "expiryMonth": "12",
                "expiryYear": str(expiry_year),
                "ccv": "123",
            },
            "creditCardHolderInfo": {
                "name": "Cliente Teste Polar",
                "email": "polar-sandbox@example.com",
                "cpfCnpj": "52998224725",
                "postalCode": "01001000",
                "addressNumber": "100",
                "phone": "11900000000",
            },
        }

    async def _tokenize(self, payload: dict[str, object]) -> AsaasTokenizedCard:
        try:
            response = await self.client.post(
                "/creditCard/tokenizeCreditCard", json=payload
            )
            if response.status_code in (401, 403):
                raise AsaasTokenizationError(
                    "card_tokenization_invalid",
                    "Asaas denied card tokenization. Check account permissions.",
                    502,
                )
            if response.status_code == 400:
                match response.json():
                    case {"errors": [{"code": "invalid_creditCard"}]}:
                        raise AsaasTokenizationError(
                            "card_tokenization_declined",
                            "Card declined before payment. Check the card or use a different one.",
                            400,
                        )
                    case {
                        "errors": [
                            {
                                "code": "invalid_customer"
                                | "invalid_access_token"
                                | "invalid_action"
                            }
                        ]
                    }:
                        raise AsaasTokenizationError(
                            "card_tokenization_invalid",
                            "Card setup was rejected. Check the payment details and configuration.",
                            400,
                        )
            response.raise_for_status()
            return AsaasTokenizedCard.model_validate_json(response.content)
        except httpx2.HTTPError, ValueError:
            raise AsaasTokenizationError(
                "card_tokenization_unknown",
                "Unable to verify card setup. Check the checkout status before taking further action.",
                502,
            ) from None

    async def tokenize_live(
        self, customer_id: str, card: AsaasCardInput, ip_address: str
    ) -> AsaasTokenizedCard:
        if not self.live or not valid_buyer_ip(ip_address):
            raise BadRequest(
                "A production account and buyer IPv4 address are required."
            )
        result = await self._tokenize(
            {
                "customer": customer_id,
                "remoteIp": ip_address,
                "creditCard": {
                    "holderName": card.holder_name,
                    "number": card.number,
                    "expiryMonth": card.expiry_month,
                    "expiryYear": card.expiry_year,
                    "ccv": card.ccv,
                },
                "creditCardHolderInfo": card.holder(),
            }
        )
        if (
            result.creditCardNumber != card.number[-4:]
            or not result.creditCardToken.get_secret_value().strip()
            or card.number in result.creditCardToken.get_secret_value()
        ):
            raise AsaasTokenizationError(
                "card_tokenization_unknown", "Invalid Asaas card response.", 502
            )
        return result

    async def tokenize(
        self,
        *,
        customer_id: str,
        test_card: Literal["visa", "visa_declined", "mastercard"],
        ip_address: str,
        expiry_year: int,
    ) -> AsaasTokenizedCard:
        fixture = self._test_card(test_card, expiry_year)
        card = await self._tokenize(
            {"customer": customer_id, "remoteIp": ip_address, **fixture}
        )
        if (
            card.creditCardNumber != fixture["creditCard"]["number"][-4:]
            or card.creditCardBrand.upper()
            != ("MASTERCARD" if test_card == "mastercard" else "VISA")
            or not card.creditCardToken.get_secret_value().strip()
        ):
            raise AsaasTokenizationError(
                "card_tokenization_unknown", "Invalid Asaas sandbox card.", 502
            )
        return card

    async def charge(
        self,
        *,
        checkout_id: UUID,
        customer_id: str,
        amount: int,
        test_card: Literal["visa", "visa_declined"],
        ip_address: str,
    ) -> AsaasPayment | None:
        existing = await self.find_payment(checkout_id)
        if existing is not None:
            existing.verify(checkout_id, customer_id, amount)
            return existing
        return await self._post_card(
            checkout_id,
            customer_id,
            amount,
            {"remoteIp": ip_address, **self._test_card(test_card, utc_now().year + 2)},
        )

    async def charge_token(
        self,
        *,
        reference: UUID,
        customer_id: str,
        amount: int,
        token: SecretStr,
        ip_address: str,
        device: AsaasDevice | None = None,
    ) -> AsaasPayment | None:
        """Dispatch once after the caller has durably claimed the attempt."""
        if (
            not valid_buyer_ip(ip_address)
            or not token.get_secret_value()
            or amount <= 0
            or self.live != (device is not None)
        ):
            raise AsaasClientError("Incomplete Asaas card payment.", 400)
        existing = await self.find_payment(reference)
        if existing is not None:
            existing.verify(reference, customer_id, amount)
            return existing
        return await self._post_card(
            reference,
            customer_id,
            amount,
            {
                "remoteIp": ip_address,
                "creditCardToken": token.get_secret_value(),
                **(device.authentication(ip_address) if device else {}),
            },
        )

    async def create_pending(
        self, reference: UUID, customer_id: str, amount: int
    ) -> AsaasPayment | None:
        return await self._post_card(reference, customer_id, amount, {})

    async def pay_pending(
        self,
        charge: AsaasPayment,
        token: SecretStr,
        *,
        authentication: dict[str, object] | None = None,
    ) -> AsaasPayment | None:
        if (
            charge.status != "PENDING"
            or charge.threeDSecureChallengeUrl is not None
            or charge.deleted
            or charge.creditCard is not None
            or charge.refunds
            or charge.chargeback is not None
            or not token.get_secret_value().strip()
        ):
            raise AsaasClientError("Asaas charge is not payable.", 400)
        try:
            response = await self.client.post(
                f"/payments/{charge.id}/payWithCreditCard",
                json={
                    "creditCardToken": token.get_secret_value(),
                    **(authentication or {}),
                },
            )
        except httpx2.RequestError:
            return None
        if response.status_code in (401, 403):
            raise AsaasAccessDenied()
        # An invalid state (including already paid) can also return HTTP 400.
        if response.status_code == 400:
            try:
                code = response.json()["errors"][0]["code"]
            except ValueError, KeyError, IndexError, TypeError:
                return None
            if code == "invalid_creditCard":
                raise AsaasCardDeclined()
        if response.is_success:
            try:
                result = AsaasPayment.model_validate_json(response.content)
            except ValidationError:
                return None
            if result.id != charge.id:
                raise AsaasClientError("Asaas payment mismatch", status_code=502)
            result.verify(
                charge.externalReference, charge.customer, int(charge.value * 100)
            )
            return result
        return None

    async def _post_card(
        self,
        reference: UUID,
        customer_id: str,
        amount: int,
        credentials: dict[str, object],
    ) -> AsaasPayment | None:
        try:
            response = await self.client.post(
                "/payments",
                json={
                    "customer": customer_id,
                    "billingType": "CREDIT_CARD",
                    "externalReference": str(reference),
                    "value": amount / 100,
                    "dueDate": utc_now().date().isoformat(),
                    **credentials,
                },
            )
        except httpx2.RequestError:
            # The charge may have succeeded. Only the read-only reconciliation
            # task may retry; never reopen the checkout on an unknown outcome.
            return None
        if response.status_code in (400, 422):
            raise AsaasCardDeclined()
        if response.status_code in (401, 403):
            raise AsaasAccessDenied()
        if not response.is_success:
            return None
        try:
            payment = AsaasPayment.model_validate_json(response.content)
        except ValidationError:
            return None
        payment.verify(reference, customer_id, amount)
        return payment
