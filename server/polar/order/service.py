import itertools
import uuid
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal, overload
from urllib.parse import urlencode

import structlog
from polar_currency import (
    format_currency,
    get_maximum_currency_amount,
    get_minimum_currency_amount,
)
from pydantic import MISSING
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from polar.auth.models import AuthSubject
from polar.auth.permission import OrganizationPermission
from polar.authz.service import get_accessible_org_ids
from polar.billing_entry.service import billing_entry as billing_entry_service
from polar.checkout.eventstream import CheckoutEvent, publish_checkout_event
from polar.checkout.guard import has_product_checkout
from polar.config import settings
from polar.custom_field.data import validate_custom_field_data
from polar.customer.repository import CustomerRepository
from polar.customer.service import customer as customer_service
from polar.customer_portal.schemas.order import (
    CustomerOrderUpdate,
)
from polar.discount.repository import DiscountRedemptionRepository
from polar.discount.service import discount as discount_service
from polar.email.schemas import EmailAdapter
from polar.email.sender import Attachment, enqueue_email_template
from polar.enums import (
    PaymentMode,
    PaymentProcessor,
)
from polar.event.service import event as event_service
from polar.event.system import (
    OrderPaidMetadata,
    SystemEvent,
    build_system_event,
)
from polar.eventstream.service import publish as eventstream_publish
from polar.exceptions import (
    NotPermitted,
    PolarError,
    PolarRequestValidationError,
    ValidationError,
)
from polar.file.s3 import S3_SERVICES
from polar.fiscal import billing as fiscal_billing
from polar.integrations.abacatepay.service import abacatepay as abacatepay_service
from polar.integrations.asaas.service import (
    asaas_connection as asaas_connection_service,
)
from polar.integrations.asaas.subscription_card import (
    subscription_card as asaas_subscription_card_service,
)
from polar.integrations.mercadopago.billing import (
    queue_renewal as queue_mercadopago_renewal,
)
from polar.invoice.service import invoice as invoice_service
from polar.kit.address import Address
from polar.kit.db.postgres import AsyncReadSession, AsyncSession
from polar.kit.metadata import MetadataQuery, apply_metadata_clause
from polar.kit.pagination import PaginationParams
from polar.kit.sorting import Sorting
from polar.kit.utils import utc_now
from polar.logging import Logger
from polar.models import (
    Checkout,
    Customer,
    Discount,
    Order,
    OrderItem,
    Organization,
    Payment,
    Platform,
    Product,
    ProductPrice,
    Subscription,
    User,
)
from polar.models.discount import DiscountDuration, DiscountType
from polar.models.order import (
    OrderBillingReason,
    OrderBillingReasonInternal,
    OrderStatus,
)
from polar.models.payment import PaymentTrigger
from polar.models.product import ProductBillingType
from polar.models.subscription import SubscriptionStatus
from polar.models.webhook_endpoint import WebhookEventType
from polar.notifications.notification import (
    MaintainerNewProductSaleNotificationPayload,
    MaintainerSubscriptionRenewalNotificationPayload,
    NotificationType,
)
from polar.notifications.service import PartialNotification
from polar.notifications.service import notifications as notifications_service
from polar.organization.repository import OrganizationRepository
from polar.organization.service import organization as organization_service
from polar.payment.repository import PaymentRepository
from polar.product.guard import (
    UnitPrice,
    is_custom_price,
    is_fixed_price,
    is_static_price,
    is_unit_price,
)
from polar.product.price_set import (
    NoPricesForCurrencies,
    PriceSet,
)
from polar.product.repository import ProductRepository
from polar.product.service import product as product_service
from polar.product.unit_price import validate_unit_limits
from polar.receipt.service import receipt as receipt_service
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.service import SubscriptionUpdateContext
from polar.subscription.service import subscription as subscription_service
from polar.webhook.service import webhook as webhook_service
from polar.worker import enqueue_job, make_bulk_job_delay_calculator

from .amounts import compute_order_amounts
from .repository import OrderRepository, order_benefits_revoked_clause
from .schemas import (
    OrderCreate,
    OrderCreateBase,
    OrderCreateV2027_01,
    OrderExternalCustomerIDReference,
    OrderExternalProductIDReference,
    OrderInvoice,
    OrderReceipt,
    OrderUpdate,
)
from .sorting import OrderSortProperty

log: Logger = structlog.get_logger()


class OrderError(PolarError): ...


class RecurringProduct(OrderError):
    def __init__(self, checkout: Checkout, product: Product) -> None:
        self.checkout = checkout
        self.product = product
        message = (
            f"Checkout {checkout.id} is for product {product.id}, "
            "which is a recurring product."
        )
        super().__init__(message)


class NotRecurringProduct(OrderError):
    def __init__(self, checkout: Checkout, product: Product) -> None:
        self.checkout = checkout
        self.product = product
        message = (
            f"Checkout {checkout.id} is for product {product.id}, "
            "which is not a recurring product."
        )
        super().__init__(message)


class MissingCheckoutCustomer(OrderError):
    def __init__(self, checkout: Checkout) -> None:
        self.checkout = checkout
        message = f"Checkout {checkout.id} is missing a customer."
        super().__init__(message)


class MissingInvoiceBillingDetails(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = (
            "Billing name and address are required "
            "to generate an invoice for this order."
        )
        super().__init__(message, 422)


class OrderNotEligibleForInvoice(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = (
            f"Order {order.id} is not eligible for invoice generation "
            f"(current status: {order.status})."
        )
        super().__init__(message, 409)


class InvoiceDoesNotExist(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"No invoice exists for order {order.id}."
        super().__init__(message, 404)


class ReceiptNotAllocated(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"No receipt allocated for order {order.id}."
        super().__init__(message, 404)


class OrderNotEligibleForRetry(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Order {order.id} is not eligible for payment retry."
        super().__init__(message, 409)


class NoPendingBillingEntries(OrderError):
    def __init__(self, subscription: Subscription) -> None:
        self.subscription = subscription
        message = (
            f"No pending billing entries found for subscription {subscription.id}."
        )
        super().__init__(message)


class OrderNotPending(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Order {order.id} is not pending"
        super().__init__(message)


class OrderNotVoid(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Order {order.id} is not void"
        super().__init__(message)


class PaymentAlreadyInProgress(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = f"Payment for order {order.id} is already in progress"
        super().__init__(message, 409)


class PaymentFailedReason(StrEnum):
    missing_payment_method = "missing_payment_method"
    card_error = "card_error"


class PaymentFailed(OrderError):
    """Exception for payment failures."""

    def __init__(self, reason: PaymentFailedReason) -> None:
        self.reason = reason
        message = f"Payment failed with reason: {reason}."
        super().__init__(message, 402)


class PaymentError(OrderError):
    def __init__(self, order: Order, error_type: str | None, error: str | None) -> None:
        self.order = order
        self.error_type = error_type
        self.error = error
        message = (
            f"The payment failed{f': {error}' if error else '.'} "
            "Please try again with a different payment method."
        )
        super().__init__(message, 402)


class PaymentActionRequired(OrderError):
    """
    Off-session charge needs customer interaction (typically 3DS / SCA).
    The order goes back to draft, and the customer can pay it on-session in
    the customer portal.
    """

    def __init__(self, order: Order, payment_intent_id: str) -> None:
        self.order = order
        self.payment_intent_id = payment_intent_id
        message = (
            f"Order {order.id} payment requires customer authentication "
            "(e.g. 3DS challenge); off-session charge cannot complete."
        )
        super().__init__(message, 402)


class OffSessionChargesNotEnabled(OrderError):
    """The organization is not allowed to use the off-session charges API."""

    def __init__(self, organization_id: uuid.UUID) -> None:
        self.organization_id = organization_id
        super().__init__(
            "This order has no direct off-session payment connection.",
            403,
        )


class OrganizationNotReadyForPayments(OrderError):
    """The organization cannot accept an off-session charge."""

    def __init__(self, organization_id: uuid.UUID) -> None:
        self.organization_id = organization_id
        super().__init__(
            f"This organization ({organization_id}) can't accept payments.",
            403,
        )


class OrderNotDraft(OrderError):
    """Operation only valid on orders in `draft` status."""

    def __init__(self, order: Order) -> None:
        self.order = order
        super().__init__(
            f"Order {order.id} is not in draft status (current: {order.status}). "
            "Only draft orders can be modified or finalized.",
            412,
        )


class NotExistingPaymentMethod(OrderError):
    def __init__(self, payment_method_id: uuid.UUID) -> None:
        self.payment_method_id = payment_method_id
        super().__init__("Payment method does not exist or doesn't belong to customer")


class InvalidSharedPaymentToken(OrderError): ...


class ManualRetryLimitExceeded(OrderError):
    def __init__(self, order: Order) -> None:
        self.order = order
        message = (
            f"Maximum number of manual payment retry attempts has been reached "
            f"for order {order.id}."
        )
        super().__init__(message, 429)


class SubscriptionNotTrialing(OrderError):
    def __init__(self, subscription: Subscription) -> None:
        self.subscription = subscription
        message = f"Subscription {subscription.id} is not in trialing status."
        super().__init__(message)


class SubscriptionEnded(OrderError):
    def __init__(self, subscription: Subscription) -> None:
        self.subscription = subscription
        message = f"Subscription {subscription.id} has already ended."
        super().__init__(message, 409)


def _parse_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class OrderService:
    @asynccontextmanager
    async def acquire_payment_lock(
        self, session: AsyncSession, order: Order
    ) -> AsyncIterator[None]:
        """
        Context manager to acquire a payment lock for an order.
        The lock is held after a successful operation and must be released
        by the webhook handler (e.g., handle_payment or handle_payment_failure).
        The lock is released automatically if an exception occurs.
        """

        repository = OrderRepository.from_session(session)

        # Try to acquire the lock
        lock_acquired = await repository.acquire_payment_lock_by_id(order.id)
        if not lock_acquired:
            raise PaymentAlreadyInProgress(order)

        try:
            yield
        except Exception:
            await repository.release_payment_lock(order)
            raise

    async def list(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        *,
        organization_id: Sequence[uuid.UUID] | None = None,
        product_id: Sequence[uuid.UUID] | None = None,
        external_product_id: Sequence[str] | None = None,
        product_billing_type: Sequence[ProductBillingType] | None = None,
        discount_id: Sequence[uuid.UUID] | None = None,
        customer_id: Sequence[uuid.UUID] | None = None,
        external_customer_id: Sequence[str] | None = None,
        checkout_id: Sequence[uuid.UUID] | None = None,
        subscription_id: Sequence[uuid.UUID] | None = None,
        status: Sequence[OrderStatus] | None = None,
        billing_reason: Sequence[OrderBillingReason] | None = None,
        custom_field_slug: Sequence[str] | None = None,
        query: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        metadata: MetadataQuery | None = None,
        pagination: PaginationParams,
        sorting: Sequence[Sorting[OrderSortProperty]] = (
            (OrderSortProperty.created_at, True),
        ),
    ) -> tuple[Sequence[Order], int]:
        repository = OrderRepository.from_session(session)
        accessible_org_ids = await get_accessible_org_ids(
            session, auth_subject, permission=OrganizationPermission.sales_read
        )
        statement = repository.get_statement_by_org_ids(accessible_org_ids)

        statement = (
            statement.join(Customer, Order.customer_id == Customer.id)
            .join(Order.discount, isouter=True)
            .join(Order.product, isouter=True)
            .options(*repository.get_list_eager_options())
        )

        if organization_id is not None:
            statement = statement.where(
                Order.organization_id.in_(auth_subject.operational_ids(organization_id))
            )

        if product_id is not None:
            statement = statement.where(Order.product_id.in_(product_id))

        if external_product_id is not None:
            statement = statement.where(Product.external_id.in_(external_product_id))

        if product_billing_type is not None:
            product_repository = ProductRepository.from_session(session)
            product_subquery = (
                product_repository.get_statement_by_org_ids(accessible_org_ids)
                .with_only_columns(Product.id)
                .where(Product.billing_type.in_(product_billing_type))
            )
            statement = statement.where(Order.product_id.in_(product_subquery))

        if discount_id is not None:
            statement = statement.where(Order.discount_id.in_(discount_id))

        if customer_id is not None:
            statement = statement.where(Order.customer_id.in_(customer_id))

        if external_customer_id is not None:
            statement = statement.where(
                Customer.external_id.in_(external_customer_id),
                ~Customer.is_deleted,
            )

        if checkout_id is not None:
            statement = statement.where(Order.checkout_id.in_(checkout_id))

        if subscription_id is not None:
            statement = statement.where(Order.subscription_id.in_(subscription_id))

        if status is not None:
            statement = statement.where(Order.status.in_(status))

        if billing_reason is not None:
            statement = statement.where(
                repository.get_billing_reason_clause(billing_reason)
            )

        if custom_field_slug is not None:
            statement = statement.where(
                repository.get_custom_field_answered_clause(custom_field_slug)
            )

        if query is not None:
            if (query_id := _parse_uuid(query)) is not None:
                statement = statement.where(
                    or_(
                        Order.id == query_id,
                        Order.customer_id == query_id,
                        Order.subscription_id == query_id,
                        Order.checkout_id == query_id,
                        Customer.external_id == query,
                    )
                )
            else:
                statement = statement.where(
                    or_(
                        CustomerRepository.from_session(session).get_search_clause(
                            query
                        ),
                        Order.invoice_number.istartswith(query, autoescape=True),
                    )
                )

        if created_after is not None:
            statement = statement.where(Order.created_at > created_after)

        if created_before is not None:
            statement = statement.where(Order.created_at < created_before)

        if metadata is not None:
            statement = apply_metadata_clause(Order, statement, metadata)

        statement = repository.apply_sorting(statement, sorting)

        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def get(
        self,
        session: AsyncReadSession,
        auth_subject: AuthSubject[Platform | User | Organization],
        id: uuid.UUID,
    ) -> Order | None:
        repository = OrderRepository.from_session(session)
        return await repository.get_readable_by_id(
            auth_subject,
            id,
            options=repository.get_eager_options(
                product_load=joinedload(Order.product),
            ),
        )

    async def update(
        self,
        session: AsyncSession,
        order: Order,
        order_update: OrderUpdate | CustomerOrderUpdate,
    ) -> Order:
        if order.payment_lock_acquired_at is not None:
            raise PaymentAlreadyInProgress(order)

        repository = OrderRepository.from_session(session)
        errors: list[ValidationError] = []
        update_dict = order_update.model_dump(
            exclude_unset=True, exclude={"billing_address", "discount_code"}
        )
        if order_update.billing_address is not MISSING:
            update_dict["billing_address"] = Address.model_validate(
                order_update.billing_address.model_dump()
            )

        draft = order.status == OrderStatus.draft
        # Draft allows changes that can affect the order amounts
        if draft:
            if order_update.discount_code is not MISSING:
                discount = None
                if order_update.discount_code is not None:
                    if order.product is None:
                        errors.append(
                            ValidationError(
                                type="value_error",
                                loc=("body", "discount_code"),
                                msg="Discounts are not applicable to this product.",
                                input=order_update.discount_code,
                            )
                        )
                    else:
                        discount = await discount_service.get_by_code_and_product(
                            session,
                            order_update.discount_code,
                            order.organization,
                            order.product,
                            order.currency,
                        )
                        if discount is None:
                            errors.append(
                                ValidationError(
                                    type="value_error",
                                    loc=("body", "discount_code"),
                                    msg="Discount does not exist.",
                                    input=order_update.discount_code,
                                )
                            )
                update_dict["discount"] = discount
        else:
            if order_update.discount_code is not MISSING:
                errors.append(
                    ValidationError(
                        type="value_error",
                        loc=("body", "discount_code"),
                        msg="Discounts can only be changed on drafts.",
                        input=order_update.discount_code,
                    )
                )

        if errors:
            raise PolarRequestValidationError(errors)

        order = await repository.update(order, update_dict=update_dict)

        if draft:
            assert order.product is not None
            amounts = compute_order_amounts(
                order.items, currency=order.currency, discount=order.discount
            )
            order.update_amounts(amounts)
            order = await repository.update(order)

        await self.send_webhook(session, order, WebhookEventType.order_updated)

        return order

    async def create_subscription_reactivation_order(
        self, session: AsyncSession, subscription: Subscription
    ) -> Order:
        repository = OrderRepository.from_session(session)
        customer = subscription.customer
        discount = subscription.discount
        now = utc_now()
        if discount is not None and discount.is_repetition_expired(
            subscription.discount_applied_at or now, now
        ):
            discount = None

        items = [
            OrderItem(
                label=OrderItem.format_price_label(
                    subscription.product,
                    price.product_price,
                    seats=subscription.seats,
                    units=subscription.units,
                ),
                amount=price.amount,
                net_amount=price.amount,
                product_price=price.product_price,
            )
            for price in subscription.subscription_product_prices
            if is_static_price(price.product_price)
        ]
        order = Order(
            id=uuid.uuid4(),
            status=OrderStatus.draft,
            billing_reason=OrderBillingReasonInternal.subscription_cycle_after_trial,
            currency=subscription.currency,
            billing_name=customer.billing_name,
            billing_address=customer.billing_address,
            organization=subscription.organization,
            customer=customer,
            product=subscription.product,
            discount=discount,
            subscription=subscription,
            checkout=None,
            items=items,
            seats=subscription.seats,
            units=subscription.units,
            user_metadata=subscription.user_metadata,
            custom_field_data=subscription.custom_field_data,
        )
        amounts = compute_order_amounts(
            order.items, currency=order.currency, discount=order.discount
        )
        order.update_amounts(amounts)
        order = await repository.create(order, flush=True)
        await self._on_order_created(session, order)
        return order

    async def set_refunds_blocked(
        self,
        session: AsyncSession,
        order: Order,
        blocked: bool,
    ) -> Order:
        repository = OrderRepository.from_session(session)
        refunds_blocked_at = utc_now() if blocked else None
        order = await repository.update(
            order, update_dict={"refunds_blocked_at": refunds_blocked_at}
        )

        log.info(
            "order.refunds_blocked_changed",
            order_id=order.id,
            refunds_blocked=blocked,
            refunds_blocked_at=refunds_blocked_at,
        )

        return order

    async def trigger_invoice_generation(
        self, session: AsyncSession, order: Order, *, force: bool = False
    ) -> None:
        if order.status in (OrderStatus.draft, OrderStatus.void):
            raise OrderNotEligibleForInvoice(order)

        if order.billing_name is None or order.billing_address is None:
            raise MissingInvoiceBillingDetails(order)

        if (
            not force
            and order.invoice_path is not None
            and order.invoice_checksum == invoice_service.compute_order_checksum(order)
        ):
            log.info(
                "order.invoice_generation.skipped",
                order_id=order.id,
                reason="checksum_match",
                stage="trigger",
            )
            return

        log.info("order.invoice_generation.scheduled", order_id=order.id, force=force)
        enqueue_job("order.invoice", order_id=order.id, force=force)

    async def generate_invoice(
        self, session: AsyncSession, order: Order, *, force: bool = False
    ) -> Order:
        if (
            not force
            and order.invoice_path is not None
            and order.invoice_checksum == invoice_service.compute_order_checksum(order)
        ):
            log.info(
                "order.invoice_generation.skipped",
                order_id=order.id,
                reason="checksum_match",
                stage="worker",
            )
            return order

        invoice_path = await invoice_service.create_order_invoice(order)
        repository = OrderRepository.from_session(session)
        order = await repository.update(
            order,
            update_dict={
                "invoice_path": invoice_path,
                "invoice_checksum": invoice_service.compute_order_checksum(order),
            },
        )

        await eventstream_publish(
            "order.invoice_generated",
            {"order_id": order.id},
            customer_id=order.customer_id,
            organization_id=order.organization_id,
        )

        await self.send_webhook(session, order, WebhookEventType.order_updated)

        return order

    async def get_order_invoice(self, order: Order) -> OrderInvoice:
        if order.invoice_path is None:
            raise InvoiceDoesNotExist(order)

        url, _ = await invoice_service.get_order_invoice_url(order)
        return OrderInvoice(url=url)

    async def get_order_receipt(self, order: Order) -> OrderReceipt | None:
        if order.receipt_number is None:
            raise ReceiptNotAllocated(order)

        result = await receipt_service.get_pdf_url_or_status(order)
        if result is None:
            return None
        url, _ = result
        return OrderReceipt(url=url)

    async def create_from_checkout_one_time(
        self, session: AsyncSession, checkout: Checkout, payment: Payment | None = None
    ) -> Order:
        assert has_product_checkout(checkout)

        product = checkout.product
        if product.is_recurring:
            raise RecurringProduct(checkout, product)

        order = await self._create_order_from_checkout(
            session, checkout, OrderBillingReasonInternal.purchase, payment
        )

        # Seat-based orders grant benefits when seats are claimed; upgrade the
        # buyer to a 'team' customer so they can manage and claim their seats
        # (mirrors the subscription flow)
        if order.seats is not None:
            await customer_service.upgrade_to_team(session, order.customer)

        return order

    async def create_from_checkout_subscription(
        self,
        session: AsyncSession,
        checkout: Checkout,
        subscription: Subscription,
        billing_reason: Literal[
            OrderBillingReasonInternal.subscription_create,
            OrderBillingReasonInternal.subscription_update,
        ],
        payment: Payment | None = None,
    ) -> Order:
        assert has_product_checkout(checkout)

        product = checkout.product
        if not product.is_recurring:
            raise NotRecurringProduct(checkout, product)

        if subscription.trialing:
            return await self.create_trial_order(
                session, subscription, billing_reason, checkout
            )

        return await self._create_order_from_checkout(
            session, checkout, billing_reason, payment, subscription
        )

    def _build_static_order_items(
        self,
        prices: Iterable[ProductPrice],
        *,
        amount: int | None,
        seats: int | None,
        units: int | None = None,
    ) -> Sequence[OrderItem]:
        """
        Build order line items for the static prices of a product.

        Metered prices are skipped (they're billed through usage). Custom
        (pay-what-you-want) prices use `amount`; seat-based prices use `seats`;
        unit-based prices use `units`. Callers are responsible for validating
        that `amount` / `seats` / `units` are present when the product requires
        them.
        """
        items: list[OrderItem] = []
        for price in prices:
            if not is_static_price(price):
                continue
            if is_custom_price(price):
                items.append(OrderItem.from_price(price, 0, amount))
            else:
                items.append(OrderItem.from_price(price, 0, seats=seats, units=units))
        return items

    def _build_draft_order_items(
        self,
        prices: Iterable[ProductPrice],
        *,
        amount: int | None,
        units: int | None,
        label: str | None,
    ) -> Sequence[OrderItem]:
        """
        Build line items for an off-session draft order over a product's
        fixed/free/unit-based static prices.

        `amount`, when provided, overrides the charge (the merchant sets a custom
        price for this order); it excludes `units`, so it only ever applies to
        fixed and free prices. Otherwise the price's own amount is used — the
        configured amount for fixed prices, the tiered amount for `units` units
        for unit-based prices, 0 for free prices. `label` overrides the line
        item's description, defaulting to the product name and its unit count.
        """
        items: list[OrderItem] = []
        for price in prices:
            if not is_static_price(price):
                continue
            if amount is not None:
                items.append(
                    OrderItem(
                        label=label
                        if label is not None
                        else OrderItem.format_price_label(
                            price.product, price, seats=None, units=units
                        ),
                        amount=amount,
                        net_amount=amount,
                        proration=False,
                        product_price=price,
                    )
                )
            else:
                items.append(OrderItem.from_price(price, 0, units=units, label=label))
        return items

    def _validate_purchase_amount(
        self, payload: OrderCreateBase, currency: str
    ) -> None:
        """
        When the merchant provides a custom `amount`, ensure a positive amount
        falls within the currency's processor bounds — otherwise the charge
        would be rejected at finalize. A 0 amount is allowed (e.g. a free
        product).
        """
        if payload.amount is None or payload.amount == 0:
            return
        currency_minimum = get_minimum_currency_amount(currency)
        if payload.amount < currency_minimum:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "greater_than_equal",
                        "loc": ("body", "amount"),
                        "msg": (
                            "Amount must be at least "
                            f"{format_currency(currency_minimum, currency)}."
                        ),
                        "input": payload.amount,
                        "ctx": {"ge": currency_minimum},
                    }
                ]
            )
        currency_maximum = get_maximum_currency_amount(currency)
        if payload.amount > currency_maximum:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "less_than_equal",
                        "loc": ("body", "amount"),
                        "msg": (
                            "Amount must be at most "
                            f"{format_currency(currency_maximum, currency)}."
                        ),
                        "input": payload.amount,
                        "ctx": {"le": currency_maximum},
                    }
                ]
            )

    def _validate_computed_unit_amount(
        self, amount: int, currency: str, price: UnitPrice, units: int
    ) -> None:
        """
        A tiered amount must clear the same processor bounds as one the
        merchant sets.
        """
        if amount == 0:
            return
        noun = price.get_unit_noun(units)
        currency_minimum = get_minimum_currency_amount(currency)
        if amount < currency_minimum:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "units"),
                        "msg": (
                            f"Charging {units} {noun} amounts to "
                            f"{format_currency(amount, currency)}, below the "
                            f"{format_currency(currency_minimum, currency)} "
                            "minimum."
                        ),
                        "input": units,
                    }
                ]
            )
        currency_maximum = get_maximum_currency_amount(currency)
        if amount > currency_maximum:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "units"),
                        "msg": (
                            f"Charging {units} {noun} amounts to "
                            f"{format_currency(amount, currency)}, above the "
                            f"{format_currency(currency_maximum, currency)} "
                            "maximum."
                        ),
                        "input": units,
                    }
                ]
            )

    async def _create_order_from_checkout(
        self,
        session: AsyncSession,
        checkout: Checkout,
        billing_reason: OrderBillingReasonInternal,
        payment: Payment | None = None,
        subscription: Subscription | None = None,
    ) -> Order:
        customer = checkout.customer
        if customer is None:
            raise MissingCheckoutCustomer(checkout)

        items: list[OrderItem] = []
        if has_product_checkout(checkout):
            currency_prices = PriceSet.from_prices(
                checkout.prices[checkout.product_id], checkout.currency
            )
            items = list(
                self._build_static_order_items(
                    currency_prices,
                    amount=checkout.amount,
                    seats=checkout.seats,
                    units=checkout.units,
                )
            )
            if subscription is not None:
                for item in items:
                    item.start_timestamp = subscription.current_period_start
                    item.end_timestamp = subscription.current_period_end

        discount_amount = checkout.discount_amount

        organization = checkout.organization
        invoice_number = await organization_service.get_next_invoice_number(
            session, organization, customer
        )

        repository = OrderRepository.from_session(session)
        order = await repository.create(
            Order(
                status=OrderStatus.paid,
                subtotal_amount=checkout.amount,
                payment_processor_metadata=(
                    {"processor": "mercadopago", "intent_status": "succeeded"}
                    if checkout.payment_processor == PaymentProcessor.mercadopago
                    else {}
                ),
                discount_amount=discount_amount,
                net_amount=checkout.net_amount,
                currency=checkout.currency,
                billing_reason=billing_reason,
                billing_name=customer.billing_name,
                billing_address=customer.billing_address,
                invoice_number=invoice_number,
                organization=organization,
                customer=customer,
                product=checkout.product,
                discount=checkout.discount,
                subscription=subscription,
                checkout=checkout,
                user_metadata=checkout.user_metadata,
                custom_field_data=checkout.custom_field_data,
                items=items,
                seats=checkout.seats,
                units=checkout.units,
            ),
            flush=True,
        )

        if payment is not None:
            payment_repository = PaymentRepository.from_session(session)
            assert payment.amount == order.total_amount
            await payment_repository.update(payment, update_dict={"order": order})

        await self._on_order_created(session, order)

        return order

    async def create_draft_order(
        self,
        session: AsyncSession,
        organization: Organization,
        payload: OrderCreate | OrderCreateV2027_01,
    ) -> Order:
        """
        Create a draft order for an off-session charge in `organization`. The
        order is persisted with `status=draft` and no invoice number; the
        merchant must call finalize_order() to charge the customer's saved
        payment method.

        The caller (endpoint) is responsible for having resolved `organization`
        and asserted `sales_manage` permission on it. The product and customer
        are looked up scoped to that organization.
        """
        if not organization.feature_settings.get("off_session_charges_enabled"):
            raise OffSessionChargesNotEnabled(organization.id)

        product_repository = ProductRepository.from_session(session)
        customer_repository = CustomerRepository.from_session(session)
        product_loc: str
        product_input: uuid.UUID | str
        product: Product | None
        if isinstance(payload, OrderExternalProductIDReference):
            product_loc, product_input = (
                "external_product_id",
                payload.external_product_id,
            )
            product = await product_repository.get_by_external_id_and_organization(
                payload.external_product_id,
                organization.id,
                options=product_repository.get_eager_options(),
            )
        else:
            product_loc, product_input = "product_id", payload.product_id
            product = await product_repository.get_by_id_and_organization(
                payload.product_id,
                organization.id,
                options=product_repository.get_eager_options(),
            )
        if product is None:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": "Product does not exist.",
                        "input": product_input,
                    }
                ]
            )
        if product.is_recurring:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": (
                            "Subscription products are not supported by the "
                            "off-session charge API. Use a one-time product."
                        ),
                        "input": product_input,
                    }
                ]
            )
        if product.has_seat_based_price:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": (
                            "Seat-based products are not supported by the "
                            "off-session charge API."
                        ),
                        "input": product_input,
                    }
                ]
            )

        # Off-session charges only support fixed-price, free and unit-based
        # products — the amount is predetermined by the product, computed from
        # the units the merchant declares, or set by the merchant via `amount`,
        # never chosen by the customer. Pay-what-you-want (custom) prices are
        # rejected.
        static_prices = [price for price in product.prices if is_static_price(price)]
        if not static_prices:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": "Product has no chargeable static prices.",
                        "input": product_input,
                    }
                ]
            )
        if any(
            not (is_fixed_price(price) or is_unit_price(price))
            for price in static_prices
        ):
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": (
                            "Off-session charges only support fixed-price and "
                            "unit-based products."
                        ),
                        "input": product_input,
                    }
                ]
            )

        customer_loc: str
        customer_input: uuid.UUID | str
        customer: Customer | None
        if isinstance(payload, OrderExternalCustomerIDReference):
            customer_loc, customer_input = (
                "external_customer_id",
                payload.external_customer_id,
            )
            customer = await customer_repository.get_by_external_id_and_organization(
                payload.external_customer_id, organization.id
            )
        else:
            customer_loc, customer_input = "customer_id", payload.customer_id
            customer = await customer_repository.get_by_id_and_organization(
                payload.customer_id, organization.id
            )
        if customer is None:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", customer_loc),
                        "msg": "Customer does not exist.",
                        "input": customer_input,
                    }
                ]
            )

        resolved = (
            await product_service.resolve_meter_versions(
                session,
                product,
                customer.id,
                options=product_repository.get_eager_options(),
            )
            if organization.is_catalog_versioning_enabled
            else product
        )
        if resolved is None:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", product_loc),
                        "msg": (
                            "No version of this product uses the meter versions "
                            "of the customer."
                        ),
                        "input": product_input,
                    }
                ]
            )
        product = resolved

        # Resolve the charge currency: use the one the merchant requested, else
        # fall back to the organization's default presentment currency (matching
        # the checkout flow). So `currency` only needs to be passed when the
        # product isn't priced in the organization's default currency.
        if payload.currency is not None:
            currency = payload.currency.lower()
        else:
            currency = organization.default_presentment_currency
        try:
            currency_prices = PriceSet.from_product(product, currency)
        except NoPricesForCurrencies as e:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "currency"),
                        "msg": (
                            f"Product has no price in currency '{currency}'."
                            if payload.currency is not None
                            else (
                                "Product is not priced in the organization's "
                                f"default currency ('{currency}'); specify a "
                                "currency to charge in."
                            )
                        ),
                        "input": payload.currency,
                    }
                ]
            ) from e

        # The unit price comes from the currency-scoped set: tiers and bounds
        # are configured per currency, so the quantity is validated against the
        # price actually being charged.
        unit_price = currency_prices.get_unit_price()
        if unit_price is not None:
            if payload.units is None:
                raise PolarRequestValidationError(
                    [
                        {
                            "type": "missing",
                            "loc": ("body", "units"),
                            "msg": "Units are required for unit-based pricing.",
                            "input": None,
                        }
                    ]
                )
            validate_unit_limits(unit_price, payload.units)
        elif payload.units is not None:
            raise PolarRequestValidationError(
                [
                    {
                        "type": "value_error",
                        "loc": ("body", "units"),
                        "msg": "Units can only be set for unit-based pricing.",
                        "input": payload.units,
                    }
                ]
            )

        self._validate_purchase_amount(payload, currency)
        items = list(
            self._build_draft_order_items(
                currency_prices,
                amount=payload.amount,
                units=payload.units,
                label=payload.description,
            )
        )

        # Validate custom field values against the product's attached fields,
        # same as the checkout path. Unknown keys are dropped and values are
        # type-checked; required fields aren't enforced at draft creation.
        custom_field_data = validate_custom_field_data(
            product.attached_custom_fields,
            payload.custom_field_data,
            validate_required=False,
        )

        subtotal_amount = sum(item.amount for item in items)
        if payload.amount is None and unit_price is not None:
            assert payload.units is not None
            self._validate_computed_unit_amount(
                subtotal_amount, currency, unit_price, payload.units
            )
        discount_amount = 0

        order_id = uuid.uuid4()
        net_amount = subtotal_amount - discount_amount

        repository = OrderRepository.from_session(session)
        order = await repository.create(
            Order(
                id=order_id,
                status=OrderStatus.draft,
                subtotal_amount=subtotal_amount,
                discount_amount=discount_amount,
                net_amount=net_amount,
                currency=currency,
                billing_reason=OrderBillingReasonInternal.purchase,
                billing_name=customer.billing_name,
                billing_address=customer.billing_address,
                invoice_number=None,
                organization=organization,
                customer=customer,
                product=product,
                discount=None,
                subscription=None,
                checkout=None,
                user_metadata=payload.metadata,
                custom_field_data=custom_field_data,
                items=items,
                seats=None,
                units=payload.units,
            ),
            flush=True,
        )

        # Fire the `order.created` webhook so merchants are notified about the
        # draft. The `order.paid`/`order.updated` events are emitted later by
        # finalize_order once the charge settles.
        await self.send_webhook(session, order, WebhookEventType.order_created)

        return order

    async def finalize_order(
        self,
        session: AsyncSession,
        order: Order,
        *,
        payment_method_id: uuid.UUID | None = None,
    ) -> Order:
        if order.status != OrderStatus.draft:
            raise OrderNotDraft(order)
        if not order.organization.can_accept_payments:
            raise OrganizationNotReadyForPayments(order.organization_id)
        if (
            not order.organization.feature_settings.get("off_session_charges_enabled")
            or order.net_amount != 0
            or order.subscription_id is not None
        ):
            raise OffSessionChargesNotEnabled(order.organization_id)
        if not await OrderRepository.from_session(session).start_finalization(order.id):
            raise OrderNotDraft(order)
        order.status = OrderStatus.pending
        return await self.handle_payment(session, order, None)

    async def _assign_invoice_number(
        self, session: AsyncSession, order: Order
    ) -> Order:
        """Assign the next invoice number to an order that doesn't have one."""
        if order.invoice_number is not None:
            return order
        invoice_number = await organization_service.get_next_invoice_number(
            session, order.organization, order.customer
        )
        repository = OrderRepository.from_session(session)
        return await repository.update(
            order, update_dict={"invoice_number": invoice_number}
        )

    async def _revert_to_draft(self, session: AsyncSession, order: Order) -> Order:
        """
        Roll a failed finalize back to draft so the merchant can fix the
        situation and retry against the same order ID. flush=True so the revert
        is persisted even as the request bubbles up the failure exception. The
        invoice number is only assigned on success, so there's nothing to
        release here (cleared defensively).
        """
        await DiscountRedemptionRepository.from_session(session).delete_by_order_id(
            order.id
        )
        repository = OrderRepository.from_session(session)
        return await repository.update(
            order,
            update_dict={"status": OrderStatus.draft, "invoice_number": None},
            flush=True,
        )

    async def create_subscription_order(
        self,
        session: AsyncSession,
        subscription: Subscription,
        billing_reason: OrderBillingReasonInternal,
        *,
        cutoff: datetime | None = None,
        reducer_cutoff: datetime | None = None,
        period_start: datetime | None = None,
        payment_mode: PaymentMode = PaymentMode.background,
        product: Product | None = None,
    ) -> Order:
        """
        Create an order for a subscription based on its pending billing entries.

        Args:
            session: Database session to use for the operation.
            subscription: The subscription for which to create the order.
            billing_reason: The reason for billing the subscription.
            cutoff: The exclusive usage billing cutoff for the order.
            reducer_cutoff: The reducer's usage billing cutoff, if not `cutoff`.
            period_start: The start of the period whose usage the order bills.
            payment_mode: The mode of payment, either "sync" or "background".
                In "background" mode, the order will be created with pending status
                and payment will be triggered asynchronously.
                In "sync" mode, the order will be created and payment
                will be attempted immediately.
                If payment fails, an exception will be raised and the order will not be created.

        Returns:
            The created Order object.
        """
        if billing_reason != OrderBillingReasonInternal.subscription_cancel:
            await session.refresh(
                subscription,
                attribute_names=["ended_at"],
                with_for_update={"of": Subscription},
            )
            if subscription.ended_at is not None:
                raise SubscriptionEnded(subscription)

        include_metered = (
            billing_reason != OrderBillingReasonInternal.subscription_update
        )
        async with billing_entry_service.create_order_items_from_pending(
            session,
            subscription,
            include_metered=include_metered,
            cutoff=cutoff,
            reducer_cutoff=reducer_cutoff,
            period_start=period_start,
            paid_on_creation=payment_mode == PaymentMode.sync,
        ) as items:
            if len(items) == 0:
                raise NoPendingBillingEntries(subscription)

            return await self._create_order(
                session,
                subscription,
                list(items),
                billing_reason,
                payment_mode=payment_mode,
                product=product,
            )

    async def build_subscription_order(
        self,
        session: AsyncSession,
        subscription: Subscription,
        items: Sequence[OrderItem],
        billing_reason: OrderBillingReasonInternal,
        *,
        finalize: bool,
        discount: Discount | None,
        product: Product | None = None,
    ) -> Order:
        """Build a preview or an invoice from the same billing entries."""
        order_id = uuid.uuid4()
        customer = subscription.customer
        product = product or subscription.product

        # Fixed discounts are per-order, so applying one per meter-cycle settlement
        # multiplies the giveaway by cadence; percentage discounts are
        # cadence-invariant and still apply. See #154.
        if (
            billing_reason == OrderBillingReasonInternal.subscription_meter_cycle
            and discount is not None
            and discount.type != DiscountType.percentage
        ):
            discount = None

        origin = await asaas_connection_service.get_subscription_origin(
            session, subscription
        )
        processor_metadata: dict[str, str] = {}
        if origin is not None:
            # A duplicate cycle job may see only the previous invoice's
            # carried credit. It must wait for a new cycle debit.
            if (
                finalize
                and billing_reason != OrderBillingReasonInternal.subscription_update
                and all(item.proration and item.amount <= 0 for item in items)
            ):
                raise NoPendingBillingEntries(subscription)
            processor_metadata["processor"] = str(origin.payment_processor)
            if origin.payment_processor == PaymentProcessor.mercadopago:
                processor_metadata["environment"] = (
                    "production"
                    if origin.payment_processor_metadata.get("mercadopago_live_mode")
                    == "true"
                    else "sandbox"
                )
            if origin.payment_processor in {
                PaymentProcessor.abacatepay,
                PaymentProcessor.asaas,
            }:
                processor_metadata["environment"] = (
                    origin.payment_processor_metadata.get("environment", "sandbox")
                )
            if origin.asaas_auto_renewal or origin.payment_processor in {
                PaymentProcessor.abacatepay,
                PaymentProcessor.mercadopago,
            }:
                processor_metadata["renewal"] = "automatic"

        amounts = compute_order_amounts(
            items, currency=subscription.currency, discount=discount
        )

        return Order(
            id=order_id,
            status=OrderStatus.pending,
            subtotal_amount=amounts.subtotal_amount,
            discount_amount=amounts.discount_amount,
            net_amount=amounts.net_amount,
            payment_processor_metadata=processor_metadata,
            currency=subscription.currency,
            billing_reason=billing_reason,
            billing_name=customer.billing_name,
            billing_address=customer.billing_address,
            organization=subscription.organization,
            customer=customer,
            product=product,
            discount=discount,
            subscription=subscription,
            checkout=None,
            items=items,
            user_metadata=subscription.user_metadata,
            custom_field_data=subscription.custom_field_data,
        )

    async def _create_order(
        self,
        session: AsyncSession,
        subscription: Subscription,
        items: Sequence[OrderItem],
        billing_reason: OrderBillingReasonInternal,
        *,
        payment_mode: PaymentMode = PaymentMode.background,
        product: Product | None = None,
    ) -> Order:
        """Build, persist and dispatch a subscription order from ``items``: invoice
        number, optional meter reset, then payment."""
        customer = subscription.customer

        order = await self.build_subscription_order(
            session,
            subscription,
            items,
            billing_reason,
            finalize=True,
            discount=(
                None
                if billing_reason == OrderBillingReasonInternal.subscription_update
                and product is not None
                and subscription.pending_update is not None
                and subscription.pending_update.discount_unset
                else subscription.discount
            ),
            product=product,
        )
        order.invoice_number = await organization_service.get_next_invoice_number(
            session, subscription.organization, customer
        )

        repository = OrderRepository.from_session(session)
        order = await repository.create(order, flush=True)

        await self._on_order_created(session, order)

        if order.due_amount == 0:
            previous_status = order.status
            order = await repository.update(
                order, update_dict={"status": OrderStatus.paid}
            )
            await self._on_order_updated(session, order, previous_status)
        else:
            await self._collect_subscription_order(
                session,
                order,
                subscription,
                payment_mode,
                plan_change=product is not None
                and billing_reason == OrderBillingReasonInternal.subscription_update,
            )
        return order

    async def _collect_subscription_order(
        self,
        session: AsyncSession,
        order: Order,
        subscription: Subscription,
        payment_mode: PaymentMode,
        *,
        plan_change: bool,
    ) -> None:
        if payment_mode == PaymentMode.sync:
            raise PaymentFailed(PaymentFailedReason.missing_payment_method)
        processor = order.payment_processor_metadata.get("processor")
        if processor in {"abacatepay", "mercadopago"}:
            if (
                plan_change
                or order.billing_reason != OrderBillingReasonInternal.subscription_cycle
            ):
                raise PaymentFailed(PaymentFailedReason.missing_payment_method)
            try:
                async with self.acquire_payment_lock(session, order):
                    if processor == "mercadopago":
                        await queue_mercadopago_renewal(
                            session,
                            order,
                            subscription,
                            PaymentTrigger.subscription_cycle,
                        )
                    else:
                        await abacatepay_service.queue_renewal(
                            session,
                            subscription,
                            order,
                            PaymentTrigger.subscription_cycle,
                        )
                return
            except NotPermitted:
                pass
        if order.payment_processor_metadata.get("processor") == "asaas":
            if not plan_change and order.billing_reason not in {
                OrderBillingReasonInternal.subscription_cycle,
                OrderBillingReasonInternal.subscription_cycle_after_trial,
            }:
                raise PaymentFailed(PaymentFailedReason.missing_payment_method)
            if (
                order.payment_processor_metadata.get("renewal") == "automatic"
                and subscription.organization.can_renew_subscriptions
                and subscription.status == SubscriptionStatus.active
                and not subscription.cancel_at_period_end
                and subscription.ended_at is None
            ):
                try:
                    token = await asaas_subscription_card_service.get_for_subscription(
                        session,
                        subscription.id,
                        organization_id=order.organization_id,
                        customer_id=order.customer_id,
                    )
                except NotPermitted:
                    pass
                else:
                    async with self.acquire_payment_lock(session, order):
                        await asaas_subscription_card_service.queue_renewal(
                            session, order, token, PaymentTrigger.subscription_cycle
                        )
                    return
        if plan_change:
            raise PaymentFailed(PaymentFailedReason.missing_payment_method)
        order = await self.handle_payment_failure(session, order)
        await self._on_order_updated(session, order, OrderStatus.pending)

    async def settle_meter_cycle_order(
        self,
        session: AsyncSession,
        subscription: Subscription,
        *,
        cutoff: datetime | None = None,
        product: Product | None = None,
        period_start: datetime | None = None,
    ) -> Order | None:
        async with billing_entry_service.create_metered_order_items_from_pending(
            session,
            subscription,
            cutoff=cutoff,
            period_start=period_start,
        ) as items:
            if len(items) == 0:
                return None
            return await self._create_order(
                session,
                subscription,
                list(items),
                OrderBillingReasonInternal.subscription_meter_cycle,
                product=product,
            )

    async def create_trial_order(
        self,
        session: AsyncSession,
        subscription: Subscription,
        billing_reason: Literal[
            OrderBillingReasonInternal.subscription_create,
            OrderBillingReasonInternal.subscription_update,
        ],
        checkout: Checkout | None = None,
    ) -> Order:
        if not subscription.trialing:
            raise SubscriptionNotTrialing(subscription)
        assert subscription.trial_start is not None
        assert subscription.trial_end is not None

        product = subscription.product
        customer = subscription.customer

        items: list[OrderItem] = [
            OrderItem.from_trial(
                product, subscription.trial_start, subscription.trial_end
            )
        ]

        organization = subscription.organization
        invoice_number = await organization_service.get_next_invoice_number(
            session, organization, customer
        )

        repository = OrderRepository.from_session(session)
        order = await repository.create(
            Order(
                status=OrderStatus.paid,
                subtotal_amount=sum(item.amount for item in items),
                discount_amount=0,
                net_amount=0,
                currency=subscription.currency,
                billing_reason=billing_reason,
                billing_name=customer.billing_name,
                billing_address=customer.billing_address,
                invoice_number=invoice_number,
                organization=organization,
                customer=customer,
                product=product,
                discount=None,
                subscription=subscription,
                checkout=checkout,
                user_metadata=subscription.user_metadata,
                custom_field_data=subscription.custom_field_data,
                items=items,
            ),
            flush=True,
        )

        await self._on_order_created(session, order)

        return order

    @overload
    async def handle_on_session_payment(
        self,
        session: AsyncSession,
        order: Order,
        *,
        confirmation_token_id: str,
        payment_processor: PaymentProcessor,
        intent_type: Literal["payment", "setup"] = "payment",
        return_url: str | None = None,
    ) -> Order: ...

    @overload
    async def handle_on_session_payment(
        self,
        session: AsyncSession,
        order: Order,
        *,
        payment_method_id: uuid.UUID,
        intent_type: Literal["payment", "setup"] = "payment",
        return_url: str | None = None,
    ) -> Order: ...

    @overload
    async def handle_on_session_payment(
        self,
        session: AsyncSession,
        order: Order,
        *,
        shared_payment_token_id: str,
        intent_type: Literal["payment", "setup"] = "payment",
    ) -> Order: ...

    async def handle_on_session_payment(
        self,
        session: AsyncSession,
        order: Order,
        *,
        confirmation_token_id: str | None = None,
        payment_processor: PaymentProcessor | None = None,
        payment_method_id: uuid.UUID | None = None,
        shared_payment_token_id: str | None = None,
        intent_type: Literal["payment", "setup"] = "payment",
        return_url: str | None = None,
    ) -> Order:
        raise OrderNotEligibleForRetry(order)

    async def handle_payment(
        self, session: AsyncSession, order: Order, payment: Payment | None
    ) -> Order:
        # Idempotency: a charge.succeeded webhook can arrive after the
        # finalize-order endpoint already applied the success path inline.
        # In that case, the order is already paid and there's nothing to do.
        if order.stripe_invoice_id is None and order.status == OrderStatus.paid:
            return order

        # Stripe invoices may already have been marked as paid, so ignore the check
        if order.stripe_invoice_id is None and order.status != OrderStatus.pending:
            raise OrderNotPending(order)

        if order.due_amount > 0 and (
            payment is None
            or not payment.is_succeeded
            or payment.order_id != order.id
            or payment.organization_id != order.organization_id
            or payment.amount != order.due_amount
            or payment.currency != order.currency
            or (
                order.payment_processor_metadata.get("processor")
                in {"asaas", "abacatepay", "mercadopago"}
                or payment.processor
                in {
                    PaymentProcessor.asaas,
                    PaymentProcessor.abacatepay,
                    PaymentProcessor.mercadopago,
                }
            )
            and order.payment_processor_metadata.get("processor") != payment.processor
        ):
            raise NotPermitted("Payment does not match this order.")
        previous_status = order.status
        update_dict: dict[str, Any] = {}

        if order.status == OrderStatus.pending:
            if order.stripe_invoice_id is None:
                order = await self._assign_invoice_number(session, order)
            update_dict["status"] = OrderStatus.paid

        # Clear retry attempt date on successful payment
        if order.next_payment_attempt_at is not None:
            update_dict["next_payment_attempt_at"] = None

        # Clear payment lock on successful payment
        if order.payment_lock_acquired_at is not None:
            log.info(
                "Clearing payment lock on order due to successful payment",
                order_id=order.id,
            )
            update_dict["payment_lock_acquired_at"] = None

        if "intent_next_action_type" in order.payment_processor_metadata:
            update_dict["payment_processor_metadata"] = {
                key: value
                for key, value in order.payment_processor_metadata.items()
                if key != "intent_next_action_type"
            }

        repository = OrderRepository.from_session(session)
        order = await repository.update(order, update_dict=update_dict, flush=True)

        if previous_status == OrderStatus.pending and order.subscription is not None:
            subscription_repository = SubscriptionRepository.from_session(session)
            after_trial = (
                order.billing_reason
                == OrderBillingReasonInternal.subscription_cycle_after_trial
            )
            locked_subscription = await subscription_repository.get_by_id(
                order.subscription.id,
                options=subscription_repository.get_eager_options()
                if after_trial
                else (),
                for_update=True,
            )
            assert locked_subscription is not None
            if (
                after_trial
                and locked_subscription.status == SubscriptionStatus.trial_ended
            ):
                async with SubscriptionUpdateContext(
                    session, locked_subscription, subscription_service
                ) as ctx:
                    order.subscription = (
                        await subscription_service.reactivate_ended_trial(
                            session, ctx, locked_subscription, order=order
                        )
                    )
            elif (
                locked_subscription.status == SubscriptionStatus.past_due
                and await repository.count_dunning_by_subscription(
                    locked_subscription.id
                )
                == 0
            ):
                order.subscription = await subscription_service.mark_active(
                    session, locked_subscription
                )

        if update_dict:
            await self._on_order_updated(session, order, previous_status)

        return order

    async def send_admin_notification(
        self, session: AsyncSession, organization: Organization, order: Order
    ) -> None:
        if organization.sandbox_of_id is not None:
            return
        product = order.product

        if product is None:
            return

        product_image_url: str | None = None
        try:
            if product.product_medias and len(product.product_medias) > 0:
                first_media = product.product_medias[0].file
                product_image_url = S3_SERVICES[first_media.service].get_public_url(
                    first_media.path
                )
        except Exception:
            log.exception(
                "Failed to get product image for admin notification",
                order_id=order.id,
            )

        billing_address = order.billing_address
        customer = order.customer

        await notifications_service.send_to_org_members(
            session,
            org_id=organization.id,
            notif=PartialNotification(
                type=NotificationType.maintainer_new_product_sale,
                payload=MaintainerNewProductSaleNotificationPayload(
                    customer_email=customer.email,
                    customer_name=customer.display_name,
                    billing_address_country=billing_address.country
                    if billing_address
                    else None,
                    billing_address_city=billing_address.city
                    if billing_address
                    else None,
                    billing_address_line1=billing_address.line1
                    if billing_address
                    else None,
                    product_name=product.name,
                    product_price_amount=order.net_amount,
                    product_image_url=product_image_url,
                    order_id=str(order.id),
                    order_date=order.created_at.isoformat(),
                    organization_name=organization.display_name,
                    organization_slug=organization.dashboard_slug,
                    billing_reason=order.billing_reason,
                    currency=order.currency,
                ),
            ),
        )

    async def send_subscription_renewal_notification(
        self, session: AsyncSession, order: Order
    ) -> None:
        if order.organization.sandbox_of_id is not None:
            return
        product = order.product
        subscription = order.subscription

        if product is None or subscription is None:
            return

        organization = order.organization
        customer = order.customer

        if (
            order.billing_reason
            == OrderBillingReasonInternal.subscription_cycle_after_trial
        ):
            await subscription_service.send_new_subscription_notification(
                session, subscription, product=product, organization=organization
            )
            return

        await notifications_service.send_to_org_members(
            session,
            org_id=organization.id,
            is_free_product=all(price.is_free for price in subscription.prices),
            notif=PartialNotification(
                type=NotificationType.maintainer_subscription_renewal,
                payload=MaintainerSubscriptionRenewalNotificationPayload(
                    customer_email=customer.email,
                    customer_name=customer.display_name,
                    product_name=product.name,
                    product_price_amount=order.net_amount,
                    organization_slug=organization.dashboard_slug,
                    subscription_id=str(subscription.id),
                    recurring_interval=subscription.recurring_interval,
                    recurring_interval_count=subscription.recurring_interval_count,
                    currency=order.currency,
                ),
            ),
        )

    async def send_confirmation_email(
        self, session: AsyncSession, order: Order
    ) -> None:
        organization_repository = OrganizationRepository.from_session(session)
        organization = await organization_repository.get_by_customer(order.customer_id)

        template_name: Literal[
            "order_confirmation",
            "subscription_confirmation",
            "subscription_cycled",
            "subscription_cycled_after_trial",
            "subscription_final_invoice",
            "subscription_updated",
            "subscription_usage_invoice",
        ]
        subject_template: str

        match order.billing_reason:
            case OrderBillingReasonInternal.purchase:
                template_name = "order_confirmation"
                subject_template = "Your {description} order confirmation"
            case OrderBillingReasonInternal.subscription_create:
                template_name = "subscription_confirmation"
                subject_template = "Your {description} subscription"
            case OrderBillingReasonInternal.subscription_cycle:
                template_name = "subscription_cycled"
                subject_template = "Your {description} subscription has been renewed"
            case OrderBillingReasonInternal.subscription_cycle_after_trial:
                template_name = "subscription_cycled_after_trial"
                subject_template = "Your {description} subscription is now active"
            case OrderBillingReasonInternal.subscription_cancel:
                template_name = "subscription_final_invoice"
                subject_template = "Your {description} final invoice"
            case OrderBillingReasonInternal.subscription_update:
                template_name = "subscription_updated"
                subject_template = "Your subscription has changed to {description}"
            case OrderBillingReasonInternal.subscription_meter_cycle:
                template_name = "subscription_usage_invoice"
                subject_template = "Your {description} usage invoice"

        # Final and usage invoices use the same email setting as subscription_cycled
        email_setting_name: Literal[
            "order_confirmation",
            "subscription_confirmation",
            "subscription_cycled",
            "subscription_cycled_after_trial",
            "subscription_updated",
        ]
        match template_name:
            case "subscription_final_invoice" | "subscription_usage_invoice":
                email_setting_name = "subscription_cycled"
            case _:
                email_setting_name = template_name
        if not organization.customer_email_settings[email_setting_name]:
            return

        # Skip subscription cycle emails for completely free subscriptions
        if order.billing_reason in (
            OrderBillingReasonInternal.subscription_cycle,
            OrderBillingReasonInternal.subscription_cycle_after_trial,
            OrderBillingReasonInternal.subscription_cancel,
        ):
            subscription = order.subscription
            if subscription is not None:
                is_free_product_price = all(
                    spp.product_price.is_free
                    for spp in subscription.subscription_product_prices
                )
                if is_free_product_price:
                    return

        # Skip usage invoices fully covered by meter credits. The subtotal is
        # net of credits but not of discounts, which still warrant an invoice.
        if (
            order.billing_reason == OrderBillingReasonInternal.subscription_meter_cycle
            and order.subtotal_amount == 0
        ):
            return

        product = order.product
        customer = order.customer
        subscription = order.subscription

        recipients = await customer_service.get_email_recipients(session, customer)
        if not recipients:
            return

        subject = subject_template.format(description=order.description)

        # Generate invoice to attach to the email
        invoice_path: str | None = None
        if order.billing_name is not None and order.billing_address is not None:
            order = await self.generate_invoice(session, order)
            invoice_path = order.invoice_path
        else:
            log.warning(
                "Cannot generate invoice, missing billing info", order_id=order.id
            )

        attachments: list[Attachment] = []
        if invoice_path is not None:
            invoice = await self.get_order_invoice(order)
            attachments = [
                {"remote_url": invoice.url, "filename": order.invoice_filename}
            ]

        override_url = settings.get_customer_portal_url_override(
            str(organization.id), str(product.id) if product is not None else None
        )
        resource_id = (
            order.id if template_name == "order_confirmation" else order.subscription_id
        )
        for recipient_email in recipients:
            if override_url is not None:
                url = f"{override_url}?{urlencode({'email': recipient_email})}"
            else:
                url = await customer_service.create_portal_url_for_recipient(
                    session,
                    customer,
                    recipient_email,
                    organization=organization,
                    resource_id=resource_id,
                )
            props: dict[str, Any] = {
                "email": recipient_email,
                "organization": organization,
                "product": product,
                "order": order,
                "subscription": subscription,
                "url": url,
            }
            if (
                subscription is not None
                and template_name == "subscription_confirmation"
                and subscription.discount is not None
                and subscription.discount.duration != DiscountDuration.forever
            ):
                props["regular_amount"] = sum(
                    spp.amount for spp in subscription.subscription_product_prices
                )
            email = EmailAdapter.validate_python(
                {
                    "template": template_name,
                    "props": props,
                }
            )

            enqueue_email_template(
                email,
                **organization.email_from_reply,
                to_email_addr=recipient_email,
                subject=subject,
                attachments=attachments,
            )

    async def update_product_benefits_grants(
        self, session: AsyncSession, product: Product
    ) -> None:
        # Skip seat-based orders - benefits are granted when seats are claimed
        base_statement = (
            select(Order)
            .join(Order.customer)
            .where(
                Order.product_id == product.id,
                Order.paid,
                ~Order.is_deleted,
                Order.subscription_id.is_(None),
                Order.seats.is_(None),
                ~Customer.is_deleted,
                ~order_benefits_revoked_clause(Order.id),
            )
            .options(joinedload(Order.customer))
        )

        count_result = await session.execute(
            base_statement.with_only_columns(func.count())
        )
        total_count = count_result.scalar_one()
        calculate_delay = make_bulk_job_delay_calculator(total_count)

        orders = await session.stream_scalars(
            base_statement,
            execution_options={"yield_per": settings.DATABASE_STREAM_YIELD_PER},
        )
        index = 0
        async for order in orders:
            enqueue_job(
                "benefit.enqueue_benefits_grants",
                task="grant",
                customer_id=order.customer_id,
                product_id=product.id,
                order_id=order.id,
                delay=calculate_delay(index),
            )
            index += 1

    async def update_refunds(
        self,
        session: AsyncSession,
        order: Order,
        *,
        refunded_amount: int,
    ) -> Order:
        repository = OrderRepository.from_session(session)
        order.update_refunds(refunded_amount)
        fiscal_billing.review_order(order, "refund")
        order = await repository.update(order)
        await self.send_webhook(session, order, WebhookEventType.order_updated)
        return order

    async def send_webhook(
        self,
        session: AsyncSession,
        order: Order,
        event_type: Literal[
            WebhookEventType.order_created,
            WebhookEventType.order_updated,
            WebhookEventType.order_paid,
        ],
    ) -> None:
        await session.refresh(order.customer, {"organization"})
        if order.product is not None:
            await session.refresh(order.product, {"prices"})

        # Refresh order items with their product_price.product relationship loaded
        # This is needed for webhook serialization which accesses `legacy_product_price.product`
        for item in order.items:
            if item.product_price:
                await session.refresh(item.product_price, {"product"})

        organization = order.organization
        await webhook_service.send(session, organization, event_type, order)

    async def void(self, session: AsyncSession, order: Order) -> Order:
        """Mark an order as void, indicating payment cannot be recovered."""
        if order.payment_lock_acquired_at is not None:
            raise PaymentAlreadyInProgress(order)
        if order.status != OrderStatus.pending:
            raise OrderNotPending(order)

        previous_status = order.status

        repository = OrderRepository.from_session(session)
        order = await repository.update(
            order,
            update_dict={"status": OrderStatus.void, "next_payment_attempt_at": None},
        )

        await event_service.create_event(
            session,
            build_system_event(
                SystemEvent.order_voided,
                customer=order.customer,
                organization=order.organization,
                metadata={
                    "order_id": str(order.id),
                    "amount": order.total_amount,
                    "currency": order.currency,
                },
            ),
        )
        await self._on_order_updated(session, order, previous_status=previous_status)

        return order

    async def unvoid(self, session: AsyncSession, order: Order) -> Order:
        """Return a void order to pending without scheduling a payment retry."""
        if order.status != OrderStatus.void:
            raise OrderNotVoid(order)

        previous_status = order.status

        repository = OrderRepository.from_session(session)
        order = await repository.update(
            order,
            update_dict={
                "status": OrderStatus.pending,
                "next_payment_attempt_at": None,
            },
        )

        await event_service.create_event(
            session,
            build_system_event(
                SystemEvent.order_unvoided,
                customer=order.customer,
                organization=order.organization,
                metadata={
                    "order_id": str(order.id),
                    "amount": order.total_amount,
                    "currency": order.currency,
                },
            ),
        )
        await self._on_order_updated(session, order, previous_status=previous_status)

        return order

    async def void_pending_orders_for_subscription(
        self, session: AsyncSession, subscription: Subscription
    ) -> Sequence[Order]:
        """Void all pending orders for a specific subscription."""
        repository = OrderRepository.from_session(session)
        pending_orders = await repository.get_pending_orders_for_subscription(
            subscription.id, options=repository.get_eager_options()
        )

        voided_orders: list[Order] = []
        for order in pending_orders:
            voided_order = await self.void(session, order)
            voided_orders.append(voided_order)

        return voided_orders

    async def _on_order_created(self, session: AsyncSession, order: Order) -> None:
        if not order.paid:
            await fiscal_billing.capture(session, order)
        enqueue_job("order.created", order.id)
        await self.send_webhook(session, order, WebhookEventType.order_created)

        if order.paid:
            await self._on_order_updated(
                session,
                order,
                OrderStatus.pending,  # Pretend the previous status was pending to trigger the paid event
            )

        # Notify checkout channel that an order has been created from it
        if order.checkout:
            await publish_checkout_event(
                order.checkout.client_secret, CheckoutEvent.order_created
            )

    async def _on_order_updated(
        self, session: AsyncSession, order: Order, previous_status: OrderStatus
    ) -> None:
        if order.status == OrderStatus.void:
            fiscal_billing.review_order(order, "void")
        await self.send_webhook(session, order, WebhookEventType.order_updated)

        became_paid = (
            order.status == OrderStatus.paid and previous_status != OrderStatus.paid
        )
        if became_paid:
            await self._on_order_paid(session, order)

    async def _on_order_paid(self, session: AsyncSession, order: Order) -> None:
        assert order.paid
        await fiscal_billing.capture(session, order)

        enqueue_job("order.confirmation_email", order.id)

        await receipt_service.allocate(session, order)

        await self.send_webhook(session, order, WebhookEventType.order_paid)

        metadata = OrderPaidMetadata(
            order_id=str(order.id),
            product_id=str(order.product_id),
            billing_type=order.product.billing_type.value
            if order.product
            else "one_time",
            amount=order.total_amount,
            currency=order.currency,
            net_amount=order.net_amount,
            discount_amount=order.discount_amount,
        )
        if order.discount_id is not None:
            metadata["discount_id"] = str(order.discount_id)
        if order.subscription_id is not None:
            metadata["subscription_id"] = str(order.subscription_id)
            subscription = order.subscription
            if subscription is not None:
                metadata["recurring_interval"] = subscription.recurring_interval.value
                metadata["recurring_interval_count"] = (
                    subscription.recurring_interval_count
                )

        await event_service.create_event(
            session,
            build_system_event(
                SystemEvent.order_paid,
                customer=order.customer,
                organization=order.organization,
                metadata=metadata,
            ),
        )

        if order.subscription_id is not None and order.billing_reason in (
            OrderBillingReasonInternal.subscription_cycle,
            OrderBillingReasonInternal.subscription_cycle_after_trial,
        ):
            enqueue_job(
                "benefit.enqueue_benefit_grant_cycles",
                subscription_id=order.subscription_id,
            )
            enqueue_job("order.subscription_renewal_notification", order.id)

        if order.subscription_id is None and order.product_id is not None:
            # Key the decision off the seats actually purchased on this order, not
            # the product's price catalog: a product may compose a fixed price with
            # a seat price, so only `order.seats` reflects whether seats were really
            # bought. Seat-based orders grant benefits when seats are claimed.
            if order.seats is None:
                enqueue_job(
                    "benefit.enqueue_benefits_grants",
                    task="grant",
                    customer_id=order.customer_id,
                    product_id=order.product_id,
                    order_id=order.id,
                )
            enqueue_job("order.admin_notification", order.id)

    async def get_dunning_retries_remaining(
        self, session: AsyncReadSession, order: Order
    ) -> int:
        """Return the automatic retry budget, including the scheduled attempt."""
        subscription = order.subscription
        if (
            order.next_payment_attempt_at is None
            or order.status != OrderStatus.pending
            or subscription is None
            or subscription.status == SubscriptionStatus.canceled
        ):
            return 0

        payment_repository = PaymentRepository.from_session(session)
        failed_attempts = await payment_repository.count_failed_payments_for_order(
            order.id
        )
        if order.billing_reason != OrderBillingReasonInternal.subscription_meter_cycle:
            # Use the stored schedule, not the clock: a due retry is still outstanding.
            # This also accounts for retries without a payment method or Payment row.
            failed_attempts = max(
                failed_attempts,
                self._scheduled_dunning_attempts(
                    subscription.past_due_at, order.next_payment_attempt_at
                )
                - 1,
            )

        return max(
            0, len(settings.DUNNING_RETRY_INTERVALS) + 1 - max(1, failed_attempts)
        )

    async def handle_payment_failure(
        self, session: AsyncSession, order: Order, *, skip_dunning: bool = False
    ) -> Order:
        """Handle payment failure for an order, initiating dunning if necessary.

        Args:
            session: Database session
            order: The order that failed payment
            skip_dunning: If True, skip dunning progression (e.g., for manual retries
                where the user can try again without advancing the dunning state machine)
        """
        # Clear payment lock on failure
        if order.payment_lock_acquired_at is not None:
            log.info(
                "Clearing payment lock on order due to payment failure",
                order_id=order.id,
            )
            repository = OrderRepository.from_session(session)
            order = await repository.release_payment_lock(order)

        # Don't process payment failure if the order is already paid
        if order.status == OrderStatus.paid:
            log.warning(
                "Ignoring payment failure for already paid order",
                order_id=order.id,
            )
            return order

        # Failing attempt to pay a draft order, revert to draft
        if order.status == OrderStatus.pending and order.invoice_number is None:
            return await self._revert_to_draft(session, order)

        # Skip dunning for manual retries - user can retry again
        if skip_dunning:
            log.info(
                "Skipping dunning progression for manual retry failure",
                order_id=order.id,
            )
            return order

        # A failed meter-cycle charge must not escalate the subscription (past_due
        # or revoke) — a small overage can't cancel a prepaid plan; dun it retry-only.
        if order.billing_reason == OrderBillingReasonInternal.subscription_meter_cycle:
            return await self._handle_meter_cycle_dunning_attempt(session, order)

        if order.subscription is None:
            return order

        if order.next_payment_attempt_at is None:
            return await self._handle_first_dunning_attempt(session, order)

        return await self._handle_consecutive_dunning_attempts(session, order)

    async def _handle_first_dunning_attempt(
        self, session: AsyncSession, order: Order
    ) -> Order:
        """Handle the first dunning attempt for an order, setting the next payment
        attempt date and marking the subscription as past due.
        """
        # Don't schedule retries for void orders
        if order.is_void:
            log.info(
                "Ignoring first dunning attempt for void order",
                order_id=order.id,
            )
            repository = OrderRepository.from_session(session)
            return await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

        assert order.subscription is not None
        subscription = order.subscription

        # Subscription already terminated — don't progress dunning or
        # overwrite its terminal status.
        if subscription.ended_at is not None:
            log.info(
                "Ignoring first dunning attempt for ended subscription",
                order_id=order.id,
                subscription_id=subscription.id,
            )
            repository = OrderRepository.from_session(session)
            return await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

        # Mark subscription as past_due first so past_due_deadline is available
        await subscription_service.mark_past_due(session, subscription)

        payment_repository = PaymentRepository.from_session(session)
        latest_payment = await payment_repository.get_latest_for_order(order.id)

        if order.payment_processor_metadata.get("processor") in {
            "asaas",
            "abacatepay",
            "mercadopago",
        }:
            next_retry_date = subscription.past_due_deadline
        elif latest_payment is not None and latest_payment.is_non_recoverable:
            log.info(
                "Non-recoverable decline code detected, "
                "scheduling retry at past_due_deadline",
                order_id=order.id,
                decline_reason=latest_payment.decline_reason,
            )
            # Immediately schedule retry at past_due_deadline for non-recoverable decline codes.
            # The next dunning attempt will then move this subscription from
            # past_due to revoked in the same vein as if all payment attempts failed.
            # This ensures the same behavior as dunning retries, we just don't retry
            # for payment methods that will just fail again.
            next_retry_date = subscription.past_due_deadline
        else:
            next_retry_date = utc_now() + settings.DUNNING_RETRY_INTERVALS[0]

        repository = OrderRepository.from_session(session)
        order = await repository.update(
            order, update_dict={"next_payment_attempt_at": next_retry_date}
        )

        # Re-enqueue benefit revocation to check if grace period has expired
        # We might end up here in the event that a user goes via the subscription product
        # update flow, so we need to ensure that they don't get benefits they shouldn't have.
        await subscription_service.enqueue_benefits_grants(session, subscription)

        return order

    async def _handle_consecutive_dunning_attempts(
        self, session: AsyncSession, order: Order
    ) -> Order:
        """Handle consecutive dunning attempts for an order."""
        repository = OrderRepository.from_session(session)

        payment_repository = PaymentRepository.from_session(session)
        failed_attempts = await payment_repository.count_failed_payments_for_order(
            order.id
        )

        now = utc_now()
        subscription = order.subscription
        # A retry with no payment method attempts no charge and leaves no
        # Payment row, so the schedule is the floor for the attempt count.
        if subscription is not None:
            failed_attempts = max(
                failed_attempts,
                self._scheduled_dunning_attempts(subscription.past_due_at, now),
            )

        # failed_attempts includes the current failure (upserted by the Stripe
        # webhook handler before we get here) and the initial cycle failure
        # which _handle_first_dunning_attempt already paired with intervals[0].
        if (
            failed_attempts > len(settings.DUNNING_RETRY_INTERVALS)
            or (
                subscription is not None
                and subscription.past_due_deadline
                and subscription.past_due_deadline < now
            )
            or order.is_void
        ):
            # No more retries: clear retry date and revoke the subscription
            order = await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

            if subscription is not None and subscription.can_cancel(immediately=True):
                async with SubscriptionUpdateContext(
                    session, subscription, subscription_service
                ) as ctx:
                    await subscription_service.revoke(session, ctx, subscription)

            return order

        # Schedule next retry using the appropriate interval
        next_interval = settings.DUNNING_RETRY_INTERVALS[failed_attempts - 1]
        next_retry_date = now + next_interval

        order = await repository.update(
            order, update_dict={"next_payment_attempt_at": next_retry_date}
        )

        # Re-enqueue benefit revocation to check if grace period has expired
        subscription = order.subscription
        if subscription is not None:
            await subscription_service.enqueue_benefits_grants(session, subscription)

        return order

    def _scheduled_dunning_attempts(
        self, dunning_started_at: datetime | None, now: datetime
    ) -> int:
        """Counts the initial failure, like `count_failed_payments_for_order`."""
        if dunning_started_at is None:
            return 1
        elapsed = now - dunning_started_at
        return 1 + sum(
            1
            for retry_offset in itertools.accumulate(settings.DUNNING_RETRY_INTERVALS)
            if elapsed >= retry_offset
        )

    async def _handle_meter_cycle_dunning_attempt(
        self, session: AsyncSession, order: Order
    ) -> Order:
        """Reschedule payment on the dunning intervals without touching the
        subscription; void once retries are exhausted."""
        repository = OrderRepository.from_session(session)

        if order.is_void:
            return await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

        payment_repository = PaymentRepository.from_session(session)
        now = utc_now()
        # A failure without a payment method leaves no Payment row, so the
        # schedule is the floor for the attempt count, as for subscriptions.
        failed_attempts = max(
            await payment_repository.count_failed_payments_for_order(order.id),
            self._scheduled_dunning_attempts(order.created_at, now),
        )
        # Mirrors subscription.past_due_deadline, anchored on the order since a
        # meter-cycle failure doesn't mark the subscription past_due.
        dunning_deadline = (
            order.created_at
            + sum(settings.DUNNING_RETRY_INTERVALS, timedelta())
            + timedelta(minutes=1)
        )

        # failed_attempts includes this failure, so > len(intervals) means retries
        # are exhausted. Void via the canonical path to notify the merchant
        # (order_voided event + order.updated webhook).
        if (
            failed_attempts > len(settings.DUNNING_RETRY_INTERVALS)
            or dunning_deadline < now
        ):
            return await self.void(session, order)

        if order.next_payment_attempt_at is None:
            latest_payment = await payment_repository.get_latest_for_order(order.id)
            if latest_payment is not None and latest_payment.is_non_recoverable:
                log.info(
                    "Non-recoverable decline code detected, "
                    "scheduling meter-cycle retry at dunning deadline",
                    order_id=order.id,
                    decline_reason=latest_payment.decline_reason,
                )
                # Same as _handle_first_dunning_attempt: skip the intermediate
                # retries and let the attempt at the deadline void the order.
                return await repository.update(
                    order, update_dict={"next_payment_attempt_at": dunning_deadline}
                )

        next_interval = settings.DUNNING_RETRY_INTERVALS[max(failed_attempts - 1, 0)]
        return await repository.update(
            order,
            update_dict={"next_payment_attempt_at": now + next_interval},
        )

    async def process_dunning_order(self, session: AsyncSession, order: Order) -> Order:
        """Process a single order due for dunning payment retry."""
        # Defensive: capability may have flipped off after the cron picked
        # this order up. The repository filter normally prevents this.
        if not order.organization.can_renew_subscriptions:
            log.info(
                "Subscription renewals disabled, skipping dunning",
                order_id=order.id,
                organization_id=order.organization_id,
            )
            return order

        if order.is_void:
            log.info(
                "Order is void, skipping dunning",
                order_id=order.id,
            )
            repository = OrderRepository.from_session(session)
            return await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

        if order.subscription is None:
            log.warning(
                "Order has no subscription, skipping dunning",
                order_id=order.id,
            )
            return order

        if order.subscription.status == SubscriptionStatus.canceled:
            log.info(
                "Order subscription is cancelled, removing order from dunning process",
                order_id=order.id,
                subscription_id=order.subscription.id,
            )

            repository = OrderRepository.from_session(session)
            return await repository.update(
                order, update_dict={"next_payment_attempt_at": None}
            )

        if order.payment_processor_metadata.get("processor") in {
            "asaas",
            "abacatepay",
            "mercadopago",
        }:
            if order.payment_lock_acquired_at is not None:
                return order
            deadline = order.subscription.past_due_deadline
            if deadline is None or utc_now() <= deadline:
                return order
            return await self.handle_payment_failure(session, order)

        # Old schedules have no merchant-scoped mandate. Do not retry them indefinitely.
        log.warning("Dunning requires a direct payment connection", order_id=order.id)
        return await OrderRepository.from_session(session).update(
            order, update_dict={"next_payment_attempt_at": None}
        )


order = OrderService()
