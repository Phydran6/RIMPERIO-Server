# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.20.00.00
# Beschreibung: RIMPERIO - Apple Business: Geräte, die sich beim ersten Einschalten selbst einrichten
# ==============================================================================
"""
Automatische Geräteregistrierung (Automated Device Enrollment): Geräte, die über
Apple oder einen teilnehmenden Händler gekauft wurden, stehen in Apple Business.
Dort werden sie diesem Server zugeordnet. Beim ersten Einschalten holt sich das
iPhone sein Einrichtungsprofil von Apple und meldet sich von selbst hier -
betreut, und ohne dass der Benutzer die Verwaltung entfernen kann.

Einrichtung einmalig:

1. RIMPERIO erzeugt ein Schlüsselpaar, der öffentliche Teil kommt als ``.pem``
   nach Apple Business („Server für die Geräteverwaltung“ hinzufügen).
2. Apple gibt dafür ein Token (``.p7m``) heraus, das nur RIMPERIO öffnen kann.
3. RIMPERIO legt damit Einrichtungsprofile an und weist sie Geräten zu.

Das Token gilt ein Jahr. Apple beantwortet jeden Aufruf mit ``403
T_C_NOT_SIGNED``, solange jemand die neuen Nutzungsbedingungen nicht bestätigt hat.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import plistlib
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmAdeDevice, MdmAdeProfile, MdmConnection, MdmDevice, MdmOrg
from . import links, pki, store
from . import org as orgs

logger = logging.getLogger("rimperio.mdm.ade")

URL = os.getenv("RIMPERIO_ADE_URL", "https://mdmenrollment.apple.com").rstrip("/")
AGENT = "RIMPERIO"
PROTOCOL = "10"
MESSAGES = {
    "T_C_NOT_SIGNED": "In Apple Business warten neue Nutzungsbedingungen. Bitte dort anmelden und zustimmen - "
                      "vorher arbeitet Apple keinen Auftrag ab.",
    "ACCESS_DENIED": "Apple Business verweigert den Zugriff. Wurde der Server dort gelöscht?",
    "EXHAUSTED_CURSOR": "", "INVALID_CURSOR": "", "EXPIRED_CURSOR": "", "CURSOR_REQUIRED": "",
}
_sessions: Dict[int, Tuple[str, float]] = {}


class AdeError(RuntimeError):
    def __init__(self, text: str, code: str = ""):
        super().__init__(text)
        self.code = code


# -----------------------------------------------------------------------------
# Schlüsselpaar und Token
# -----------------------------------------------------------------------------
async def prepare(db: AsyncSession, connection: MdmConnection) -> str:
    """Neues Schlüsselpaar; zurück kommt der öffentliche Teil (PEM) für Apple Business."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "RIMPERIO Apple Business")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=365 * 10)).sign(key, hashes.SHA256()))
    await store.update_json(db, f"connection/{connection.id}", connection.tenant_id,
                            next_key=pki.key_pem(key), next_cert=pki.pem(cert))
    connection.config = {**(connection.config or {}), "cert": pki.pem(cert)}
    await db.commit()
    return pki.pem(cert)


def read_token(raw: bytes, cert_pem: str, key_pem: str) -> Dict[str, str]:
    """Token-Datei (.p7m) von Apple öffnen."""
    from . import apns
    try:
        payload = message_from_bytes(raw).get_payload(decode=True) if b"Content-T" in raw[:2000] else raw
        plain = apns.open_envelope(payload or raw, pki.load_cert(cert_pem), pki.load_key(key_pem))
    except Exception as exc:
        raise AdeError("Das Token gehört nicht zu diesem Schlüssel. Bitte in Apple Business den öffentlichen "
                       "Schlüssel von RIMPERIO hochladen und danach das Token neu herunterladen.") from exc
    found = re.search(rb"-----BEGIN MESSAGE-----(.*?)-----END MESSAGE-----", plain, re.S)
    text = found.group(1) if found else plain[plain.find(b"{"):plain.rfind(b"}") + 1]
    try:
        data = json.loads(b"".join(text.splitlines()))
    except ValueError as exc:
        raise AdeError("Das Token ist nicht lesbar.") from exc
    if not all(data.get(k) for k in ("consumer_key", "consumer_secret", "access_token", "access_secret")):
        raise AdeError("Im Token fehlen Angaben.")
    return {k: str(v) for k, v in data.items()}


async def set_token(db: AsyncSession, connection: MdmConnection, raw: bytes) -> Dict[str, Any]:
    secret = await store.get_json(db, f"connection/{connection.id}")
    token, last = None, None
    # Beim Verlängern gilt meist weiter der alte Schlüssel - beide versuchen.
    for prefix in ("next_", ""):
        if secret.get(f"{prefix}key"):
            try:
                token = read_token(raw, secret[f"{prefix}cert"], secret[f"{prefix}key"])
                break
            except AdeError as exc:
                last = exc
    if token is None:
        raise last or AdeError("Bitte zuerst den öffentlichen Schlüssel erzeugen.")
    keys = {"key": secret[f"{prefix}key"], "cert": secret[f"{prefix}cert"]}
    _sessions.pop(connection.id, None)
    account = await _account(token)
    known = (connection.state or {}).get("server_uuid")
    if known and account.get("server_uuid") and account["server_uuid"] != known:
        raise AdeError("Das Token gehört zu einem anderen Server in Apple Business als bisher.")
    await store.put_json(db, f"connection/{connection.id}", {**keys, "token": token}, connection.tenant_id)
    connection.expires_at = _time(token.get("access_token_expiry"))
    connection.state = {**(connection.state or {}), **account}
    connection.config = {**(connection.config or {}), "cert": keys["cert"]}
    connection.status, connection.error = "ok", ""
    await db.commit()
    return account


def _time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


# -----------------------------------------------------------------------------
# Aufrufe (OAuth 1.0a nur für die Sitzung)
# -----------------------------------------------------------------------------
def oauth_header(method: str, url: str, token: Dict[str, str], *, nonce: str = "", stamp: str = "") -> str:
    values = {"oauth_consumer_key": token["consumer_key"], "oauth_token": token["access_token"],
              "oauth_signature_method": "HMAC-SHA1", "oauth_timestamp": stamp or str(int(time.time())),
              "oauth_nonce": nonce or secrets.token_hex(16), "oauth_version": "1.0"}

    def enc(value: str) -> str:
        return quote(str(value), safe="-._~")

    params = "&".join(f"{enc(k)}={enc(v)}" for k, v in sorted(values.items()))
    base = "&".join((method.upper(), enc(url), enc(params)))
    key = f"{enc(token['consumer_secret'])}&{enc(token['access_secret'])}"
    values["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return 'OAuth realm="ADM", ' + ", ".join(f'{k}="{enc(v)}"' for k, v in values.items())


def _fail(response: httpx.Response) -> AdeError:
    code = re.sub(r"[^A-Z_]", "", response.text.strip().strip('"')[:80].upper())
    if response.status_code == 401:
        return AdeError("Das Token von Apple Business gilt nicht mehr - bitte ein neues herunterladen.", "UNAUTHORIZED")
    return AdeError(MESSAGES.get(code) or f"Apple Business lehnt ab: {code or response.status_code}", code)


async def _session(client: httpx.AsyncClient, token: Dict[str, str]) -> str:
    url = f"{URL}/session"
    response = await client.get(url, headers={"Authorization": oauth_header("GET", url, token), "User-Agent": AGENT,
                                              "X-Server-Protocol-Version": PROTOCOL})
    if response.status_code != 200:
        raise _fail(response)
    return str(response.json().get("auth_session_token") or "")


async def _account(token: Dict[str, str]) -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            session = await _session(client, token)
            response = await client.get(f"{URL}/account", headers={
                "X-ADM-Auth-Session": session, "User-Agent": AGENT, "X-Server-Protocol-Version": PROTOCOL})
            if response.status_code != 200:
                raise _fail(response)
            data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AdeError(f"Apple Business antwortet nicht ({type(exc).__name__}).") from exc
    return {k: data[k] for k in ("server_name", "server_uuid", "org_name", "org_id", "org_email", "org_type")
            if data.get(k)}


async def call(db: AsyncSession, connection: MdmConnection, method: str, path: str,
               body: Optional[dict] = None, params: Optional[dict] = None) -> Dict[str, Any]:
    secret = await store.get_json(db, f"connection/{connection.id}")
    if not secret.get("token"):
        raise AdeError("Es ist noch kein Token aus Apple Business hinterlegt.")
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            for attempt in (1, 2):
                known = _sessions.get(connection.id)
                if known is None or known[1] < time.monotonic():
                    known = (await _session(client, secret["token"]), time.monotonic() + 150)
                    _sessions[connection.id] = known
                response = await client.request(method, f"{URL}{path}", json=body, params=params, headers={
                    "X-ADM-Auth-Session": known[0], "User-Agent": AGENT, "X-Server-Protocol-Version": PROTOCOL,
                    "Content-Type": "application/json;charset=UTF8"})
                if response.headers.get("X-ADM-Auth-Session"):
                    _sessions[connection.id] = (response.headers["X-ADM-Auth-Session"], time.monotonic() + 150)
                if response.status_code in (401, 403) and attempt == 1 and "T_C" not in response.text:
                    _sessions.pop(connection.id, None)
                    continue
                break
            if response.status_code != 200:
                raise _fail(response)
            return response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise AdeError(f"Apple Business antwortet nicht ({type(exc).__name__}).") from exc


# -----------------------------------------------------------------------------
# Geräteliste
# -----------------------------------------------------------------------------
FAMILIES = ("iPhone", "iPad", "iPod")


async def sync(db: AsyncSession, connection: MdmConnection, *, full: bool = False) -> Dict[str, int]:
    """Geräte abgleichen, danach fehlende Einrichtungsprofile zuweisen."""
    try:
        counts = await _sync(db, connection, full=full)
        counts["assigned"] = await assign_pending(db, connection)
        connection.status, connection.error = "ok", ""
    except AdeError as exc:
        connection.status, connection.error = "error", str(exc)[:500]
        await db.commit()
        raise
    connection.synced_at = datetime.utcnow()
    await db.commit()
    return counts


async def _sync(db: AsyncSession, connection: MdmConnection, *, full: bool) -> Dict[str, int]:
    state = dict(connection.state or {})
    cursor = "" if full else str(state.get("cursor") or "")
    stamp = _time(state.get("cursor_at"))
    if cursor and (stamp is None or datetime.utcnow() - stamp > timedelta(days=6)):
        cursor = ""                                                 # Apple merkt sich Änderungen sieben Tage
    fetch_all, seen, latest = not cursor, set(), {}
    while True:
        path = "/server/devices" if fetch_all else "/devices/sync"
        try:
            page = await call(db, connection, "POST", path, {"limit": 1000, **({"cursor": cursor} if cursor else {})})
        except AdeError as exc:
            if exc.code == "EXHAUSTED_CURSOR":
                break
            if exc.code in ("INVALID_CURSOR", "EXPIRED_CURSOR") and not fetch_all:
                fetch_all, cursor, seen, latest = True, "", set(), {}
                continue
            raise
        for item in page.get("devices") or []:
            serial = str(item.get("serial_number") or "")
            if serial:
                seen.add(serial)
                if serial not in latest or str(item.get("op_date") or "") >= str(latest[serial].get("op_date") or ""):
                    latest[serial] = item
        cursor = str(page.get("cursor") or cursor)
        if not page.get("more_to_follow"):
            break
    known = {d.serial: d for d in (await db.execute(select(MdmAdeDevice).where(
        MdmAdeDevice.connection_id == connection.id).execution_options(**tenancy.ALL_TENANTS))).scalars()}
    default = (await db.execute(select(MdmAdeProfile).where(
        MdmAdeProfile.connection_id == connection.id, MdmAdeProfile.is_default.is_(True)).limit(1)
        .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    added = removed = 0
    for serial, item in latest.items():
        row = known.get(serial)
        if str(item.get("op_type") or "") == "deleted":
            if row is not None and not row.removed:
                row.removed, removed = True, removed + 1
            continue
        if item.get("device_family") and item["device_family"] not in FAMILIES:
            continue
        if row is None:
            row = MdmAdeDevice(tenant_id=connection.tenant_id, connection_id=connection.id, serial=serial)
            db.add(row)
            known[serial] = row
            added += 1
        row.removed = False
        for column, key, size in (("model", "model", 128), ("description", "description", 255), ("color", "color", 64),
                                  ("family", "device_family", 32), ("profile_status", "profile_status", 16),
                                  ("assigned_by", "device_assigned_by", 200)):
            if item.get(key):
                setattr(row, column, str(item[key])[:size])
        row.assigned_at = _time(item.get("device_assigned_date")) or row.assigned_at
        if row.profile_id is None and default is not None:
            row.profile_id = default.id
    if fetch_all:
        for serial, row in known.items():
            if serial not in seen and not row.removed:
                row.removed, removed = True, removed + 1
    connection.state = {**state, "cursor": cursor, "cursor_at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "devices": len([1 for r in known.values() if not r.removed])}
    await db.commit()
    return {"seen": len(latest), "added": added, "removed": removed}


# -----------------------------------------------------------------------------
# Einrichtungsprofile
# -----------------------------------------------------------------------------
PROFILE_DEFAULTS: Dict[str, Any] = {
    "removable": False, "await_configured": True, "ignore_backup": True, "allow_pairing": True, "shared": False,
    "return_to_service": False, "wifi_profile_id": None, "min_os": "", "department": "",
    "support_phone": "", "support_email": "", "skip": [],
}


def clean_settings(values: Dict[str, Any]) -> Dict[str, Any]:
    from . import catalog
    out = dict(PROFILE_DEFAULTS)
    for key, default in PROFILE_DEFAULTS.items():
        value = values.get(key, default)
        if isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(default, list):
            known = {k["key"] for k in catalog.meta().get("skip") or []}
            out[key] = [v for v in value or [] if v in known]
        elif key == "wifi_profile_id":
            out[key] = int(value) if value else None
        else:
            out[key] = str(value or "").strip()[:200]
    if out["min_os"] and not catalog.VERSION.match(out["min_os"]):
        raise ValueError("Mindestversion bitte so angeben: 26.2")
    if out["return_to_service"] and out["shared"]:
        raise ValueError("Geteiltes iPad und automatische Rückkehr in den Dienst schließen sich aus.")
    return out


async def publish(db: AsyncSession, connection: MdmConnection, profile: MdmAdeProfile, org: MdmOrg) -> str:
    """Einrichtungsprofil bei Apple anlegen. Apple kennt kein Ändern: es entsteht jedes Mal ein neues."""
    settings = {**PROFILE_DEFAULTS, **(profile.settings or {})}
    if not orgs.server_url(org):
        raise AdeError("RIMPERIO braucht zuerst eine Adresse mit https://, unter der es von außen erreichbar ist.")
    token = await links.make(db, org, "ade", {"p": profile.id})
    url = links.url(org, f"/api/mdm/apple/ade/{token}")
    body: Dict[str, Any] = {
        "profile_name": profile.name[:125], "url": url, "is_supervised": True, "is_mandatory": True,
        "is_mdm_removable": bool(settings["removable"]), "await_device_configured": bool(settings["await_configured"]),
        "allow_pairing": bool(settings["allow_pairing"]), "do_not_use_profile_from_backup": bool(settings["ignore_backup"]),
        "is_multi_user": bool(settings["shared"]), "is_return_to_service": bool(settings["return_to_service"]),
        "org_magic": org.uuid, "skip_setup_items": settings["skip"], "devices": [],
    }
    for key, value in (("department", settings["department"] or orgs.display_name(org)),
                       ("support_phone_number", settings["support_phone"] or org.phone),
                       ("support_email_address", settings["support_email"] or org.email)):
        if value:
            body[key] = value
    if (org.settings or {}).get("tls_ca"):
        body["anchor_certs"] = [base64.b64encode(pki.der(pki.load_cert(org.settings["tls_ca"]))).decode()]
    answer = await call(db, connection, "POST", "/profile", body)
    profile.profile_uuid, profile.error = str(answer.get("profile_uuid") or ""), ""
    if not profile.profile_uuid:
        raise AdeError("Apple hat das Einrichtungsprofil nicht angenommen.")
    for row in (await db.execute(select(MdmAdeDevice).where(
            MdmAdeDevice.profile_id == profile.id, MdmAdeDevice.removed.is_(False))
            .execution_options(**tenancy.ALL_TENANTS))).scalars():
        row.profile_status = "empty"
    await db.commit()
    await assign_pending(db, connection)
    return profile.profile_uuid


async def assign_pending(db: AsyncSession, connection: MdmConnection) -> int:
    """Geräten ohne (aktuelles) Einrichtungsprofil das gewünschte zuweisen."""
    rows = (await db.execute(select(MdmAdeDevice, MdmAdeProfile).join(
        MdmAdeProfile, MdmAdeProfile.id == MdmAdeDevice.profile_id).where(
        MdmAdeDevice.connection_id == connection.id, MdmAdeDevice.removed.is_(False),
        MdmAdeDevice.profile_status.in_(("empty", "removed")), MdmAdeProfile.profile_uuid != "")
        .execution_options(**tenancy.ALL_TENANTS))).all()
    by_profile: Dict[str, List[MdmAdeDevice]] = {}
    for row, profile in rows:
        by_profile.setdefault(profile.profile_uuid, []).append(row)
    done = 0
    for profile_uuid, devices in by_profile.items():
        for start in range(0, len(devices), 1000):
            part = devices[start:start + 1000]
            answer = await call(db, connection, "POST", "/profile/devices",
                                {"profile_uuid": profile_uuid, "devices": [d.serial for d in part]})
            for device in part:
                result = str((answer.get("devices") or {}).get(device.serial) or "")
                if result == "SUCCESS":
                    device.profile_status, device.error = "assigned", ""
                    done += 1
                elif result == "THROTTLED":
                    device.error = "Apple bremst - RIMPERIO versucht es später noch einmal."
                else:
                    device.error = {"NOT_ACCESSIBLE": "Das Gerät gehört in Apple Business nicht (mehr) zu diesem Server.",
                                    "FAILED": "Apple konnte das Profil nicht zuweisen."}.get(result, result)[:255]
            await db.commit()
    return done


async def unassign(db: AsyncSession, connection: MdmConnection, serials: Iterable[str]) -> None:
    await call(db, connection, "DELETE", "/profile/devices", {"devices": list(serials)[:1000]})


async def set_discovery(db: AsyncSession, connection: MdmConnection, url: str) -> None:
    """Private Geräte: Apple leitet die Suche nach dem Server hierher (statt über die eigene Webseite)."""
    await call(db, connection, "POST", "/account-driven-enrollment/profile", {"mdm_service_discovery_url": url})
    connection.config = {**(connection.config or {}), "discovery": url}
    await db.commit()


# -----------------------------------------------------------------------------
# Was das Gerät beim Einrichten mitschickt
# -----------------------------------------------------------------------------
def machine_info(raw: bytes, *, verify: bool = True) -> Dict[str, Any]:
    """Angaben des Geräts, unterschrieben mit seinem ab Werk eingebauten Zertifikat."""
    try:
        content, signer, certs = pki.open_signed(raw)
    except pki.PkiError as exc:
        raise AdeError("Die Angaben des Geräts sind nicht unterschrieben.") from exc
    if verify and not pki.from_device_ca(signer) and not pki.chain_ok(signer, certs, pki.apple_roots()):
        logger.warning("Gerätezertifikat nicht von Apple: %s", signer.issuer.rfc4514_string())
        raise AdeError("Die Angaben stammen nicht von einem Apple-Gerät.")
    try:
        data = plistlib.loads(content)
    except Exception as exc:
        raise AdeError("Die Angaben des Geräts sind nicht lesbar.") from exc
    return data if isinstance(data, dict) else {}


async def account_token(db: AsyncSession, device: MdmDevice, service: str) -> Optional[bytes]:
    """Bestätigung für Apple, dass dieses Gerät zur selben Firma gehört wie der verwaltete Account."""
    if service != "com.apple.maid":
        return None
    own = MdmConnection.tenant_id.is_(None) if device.tenant_id is None else MdmConnection.tenant_id == device.tenant_id
    connection = (await db.execute(select(MdmConnection).where(own, MdmConnection.kind == "ade")
                                   .order_by(MdmConnection.id).limit(1)
                                   .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    server = (connection.state or {}).get("server_uuid") if connection else ""
    if not server:
        return None
    key = (await store.get_json(db, f"connection/{connection.id}")).get("key")
    if not key:
        return None
    claims = {"iss": server, "iat": int(time.time()), "jti": str(uuid.uuid4()), "service_type": service}
    return jwt.encode(claims, key, algorithm="RS256").encode()
