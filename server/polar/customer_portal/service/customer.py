from collections.abc import Sequence
from uuid import UUID

import structlog
from pydantic import MISSING
from sqlalchemy.orm import joinedload

from polar.auth.models import AuthSubject, Customer, Member
from polar.checkout import ip_geolocation
from polar.customer.repository import CustomerRepository
from polar.exceptions import PolarError, PolarRequestValidationError
from polar.kit.pagination import PaginationParams
from polar.models import Customer as CustomerModel
from polar.models import PaymentMethod, Subscription
from polar.payment_method.repository import PaymentMethodRepository
from polar.payment_method.service import payment_method as payment_method_service
from polar.postgres import AsyncSession
from polar.subscription.repository import SubscriptionRepository
from polar.subscription.service import subscription as subscription_service

from ..repository.payment_method import CustomerPaymentMethodRepository
from ..schemas.customer import (
    CustomerPaymentMethodConfirm,
    CustomerPaymentMethodCreate,
    CustomerPaymentMethodCreateResponse,
    CustomerPortalCustomerUpdate,
)

log = structlog.get_logger()


class CustomerError(PolarError): ...


class CustomerNotReady(CustomerError):
    def __init__(self, customer: CustomerModel) -> None:
        self.customer = customer
        super().__init__("Customer is not ready for this operation.", 403)


class PaymentMethodSetupFailed(CustomerError):
    def __init__(self, error_message: str | None) -> None:
        self.error_message = error_message
        detail = (
            f"Could not add this payment method{f': {error_message}' if error_message else '.'} "
            "Please try again with a different card."
        )
        super().__init__(detail, 400)


class CustomerService:
    async def update(
        self,
        session: AsyncSession,
        customer: CustomerModel,
        customer_update: CustomerPortalCustomerUpdate,
    ) -> CustomerModel:
        previous_billing_country = (
            customer.billing_address.country
            if customer.billing_address is not None
            else None
        )

        if isinstance(customer_update.billing_name, str):
            customer.billing_name = customer_update.billing_name

        if customer_update.billing_address is not MISSING:
            customer.billing_address = customer_update.billing_address

        new_default_payment_method: PaymentMethod | None = None
        if customer_update.default_payment_method_id is not MISSING:
            payment_method_repository = PaymentMethodRepository.from_session(session)
            new_default_payment_method = (
                await payment_method_repository.get_by_id_and_customer(
                    customer_update.default_payment_method_id, customer.id
                )
            )
            if (
                new_default_payment_method is None
                or not new_default_payment_method.is_customer_reusable
            ):
                raise PolarRequestValidationError(
                    [
                        {
                            "type": "invalid",
                            "loc": ("body", "default_payment_method_id"),
                            "msg": "Payment method not found.",
                            "input": str(customer_update.default_payment_method_id),
                        }
                    ]
                )

        repository = CustomerRepository.from_session(session)
        customer = await repository.update(
            customer,
            update_dict=customer_update.model_dump(
                exclude_unset=True,
                exclude={
                    "billing_name",
                    "billing_address",
                    "default_payment_method_id",
                },
            ),
        )

        if new_default_payment_method is not None:
            customer = await repository.update(
                customer,
                update_dict={"default_payment_method": new_default_payment_method},
            )

        if new_default_payment_method is not None:
            await subscription_service.update_payment_method_from_new_default(
                session, customer, new_default_payment_method
            )

        await self._log_unconfirmed_billing_country(
            session, customer, previous_billing_country
        )

        return customer

    async def _log_unconfirmed_billing_country(
        self,
        session: AsyncSession,
        customer: CustomerModel,
        previous_billing_country: str | None,
    ) -> None:
        billing_address = customer.billing_address
        if (
            billing_address is None
            or billing_address.country == previous_billing_country
        ):
            return

        subscriptions = await SubscriptionRepository.from_session(
            session
        ).list_payable_by_customer(
            customer.id, options=(joinedload(Subscription.checkout),)
        )
        if not subscriptions:
            return

        payment_methods = await PaymentMethodRepository.from_session(
            session
        ).list_by_customer(customer.id)
        country_by_payment_method_id: dict[UUID | None, str | None] = {
            payment_method.id: payment_method.country
            for payment_method in payment_methods
        }
        countries_by_subscription = [
            (
                (subscription.checkout.customer_signals or {}).get("ip_country")
                if subscription.checkout is not None
                else None,
                country_by_payment_method_id.get(
                    subscription.payment_method_id or customer.default_payment_method_id
                ),
            )
            for subscription in subscriptions
        ]
        matching_countries = ip_geolocation.get_matching_countries(
            billing_address.country
        )
        unconfirmed_countries = [
            countries
            for countries in countries_by_subscription
            if matching_countries.isdisjoint(countries)
        ]
        if not unconfirmed_countries:
            return

        checkout_ip_countries = sorted(
            {ip_country for ip_country, _ in unconfirmed_countries if ip_country}
        )
        payment_method_countries = sorted(
            {country for _, country in unconfirmed_countries if country}
        )
        # Shadow mode: measure how often this triggers before blocking on it.
        log.info(
            "customer_portal.billing_country_mismatch"
            if checkout_ip_countries or payment_method_countries
            else "customer_portal.billing_country_unverified",
            customer_id=str(customer.id),
            organization_id=str(customer.organization_id),
            checkout_ip_countries=checkout_ip_countries,
            payment_method_countries=payment_method_countries,
            unconfirmed_subscription_count=len(unconfirmed_countries),
            billing_country=billing_address.country,
            previous_billing_country=previous_billing_country,
        )

    async def list_payment_methods(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Customer | Member],
        *,
        pagination: PaginationParams,
    ) -> tuple[Sequence[PaymentMethod], int]:
        repository = CustomerPaymentMethodRepository.from_session(session)
        statement = repository.get_readable_statement(auth_subject).order_by(
            PaymentMethod.created_at.desc()
        )
        return await repository.paginate(
            statement, limit=pagination.limit, page=pagination.page
        )

    async def get_payment_method(
        self,
        session: AsyncSession,
        auth_subject: AuthSubject[Customer | Member],
        id: UUID,
    ) -> PaymentMethod | None:
        repository = CustomerPaymentMethodRepository.from_session(session)
        statement = repository.get_readable_statement(auth_subject).where(
            PaymentMethod.id == id
        )
        return await repository.get_one_or_none(statement)

    async def add_payment_method(
        self,
        session: AsyncSession,
        customer: CustomerModel,
        payment_method_create: CustomerPaymentMethodCreate,
    ) -> CustomerPaymentMethodCreateResponse:
        raise CustomerNotReady(customer)

    async def confirm_payment_method(
        self,
        session: AsyncSession,
        customer: CustomerModel,
        payment_method_confirm: CustomerPaymentMethodConfirm,
    ) -> CustomerPaymentMethodCreateResponse:
        raise CustomerNotReady(customer)

    async def delete_payment_method(
        self, session: AsyncSession, payment_method: PaymentMethod
    ) -> None:
        await payment_method_service.delete(session, payment_method)


customer = CustomerService()
