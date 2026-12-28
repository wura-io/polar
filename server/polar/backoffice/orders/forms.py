from decimal import Decimal
from typing import Annotated

from pydantic import Field

from polar.kit.schemas import EmptyStrToNone
from polar.models.refund import ManualRefundReason

from .. import forms


class FullRefundForm(forms.BaseForm):
    comment: Annotated[EmptyStrToNone, Field(default=None, title="Internal comment")]
    revoke_benefits: Annotated[bool, Field(default=False, title="Revoke benefits")]

    reason: Annotated[ManualRefundReason, Field(title="Refund reason")]
    amount: Annotated[
        Decimal,
        Field(title="Full amount", gt=0, decimal_places=2),
        forms.InputField(readonly=True),
    ]
