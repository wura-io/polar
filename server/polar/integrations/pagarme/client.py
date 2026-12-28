from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from pydantic import BaseModel, ValidationError

from polar.exceptions import BadRequest, PolarError
from polar.kit.http import TLS13_CONTEXT

from .reconciliation import Mismatch, verify_payment
from .schemas import (
    API_URL,
    Attempt,
    BillingAddress,
    Card,
    CardToken,
    Charge,
    Credentials,
    Customer,
    CustomerRef,
    HookList,
    Order,
    OrderList,
    OrderRef,
    Payment,
    SavedCard,
)
from .webhooks import Notification


class PagarmeError(PolarError):
    def __init__(self) -> None:
        super().__init__("Unable to verify the Pagar.me response.", 502)


class OutcomeUnknown(PolarError):
    def __init__(self, order: OrderRef | None = None) -> None:
        self.order = order
        super().__init__(
            "Reconcile the original Pagar.me attempt before retrying.", 409
        )


@asynccontextmanager
async def connect(
    credentials: Credentials, *, transport: httpx2.AsyncBaseTransport | None = None
) -> AsyncIterator[PagarmeClient]:
    async with httpx2.AsyncClient(
        base_url=API_URL,
        auth=(credentials.secret_key.get_secret_value(), ""),
        verify=TLS13_CONTEXT,
        timeout=15,
        follow_redirects=False,
        transport=transport,
    ) as http:
        client = PagarmeClient(http, credentials)
        hooks = await client._request("GET", "/hooks", HookList, params={"size": 1})
        if not hooks.data:
            raise BadRequest("A Pagar.me webhook is required to verify the account.")
        if hooks.data[0].account.id != credentials.account.id:
            raise Mismatch
        yield client


class PagarmeClient:
    def __init__(self, http: httpx2.AsyncClient, credentials: Credentials) -> None:
        self._http = http
        self._credentials = credentials

    async def _request[T: BaseModel](
        self,
        method: str,
        path: str,
        model: type[T],
        *,
        params: dict[str, str | int] | None = None,
        body: dict[str, object] | None = None,
        key: str | None = None,
    ) -> T:
        try:
            response = await self._http.request(
                method,
                path,
                params=params,
                json=body,
                headers={"Idempotency-Key": key} if key else None,
            )
            if response.status_code in (401, 403):
                raise BadRequest("Pagar.me rejected the credentials or permissions.")
            if response.status_code in (400, 412, 422):
                raise BadRequest("Pagar.me rejected the request.")
            response.raise_for_status()
            return model.model_validate_json(response.content)
        except httpx2.HTTPError, ValidationError:
            raise PagarmeError from None

    async def save_card(
        self, customer: CustomerRef, token: CardToken, address: BillingAddress
    ) -> SavedCard:
        card = await self._request(
            "POST",
            f"/customers/{customer.id}/cards",
            Card,
            body={
                "token": token.token.get_secret_value(),
                "billing_address": address.model_dump(exclude_none=True),
            },
        )
        if card.customer.id != customer.id:
            raise Mismatch
        return SavedCard(
            account=self._credentials.account, customer_id=customer.id, card_id=card.id
        )

    async def _check_card(self, saved: SavedCard) -> None:
        if saved.account != self._credentials.account:
            raise Mismatch
        path = f"/customers/{saved.customer_id}"
        customer = await self._request("GET", path, Customer)
        if customer.id != saved.customer_id:
            raise Mismatch
        if self._credentials.mode == "psp" and not customer.has_psp_details:
            raise BadRequest("Incomplete Pagar.me PSP customer details.")
        card = await self._request("GET", f"{path}/cards/{saved.card_id}", Card)
        if card.customer.id != saved.customer_id or card.id != saved.card_id:
            raise Mismatch

    async def submit(self, attempt: Attempt) -> Payment:
        """Submit a newly claimed attempt once. Redeliveries must use reconcile."""
        await self._check_card(attempt.card)
        code = str(attempt.id)
        credit_card: dict[str, object] = {
            "card_id": attempt.card.card_id,
            "installments": 1,
            "operation_type": "auth_and_capture",
            "auto_recovery": False,
        }
        if attempt.recurrence_cycle:
            credit_card["recurrence_cycle"] = attempt.recurrence_cycle
            credit_card["recurrence_model"] = "subscription"
        if attempt.origin:
            credit_card["payment_origin"] = {"charge_id": attempt.origin.charge_id}
        body = {
            "code": code,
            "closed": True,
            "customer_id": attempt.card.customer_id,
            "items": [
                {
                    "code": code,
                    "description": "Order",
                    "quantity": 1,
                    "amount": attempt.amount,
                }
            ],
            "payments": [{"payment_method": "credit_card", "credit_card": credit_card}],
        }
        try:
            order = await self._request(
                "POST", "/orders", OrderRef, body=body, key=code
            )
        except PagarmeError:
            return await self.reconcile(attempt)
        return await self.reconcile(attempt, order)

    async def reconcile(
        self, attempt: Attempt, order: OrderRef | None = None
    ) -> Payment:
        if attempt.card.account != self._credentials.account:
            raise Mismatch
        code = str(attempt.id)
        try:
            if order is None:
                orders = await self._request(
                    "GET", "/orders", OrderList, params={"code": code, "size": 2}
                )
                if not orders.data:
                    raise OutcomeUnknown
                if (
                    len(orders.data) != 1
                    or orders.paging.total != 1
                    or orders.paging.next
                ):
                    raise Mismatch
                order = orders.data[0]
            if order.code != code:
                raise Mismatch
            current = await self._request("GET", f"/orders/{order.id}", Order)
            if current.id != order.id or current.code != code:
                raise Mismatch
            if not current.charges:
                raise OutcomeUnknown(order)
            if len(current.charges) != 1:
                raise Mismatch
            charge = await self._request(
                "GET", f"/charges/{current.charges[0].id}", Charge
            )
        except PagarmeError, BadRequest:
            raise OutcomeUnknown(order) from None
        return verify_payment(attempt, current, charge)

    async def reconcile_notification(
        self, attempt: Attempt, notification: Notification
    ) -> Payment:
        if notification.account != self._credentials.account or (
            notification.attempt_id and notification.attempt_id != attempt.id
        ):
            raise Mismatch
        payment = await self.reconcile(attempt)
        expected_id = (
            payment.order_id
            if notification.event.startswith("order.")
            else payment.charge_id
        )
        if notification.resource_id != expected_id:
            raise Mismatch
        return payment
