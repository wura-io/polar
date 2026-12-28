from typing import Annotated, Literal

from pydantic import Field

from polar.enums import PaymentProcessor
from polar.kit.schemas import SetSchemaReference

from . import schemas
from .schemas import (
    CheckoutLinkCreateProduct,
    CheckoutLinkCreateProductPrice,
)


class CheckoutLinkCreateProducts(schemas.CheckoutLinkCreateProducts):
    """Schema to create a new checkout link."""

    payment_processor: Literal[PaymentProcessor.stripe] = Field(
        description="Payment processor to use. Currently only Stripe is supported."
    )


CheckoutLinkCreate = Annotated[
    CheckoutLinkCreateProductPrice
    | CheckoutLinkCreateProduct
    | CheckoutLinkCreateProducts,
    SetSchemaReference("CheckoutLinkCreate"),
]
