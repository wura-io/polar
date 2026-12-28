from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import joinedload

from polar.authz.types import AccessibleOrganizationID
from polar.enums import PayoutAccountType
from polar.kit.repository import (
    Options,
    RepositoryBase,
    RepositorySoftDeletionIDMixin,
    RepositorySoftDeletionMixin,
    RepositorySortingMixin,
    SortingClause,
)
from polar.models import Organization, Payout, PayoutAttempt, Transaction
from polar.models.payout import PayoutStatus
from polar.payout.sorting import PayoutSortProperty


class PayoutRepository(
    RepositorySoftDeletionIDMixin[Payout, UUID],
    RepositorySoftDeletionMixin[Payout],
    RepositorySortingMixin[Payout, PayoutSortProperty],
    RepositoryBase[Payout],
):
    model = Payout
    sorting_enum = PayoutSortProperty

    async def get_held_counts_by_accounts(
        self, account_ids: Sequence[UUID]
    ) -> dict[UUID, int]:
        """Count held payouts per account, for the Review-queue priority boost.

        Accounts with no held payout are absent from the result (caller defaults
        the count to 0).
        """
        if not account_ids:
            return {}
        statement = (
            self.get_base_statement()
            .with_only_columns(Payout.account_id, func.count(Payout.id))
            .where(
                Payout.account_id.in_(account_ids),
                Payout.status == PayoutStatus.held,
            )
            .group_by(Payout.account_id)
        )
        result = await self.session.execute(statement)
        return {account_id: count for account_id, count in result.all()}

    async def get_held_stats_by_account(self, account: UUID) -> tuple[int, int]:
        """Count and sum the amount of held payouts for a single account.
        Returns `(count, total_amount)` with the amount in USD cents.
        """
        statement = (
            self.get_base_statement()
            .with_only_columns(
                func.count(Payout.id),
                func.coalesce(func.sum(Payout.amount), 0),
            )
            .where(
                Payout.account_id == account,
                Payout.status == PayoutStatus.held,
            )
        )
        result = await self.session.execute(statement)
        count, total_amount = result.one()
        return count, total_amount

    async def count_by_payout_account(self, payout_account_id: UUID) -> int:
        statement = self.get_base_statement().where(
            Payout.payout_account_id == payout_account_id,
            Payout.status != PayoutStatus.canceled,
        )
        return await self.count(statement)

    async def get_by_account_and_invoice_number(
        self, account: UUID, invoice_number: str
    ) -> Payout | None:
        statement = self.get_base_statement().where(
            Payout.account_id == account,
            Payout.invoice_number == invoice_number,
        )
        return await self.get_one_or_none(statement)

    def get_eager_options(self) -> Options:
        return (
            joinedload(Payout.account),
            joinedload(Payout.payout_account),
            joinedload(Payout.transactions).selectinload(
                Transaction.incurred_transactions
            ),
            joinedload(Payout.transactions).joinedload(Transaction.account),
        )

    def get_statement_by_org_ids(
        self, org_ids: set[AccessibleOrganizationID]
    ) -> Select[Payout]:
        return self.get_base_statement().where(
            Payout.account_id.in_(
                select(Organization.account_id).where(Organization.id.in_(org_ids))
            )
        )

    def get_sorting_clause(self, property: PayoutSortProperty) -> SortingClause:
        match property:
            case PayoutSortProperty.created_at:
                return Payout.created_at
            case PayoutSortProperty.amount:
                return Payout.amount
            case PayoutSortProperty.fees_amount:
                return Payout.fees_amount
            case PayoutSortProperty.status:
                return Payout.status
            case PayoutSortProperty.payout_account_id:
                return Payout.payout_account_id


class PayoutAttemptRepository(RepositoryBase[PayoutAttempt]):
    model = PayoutAttempt

    async def get_by_processor_id(
        self,
        processor: PayoutAccountType,
        processor_id: str,
    ) -> PayoutAttempt | None:
        statement = self.get_base_statement().where(
            PayoutAttempt.processor == processor,
            PayoutAttempt.processor_id == processor_id,
        )
        return await self.get_one_or_none(statement)
