import re
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    model_validator,
)

from polar.exceptions import BadRequest

API_URL = "https://api.pagar.me/core/v5"

type AccountID = Annotated[str, Field(pattern=r"^acc_[a-zA-Z0-9]+$")]
type CustomerID = Annotated[str, Field(pattern=r"^cus_[a-zA-Z0-9]+$")]
type CardID = Annotated[str, Field(pattern=r"^card_[a-zA-Z0-9]+$")]
type OrderID = Annotated[str, Field(pattern=r"^or_[a-zA-Z0-9]+$")]
type ChargeID = Annotated[str, Field(pattern=r"^ch_[a-zA-Z0-9]+$")]
type Cents = Annotated[int, Field(strict=True, gt=0)]


class Account(BaseModel, frozen=True):
    id: AccountID
    environment: Literal["sandbox", "production"]


class Credentials(BaseModel, frozen=True, hide_input_in_errors=True):
    account: Account
    mode: Literal["psp", "gateway"]
    secret_key: SecretStr
    public_key: str

    @model_validator(mode="after")
    def check_keys(self) -> Self:
        suffix = "test_" if self.account.environment == "sandbox" else "(?!test_)"
        if not (
            re.fullmatch(
                rf"sk_{suffix}[a-zA-Z0-9_]+", self.secret_key.get_secret_value()
            )
            and re.fullmatch(rf"pk_{suffix}[a-zA-Z0-9_]+", self.public_key)
        ):
            raise BadRequest("Invalid Pagar.me keys for this environment.")
        return self

    @property
    def tokenization_url(self) -> str:
        return f"{API_URL}/tokens?appId={self.public_key}"


class CardToken(BaseModel, frozen=True, extra="forbid", hide_input_in_errors=True):
    token: SecretStr

    @model_validator(mode="wrap")
    @classmethod
    def check_token(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            value = handler(data)
        except ValidationError:
            raise BadRequest("Expected only a Pagar.me card token.") from None
        if not re.fullmatch(r"token_[a-zA-Z0-9]+", value.token.get_secret_value()):
            raise BadRequest("Invalid Pagar.me card token.")
        return value


class BillingAddress(
    BaseModel, extra="forbid", str_min_length=1, hide_input_in_errors=True
):
    line_1: str
    line_2: str | None = None
    zip_code: str
    city: str
    state: str
    country: str


class SavedCard(BaseModel, frozen=True):
    account: Account
    customer_id: CustomerID
    card_id: CardID = Field(repr=False)


class PaymentOrigin(BaseModel, frozen=True):
    charge_id: ChargeID = Field(max_length=35)
    card: SavedCard
    amount: Cents


class Attempt(BaseModel, frozen=True, extra="forbid"):
    id: UUID
    amount: Cents
    currency: Literal["BRL"]
    card: SavedCard
    recurrence_cycle: Literal["first", "subsequent"] | None = None
    origin: PaymentOrigin | None = None

    @model_validator(mode="after")
    def check_origin(self) -> Self:
        if self.recurrence_cycle == "subsequent":
            if (
                not self.origin
                or self.origin.card != self.card
                or self.origin.amount != self.amount
            ):
                raise BadRequest("A matching first Pagar.me payment is required.")
        elif self.origin is not None:
            raise BadRequest("Only renewals can reference a Pagar.me payment origin.")
        return self


class Payment(BaseModel, frozen=True):
    order_id: OrderID
    charge_id: ChargeID
    status: Literal["paid", "pending", "failed", "canceled", "review"]
    origin: PaymentOrigin | None = None


class Response(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class HookAccount(Response):
    id: AccountID


class HookSummary(Response):
    account: HookAccount


class HookList(Response):
    data: list[HookSummary]


class CustomerRef(Response):
    id: CustomerID


class Customer(CustomerRef):
    name: str = Field(min_length=1, repr=False)
    email: str | None = Field(default=None, repr=False)
    document: str | None = Field(default=None, repr=False)
    type: str | None = None
    address: dict[str, object] | None = Field(default=None, repr=False)
    phones: dict[str, object] | None = Field(default=None, repr=False)

    @property
    def has_psp_details(self) -> bool:
        if not (
            self.email and self.document and self.type in ("individual", "company")
        ):
            return False
        address = self.address or {}
        if not all(
            address.get(key)
            for key in ("line_1", "zip_code", "city", "state", "country")
        ):
            return False
        phones = self.phones or {}
        return any(
            isinstance(phone, dict)
            and all(phone.get(key) for key in ("country_code", "area_code", "number"))
            for phone in (phones.get("mobile_phone"), phones.get("home_phone"))
        )


class CardRef(Response):
    id: CardID = Field(repr=False)


class Card(CardRef):
    customer: CustomerRef
    status: Literal["active"]
    type: Literal["credit"]


class OrderRef(Response):
    id: OrderID
    code: str


class Paging(Response):
    total: int
    next: str | None = None


class OrderList(Response):
    data: list[OrderRef]
    paging: Paging


class OriginRef(Response):
    charge_id: ChargeID


class ChargeRef(Response):
    id: ChargeID
    recurrence_cycle: str | None = None
    payment_origin: OriginRef | None = None


class Order(OrderRef):
    amount: Cents
    currency: str
    customer: CustomerRef
    status: str
    closed: bool
    charges: list[ChargeRef]


class Transaction(Response):
    transaction_type: str
    status: str
    amount: Cents
    success: bool
    card: CardRef | None = None


class Charge(ChargeRef):
    code: str
    amount: Cents
    paid_amount: int | None = None
    currency: str
    payment_method: str
    customer: CustomerRef
    status: str
    order: OrderRef | None = None
    last_transaction: Transaction | None = None
