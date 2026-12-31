import base64
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from lxml import etree as xml
from pytest_mock import MockerFixture
from signxml.verifier import XMLVerifier

from polar.config import settings
from polar.exceptions import BadRequest
from polar.fiscal.certificate import A1, CNPJ_OID
from polar.fiscal.dps import NS, build_dps, cancellation
from polar.kit.utils import utc_now
from polar.models import FiscalDocument
from tests.fixtures.fiscal import fiscal_configuration


@pytest.fixture
def certificate_file(tmp_path: Path, mocker: MockerFixture) -> bytes:
    now = utc_now()
    issuer = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test CA")])
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    builder = (
        x509.CertificateBuilder()
        .issuer_name(issuer)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
    )
    ca = (
        builder.subject_name(issuer)
        .public_key(ca_key.public_key())
        .serial_number(1)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    crl = (
        x509.CertificateRevocationListBuilder()
        .issuer_name(issuer)
        .last_update(now - timedelta(hours=1))
        .next_update(now + timedelta(hours=1))
        .sign(ca_key, hashes.SHA256())
    )
    bundle = tmp_path / "trust.pem"
    bundle.write_bytes(
        ca.public_bytes(serialization.Encoding.PEM)
        + crl.public_bytes(serialization.Encoding.PEM)
    )
    mocker.patch.object(settings, "NFSE_ICP_BUNDLE", str(bundle))
    leaf = (
        builder.subject_name(
            x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Test Issuer")])
        )
        .public_key(key.public_key())
        .serial_number(2)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False),
            critical=True,
        )
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.OtherName(CNPJ_OID, b"\x04\x0e12ABC34501DE35")]
            ),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )
    return pkcs12.serialize_key_and_certificates(
        None, key, leaf, [ca], serialization.BestAvailableEncryption(b"test-only")
    )


class TestCertificate:
    @pytest.mark.anyio
    async def test_sign_and_validate(self, certificate_file: bytes) -> None:
        config = fiscal_configuration(uuid4()).model_dump(mode="json")
        config["default_profile"]["simples_rate_bps"] = 637
        issuer = config["issuer"]
        with pytest.raises(BadRequest):
            A1.load(certificate_file, b"wrong", issuer["tax_id"])
        with pytest.raises(BadRequest):
            A1.load(certificate_file, b"test-only", "00000000000000")
        cert = A1.load(certificate_file, b"test-only", issuer["tax_id"])
        org_id = uuid4()
        sealed = await cert.seal(org_id)
        restored = A1.load(
            base64.b64decode(await sealed.decrypt(id=str(org_id))),
            None,
            issuer["tax_id"],
        )
        assert restored.leaf == cert.leaf
        assert restored.tls().check_hostname
        now = utc_now().isoformat(timespec="seconds")
        document = FiscalDocument(
            dps_id="DPS3550308212ABC34501DE3500015000000000000098",
            competence=utc_now().date(),
            access_key="1" * 50,
            snapshot={
                "series": 15,
                "issuer": issuer,
                "environment": "restricted",
                "issued_at": now,
                "profile": {
                    **config["default_profile"],
                    "ibs_cbs": {
                        "operation": "100301",
                        "cst": "000",
                        "classification": "000001",
                    },
                },
                "recipient": {
                    "name": "Cliente Teste",
                    "tax_id": "52998224725",
                    "beneficiary": {
                        "name": "Empresa Teste",
                        "tax_id": "12ABC34501DE35",
                    },
                },
                "subtotal": 10000,
                "discount": 500,
                "cancel_at": now,
                "cancel_reason": "Servico nao prestado",
            },
        )
        signed = build_dps(document, restored)
        root = xml.fromstring(signed)
        assert root.findtext(f".//{{{NS}}}totTrib/{{{NS}}}pTotTribSN") == "6.37"
        assert root.find(f".//{{{NS}}}indTotTrib") is None
        assert root.findtext(f".//{{{NS}}}indDest") == "1"
        assert root.findtext(f".//{{{NS}}}dest/{{{NS}}}CNPJ") == "12ABC34501DE35"
        for data, tag in [
            (signed, "infDPS"),
            (cancellation(document, restored), "infPedReg"),
        ]:
            verified = XMLVerifier().verify(data, x509_cert=cert.leaf)
            assert not isinstance(verified, list)
            assert verified.signed_xml is not None
            assert verified.signed_xml.tag == f"{{{NS}}}{tag}"
