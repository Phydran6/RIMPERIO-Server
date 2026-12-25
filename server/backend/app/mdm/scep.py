# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.10.00.00
# Beschreibung: RIMPERIO - SCEP (RFC 8894): Geräte holen sich ihr Zertifikat selbst
# ==============================================================================
"""
Ablauf, wie ihn iOS vorgibt:

1. ``GetCACaps``  - was kann der Server?
2. ``GetCACert``  - Zertifikat der Zertifizierungsstelle
3. ``PKIOperation`` - das Gerät schickt eine Zertifikatsanfrage, verschlüsselt an
   die CA und unterschrieben mit seinem neuen Schlüssel. Zurück kommt das fertige
   Zertifikat, verschlüsselt an das Gerät.

Wer ein Zertifikat bekommt, entscheidet das Einmal-Kennwort (``challenge``) in
der Anfrage. Es gehört zu genau einer Registrierung, gilt kurz und nur einmal -
ein abgefangenes Profil taugt damit nicht zum Anmelden weiterer Geräte.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from asn1crypto import algos, cms, core
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import padding as block_padding
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.x509.oid import AttributeOID

from . import pki

CAPS = "\n".join(["Renewal", "SHA-1", "SHA-256", "SHA-512", "AES", "DES3", "SCEPStandard", "POSTPKIOperation"])

MESSAGE_TYPE, PKI_STATUS, FAIL_INFO, SENDER_NONCE, RECIPIENT_NONCE, TRANSACTION_ID = (
    f"2.16.840.1.113733.1.9.{n}" for n in (2, 3, 4, 5, 6, 7))
CERT_REP, RENEWAL_REQ, PKCS_REQ = "3", "17", "19"
SUCCESS, FAILURE = "0", "2"
BAD_ALG, BAD_MESSAGE_CHECK, BAD_REQUEST, BAD_TIME, BAD_CERT_ID = "0", "1", "2", "3", "4"

# asn1crypto kennt die SCEP-Attribute nicht - hier nachgetragen.
for _oid, _name in ((MESSAGE_TYPE, "scep_message_type"), (PKI_STATUS, "scep_pki_status"),
                    (FAIL_INFO, "scep_fail_info"), (SENDER_NONCE, "scep_sender_nonce"),
                    (RECIPIENT_NONCE, "scep_recipient_nonce"), (TRANSACTION_ID, "scep_transaction_id")):
    cms.CMSAttributeType._map[_oid] = _name


class _SetOfString(core.SetOf):
    _child_spec = core.PrintableString


for _name in ("scep_message_type", "scep_pki_status", "scep_fail_info", "scep_transaction_id"):
    cms.CMSAttribute._oid_specs[_name] = _SetOfString
for _name in ("scep_sender_nonce", "scep_recipient_nonce"):
    cms.CMSAttribute._oid_specs[_name] = cms.SetOfOctetString


class ScepError(ValueError):
    def __init__(self, text: str, fail: str = BAD_REQUEST):
        super().__init__(text)
        self.fail = fail


@dataclass
class Request:
    message_type: str
    transaction_id: str
    sender_nonce: bytes
    signer: x509.Certificate            # Schlüssel der Antwort (vorläufiges bzw. altes Zertifikat)
    csr: Optional[x509.CertificateSigningRequest] = None
    challenge: str = ""
    cipher: str = "aes256_cbc"
    digest: str = "sha256"


def _decrypt(enveloped: cms.EnvelopedData, ca_cert: x509.Certificate, ca_key: rsa.RSAPrivateKey) -> tuple[bytes, str]:
    key = None
    for info in enveloped["recipient_infos"]:
        if info.name != "ktri":
            continue
        rid = info.chosen["rid"]
        if rid.name == "issuer_and_serial_number" and rid.chosen["serial_number"].native != ca_cert.serial_number:
            continue
        key = ca_key.decrypt(info.chosen["encrypted_key"].native, padding.PKCS1v15())
        break
    if key is None:
        raise ScepError("Nicht an diese Zertifizierungsstelle verschlüsselt", BAD_MESSAGE_CHECK)
    content = enveloped["encrypted_content_info"]
    algo = content["content_encryption_algorithm"]
    name = algo["algorithm"].native
    iv = algo["parameters"].native
    data = content["encrypted_content"].native
    if name in ("aes128_cbc", "aes192_cbc", "aes256_cbc"):
        cipher, block = algorithms.AES(key), 128
    elif name == "tripledes_3key":
        cipher, block = TripleDES(key), 64
    else:
        raise ScepError(f"Verschlüsselung {name} wird nicht unterstützt", BAD_ALG)
    decryptor = Cipher(cipher, modes.CBC(iv)).decryptor()
    padded = decryptor.update(data) + decryptor.finalize()
    unpadder = block_padding.PKCS7(block).unpadder()
    return unpadder.update(padded) + unpadder.finalize(), name


def parse(raw: bytes, ca_cert: x509.Certificate, ca_key: rsa.RSAPrivateKey) -> Request:
    """Anfrage prüfen und öffnen. ScepError mit passendem Fehlercode, wenn etwas nicht stimmt."""
    try:
        content, signer, _ = pki.open_signed(raw)
        signed = cms.ContentInfo.load(raw, strict=False)["content"]
        attrs = {a["type"].native: a["values"][0].native for a in signed["signer_infos"][0]["signed_attrs"]}
        request = Request(message_type=str(attrs.get("scep_message_type") or ""),
                          transaction_id=str(attrs.get("scep_transaction_id") or ""),
                          sender_nonce=attrs.get("scep_sender_nonce") or b"", signer=signer,
                          digest=signed["signer_infos"][0]["digest_algorithm"]["algorithm"].native)
    except pki.PkiError as exc:
        raise ScepError(str(exc), BAD_MESSAGE_CHECK) from exc
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ScepError("Anfrage nicht lesbar", BAD_MESSAGE_CHECK) from exc
    if request.message_type not in (PKCS_REQ, RENEWAL_REQ):
        raise ScepError(f"Nachrichtenart {request.message_type} wird nicht unterstützt")
    try:
        inner = cms.ContentInfo.load(content)
        plain, request.cipher = _decrypt(inner["content"], ca_cert, ca_key)
        csr = x509.load_der_x509_csr(plain)
    except ScepError:
        raise
    except Exception as exc:            # bewusst eine Meldung für alles: kein Orakel für Angreifer
        raise ScepError("Anfrage nicht lesbar", BAD_MESSAGE_CHECK) from exc
    if not csr.is_signature_valid:
        raise ScepError("Unterschrift der Zertifikatsanfrage ist ungültig", BAD_MESSAGE_CHECK)
    try:
        value = csr.attributes.get_attribute_for_oid(AttributeOID.CHALLENGE_PASSWORD).value
        request.challenge = value.decode("utf-8", "replace")
    except x509.AttributeNotFound:
        request.challenge = ""
    request.csr = csr
    return request


def _attr(name: str, value) -> cms.CMSAttribute:
    return cms.CMSAttribute({"type": name, "values": [value]})


def _envelope(data: bytes, recipient: x509.Certificate, cipher_name: str) -> bytes:
    """Daten so verschlüsseln, dass nur der Inhaber von ``recipient`` sie liest."""
    if cipher_name == "tripledes_3key":
        key, iv, block = os.urandom(24), os.urandom(8), 64
        cipher = TripleDES(key)
    else:
        key, iv, block = os.urandom(16 if cipher_name == "aes128_cbc" else 32), os.urandom(16), 128
        cipher = algorithms.AES(key)
        cipher_name = "aes128_cbc" if len(key) == 16 else "aes256_cbc"
    padder = block_padding.PKCS7(block).padder()
    encryptor = Cipher(cipher, modes.CBC(iv)).encryptor()
    body = encryptor.update(padder.update(data) + padder.finalize()) + encryptor.finalize()
    public = recipient.public_key()
    if not isinstance(public, rsa.RSAPublicKey):
        raise ScepError("SCEP braucht einen RSA-Schlüssel", BAD_ALG)
    asn1 = asn1_x509.Certificate.load(pki.der(recipient))
    recipient_info = cms.RecipientInfo({"ktri": cms.KeyTransRecipientInfo({
        "version": "v0",
        "rid": cms.RecipientIdentifier({"issuer_and_serial_number": cms.IssuerAndSerialNumber({
            "issuer": asn1.issuer, "serial_number": asn1.serial_number})}),
        "key_encryption_algorithm": {"algorithm": "rsaes_pkcs1v15"},
        "encrypted_key": public.encrypt(key, padding.PKCS1v15()),
    })})
    return cms.ContentInfo({"content_type": "enveloped_data", "content": cms.EnvelopedData({
        "version": "v0", "recipient_infos": [recipient_info],
        "encrypted_content_info": {"content_type": "data",
                                   "content_encryption_algorithm": {"algorithm": cipher_name, "parameters": iv},
                                   "encrypted_content": body},
    })}).dump()


def certs_only(*certs: x509.Certificate) -> bytes:
    """„Degenerate“ PKCS #7: nur Zertifikate, keine Unterschrift."""
    return cms.ContentInfo({"content_type": "signed_data", "content": cms.SignedData({
        "version": "v1", "digest_algorithms": [], "encap_content_info": {"content_type": "data"},
        "certificates": [asn1_x509.Certificate.load(pki.der(c)) for c in certs], "signer_infos": [],
    })}).dump()


def respond(request: Request, ca_cert: x509.Certificate, ca_key: rsa.RSAPrivateKey, *,
            cert: Optional[x509.Certificate] = None, fail: str = BAD_REQUEST) -> bytes:
    """CertRep: das ausgestellte Zertifikat - oder die Absage mit Fehlercode."""
    content = _envelope(certs_only(cert), request.signer, request.cipher) if cert is not None else b""
    digest_name = request.digest if request.digest in ("sha256", "sha512") else "sha256"
    algorithm = hashes.SHA512() if digest_name == "sha512" else hashes.SHA256()
    hasher = hashes.Hash(algorithm)
    hasher.update(content)
    attrs = [
        _attr("content_type", "data"),
        _attr("signing_time", cms.Time({"utc_time": datetime.now(timezone.utc).replace(microsecond=0)})),
        _attr("message_digest", hasher.finalize()),
        _attr("scep_transaction_id", request.transaction_id or secrets.token_hex(16)),
        _attr("scep_message_type", CERT_REP),
        _attr("scep_pki_status", SUCCESS if cert is not None else FAILURE),
        _attr("scep_sender_nonce", os.urandom(16)),
        _attr("scep_recipient_nonce", request.sender_nonce or b"\0" * 16),
    ]
    if cert is None:
        attrs.append(_attr("scep_fail_info", fail))
    signed_attrs = cms.CMSAttributes(attrs)
    signature = ca_key.sign(b"\x31" + signed_attrs.dump()[1:], padding.PKCS1v15(), algorithm)
    asn1_ca = asn1_x509.Certificate.load(pki.der(ca_cert))
    signer = cms.SignerInfo({
        "version": "v1",
        "sid": cms.SignerIdentifier({"issuer_and_serial_number": cms.IssuerAndSerialNumber({
            "issuer": asn1_ca.issuer, "serial_number": asn1_ca.serial_number})}),
        "digest_algorithm": algos.DigestAlgorithm({"algorithm": digest_name}),
        "signed_attrs": signed_attrs,
        "signature_algorithm": algos.SignedDigestAlgorithm({"algorithm": "rsassa_pkcs1v15"}),
        "signature": signature,
    })
    encap = {"content_type": "data"}
    if content:
        encap["content"] = content
    return cms.ContentInfo({"content_type": "signed_data", "content": cms.SignedData({
        "version": "v1", "digest_algorithms": [algos.DigestAlgorithm({"algorithm": digest_name})],
        "encap_content_info": encap, "certificates": [asn1_ca], "signer_infos": [signer],
    })}).dump()
