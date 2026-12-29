from pydantic import HttpUrl, ValidationError

from polar.checkout.eventstream import CheckoutEvent, publish_checkout_event
from polar.enums import PaymentProcessor
from polar.exceptions import ResourceNotFound
from polar.kit.encryption import EncryptedString
from polar.kit.utils import utc_now
from polar.models import Checkout, Order, Payment
from polar.models.checkout import CheckoutStatus
from polar.redis import Redis

from .card import AsaasPayment


def _context(checkout: Checkout, payment_id: str) -> dict[str, str]:
    return {
        "table": "checkouts",
        "column": "asaas_challenge",
        "id": f"{checkout.id}:{checkout.asaas_connection_id}:{payment_id}",
    }


def challenge_url(charge: AsaasPayment) -> str | None:
    if charge.threeDSecureChallengeUrl is None:
        return None
    try:
        url = HttpUrl(charge.threeDSecureChallengeUrl.get_secret_value())
    except ValidationError:
        return None
    if (
        url.scheme != "https"
        or url.username
        or url.password
        or url.port != 443
        or not url.host
        or "." not in url.host
        or url.host.rsplit(".", 1)[-1].isdigit()
    ):
        return None
    return str(url)


async def record_challenge(checkout: Checkout, charge: AsaasPayment) -> bool:
    metadata = checkout.payment_processor_metadata
    url = challenge_url(charge)
    if url is None or "asaas_challenge_until" in metadata:
        return False
    encrypted = await EncryptedString.encrypt(
        str(url), context=_context(checkout, charge.id)
    )
    checkout.payment_processor_metadata = {
        **metadata,
        "asaas_payment_id": charge.id,
        "asaas_challenge": encrypted.encrypted_value,
        "asaas_challenge_until": str(int(utc_now().timestamp()) + 300),
        "intent_next_action_type": "card_challenge",
    }
    if checkout.status == CheckoutStatus.confirmed:
        await publish_checkout_event(
            checkout.client_secret, CheckoutEvent.updated, {"status": checkout.status}
        )
    return True


async def consume_challenge(checkout: Checkout) -> str:
    """The caller locks the checkout. Never repeat the redirect on issuer return."""
    metadata = checkout.payment_processor_metadata.copy()
    if (
        checkout.payment_processor != PaymentProcessor.asaas
        or checkout.status != CheckoutStatus.confirmed
        or not metadata.get("asaas_challenge")
    ):
        raise ResourceNotFound()
    ciphertext = metadata.pop("asaas_challenge")
    metadata.pop("intent_next_action_type", None)
    checkout.payment_processor_metadata = metadata
    if utc_now().timestamp() >= int(metadata["asaas_challenge_until"]):
        return f"{checkout.url}/confirmation"
    return await EncryptedString(
        ciphertext, _context(checkout, metadata["asaas_payment_id"])
    ).decrypt()


def _renewal_context(attempt: Payment) -> dict[str, str]:
    return {
        "table": "payments",
        "column": "asaas_challenge",
        "id": f"{attempt.organization_id}:{attempt.order_id}:{attempt.id}:{attempt.processor_id}",
    }


async def record_renewal_challenge(
    redis: Redis, order: Order, attempt: Payment, charge: AsaasPayment
) -> bool:
    if attempt.processor_metadata.get("challenge_issued"):
        return False
    url = challenge_url(charge)
    if url is None:
        return False
    encrypted = await EncryptedString.encrypt(url, context=_renewal_context(attempt))
    await redis.set(f"asaas:challenge:{attempt.id}", encrypted.encrypted_value, ex=300)
    attempt.processor_metadata = {
        **attempt.processor_metadata,
        "challenge_issued": True,
    }
    order.payment_processor_metadata = {
        **order.payment_processor_metadata,
        "intent_next_action_type": "card_challenge",
    }
    return True


async def consume_renewal_challenge(
    redis: Redis, order: Order, attempt: Payment
) -> str:
    if (
        attempt.order_id != order.id
        or attempt.organization_id != order.organization_id
        or not attempt.processor_metadata.get("challenge_issued")
    ):
        raise ResourceNotFound()
    value = await redis.getdel(f"asaas:challenge:{attempt.id}")
    if not value:
        raise ResourceNotFound()
    order.payment_processor_metadata = {
        k: v
        for k, v in order.payment_processor_metadata.items()
        if k != "intent_next_action_type"
    }
    return await EncryptedString(
        value.decode() if isinstance(value, bytes) else value, _renewal_context(attempt)
    ).decrypt()
