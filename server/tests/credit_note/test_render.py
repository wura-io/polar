from io import BytesIO

import pytest
from pypdf import PdfReader

from polar.credit_note.generator import CreditNote as CreditNoteDocument
from polar.credit_note.render import (
    CreditNoteRenderError,
    CreditNoteRenderRequest,
    _generate_pdf,
    render_credit_note_pdf,
)
from polar.models import CreditNote, Refund
from polar.models.refund import RefundStatus


def _render_in_process(credit_note: CreditNote) -> bytes:
    payload = CreditNoteRenderRequest(
        credit_note=CreditNoteDocument.from_credit_note(credit_note)
    ).model_dump_json()
    return _generate_pdf(payload)


@pytest.mark.anyio
class TestRenderCreditNotePDF:
    @pytest.mark.parametrize("refund_status", [None, *RefundStatus])
    async def test_document_content(
        self, credit_note: CreditNote, refund_status: RefundStatus | None
    ) -> None:
        if refund_status is not None:
            credit_note.refunds = [
                Refund(
                    status=refund_status,
                    created_at=credit_note.created_at,
                    amount=10000,
                    currency="usd",
                )
            ]

        pdf = _render_in_process(credit_note)

        reader = PdfReader(BytesIO(pdf))
        text = reader.pages[0].extract_text()
        assert text.splitlines()[0] == "Credit Note"
        assert "Credit note number CN-0001" in text
        assert "Invoice number INV-0001" in text
        assert "Original Customer" in text
        assert "Subscription credit" in text
        assert "Total credit $100.00" in text
        assert reader.metadata is not None
        assert reader.metadata.title == "Credit Note CN-0001"
        if refund_status is not None:
            assert "Refund (October 21, 2026)" in text
            assert "$100.00" in text.split("Refund (October 21, 2026)", 1)[1]
            assert "succeeded" not in text
            assert "pending" not in text
            if refund_status in {RefundStatus.failed, RefundStatus.canceled}:
                assert f"({refund_status})" in text
            assert text.index("Refund") > text.index("Total credit")
        else:
            assert "Refund" not in text

    async def test_renders_through_subprocess(self, credit_note: CreditNote) -> None:
        pdf = await render_credit_note_pdf(
            CreditNoteDocument.from_credit_note(credit_note)
        )
        text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
        assert text.splitlines()[0] == "Credit Note"
        assert "Credit note number CN-0001" in text

    async def test_renderer_error(
        self, credit_note: CreditNote, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            CreditNoteRenderRequest, "model_dump_json", lambda self: "{}"
        )

        with pytest.raises(CreditNoteRenderError, match="Credit note renderer failed:"):
            await render_credit_note_pdf(
                CreditNoteDocument.from_credit_note(credit_note)
            )
