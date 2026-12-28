from pydantic import HttpUrl, ValidationError

from polar.checkout.eventstream import CheckoutEvent, publish_checkout_event
from polar.config import settings
from polar.enums import PaymentProcessor
from polar.exceptions import ResourceNotFound
from polar.kit.encryption import EncryptedString
from polar.kit.utils import utc_now
from polar.models import Checkout
from polar.models.checkout import CheckoutStatus

from .card import AsaasPayment


def _context(checkout: Checkout, payment_id: str) -> dict[str, str]:
    return {
        "table": "checkouts",
        "column": "asaas_challenge",
        "id": f"{checkout.id}:{checkout.asaas_connection_id}:{payment_id}",
    }


async def record_challenge(checkout: Checkout, charge: AsaasPayment) -> bool:
    metadata = checkout.payment_processor_metadata
    if charge.threeDSecureChallengeUrl is None or "asaas_challenge_until" in metadata:
        return False
    try:
        url = HttpUrl(charge.threeDSecureChallengeUrl.get_secret_value())
    except ValidationError:
        return False
    if (
        url.scheme != "https"
        or url.username
        or url.password
        or url.port != 443
        or not url.host
        or "." not in url.host
        or url.host.rsplit(".", 1)[-1].isdigit()
    ):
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
        settings.is_production()
        or checkout.payment_processor != PaymentProcessor.asaas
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
