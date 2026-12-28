import hmac
import re
from time import time
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    Field,
    SecretStr,
    StrictBool,
    TypeAdapter,
    ValidationError,
)
from starlette.datastructures import Headers, QueryParams

from polar.exceptions import PolarError

from .schemas import Account, MerchantID, OrderReference, ResourceID


class InvalidWebhook(PolarError):
    def __init__(self) -> None:
        super().__init__("Invalid Mercado Pago notification.", 401)


class OrderData(OrderReference):
    version: int


class OrderEvent(BaseModel):
    type: Literal["order"]
    action: str = Field(pattern=r"^order\.[a-z_]+$")
    application_id: MerchantID
    user_id: MerchantID
    live_mode: StrictBool
    data: OrderData


class ProfileEvent(BaseModel):
    type: Literal["payment_profile"]
    action: Literal["payment_profile.updated"]
    application_id: MerchantID
    collector_id: MerchantID
    live_mode: StrictBool
    id: ResourceID
    version: int


event_schema = TypeAdapter(
    Annotated[OrderEvent | ProfileEvent, Field(discriminator="type")]
)


def verify_webhook(
    account: Account,
    secret: SecretStr,
    headers: Headers,
    query: QueryParams,
    body: bytes,
) -> OrderEvent | ProfileEvent:
    match (
        headers.getlist("x-signature"),
        headers.getlist("x-request-id"),
        query.getlist("data.id"),
    ):
        case [signature], [request_id], [resource_id]:
            pass
        case _:
            raise InvalidWebhook()

    parts: dict[str, str] = {}
    for part in signature.split(","):
        name, sep, value = part.strip().partition("=")
        if not sep or name in parts:
            raise InvalidWebhook()
        parts[name] = value
    ts = parts.get("ts", "")
    digest = parts.get("v1", "")
    if (
        not secret.get_secret_value()
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", request_id)
        or not re.fullmatch(r"[a-zA-Z0-9_-]+", resource_id)
        or not re.fullmatch(r"[0-9]{10}([0-9]{3})?", ts)
        or not re.fullmatch(r"[a-f0-9]{64}", digest)
        or abs(time() - int(ts) / (1000 if len(ts) == 13 else 1)) > 300
    ):
        raise InvalidWebhook()
    manifest = f"id:{resource_id.lower()};request-id:{request_id};ts:{ts};"
    expected = hmac.digest(
        secret.get_secret_value().encode(), manifest.encode(), "sha256"
    )
    if not hmac.compare_digest(expected.hex(), digest):
        raise InvalidWebhook()

    # The signature covers the resource ID, not the reported payment state.
    try:
        event = event_schema.validate_json(body)
    except ValidationError:
        raise InvalidWebhook() from None
    if isinstance(event, OrderEvent):
        seller_id, event_id = event.user_id, event.data.id
    else:
        seller_id, event_id = event.collector_id, event.id
    if (
        event_id != resource_id
        or seller_id != account.seller_id
        or event.application_id != account.application_id
        or event.live_mode != account.live_mode
    ):
        raise InvalidWebhook()
    return event
