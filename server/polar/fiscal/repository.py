from collections.abc import Sequence
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import undefer

from polar.auth.models import AuthSubject
from polar.enums import SubscriptionRecurringInterval
from polar.kit.repository import RepositoryBase
from polar.models import (
    Checkout,
    Customer,
    FiscalDocument,
    FiscalSettings,
    Member,
    Organization,
    Platform,
    Product,
    Subscription,
    User,
)
from polar.order.repository import OrderRepository

from .schemas import FiscalFilters


class SettingsRepository(RepositoryBase[FiscalSettings]):
    model = FiscalSettings

    async def forget_recipient(self, customer_id: UUID) -> None:
        for model in (Subscription, Checkout):
            await self.session.execute(
                update(model)
                .where(
                    model.customer_id == customer_id,
                    model.fiscal_recipient.is_not(None),
                )
                .values(fiscal_recipient=None)
            )

    async def get(
        self, organization_id: UUID, *, lock: bool = False, certificate: bool = False
    ) -> FiscalSettings | None:
        statement = self.get_base_statement().where(
            FiscalSettings.organization_id == organization_id
        )
        if lock:
            statement = statement.with_for_update()
        if certificate:
            statement = statement.options(undefer(FiscalSettings.certificate))
        return await self.get_one_or_none(statement)

    async def owns_products(self, organization_id: UUID, ids: set[UUID]) -> bool:
        products = await self.session.scalars(
            select(Product.id).where(
                Product.organization_id == organization_id,
                Product.id.in_(ids),
                ~Product.is_deleted,
                ~Product.is_recurring
                | (
                    Product.recurring_interval.in_(
                        (
                            SubscriptionRecurringInterval.month,
                            SubscriptionRecurringInterval.year,
                        )
                    )
                    & (Product.recurring_interval_count == 1)
                ),
            )
        )
        return set(products) == ids

    async def get_recipient(
        self,
        organization_id: UUID,
        checkout_id: UUID | None,
        subscription_id: UUID | None,
    ) -> dict[str, object] | None:
        if subscription_id:
            row = (
                await self.session.execute(
                    select(
                        Subscription.checkout_id, Subscription.fiscal_recipient
                    ).where(
                        Subscription.id == subscription_id,
                        Subscription.organization_id == organization_id,
                    )
                )
            ).one_or_none()
            if not row:
                return None
            if not checkout_id and row.fiscal_recipient:
                return row.fiscal_recipient
            checkout_id = checkout_id or row.checkout_id
        if not checkout_id:
            return None
        return await self.session.scalar(
            select(Checkout.fiscal_recipient).where(
                Checkout.id == checkout_id, Checkout.organization_id == organization_id
            )
        )

    async def subscription(
        self, subscription_id: UUID, customer_id: UUID
    ) -> Subscription | None:
        return await self.session.scalar(
            select(Subscription)
            .where(
                Subscription.id == subscription_id,
                Subscription.customer_id == customer_id,
                ~Subscription.is_deleted,
            )
            .with_for_update(of=Subscription)
        )


class FiscalRepository(RepositoryBase[FiscalDocument]):
    model = FiscalDocument

    async def record_payment(
        self, order_id: UUID, paid_at: datetime, competence: date
    ) -> None:
        # Only advance an unreserved obligation. A late payment never changes an issued DPS.
        await self.session.execute(
            update(FiscalDocument)
            .where(
                FiscalDocument.order_id == order_id,
                FiscalDocument.dps_id.is_(None),
                FiscalDocument.replaces_id.is_(None),
                FiscalDocument.snapshot["paid_at"].astext.is_(None),
                FiscalDocument.retry_at.is_not(None),
            )
            .values(
                snapshot=FiscalDocument.snapshot.concat(
                    {"paid_at": paid_at.isoformat()}
                ),
                competence=func.least(FiscalDocument.competence, competence),
                retry_at=func.least(FiscalDocument.retry_at, paid_at),
            )
        )

    async def reserve(self, **values: Any) -> UUID | None:
        return await self.session.scalar(
            insert(FiscalDocument)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["organization_id", "obligation"])
            .returning(FiscalDocument.id)
        )

    async def lock(
        self, document_id: UUID, organization_id: UUID | None = None
    ) -> FiscalDocument | None:
        statement = self.get_base_statement().where(FiscalDocument.id == document_id)
        if organization_id:
            statement = statement.where(
                FiscalDocument.organization_id == organization_id
            )
        return await self.get_one_or_none(
            statement.with_for_update().execution_options(populate_existing=True)
        )

    async def due(self, now: datetime) -> Sequence[UUID]:
        return (
            await self.session.scalars(
                select(FiscalDocument.id)
                .where(FiscalDocument.retry_at <= now)
                .order_by(FiscalDocument.retry_at)
                .limit(250)
            )
        ).all()

    def readable(
        self,
        subject: AuthSubject[User | Organization | Platform | Customer | Member],
        filters: FiscalFilters,
    ) -> Select[FiscalDocument]:
        orders = OrderRepository.from_session(self.session).get_readable_statement(
            subject
        )
        statement = self.get_base_statement().where(
            FiscalDocument.order_id.in_(
                orders.with_only_columns(OrderRepository.model.id)
            )
        )
        for key, value in filters.model_dump(exclude_none=True).items():
            if key == "organization_id":
                value = subject.operational_id(value)
            statement = statement.where(getattr(FiscalDocument, key) == value)
        return statement.order_by(FiscalDocument.created_at.desc(), FiscalDocument.id)

    async def get_readable(
        self,
        subject: AuthSubject[User | Organization | Platform | Customer | Member],
        document_id: UUID,
    ) -> FiscalDocument | None:
        return await self.get_one_or_none(
            self.readable(subject, FiscalFilters()).where(
                FiscalDocument.id == document_id
            )
        )

    async def affected(
        self, resource_id: UUID, subscription: bool
    ) -> Sequence[FiscalDocument]:
        column = (
            FiscalDocument.subscription_id if subscription else FiscalDocument.order_id
        )
        statement = (
            self.get_base_statement()
            .where(column == resource_id)
            .order_by(FiscalDocument.created_at.desc())
        )
        if subscription:
            statement = statement.limit(1)
        return await self.get_all(statement.with_for_update())
