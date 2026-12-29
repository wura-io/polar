from datetime import datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import (
    Field,
    ModelWrapValidatorHandler,
    SecretStr,
    ValidationError,
    model_validator,
)

from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest
from polar.kit.schemas import Schema
from polar.models.asaas_connection import AsaasEnvironment
from polar.openapi import destructive_when_equals


class PaymentProviderSettings(Schema):
    processor: PaymentProcessor | None
    environment: AsaasEnvironment
    account_suffix: str | None


class PaymentProviderOverview(PaymentProviderSettings):
    connections: list[PaymentProviderSettings]


class PaymentProviderSelection(Schema):
    processor: Literal[
        PaymentProcessor.asaas,
        PaymentProcessor.abacatepay,
        PaymentProcessor.mercadopago,
    ]
    action: Literal["default", "disconnect"] = Field(
        json_schema_extra=destructive_when_equals("disconnect")
    )


class AsaasConnectionTest(Schema):
    api_key: SecretStr | None = None

    @model_validator(mode="wrap")
    @classmethod
    def validate_credentials(
        cls, data: object, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        # FastAPI's default 422 includes the original input, including secrets.
        try:
            return handler(data)
        except ValidationError:
            raise BadRequest("Invalid payment provider settings.") from None


class PaymentProviderUpdate(AsaasConnectionTest):
    processor: PaymentProcessor | None
    webhook_secret: SecretStr | None = None


class AsaasWebhookAccount(Schema):
    id: UUID


class AsaasWebhookPayment(Schema):
    id: str = Field(pattern=r"^pay_[A-Za-z0-9_]+$", max_length=255)
    externalReference: str | None = None


class AsaasNotification(Schema):
    dateCreated: datetime | None = None
    id: str = Field(min_length=1, max_length=255)
    event: str = Field(min_length=1, max_length=100)
    account: AsaasWebhookAccount
    payment: AsaasWebhookPayment | None = None
