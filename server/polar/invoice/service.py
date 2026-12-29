import asyncio
import hashlib
import json
from datetime import datetime

from polar.config import settings
from polar.exceptions import PolarError
from polar.integrations.aws.s3 import S3Service
from polar.models import Order

from .generator import (
    Invoice,
)
from .render import render_invoice_pdf

INVOICE_TEMPLATE_VERSION = 4


class InvoiceError(PolarError): ...


class InvoiceService:
    def compute_order_checksum(self, order: Order) -> str:
        """Checksum over the mutable inputs to invoice generation, used to
        short-circuit regeneration when nothing affecting the rendered invoice
        has changed since the last generation.
        """
        billing_address = (
            order.billing_address.model_dump(mode="json")
            if order.billing_address
            else None
        )
        payload = json.dumps(
            [
                INVOICE_TEMPLATE_VERSION,
                order.billing_name,
                billing_address,
                order.customer.locale,
                order.organization.display_name,
                order.organization.email,
                order.statement_descriptor_suffix,
            ],
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    async def create_order_invoice(self, order: Order) -> str:
        invoice = Invoice.from_order(order)
        invoice_bytes = await render_invoice_pdf(invoice)

        s3 = S3Service(settings.S3_CUSTOMER_INVOICES_BUCKET_NAME)
        path = order.invoice_filename
        if order.organization.sandbox_of_id is not None:
            path = f"sandbox/{order.id}/{path}"
        return await asyncio.to_thread(
            s3.upload, bytes(invoice_bytes), path, "application/pdf"
        )

    async def get_order_invoice_url(self, order: Order) -> tuple[str, datetime]:
        invoice_path = order.invoice_path
        assert invoice_path is not None
        s3 = S3Service(settings.S3_CUSTOMER_INVOICES_BUCKET_NAME)
        return s3.generate_presigned_download_url(
            path=invoice_path,
            filename=order.invoice_filename,
            mime_type="application/pdf",
        )


invoice = InvoiceService()
