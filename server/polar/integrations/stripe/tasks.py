import functools
import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated, cast

import stripe as stripe_lib
import structlog
from dramatiq import Retry

from polar.checkout.service import NotConfirmedCheckout
from polar.dispute.service import dispute as dispute_service
from polar.enums import PaymentProcessor
from polar.external_event.service import external_event as external_event_service
from polar.integrations.stripe.service import stripe as stripe_service
from polar.logging import Logger
from polar.models.dispute import DisputeStatus
from polar.observability.task_logging import LoggableField
from polar.payment.service import UnhandledPaymentIntent
from polar.payment.service import payment as payment_service
from polar.payment_method.repository import PaymentMethodRepository
from polar.payment_method.service import payment_method as payment_method_service
from polar.refund.service import RefundPendingCreation
from polar.refund.service import refund as refund_service
from polar.shared_payment_token.service import (
    shared_payment_token as shared_payment_token_service,
)
from polar.subscription.service import subscription as subscription_service
from polar.worker import (
    SQLAlchemyMiddleware,
    TaskPriority,
    actor,
    can_retry,
    get_retries,
)

from . import payment

log: Logger = structlog.get_logger()


def stripe_api_connection_error_retry[**Params, ReturnValue](
    func: Callable[Params, Awaitable[ReturnValue]],
) -> Callable[Params, Awaitable[ReturnValue]]:
    @functools.wraps(func)
    async def wrapper(*args: Params.args, **kwargs: Params.kwargs) -> ReturnValue:
        try:
            return await func(*args, **kwargs)
        except stripe_lib.APIConnectionError as e:
            log.warning(
                "Retry after Stripe API connection error",
                e=str(e),
                job_try=get_retries(),
            )
            raise Retry() from e

    return wrapper


@actor(
    actor_name="stripe.webhook.payment_intent.succeeded",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def payment_intent_succeeded(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        payment_intent = cast(stripe_lib.PaymentIntent, event.stripe_data.data.object)

        # Handle retry payments - save credit card and update subscription payment method
        if payment_intent.metadata and getattr(
            payment_intent.metadata, "order_id", None
        ):
            try:
                order = await payment.resolve_order(session, payment_intent, None)
            except payment.OrderDoesNotExist as e:
                # Retry because we may not have been able to handle the order yet
                if can_retry():
                    raise Retry() from e
                # Raise the exception to be notified about it
                else:
                    raise
            if order is not None:
                payment_method = await payment_method_service.upsert_from_stripe_payment_intent_for_order(
                    session, payment_intent, order
                )

                if payment_method and order.subscription:
                    await subscription_service.update_payment_method_from_retry(
                        session, order.subscription, payment_method
                    )
            return


@actor(
    actor_name="stripe.webhook.payment_intent.payment_failed",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def payment_intent_payment_failed(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        payment_intent = cast(stripe_lib.PaymentIntent, event.stripe_data.data.object)
        try:
            await payment.handle_failure(session, payment_intent)

        except UnhandledPaymentIntent:
            pass
        except payment.OrderDoesNotExist as e:
            # Retry because we may not have been able to handle the order yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.setup_intent.succeeded",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def setup_intent_succeeded(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        setup_intent = cast(stripe_lib.SetupIntent, event.stripe_data.data.object)
        try:
            await payment.handle_success(session, setup_intent)
        except (NotConfirmedCheckout, payment.OrderDoesNotExist) as e:
            # The webhook can arrive before checkout confirmation or order creation.
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.setup_intent.setup_failed",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def setup_intent_setup_failed(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        setup_intent = cast(stripe_lib.SetupIntent, event.stripe_data.data.object)
        try:
            await payment.handle_failure(session, setup_intent)
        except payment.OrderDoesNotExist as e:
            # Retry because we may not have been able to handle the order yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.charge.pending",
    priority=TaskPriority.HIGH,
)
async def charge_pending(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        charge = cast(stripe_lib.Charge, event.stripe_data.data.object)
        checkout = await payment.resolve_checkout(session, charge)
        try:
            organization = await payment.resolve_organization(session, charge)
            order = await payment.resolve_order(session, charge, checkout)
        except payment.OrderDoesNotExist as e:
            # Retry because we may not have been able to handle the order yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise
        await payment_service.upsert_from_stripe_charge(
            session, charge, organization, checkout, order
        )


@actor(
    actor_name="stripe.webhook.charge.failed",
    priority=TaskPriority.HIGH,
)
async def charge_failed(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        charge = cast(stripe_lib.Charge, event.stripe_data.data.object)
        try:
            await payment.handle_failure(session, charge)
        except payment.OrderDoesNotExist as e:
            # Retry because we may not have been able to handle the order yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.charge.succeeded",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def charge_succeeded(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        charge = cast(stripe_lib.Charge, event.stripe_data.data.object)
        try:
            await payment.handle_success(session, charge)
        except (NotConfirmedCheckout, payment.OrderDoesNotExist) as e:
            # The webhook can arrive before checkout confirmation or order creation.
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.charge.updated",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def charge_updated(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id):
        # charge.succeeded owns fulfillment. An update is not another sale.
        return


@actor(
    actor_name="stripe.webhook.refund.created",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def refund_created(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        refund = cast(stripe_lib.Refund, event.stripe_data.data.object)
        log.info(
            "stripe.webhook.refund.created",
            refund_id=refund.id,
            charge_id=refund.charge,
            payment_intent=refund.payment_intent,
        )
        try:
            await refund_service.upsert_from_stripe(session, stripe_refund=refund)
        except RefundPendingCreation as e:
            log.warning(e.message, event_id=event.id)
            # Retry because we may not have been able to handle the refund yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.refund.updated",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def refund_updated(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        refund = cast(stripe_lib.Refund, event.stripe_data.data.object)
        log.info(
            "stripe.webhook.refund.updated",
            refund_id=refund.id,
            charge_id=refund.charge,
            payment_intent=refund.payment_intent,
        )
        try:
            await refund_service.upsert_from_stripe(session, stripe_refund=refund)
        except RefundPendingCreation as e:
            log.warning(e.message, event_id=event.id)
            # Retry because we may not have been able to handle the refund yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.refund.failed",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def refund_failed(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        refund = cast(stripe_lib.Refund, event.stripe_data.data.object)
        log.info(
            "stripe.webhook.refund.failed",
            refund_id=refund.id,
            charge_id=refund.charge,
            payment_intent=refund.payment_intent,
        )
        try:
            await refund_service.upsert_from_stripe(session, stripe_refund=refund)
        except RefundPendingCreation as e:
            log.warning(e.message, event_id=event.id)
            # Retry because we may not have been able to handle the refund yet
            if can_retry():
                raise Retry() from e
            # Raise the exception to be notified about it
            else:
                raise


@actor(
    actor_name="stripe.webhook.charge.dispute.created",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def charge_dispute_created(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        dispute = cast(stripe_lib.Dispute, event.stripe_data.data.object)
        # Discard a stale event already superseded by a newer status (e.g. RDR close).
        current = await stripe_service.get_dispute(dispute.id)
        if DisputeStatus.from_stripe(dispute.status) != DisputeStatus.from_stripe(
            current.status
        ):
            return
        await dispute_service.upsert_from_stripe(session, dispute)


@actor(
    actor_name="stripe.webhook.charge.dispute.updated",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def charge_dispute_updated(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        dispute = cast(stripe_lib.Dispute, event.stripe_data.data.object)
        # Discard a stale event already superseded by a newer status (e.g. RDR close).
        current = await stripe_service.get_dispute(dispute.id)
        if DisputeStatus.from_stripe(dispute.status) != DisputeStatus.from_stripe(
            current.status
        ):
            return
        await dispute_service.upsert_from_stripe(session, dispute)


@actor(
    actor_name="stripe.webhook.charge.dispute.closed",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def charge_dispute_closed(event_id: Annotated[uuid.UUID, LoggableField]) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        dispute = cast(stripe_lib.Dispute, event.stripe_data.data.object)
        await dispute_service.upsert_from_stripe(session, dispute)


@actor(
    actor_name="stripe.webhook.payment_method.detached",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def payment_method_detached(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        stripe_payment_method = cast(
            stripe_lib.PaymentMethod, event.stripe_data.data.object
        )
        repository = PaymentMethodRepository.from_session(session)
        payment_methods = await repository.get_all_by_processor_id(
            PaymentProcessor.stripe,
            stripe_payment_method.id,
            options=repository.get_eager_options(),
        )
        for payment_method in payment_methods:
            await payment_method_service.delete(session, payment_method, force=True)


@actor(
    actor_name="stripe.webhook.shared_payment.granted_token.deactivated",
    priority=TaskPriority.LOW,
)
async def shared_payment_granted_token_deactivated(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        await shared_payment_token_service.notify_deactivated(
            session, event.stripe_data.data.object.to_dict()
        )


@actor(
    actor_name="stripe.webhook.payment_method.automatically_updated",
    priority=TaskPriority.HIGH,
)
@stripe_api_connection_error_retry
async def payment_method_automatically_updated(
    event_id: Annotated[uuid.UUID, LoggableField],
) -> None:
    session = SQLAlchemyMiddleware.get()
    async with external_event_service.handle_stripe(session, event_id) as event:
        stripe_payment_method = cast(
            stripe_lib.PaymentMethod, event.stripe_data.data.object
        )
        repository = PaymentMethodRepository.from_session(session)
        payment_methods = await repository.get_all_by_processor_id(
            PaymentProcessor.stripe,
            stripe_payment_method.id,
            options=repository.get_eager_options(),
        )
        for payment_method in payment_methods:
            await payment_method_service.upsert_from_stripe(
                session, payment_method.customer, stripe_payment_method
            )
