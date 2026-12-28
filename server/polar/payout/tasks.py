import uuid
from typing import Annotated

from polar.exceptions import PolarTaskError, ResourceUnavailable
from polar.observability.task_logging import LoggableField
from polar.worker import (
    SQLAlchemyMiddleware,
    TaskPriority,
    TaskQueue,
    actor,
)

from .repository import PayoutRepository
from .service import payout as payout_service


class PayoutTaskError(PolarTaskError): ...


class PayoutDoesNotExist(PayoutTaskError):
    def __init__(self, payout_id: uuid.UUID) -> None:
        self.payout_id = payout_id
        message = f"The payout with id {payout_id} does not exist."
        super().__init__(message)


async def reject_legacy_payout(*args: object, **kwargs: object) -> None:
    raise ResourceUnavailable("Payouts are no longer supported.")


# Keep old messages routable, but dead-letter them without retrying or moving funds.
for actor_name in (
    "payout.created",
    "payout.transfer",
    "payout.trigger_stripe_payouts",
    "payout.trigger_stripe_payout",
    "payout.release_held_payouts",
    "payout.cancel_account_payouts",
    "payout.cancel_held_payouts",
):
    actor(actor_name=actor_name, max_retries=0, throws=(ResourceUnavailable,))(
        reject_legacy_payout
    )


@actor(
    actor_name="payout.invoice",
    priority=TaskPriority.LOW,
    queue_name=TaskQueue.INVOICES_AND_RECEIPTS,
)
async def order_invoice(payout_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    repository = PayoutRepository(session)
    payout = await repository.get_by_id(
        payout_id, options=repository.get_eager_options()
    )
    if payout is None:
        raise PayoutDoesNotExist(payout_id)

    await payout_service.generate_invoice(session, payout)
