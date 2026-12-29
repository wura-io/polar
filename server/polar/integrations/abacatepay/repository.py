from uuid import UUID

from sqlalchemy.orm import joinedload

from polar.kit.repository import RepositoryBase, RepositorySoftDeletionMixin
from polar.kit.utils import utc_now
from polar.models import AbacatePayAttempt, AbacatePayConnection, Organization


class ConnectionRepository(
    RepositorySoftDeletionMixin[AbacatePayConnection],
    RepositoryBase[AbacatePayConnection],
):
    model = AbacatePayConnection

    async def webhook(self, connection_id: UUID) -> AbacatePayConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.id == connection_id,
                self.model.organization.has(
                    self.model.dev_mode != Organization.live_payments
                ),
            )
        )

    async def active(self, organization_id: UUID) -> AbacatePayConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.organization_id == organization_id,
                self.model.organization.has(
                    self.model.dev_mode != Organization.live_payments
                ),
                self.model.enabled,
            )
        )

    async def by_store(
        self, store_id: str, dev_mode: bool
    ) -> AbacatePayConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                self.model.store_id == store_id,
                self.model.dev_mode == dev_mode,
            )
        )

    async def pinned(
        self, organization_id: UUID, connection_id: UUID | None
    ) -> AbacatePayConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .where(
                self.model.id == connection_id,
                self.model.organization_id == organization_id,
                self.model.organization.has(
                    self.model.dev_mode != Organization.live_payments
                ),
            )
            .execution_options(populate_existing=True)
        )


class AttemptRepository(
    RepositorySoftDeletionMixin[AbacatePayAttempt], RepositoryBase[AbacatePayAttempt]
):
    model = AbacatePayAttempt

    async def get(self, reference: UUID) -> AbacatePayAttempt | None:
        return await self.get_one_or_none(
            self.get_base_statement()
            .where(
                self.model.id == reference,
            )
            .options(joinedload(self.model.payment))
            .execution_options(populate_existing=True)
        )

    async def claim(self, reference: UUID) -> bool:
        attempt = await self.get_one_or_none(
            self.get_base_statement()
            .where(
                self.model.id == reference,
                self.model.submitted_at.is_(None),
            )
            .with_for_update()
        )
        if attempt is None:
            return False
        attempt.submitted_at = utc_now()
        attempt.token = None
        return True
