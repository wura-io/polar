from datetime import date, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator
from stdnum.br import cnpj, cpf

from polar.kit.schemas import IDSchema, Schema
from polar.kit.versioning import QuerySchema
from polar.models.fiscal import FiscalStatus

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)
]
Municipality = Annotated[str, Field(pattern=r"^[0-9]{7}$")]
Environment = Literal["simulation", "restricted", "production"]


class FiscalParty(Schema):
    name: Name
    tax_id: str = Field(max_length=20, repr=False)

    @field_validator("tax_id")
    @classmethod
    def validate_document(cls, value: str) -> str:
        value = cnpj.compact(value)
        if not value.isascii() or not (cnpj.is_valid(value) or cpf.is_valid(value)):
            raise ValueError("Invalid CPF or CNPJ")
        return value


class FiscalRecipient(FiscalParty):
    beneficiary: FiscalParty | None = Field(
        None, description="Service destination, only if different from the acquirer."
    )


class FiscalIssuer(FiscalParty):
    size: Literal["ME", "EPP"]
    municipality: Municipality
    registration: str | None = Field(None, min_length=1, max_length=15)
    postal_code: str = Field(pattern=r"^[0-9]{8}$")
    street: Name
    number: str = Field(min_length=1, max_length=20)
    neighborhood: Name

    @field_validator("tax_id")
    @classmethod
    def require_company(cls, value: str) -> str:
        if not cnpj.is_valid(value):
            raise ValueError("Expected CNPJ")
        return value


class IBSCBS(Schema):
    operation: str = Field(pattern=r"^[0-9]{6}$")
    cst: str = Field(pattern=r"^[0-9]{3}$")
    classification: str = Field(pattern=r"^[0-9]{6}$")


class FiscalProfile(Schema):
    description: Name
    national_code: str = Field(pattern=r"^[0-9]{6}$")
    municipal_code: str | None = Field(None, pattern=r"^[0-9]{3}$")
    municipality: Municipality
    service: Literal["continuous", "on_delivery"]
    iss_withheld: bool
    iss_rate_bps: int | None = Field(None, ge=200, le=500)
    simples_rate_bps: int | None = Field(
        None,
        ge=0,
        le=9999,
        strict=True,
        description="Approximate total Simples Nacional tax rate in basis points (pTotTribSN). Required to enable issuance.",
    )
    ibs_cbs: IBSCBS | None = None


class FiscalConfiguration(Schema):
    enabled: bool
    environment: Environment
    issuer: FiscalIssuer
    series: int = Field(ge=1, le=89999)
    first_number: int = Field(ge=1, le=999999999999999)
    starts_on: date
    default_profile: FiscalProfile
    products: dict[UUID, FiscalProfile | None] = Field(min_length=1)
    simulation: Literal[
        "authorize", "reject", "expired", "unavailable", "timeout", "duplicate"
    ] = "authorize"

    @model_validator(mode="after")
    def check_transport(self) -> Self:
        if self.environment != "simulation" and self.simulation != "authorize":
            raise ValueError("Simulation scenarios require a simulated environment")
        return self


class FiscalOverview(Schema):
    configuration: FiscalConfiguration | None
    next_number: int | None
    expires_at: datetime | None
    sandbox: bool
    audit: list[dict[str, str]]


class FiscalEvent(IDSchema):
    order_id: UUID
    status: FiscalStatus


class CustomerFiscalInvoice(FiscalEvent):
    customer_id: UUID
    subscription_id: UUID | None
    competence: date
    amount: int
    recipient_name: str | None
    environment: Environment
    number: str | None
    access_key: str | None
    replaces_id: UUID | None


class FiscalInvoice(CustomerFiscalInvoice):
    history: list[dict[str, str]]
    review: str | None
    dps_id: str | None


class FiscalFilters(QuerySchema):
    organization_id: UUID | None = None
    customer_id: UUID | None = None
    order_id: UUID | None = None
    subscription_id: UUID | None = None
    competence: date | None = None
    status: FiscalStatus | None = None


class FiscalAction(Schema):
    action: Literal["retry", "cancel", "replace", "keep"]
    recipient: FiscalRecipient | None = None
    reason: Name


class FiscalDownload(Schema):
    url: str
    expires_at: datetime
