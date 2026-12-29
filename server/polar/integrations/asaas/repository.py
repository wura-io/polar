from uuid import UUID

from sqlalchemy.orm import contains_eager

from polar.enums import PaymentProcessor
from polar.kit.repository import RepositoryBase, RepositorySoftDeletionMixin
from polar.models import (
    AsaasCardToken,
    AsaasConnection,
    Checkout,
    Customer,
    PaymentMethod,
)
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

    async def webhook_candidates(self, account_id: UUID) -> list[AsaasConnection]:
        return list(
            await self.get_all(
                self.get_base_statement().where(
                    AsaasConnection.account_id == account_id
                )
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


class AsaasCardTokenRepository(
    RepositorySoftDeletionMixin[AsaasCardToken], RepositoryBase[AsaasCardToken]
):
    model = AsaasCardToken

    async def get_for_checkout(
        self,
        checkout: Checkout,
        environment: AsaasEnvironment,
        *,
        reconcile: bool = False,
    ) -> AsaasCardToken | None:
        statement = (
            self.get_base_statement()
            .join(AsaasCardToken.connection)
            .join(AsaasCardToken.payment_method)
            .join(PaymentMethod.customer)
            .where(
                AsaasConnection.id == checkout.asaas_connection_id,
                AsaasConnection.organization_id == checkout.organization_id,
                AsaasConnection.environment == environment,
                ~AsaasConnection.is_deleted,
                AsaasCardToken.asaas_customer_id
                == checkout.payment_processor_metadata.get("asaas_customer_id"),
                Customer.id == checkout.customer_id,
                Customer.organization_id == checkout.organization_id,
                ~Customer.is_deleted,
                PaymentMethod.processor == PaymentProcessor.asaas,
                PaymentMethod.processor_id == str(checkout.id),
                PaymentMethod.type == "card",
                ~PaymentMethod.is_deleted,
            )
            .options(
                contains_eager(AsaasCardToken.connection),
                contains_eager(AsaasCardToken.payment_method),
            )
            .execution_options(populate_existing=True)
        )
        if not reconcile:
            statement = statement.where(AsaasConnection.enabled)
        return await self.get_one_or_none(statement)
