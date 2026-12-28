import datetime
import uuid
from collections.abc import AsyncGenerator, Sequence
from typing import Any

import stripe as stripe_lib
from polar_currency import get_currency_decimal_factor

from polar.auth.models import AuthSubject, User
from polar.auth.permission import OrganizationPermission
from polar.authz.service import get_accessible_org_ids
from polar.config import settings
from polar.enums import PayoutAccountType
from polar.eventstream.service import publish as eventstream_publish
from polar.exceptions import PolarError, PolarRequestValidationError
from polar.integrations.stripe.service import stripe as stripe_service
from polar.invoice.service import invoice as invoice_service
from polar.kit.csv import IterableCSVWriter
from polar.kit.db.postgres import AsyncSessionMaker
from polar.kit.pagination import PaginationParams
from polar.kit.sorting import Sorting
from polar.models import Payout, PayoutAttempt
from polar.models.payout import PayoutStatus
from polar.models.payout_attempt import PayoutAttemptStatus
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from polar.transaction.repository import (
    PayoutTransactionRepository,
    TransactionRepository,
)
from polar.worker import enqueue_job

from .repository import PayoutAttemptRepository, PayoutRepository
from .schemas import PayoutGenerateInvoice, PayoutInvoice
from .sorting import PayoutSortProperty


class PayoutError(PolarError): ...


class PayoutAttemptDoesNotExist(PayoutError):
    def __init__(self, payout_id: str) -> None:
        self.payout_id = payout_id
        message = (
            f"Received payout {payout_id} from Stripe, "
            "but it's not associated to a Payout."
        )
        super().__init__(message, 404)


class InvoiceAlreadyExists(PayoutError):
    def __init__(self, payout: Payout) -> None:
        self.payout = payout
        message = f"An invoice already exists for payout {payout.id}."
        super().__init__(message, 409)


class PayoutNotSucceeded(PayoutError):
    def __init__(self, payout: Payout) -> None:
        self.payout = payout
        message = (
            f"Can't generate an invoice for payout {payout.id} because "
            "it has not succeeded yet."
        )
        super().__init__(message, 400)


class MissingInvoiceBillingDetails(PayoutError):
    def __init__(self, payout: Payout) -> None:
        self.payout = payout
        message = (
            "You must provide billing details for the account to generate an invoice."
        )
        super().__init__(message, 400)


class InvoiceDoesNotExist(PayoutError):
    def __init__(self, payout: Payout) -> None:
        self.payout = payout
        message = f"Invoice does not exist for payout {payout.id}."
        super().__init__(message, 404)


class NoSyncableAttempt(PayoutError):
    def __init__(self, payout: Payout) -> None:
        self.payout = payout
        message = (
            f"Payout {payout.id} has no attempt with a provider ID that can be synced."
        )
        super().__init__(message, 400)


class PayoutService:
    async def list(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        *,
        account_id: Sequence[uuid.UUID] | None = None,
        status: Sequence[PayoutStatus] | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[PayoutSortProperty]] = (
            (PayoutSortProperty.created_at, False),
        ),
    ) -> tuple[Sequence[Payout], int]:
        repository = PayoutRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.finance_read
        )
        statement = repository.get_statement_by_org_ids(org_ids).options(
            *repository.get_eager_options()
        )

        if account_id is not None:
            statement = statement.where(Payout.account_id.in_(account_id))

        if status is not None:
            statement = statement.where(Payout.status.in_(status))

        statement = repository.apply_sorting(statement, sorting)

        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def get(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[User],
        id: uuid.UUID,
        *,
        permission: OrganizationPermission = OrganizationPermission.finance_read,
    ) -> Payout | None:
        repository = PayoutRepository.from_session(session)
        org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=permission
        )
        statement = (
            repository.get_statement_by_org_ids(org_ids)
            .where(Payout.id == id)
            .options(*repository.get_eager_options())
        )
        return await repository.get_one_or_none(statement)

    async def update_from_stripe(
        self, session: AsyncSession, stripe_payout: stripe_lib.Payout
    ) -> PayoutAttempt:
        """Update payout attempt status from Stripe webhook."""
        attempt_repository = PayoutAttemptRepository.from_session(session)

        attempt = await attempt_repository.get_by_processor_id(
            PayoutAccountType.stripe, stripe_payout.id
        )
        if attempt is None:
            raise PayoutAttemptDoesNotExist(stripe_payout.id)

        status = PayoutAttemptStatus.from_stripe(stripe_payout.status)
        update_dict: dict[str, Any] = {"status": status}

        if status == PayoutAttemptStatus.failed and stripe_payout.failure_code:
            update_dict["failed_reason"] = stripe_payout.failure_code
            if stripe_payout.failure_message:
                update_dict["failed_reason"] += f": {stripe_payout.failure_message}"

        if (
            status == PayoutAttemptStatus.succeeded
            and stripe_payout.arrival_date is not None
        ):
            update_dict["paid_at"] = datetime.datetime.fromtimestamp(
                stripe_payout.arrival_date, datetime.UTC
            )

        return await attempt_repository.update(attempt, update_dict=update_dict)

    async def sync_with_provider(
        self, session: AsyncSession, payout: Payout
    ) -> PayoutAttempt:
        """Sync the latest payout attempt state with the payment provider.

        Retrieves the current state from the provider API and updates
        the payout attempt as if a webhook was received.
        """
        latest_attempt = next(
            (
                attempt
                for attempt in reversed(payout.attempts)
                if attempt.processor_id is not None
            ),
            None,
        )
        if latest_attempt is None:
            raise NoSyncableAttempt(payout)

        if latest_attempt.processor == PayoutAccountType.stripe:
            payout_account = payout.payout_account
            assert payout_account.stripe_id is not None
            assert latest_attempt.processor_id is not None
            stripe_payout = await stripe_service.get_payout(
                payout_id=latest_attempt.processor_id,
                stripe_account=payout_account.stripe_id,
            )
            return await self.update_from_stripe(session, stripe_payout)

        raise NoSyncableAttempt(payout)

    async def trigger_invoice_generation(
        self,
        session: AsyncSession,
        payout: Payout,
        payout_generate_invoice: PayoutGenerateInvoice,
    ) -> Payout:
        if payout.is_invoice_generated:
            raise InvoiceAlreadyExists(payout)

        if payout.status != PayoutStatus.succeeded:
            raise PayoutNotSucceeded(payout)

        account = payout.account
        if account.billing_name is None or account.billing_address is None:
            raise MissingInvoiceBillingDetails(payout)

        repository = PayoutRepository.from_session(session)
        if payout_generate_invoice.invoice_number is not None:
            existing_payout = await repository.get_by_account_and_invoice_number(
                account.id, payout_generate_invoice.invoice_number
            )
            if existing_payout is not None and existing_payout.id != payout.id:
                raise PolarRequestValidationError(
                    [
                        {
                            "type": "value_error",
                            "loc": ("body", "invoice_number"),
                            "msg": "An invoice with this number already exists.",
                            "input": payout_generate_invoice.invoice_number,
                        }
                    ]
                )
            payout = await repository.update(
                payout,
                update_dict={"invoice_number": payout_generate_invoice.invoice_number},
            )

        enqueue_job("payout.invoice", payout_id=payout.id)

        return payout

    async def generate_invoice(self, session: AsyncSession, payout: Payout) -> Payout:
        invoice_path = await invoice_service.create_payout_invoice(session, payout)
        repository = PayoutRepository.from_session(session)
        payout = await repository.update(
            payout, update_dict={"invoice_path": invoice_path}
        )

        organization_repository = OrganizationRepository.from_session(session)
        account_organizations = await organization_repository.get_all_by_account(
            payout.account_id
        )
        for organization in account_organizations:
            await eventstream_publish(
                "payout.invoice_generated",
                {"payout_id": payout.id},
                organization_id=organization.id,
            )

        return payout

    async def get_invoice(self, payout: Payout) -> PayoutInvoice:
        if not payout.is_invoice_generated:
            raise InvoiceDoesNotExist(payout)

        url, _ = await invoice_service.get_payout_invoice_url(payout)
        return PayoutInvoice(url=url)

    async def get_csv(
        self, session: AsyncSession, sessionmaker: AsyncSessionMaker, payout: Payout
    ) -> AsyncGenerator[str]:
        payout_transaction_repository = PayoutTransactionRepository.from_session(
            session
        )
        payout_transaction = await payout_transaction_repository.get_by_payout_id(
            payout.id
        )
        assert payout_transaction is not None

        account_currency = ""
        account_payout_total: float | str = ""
        if (
            payout.currency == payout.account_currency
            or payout_transaction.transfer_id is not None
        ):
            account_currency = payout.account_currency
            account_payout_total = abs(
                payout.account_amount
                / get_currency_decimal_factor(payout.account_currency)
            )

        transaction_repository = TransactionRepository.from_session(session)
        statement = transaction_repository.get_paid_transactions_statement(
            payout_transaction.id
        )

        csv_writer = IterableCSVWriter(dialect="excel")
        yield csv_writer.getrow(
            (
                "Date",
                "Payout ID",
                "Transaction ID",
                "Description",
                "Currency",
                "Amount",
                "Payout Total",
                "Account Currency",
                "Account Payout Total",
            )
        )

        # StreamingResponse is running its own async task to exhaust the iterator
        # Thus, rely on the main session generated by the FastAPI dependency leads to
        # garbage collection problems.
        # We create a new session to avoid this.
        async with sessionmaker() as sub_session:
            transactions = await sub_session.stream_scalars(
                statement,
                execution_options={"yield_per": settings.DATABASE_STREAM_YIELD_PER},
            )
            async for transaction in transactions:
                description = ""
                if transaction.platform_fee_type is not None:
                    if transaction.platform_fee_type == "platform":
                        description = "Polar fee"
                    else:
                        description = (
                            f"Payment processor fee ({transaction.platform_fee_type})"
                        )
                elif transaction.pledge is not None:
                    description = f"Pledge to {transaction.pledge.issue_reference}"
                elif transaction.order is not None:
                    description = transaction.order.description

                transaction_id = (
                    str(transaction.id)
                    if transaction.incurred_by_transaction_id is None
                    else str(transaction.incurred_by_transaction_id)
                )

                yield csv_writer.getrow(
                    (
                        transaction.created_at.isoformat(),
                        str(payout.id),
                        transaction_id,
                        description,
                        transaction.currency,
                        transaction.amount / 100,
                        abs(payout.amount / 100),
                        account_currency,
                        account_payout_total,
                    )
                )


payout = PayoutService()
