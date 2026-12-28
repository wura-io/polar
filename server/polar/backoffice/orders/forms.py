from decimal import Decimal
from typing import Annotated

from pydantic import UUID4, Field

from polar.kit.schemas import EmptyStrToNone
from polar.models.refund import ManualRefundReason

from .. import forms


class RefundForm(forms.BaseForm):
    idempotency_key: Annotated[UUID4 | None, forms.SkipField()] = None
    comment: Annotated[EmptyStrToNone, Field(default=None, title="Internal comment")]
    revoke_benefits: Annotated[bool, Field(default=False, title="Revoke benefits")]

    reason: Annotated[ManualRefundReason, Field(title="Refund reason")]
    amount: Annotated[Decimal, Field(title="Amount", gt=0, decimal_places=2)]


class FullRefundForm(RefundForm):
    amount: Annotated[
        Decimal,
        Field(title="Full amount", gt=0, decimal_places=2),
        forms.InputField(readonly=True),
    ]
