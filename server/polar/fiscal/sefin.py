import base64
import gzip
import hashlib
import io
import re
from dataclasses import dataclass

import httpx2
from fpdf import FPDF
from lxml import etree as xml

from polar.models import FiscalDocument

from .certificate import A1
from .dps import NS, build_dps, decimal, element, schema


class Rejection(Exception): ...


class Uncertain(Exception): ...


@dataclass(frozen=True, repr=False)
class Authorization:
    key: str
    number: str
    xml: bytes
    pdf: bytes


def simulate(document: FiscalDocument, scenario: str) -> Authorization:
    dps = build_dps(document, None)
    if scenario == "reject":
        raise Rejection("simulation_rejected")
    if scenario == "unavailable":
        raise Uncertain
    if scenario in ("timeout", "duplicate") and document.status != "reconciling":
        raise Uncertain
    assert document.dps_id
    number = str(int(document.dps_id[-15:]))
    key = str(int(hashlib.sha256(document.dps_id.encode()).hexdigest(), 16))[-50:]
    root = xml.Element(f"{{{NS}}}NFSe", nsmap={None: NS})
    element(root, "aviso", "SEM VALOR FISCAL")
    element(root, "nNFSe", number)
    element(root, "chave", key)
    root.append(xml.fromstring(dps))
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=14)
    pdf.multi_cell(
        0,
        10,
        f"DANFSe - SEM VALOR FISCAL\nNFS-e {number}\n{key}\n{document.competence} - BRL {decimal(document.amount)}\n{document.snapshot['issuer']['name']}\n{document.recipient_name}\n{document.snapshot['profile']['description']}".encode(
            "latin-1", "replace"
        ).decode("latin-1"),
    )
    return Authorization(key, number, xml.tostring(root), bytes(pdf.output()))


def encode(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data)).decode()


def decode(data: str) -> bytes:
    with gzip.GzipFile(
        fileobj=io.BytesIO(base64.b64decode(data, validate=True))
    ) as stream:
        result = stream.read(4 * 1024 * 1024)
        if stream.read(1):
            raise Uncertain
        return result


def check(response: httpx2.Response) -> None:
    if response.status_code in (400, 422):
        errors = response.json().get("erros", [])
        if errors:
            code = str(errors[0].get("Codigo", errors[0].get("codigo", "")))
            if code in ("E0014", "E0015") or "duplic" in response.text.lower():
                raise Uncertain
            raise Rejection(
                code if re.fullmatch(r"E[0-9]{3,6}", code) else "fiscal_rejection"
            )
    response.raise_for_status()


async def transmit(
    document: FiscalDocument, certificate: A1, signed: bytes
) -> Authorization | None:
    if document.environment == "restricted":
        base = "https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional"
        adn = "https://adn.producaorestrita.nfse.gov.br"
    elif document.environment == "production":
        base = "https://sefin.nfse.gov.br/SefinNacional"
        adn = "https://adn.nfse.gov.br"
    else:
        raise ValueError("Simulated invoices cannot use Sefin")
    async with httpx2.AsyncClient(
        verify=certificate.tls(), timeout=20, trust_env=False
    ) as client:
        if "cancel_at" in document.snapshot:
            events = f"{base}/nfse/{document.access_key}/eventos"
            found = await client.get(f"{events}/101101/1")
            if found.status_code == 404:
                result = await client.post(
                    events,
                    json={"pedidoRegistroEventoXmlGZipB64": encode(signed)},
                )
                check(result)
                found = await client.get(f"{events}/101101/1")
            found.raise_for_status()
            if not found.json().get("eventos"):
                raise Uncertain
            return None
        response = await client.get(f"{base}/dps/{document.dps_id}")
        if response.status_code == 404:
            if document.snapshot.get("authorized_key"):
                raise Uncertain
            response = await client.post(
                f"{base}/nfse", json={"dpsXmlGZipB64": encode(signed)}
            )
            check(response)
        response.raise_for_status()
        key = response.json()["chaveAcesso"]
        if not re.fullmatch("[0-9A-Z]{50}", key):
            raise Uncertain
        if document.snapshot.get("authorized_key", key) != key:
            raise Rejection("dps_collision")
        document.snapshot = {**document.snapshot, "authorized_key": key}
        result = await client.get(f"{base}/nfse/{key}")
        result.raise_for_status()
        raw = decode(result.json()["nfseXmlGZipB64"])
        root = xml.fromstring(
            raw, xml.XMLParser(resolve_entities=False, no_network=True)
        )
        if not schema("NFSe").validate(root):
            raise Uncertain
        info = root.find(f"{{{NS}}}infNFSe")
        if info is None or info.get("Id") != f"NFS{key}":
            raise Uncertain
        original = info.find(f"{{{NS}}}DPS/{{{NS}}}infDPS")
        expected = xml.fromstring(signed)[0]
        if (
            original is None
            or original.get("Id") != document.dps_id
            or [(item.tag, item.text) for item in original.iter() if not len(item)]
            != [(item.tag, item.text) for item in expected.iter() if not len(item)]
        ):
            raise Rejection("dps_collision")
        pdf = await client.get(f"{adn}/danfse/{key}")
        pdf.raise_for_status()
        number = info.findtext(f"{{{NS}}}nNFSe")
        if not number or not pdf.content.startswith(b"%PDF-"):
            raise Uncertain
        return Authorization(key, number, raw, pdf.content)
