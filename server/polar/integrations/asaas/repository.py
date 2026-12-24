from uuid import UUID

from polar.kit.repository import RepositoryBase, RepositorySoftDeletionMixin
from polar.models import AsaasConnection
from polar.models.asaas_connection import AsaasEnvironment


class AsaasConnectionRepository(
    RepositorySoftDeletionMixin[AsaasConnection], RepositoryBase[AsaasConnection]
):
    model = AsaasConnection

    async def get_active(
        self, organization_id: UUID, environment: AsaasEnvironment
    ) -> AsaasConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                AsaasConnection.organization_id == organization_id,
                AsaasConnection.environment == environment,
                AsaasConnection.enabled,
            )
        )

    async def get_by_account(
        self, environment: AsaasEnvironment, account_id: UUID
    ) -> AsaasConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                AsaasConnection.environment == environment,
                AsaasConnection.account_id == account_id,
            )
        )

    async def get_for_checkout(
        self, organization_id: UUID, connection_id: UUID, environment: AsaasEnvironment
    ) -> AsaasConnection | None:
        return await self.get_one_or_none(
            self.get_base_statement().where(
                AsaasConnection.organization_id == organization_id,
                AsaasConnection.environment == environment,
                AsaasConnection.id == connection_id,
            )
        )
