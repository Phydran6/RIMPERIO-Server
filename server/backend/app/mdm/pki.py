# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.10.00.00
# Beschreibung: RIMPERIO - eigene Zertifizierungsstelle des MDM und Signaturen (CMS)
# ==============================================================================
"""
Jedes iPhone weist sich mit einem eigenen Zertifikat aus. Ausgestellt wird es
hier, je Mandant von einer eigenen Zertifizierungsstelle (CA). Der Schlüssel
dazu entsteht auf dem Gerät und verlässt es nie (app/mdm/scep.py).

**Warum die Prüfung im Backend sitzt und nicht in Caddy:** Üblich wäre, dass
der Webserver beim TLS-Aufbau nach dem Zertifikat des Geräts fragt. RIMPERIO
steht aber oft hinter einem fremden Reverse-Proxy oder Tunnel - dort endet TLS,
und das Zertifikat käme nie an. Das Registrierungsprofil verlangt deshalb
``SignMessage``: das Gerät unterschreibt jede Nachricht, die Unterschrift reist
in der Kopfzeile ``Mdm-Signature`` mit und übersteht jeden Proxy.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from asn1crypto import cms as asn1_cms
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs7
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmCertificate, MdmOrg
from . import store

logger = logging.getLogger("rimperio.mdm.pki")

CA_YEARS = 20
CA_BITS = 3072
IDENTITY_DAYS = 730                 # Gerätezertifikat; wird vor Ablauf von selbst erneuert
RENEW_BEFORE_DAYS = 90
IDENTITY_UNIT = "RIMPERIO MDM"      # steht nur in Gerätezertifikaten, nie in denen für WLAN/VPN
CERT_DIR = Path(__file__).parent / "certs"


class PkiError(ValueError):
    """Zertifikat oder Signatur stimmt nicht."""


def utc(value: datetime) -> datetime:
    """Zeit eines Zertifikats als naive UTC-Zeit (wie überall in der Datenbank)."""
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def not_after(cert: x509.Certificate) -> datetime:
    return utc(cert.not_valid_after_utc)


def fingerprint(cert: x509.Certificate) -> str:
    return cert.fingerprint(hashes.SHA256()).hex()


def pem(cert: x509.Certificate) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode("ascii")


def der(cert: x509.Certificate) -> bytes:
    return cert.public_bytes(serialization.Encoding.DER)


def key_pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode("ascii")


def load_cert(text: str | bytes) -> x509.Certificate:
    raw = text.encode() if isinstance(text, str) else text
    return x509.load_pem_x509_certificate(raw) if b"-----BEGIN" in raw else x509.load_der_x509_certificate(raw)


def load_key(text: str | bytes, password: Optional[bytes] = None):
    raw = text.encode() if isinstance(text, str) else text
    if b"-----BEGIN" in raw:
        return serialization.load_pem_private_key(raw, password)
    return serialization.load_der_private_key(raw, password)


def apple_roots() -> List[x509.Certificate]:
    return list(x509.load_pem_x509_certificates((CERT_DIR / "apple_roots.crt").read_bytes()))


def from_device_ca(cert: x509.Certificate) -> bool:
    """Stammt das Zertifikat ab Werk aus einem iPhone oder iPad?

    Apples „iPhone Device CA“ ist von 2007, seit 2014 abgelaufen und unterschreibt
    teils noch mit SHA-1 - Apple benutzt sie trotzdem weiter. ``cryptography``
    lehnt SHA-1 zu Recht ab; hier wird deshalb von Hand geprüft, und nur gegen
    diesen einen, mitgelieferten Schlüssel."""
    ca = x509.load_pem_x509_certificate((CERT_DIR / "apple_device_ca.crt").read_bytes())
    algorithm = cert.signature_hash_algorithm
    if cert.issuer != ca.subject or not isinstance(algorithm, (hashes.SHA1, hashes.SHA256)):
        return False
    try:
        ca.public_key().verify(cert.signature, cert.tbs_certificate_bytes, padding.PKCS1v15(), algorithm)
        return True
    except InvalidSignature:
        return False


def attestation_root() -> x509.Certificate:
    return x509.load_pem_x509_certificates((CERT_DIR / "apple_attestation_root.crt").read_bytes())[0]


def _name(common: str, organization: str = "", unit: str = "") -> x509.Name:
    parts = [x509.NameAttribute(NameOID.COMMON_NAME, (common or "RIMPERIO")[:64])]
    if unit:
        parts.append(x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, unit[:64]))
    if organization:
        parts.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization[:64]))
    return x509.Name(parts)


# -----------------------------------------------------------------------------
# Zertifizierungsstelle
# -----------------------------------------------------------------------------
def make_ca(name: str) -> Tuple[x509.Certificate, rsa.RSAPrivateKey]:
    """Neue CA. RSA, weil SCEP die Anfrage an ihren Schlüssel verschlüsselt."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=CA_BITS)
    subject = _name(f"RIMPERIO MDM CA {secrets.token_hex(3).upper()}", name)
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365 * CA_YEARS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                         crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    return cert, key


_cache: dict[int, tuple[str, x509.Certificate, rsa.RSAPrivateKey]] = {}


async def ensure_ca(db: AsyncSession, org: MdmOrg) -> Tuple[x509.Certificate, rsa.RSAPrivateKey]:
    """Die CA des Mandanten; beim ersten Mal wird sie angelegt (commit)."""
    if org.ca_cert:
        cached = _cache.get(org.id)
        if cached and cached[0] == org.ca_cert:
            return cached[1], cached[2]
        raw = await store.get(db, f"org/{org.id}/ca")
        if not raw:
            raise store.StoreError("Der Schlüssel der MDM-Zertifizierungsstelle fehlt.")
        cert, key = load_cert(org.ca_cert), load_key(raw)
    else:
        cert, key = make_ca(org.name)
        await store.put(db, f"org/{org.id}/ca", key_pem(key), org.tenant_id)
        org.ca_cert = pem(cert)
        await db.commit()
        logger.info("MDM-Zertifizierungsstelle angelegt (Organisation %s)", org.id)
    _cache[org.id] = (org.ca_cert, cert, key)
    return cert, key


def forget(org_id: int) -> None:
    _cache.pop(org_id, None)


def issue(ca_cert: x509.Certificate, ca_key, public_key, *, common_name: str, organization: str = "",
          days: int = IDENTITY_DAYS, email: str = "", dns: str = "", upn: str = "", unit: str = "") -> x509.Certificate:
    """Zertifikat für ein Gerät. Den Namen bestimmt RIMPERIO, nicht die Anfrage."""
    now = datetime.now(timezone.utc)
    end = min(now + timedelta(days=days), ca_cert.not_valid_after_utc)
    names: list = []
    if email:
        names.append(x509.RFC822Name(email.encode("ascii", "ignore").decode()))
    if dns:
        names.append(x509.DNSName(dns.encode("ascii", "ignore").decode()))
    if upn:
        from asn1crypto import core
        names.append(x509.OtherName(x509.ObjectIdentifier("1.3.6.1.4.1.311.20.2.3"), core.UTF8String(upn).dump()))
    builder = (x509.CertificateBuilder()
               .subject_name(_name(common_name, organization, unit)).issuer_name(ca_cert.subject).public_key(public_key)
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(minutes=10)).not_valid_after(end)
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                            key_encipherment=isinstance(public_key, rsa.RSAPublicKey),
                                            data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()),
                              critical=False))
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=False)
    return builder.sign(ca_key, hashes.SHA256())


def record(cert: x509.Certificate, org: MdmOrg, *, purpose: str = "identity", device_id: Optional[int] = None,
           enrollment_id: Optional[int] = None, detail: Optional[dict] = None) -> MdmCertificate:
    return MdmCertificate(tenant_id=org.tenant_id, org_id=org.id, device_id=device_id, enrollment_id=enrollment_id,
                          purpose=purpose, serial=f"{cert.serial_number:x}", subject=cert.subject.rfc4514_string()[:255],
                          fingerprint=fingerprint(cert), not_before=utc(cert.not_valid_before_utc),
                          not_after=not_after(cert), detail=detail or {})


def is_identity(cert: x509.Certificate) -> bool:
    """Ist das ein Gerätezertifikat für die Verwaltung (und keins für WLAN oder VPN)?"""
    return any(a.value == IDENTITY_UNIT for a in cert.subject.get_attributes_for_oid(NameOID.ORGANIZATIONAL_UNIT_NAME))


# -----------------------------------------------------------------------------
# Signieren und Prüfen (CMS / PKCS #7)
# -----------------------------------------------------------------------------
def sign(content: bytes, cert: x509.Certificate, key, chain: Iterable[x509.Certificate] = ()) -> bytes:
    """Inhalt samt Unterschrift (DER) - so erwartet iOS signierte Profile."""
    builder = pkcs7.PKCS7SignatureBuilder().set_data(content).add_signer(cert, key, hashes.SHA256())
    for extra in chain:
        builder = builder.add_certificate(extra)
    return builder.sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])


_HASHES = {"sha1": hashes.SHA1, "sha224": hashes.SHA224, "sha256": hashes.SHA256,
           "sha384": hashes.SHA384, "sha512": hashes.SHA512}


def _verify(public_key, signature: bytes, data: bytes, algorithm: hashes.HashAlgorithm, pss: bool = False) -> None:
    if isinstance(public_key, rsa.RSAPublicKey):
        pad = padding.PSS(padding.MGF1(algorithm), padding.PSS.AUTO) if pss else padding.PKCS1v15()
        public_key.verify(signature, data, pad, algorithm)
    elif isinstance(public_key, ec.EllipticCurvePublicKey):
        public_key.verify(signature, data, ec.ECDSA(algorithm))
    else:
        raise PkiError("Unbekannte Schlüsselart in der Signatur")


def open_signed(raw: bytes, detached: Optional[bytes] = None) -> Tuple[bytes, x509.Certificate, List[x509.Certificate]]:
    """CMS-Signatur prüfen: (Inhalt, Zertifikat des Unterzeichners, alle Zertifikate).

    Prüft nur, dass die Unterschrift zum Inhalt und zum Zertifikat passt - wem
    das Zertifikat gehört und ob ihm zu trauen ist, entscheidet der Aufrufer.
    """
    try:
        info = asn1_cms.ContentInfo.load(raw, strict=False)
        if info["content_type"].native != "signed_data":
            raise PkiError("Das ist keine Signatur")
        signed = info["content"]
        content = detached if detached is not None else (signed["encap_content_info"]["content"].native or b"")
        certs = [x509.load_der_x509_certificate(c.chosen.dump()) for c in signed["certificates"]
                 if c.name == "certificate"]
        signer = signed["signer_infos"][0]
        sid = signer["sid"]
        cert = None
        for candidate in certs:
            if sid.name == "issuer_and_serial_number":
                if candidate.serial_number == sid.chosen["serial_number"].native \
                        and candidate.issuer.public_bytes() == sid.chosen["issuer"].dump():
                    cert = candidate
            else:
                ski = x509.SubjectKeyIdentifier.from_public_key(candidate.public_key()).digest
                if hmac.compare_digest(ski, sid.chosen.native):
                    cert = candidate
        if cert is None and len(certs) == 1:
            cert = certs[0]
        if cert is None:
            raise PkiError("Das Zertifikat des Unterzeichners fehlt")
        digest = _HASHES.get(signer["digest_algorithm"]["algorithm"].native)
        if digest is None:
            raise PkiError("Unbekanntes Prüfsummenverfahren")
        algorithm = digest()
        data = content
        attrs = signer["signed_attrs"]
        if attrs.native:
            wanted = None
            for attr in attrs:
                if attr["type"].native == "message_digest":
                    wanted = attr["values"][0].native
            hasher = hashes.Hash(algorithm)
            hasher.update(content)
            if wanted is None or not hmac.compare_digest(hasher.finalize(), wanted):
                raise PkiError("Der Inhalt passt nicht zur Signatur")
            # Unterschrieben ist die Liste als SET, übertragen wird sie als [0].
            data = b"\x31" + attrs.dump()[1:]
        pss = signer["signature_algorithm"]["algorithm"].native == "rsassa_pss"
        _verify(cert.public_key(), signer["signature"].native, data, algorithm, pss)
        return content, cert, certs
    except PkiError:
        raise
    except InvalidSignature as exc:
        raise PkiError("Die Signatur ist ungültig") from exc
    except Exception as exc:
        raise PkiError(f"Signatur nicht lesbar: {type(exc).__name__}") from exc


def verify_header(header: str, body: bytes) -> x509.Certificate:
    """Kopfzeile ``Mdm-Signature`` (Base64, ohne Inhalt) gegen die Nachricht prüfen."""
    try:
        raw = base64.b64decode("".join((header or "").split()), validate=True)
    except ValueError as exc:
        raise PkiError("Kopfzeile Mdm-Signature ist kein Base64") from exc
    if not raw:
        raise PkiError("Kopfzeile Mdm-Signature fehlt")
    return open_signed(raw, detached=body)[1]


def issued_by(cert: x509.Certificate, ca_cert: x509.Certificate) -> bool:
    try:
        cert.verify_directly_issued_by(ca_cert)
        return True
    except (ValueError, TypeError, InvalidSignature):
        return False


def chain_ok(leaf: x509.Certificate, pool: Iterable[x509.Certificate], roots: Iterable[x509.Certificate],
             at: Optional[datetime] = None, depth: int = 5) -> bool:
    """Führt eine Kette vom Zertifikat zu einer der Wurzeln? (Ohne Sperrlisten.)"""
    pool, roots = list(pool), list(roots)
    current = leaf
    for _ in range(depth):
        for root in roots:
            if current == root or issued_by(current, root):
                return True
        issuer = next((c for c in pool if c != current and issued_by(current, c)), None)
        if issuer is None:
            return False
        try:
            if not issuer.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
                return False
        except x509.ExtensionNotFound:
            return False
        current = issuer
    return False


def random_token(size: int = 24) -> str:
    return secrets.token_urlsafe(size)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
