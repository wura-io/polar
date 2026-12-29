from uuid import UUID

import httpx2
from pydantic import SecretStr

from polar.exceptions import BadRequest, PolarError
from polar.kit.http import TLS13_CONTEXT
from polar.models.asaas_connection import AsaasEnvironment

SANDBOX_API_BASE_URL = "https://api-sandbox.asaas.com/v3"
PRODUCTION_API_BASE_URL = "https://api.asaas.com/v3"


class AsaasClientError(PolarError):
    pass


def api_base_url(key: str, environment: AsaasEnvironment) -> str:
    sandbox = environment == AsaasEnvironment.sandbox
    if (
        not key.startswith("$aact_hmlg_" if sandbox else "$aact_prod_")
        or not key.isascii()
        or not key.isprintable()
        or " " in key
    ):
        raise BadRequest(f"Enter a valid Asaas {environment.value} API key.")
    return SANDBOX_API_BASE_URL if sandbox else PRODUCTION_API_BASE_URL


async def verify_account(api_key: SecretStr, environment: AsaasEnvironment) -> UUID:
    key = api_key.get_secret_value()
    try:
        async with httpx2.AsyncClient(
            base_url=api_base_url(key, environment),
            verify=TLS13_CONTEXT,
            headers={"access_token": key, "User-Agent": "Polar"},
            timeout=10,
        ) as client:
            response = await client.get("/myAccount/status")
        if response.status_code in (400, 401, 403):
            raise BadRequest("Asaas rejected the API key. Check its permissions.")
        response.raise_for_status()
        return UUID(str(response.json()["id"]))
    except httpx2.HTTPError, ValueError, KeyError, TypeError:
        raise AsaasClientError("Unable to verify the Asaas account.", 502) from None
