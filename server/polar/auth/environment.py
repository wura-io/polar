from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Annotated, Any, TypeVar
from uuid import UUID

from fastapi.dependencies.models import Dependant
from fastapi.requests import HTTPConnection
from fastapi.routing import _get_scope_effective_route_context
from pydantic import AfterValidator

from polar.models import CustomerSession, MemberSession

from .exceptions import InvalidRequestedEnvironment, SandboxUnavailable
from .models import ENVIRONMENT_HEADER

# Presentation only. Authorization and database access always use the explicit subject.
_public_ids: ContextVar[Mapping[UUID, UUID] | None] = ContextVar(
    "public_organization_ids", default=None
)


@contextmanager
def public_organization_ids(ids: Mapping[UUID, UUID]) -> Iterator[None]:
    token = _public_ids.set(ids)
    try:
        yield
    finally:
        _public_ids.reset(token)


def _public_id(value: UUID) -> UUID:
    ids = _public_ids.get()
    return value if ids is None else ids.get(value, value)


_ID = TypeVar("_ID", bound=UUID)
PublicOrganizationID = Annotated[_ID, AfterValidator(_public_id)]


def get_requested_environment(connection: HTTPConnection) -> str:
    values = connection.headers.getlist(ENVIRONMENT_HEADER)
    if not values:
        return "production"
    if len(values) != 1 or values[0] not in ("production", "sandbox"):
        raise InvalidRequestedEnvironment()
    return values[0]


def _resolves_environment(dependency: Dependant) -> bool:
    return getattr(
        dependency.call, "resolves_business_environment", False
    ) is True or any(_resolves_environment(child) for child in dependency.dependencies)


async def require_supported_environment(connection: HTTPConnection) -> None:
    environment = get_requested_environment(connection)
    if ENVIRONMENT_HEADER not in connection.headers:
        return
    route = (
        _get_scope_effective_route_context(connection.scope)
        or connection.scope["route"]
    )
    if "customer_portal" in route.tags:
        credential = connection.state.auth_subject.session
        if isinstance(credential, (CustomerSession, MemberSession)):
            sandbox = credential.customer.organization.sandbox_of_id is not None
            if sandbox != (environment == "sandbox"):
                raise SandboxUnavailable()
            return
    if environment == "sandbox" and not _resolves_environment(route.dependant):
        raise SandboxUnavailable()


def add_environment_responses(schema: dict[str, Any]) -> None:
    # Follow the versioned header so frozen API versions keep their existing errors.
    for path in schema["paths"].values():
        for operation in path.values():
            if not isinstance(operation, dict) or not any(
                parameter.get("name") == ENVIRONMENT_HEADER
                for parameter in operation.get("parameters", [])
            ):
                continue
            for error in (InvalidRequestedEnvironment(), SandboxUnavailable()):
                model = error.schema()
                schema["components"]["schemas"][model.__name__] = (
                    model.model_json_schema()
                )
                operation["responses"].setdefault(
                    str(error.status_code),
                    {
                        "description": error.message,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": f"#/components/schemas/{model.__name__}"
                                }
                            }
                        },
                    },
                )
