import re
from decimal import Decimal
from typing import Literal
from uuid import UUID

import httpx2
import structlog
from pydantic import BaseModel, Field, SecretStr, ValidationError

from polar.config import settings
from polar.kit.http import TLS13_CONTEXT
from polar.kit.utils import utc_now
from polar.logging import Logger

from .client import SANDBOX_API_BASE_URL, AsaasClientError

log: Logger = structlog.get_logger()


class AsaasCardDeclined(AsaasClientError):
    def __init__(self) -> None:
        super().__init__("Asaas declined the sandbox card payment.", status_code=400)


class AsaasCard(BaseModel):
    creditCardNumber: str = Field(pattern=r"^\d{4}$")
    creditCardBrand: str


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
    netValue: Decimal | None = Field(default=None, decimal_places=2)
    billingType: Literal["CREDIT_CARD"]
    status: str
    deleted: bool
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


class AsaasSandboxCards:
    def __init__(self, organization_id: UUID, api_key: SecretStr) -> None:
        key = api_key.get_secret_value()
        if settings.is_production() or not key.startswith("$aact_hmlg_"):
            raise AsaasClientError("Asaas sandbox is not configured", status_code=503)
        self.organization_id = organization_id
        self.client = httpx2.AsyncClient(
            base_url=SANDBOX_API_BASE_URL,
            verify=TLS13_CONTEXT,
            headers={"access_token": key, "User-Agent": "Polar"},
            timeout=httpx2.Timeout(65, connect=5),
        )

    async def customer(self, customer_id: UUID, *, create: bool = True) -> str:
        reference = f"polar:{self.organization_id}:{customer_id}"
        response = await self.client.get(
            "/customers", params={"externalReference": reference}
        )
        response.raise_for_status()
        matches = response.json()["data"]
        if not matches and create:
            response = await self.client.post(
                "/customers",
                json={
                    "name": "Cliente Teste Polar",
                    "cpfCnpj": "52998224725",
                    "externalReference": reference,
                    "notificationDisabled": True,
                },
            )
            response.raise_for_status()
            matches = [response.json()]
        if len(matches) != 1 or matches[0].get("externalReference") != reference:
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

    async def charge(
        self,
        *,
        checkout_id: UUID,
        customer_id: str,
        amount: int,
        test_card: Literal["visa", "visa_declined"],
        ip_address: str,
    ) -> str | None:
        existing = await self.find_payment(checkout_id)
        if existing is not None:
            existing.verify(checkout_id, customer_id, amount)
            return existing.id
        today = utc_now().date()
        # Official Asaas sandbox fixtures. The browser never sends a PAN or CVV.
        number = {"visa": "4539656048392220", "visa_declined": "4916561358240741"}
        try:
            response = await self.client.post(
                "/payments",
                json={
                    "customer": customer_id,
                    "billingType": "CREDIT_CARD",
                    "externalReference": str(checkout_id),
                    "value": amount / 100,
                    "dueDate": today.isoformat(),
                    "remoteIp": ip_address,
                    "creditCard": {
                        "holderName": "Cliente Teste Polar",
                        "number": number[test_card],
                        "expiryMonth": "12",
                        "expiryYear": str(today.year + 2),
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
                },
            )
        except httpx2.RequestError:
            # The charge may have succeeded. Only the read-only reconciliation
            # task may retry; never reopen the checkout on an unknown outcome.
            return None
        if response.status_code == 400:
            raise AsaasCardDeclined()
        if response.status_code in (401, 403):
            raise AsaasClientError("Asaas sandbox access denied", status_code=502)
        if not response.is_success:
            return None
        try:
            payment = AsaasPayment.model_validate_json(response.content)
        except ValidationError:
            return None
        payment.verify(checkout_id, customer_id, amount)
        return payment.id
