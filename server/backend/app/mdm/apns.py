# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.12.00.00
# Beschreibung: RIMPERIO - iPhones wecken (APNs) und das Push-Zertifikat dafür verwalten
# ==============================================================================
"""
Ein iPhone fragt nicht von selbst nach Befehlen. Der Server weckt es über
Apples Push-Dienst (APNs); der Push enthält nur ein Kennwort des Geräts
(``PushMagic``), nie einen Befehl oder Daten. Danach meldet sich das Gerät
direkt bei RIMPERIO.

Dafür braucht es ein Push-Zertifikat von Apple. Apple unterschreibt nur
Anfragen, die vorher ein bei Apple zugelassener MDM-Anbieter gegengezeichnet
hat. Drei Wege führen dahin:

1. **Eigene Anbieter-Zulassung** (Apple Developer, „MDM CSR“): Zertifikat hier
   hinterlegen, RIMPERIO zeichnet selbst gegen.
2. **Signaturdienst** (z. B. mdmcert.download): RIMPERIO schickt die Anfrage
   hin, die Antwort kommt per Mail und wird hier entschlüsselt.
3. **Vorhandenes Zertifikat** samt Schlüssel hochladen.

Das Ergebnis lädt man bei https://identity.apple.com hoch und bringt das
fertige Zertifikat zurück. Es gilt ein Jahr und muss dort VERLÄNGERT werden
(„Renew“, gleicher Apple-Account) - ein neues hätte ein anderes Thema, und
alle Geräte wären neu zu registrieren. RIMPERIO lehnt die Verwechslung ab.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import plistlib
import re
import ssl
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

import httpx
from asn1crypto import cms as asn1_cms
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmDevice, MdmPushCert
from . import pki, store

logger = logging.getLogger("rimperio.mdm.apns")

URL = os.getenv("RIMPERIO_APNS_URL", "https://api.push.apple.com").rstrip("/")
EXPIRE_SECONDS = 7 * 86400
UID = x509.ObjectIdentifier("0.9.2342.19200300.100.1.1")
TOPIC_RE = re.compile(r"^com\.apple\.mgmt\.[A-Za-z0-9.\-]{1,140}$")

# Was Apple antwortet -> was es bedeutet
REASONS = {
    "Unregistered": "Das Gerät nimmt keine Pushs mehr an - zurückgesetzt oder nicht mehr verwaltet.",
    "BadDeviceToken": "Apple kennt den Push-Schlüssel des Geräts nicht.",
    "DeviceTokenNotForTopic": "Das Gerät gehört zu einem anderen Push-Zertifikat.",
    "TopicDisallowed": "Das Push-Zertifikat gilt nicht für dieses Thema.",
    "BadCertificate": "Apple lehnt das Push-Zertifikat ab.",
    "BadCertificateEnvironment": "Das Push-Zertifikat ist nicht für den Echtbetrieb.",
    "ExpiredProviderToken": "Das Push-Zertifikat ist abgelaufen.",
    "TooManyRequests": "Zu viele Pushs an dieses Gerät - Apple bremst.",
}


class PushError(RuntimeError):
    """Klartext für die Oberfläche."""


# -----------------------------------------------------------------------------
# Senden
# -----------------------------------------------------------------------------
@contextmanager
def _as_file(text: str) -> Iterator[str]:
    """Datei nur im Arbeitsspeicher: ``ssl`` nimmt Schlüssel nicht anders an, und
    ein Push-Schlüssel hat auf der Platte nichts verloren."""
    data = text.encode("ascii")
    if hasattr(os, "memfd_create"):
        fd = os.memfd_create("rimperio-apns")
        try:
            os.write(fd, data)
            yield f"/proc/self/fd/{fd}"
        finally:
            os.close(fd)
        return
    with tempfile.NamedTemporaryFile("wb") as handle:
        handle.write(data)
        handle.flush()
        yield handle.name


def _context(cert_pem: str, key_pem: str) -> ssl.SSLContext:
    context = ssl.create_default_context(cafile=os.getenv("RIMPERIO_APNS_CA") or None)
    with _as_file(cert_pem.rstrip() + "\n" + key_pem) as path:
        context.load_cert_chain(path)
    return context


_clients: Dict[int, Tuple[str, httpx.AsyncClient]] = {}


async def _client(db: AsyncSession, row: MdmPushCert) -> httpx.AsyncClient:
    known = _clients.get(row.id)
    if known and known[0] == row.cert:
        return known[1]
    if known:
        await known[1].aclose()
    key = await store.get(db, f"push/{row.id}")
    if not key:
        raise PushError("Der Schlüssel zum Push-Zertifikat fehlt.")
    client = httpx.AsyncClient(http2=True, verify=_context(row.cert, key), timeout=20,
                               limits=httpx.Limits(max_connections=4, keepalive_expiry=600))
    _clients[row.id] = (row.cert, client)
    return client


async def close() -> None:
    for _, client in list(_clients.values()):
        await client.aclose()
    _clients.clear()


def forget(cert_id: int) -> None:
    known = _clients.pop(cert_id, None)
    if known:
        from .. import background
        try:
            background.spawn(known[1].aclose())
        except RuntimeError:
            pass


async def send(db: AsyncSession, device: MdmDevice, row: Optional[MdmPushCert] = None) -> Tuple[bool, str]:
    """Ein iPhone oder iPad wecken: (geklappt, Klartext)."""
    push = device.push or {}
    token, magic, topic = push.get("token"), push.get("magic"), push.get("topic")
    if not token or not magic:
        return False, "Das Gerät hat sich noch nicht fertig angemeldet."
    row = row or await for_device(db, device)
    if row is None:
        return False, "Kein gültiges Push-Zertifikat hinterlegt."
    if row.topic != topic:
        return False, REASONS["DeviceTokenNotForTopic"]
    headers = {"apns-topic": topic, "apns-push-type": "mdm", "apns-priority": "10",
               "apns-expiration": str(int(time.time()) + EXPIRE_SECONDS)}
    body = json.dumps({"mdm": magic}).encode()
    for attempt in (1, 2):
        try:
            client = await _client(db, row)
            response = await client.post(f"{URL}/3/device/{token}", content=body, headers=headers)
            break
        except (PushError, store.StoreError) as exc:
            return False, str(exc)
        except (ssl.SSLError, OSError, httpx.HTTPError) as exc:
            # Apple beendet stille Verbindungen. Beim ersten Mal still neu aufbauen.
            forget(row.id)
            if attempt == 2:
                logger.warning("APNs nicht erreichbar: %s", exc)
                return False, f"Apples Push-Dienst ist nicht erreichbar ({type(exc).__name__})."
    if response.status_code == 200:
        return True, ""
    try:
        reason = str(response.json().get("reason") or "")
    except ValueError:
        reason = ""
    return False, REASONS.get(reason, f"Apple lehnt den Push ab: {reason or response.status_code}")


# -----------------------------------------------------------------------------
# Welches Zertifikat gilt?
# -----------------------------------------------------------------------------
async def active(db: AsyncSession, tenant_id: Optional[int]) -> Optional[MdmPushCert]:
    """Eigenes Zertifikat des Mandanten, sonst das des Betreibers."""
    rows = (await db.execute(select(MdmPushCert).where(MdmPushCert.status == "active")
                             .order_by(MdmPushCert.not_after.desc())
                             .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    own = [r for r in rows if r.tenant_id == tenant_id]
    shared = [r for r in rows if r.tenant_id is None]
    return (own or shared or [None])[0]


async def for_device(db: AsyncSession, device: MdmDevice) -> Optional[MdmPushCert]:
    """Das Zertifikat, dessen Thema im Gerät steckt (Verlängerungen eingeschlossen)."""
    topic = (device.push or {}).get("topic") or ""
    if not topic:
        return None
    return (await db.execute(select(MdmPushCert)
                             .where(MdmPushCert.topic == topic, MdmPushCert.status == "active")
                             .order_by(MdmPushCert.not_after.desc()).limit(1)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


def topic_of(cert: x509.Certificate) -> str:
    found = cert.subject.get_attributes_for_oid(UID)
    topic = str(found[0].value) if found else ""
    return topic if TOPIC_RE.match(topic) else ""


# -----------------------------------------------------------------------------
# Beantragen, verlängern, hochladen
# -----------------------------------------------------------------------------
def make_csr(email: str, name: str) -> Tuple[str, str]:
    """(Anfrage PEM, Schlüssel PEM)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    parts = [x509.NameAttribute(NameOID.COMMON_NAME, (name or "RIMPERIO MDM Push")[:64])]
    if email:
        parts.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, email[:128]))
    parts.append(x509.NameAttribute(NameOID.COUNTRY_NAME, "DE"))
    csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name(parts)).sign(key, hashes.SHA256())
    return csr.public_bytes(serialization.Encoding.PEM).decode(), pki.key_pem(key)


def signed_request(csr_pem: str, vendor_cert: x509.Certificate, vendor_key: rsa.RSAPrivateKey,
                   extra: Optional[List[x509.Certificate]] = None) -> bytes:
    """Die gegengezeichnete Anfrage, wie identity.apple.com sie erwartet (Base64)."""
    csr = x509.load_pem_x509_csr(csr_pem.encode()).public_bytes(serialization.Encoding.DER)
    signature = vendor_key.sign(csr, padding.PKCS1v15(), hashes.SHA256())
    pool = list(extra or []) + list(x509.load_pem_x509_certificates((pki.CERT_DIR / "apple_wwdr.crt").read_bytes()))
    roots = pki.apple_roots()
    issuer = next((c for c in pool if pki.issued_by(vendor_cert, c)), None)
    if issuer is None:
        raise PushError("Das Anbieter-Zertifikat stammt nicht von Apple - bitte das „MDM CSR“-Zertifikat verwenden.")
    chain = [vendor_cert, issuer] + [r for r in roots if pki.issued_by(issuer, r)]
    plist = plistlib.dumps({"PushCertRequestCSR": base64.b64encode(csr).decode(),
                            "PushCertCertificateChain": "".join(pki.pem(c) for c in chain),
                            "PushCertSignature": base64.b64encode(signature).decode()})
    return base64.b64encode(plist)


def read_bundle(raw: bytes, password: str = "") -> Tuple[x509.Certificate, Optional[Any], List[x509.Certificate]]:
    """Zertifikat (und Schlüssel) aus PEM, DER, .p12 oder .pfx lesen."""
    secret = password.encode() if password else None
    if b"-----BEGIN" in raw:
        certs = x509.load_pem_x509_certificates(raw) if b"CERTIFICATE-----" in raw else []
        key = None
        match = re.search(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", raw, re.S)
        if match:
            try:
                key = pki.load_key(match.group(0), secret)
            except (TypeError, ValueError) as exc:
                raise PushError("Der private Schlüssel ist nicht lesbar - Kennwort richtig?") from exc
        if not certs:
            raise PushError("In der Datei steckt kein Zertifikat.")
        return certs[0], key, list(certs[1:])
    try:
        return x509.load_der_x509_certificate(raw), None, []
    except ValueError:
        pass
    try:
        key, cert, extra = pkcs12.load_key_and_certificates(raw, secret)
    except ValueError as exc:
        raise PushError("Datei nicht lesbar - .pem, .cer oder .p12 mit richtigem Kennwort?") from exc
    if cert is None:
        raise PushError("In der Datei steckt kein Zertifikat.")
    return cert, key, list(extra or [])


async def set_vendor(db: AsyncSession, raw: bytes, password: str = "") -> Dict[str, Any]:
    """Eigene Anbieter-Zulassung hinterlegen (gilt für den ganzen Server)."""
    cert, key, extra = read_bundle(raw, password)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise PushError("Bitte die .p12-Datei mit Zertifikat UND privatem Schlüssel hochladen.")
    if key.public_key().public_numbers() != cert.public_key().public_numbers():
        raise PushError("Schlüssel und Zertifikat gehören nicht zusammen.")
    if pki.not_after(cert) < datetime.utcnow():
        raise PushError("Das Anbieter-Zertifikat ist abgelaufen.")
    signed_request(make_csr("", "Test")[0], cert, key, extra)       # wirft, wenn die Kette nicht stimmt
    await store.put_json(db, "vendor", {"cert": pki.pem(cert), "key": pki.key_pem(key),
                                        "extra": [pki.pem(c) for c in extra]})
    await db.commit()
    return {"subject": cert.subject.rfc4514_string(), "not_after": pki.not_after(cert)}


async def vendor(db: AsyncSession) -> Optional[Tuple[x509.Certificate, Any, List[x509.Certificate]]]:
    data = await store.get_json(db, "vendor")
    if not data.get("cert"):
        return None
    return pki.load_cert(data["cert"]), pki.load_key(data["key"]), [pki.load_cert(c) for c in data.get("extra") or []]


async def request_new(db: AsyncSession, tenant_id: Optional[int], *, email: str, name: str,
                      renews: Optional[MdmPushCert] = None) -> MdmPushCert:
    """Neue Anfrage anlegen. Offene Anfragen desselben Mandanten werden ersetzt."""
    for old in (await db.execute(select(MdmPushCert).where(
            MdmPushCert.status == "request",
            MdmPushCert.tenant_id.is_(None) if tenant_id is None else MdmPushCert.tenant_id == tenant_id)
            .execution_options(**tenancy.ALL_TENANTS))).scalars().all():
        await store.delete(db, f"push/{old.id}")
        await store.delete(db, f"push/{old.id}/exchange")
        await db.delete(old)
    csr, key = make_csr(email, name)
    row = MdmPushCert(tenant_id=tenant_id, status="request", csr=csr, apple_id=email or "",
                      topic=renews.topic if renews else "")
    db.add(row)
    await db.flush()
    await store.put(db, f"push/{row.id}", key, tenant_id)
    await db.commit()
    return row


async def signed_by_vendor(db: AsyncSession, row: MdmPushCert) -> bytes:
    found = await vendor(db)
    if found is None:
        raise PushError("Es ist keine eigene Anbieter-Zulassung hinterlegt.")
    return signed_request(row.csr, *found)


async def send_to_service(db: AsyncSession, row: MdmPushCert, *, url: str, key: str, email: str) -> None:
    """Anfrage an einen Signaturdienst schicken. Die Antwort kommt per Mail."""
    exchange_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RIMPERIO Signaturanfrage")])
    now = datetime.now(timezone.utc)
    exchange = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                .public_key(exchange_key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365))
                .sign(exchange_key, hashes.SHA256()))
    payload = {"csr": base64.b64encode(row.csr.encode()).decode(), "email": email, "key": key,
               "encrypt": base64.b64encode(pki.pem(exchange).encode()).decode()}
    await store.put_json(db, f"push/{row.id}/exchange",
                         {"key": pki.key_pem(exchange_key), "cert": pki.pem(exchange)}, row.tenant_id)
    await db.commit()
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            response = await client.post(url, json=payload)
        answer = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise PushError(f"Der Signaturdienst antwortet nicht verwertbar: {exc}") from exc
    if response.status_code != 200 or str(answer.get("result", "success")) != "success":
        raise PushError(f"Der Signaturdienst lehnt ab: {str(answer.get('reason') or response.status_code)[:200]}")


async def open_service_answer(db: AsyncSession, row: MdmPushCert, raw: bytes) -> bytes:
    """Datei aus der Mail des Signaturdienstes entschlüsseln."""
    exchange = await store.get_json(db, f"push/{row.id}/exchange")
    if not exchange:
        raise PushError("Zu dieser Anfrage gibt es keinen Schlüssel - bitte neu anfordern.")
    text = raw.strip()
    if re.fullmatch(rb"[0-9A-Fa-f\s]+", text):
        raw = bytes.fromhex(text.decode())
    try:
        content = open_envelope(raw, pki.load_cert(exchange["cert"]), pki.load_key(exchange["key"]))
        plistlib.loads(base64.b64decode(content))
    except Exception as exc:
        raise PushError("Die Datei gehört nicht zu dieser Anfrage oder ist beschädigt.") from exc
    return content


def open_envelope(raw: bytes, cert: x509.Certificate, key: rsa.RSAPrivateKey) -> bytes:
    """Verschlüsselte CMS-Nachricht öffnen (auch die von Apple Business)."""
    from . import scep
    info = asn1_cms.ContentInfo.load(raw, strict=False)
    if info["content_type"].native != "enveloped_data":
        raise PushError("Die Datei ist nicht verschlüsselt.")
    return scep._decrypt(info["content"], cert, key)[0]


async def install(db: AsyncSession, tenant_id: Optional[int], raw: bytes, *, password: str = "",
                  key_raw: bytes = b"", apple_id: str = "") -> MdmPushCert:
    """Zertifikat von Apple übernehmen - zur offenen Anfrage oder mit eigenem Schlüssel."""
    cert, key, _ = read_bundle(raw, password)
    if key_raw:
        try:
            key = pki.load_key(key_raw, password.encode() if password else None)
        except (TypeError, ValueError) as exc:
            raise PushError("Der private Schlüssel ist nicht lesbar - Kennwort richtig?") from exc
    topic = topic_of(cert)
    if not topic:
        raise PushError("Das ist kein MDM-Push-Zertifikat von Apple (identity.apple.com).")
    if pki.not_after(cert) < datetime.utcnow():
        raise PushError("Das Zertifikat ist abgelaufen.")
    own = MdmPushCert.tenant_id.is_(None) if tenant_id is None else MdmPushCert.tenant_id == tenant_id
    row: Optional[MdmPushCert] = None
    if key is None:
        numbers = cert.public_key().public_numbers()
        for candidate in (await db.execute(select(MdmPushCert).where(own, MdmPushCert.csr != "")
                                           .order_by(MdmPushCert.id.desc())
                                           .execution_options(**tenancy.ALL_TENANTS))).scalars().all():
            if x509.load_pem_x509_csr(candidate.csr.encode()).public_key().public_numbers() == numbers:
                row = candidate
                break
        if row is None:
            raise PushError("Zu diesem Zertifikat fehlt der private Schlüssel. Es gehört zu keiner Anfrage aus "
                            "RIMPERIO - bitte die .p12-Datei oder den Schlüssel dazu hochladen.")
    elif key.public_key().public_numbers() != cert.public_key().public_numbers():
        raise PushError("Schlüssel und Zertifikat gehören nicht zusammen.")
    before = (await db.execute(select(MdmPushCert).where(own, MdmPushCert.status == "active")
                               .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    for old in before:
        if old.topic == topic or (row is not None and old.id == row.id):
            continue
        bound = (await db.execute(select(MdmDevice.id).where(MdmDevice.push_cert_id == old.id,
                                                             MdmDevice.status == "enrolled").limit(1)
                                  .execution_options(**tenancy.ALL_TENANTS))).first()
        if bound:
            raise PushError("Dieses Zertifikat hat ein anderes Thema als das bisherige. Damit wären alle iPhones "
                            "neu zu registrieren. Bitte im Portal beim vorhandenen Zertifikat auf „Renew“ "
                            "klicken - mit demselben Apple-Account.")
    if row is None:
        row = MdmPushCert(tenant_id=tenant_id)
        db.add(row)
        await db.flush()
        await store.put(db, f"push/{row.id}", pki.key_pem(key), tenant_id)
    row.status, row.topic, row.cert = "active", topic, pki.pem(cert)
    row.subject = cert.subject.rfc4514_string()[:255]
    row.not_after, row.error, row.checked_at = pki.not_after(cert), "", None
    row.apple_id = apple_id or row.apple_id or ""
    for old in before:
        if old.id != row.id:
            old.status = "replaced"
            forget(old.id)
    await db.flush()
    await db.execute(update(MdmDevice).where(MdmDevice.push_cert_id.in_([o.id for o in before] or [0]))
                     .values(push_cert_id=row.id, push_error="").execution_options(**tenancy.ALL_TENANTS))
    await store.delete(db, f"push/{row.id}/exchange")
    await db.commit()
    forget(row.id)
    return row


async def check(db: AsyncSession, row: MdmPushCert) -> Tuple[bool, str]:
    """Verbindung zu Apple prüfen - ohne ein Gerät zu brauchen.

    Ein Push an ein erfundenes Gerät: nimmt Apple das Zertifikat an, beschwert
    es sich über das Gerät - genau das ist hier die gute Nachricht."""
    fake = MdmDevice(push={"token": "0" * 64, "magic": "test", "topic": row.topic})
    ok, text = await send(db, fake, row)
    good = ok or text in (REASONS["BadDeviceToken"], REASONS["Unregistered"], REASONS["DeviceTokenNotForTopic"])
    row.checked_at, row.error = datetime.utcnow(), "" if good else text[:500]
    await db.commit()
    return good, "" if good else text


def public(row: MdmPushCert) -> Dict[str, Any]:
    from ..rmm import iso
    days = (row.not_after - datetime.utcnow()).days if row.not_after else None
    return {"id": row.id, "status": row.status, "topic": row.topic or "", "apple_id": row.apple_id or "",
            "not_after": iso(row.not_after), "days_left": days, "checked_at": iso(row.checked_at),
            "error": row.error or "", "created_at": iso(row.created_at), "shared": row.tenant_id is None}
