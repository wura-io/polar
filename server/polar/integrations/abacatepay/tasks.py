from typing import Annotated
from uuid import UUID

from polar.enums import PaymentProcessor
from polar.external_event.service import ExternalEventAlreadyHandled
from polar.external_event.service import external_event as external_event_service
from polar.models.external_event import ExternalEventSource
from polar.models.refund import RefundStatus
from polar.observability.task_logging import LoggableField
from polar.refund.repository import RefundRepository
from polar.worker import SQLAlchemyMiddleware, TaskPriority, actor

from .reconciliation import process
from .webhooks import Transparent


@actor(
    actor_name="abacatepay.initial_payment",
    priority=TaskPriority.HIGH,
    time_limit=120_000,
)
async def initial_payment(payment_id: Annotated[UUID, LoggableField]) -> None:
    await process(SQLAlchemyMiddleware.get(), UUID(str(payment_id)))


@actor(
    actor_name="abacatepay.renewal", priority=TaskPriority.MEDIUM, time_limit=120_000
)
async def renewal(payment_id: Annotated[UUID, LoggableField]) -> None:
    await process(SQLAlchemyMiddleware.get(), UUID(str(payment_id)))


@actor(actor_name="abacatepay.refund", priority=TaskPriority.MEDIUM, time_limit=120_000)
async def process_refund(refund_id: Annotated[UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    refund = await RefundRepository.from_session(session).get_by_id(
        UUID(str(refund_id))
    )
    if (
        refund
        and refund.processor == PaymentProcessor.abacatepay
        and refund.status == RefundStatus.pending
    ):
        await process(session, refund.payment_id, refund_id=refund.id)


@actor(actor_name="abacatepay.webhook", priority=TaskPriority.MEDIUM)
async def webhook(event_id: Annotated[UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    try:
        async with external_event_service.handle(
            session, ExternalEventSource.abacatepay, event_id
        ) as event:
            charge = Transparent.model_validate(event.data["charge"])
            await process(
                session,
                charge.metadata.polarAttemptId,
                connection_id=UUID(event.data["connection_id"]),
                event=charge,
                event_type=event.data["event"],
            )
    except ExternalEventAlreadyHandled:
        return
