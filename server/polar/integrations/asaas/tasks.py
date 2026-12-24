from typing import Annotated
from uuid import UUID

from polar.external_event.service import ExternalEventAlreadyHandled
from polar.external_event.service import external_event as external_event_service
from polar.models.external_event import ExternalEventSource
from polar.observability.task_logging import LoggableField
from polar.worker import SQLAlchemyMiddleware, TaskPriority, actor

from .reconciliation import reconcile_card


@actor(actor_name="asaas.webhook.payment", priority=TaskPriority.MEDIUM)
async def payment_webhook(event_id: Annotated[UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    try:
        async with external_event_service.handle(
            session, ExternalEventSource.asaas, event_id
        ) as event:
            await reconcile_card(
                session,
                UUID(event.data["checkout_id"]),
                connection_id=UUID(event.data["connection_id"]),
                payment_id=event.data["payment_id"],
                event_type=event.data.get("event"),
            )
    except ExternalEventAlreadyHandled:
        return
