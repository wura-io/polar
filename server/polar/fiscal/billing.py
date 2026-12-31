from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from polar.kit.utils import utc_now
from polar.models import FiscalSettings, Order
from polar.models.order import OrderBillingReasonInternal as Reason
from polar.models.order import OrderStatus
from polar.postgres import AsyncReadSession, AsyncSession
from polar.worker import enqueue_job

from .repository import FiscalRepository, SettingsRepository

BRAZIL = ZoneInfo("America/Sao_Paulo")
CYCLES = {Reason.subscription_cycle, Reason.subscription_cycle_after_trial}


def covers(
    settings: FiscalSettings | None, product_id: UUID | None, at: datetime
) -> bool:
    if not settings or not settings.enabled_at or at < settings.enabled_at:
        return False
    config = settings.configuration
    return (
        str(product_id) in config["products"]
        and at.astimezone(BRAZIL).date().isoformat() >= config["starts_on"]
    )


async def required(
    session: AsyncReadSession,
    organization_id: UUID,
    product_id: UUID | None,
    currency: str,
) -> bool:
    if currency != "brl":
        return False
    return covers(
        await SettingsRepository.from_session(session).get(organization_id),
        product_id,
        utc_now(),
    )


async def capture(session: AsyncSession, order: Order) -> None:
    if (
        order.currency != "brl"
        or not order.product_id
        or order.status not in (OrderStatus.paid, OrderStatus.pending)
        or order.billing_reason == Reason.subscription_meter_cycle
    ):
        return
    if not order.paid and order.billing_reason not in CYCLES | {
        Reason.subscription_update,
        Reason.subscription_cancel,
    }:
        return
    repository = SettingsRepository.from_session(session)
    settings = await repository.get(order.organization_id)
    if not settings or not covers(settings, order.product_id, order.created_at):
        return
    config = settings.configuration
    profile = config["products"][str(order.product_id)] or config["default_profile"]
    adjustment = order.billing_reason in {
        Reason.subscription_update,
        Reason.subscription_cancel,
    } or any(item.proration for item in order.items)
    if order.net_amount <= 0 and not adjustment:
        return
    now = utc_now()
    start = min(
        (i.start_timestamp for i in order.items if i.start_timestamp), default=None
    )
    end = max((i.end_timestamp for i in order.items if i.end_timestamp), default=None)
    due = order.created_at
    obligation = str(order.id)
    if (
        order.billing_reason in CYCLES
        and start
        and order.subscription_id
        and not adjustment
    ):
        due = start
        obligation = f"{order.subscription_id}:{start.astimezone(UTC).isoformat()}"
    if profile["service"] == "on_delivery" and not order.paid:
        return
    paid = now if order.paid else None
    effective = min(due, paid) if paid else due
    if profile["service"] == "on_delivery" or order.billing_reason == Reason.purchase:
        effective = now
    recipient = await repository.get_recipient(
        order.organization_id, order.checkout_id, order.subscription_id
    )
    review = "adjustment" if adjustment else None
    if not recipient and not adjustment:
        review = "missing_recipient"
    documents = FiscalRepository.from_session(session)
    document_id = await documents.reserve(
        organization_id=order.organization_id,
        order_id=order.id,
        subscription_id=order.subscription_id,
        customer_id=order.customer_id,
        obligation=obligation,
        amount=order.net_amount,
        competence=effective.astimezone(BRAZIL).date(),
        retry_at=max(now, effective),
        review=review,
        snapshot={
            "environment": config["environment"],
            "issuer": config["issuer"],
            "profile": profile,
            "series": config["series"],
            "recipient": recipient,
            "product_id": str(order.product_id),
            "subtotal": order.subtotal_amount,
            "discount": order.discount_amount,
            "period_start": start.isoformat() if start else None,
            "period_end": end.isoformat() if end else None,
            "due_at": due.isoformat(),
            "paid_at": paid.isoformat() if paid else None,
        },
    )
    if document_id:
        enqueue_job("fiscal.prepare", document_id)
    elif paid and order.billing_reason in CYCLES:
        await documents.record_payment(order.id, paid, paid.astimezone(BRAZIL).date())


def review_order(order: Order, reason: str) -> None:
    if order.currency == "brl":
        enqueue_job("fiscal.review", order.id, reason)
