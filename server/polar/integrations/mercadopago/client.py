import re
from datetime import timedelta
from decimal import Decimal
from uuid import UUID

import httpx2
from pydantic import BaseModel, ValidationError

from polar.exceptions import BadRequest, PolarError
from polar.kit.http import TLS13_CONTEXT

from .schemas import (
    Account,
    Attempt,
    CardToken,
    Chargeback,
    ChargebackTransaction,
    Credentials,
    Customer,
    CustomerConflict,
    CustomerResponse,
    Order,
    OrderFailure,
    OrderSearch,
    PaymentProfile,
    RecurringCard,
    RefundResponse,
    RefundTransaction,
    Seller,
)


class MercadoPagoError(PolarError):
    pass


class PaymentTypeNotAuthorized(MercadoPagoError):
    def __init__(self, request_id: str | None) -> None:
        self.request_id = request_id
        super().__init__(
            "Mercado Pago has not authorized this payment type for the application.",
            403,
        )


class UncertainPayment(MercadoPagoError):
    def __init__(self, order_id: str | None = None) -> None:
        self.order_id = order_id
        super().__init__("Mercado Pago payment requires reconciliation.", 502)


class RecurringPaymentUnavailable(MercadoPagoError):
    def __init__(self) -> None:
        super().__init__(
            "Mercado Pago automatic payment is not authorized or ready.", 409
        )


class MercadoPagoClient:
    def __init__(
        self,
        credentials: Credentials,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._credentials = credentials
        self._transport = transport
        self._verified = False

    @property
    def account(self) -> Account:
        return self._credentials.account

    async def verify_account(self) -> Account:
        self._verified = False
        key = self._credentials.access_token.get_secret_value()
        if not key.isascii() or not key.isprintable() or " " in key:
            raise BadRequest("Invalid Mercado Pago access token.")
        seller = await self._request(Seller, "/users/me")
        if (
            seller.id != self.account.seller_id
            or seller.site_id != "MLB"
            or ("test_user" in seller.tags) == self.account.live_mode
        ):
            raise BadRequest("Mercado Pago seller, site or environment mismatch.")
        self._verified = True
        return self.account

    async def _request[T: BaseModel](
        self,
        schema: type[T],
        path: str,
        *,
        body: dict[str, object] | None = None,
        params: dict[str, str] | None = None,
        key: UUID | None = None,
    ) -> T:
        if not self._verified and path != "/users/me":
            await self.verify_account()
        headers = {
            "Authorization": f"Bearer {self._credentials.access_token.get_secret_value()}",
        }
        if key is not None:
            headers["X-Idempotency-Key"] = str(key)
        if schema is Chargeback:
            headers["X-Caller-Id"] = self.account.seller_id
        try:
            async with httpx2.AsyncClient(
                base_url="https://api.mercadopago.com",
                verify=TLS13_CONTEXT,
                headers=headers,
                transport=self._transport,
                timeout=httpx2.Timeout(30, connect=5),
                follow_redirects=False,
            ) as client:
                response = await client.request(
                    "POST" if body is not None else "GET",
                    path,
                    params=params,
                    json=body,
                )
            if (
                schema is Order
                and body is not None
                and response.status_code in {402, 403}
            ):
                try:
                    failure = OrderFailure.model_validate_json(response.content)
                except ValidationError:
                    failure = None
                if response.status_code == 402:
                    raise UncertainPayment(
                        failure.data.id if failure and failure.data else None
                    )
                if failure and any(
                    e.code == "action_not_allowed" for e in failure.errors
                ):
                    raise PaymentTypeNotAuthorized(response.headers.get("x-request-id"))
            if response.status_code in {401, 403}:
                raise BadRequest(
                    "Mercado Pago rejected the credentials or permissions."
                )
            if response.status_code == 400 and schema is CustomerResponse:
                try:
                    existing = CustomerConflict.model_validate_json(response.content)
                except ValidationError:
                    raise BadRequest("Mercado Pago rejected the customer.") from None
                return schema.model_validate(existing)
            if response.status_code in {400, 422}:
                raise BadRequest("Mercado Pago rejected the request.")
            response.raise_for_status()
            return schema.model_validate_json(response.content)
        except httpx2.HTTPError, ValidationError:
            if schema in {Order, OrderSearch}:
                raise UncertainPayment() from None
            raise MercadoPagoError(
                "Cannot verify Mercado Pago response.", 502
            ) from None

    def _check_account(self, attempt: Attempt) -> None:
        if attempt.account != self.account or (
            attempt.recurring and attempt.recurring.customer.account != self.account
        ):
            raise BadRequest("Mercado Pago account mismatch.")

    def _require_consent(self, consent: bool) -> None:
        if not self._credentials.automatic_payments_enabled or consent is not True:
            raise RecurringPaymentUnavailable()

    async def create_customer(self, email: str, *, consent: bool) -> Customer:
        self._require_consent(consent)
        result = await self._request(
            CustomerResponse, "/v1/customers", body={"email": email}
        )
        customer = result.root
        if isinstance(customer, CustomerConflict):
            return Customer(account=self.account, id=customer.cause[0].customer_id)
        if customer.live_mode != self.account.live_mode:
            raise BadRequest("Mercado Pago customer environment mismatch.")
        return Customer(account=self.account, id=customer.id)

    async def charge(
        self, attempt: Attempt, card: CardToken, *, email: str, consent: bool = False
    ) -> Order:
        self._check_account(attempt)
        if card.payment_method_id != attempt.payment_method_id:
            raise BadRequest("Mercado Pago card brand mismatch.")
        payment: dict[str, object] = {
            "payment_method": {
                "id": card.payment_method_id,
                "type": "credit_card",
                "token": card.token.get_secret_value(),
                "installments": 1,
            },
        }
        payer = {"email": email}
        if recurring := attempt.recurring:
            self._require_consent(consent)
            if recurring.profile_id is not None:
                raise BadRequest("A saved profile cannot use a card token.")
            payer = {"customer_id": recurring.customer.id}
            payment["stored_credential"] = {
                "store_payment_method": True,
                "payment_initiator": "customer",
                "reason": "recurring",
                "first_payment": True,
            }
        return await self._submit(attempt, payer, payment)

    async def get_profile(self, card: RecurringCard) -> PaymentProfile:
        if card.customer.account != self.account or not card.profile_id:
            raise RecurringPaymentUnavailable()
        profile = await self._request(
            PaymentProfile,
            f"/v1/customers/{card.customer.id}/payment-profiles/{card.profile_id}",
        )
        if profile.id != card.profile_id:
            raise RecurringPaymentUnavailable()
        return profile

    async def charge_saved(self, attempt: Attempt, *, consent: bool) -> Order:
        self._check_account(attempt)
        self._require_consent(consent)
        recurring = attempt.recurring
        if not recurring:
            raise RecurringPaymentUnavailable()
        profile = await self.get_profile(recurring)
        if (
            profile.status != "READY"
            or profile.max_day_overdue
            or profile.sequence_control not in {None, "AUTO"}
            or len(profile.payment_methods) != 1
            or profile.payment_methods[0].type != "credit_card"
            or profile.payment_methods[0].status != "READY"
            or profile.payment_methods[0].id != attempt.payment_method_id
        ):
            raise RecurringPaymentUnavailable()
        return await self._submit(
            attempt,
            {"customer_id": recurring.customer.id},
            {
                "automatic_payments": {"payment_profile_id": profile.id},
                "stored_credential": {
                    "payment_initiator": "merchant",
                    "reason": "recurring",
                    "first_payment": False,
                },
            },
        )

    async def _submit(
        self, attempt: Attempt, payer: dict[str, str], payment: dict[str, object]
    ) -> Order:
        amount = str(attempt.total)
        try:
            order = await self._request(
                Order,
                "/v1/orders",
                key=attempt.id,
                body={
                    "type": "online",
                    "processing_mode": "automatic",
                    "external_reference": str(attempt.id),
                    "total_amount": amount,
                    "payer": payer,
                    "transactions": {"payments": [{"amount": amount, **payment}]},
                },
            )
        except UncertainPayment as exc:
            try:
                return await self.reconcile(attempt, order_id=exc.order_id)
            except PolarError:
                raise UncertainPayment(exc.order_id) from None
        return self._verify_order(attempt, order)

    async def reconcile(
        self, attempt: Attempt, *, order_id: str | None = None
    ) -> Order:
        self._check_account(attempt)
        if order_id is None:
            result = await self._request(
                OrderSearch,
                "/v1/orders",
                params={
                    "external_reference": str(attempt.id),
                    "begin_date": (
                        attempt.created_at - timedelta(minutes=5)
                    ).isoformat(),
                    "end_date": (attempt.created_at + timedelta(days=1)).isoformat(),
                    "page_size": "2",
                },
            )
            if result.paging.total != 1 or len(result.data) != 1:
                raise UncertainPayment()
            order_id = result.data[0].id
        order = await self.read_order(order_id)
        return self._verify_order(attempt, order)

    async def read_chargeback(self, entry: ChargebackTransaction) -> Chargeback:
        case = await self._request(Chargeback, f"/v1/chargebacks/{entry.case_id}")
        if (
            case.id != entry.case_id
            or case.live_mode != self.account.live_mode
            or entry.amount is not None
            and case.amount != entry.amount
        ):
            raise MercadoPagoError("Inconsistent Mercado Pago chargeback.", 502)
        return case

    async def refund(
        self, order: Order, refund_id: UUID, amount: int
    ) -> RefundTransaction:
        payment = order.transactions.payments[0]
        value = Decimal(amount).scaleb(-2)
        previous = {r.id for r in order.transactions.refunds}
        result = await self._request(
            RefundResponse,
            f"/v1/orders/{order.id}/refund",
            key=refund_id,
            body={"transactions": [{"id": payment.id, "amount": str(value)}]},
        )
        new = [r for r in result.transactions.refunds if r.id not in previous]
        if (
            result.id != order.id
            or len(new) != 1
            or new[0].transaction_id != payment.id
            or new[0].amount != value
        ):
            raise UncertainPayment(order.id)
        return new[0]

    async def read_order(self, order_id: str) -> Order:
        if not re.fullmatch(r"ORD[A-Z0-9]+", order_id):
            raise BadRequest("Invalid Mercado Pago order ID.")
        order = await self._request(Order, f"/v1/orders/{order_id}")
        if order.id != order_id:
            raise UncertainPayment()
        return order

    def _verify_order(self, attempt: Attempt, order: Order) -> Order:
        if (
            order.type != "online"
            or order.user_id != self.account.seller_id
            or order.integration_data.application_id != self.account.application_id
            or order.live_mode not in {None, self.account.live_mode}
            or order.country_code != "BRA"
            or order.currency != "BRL"
            or order.currency_id not in {None, "BRL"}
            or order.external_reference != str(attempt.id)
            or order.total_amount != attempt.total
        ):
            raise UncertainPayment()
        payment = order.transactions.payments[0]
        method = payment.payment_method
        if payment.amount != attempt.total:
            raise UncertainPayment()
        if method and (
            method.type != "credit_card" or method.id != attempt.payment_method_id
        ):
            raise UncertainPayment()
        recurring = attempt.recurring
        if (
            recurring
            and order.payer
            and order.payer.customer_id != recurring.customer.id
        ):
            raise UncertainPayment()
        if recurring and recurring.profile_id:
            if order.profile_id != recurring.profile_id:
                raise UncertainPayment()
        elif not method or (not recurring and order.profile_id):
            raise UncertainPayment()
        return order
