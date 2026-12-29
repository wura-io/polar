import json
from ipaddress import IPv4Address
from typing import Self

from fastapi import Request
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)

from polar.config import settings
from polar.exceptions import BadRequest
from polar.kit.encryption import EncryptedString
from polar.kit.http import get_ip_address
from polar.models import Checkout

SANDBOX_NUMBERS = {
    "visa": "4539656048392220",
    "visa_declined": "4916561358240741",
    "mastercard": "5263837253278275",
}


class AsaasCardInput(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, hide_input_in_errors=True
    )

    holder_name: str = Field(min_length=2, max_length=150, repr=False)
    number: str = Field(pattern=r"^[0-9]{13,19}$", repr=False)
    expiry_month: str = Field(pattern=r"^(0[1-9]|1[0-2])$", repr=False)
    expiry_year: str = Field(pattern=r"^20[0-9]{2}$", repr=False)
    ccv: str = Field(pattern=r"^[0-9]{3,4}$", repr=False)
    email: str = Field(min_length=3, max_length=254, repr=False)
    cpf_cnpj: str = Field(pattern=r"^([0-9]{11}|[0-9]{14})$", repr=False)
    postal_code: str = Field(pattern=r"^[0-9]{8}$", repr=False)
    address_number: str = Field(min_length=1, max_length=30, repr=False)
    phone: str = Field(pattern=r"^[0-9]{10,11}$", repr=False)

    @field_validator("number")
    @classmethod
    def reject_fixture(cls, value: str) -> str:
        if value in SANDBOX_NUMBERS.values():
            raise ValueError("Sandbox card")
        return value

    def holder(self) -> dict[str, str]:
        return {
            "name": self.holder_name,
            "email": self.email,
            "cpfCnpj": self.cpf_cnpj,
            "postalCode": self.postal_code,
            "addressNumber": self.address_number,
            "phone": self.phone,
        }


class AsaasDevice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    colorDepth: int = Field(gt=0, le=128)
    screenHeight: int = Field(gt=0, le=65535)
    screenWidth: int = Field(gt=0, le=65535)
    timeZoneOffset: int = Field(ge=-12, le=14)
    language: str = Field(min_length=1, max_length=35)
    userAgent: str = Field(min_length=1, max_length=1024)

    def authentication(self, ip: str) -> dict[str, object]:
        return {
            "deviceInfo": {**self.model_dump(), "remoteIp": ip},
            "threeDSecure": {"callbackUrl": callback_url()},
        }


class SensitiveCardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="wrap")
    @classmethod
    def validate_capture(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            return handler(data)
        except ValidationError:
            raise BadRequest("Check the card, holder and device details.") from None


class AsaasCapture(SensitiveCardRequest):
    asaas_card: AsaasCardInput = Field(exclude=True, repr=False)
    device: AsaasDevice = Field(exclude=True, repr=False)


def callback_url() -> str:
    return settings.generate_external_url("/v1/integrations/asaas/card-return")


def capture_ip(request: Request) -> str:
    if request.url.scheme != "https" or not callback_url().startswith("https://"):
        raise BadRequest("Asaas card capture requires HTTPS.")
    # The ASGI server, not a buyer-supplied forwarded header, resolves trusted proxies.
    ip = get_ip_address(request)
    try:
        address = IPv4Address(ip or "")
    except ValueError:
        raise BadRequest("A buyer IPv4 address is required.") from None
    if not address.is_global or address.is_multicast:
        raise BadRequest("A public buyer IPv4 address is required.")
    return str(address)


def _dispatch_context(checkout: Checkout) -> dict[str, str]:
    customer = checkout.payment_processor_metadata["asaas_customer_id"]
    return {
        "table": "checkouts",
        "column": "asaas_dispatch",
        "id": f"{checkout.id}:{checkout.organization_id}:{checkout.asaas_connection_id}:{checkout.customer_id}:{customer}",
    }


async def seal_dispatch(
    checkout: Checkout, device: AsaasDevice, token: SecretStr | None
) -> str:
    encrypted = await EncryptedString.encrypt(
        json.dumps(
            {
                "device": device.model_dump(),
                "token": token.get_secret_value() if token else None,
            }
        ),
        context=_dispatch_context(checkout),
    )
    return encrypted.encrypted_value


async def open_dispatch(
    checkout: Checkout, ciphertext: str
) -> tuple[AsaasDevice, SecretStr | None]:
    data = json.loads(
        await EncryptedString(ciphertext, _dispatch_context(checkout)).decrypt()
    )
    token = data["token"]
    return AsaasDevice.model_validate(data["device"]), SecretStr(
        token
    ) if token else None
