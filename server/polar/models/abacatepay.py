from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import TIMESTAMP, ForeignKey, Index, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polar.kit.db.models import RecordModel, TimestampedModel
from polar.kit.encryption import EncryptedString, EncryptedStringType

if TYPE_CHECKING:
    from .organization import Organization
    from .payment import Payment


class AbacatePayConnection(RecordModel):
    __tablename__ = "abacatepay_connections"
    __table_args__ = (
        UniqueConstraint("dev_mode", "store_id"),
        Index(
            "ix_abacatepay_connections_active",
            "organization_id",
            "dev_mode",
            unique=True,
            postgresql_where=text("enabled AND deleted_at IS NULL"),
        ),
    )
    organization_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="restrict")
    )
    organization: Mapped["Organization"] = relationship(lazy="raise")
    dev_mode: Mapped[bool]
    store_id: Mapped[str]
    enabled: Mapped[bool]
    off_session: Mapped[bool]
    public_key: Mapped[str]
    api_key: Mapped[EncryptedString] = mapped_column(
        EncryptedStringType({"table": __tablename__, "column": "api_key"})
    )
    webhook_secret: Mapped[EncryptedString] = mapped_column(
        EncryptedStringType({"table": __tablename__, "column": "webhook_secret"})
    )

    async def encrypt(self, column: str, value: str) -> EncryptedString:
        return await EncryptedString.encrypt(
            value,
            context={"table": self.__tablename__, "column": column, "id": str(self.id)},
        )


class AbacatePayAttempt(TimestampedModel):
    __tablename__ = "abacatepay_attempts"
    id: Mapped[UUID] = mapped_column(
        ForeignKey("payments.id", ondelete="restrict"), primary_key=True
    )
    payment: Mapped["Payment"] = relationship(lazy="raise")
    customer_id: Mapped[UUID] = mapped_column(
        ForeignKey("customers.id", ondelete="restrict")
    )
    connection_id: Mapped[UUID] = mapped_column(
        ForeignKey("abacatepay_connections.id", ondelete="restrict")
    )
    connection: Mapped[AbacatePayConnection] = relationship(lazy="raise")
    saved_method_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payment_methods.id", ondelete="restrict")
    )
    consented_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    submitted_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))
    payer: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType({"table": __tablename__, "column": "payer"})
    )
    token: Mapped[EncryptedString | None] = mapped_column(
        EncryptedStringType({"table": __tablename__, "column": "token"})
    )

    @property
    def binding(self) -> str:
        return f"{self.id}:{self.connection_id}:{self.customer_id}"

    async def encrypt(self, column: str, value: str) -> EncryptedString:
        return await EncryptedString.encrypt(
            value,
            context={"table": self.__tablename__, "column": column, "id": self.binding},
        )
