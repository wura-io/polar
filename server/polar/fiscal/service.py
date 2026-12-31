import asyncio
import base64
import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import httpx2
from lxml import etree as xml

from polar.config import settings
from polar.exceptions import BadRequest, ResourceNotFound
from polar.integrations.aws.s3 import S3Service
from polar.kit.utils import utc_now
from polar.models import FiscalDocument, FiscalSettings, Organization
from polar.models.fiscal import FiscalStatus as Status
from polar.organization.repository import OrganizationRepository
from polar.postgres import AsyncSession
from polar.worker import enqueue_job

from . import sefin
from .billing import BRAZIL
from .certificate import A1
from .dps import build_dps, cancellation
from .repository import FiscalRepository, SettingsRepository
from .schemas import FiscalAction, FiscalConfiguration, FiscalDownload

MIME = {"pdf": "application/pdf", "xml": "application/xml"}


def audit(row: FiscalSettings, event: str, actor: UUID) -> None:
    row.audit = [
        *(row.audit or []),
        {"at": utc_now().isoformat(), "event": event, "actor": str(actor)},
    ]


def record(document: FiscalDocument, event: str) -> None:
    document.history = [
        *document.history,
        {"at": utc_now().isoformat(), "event": event},
    ]


def approved(issuer: dict[str, Any], profile: dict[str, Any]) -> bool:
    scenario = json.dumps([issuer, profile], sort_keys=True, separators=(",", ":"))
    return (
        settings.is_production()
        and hashlib.sha256(scenario.encode()).hexdigest()
        in settings.NFSE_APPROVED_PROFILES
    )


def storage_key(doc: FiscalDocument, extension: str) -> str:
    return f"nfse/{doc.organization_id}/{doc.customer_id}/{doc.id}.{extension}"


async def archive(doc: FiscalDocument, extension: str, content: bytes) -> None:
    digest = hashlib.sha256(content)
    suffix = extension if extension in MIME else f"{extension}-{digest.hexdigest()}.xml"
    await asyncio.to_thread(
        S3Service(settings.S3_CUSTOMER_INVOICES_BUCKET_NAME).upload,
        content,
        storage_key(doc, suffix),
        MIME.get(extension, "application/xml"),
        checksum_sha256_base64=base64.b64encode(digest.digest()).decode(),
        cache_control="private, no-store",
    )
    doc.snapshot = {**doc.snapshot, f"{extension}_sha256": digest.hexdigest()}


def download(doc: FiscalDocument, extension: Literal["xml", "pdf"]) -> FiscalDownload:
    if not doc.access_key:
        raise ResourceNotFound()
    url, expires_at = S3Service(
        settings.S3_CUSTOMER_INVOICES_BUCKET_NAME, presign_ttl=60
    ).generate_presigned_download_url(
        path=storage_key(doc, extension),
        filename=f"nfse-{doc.number}.{extension}",
        mime_type=MIME[extension],
    )
    return FiscalDownload(url=url, expires_at=expires_at)


class FiscalService:
    async def configure(
        self,
        session: AsyncSession,
        org: Organization,
        actor: UUID,
        data: FiscalConfiguration,
    ) -> FiscalSettings:
        repository = SettingsRepository.from_session(session)
        current = await repository.get(org.id, lock=True)
        config = data.model_dump(mode="json")
        if (org.sandbox_of_id is None) != (data.environment == "production"):
            raise BadRequest("Choose the matching organization environment.")
        if current:
            previous = current.configuration
            if (
                previous["issuer"]["tax_id"] != data.issuer.tax_id
                or previous["series"] != data.series
                or previous["environment"] != data.environment
            ):
                raise BadRequest(
                    "The CNPJ, environment and DPS series are bound to this configuration."
                )
            if data.first_number != previous["first_number"]:
                raise BadRequest("The DPS counter cannot be reset.")
        else:
            current = await repository.create(
                FiscalSettings(
                    organization_id=org.id,
                    next_number=data.first_number,
                    configuration=config,
                )
            )
        if data.enabled:
            if any(
                profile is not None and profile.simples_rate_bps is None
                for profile in (data.default_profile, *data.products.values())
            ):
                raise BadRequest(
                    "Enter the total Simples Nacional rate for the default service and each override."
                )
            if not await repository.owns_products(org.id, set(data.products)):
                raise BadRequest(
                    "Select one-time, monthly or annual products in this environment."
                )
            if data.environment != "simulation" and (
                not current.expires_at or current.expires_at <= utc_now()
            ):
                raise BadRequest("Register a valid A1 before activation.")
            if data.environment == "production" and not all(
                approved(config["issuer"], profile or config["default_profile"])
                for profile in config["products"].values()
            ):
                raise BadRequest(
                    "The fiscal scenario has not been approved for production."
                )
        current.enabled_at = (current.enabled_at or utc_now()) if data.enabled else None
        current.configuration = config
        audit(current, "configured", actor)
        return current

    async def prepare(self, session: AsyncSession, document_id: UUID) -> None:
        doc = await FiscalRepository.from_session(session).lock(document_id)
        if not doc or not doc.retry_at or doc.retry_at > utc_now():
            return
        if not doc.history:
            record(doc, "created")
            enqueue_job("fiscal.event", doc.id, "created", doc.status)
        if doc.review or doc.status not in (
            Status.pending,
            Status.processing,
            Status.reconciling,
            Status.authorized,
        ):
            doc.retry_at = None
            return
        row = await SettingsRepository.from_session(session).get(
            doc.organization_id, lock=True
        )
        if (
            not row
            or not row.enabled_at
            or row.configuration["environment"] != doc.environment
        ):
            doc.retry_at = None
            record(doc, "disabled")
            return
        if not doc.dps_id:
            if row.next_number > 999999999999999:
                doc.review = "sequence_exhausted"
                doc.retry_at = None
                return
            issuer = doc.snapshot["issuer"]
            doc.dps_id = f"DPS{issuer['municipality']}2{issuer['tax_id']}{doc.snapshot['series']:05}{row.next_number:015}"
            row.next_number += 1
            doc.snapshot = {
                **doc.snapshot,
                "issued_at": utc_now().astimezone(BRAZIL).isoformat(timespec="seconds"),
            }
            record(doc, "reserved")
        if doc.status == Status.pending:
            doc.status = Status.processing
        doc.retry_at = utc_now() + timedelta(minutes=5)
        enqueue_job("fiscal.submit", doc.id)

    async def submit(self, session: AsyncSession, document_id: UUID) -> None:
        repo = FiscalRepository.from_session(session)
        doc = await repo.lock(document_id)
        if (
            not doc
            or doc.review
            or not doc.retry_at
            or not doc.dps_id
            or doc.status
            not in (Status.processing, Status.reconciling, Status.authorized)
        ):
            return
        org = await OrganizationRepository.from_session(session).get_operational_by_id(
            doc.organization_id
        )
        row = await SettingsRepository.from_session(session).get(
            doc.organization_id, lock=True, certificate=True
        )
        if (
            not org
            or not row
            or not row.enabled_at
            or doc.environment != row.configuration["environment"]
        ):
            return
        if (org.sandbox_of_id is None) != (doc.environment == "production"):
            raise BadRequest("Mismatched fiscal environment.")
        if doc.environment == "production" and not approved(
            doc.snapshot["issuer"], doc.snapshot["profile"]
        ):
            doc.review = "profile_not_approved"
            doc.retry_at = None
            return
        if doc.environment != "simulation":
            try:
                if not row.certificate:
                    raise BadRequest()
                data = await row.certificate.decrypt(id=str(org.id))
                cert = await asyncio.to_thread(
                    A1.load,
                    base64.b64decode(data),
                    None,
                    doc.snapshot["issuer"]["tax_id"],
                )
            except BadRequest:
                self.invalid_certificate(doc)
                return
            record(doc, "certificate_used")
            doc.history[-1]["serial"] = format(cert.leaf.serial_number, "x")
        cancel = "cancel_at" in doc.snapshot
        original = None
        if not cancel and doc.replaces_id:
            original = await repo.lock(doc.replaces_id, org.id)
            if (
                not original
                or original.competence != doc.competence
                or original.snapshot["subtotal"] != doc.snapshot["subtotal"]
                or original.snapshot["recipient"]["tax_id"]
                != doc.snapshot["recipient"]["tax_id"]
            ):
                doc.review = "E0063"
        if not cancel and doc.snapshot["profile"].get("simples_rate_bps") is None:
            doc.review = "missing_simples_rate"
        try:
            if doc.review:
                # A local check cannot establish the outcome of an earlier submission.
                if doc.status == Status.reconciling:
                    doc.retry_at = None
                    record(doc, doc.review)
                    enqueue_job("fiscal.event", doc.id, "updated", doc.status)
                    return
                raise sefin.Rejection(doc.review)
            if doc.environment == "simulation":
                scenario = row.configuration["simulation"]
                if scenario == "expired":
                    self.invalid_certificate(doc)
                    return
                result = (
                    None
                    if cancel
                    else await asyncio.to_thread(sefin.simulate, doc, scenario)
                )
            else:
                signed = await asyncio.to_thread(
                    cancellation if cancel else build_dps, doc, cert
                )
                await archive(doc, "cancellation" if cancel else "dps", signed)
                result = await sefin.transmit(doc, cert, signed)
        except (xml.DocumentInvalid, sefin.Rejection) as exc:
            doc.retry_at = None
            doc.review = (
                "invalid_dps" if isinstance(exc, xml.DocumentInvalid) else str(exc)
            )
            record(doc, doc.review)
            if not doc.access_key:
                doc.status = Status.rejected
                enqueue_job("fiscal.event", doc.id, "rejected", doc.status)
            return
        except (
            httpx2.HTTPError,
            OSError,
            sefin.Uncertain,
            KeyError,
            ValueError,
            xml.XMLSyntaxError,
        ):
            if doc.status != Status.reconciling and not doc.access_key:
                enqueue_job("fiscal.event", doc.id, "updated", Status.reconciling)
            if not doc.access_key:
                doc.status = Status.reconciling
            if doc.history[-1]["event"] != "reconcile":
                record(doc, "reconcile")
            doc.retry_at = utc_now() + timedelta(minutes=2)
            return
        if result is None:
            doc.status = Status.canceled
        else:
            for extension, content in (("xml", result.xml), ("pdf", result.pdf)):
                await archive(doc, extension, content)
            doc.status = Status.authorized
            doc.access_key = result.key
            doc.number = result.number
            if original:
                original.status = Status.replaced
                original.review = None
                record(original, "replaced")
                enqueue_job("fiscal.event", original.id, "replaced", original.status)
        doc.retry_at = None
        record(doc, doc.status)
        enqueue_job("fiscal.event", doc.id, doc.status, doc.status)

    def invalid_certificate(self, doc: FiscalDocument) -> None:
        if not doc.access_key and doc.status != Status.reconciling:
            doc.status = Status.pending
        if doc.history[-1]["event"] != "invalid_certificate":
            record(doc, "invalid_certificate")
            enqueue_job("fiscal.alert", doc.organization_id, 0)
        doc.retry_at = utc_now() + timedelta(minutes=15)

    async def resolve(
        self,
        session: AsyncSession,
        organization_id: UUID,
        document_id: UUID,
        action: FiscalAction,
        actor: UUID,
    ) -> FiscalDocument:
        repo = FiscalRepository.from_session(session)
        doc = await repo.lock(document_id, organization_id)
        if not doc:
            raise ResourceNotFound()
        if (
            doc.status in (Status.replaced, Status.canceled)
            or doc.review == "replacement_pending"
        ):
            raise BadRequest("This document is closed or already has a replacement.")
        if action.recipient and (
            action.action == "replace" or (action.action == "retry" and doc.replaces_id)
        ):
            original = (
                await repo.lock(doc.replaces_id, organization_id)
                if action.action == "retry" and doc.replaces_id
                else doc
            )
            if (
                not original
                or action.recipient.tax_id != original.snapshot["recipient"]["tax_id"]
            ):
                raise BadRequest(
                    "E0063: A replacement must keep the original recipient's CPF or CNPJ."
                )
        record(doc, f"{action.action}: {action.reason}")
        doc.history[-1]["actor"] = str(actor)
        if action.action == "keep":
            if (
                not doc.review
                or doc.review == "missing_recipient"
                or doc.status == Status.rejected
            ):
                raise BadRequest("Resolve the pending data first.")
            doc.review = None
            if doc.access_key or doc.amount <= 0:
                doc.retry_at = None
                enqueue_job("fiscal.event", doc.id, "updated", doc.status)
                return doc
            if not doc.snapshot["recipient"]:
                doc.review = "missing_recipient"
                doc.retry_at = None
                return doc
        elif action.action in ("replace", "cancel"):
            if not doc.access_key or doc.retry_at or len(action.reason) < 15:
                raise BadRequest(
                    "An authorized document and a reason of at least 15 characters are required."
                )
            if action.action == "replace":
                if not action.recipient:
                    raise BadRequest("Provide the corrected recipient.")
                doc.review = "replacement_pending"
                doc = await repo.create(
                    FiscalDocument(
                        organization_id=organization_id,
                        order_id=doc.order_id,
                        subscription_id=doc.subscription_id,
                        customer_id=doc.customer_id,
                        replaces_id=doc.id,
                        obligation=f"replace:{doc.id}",
                        amount=doc.amount,
                        competence=doc.competence,
                        snapshot={
                            **{
                                k: v
                                for k, v in doc.snapshot.items()
                                if k
                                not in ("authorized_key", "cancel_at", "cancel_reason")
                                and not k.endswith("_sha256")
                            },
                            "replaces_key": doc.access_key,
                            "reason": action.reason,
                            "recipient": action.recipient.model_dump(),
                        },
                    ),
                    flush=True,
                )
            else:
                doc.snapshot = {
                    **doc.snapshot,
                    "cancel_at": utc_now()
                    .astimezone(BRAZIL)
                    .isoformat(timespec="seconds"),
                    "cancel_reason": action.reason,
                }
        else:
            if (
                doc.access_key
                or doc.amount <= 0
                or doc.review == "dps_collision"
                or (doc.status == Status.processing and not doc.review)
            ):
                raise BadRequest("This operation cannot be retried.")
            if action.recipient:
                if (
                    doc.status not in (Status.rejected, Status.pending)
                    or doc.dps_id
                    and doc.status != Status.rejected
                ):
                    raise BadRequest("Reconcile the DPS before making corrections.")
                doc.snapshot = {
                    **doc.snapshot,
                    "recipient": action.recipient.model_dump(),
                }
            if not doc.snapshot["recipient"]:
                raise BadRequest("A recipient is required.")
            if doc.status == Status.rejected:
                row = await SettingsRepository.from_session(session).get(
                    organization_id
                )
                if row and doc.snapshot["product_id"] in row.configuration["products"]:
                    config = row.configuration
                    profile = (
                        config["products"][doc.snapshot["product_id"]]
                        or config["default_profile"]
                    )
                    doc.snapshot = {**doc.snapshot, "profile": profile}
                doc.status = Status.pending
        doc.review = None
        doc.retry_at = utc_now()
        if not doc.dps_id and doc.snapshot["profile"]["service"] == "continuous":
            doc.retry_at = max(
                doc.retry_at,
                datetime.fromisoformat(
                    doc.snapshot["paid_at"] or doc.snapshot["due_at"]
                ),
            )
        enqueue_job("fiscal.prepare", doc.id)
        return doc


fiscal = FiscalService()
