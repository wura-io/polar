from base64 import b64encode
from collections.abc import Sequence
from hmac import compare_digest
from uuid import UUID

from pydantic import AliasPath, BaseModel, Field, SecretStr, ValidationError

from polar.exceptions import BadRequest, NotPermitted

from .schemas import Account, AccountID, ChargeID, OrderID


class Notification(BaseModel, frozen=True):
    account: Account
    id: str
    event: str
    resource_id: OrderID | ChargeID
    attempt_id: UUID | None


class _Delivery(BaseModel):
    id: str = Field(pattern=r"^hook_[a-zA-Z0-9]+$")
    account_id: AccountID = Field(validation_alias=AliasPath("account", "id"))
    event: str = Field(validation_alias="type", pattern=r"^(order|charge)\.[a-z_]+$")
    resource_id: OrderID | ChargeID = Field(validation_alias=AliasPath("data", "id"))
    code: str | None = Field(default=None, validation_alias=AliasPath("data", "code"))


def authenticate(
    body: bytes,
    authorization: Sequence[str],
    *,
    account: Account,
    password: SecretStr,
) -> Notification:
    secret = password.get_secret_value()
    expected = b"Basic " + b64encode(f"polar:{secret}".encode())
    if (
        not secret
        or len(authorization) != 1
        or not compare_digest(authorization[0].encode(), expected)
    ):
        raise NotPermitted("Invalid Pagar.me webhook credentials.")
    try:
        delivery = _Delivery.model_validate_json(body)
    except ValidationError:
        raise BadRequest("Invalid Pagar.me webhook.") from None
    if delivery.account_id != account.id:
        raise NotPermitted("Invalid Pagar.me webhook account.")
    if delivery.event.startswith("order.") != delivery.resource_id.startswith("or_"):
        raise BadRequest("Invalid Pagar.me webhook resource.")
    try:
        attempt_id = UUID(delivery.code) if delivery.code else None
    except ValueError:
        attempt_id = None
    return Notification(
        account=account,
        id=delivery.id,
        event=delivery.event,
        resource_id=delivery.resource_id,
        attempt_id=attempt_id,
    )
