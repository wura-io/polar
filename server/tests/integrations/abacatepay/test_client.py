import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx2
import pytest
from pydantic import SecretStr, ValidationError

from polar.exceptions import BadRequest, PolarError
from polar.integrations.abacatepay.client import (
    AbacatePayClient,
    CardDeclined,
    CardsUnavailable,
    InvalidCardToken,
    ProviderError,
    VerificationError,
)
from polar.integrations.abacatepay.schemas import (
    Attempt,
    BrowserToken,
    CardAccess,
    ChargeStatus,
    SavedCard,
    Store,
)

from .fixtures import ACCESS, ATTEMPT, CUSTOMER, PAYMENT, STORE, TOKEN, page, success


@pytest.mark.anyio
class TestVerifyCredentials:
    async def test_read_only_checks(self, gateway: AbacatePayClient, api: Mock) -> None:
        api.side_effect = [
            page(),
            success({"installments": [{"installmentCount": 1, "total": 100}]}),
        ]
        assert await gateway.verify_credentials() == STORE
        assert [(c.args[0].method, c.args[0].url.path) for c in api.call_args_list] == [
            ("GET", "/v2/transparents/list"),
            ("GET", "/v2/transparents/quote"),
        ]

    @pytest.mark.parametrize(
        "key", ["abc_prod_wrong", "abc_dev_", "abc_dev_x\n", "pk_public"]
    )
    def test_wrong_environment_or_invalid_key(self, key: str) -> None:
        with pytest.raises(BadRequest) as exc:
            AbacatePayClient(SecretStr(key), dev_mode=True)
        assert key not in str(exc.value)

    async def test_no_card_option(self, gateway: AbacatePayClient, api: Mock) -> None:
        api.side_effect = [page(), success({"installments": []})]
        with pytest.raises(CardsUnavailable):
            await gateway.verify_credentials()

    async def test_unusable_payment_history(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.return_value = success([])
        with pytest.raises(ProviderError):
            await gateway.verify_credentials()

    async def test_missing_permission(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.return_value = httpx2.Response(
            401, json={"error": "Insufficient permissions"}
        )
        with pytest.raises(BadRequest, match="permissions"):
            await gateway.verify_credentials()


class TestBrowserContract:
    def test_subscription_requires_separate_store_approval(self) -> None:
        with pytest.raises(CardsUnavailable):
            AbacatePayClient.tokenization_options(
                ATTEMPT.model_copy(update={"renewal_consent": True}),
                CardAccess(store=STORE, transparent=True),
                "pk_public",
            )

    def test_options(self) -> None:
        options = AbacatePayClient.tokenization_options(ATTEMPT, ACCESS, "pk_public")
        assert options.model_dump() == {"amount": 4700, "publicKey": "pk_public"}
        assert TOKEN.model_dump() == {}
        assert "ctok_test" not in repr(TOKEN)

    @pytest.mark.parametrize(
        "data",
        [
            {"token": "dev_card_4242"},
            {"token": "ctok_test", "cardToken": "dev_card_4242"},
            {"token": "ctok_test", "cvv": "invalid"},
            {"token": "ctok_test", "amount": 200},
            {"token": "ctok_"},
        ],
    )
    def test_rejects_non_token_fields_and_secrets(
        self, data: dict[str, object]
    ) -> None:
        with pytest.raises(BadRequest) as exc:
            BrowserToken.model_validate(data)
        assert str(exc.value) == "Invalid AbacatePay browser token."

    @pytest.mark.parametrize(
        "change", [{"amount": 99}, {"amount": 4700.0}, {"currency": "USD"}]
    )
    def test_unsupported_price(self, change: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            Attempt.model_validate({**ATTEMPT.model_dump(), **change})


@pytest.mark.anyio
class TestCharge:
    async def test_one_time_purchase(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        api.return_value = success(PAYMENT)
        charge = await gateway.charge(
            ATTEMPT, CUSTOMER, TOKEN, access=ACCESS, claim=AsyncMock(return_value=True)
        )
        assert charge.status.successful
        assert charge.saved_card is None
        request = api.call_args.args[0]
        assert request.url.path == "/v2/transparents/create"
        assert json.loads(request.content) == {
            "method": "CARD",
            "data": {
                "token": "ctok_test",
                "amount": 4700,
                "customer": CUSTOMER.model_dump(),
                "metadata": ATTEMPT.metadata,
            },
        }

    @pytest.mark.parametrize(
        "status", ["PENDING", "FAILED", "REFUNDED", "UNDER_DISPUTE"]
    )
    async def test_unsuccessful_charge(
        self, gateway: AbacatePayClient, api: Mock, status: str
    ) -> None:
        api.return_value = success({**PAYMENT, "status": status})
        attempt = ATTEMPT.model_copy(update={"renewal_consent": True})
        charge = await gateway.charge(
            attempt, CUSTOMER, TOKEN, access=ACCESS, claim=AsyncMock(return_value=True)
        )
        assert charge.status == ChargeStatus(status)
        assert not charge.status.successful
        assert charge.saved_card is None

    @pytest.mark.parametrize(
        ("code", "error", "exception", "status"),
        [
            (
                400,
                "Não foi possível processar o pagamento com este cartão",
                CardDeclined,
                400,
            ),
            (400, "Invalid or expired card token", InvalidCardToken, 400),
            (400, "Card token not found", InvalidCardToken, 400),
            (400, "amount does not match the tokenized amount", InvalidCardToken, 400),
            (
                400,
                "CARD_TRANSPARENTS is not available for this store",
                CardsUnavailable,
                400,
            ),
            (401, "Invalid or inactive API key", BadRequest, 400),
            (422, "rejected ctok_test", BadRequest, 400),
            (429, "slow down", PolarError, 429),
        ],
    )
    async def test_rejection_is_sanitized_and_not_retried(
        self,
        gateway: AbacatePayClient,
        api: Mock,
        code: int,
        error: str,
        exception: type[PolarError],
        status: int,
    ) -> None:
        api.return_value = httpx2.Response(
            code, json={"success": False, "error": error}
        )
        with pytest.raises(exception) as exc:
            await gateway.charge(
                ATTEMPT,
                CUSTOMER,
                TOKEN,
                access=ACCESS,
                claim=AsyncMock(return_value=True),
            )
        assert exc.value.status_code == status
        assert error not in str(exc.value)
        assert api.call_count == 1

    async def test_wrong_account_before_claim(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        other = Store(id="store_other", dev_mode=True)
        claim = AsyncMock()
        with pytest.raises(VerificationError):
            await gateway.charge(
                ATTEMPT.model_copy(update={"store": other}),
                CUSTOMER,
                TOKEN,
                access=CardAccess(store=other, transparent=True),
                claim=claim,
            )
        claim.assert_not_awaited()
        api.assert_not_called()

    async def test_disabled_store(self, gateway: AbacatePayClient, api: Mock) -> None:
        access = CardAccess(store=STORE)
        with pytest.raises(CardsUnavailable):
            gateway.tokenization_options(ATTEMPT, access, "pk_test")
        with pytest.raises(CardsUnavailable):
            await gateway.charge(
                ATTEMPT, CUSTOMER, TOKEN, access=access, claim=AsyncMock()
            )
        api.assert_not_called()


@pytest.mark.anyio
class TestSavedCard:
    async def test_one_off_session_charge_per_attempt(
        self, gateway: AbacatePayClient, api: Mock
    ) -> None:
        first = ATTEMPT.model_copy(update={"renewal_consent": True})
        renewal = first.model_copy(update={"id": uuid4(), "amount": 6500})
        renewed = {
            **PAYMENT,
            "id": "card_renewal",
            "metadata": renewal.metadata,
            "amount": 6500,
        }
        api.side_effect = [
            success(PAYMENT),
            httpx2.ReadTimeout("lost renewal response"),
            page(renewed),
            success(renewed),
        ]
        claim = AsyncMock(return_value=True)
        initial = await gateway.charge(
            first, CUSTOMER, TOKEN, access=ACCESS, claim=claim
        )
        card = initial.saved_card
        assert card is not None
        assert "dev_card_4242" not in repr(card)
        assert "token" not in card.model_dump()
        assert "saved_card" not in initial.model_dump()
        result = await gateway.charge(
            renewal, CUSTOMER, card, access=ACCESS, claim=claim
        )
        assert result.id == "card_renewal"
        requests = [call.args[0] for call in api.call_args_list]
        assert [r.method for r in requests] == ["POST", "POST", "GET", "GET"]
        assert requests[1].url.path == "/v2/transparents/create"
        assert json.loads(requests[1].content) == {
            "method": "CARD",
            "data": {
                "amount": 6500,
                "customer": CUSTOMER.model_dump(),
                "metadata": renewal.metadata,
                "cardToken": "dev_card_4242",
            },
        }

    @pytest.mark.parametrize(
        "reason", ["store", "environment", "customer", "consent", "off_session"]
    )
    async def test_rejects_unauthorized_card(
        self, gateway: AbacatePayClient, api: Mock, reason: str
    ) -> None:
        card = SavedCard(
            store=Store(
                id="store_other" if reason == "store" else STORE.id,
                dev_mode=reason != "environment",
            ),
            customer_id=uuid4() if reason == "customer" else ATTEMPT.customer_id,
            token=SecretStr("dev_card_4242"),
        )
        claim = AsyncMock()
        with pytest.raises(BadRequest):
            await gateway.charge(
                ATTEMPT.model_copy(update={"renewal_consent": reason != "consent"}),
                CUSTOMER,
                card,
                access=ACCESS.model_copy(
                    update={"off_session": reason != "off_session"}
                ),
                claim=claim,
            )
        claim.assert_not_awaited()
        api.assert_not_called()
