from contextlib import aclosing
from uuid import UUID, uuid4

from pydantic import SecretStr, ValidationError
from sqlalchemy.exc import IntegrityError

from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, NotPermitted, PolarError, ResourceNotFound
from polar.integrations.asaas.repository import AsaasConnectionRepository
from polar.integrations.mercadopago.repository import (
    ConnectionRepository as MercadoPagoConnectionRepository,
)
from polar.kit.utils import utc_now
from polar.models import (
    AbacatePayAttempt,
    AbacatePayConnection,
    Checkout,
    Order,
    Organization,
    Payment,
    Subscription,
)
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.order import OrderBillingReasonInternal, OrderStatus
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.subscription import SubscriptionStatus
from polar.organization.repository import OrganizationRepository
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncReadSession, AsyncSession
from polar.worker import enqueue_job

from .client import AbacatePayClient
from .repository import AttemptRepository, ConnectionRepository
from .schemas import AbacatePayCard, AbacatePayCredentials, AbacatePaySettings, Customer


class ConnectionConflict(PolarError):
    def __init__(self) -> None:
        super().__init__(
            "Use a separate store per organization and disable the current BRL connection before switching accounts.",
            409,
        )


class AbacatePayService:
    def describe(
        self, connection_id: UUID | None, store_id: str, off_session: bool
    ) -> AbacatePaySettings:
        return AbacatePaySettings(
            account_suffix=store_id[-6:],
            off_session=off_session,
            webhook_url=settings.generate_external_url(
                f"/v1/integrations/abacatepay/webhook/{connection_id}"
            )
            if connection_id
            else None,
        )

    async def configure(
        self,
        session: AsyncSession,
        organization: Organization,
        data: AbacatePayCredentials | None,
        *,
        save: bool,
    ) -> AbacatePaySettings:
        dev_mode = not settings.is_production()
        repo = ConnectionRepository.from_session(session)
        if data is None:
            stored = await repo.active(organization.id)
            if stored is None or save:
                raise BadRequest("Enter the AbacatePay credentials.")
            key = SecretStr(await stored.api_key.decrypt(id=str(stored.id)))
            off_session = stored.off_session
        else:
            key = data.api_key
            off_session = data.off_session
        async with aclosing(AbacatePayClient(key, dev_mode=dev_mode)) as client:
            store = await client.verify_credentials()
        if save:
            locked = await OrganizationRepository.from_session(session).get_by_id(
                organization.id, for_update=True
            )
            if locked is None:
                raise ResourceNotFound()
            if await MercadoPagoConnectionRepository.from_session(session).active(
                organization.id
            ) or await AsaasConnectionRepository.from_session(session).get_active(
                organization.id,
                AsaasEnvironment.sandbox if dev_mode else AsaasEnvironment.production,
            ):
                raise ConnectionConflict()
        active = await repo.active(organization.id)
        existing = await repo.by_store(store.id)
        if (active and active.store_id != store.id) or (
            existing and existing.organization_id != organization.id
        ):
            raise ConnectionConflict()
        if save and data is not None:
            connection = existing or AbacatePayConnection(
                id=AbacatePayConnection.generate_id(),
                organization=organization,
                dev_mode=store.dev_mode,
                store_id=store.id,
            )
            connection.api_key = await connection.encrypt(
                "api_key", key.get_secret_value()
            )
            connection.webhook_secret = await connection.encrypt(
                "webhook_secret", data.webhook_secret.get_secret_value()
            )
            connection.public_key = data.public_key
            connection.enabled = True
            connection.off_session = off_session
            try:
                await repo.create(connection, flush=True)
            except IntegrityError:
                raise ConnectionConflict() from None
            existing = connection
        return self.describe(existing.id if existing else None, store.id, off_session)

    async def checkout_metadata(
        self,
        session: AsyncReadSession,
        organization_id: UUID,
        connection_id: UUID | None,
    ) -> dict[str, str]:
        connection = await ConnectionRepository.from_session(session).pinned(
            organization_id, connection_id
        )
        if not connection or not connection.enabled:
            raise BadRequest("AbacatePay connection unavailable.")
        return {
            "publishable_key": connection.public_key,
            "environment": "sandbox" if connection.dev_mode else "production",
            "off_session": str(connection.off_session).lower(),
        }

    async def confirm(
        self, session: AsyncSession, checkout: Checkout, card: AbacatePayCard | None
    ) -> None:
        if (
            not checkout.is_payment_form_required
            and not checkout.should_save_payment_method
            and card is None
        ):
            return
        if (
            not checkout.supports_abacatepay_card
            or card is None
            or checkout.customer is None
            or checkout.customer.organization_id != checkout.organization_id
            or checkout.should_save_payment_method != card.auto_renew
        ):
            raise BadRequest("Check the AbacatePay payment amount and renewal consent.")
        connection = await ConnectionRepository.from_session(session).pinned(
            checkout.organization_id, checkout.abacatepay_connection_id
        )
        if (
            not connection
            or not connection.enabled
            or checkout.payment_processor_metadata.get("publishable_key")
            != connection.public_key
            or (card.auto_renew and not connection.off_session)
        ):
            raise BadRequest("This AbacatePay connection is unavailable.")
        try:
            payer = Customer(
                name=checkout.customer_name or "",
                email=checkout.customer.email or "",
                taxId=card.tax_id.get_secret_value(),
                cellphone=card.cellphone.get_secret_value(),
            )
        except ValidationError:
            raise BadRequest(
                "Check the cardholder name, email, CPF/CNPJ and phone number."
            ) from None
        reference = uuid4()
        payment = await PaymentRepository.from_session(session).create(
            Payment(
                id=reference,
                processor=PaymentProcessor.abacatepay,
                processor_id=f"abacatepay:checkout:{reference}",
                status=PaymentStatus.pending,
                trigger=PaymentTrigger.purchase,
                checkout=checkout,
                organization=checkout.organization,
                customer_email=checkout.customer_email,
                amount=checkout.total_amount,
                currency=checkout.currency,
                method="card",
            ),
            flush=True,
        )
        attempt = AbacatePayAttempt(
            id=payment.id,
            customer_id=checkout.customer.id,
            connection_id=connection.id,
            consented_at=utc_now() if card.auto_renew else None,
        )
        attempt.payer = await attempt.encrypt("payer", payer.model_dump_json())
        attempt.token = await attempt.encrypt("token", card.token.get_secret_value())
        await AttemptRepository.from_session(session).create(attempt, flush=True)
        checkout.payment_method_type = "card"
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "abacatepay_attempt": str(attempt.id),
            "intent_status": "processing",
        }
        enqueue_job("abacatepay.initial_payment", payment.id)

    async def saved_card(
        self,
        session: AsyncReadSession,
        subscription: Subscription,
        order: Order,
        trigger: PaymentTrigger,
    ) -> AbacatePayAttempt:
        deadline = subscription.past_due_deadline
        if (
            subscription.id != order.subscription_id
            or subscription.organization_id != order.organization_id
            or subscription.customer_id != order.customer_id
            or subscription.currency != "brl"
            or subscription.checkout_id is None
            or subscription.payment_method_id is None
            or subscription.ended_at is not None
            or subscription.cancel_at_period_end
            or not subscription.billable
            or (
                trigger == PaymentTrigger.subscription_cycle
                and subscription.status != SubscriptionStatus.active
            )
            or (deadline is not None and deadline <= utc_now())
            or not order.organization.can_renew_subscriptions
            or order.status != OrderStatus.pending
            or order.billing_reason != OrderBillingReasonInternal.subscription_cycle
            or not order.invoice_number
            or order.currency != "brl"
            or order.due_amount < 100
            or order.due_amount != order.total_amount
            or order.payment_processor_metadata.get("processor") != "abacatepay"
        ):
            raise NotPermitted("Subscription is not eligible for AbacatePay renewal.")
        method = await PaymentMethodRepository.from_session(session).get_by_id(
            subscription.payment_method_id
        )
        saved = await AttemptRepository.from_session(session).get(
            subscription.payment_method_id
        )
        if (
            method is None
            or method.processor != PaymentProcessor.abacatepay
            or method.type != "card"
            or method.customer_id != subscription.customer_id
            or method.processor_id != str(subscription.checkout_id)
            or saved is None
            or saved.saved_method_id != method.id
            or not saved.consented_at
            or not saved.token
            or not saved.payer
            or saved.customer_id != subscription.customer_id
            or not saved.payment.is_succeeded
            or saved.payment.processor != method.processor
            or saved.payment.checkout_id != subscription.checkout_id
            or saved.payment.organization_id != subscription.organization_id
        ):
            raise NotPermitted("AbacatePay subscription card unavailable.")
        return saved

    async def queue_renewal(
        self,
        session: AsyncSession,
        subscription: Subscription,
        order: Order,
        trigger: PaymentTrigger,
    ) -> Payment:
        saved = await self.saved_card(session, subscription, order, trigger)
        payments = PaymentRepository.from_session(session)
        if await payments.has_unresolved_or_paid_order(order.id):
            raise NotPermitted("Payment already in progress.")
        reference = uuid4()
        payment = await payments.create(
            Payment(
                id=reference,
                processor=PaymentProcessor.abacatepay,
                processor_id=f"abacatepay:renewal:{reference}",
                status=PaymentStatus.pending,
                trigger=trigger,
                order=order,
                organization=order.organization,
                amount=order.due_amount,
                currency=order.currency,
                method="card",
            ),
            flush=True,
        )
        await AttemptRepository.from_session(session).create(
            AbacatePayAttempt(
                id=reference,
                customer_id=saved.customer_id,
                connection_id=saved.connection_id,
                saved_method_id=saved.id,
                consented_at=saved.consented_at,
            ),
            flush=True,
        )
        order.payment_processor_metadata = {
            **order.payment_processor_metadata,
            "processor": "abacatepay",
            "intent_status": "processing",
        }
        enqueue_job("abacatepay.renewal", reference)
        return payment


abacatepay = AbacatePayService()
