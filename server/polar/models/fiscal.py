from datetime import date, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import TIMESTAMP, BigInteger, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from polar.kit.db.models import RecordModel
from polar.kit.encryption import EncryptedString, EncryptedStringType

A1_CONTEXT = {"table": "fiscal_settings", "column": "certificate"}


class FiscalStatus(StrEnum):
    pending = "pending"
    processing = "processing"
    reconciling = "reconciling"
    rejected = "rejected"
    authorized = "authorized"
    canceled = "canceled"
    replaced = "replaced"


class FiscalSettings(RecordModel):
    __tablename__ = "fiscal_settings"

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="restrict"), unique=True
    )
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONB)
    enabled_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    next_number: Mapped[int] = mapped_column(BigInteger)
    certificate: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType(A1_CONTEXT), deferred=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    audit: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)


class FiscalDocument(RecordModel):
    __tablename__ = "fiscal_documents"
    __table_args__ = (
        UniqueConstraint("organization_id", "obligation"),
        UniqueConstraint("organization_id", "dps_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="restrict")
    )
    order_id: Mapped[UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="restrict"), index=True
    )
    subscription_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("subscriptions.id", ondelete="restrict")
    )
    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="restrict")
    )
    obligation: Mapped[str]
    competence: Mapped[date]
    amount: Mapped[int] = mapped_column(BigInteger)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[FiscalStatus] = mapped_column(String, default=FiscalStatus.pending)
    history: Mapped[list[dict[str, str]]] = mapped_column(JSONB, default=list)
    review: Mapped[str | None]
    dps_id: Mapped[str | None]
    number: Mapped[str | None]
    access_key: Mapped[str | None]
    retry_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), index=True
    )
    replaces_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("fiscal_documents.id"), unique=True
    )

    @property
    def recipient_name(self) -> str | None:
        return (self.snapshot["recipient"] or {}).get("name")

    @property
    def environment(self) -> str:
        return str(self.snapshot["environment"])
