import contextlib
import csv
import io
from collections.abc import AsyncIterator
from typing import cast

import pytest
from pytest_mock import MockerFixture

from polar.enums import PayoutAccountType
from polar.exceptions import PolarRequestValidationError
from polar.kit.address import Address, CountryAlpha2
from polar.kit.db.postgres import AsyncSessionMaker
from polar.models import Organization, Payout, User
from polar.models.payout import PayoutStatus
from polar.models.transaction import TransactionType
from polar.payout.repository import PayoutRepository
from polar.payout.schemas import PayoutGenerateInvoice
from polar.payout.service import (
    InvoiceAlreadyExists,
    MissingInvoiceBillingDetails,
    PayoutNotSucceeded,
)
from polar.payout.service import payout as payout_service
from polar.postgres import AsyncSession
from tests.fixtures.database import SaveFixture
from tests.fixtures.random_objects import (
    create_account,
    create_payout,
    create_payout_account,
)
from tests.transaction.conftest import create_transaction


async def _create_payout_with_transactions(
    save_fixture: SaveFixture,
    organization: Organization,
    user: User,
    account_currency: str,
    transferred_amount: int | None = None,
) -> Payout:
    account = await create_account(save_fixture, user)
    payout_account = await create_payout_account(
        save_fixture,
        organization,
        user,
        type=PayoutAccountType.stripe,
        currency=account_currency,
    )
    payout = await create_payout(
        save_fixture,
        account=account,
        payout_account=payout_account,
        account_currency=account_currency,
        account_amount=transferred_amount or 0,
    )
    payout_transaction = await create_transaction(
        save_fixture,
        account=account,
        type=TransactionType.payout,
        amount=-payout.amount,
        account_currency=account_currency,
        payout=payout,
    )
    if transferred_amount is not None:
        payout_transaction.transfer_id = "tr_historical"
        await save_fixture(payout_transaction)
    await create_transaction(
        save_fixture,
        account=account,
        type=TransactionType.balance,
        amount=payout.amount,
        account_currency=account_currency,
        payout_transaction=payout_transaction,
    )
    return payout


async def _get_csv_rows(session: AsyncSession, payout: Payout) -> list[dict[str, str]]:
    @contextlib.asynccontextmanager
    async def sessionmaker() -> AsyncIterator[AsyncSession]:
        yield session

    content = "".join(
        [
            chunk
            async for chunk in payout_service.get_csv(
                session, cast(AsyncSessionMaker, sessionmaker), payout
            )
        ]
    )
    return list(csv.DictReader(io.StringIO(content)))


@pytest.mark.anyio
class TestGetCSV:
    @pytest.mark.parametrize(
        ("account_currency", "stripe_amount", "expected_total"),
        [
            pytest.param("jpy", 1500, 1500.0, id="JPY"),
            pytest.param("krw", 13500, 13500.0, id="KRW"),
            pytest.param("eur", 925, 9.25, id="EUR"),
        ],
    )
    async def test_account_payout_total_after_transfer(
        self,
        account_currency: str,
        stripe_amount: int,
        expected_total: float,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user: User,
    ) -> None:
        payout = await _create_payout_with_transactions(
            save_fixture, organization, user, account_currency, stripe_amount
        )

        rows = await _get_csv_rows(session, payout)

        assert len(rows) == 1
        assert float(rows[0]["Account Payout Total"]) == expected_total

    async def test_account_columns_empty_before_transfer(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user: User,
    ) -> None:
        payout = await _create_payout_with_transactions(
            save_fixture, organization, user, "jpy"
        )

        rows = await _get_csv_rows(session, payout)

        assert len(rows) == 1
        assert rows[0]["Account Currency"] == ""
        assert rows[0]["Account Payout Total"] == ""

    async def test_manual_usd_payout_populates_account_columns(
        self,
        session: AsyncSession,
        save_fixture: SaveFixture,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(save_fixture, user)
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.manual
        )
        payout = await create_payout(
            save_fixture,
            account=account,
            payout_account=payout_account,
            account_amount=900,
            status=PayoutStatus.succeeded,
        )
        payout_transaction = await create_transaction(
            save_fixture,
            account=account,
            type=TransactionType.payout,
            amount=-payout.amount,
            account_currency="usd",
            payout=payout,
        )
        await create_transaction(
            save_fixture,
            account=account,
            type=TransactionType.balance,
            amount=payout.amount,
            account_currency="usd",
            payout_transaction=payout_transaction,
        )

        rows = await _get_csv_rows(session, payout)

        assert len(rows) == 1
        assert rows[0]["Account Currency"] == "usd"
        assert float(rows[0]["Account Payout Total"]) == 9.0


@pytest.mark.anyio
class TestTriggerInvoiceGeneration:
    async def test_invoice_already_exists(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(save_fixture, user)
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )
        payout = await create_payout(
            save_fixture, account=account, payout_account=payout_account
        )
        payout.invoice_path = "some/path/to/invoice.pdf"
        await save_fixture(payout)

        with pytest.raises(InvoiceAlreadyExists):
            await payout_service.trigger_invoice_generation(
                session, payout, PayoutGenerateInvoice()
            )

    async def test_payout_not_succeeded(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(save_fixture, user)
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )
        payout = await create_payout(
            save_fixture,
            account=account,
            payout_account=payout_account,
            status=PayoutStatus.pending,
            attempts=[],
        )

        with pytest.raises(PayoutNotSucceeded):
            await payout_service.trigger_invoice_generation(
                session, payout, PayoutGenerateInvoice()
            )

    async def test_missing_billing_details(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(save_fixture, user)
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )

        payout = await create_payout(
            save_fixture, account=account, payout_account=payout_account
        )
        await save_fixture(payout)

        with pytest.raises(MissingInvoiceBillingDetails):
            await payout_service.trigger_invoice_generation(
                session, payout, PayoutGenerateInvoice()
            )

    async def test_duplicate_invoice_number(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(
            save_fixture,
            user,
            billing_name="Test Billing Name",
            billing_address=Address(country=CountryAlpha2("US"), line1="123 Test St"),
        )
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )

        # Create first payout with a specific invoice number
        invoice_number = "INVOICE-123"
        payout1 = await create_payout(
            save_fixture,
            account=account,
            payout_account=payout_account,
            invoice_number=invoice_number,
        )
        await save_fixture(payout1)

        # Create second payout
        payout2 = await create_payout(
            save_fixture, account=account, payout_account=payout_account
        )
        await save_fixture(payout2)

        # Try to set the same invoice number on the second payout
        with pytest.raises(PolarRequestValidationError):
            await payout_service.trigger_invoice_generation(
                session, payout2, PayoutGenerateInvoice(invoice_number=invoice_number)
            )

    async def test_valid(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.payout.service.enqueue_job")

        account = await create_account(
            save_fixture,
            user,
            billing_name="Test Billing Name",
            billing_address=Address(country=CountryAlpha2("US"), line1="123 Test St"),
        )
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )

        payout = await create_payout(
            save_fixture, account=account, payout_account=payout_account
        )

        # Test with custom invoice number
        custom_invoice_number = "CUSTOM-INVOICE-123"
        updated_payout = await payout_service.trigger_invoice_generation(
            session, payout, PayoutGenerateInvoice(invoice_number=custom_invoice_number)
        )

        # Verify invoice number was updated
        assert updated_payout is not None
        assert updated_payout.invoice_number == custom_invoice_number

        # Verify job was enqueued
        enqueue_job_mock.assert_called_once_with("payout.invoice", payout_id=payout.id)

    async def test_valid_no_custom_invoice_number(
        self,
        mocker: MockerFixture,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        enqueue_job_mock = mocker.patch("polar.payout.service.enqueue_job")

        account = await create_account(
            save_fixture,
            user,
            billing_name="Test Billing Name",
            billing_address=Address(country=CountryAlpha2("US"), line1="123 Test St"),
        )
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )

        original_invoice_number = "POLAR-12345"
        payout = await create_payout(
            save_fixture,
            account=account,
            payout_account=payout_account,
            invoice_number=original_invoice_number,
        )

        # Test without providing a custom invoice number
        updated_payout = await payout_service.trigger_invoice_generation(
            session, payout, PayoutGenerateInvoice()
        )

        # Verify invoice number remains unchanged
        assert updated_payout is not None
        assert updated_payout.invoice_number == original_invoice_number

        # Verify job was enqueued
        enqueue_job_mock.assert_called_once_with("payout.invoice", payout_id=payout.id)


@pytest.mark.anyio
class TestCountByPayoutAccount:
    async def test_excludes_canceled(
        self,
        save_fixture: SaveFixture,
        session: AsyncSession,
        organization: Organization,
        user: User,
    ) -> None:
        account = await create_account(save_fixture, user)
        payout_account = await create_payout_account(
            save_fixture, organization, user, type=PayoutAccountType.stripe
        )

        for status in (
            PayoutStatus.held,
            PayoutStatus.pending,
            PayoutStatus.in_transit,
            PayoutStatus.succeeded,
            PayoutStatus.canceled,
        ):
            await create_payout(
                save_fixture,
                account=account,
                payout_account=payout_account,
                status=status,
                attempts=[],
            )

        repository = PayoutRepository.from_session(session)
        count = await repository.count_by_payout_account(payout_account.id)

        assert count == 4
