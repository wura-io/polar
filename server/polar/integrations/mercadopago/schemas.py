from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    RootModel,
    SecretStr,
    StrictBool,
    StrictInt,
    ValidationError,
    model_validator,
)

from polar.exceptions import BadRequest
from polar.kit.schemas import Schema


class MercadoPagoSettings(Schema):
    seller_id: str = Field(pattern=r"^[0-9]+$")
    application_id: str = Field(pattern=r"^[0-9]+$")
    public_key: str = Field(
        pattern=r"^(APP_USR|TEST)-[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}$"
    )
    access_token: SecretStr
    webhook_secret: SecretStr | None = Field(None, min_length=16)

    @model_validator(mode="wrap")
    @classmethod
    def validate_credentials(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        try:
            return handler(data)
        except ValidationError:
            raise BadRequest("Invalid Mercado Pago credentials.") from None


type Brand = Literal["visa", "master", "amex", "hipercard", "elo"]
type OrderID = Annotated[str, Field(pattern=r"^ORD[A-Z0-9]+$")]
type ResourceID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
type MerchantID = Annotated[str, Field(pattern=r"^[0-9]+$", coerce_numbers_to_str=True)]


class Account(BaseModel, frozen=True):
    seller_id: MerchantID
    application_id: MerchantID
    live_mode: StrictBool


class Credentials(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    account: Account
    access_token: SecretStr = Field(min_length=1, exclude=True)
    automatic_payments_enabled: StrictBool = False


class CardToken(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    token: SecretStr = Field(min_length=32, max_length=33, exclude=True)
    payment_method_id: Brand


class Customer(BaseModel, frozen=True):
    account: Account
    id: ResourceID


class RecurringCard(BaseModel, frozen=True):
    customer: Customer
    profile_id: ResourceID | None = None


class Attempt(BaseModel, frozen=True):
    id: UUID
    account: Account
    created_at: AwareDatetime
    amount: StrictInt = Field(gt=0, lt=10**17)
    currency: Literal["brl"]
    payment_method_id: Brand
    recurring: RecurringCard | None = None

    @property
    def total(self) -> Decimal:
        return Decimal(self.amount).scaleb(-2)


class Seller(BaseModel):
    id: MerchantID
    site_id: str
    tags: list[str]


class CreatedCustomer(BaseModel):
    id: ResourceID
    live_mode: StrictBool


class ExistingCustomer(BaseModel):
    code: Literal["101"]
    customer_id: ResourceID


class CustomerConflict(BaseModel):
    cause: tuple[ExistingCustomer]


class CustomerResponse(RootModel[CreatedCustomer | CustomerConflict]):
    pass


class ProfileMethod(BaseModel):
    id: str
    type: str
    status: str


class PaymentProfile(BaseModel):
    id: ResourceID
    status: str
    payment_methods: list[ProfileMethod]
    max_day_overdue: int | None = None
    sequence_control: str | None = None


class OrderReference(BaseModel):
    id: OrderID


class OrderError(BaseModel):
    code: str


class OrderFailure(BaseModel):
    errors: list[OrderError]
    data: OrderReference | None = None


class Paging(BaseModel):
    total: int


class OrderSearch(BaseModel):
    data: list[OrderReference]
    paging: Paging


class IntegrationData(BaseModel):
    application_id: MerchantID


class PaymentMethod(BaseModel):
    id: str
    type: str


class AutomaticPayments(BaseModel):
    payment_profile_id: ResourceID


class Payer(BaseModel):
    customer_id: ResourceID | None = None


class Payment(BaseModel):
    id: str = Field(min_length=1)
    status: str
    status_detail: str
    amount: Decimal
    paid_amount: Decimal | None = None
    refunded_amount: Decimal | None = None
    payment_method: PaymentMethod | None = None
    automatic_payments: AutomaticPayments | None = None


class RefundTransaction(BaseModel):
    id: ResourceID
    transaction_id: ResourceID
    amount: Decimal = Field(gt=0, decimal_places=2)
    status: str


class RefundTransactions(BaseModel):
    refunds: tuple[RefundTransaction, ...] = ()


class RefundResponse(OrderReference):
    transactions: RefundTransactions


class ChargebackTransaction(BaseModel):
    case_id: MerchantID
    transaction_id: ResourceID
    amount: Decimal | None = Field(None, gt=0, decimal_places=2)


class Chargeback(BaseModel):
    id: MerchantID
    live_mode: StrictBool
    currency: Literal["BRL"]
    amount: Decimal = Field(gt=0, decimal_places=2)
    coverage_applied: StrictBool | None
    documentation_status: str
    date_documentation_deadline: AwareDatetime | None = None
    date_last_updated: AwareDatetime
    reason: str | None = None


class Transactions(RefundTransactions):
    payments: tuple[Payment]
    chargebacks: tuple[ChargebackTransaction, ...] = ()


class State(StrEnum):
    paid = "paid"
    pending = "pending"
    action_required = "action_required"
    declined = "declined"
    canceled = "canceled"
    expired = "expired"
    reversed = "reversed"
    unknown = "unknown"


class Order(OrderReference):
    last_updated_date: AwareDatetime | None = None
    type: str
    user_id: MerchantID
    integration_data: IntegrationData
    country_code: str
    currency: str
    currency_id: str | None = None
    live_mode: StrictBool | None = None
    external_reference: str
    total_amount: Decimal
    total_paid_amount: Decimal | None = None
    status: str
    status_detail: str
    transactions: Transactions
    payer: Payer | None = None

    @property
    def profile_id(self) -> str | None:
        automatic = self.transactions.payments[0].automatic_payments
        return automatic.payment_profile_id if automatic else None

    @property
    def state(self) -> State:
        (payment,) = self.transactions.payments
        if (
            self.status in {"refunded", "charged_back"}
            or self.status_detail == "partially_refunded"
        ):
            return State.reversed
        if (
            self.status == payment.status == "processed"
            and self.status_detail == payment.status_detail == "accredited"
        ):
            if self.total_paid_amount == payment.paid_amount == self.total_amount:
                return State.paid
            return State.unknown
        if (
            self.status in {"created", "processing"}
            or self.status_detail == "waiting_retry"
        ):
            return State.pending
        if self.status == "action_required":
            return State.action_required
        unsuccessful = {"canceled", "failed", "expired"}
        if self.status in unsuccessful and payment.status in unsuccessful:
            if self.total_paid_amount or payment.paid_amount:
                return State.unknown
            if self.status_detail == "expired" or self.status == "expired":
                return State.expired
            return State.canceled if self.status == "canceled" else State.declined
        return State.unknown
