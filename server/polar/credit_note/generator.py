from typing import TYPE_CHECKING, ClassVar, Self

from polar.invoice.generator import (
    Invoice,
    InvoiceGenerator,
    InvoiceHeadingItem,
    InvoiceItem,
    InvoiceTotalsItem,
    format_date,
)
from polar.invoice.seller import seller_details
from polar.kit.utils import utc_now
from polar.models.refund import RefundStatus

if TYPE_CHECKING:
    from polar.models import CreditNote as CreditNoteModel


class CreditNote(Invoice):
    total_label: ClassVar[str] = "Total credit"

    invoice_number: str

    @property
    def heading_items(self) -> list[InvoiceHeadingItem]:
        return [
            InvoiceHeadingItem(label="Credit note number", value=self.number),
            InvoiceHeadingItem(label="Invoice number", value=self.invoice_number),
            InvoiceHeadingItem(label="Date of issue", value=self.date),
            *(self.extra_heading_items or []),
        ]

    @classmethod
    def from_credit_note(cls, credit_note: "CreditNoteModel") -> Self:
        assert credit_note.billing_name is not None
        assert credit_note.billing_address is not None
        assert credit_note.order.invoice_number is not None

        return cls(
            number=credit_note.number,
            invoice_number=credit_note.order.invoice_number,
            date=credit_note.created_at,
            seller_name=credit_note.order.organization.display_name,
            seller_additional_info=seller_details(credit_note.order.organization),
            customer_name=credit_note.billing_name,
            customer_address=credit_note.billing_address,
            customer_additional_info=None,
            customer_locale=credit_note.order.customer.locale,
            subtotal_amount=credit_note.amount,
            discount_amount=0,
            net_amount=credit_note.amount,
            currency=credit_note.currency,
            notes=None,
            items=[
                InvoiceItem(
                    description=item.description,
                    quantity=1,
                    unit_amount=item.amount,
                    amount=item.amount,
                )
                for item in credit_note.items
            ],
            extra_totals_items=[
                InvoiceTotalsItem(
                    label=f"Refund ({format_date(refund.created_at)})"
                    + (
                        f" ({refund.status})"
                        if refund.status in {RefundStatus.failed, RefundStatus.canceled}
                        else ""
                    ),
                    amount=refund.total_amount,
                    currency=refund.currency,
                )
                for refund in credit_note.refunds
            ],
        )


class CreditNoteGenerator(InvoiceGenerator):
    def set_metadata(self) -> None:
        self.set_title(f"Credit Note {self.data.number}")
        self.set_creator("Polar")
        self.set_author(self.data.seller_name)
        self.set_creation_date(utc_now())
