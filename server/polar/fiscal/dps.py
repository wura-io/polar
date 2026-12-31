from functools import cache
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from lxml import etree as xml
from signxml.signer import XMLSigner

from polar.models.fiscal import FiscalDocument

from .certificate import A1

NS = "http://www.sped.fazenda.gov.br/nfse"
VERSION = "1.02"


class SchemaResolver(xml.Resolver):
    def resolve(self, url: str, public_id: str | None, context: Any) -> Any:
        with ZipFile(Path(__file__).with_name("xsd.zip")) as archive:
            return self.resolve_string(
                archive.read(f"{VERSION}/{Path(url).name}"), context
            )


@cache
def schema(root: str) -> xml.XMLSchema:
    parser = xml.XMLParser(no_network=True, resolve_entities=False)
    parser.resolvers.add(SchemaResolver())
    return xml.XMLSchema(xml.parse(f"{root}_v{VERSION}.xsd", parser))


def element(parent: xml._Element, name: str, value: object = None) -> xml._Element:
    node = xml.SubElement(parent, f"{{{NS}}}{name}")
    if value is not None:
        node.text = str(value)
    return node


def decimal(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02}"


def serialize(root: xml._Element, certificate: A1 | None) -> bytes:
    if certificate:
        signer = XMLSigner(
            c14n_algorithm="http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
        )
        root = signer.sign(
            root,
            key=certificate.key,
            cert=[certificate.leaf],
            reference_uri=f"#{root[0].get('Id')}",
        )
    schema(xml.QName(root).localname).assertValid(root)
    return xml.tostring(root, encoding="utf-8", xml_declaration=True)


def build_dps(document: FiscalDocument, certificate: A1 | None) -> bytes:
    data = document.snapshot
    issuer = data["issuer"]
    recipient = data["recipient"]
    profile = data["profile"]
    assert document.dps_id
    root = xml.Element(f"{{{NS}}}DPS", nsmap={None: NS}, versao=VERSION)
    info = element(root, "infDPS")
    info.set("Id", document.dps_id)
    element(info, "tpAmb", 1 if document.environment == "production" else 2)
    element(info, "dhEmi", data["issued_at"])
    element(info, "verAplic", "Polar-1")
    element(info, "serie", data["series"])
    element(info, "nDPS", int(document.dps_id[-15:]))
    element(info, "dCompet", document.competence)
    element(info, "tpEmit", 1)
    element(info, "finNFSe", 0)
    element(info, "cLocEmi", issuer["municipality"])
    if document.replaces_id:
        replacement = element(info, "subst")
        element(replacement, "chSubstda", data["replaces_key"])
        element(replacement, "cMotivo", "99")
        element(replacement, "xMotivo", data["reason"])
    provider = element(info, "prest")
    element(provider, "CNPJ", issuer["tax_id"])
    if issuer["registration"]:
        element(provider, "IM", issuer["registration"])
    regime = element(provider, "regTrib")
    element(regime, "opSimpNac", 3)
    element(regime, "regApTribSN", 1)
    element(regime, "regEspTrib", 0)
    buyer = element(info, "toma")
    element(
        buyer, "CPF" if len(recipient["tax_id"]) == 11 else "CNPJ", recipient["tax_id"]
    )
    element(buyer, "xNome", recipient["name"])
    beneficiary = recipient.get("beneficiary")
    element(info, "indDest", 1 if beneficiary else 0)
    if beneficiary:
        destination = element(info, "dest")
        tax_id = beneficiary["tax_id"]
        element(destination, "CPF" if len(tax_id) == 11 else "CNPJ", tax_id)
        element(destination, "xNome", beneficiary["name"])
    service = element(info, "serv")
    element(element(service, "locPrest"), "cLocPrestacao", profile["municipality"])
    codes = element(service, "cServ")
    element(codes, "cTribNac", profile["national_code"])
    if profile["municipal_code"]:
        element(codes, "cTribMun", profile["municipal_code"])
    element(codes, "xDescServ", profile["description"])
    amounts = element(info, "valores")
    element(element(amounts, "vServPrest"), "vServ", decimal(data["subtotal"]))
    if data["discount"]:
        element(
            element(amounts, "vDescCondIncond"),
            "vDescIncond",
            decimal(data["discount"]),
        )
    taxes = element(amounts, "trib")
    municipal = element(taxes, "tribMun")
    element(municipal, "tribISSQN", 1)
    element(municipal, "tpRetISSQN", 2 if profile["iss_withheld"] else 1)
    if profile["iss_rate_bps"]:
        element(municipal, "pAliq", decimal(profile["iss_rate_bps"]))
    element(
        element(taxes, "totTrib"), "pTotTribSN", decimal(profile["simples_rate_bps"])
    )
    if ibs := profile["ibs_cbs"]:
        group = element(info, "IBSCBS")
        element(group, "cIndOp", ibs["operation"])
        tax = element(element(group, "valores"), "trib")
        element(tax, "CST", ibs["cst"])
        element(tax, "cClassTrib", ibs["classification"])
    return serialize(root, certificate)


def cancellation(document: FiscalDocument, certificate: A1) -> bytes:
    data = document.snapshot
    root = xml.Element(f"{{{NS}}}pedRegEvento", nsmap={None: NS}, versao=VERSION)
    info = element(root, "infPedReg")
    info.set("Id", f"PRE{document.access_key}101101")
    element(info, "tpAmb", 1 if document.environment == "production" else 2)
    element(info, "verAplic", "Polar-1")
    element(info, "dhEvento", data["cancel_at"])
    element(info, "CNPJAutor", data["issuer"]["tax_id"])
    element(info, "chNFSe", document.access_key)
    event = element(info, "e101101")
    element(event, "xDesc", "Cancelamento de NFS-e")
    element(event, "cMotivo", 9)
    element(event, "xMotivo", data["cancel_reason"])
    return serialize(root, certificate)
