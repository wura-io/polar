from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from polar.kit.db.models import TimestampedModel
from polar.kit.encryption import EncryptedString, EncryptedStringType

if TYPE_CHECKING:
    from .asaas_connection import AsaasConnection
    from .payment_method import PaymentMethod


TOKEN_CONTEXT = {"table": "asaas_card_tokens", "column": "token"}


class AsaasCardToken(TimestampedModel):
    __tablename__ = "asaas_card_tokens"

    id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("payment_methods.id", ondelete="cascade"), primary_key=True
    )
    payment_method: Mapped["PaymentMethod"] = relationship(lazy="raise")
    connection_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("asaas_connections.id", ondelete="restrict")
    )
    connection: Mapped["AsaasConnection"] = relationship(lazy="raise")
    asaas_customer_id: Mapped[str] = mapped_column(String)
    token_encrypted: Mapped[EncryptedString] = mapped_column(
        EncryptedStringType(TOKEN_CONTEXT)
    )

    @property
    def _binding(self) -> str:
        method = self.payment_method
        return f"{method.id}:{method.customer_id}:{self.connection.id}:{self.asaas_customer_id}"

    async def set_token(self, token: SecretStr) -> None:
        self.token_encrypted = await EncryptedString.encrypt(
            token.get_secret_value(), context={**TOKEN_CONTEXT, "id": self._binding}
        )

    async def get_token(self) -> SecretStr:
        return SecretStr(await self.token_encrypted.decrypt(id=self._binding))
