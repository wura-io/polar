import pytest

from polar.credit_note.generator import CreditNote as CreditNoteDocument
from polar.models import CreditNote, Refund
from polar.models.refund import RefundStatus


class TestFromCreditNote:
    def test_billing_snapshot_and_items(self, credit_note: CreditNote) -> None:
        document = CreditNoteDocument.from_credit_note(credit_note)

        assert document.customer_name == "Original Customer"
        assert document.customer_address == credit_note.billing_address
        assert document.customer_additional_info is None
        assert document.date == credit_note.created_at
        assert document.items[0].description == "Subscription credit"
        assert document.items[0].amount == 10000
        assert document.statement_descriptor is None
        assert [(item.label, item.value) for item in document.heading_items] == [
            ("Credit note number", "CN-0001"),
            ("Invoice number", "INV-0001"),
            ("Date of issue", credit_note.created_at),
        ]

    def test_totals_without_refunds(self, credit_note: CreditNote) -> None:
        document = CreditNoteDocument.from_credit_note(credit_note)

        totals = document.totals_items
        assert [(item.label, item.amount) for item in totals] == [
            ("Subtotal", 10000),
            ("Total credit", 10000),
        ]
        assert totals[-1].emphasized

    def test_linked_refunds_follow_total(self, credit_note: CreditNote) -> None:
        credit_note.refunds = [
            Refund(
                status=RefundStatus.succeeded,
                created_at=credit_note.created_at,
                amount=4000,
                currency="usd",
            ),
            Refund(
                status=RefundStatus.pending,
                created_at=credit_note.created_at,
                amount=6000,
                currency="usd",
            ),
        ]

        document = CreditNoteDocument.from_credit_note(credit_note)

        assert [(item.label, item.amount) for item in document.totals_items[-3:]] == [
            ("Total credit", 10000),
            ("Refund (October 21, 2026)", 4000),
            ("Refund (October 21, 2026)", 6000),
        ]

    @pytest.mark.parametrize(
        ("status", "label"),
        [
            (RefundStatus.succeeded, "Refund (October 21, 2026)"),
            (RefundStatus.pending, "Refund (October 21, 2026)"),
            (RefundStatus.failed, "Refund (October 21, 2026) (failed)"),
            (RefundStatus.canceled, "Refund (October 21, 2026) (canceled)"),
        ],
    )
    def test_refund_date_and_status(
        self, credit_note: CreditNote, status: RefundStatus, label: str
    ) -> None:
        credit_note.refunds = [
            Refund(
                created_at=credit_note.created_at,
                status=status,
                amount=10000,
                currency="usd",
            )
        ]

        document = CreditNoteDocument.from_credit_note(credit_note)

        assert document.totals_items[-1].label == label
