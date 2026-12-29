from typing import Literal, overload
from uuid import UUID, uuid4

from sqlalchemy.orm import joinedload

from polar.checkout.repository import CheckoutRepository
from polar.enums import PaymentProcessor
from polar.exceptions import BadRequest, NotPermitted
from polar.kit.utils import utc_now
from polar.models import (
    AsaasCardToken,
    Checkout,
    Order,
    Payment,
    PaymentMethod,
    Subscription,
)
from polar.models.asaas_connection import AsaasEnvironment
from polar.models.checkout import CheckoutStatus
from polar.models.order import OrderBillingReasonInternal
from polar.models.payment import PaymentStatus, PaymentTrigger
from polar.models.product_price import ProductPriceAmountType
from polar.payment.repository import PaymentRepository
from polar.payment_method.repository import PaymentMethodRepository
from polar.postgres import AsyncReadSession, AsyncSession
from polar.subscription.repository import SubscriptionRepository
from polar.worker import enqueue_job

from .capture import AsaasCapture, AsaasCardInput, seal_dispatch
from .card import AsaasAccountKey, AsaasCards, valid_buyer_ip
from .repository import AsaasCardTokenRepository, AsaasConnectionRepository
from .service import asaas_connection as asaas_connection_service


class SubscriptionCardService:
    async def queue_renewal(
        self,
        session: AsyncSession,
        order: Order,
        token: AsaasCardToken,
        trigger: Literal[
            PaymentTrigger.subscription_cycle, PaymentTrigger.retry_customer
        ],
    ) -> Payment:
        """The caller holds the order's payment lock until settlement."""
        order.payment_processor_metadata = {
            "processor": "asaas",
            "environment": token.connection.environment.value,
            "intent_status": "processing",
        }
        reference = uuid4()
        metadata = {"payment_method_id": str(token.id)}
        if order.billing_reason == OrderBillingReasonInternal.subscription_update:
            assert order.subscription is not None
            update = order.subscription.pending_update
            if (
                update is None
                or not update.proration_behavior.is_immediate()
                or update.product_id != order.product_id
            ):
                raise NotPermitted("No matching Asaas plan change.")
            metadata["subscription_update_id"] = str(update.id)
        attempt = await PaymentRepository.from_session(session).create(
            Payment(
                id=reference,
                processor=PaymentProcessor.asaas,
                processor_id=f"asaas:requested:{reference}",
                processor_metadata=metadata,
                status=PaymentStatus.pending,
                trigger=trigger,
                order=order,
                organization=order.organization,
                amount=order.due_amount,
                currency=order.currency,
                method="card",
                method_metadata=token.payment_method.method_metadata,
            ),
            flush=True,
        )
        enqueue_job("asaas.renewal", reference)
        return attempt

    async def replace(
        self,
        token: AsaasCardToken,
        *,
        organization_id: UUID,
        customer_id: UUID,
        test_card: Literal["visa", "mastercard"] | AsaasCardInput,
        buyer_ip: str,
    ) -> None:
        method = token.payment_method
        if (token.connection.environment == AsaasEnvironment.production) != isinstance(
            test_card, AsaasCardInput
        ):
            raise NotPermitted("Invalid replacement card environment.")
        if method.method_metadata["brand"] == test_card:
            return
        cards = AsaasCards(
            organization_id,
            AsaasAccountKey(
                token.connection.organization_id,
                await token.connection.get_api_key(),
                token.connection.environment,
            ),
        )
        expiry_year = utc_now().year + 2
        async with cards.client:
            if (
                await cards.customer(customer_id, create=False)
                != token.asaas_customer_id
            ):
                raise NotPermitted("Asaas customer mismatch.")
            card = (
                await cards.tokenize_live(token.asaas_customer_id, test_card, buyer_ip)
                if isinstance(test_card, AsaasCardInput)
                else await cards.tokenize(
                    customer_id=token.asaas_customer_id,
                    test_card=test_card,
                    ip_address=buyer_ip,
                    expiry_year=expiry_year,
                )
            )
        if card.creditCardToken == await token.get_token():
            raise NotPermitted("The replacement card could not be distinguished.")
        await token.set_token(card.creditCardToken)
        method.method_metadata = {
            "brand": card.creditCardBrand.lower(),
            "last4": card.creditCardNumber,
            "exp_month": int(test_card.expiry_month)
            if isinstance(test_card, AsaasCardInput)
            else 12,
            "exp_year": int(test_card.expiry_year)
            if isinstance(test_card, AsaasCardInput)
            else expiry_year,
        }

    @overload
    async def prepare(
        self,
        session: AsyncSession,
        checkout_id: UUID,
        test_card: Literal["visa", "visa_declined"],
    ) -> PaymentMethod: ...

    @overload
    async def prepare(
        self, session: AsyncSession, checkout_id: UUID, test_card: AsaasCapture
    ) -> PaymentMethod | None: ...

    async def prepare(
        self,
        session: AsyncSession,
        checkout_id: UUID,
        test_card: Literal["visa", "visa_declined"] | AsaasCapture,
    ) -> PaymentMethod | None:
        checkouts = CheckoutRepository.from_session(session)
        checkout = await checkouts.get_by_id(
            checkout_id, options=checkouts.get_eager_options(), for_update=True
        )
        if checkout is not None:
            # The caller may have loaded this checkout before waiting for its lock.
            await session.refresh(
                checkout, attribute_names=["status", "payment_processor_metadata"]
            )
        if (
            checkout is None
            or checkout.status != CheckoutStatus.open
            or checkout.is_expired
            or checkout.payment_processor != PaymentProcessor.asaas
            or checkout.asaas_connection_id is None
            or checkout.currency != "brl"
            or not (
                (
                    checkout.should_save_payment_method
                    and checkout.is_payment_setup_required
                )
                or (checkout.asaas_live and checkout.is_payment_required)
            )
            or checkout.product_price is None
            or checkout.product_price.amount_type != ProductPriceAmountType.fixed
            or checkout.payment_method_type not in (None, "card")
            or checkout.customer is None
            or checkout.customer.is_deleted
            or checkout.customer.organization_id != checkout.organization_id
        ):
            raise NotPermitted("Checkout is not eligible for Asaas card setup.")

        environment = await asaas_connection_service.environment_for(
            session, checkout.organization_id
        )
        connection = await AsaasConnectionRepository.from_session(
            session
        ).get_for_checkout(
            checkout.organization_id, checkout.asaas_connection_id, environment
        )
        if (
            (environment == AsaasEnvironment.production)
            != isinstance(test_card, AsaasCapture)
            or checkout.asaas_live != isinstance(test_card, AsaasCapture)
            or connection is None
            or not connection.enabled
        ):
            raise NotPermitted("Asaas connection unavailable.")

        methods = PaymentMethodRepository.from_session(session)
        tokens = AsaasCardTokenRepository.from_session(session)
        # The checkout, not the reusable secret, identifies this setup on retries.
        if "asaas_customer_id" in checkout.payment_processor_metadata:
            saved = await tokens.get_for_checkout(checkout, environment)
            if saved is None or test_card != "visa":
                raise NotPermitted("Asaas card unavailable. Start a new checkout.")
            return saved.payment_method

        ip = (checkout.customer_signals or {}).get("ip_address")
        if not isinstance(ip, str) or not valid_buyer_ip(ip):
            raise BadRequest("Missing buyer IP address.")
        cards = AsaasCards(
            checkout.organization_id,
            AsaasAccountKey(
                connection.organization_id,
                await connection.get_api_key(),
                connection.environment,
            ),
        )
        expiry_year = utc_now().year + 2
        expiry_month = 12
        async with cards.client:
            if isinstance(test_card, AsaasCapture):
                details = test_card.asaas_card
                customer_id = await cards.customer(checkout.customer.id, card=details)
                card = await cards.tokenize_live(customer_id, details, ip)
                expiry_year = int(details.expiry_year)
                expiry_month = int(details.expiry_month)
            else:
                customer_id = await cards.customer(checkout.customer.id)
                card = await cards.tokenize(
                    customer_id=customer_id,
                    test_card=test_card,
                    ip_address=ip,
                    expiry_year=expiry_year,
                )
        checkout.payment_processor_metadata = {
            **checkout.payment_processor_metadata,
            "asaas_customer_id": customer_id,
        }
        if isinstance(test_card, AsaasCapture) and checkout.is_payment_required:
            checkout.payment_processor_metadata = {
                **checkout.payment_processor_metadata,
                "asaas_last4": card.creditCardNumber,
                "asaas_brand": card.creditCardBrand.lower(),
                "asaas_dispatch": await seal_dispatch(
                    checkout,
                    test_card.device,
                    None
                    if checkout.should_save_payment_method
                    else card.creditCardToken,
                ),
            }
            if not checkout.should_save_payment_method:
                return None
        method = await methods.create(
            PaymentMethod(
                processor=PaymentProcessor.asaas,
                processor_id=str(checkout.id),
                customer=checkout.customer,
                type="card",
                method_metadata={
                    "last4": card.creditCardNumber,
                    "brand": card.creditCardBrand.lower(),
                    "exp_month": expiry_month,
                    "exp_year": expiry_year,
                },
            ),
            flush=True,
        )
        saved = AsaasCardToken(
            payment_method=method, connection=connection, asaas_customer_id=customer_id
        )
        await saved.set_token(card.creditCardToken)
        await tokens.create(saved, flush=True)
        return method

    async def for_fulfillment(
        self,
        session: AsyncReadSession,
        checkout: Checkout,
        payment: Payment | None,
        method: PaymentMethod | None,
    ) -> PaymentMethod:
        if (
            checkout.currency != "brl"
            or checkout.is_payment_required != (payment is not None)
            or (
                payment is not None
                and (
                    payment.processor != PaymentProcessor.asaas
                    or not payment.is_succeeded
                    or payment.method != "card"
                    or payment.checkout_id != checkout.id
                    or payment.organization_id != checkout.organization_id
                    or payment.amount != checkout.total_amount
                    or payment.currency != checkout.currency
                    or payment.asaas_payment_id
                    != checkout.payment_processor_metadata.get("asaas_payment_id")
                )
            )
        ):
            raise NotPermitted("Asaas subscription payment mismatch.")
        saved = await AsaasCardTokenRepository.from_session(session).get_for_checkout(
            checkout,
            await asaas_connection_service.environment_for(
                session, checkout.organization_id
            ),
            reconcile=payment is not None,
        )
        if saved is None or (method is not None and saved.id != method.id):
            raise NotPermitted("Asaas checkout card mismatch.")
        if (
            payment is not None
            and checkout.payment_processor_metadata.get("asaas_submitted")
            and any(
                payment.method_metadata.get(field)
                != saved.payment_method.method_metadata[field]
                for field in ("brand", "last4")
            )
        ):
            raise NotPermitted("Asaas payment card mismatch.")
        return saved.payment_method

    async def get_for_subscription(
        self,
        session: AsyncReadSession,
        subscription_id: UUID,
        *,
        organization_id: UUID,
        customer_id: UUID,
    ) -> AsaasCardToken:
        subscription = await SubscriptionRepository.from_session(
            session
        ).get_by_id_and_organization(
            subscription_id,
            organization_id,
            options=(joinedload(Subscription.checkout),),
        )
        if (
            subscription is None
            or subscription.customer_id != customer_id
            or not subscription.billable
            or subscription.ended_at is not None
            or subscription.currency != "brl"
            or subscription.checkout is None
            or subscription.checkout.is_deleted
            or subscription.checkout.currency != subscription.currency
            or subscription.checkout.status != CheckoutStatus.succeeded
            or subscription.checkout.payment_processor != PaymentProcessor.asaas
            or subscription.checkout.customer_id != subscription.customer_id
            or subscription.checkout.organization_id != subscription.organization_id
        ):
            raise NotPermitted("Subscription is not eligible for an Asaas card.")
        token = await AsaasCardTokenRepository.from_session(session).get_for_checkout(
            subscription.checkout,
            await asaas_connection_service.environment_for(session, organization_id),
        )
        if token is None or token.id != subscription.payment_method_id:
            raise NotPermitted("Asaas subscription card unavailable.")
        return token


subscription_card = SubscriptionCardService()
