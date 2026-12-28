import re
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    EmailStr,
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)
from stdnum.br import cnpj, cpf

from polar.exceptions import BadRequest
from polar.kit.schemas import Schema

type Amount = Annotated[int, Field(strict=True, ge=100)]
type ChargeID = Annotated[str, Field(pattern=r"^card_[A-Za-z0-9_-]+$")]


class Store(BaseModel, frozen=True):
    id: str = Field(min_length=1)
    dev_mode: StrictBool


class CardAccess(BaseModel, frozen=True):
    store: Store
    transparent: StrictBool = False
    off_session: StrictBool = False


class Attempt(BaseModel, frozen=True):
    id: UUID
    store: Store
    customer_id: UUID
    created_at: AwareDatetime
    amount: Amount
    currency: Literal["BRL"]
    renewal_consent: StrictBool = False

    @property
    def metadata(self) -> dict[str, str]:
        return {
            "polarAttemptId": str(self.id),
            "polarCustomerId": str(self.customer_id),
        }


class Customer(BaseModel, frozen=True, extra="forbid", hide_input_in_errors=True):
    name: str = Field(min_length=1, max_length=150, repr=False)
    email: EmailStr = Field(max_length=150, repr=False)
    taxId: str = Field(repr=False)
    cellphone: str = Field(min_length=8, max_length=20, repr=False)

    @field_validator("taxId")
    @classmethod
    def validate_document(cls, value: str) -> str:
        if not cpf.is_valid(value) and not cnpj.is_valid(value):
            raise ValueError("Invalid CPF or CNPJ")
        return value


class TokenizationOptions(BaseModel, frozen=True, hide_input_in_errors=True):
    publicKey: str = Field(pattern=r"^pk_\S+$")
    amount: Amount


class BrowserToken(BaseModel, frozen=True, extra="forbid"):
    token: SecretStr = Field(exclude=True, repr=False)

    @model_validator(mode="wrap")
    @classmethod
    def validate_token(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            result = handler(data)
            if re.fullmatch(r"ctok_\S+", result.token.get_secret_value()):
                return result
        except ValidationError:
            pass
        raise BadRequest("Invalid AbacatePay browser token.")


def validate_card_token(value: SecretStr) -> SecretStr:
    token = value.get_secret_value()
    if not token.strip() or len(token) > 200 or token.startswith("ctok_"):
        raise ValueError("Invalid saved card token")
    return value


type CardToken = Annotated[SecretStr, AfterValidator(validate_card_token)]


class SavedCard(BaseModel, frozen=True, extra="forbid", hide_input_in_errors=True):
    store: Store
    customer_id: UUID
    token: CardToken = Field(exclude=True, repr=False)


class ChargeStatus(StrEnum):
    pending = "PENDING"
    approved = "APPROVED"
    paid = "PAID"
    failed = "FAILED"
    refunded = "REFUNDED"
    under_dispute = "UNDER_DISPUTE"

    @property
    def successful(self) -> bool:
        return self in (ChargeStatus.approved, ChargeStatus.paid)


class Charge(BaseModel, frozen=True):
    id: ChargeID
    status: ChargeStatus
    updated_at: AwareDatetime | None = None
    fee: int | None = None
    saved_card: SavedCard | None = Field(default=None, exclude=True, repr=False)


class CardPayment(BaseModel):
    id: ChargeID
    status: ChargeStatus
    updatedAt: AwareDatetime | None = None
    platformFee: int | None = Field(default=None, strict=True, ge=0)
    amount: Amount
    currency: Literal["BRL"]
    devMode: StrictBool
    method: Literal["CARD"] = "CARD"
    metadata: dict[str, str]
    cardToken: CardToken | None = Field(default=None, exclude=True, repr=False)


class ListedPayment(BaseModel):
    id: ChargeID
    metadata: dict[str, object] | None


class Pagination(BaseModel):
    hasMore: StrictBool
    next: str | None


class PaymentList(BaseModel):
    data: list[ListedPayment]
    pagination: Pagination


class Installment(BaseModel):
    installmentCount: int = Field(strict=True)
    total: Amount


class Quote(BaseModel):
    installments: list[Installment]


class AbacatePayCredentials(Schema, extra="forbid"):
    api_key: SecretStr
    public_key: str = Field(pattern=r"^pk_[a-zA-Z0-9_-]+$", max_length=255)
    webhook_secret: SecretStr
    off_session: StrictBool

    @model_validator(mode="wrap")
    @classmethod
    def validate_credentials(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            credentials = handler(data)
        except ValidationError:
            raise BadRequest("Invalid AbacatePay credentials.") from None
        secret = credentials.webhook_secret.get_secret_value()
        if not re.fullmatch(r"[!-~]{32,255}", secret) or secret.startswith(
            ("abc_", "pk_")
        ):
            raise BadRequest(
                "Use a separate webhook secret of 32 to 255 printable ASCII characters without spaces."
            )
        return credentials


class AbacatePaySettings(Schema):
    account_suffix: str
    webhook_url: str | None
    off_session: bool


class AbacatePayCard(BrowserToken):
    tax_id: SecretStr = Field(repr=False)
    cellphone: SecretStr = Field(repr=False)
    auto_renew: StrictBool
