from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import TIMESTAMP, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polar.kit.db.models.base import RecordModel, TimestampedModel
from polar.kit.encryption import EncryptedString, EncryptedStringType

if TYPE_CHECKING:
    from .organization import Organization
    from .payment import Payment

ACCESS = {"table": "mercadopago_connections", "column": "access_token"}
WEBHOOK = {"table": "mercadopago_connections", "column": "webhook_secret"}
TOKEN = {"table": "mercadopago_charges", "column": "card_token"}
PROFILE = {"table": "mercadopago_charges", "column": "profile"}


class MercadoPagoConnection(RecordModel):
    __tablename__ = "mercadopago_connections"
    __table_args__ = (
        UniqueConstraint("live_mode", "seller_id"),
        Index(
            "ix_mercadopago_connections_active",
            "organization_id",
            "live_mode",
            unique=True,
            postgresql_where=text("enabled AND deleted_at IS NULL"),
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="restrict")
    )
    organization: Mapped["Organization"] = relationship(lazy="raise")
    live_mode: Mapped[bool]
    enabled: Mapped[bool]
    seller_id: Mapped[str]
    application_id: Mapped[str]
    public_key: Mapped[str]
    access_token: Mapped[EncryptedString] = mapped_column(EncryptedStringType(ACCESS))
    webhook_secret: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType(WEBHOOK)
    )


class MercadoPagoCharge(TimestampedModel):
    __tablename__ = "mercadopago_charges"
    __table_args__ = (UniqueConstraint("connection_id", "remote_order_id"),)

    id: Mapped[UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="restrict"), primary_key=True
    )
    payment: Mapped["Payment"] = relationship(lazy="raise")
    connection_id: Mapped[UUID] = mapped_column(
        ForeignKey("mercadopago_connections.id", ondelete="restrict")
    )
    connection: Mapped[MercadoPagoConnection] = relationship(lazy="raise")
    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="restrict")
    )
    remote_customer_id: Mapped[str | None]
    remote_order_id: Mapped[str | None]
    claimed_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    consented_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    card_token: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType(TOKEN)
    )
    profile: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType(PROFILE)
    )

    @property
    def binding(self) -> str:
        return f"{self.id}:{self.connection_id}:{self.customer_id}"
