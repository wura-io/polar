import base64
import hmac
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import (
    AliasPath,
    AwareDatetime,
    BaseModel,
    Field,
    SecretStr,
    StrictBool,
    ValidationError,
)
from starlette.datastructures import Headers, QueryParams

from polar.exceptions import BadRequest, PolarError

from .schemas import Amount, ChargeID, Store

# Published integrity key, not the per-store secret that authenticates the sender.
PUBLIC_KEY = (
    b"t9dXRhHHo3yDEj5pVDYz0frf7q6bMKyMRmxxCPIPp3RCplBfXRxqlC6ZpiWmOqj4"
    b"L63qEaeUOtrCI8P0VMUgo6iIga2ri9ogaHFs0WIIywSMg0q7RmBfybe1E5XJcfC4"
    b"IW3alNqym0tXoAKkzvfEjZxV6bE0oG2zJrNNYmUCKZyV0KZ3JS8Votf9EAWWYdiD"
    b"kMkpbMdPggfh1EqHlVkMiTady6jOR3hyzGEHrIz2Ret0xHKMbiqkr9HS1JhNHDX9"
)


class Reference(BaseModel):
    polarAttemptId: UUID
    polarCustomerId: UUID


class Transparent(BaseModel):
    id: ChargeID
    updatedAt: AwareDatetime | None = None
    amount: Amount
    currency: Literal["BRL"] = "BRL"
    devMode: StrictBool
    metadata: Reference


class Webhook(BaseModel):
    id: str = Field(min_length=1, max_length=255)
    event: Literal[
        "transparent.completed",
        "transparent.refunded",
        "transparent.disputed",
        "transparent.lost",
    ]
    apiVersion: Literal[2]
    devMode: StrictBool
    method: Literal["CARD"] = Field(
        validation_alias=AliasPath("data", "payerInformation", "method")
    )
    transparent: Transparent = Field(validation_alias=AliasPath("data", "transparent"))


@dataclass(frozen=True)
class Notification:
    store: Store
    delivery: Webhook


def authenticate_webhook(
    body: bytes,
    *,
    headers: Headers,
    query: QueryParams,
    secret: SecretStr,
    store: Store,
) -> Notification:
    expected = secret.get_secret_value()
    header = headers.getlist("x-webhook-secret")
    param = query.getlist("webhookSecret")
    signatures = headers.getlist("x-webhook-signature")
    if (
        len(expected) < 32
        or not (header or param)
        or len(header) > 1
        or len(param) > 1
        or not all(
            hmac.compare_digest(s.encode(), expected.encode()) for s in header + param
        )
        or len(signatures) != 1
        or not hmac.compare_digest(
            signatures[0].encode(),
            base64.b64encode(hmac.digest(PUBLIC_KEY, body, "sha256")),
        )
    ):
        raise PolarError("Invalid AbacatePay webhook credentials.", 401)
    try:
        event = Webhook.model_validate_json(body)
    except ValidationError:
        raise BadRequest("Invalid AbacatePay card notification.") from None
    if event.devMode != store.dev_mode or event.transparent.devMode != store.dev_mode:
        raise BadRequest("AbacatePay webhook environment mismatch.")
    return Notification(store, event)
