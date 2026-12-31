import base64
import secrets
import ssl
from dataclasses import dataclass
from tempfile import NamedTemporaryFile
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import pkcs12
from OpenSSL import crypto

from polar.config import settings
from polar.exceptions import BadRequest
from polar.kit.encryption import EncryptedString
from polar.models.fiscal import A1_CONTEXT

CNPJ_OID = x509.ObjectIdentifier("2.16.76.1.3.3")


@dataclass(frozen=True, repr=False)
class A1:
    key: RSAPrivateKey
    leaf: x509.Certificate
    chain: list[x509.Certificate]

    @classmethod
    def load(cls, data: bytes, password: bytes | None, cnpj: str) -> "A1":
        try:
            key, leaf, chain = pkcs12.load_key_and_certificates(data, password)
            if (
                not isinstance(key, RSAPrivateKey)
                or not leaf
                or not settings.NFSE_ICP_BUNDLE
            ):
                raise ValueError
            if (
                key.public_key() != leaf.public_key()
                or not leaf.extensions.get_extension_for_class(
                    x509.KeyUsage
                ).value.digital_signature
            ):
                raise ValueError
            san = leaf.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            ).value
            values = [
                entry.value
                for entry in san.get_values_for_type(x509.OtherName)
                if entry.type_id == CNPJ_OID
            ]
            if len(values) != 1 or values[0] not in [
                bytes([tag, 14]) + cnpj.encode("ascii") for tag in (4, 12, 19, 22)
            ]:
                raise ValueError
            store = crypto.X509Store()
            store.load_locations(settings.NFSE_ICP_BUNDLE)
            store.set_flags(
                crypto.X509StoreFlags.CRL_CHECK | crypto.X509StoreFlags.CRL_CHECK_ALL
            )
            crypto.X509StoreContext(
                store,
                crypto.X509.from_cryptography(leaf),
                [crypto.X509.from_cryptography(cert) for cert in chain],
            ).verify_certificate()
            return cls(key, leaf, list(chain))
        except (
            ValueError,
            TypeError,
            x509.ExtensionNotFound,
            crypto.Error,
            crypto.X509StoreContextError,
        ):
            raise BadRequest(
                "Check the A1 file, password, issuer CNPJ, validity and ICP-Brasil revocation list."
            ) from None

    async def seal(self, organization_id: UUID) -> EncryptedString:
        data = pkcs12.serialize_key_and_certificates(
            None, self.key, self.leaf, self.chain, serialization.NoEncryption()
        )
        return await EncryptedString.encrypt(
            base64.b64encode(data).decode(),
            context={**A1_CONTEXT, "id": str(organization_id)},
        )

    def tls(self) -> ssl.SSLContext:
        context = ssl.create_default_context()
        password = secrets.token_bytes(32).hex().encode()
        with NamedTemporaryFile() as pem:
            for cert in [self.leaf, *self.chain]:
                pem.write(cert.public_bytes(serialization.Encoding.PEM))
            pem.write(
                self.key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.BestAvailableEncryption(password),
                )
            )
            pem.flush()
            context.load_cert_chain(pem.name, password=password)
        return context
