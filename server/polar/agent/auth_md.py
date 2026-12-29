from collections.abc import Callable
from pathlib import Path
from string import Template

from polar.config import settings

_TEMPLATE = Template((Path(__file__).parent / "auth.md").read_text())

_SANDBOX_FIRST = """\
## Step 0: Start in the sandbox

After creating the organization, send `Polar-Environment: sandbox` on business requests
using the same API URL and token. Do not retry an unavailable sandbox operation without
this header: omitting it selects Production. In the dashboard, choose Go to Sandbox.

"""

_SANDBOX_PAYMENTS = """Paid checkout requires the organization's own sandbox provider
connection. For supported BRL purchases use the Asaas test card selector. No real money moves."""

_PRODUCTION_PAYMENTS = Template("""Your organization sells directly to its customers. A paid
checkout requires a supported provider connected to the organization. For Asaas cards, send buyers
to the native BRL checkout. Never collect card details in the application or agent.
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
        api_documentation=settings.generate_external_url("/2027-01/openapi.json"),
    )
