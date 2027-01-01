# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2027.01.01.20.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Herkunftsnachweis (GitHub Attestation, Sigstore):
#               Wurde diese Datei von diesem Workflow aus diesem Commit gebaut?
# ==============================================================================
"""
Ein Release-Anhang laesst sich mit einem gestohlenen Token austauschen. Der
Herkunftsnachweis nicht: Den Schluessel dafuer gibt es nur kurz im Lauf der CI,
und Sigstore (Fulcio) bescheinigt ihm Repo, Workflow, Tag und Commit.

Geprueft wird gegen das hier fest hinterlegte Fulcio-Zertifikat (oeffentlich,
gueltig bis Oktober 2031). Das Transparenzlog (Rekor) wird nicht abgefragt.
Passt etwas nicht, gilt die Datei als nicht nachgewiesen.
"""

import base64
import hashlib
import json
from typing import Any, Dict, Iterable, Optional

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

ISSUER = "https://token.actions.githubusercontent.com"
PAYLOAD_TYPE = "application/vnd.in-toto+json"
PREDICATE = "https://slsa.dev/provenance/v1"
_OID = "1.3.6.1.4.1.57264.1."
# O=sigstore.dev, CN=sigstore-intermediate, SHA-256 15d79534…7efe47
FULCIO = b"""-----BEGIN CERTIFICATE-----
MIICGjCCAaGgAwIBAgIUALnViVfnU0brJasmRkHrn/UnfaQwCgYIKoZIzj0EAwMw
KjEVMBMGA1UEChMMc2lnc3RvcmUuZGV2MREwDwYDVQQDEwhzaWdzdG9yZTAeFw0y
MjA0MTMyMDA2MTVaFw0zMTEwMDUxMzU2NThaMDcxFTATBgNVBAoTDHNpZ3N0b3Jl
LmRldjEeMBwGA1UEAxMVc2lnc3RvcmUtaW50ZXJtZWRpYXRlMHYwEAYHKoZIzj0C
AQYFK4EEACIDYgAE8RVS/ysH+NOvuDZyPIZtilgUF9NlarYpAd9HP1vBBH1U5CV7
7LSS7s0ZiH4nE7Hv7ptS6LvvR/STk798LVgMzLlJ4HeIfF3tHSaexLcYpSASr1kS
0N/RgBJz/9jWCiXno3sweTAOBgNVHQ8BAf8EBAMCAQYwEwYDVR0lBAwwCgYIKwYB
BQUHAwMwEgYDVR0TAQH/BAgwBgEB/wIBADAdBgNVHQ4EFgQU39Ppz1YkEZb5qNjp
KFWixi4YZD8wHwYDVR0jBBgwFoAUWMAeX5FFpWapesyQoZMi0CrFxfowCgYIKoZI
zj0EAwMDZwAwZAIwPCsQK4DYiZYDPIaDi5HFKnfxXx6ASSVmERfsynYBiX2X6SJR
nZU84/9DZdnFvvxmAjBOt6QpBlc4J/0DxvkTCqpclvziL6BCCPnjdlIB3Pu3BxsP
mygUY7Ii2zbdCdliiow=
-----END CERTIFICATE-----
"""


class ProvenanceError(ValueError):
    """Kein gueltiger Nachweis."""


def _ext(cert: x509.Certificate, number: int) -> str:
    """Fulcio-Erweiterung als Text (DER UTF8String, bis 64 KiB)."""
    try:
        raw = cert.extensions.get_extension_for_oid(x509.ObjectIdentifier(_OID + str(number))).value.value
    except x509.ExtensionNotFound as exc:
        raise ProvenanceError("Angabe im Zertifikat fehlt") from exc
    if len(raw) < 2 or raw[0] != 0x0C:
        raise ProvenanceError("Angabe im Zertifikat unlesbar")
    extra = raw[1] & 0x7F if raw[1] & 0x80 else 0
    length = int.from_bytes(raw[2:2 + extra], "big") if extra else raw[1]
    text = raw[2 + extra:]
    if extra > 2 or len(text) != length:
        raise ProvenanceError("Angabe im Zertifikat unlesbar")
    return text.decode("utf-8")


def verify(bundle: Dict[str, Any], *, repo: str, workflow: str, refs: Iterable[str], commit: str,
           issuer: Optional[x509.Certificate] = None) -> Dict[str, str]:
    """Prueft einen Nachweis. Ergebnis: {Dateiname: SHA-256}. Wirft ProvenanceError."""
    try:
        material = bundle["verificationMaterial"]
        raw = (material.get("certificate") or material["x509CertificateChain"]["certificates"][0])["rawBytes"]
        cert = x509.load_der_x509_certificate(base64.b64decode(raw))
        envelope = bundle["dsseEnvelope"]
        payload = base64.b64decode(envelope["payload"])
        kind = envelope["payloadType"]
        signature = base64.b64decode(envelope["signatures"][0]["sig"])
        ca = issuer or x509.load_pem_x509_certificate(FULCIO)
        cert.verify_directly_issued_by(ca)
        if not ca.not_valid_before_utc <= cert.not_valid_before_utc <= ca.not_valid_after_utc:
            raise ProvenanceError("Zertifikat ausserhalb der Gueltigkeit")
        if not isinstance(cert.public_key(), ec.EllipticCurvePublicKey):
            raise ProvenanceError("unerwarteter Schluessel")
        # DSSE: Typ und Inhalt mit Laengen davor (PAE)
        message = b"DSSEv1 %d %s %d %s" % (len(kind), kind.encode(), len(payload), payload)
        cert.public_key().verify(signature, message, ec.ECDSA(hashes.SHA256()))

        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        san = names.get_values_for_type(x509.UniformResourceIdentifier)
        url = f"https://github.com/{repo}"
        if len(list(names)) != 1 or san[0] not in {f"{url}/.github/workflows/{workflow}@{ref}" for ref in refs}:
            raise ProvenanceError("von einem anderen Workflow gebaut")
        for number, want in ((8, ISSUER), (11, "github-hosted"), (12, url), (13, commit)):
            if _ext(cert, number) != want:
                raise ProvenanceError("gehoert zu einem anderen Repo oder Commit")
        statement = json.loads(payload)
        if kind != PAYLOAD_TYPE or statement.get("predicateType") != PREDICATE:
            raise ProvenanceError("unerwartete Art von Nachweis")
        return {str(s["name"]): str(s["digest"]["sha256"]) for s in statement["subject"]}
    except ProvenanceError:
        raise
    except Exception as exc:                # unlesbar oder falsche Unterschrift: gilt beides als "nein"
        raise ProvenanceError(f"ungueltig ({type(exc).__name__})") from exc


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
