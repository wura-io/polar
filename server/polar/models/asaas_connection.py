from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Boolean, ForeignKey, Index, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polar.kit.db.models.base import RecordModel
from polar.kit.encryption import EncryptedString, EncryptedStringType
from polar.kit.extensions.sqlalchemy.types import StringEnum

if TYPE_CHECKING:
    from .organization import Organization


class AsaasEnvironment(StrEnum):
    sandbox = "sandbox"
    production = "production"


API_KEY_CONTEXT = {"table": "asaas_connections", "column": "api_key"}
WEBHOOK_CONTEXT = {"table": "asaas_connections", "column": "webhook_secret"}


class AsaasConnection(RecordModel):
    __tablename__ = "asaas_connections"
    __table_args__ = (
        UniqueConstraint("environment", "account_id"),
        Index(
            "ix_asaas_connections_active",
            "organization_id",
            "environment",
            unique=True,
            postgresql_where=text("enabled AND deleted_at IS NULL"),
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("organizations.id", ondelete="restrict"), nullable=False
    )
    organization: Mapped["Organization"] = relationship(lazy="raise")
    environment: Mapped[AsaasEnvironment] = mapped_column(StringEnum(AsaasEnvironment))
    account_id: Mapped[UUID] = mapped_column(Uuid)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    api_key_encrypted: Mapped[EncryptedString] = mapped_column(
        EncryptedStringType(API_KEY_CONTEXT)
    )
    webhook_secret_encrypted: Mapped[EncryptedString] = mapped_column(
        EncryptedStringType(WEBHOOK_CONTEXT)
    )

    async def set_api_key(self, key: str) -> None:
        self.api_key_encrypted = await EncryptedString.encrypt(
            key, context={**API_KEY_CONTEXT, "id": str(self.id)}
        )

    async def get_api_key(self) -> str:
        return await self.api_key_encrypted.decrypt(id=str(self.id))

    async def set_webhook_secret(self, secret: str) -> None:
        self.webhook_secret_encrypted = await EncryptedString.encrypt(
            secret, context={**WEBHOOK_CONTEXT, "id": str(self.id)}
        )
