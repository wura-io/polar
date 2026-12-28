from pydantic import MISSING

from polar.kit.versioning import Omissible

from . import schemas
from .schemas import EmbedHostsInput, SlugInput


class OrganizationCreate(schemas.OrganizationCreate):
    slug: SlugInput


class OrganizationUpdate(schemas.OrganizationUpdate):
    embed_hosts: Omissible[EmbedHostsInput] = MISSING
