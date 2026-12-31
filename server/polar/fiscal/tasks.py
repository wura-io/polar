from datetime import timedelta
from html import escape
from typing import Literal
from uuid import UUID

from polar.customer.repository import CustomerRepository
from polar.customer.service import customer as customer_service
from polar.kit.utils import utc_now
from polar.models import FiscalSettings, Organization
from polar.models.fiscal import FiscalStatus
from polar.models.user_organization import OrganizationRole
from polar.models.webhook_endpoint import WebhookEventType as Event
from polar.organization.repository import OrganizationRepository
from polar.user_organization.service import user_organization as membership_service
from polar.webhook.service import webhook as webhook_service
from polar.worker import (
    CronTrigger,
    SQLAlchemyMiddleware,
    TaskPriority,
    actor,
    enqueue_job,
)

from .repository import FiscalRepository, SettingsRepository
from .schemas import FiscalEvent
from .service import fiscal as fiscal_service
from .service import record


@actor(actor_name="fiscal.prepare", priority=TaskPriority.LOW)
async def prepare(document_id: UUID) -> None:
    await fiscal_service.prepare(SQLAlchemyMiddleware.get(), document_id)


@actor(actor_name="fiscal.submit", priority=TaskPriority.LOW)
async def submit(document_id: UUID) -> None:
    await fiscal_service.submit(SQLAlchemyMiddleware.get(), document_id)


@actor(
    actor_name="fiscal.reconcile",
    priority=TaskPriority.LOW,
    cron_trigger=CronTrigger.from_crontab("* * * * *"),
)
async def reconcile() -> None:
    repo = FiscalRepository.from_session(SQLAlchemyMiddleware.get())
    for document_id in await repo.due(utc_now()):
        enqueue_job("fiscal.prepare", document_id)


@actor(actor_name="fiscal.review", priority=TaskPriority.LOW)
async def review(resource_id: UUID, reason: str, subscription: bool = False) -> None:
    repo = FiscalRepository.from_session(SQLAlchemyMiddleware.get())
    for doc in await repo.affected(resource_id, subscription):
        if (
            doc.status not in (FiscalStatus.canceled, FiscalStatus.replaced)
            and doc.review != reason
        ):
            if not doc.review:
                doc.review = reason
            record(doc, reason)
            enqueue_job("fiscal.event", doc.id, "updated", doc.status)


def notify(org: Organization, email: str, title: str, body: str, key: str) -> None:
    enqueue_job(
        "email.send",
        to_email_addr=email,
        subject=title,
        html_content=body,
        email_headers=None,
        deduplication_key=f"nfse:{key}:{email}",
        **org.email_from_reply,
    )


@actor(actor_name="fiscal.event", priority=TaskPriority.LOW)
async def event(document_id: UUID, name: str, status: FiscalStatus) -> None:
    session = SQLAlchemyMiddleware.get()
    doc = await FiscalRepository.from_session(session).lock(document_id)
    if not doc:
        return
    org = await OrganizationRepository.from_session(session).get_operational_by_id(
        doc.organization_id
    )
    if not org:
        return
    data = FiscalEvent(id=doc.id, order_id=doc.order_id, status=status)
    events: dict[
        str,
        Literal[
            Event.fiscal_created,
            Event.fiscal_updated,
            Event.fiscal_authorized,
            Event.fiscal_rejected,
            Event.fiscal_canceled,
            Event.fiscal_replaced,
        ],
    ] = {
        "created": Event.fiscal_created,
        "updated": Event.fiscal_updated,
        "authorized": Event.fiscal_authorized,
        "rejected": Event.fiscal_rejected,
        "canceled": Event.fiscal_canceled,
        "replaced": Event.fiscal_replaced,
    }
    await webhook_service.send(session, org, events[name], data)
    if name not in ("created", "updated"):
        await webhook_service.send(session, org, Event.fiscal_updated, data)
    if name == "rejected" or (doc.review and name in ("created", "updated")):
        for member in await membership_service.list_by_org(session, org.public_id):
            if member.role in (OrganizationRole.owner, OrganizationRole.admin):
                notify(
                    org,
                    member.user.email,
                    "NFS-e pendente",
                    "<p>Verifique a nota em Vendas / Notas fiscais.</p>",
                    f"{doc.id}:{name}",
                )
    if name == "authorized":
        customer = await CustomerRepository.from_session(session).get_by_id(
            doc.customer_id
        )
        if customer and customer.organization_id == org.id:
            for email in await customer_service.get_email_recipients(session, customer):
                title = (
                    "NFS-e autorizada"
                    if doc.environment == "production"
                    else "NFS-e de teste - SEM VALOR FISCAL"
                )
                notify(
                    org,
                    email,
                    title,
                    f'<p>{title}</p><a href="{escape(org.hosted_portal_url)}">Consultar XML e DANFSe no portal</a>',
                    str(doc.id),
                )


@actor(
    actor_name="fiscal.expiry",
    priority=TaskPriority.LOW,
    cron_trigger=CronTrigger.from_crontab("0 12 * * *"),
)
async def expiry() -> None:
    repo = SettingsRepository.from_session(SQLAlchemyMiddleware.get())
    now = utc_now()
    async for row in repo.stream(
        repo.get_base_statement().where(
            FiscalSettings.expires_at.between(now, now + timedelta(days=31))
        )
    ):
        if row.expires_at:
            days = (row.expires_at.date() - now.date()).days
            if days in (30, 15, 7, 1):
                enqueue_job("fiscal.alert", row.organization_id, days)


@actor(actor_name="fiscal.alert", priority=TaskPriority.LOW)
async def alert(organization_id: UUID, days: int) -> None:
    session = SQLAlchemyMiddleware.get()
    org = await OrganizationRepository.from_session(session).get_operational_by_id(
        organization_id
    )
    if not org:
        return
    title = (
        f"Certificado A1 vence em {days} dia(s)"
        if days
        else "Certificado A1 indisponivel"
    )
    for member in await membership_service.list_by_org(session, org.public_id):
        if member.role in (OrganizationRole.owner, OrganizationRole.admin):
            notify(
                org,
                member.user.email,
                title,
                f"<p>{title}. Verifique Configuracoes / Fiscal.</p>",
                f"{org.id}:{utc_now().date()}:{days}",
            )
