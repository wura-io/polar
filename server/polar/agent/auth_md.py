from collections.abc import Callable
from pathlib import Path
from string import Template

from polar.config import settings
from polar.oauth2.constants import SERVICE_DOCUMENTATION

_TEMPLATE = Template((Path(__file__).parent / "auth.md").read_text())

SANDBOX_AUTH_MD = "https://sandbox.polar.sh/auth.md"
PRODUCTION_AUTH_MD = "https://polar.sh/auth.md"

_SANDBOX_FIRST = f"""\
## Step 0: Start in the sandbox

Build and test in Polar's sandbox first. It works the same way, checkout takes test cards and no
real money moves. Follow {SANDBOX_AUTH_MD} now, including the claim, and come back here
once the human has tested the integration and wants to take real payments.

Sandbox and production share nothing: agents, organizations, products, tokens and human accounts
are separate. Coming back here means signing up again, recreating the setup and a second claim by
the human, with a Polar account. Keep the sandbox setup in a script or in the app's code, so you
can replay it here.

Skip to Step 1 only if the human asks to go straight to production, or has already tested in the
sandbox.

"""

_SANDBOX_PAYMENTS = """Paid checkout requires the organization's own sandbox provider
connection. For supported BRL purchases use the Asaas test card selector. No real money moves."""

_PRODUCTION_PAYMENTS = Template("""Your organization sells directly to its customers. A paid
checkout requires a supported provider connected to the organization. Asaas cards are sandbox only.
Check the organization's settings in `${dashboard_url}` before offering paid products.""")

_GOING_LIVE = """## Step 6: Go live

Verify provider support in the target environment first. Sandbox credentials and test cards
cannot process real charges. Never send a provider secret to the browser.

"""


def render_auth_md(url_for: Callable[[str], str]) -> str:
    dashboard_url = settings.generate_frontend_url("/dashboard")
    is_sandbox = settings.is_sandbox()
    identity_endpoint = url_for("agent:create_identity")
    api_url = identity_endpoint.removesuffix("/agent/identity")
    return _TEMPLATE.substitute(
        protected_resource_metadata=url_for("well_known.oauth_protected_resource"),
        authorization_server_metadata=url_for("well_known.oauth_authorization_server"),
        identity_endpoint=identity_endpoint,
        claim_endpoint=url_for("agent:start_claim"),
        token_endpoint=url_for("oauth2:request_token"),
        organizations_endpoint=f"{api_url}/organizations/",
        revocation_endpoint=url_for("oauth2:revoke_token"),
        dashboard_url=dashboard_url,
        sandbox_first="" if is_sandbox else _SANDBOX_FIRST,
        payments=(
            _SANDBOX_PAYMENTS
            if is_sandbox
            else _PRODUCTION_PAYMENTS.substitute(dashboard_url=dashboard_url)
        ),
        cli_environment="POLAR_ENVIRONMENT=sandbox " if is_sandbox else "",
        going_live=_GOING_LIVE if is_sandbox else "",
        api_documentation=SERVICE_DOCUMENTATION,
    )
