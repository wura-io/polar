import json
import ssl
from unittest.mock import Mock

import httpx2
import pytest

from polar.fiscal.certificate import A1
from polar.fiscal.sefin import Rejection, Uncertain, decode, transmit
from polar.models import FiscalDocument


@pytest.mark.anyio
class TestRestrictedTransport:
    async def test_timeout_then_unavailable_xml_never_resubmits(
        self, http_mocks: dict[tuple[str, str], Mock]
    ) -> None:
        certificate = Mock(spec=A1)
        certificate.tls.return_value = ssl.create_default_context()
        doc = FiscalDocument(snapshot={"environment": "restricted"}, dps_id="DPS123")
        signed = b"<signed/>"
        base = "https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional"
        key = "1" * 50
        lookup = http_mocks["GET", f"{base}/dps/{doc.dps_id}"] = Mock(
            side_effect=[
                httpx2.Response(404),
                httpx2.Response(200, json={"chaveAcesso": key}),
                httpx2.Response(404),
            ]
        )
        post = http_mocks["POST", f"{base}/nfse"] = Mock(
            side_effect=httpx2.ReadTimeout("test timeout")
        )
        http_mocks["GET", f"{base}/nfse/{key}"] = Mock(
            return_value=httpx2.Response(503)
        )
        with pytest.raises(httpx2.ReadTimeout):
            await transmit(doc, certificate, signed)
        with pytest.raises(httpx2.HTTPStatusError):
            await transmit(doc, certificate, signed)
        with pytest.raises(Uncertain):
            await transmit(doc, certificate, signed)
        assert lookup.call_count == 3
        post.assert_called_once()
        assert (
            decode(json.loads(post.call_args.args[0].content)["dpsXmlGZipB64"])
            == signed
        )

    async def test_rejection_keeps_only_the_code(
        self, http_mocks: dict[tuple[str, str], Mock]
    ) -> None:
        certificate = Mock(spec=A1)
        certificate.tls.return_value = ssl.create_default_context()
        doc = FiscalDocument(snapshot={"environment": "restricted"}, dps_id="DPS123")
        base = "https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional"
        http_mocks["GET", f"{base}/dps/{doc.dps_id}"] = Mock(
            return_value=httpx2.Response(404)
        )
        http_mocks["POST", f"{base}/nfse"] = Mock(
            return_value=httpx2.Response(
                400, json={"erros": [{"Codigo": "E0999", "Descricao": "Personal data"}]}
            )
        )
        with pytest.raises(Rejection, match="^E0999$"):
            await transmit(doc, certificate, b"<signed/>")
