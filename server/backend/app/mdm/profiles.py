# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.13.00.00
# Beschreibung: RIMPERIO - aus einer Richtlinie wird ein signiertes Profil für iPhone und iPad
# ==============================================================================
"""
Eine Richtlinie besteht aus Bausteinen. Je nach Art gehen sie drei Wege:

* klassische Bausteine (WLAN, Einschränkungen ...) -> ein Profil (``InstallProfile``)
* deklarative Bausteine (``com.apple.configuration.*``) -> app/mdm/ddm.py
* Gerätename, Hintergrundbild & Co. -> Befehl ``Settings``

Was ein Gerät nicht kann (zu altes iOS, nicht betreut, privat), wird hier
weggelassen und in der Oberfläche begründet. Sonst lehnte iOS das ganze Profil
ab, nur weil ein Baustein nicht passt.
"""
from __future__ import annotations

import base64
import hashlib
import json
import plistlib
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmChallenge, MdmDevice, MdmOrg, MdmProfile
from . import catalog, links, pki, store
from . import org as orgs

RENDER = 1                              # steigt, wenn sich die Erzeugung ändert (alle Profile neu)
PREFIX = "de.phytech.rimperio.mdm"
ENROLL_ID = f"{PREFIX}.enroll"
CHALLENGE_HOURS = 24 * 7

RIGHTS_ALL = 8191
RIGHTS_PERSONAL = RIGHTS_ALL - 8 - 256  # privates Gerät: kein Löschen, keine Liste der Apps


class ProfileError(ValueError):
    """Klartext für die Oberfläche."""


def identifier(profile_id: int) -> str:
    return f"{PREFIX}.p{profile_id}"


def section_uuid(profile_uuid: str, section_id: str, extra: str = "") -> str:
    return str(uuid.uuid5(uuid.UUID(profile_uuid), section_id + extra)).upper()


def is_byod(device: MdmDevice) -> bool:
    return device.channel == "user"


# -----------------------------------------------------------------------------
# Platzhalter
# -----------------------------------------------------------------------------
def variables(device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, str]:
    email = device.user_email or ""
    return {
        "device.serial": device.serial or "", "device.name": device.name or "", "device.udid": device.udid or "",
        "device.model": device.model or device.product or "", "device.imei": device.imei or "",
        "device.id": str(device.id or ""), "user.name": device.user_name or "", "user.email": email,
        "user.login": email.partition("@")[0], "org.name": orgs.display_name(org),
    }


def substitute(value: Any, known: Dict[str, str]) -> Any:
    if isinstance(value, str):
        return catalog.VARIABLE.sub(lambda m: known.get(m.group(1), m.group(0)), value) if "{{" in value else value
    if isinstance(value, dict):
        return {k: substitute(v, known) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, known) for v in value]
    return value


def used_variables(value: Any) -> List[str]:
    return sorted(set(catalog.VARIABLE.findall(json.dumps(value, ensure_ascii=False))))


# -----------------------------------------------------------------------------
# Aufteilen
# -----------------------------------------------------------------------------
def split(profile: MdmProfile, device: MdmDevice) -> Tuple[Dict[str, List[dict]], Dict[str, str]]:
    """({"payload": [...], "ddm": [...], "settings": [...]}, {Baustein-ID: Grund, warum nicht})."""
    parts: Dict[str, List[dict]] = {"payload": [], "ddm": [], "settings": []}
    skipped: Dict[str, str] = {}
    for section in profile.content or []:
        item = catalog.get(section.get("type", ""))
        if item is None:
            skipped[section.get("id", "")] = "unbekannter Baustein"
            continue
        reason = catalog.fits(item, os_version=device.os_version or "", supervised=bool(device.supervised),
                              byod=is_byod(device))
        if not reason and item["kind"] in ("configuration", "asset") and not ddm_ready(device):
            reason = "braucht iOS 16"
        if reason:
            skipped[section["id"]] = reason
            continue
        parts[{"payload": "payload", "settings": "settings"}.get(item["kind"], "ddm")].append(section)
    return parts, skipped


def ddm_ready(device: MdmDevice) -> bool:
    """Deklarative Verwaltung gibt es ab iOS 15 (private Geräte) bzw. 16."""
    need = (15,) if is_byod(device) else (16,)
    return catalog.version_tuple(device.os_version) >= need


def want_hash(profile: MdmProfile, sections: List[dict], device: MdmDevice, org: MdmOrg, extra: Any = None) -> str:
    """Stand, den das Gerät haben soll. Ändert sich nur, wenn sich für DIESES Gerät etwas ändert."""
    known = variables(device, org)
    content = [[s["id"], s["type"], s.get("values")] for s in sections]
    basis = [RENDER, profile.uuid, profile.name, content, extra, org.name or "", bool(device.supervised),
             {name: known.get(name, "") for name in used_variables(content)}]
    return hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# -----------------------------------------------------------------------------
# Werte in die Schreibweise der Geräte bringen
# -----------------------------------------------------------------------------
def convert(item_type: str, keys: List[dict], values: Dict[str, Any], refs: Dict[str, str]) -> Dict[str, Any]:
    by_name = {k["k"]: k for k in keys}
    out: Dict[str, Any] = {}
    for name, value in values.items():
        key = by_name.get(name)
        out[name] = _convert_value(key, value, refs) if key else value
    return out


def _convert_value(key: dict, value: Any, refs: Dict[str, str]) -> Any:
    kind = key["t"]
    if value is None:
        return None
    if key.get("ref"):
        if isinstance(value, str):
            return refs.get(value, value)
        if isinstance(value, list) and all(isinstance(v, str) for v in value):
            return [refs.get(v, v) for v in value]
    if key.get("fmt2") == "x500":
        return catalog.parse_x500(value)
    if kind == "data":
        return catalog.decode(value)
    if kind == "date":
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    if kind == "real":
        return float(value)
    if kind == "dictionary" and isinstance(value, dict):
        return convert("", key.get("keys") or [], value, refs)
    if kind == "array" and isinstance(value, list) and key.get("keys"):
        return [_convert_value(key["keys"][0], v, refs) for v in value]
    return value


def read_mobileconfig(raw: bytes) -> Dict[str, Any]:
    """Profil lesen (auch signiert) und prüfen. Wirft ProfileError."""
    if not raw.lstrip()[:5] in (b"<?xml", b"<plis") and not raw.startswith(b"bplist"):
        try:
            raw = pki.open_signed(raw)[0]
        except pki.PkiError as exc:
            raise ProfileError("Die Datei ist kein lesbares Profil (.mobileconfig).") from exc
    try:
        data = plistlib.loads(raw)
    except Exception as exc:
        raise ProfileError("Die Datei ist kein lesbares Profil (.mobileconfig).") from exc
    if not isinstance(data, dict) or data.get("PayloadType") != "Configuration":
        raise ProfileError("Die Datei ist kein Profil (.mobileconfig).")
    if "EncryptedPayloadContent" in data:
        raise ProfileError("Verschlüsselte Profile gehen nicht - bitte das Original hochladen.")
    payloads = data.get("PayloadContent")
    if not isinstance(payloads, list) or not payloads:
        raise ProfileError("Das Profil ist leer.")
    for payload in payloads:
        if not isinstance(payload, dict) or not payload.get("PayloadType"):
            raise ProfileError("Das Profil enthält einen Baustein ohne Art.")
        if payload["PayloadType"] == "com.apple.mdm":
            raise ProfileError("Das ist ein Registrierungsprofil einer anderen Verwaltung - das geht nicht.")
    return data


async def challenge(db: AsyncSession, org: MdmOrg, *, purpose: str, device_id: Optional[int] = None,
                    enrollment_id: Optional[int] = None, detail: Optional[dict] = None,
                    hours: int = CHALLENGE_HOURS) -> str:
    """Einmal-Kennwort für genau ein Zertifikat (ohne commit)."""
    value = pki.random_token(24)
    db.add(MdmChallenge(tenant_id=org.tenant_id, org_id=org.id, token_hash=pki.digest(value), purpose=purpose,
                        device_id=device_id, enrollment_id=enrollment_id, detail=detail or {},
                        expires_at=datetime.utcnow() + timedelta(hours=hours)))
    await db.flush()
    return value


def scep_content(org: MdmOrg, value: str, *, common_name: str, keysize: int = 2048) -> Dict[str, Any]:
    return {"URL": links.url(org, f"/api/mdm/apple/scep/{org.uuid}"), "Name": "RIMPERIO",
            "Subject": [[["O", orgs.display_name(org)[:64]]], [["CN", (common_name or "iPhone")[:64]]]],
            "Challenge": value, "Keysize": keysize, "Key Type": "RSA", "Key Usage": 5,
            "Retries": 3, "RetryDelay": 10}


async def client_challenge(db: AsyncSession, org: MdmOrg, device: MdmDevice, values: Dict[str, Any],
                           section: str) -> Tuple[str, str]:
    """(Einmal-Kennwort, Name) für ein Zertifikat aus der eigenen Zertifizierungsstelle."""
    common = str(values.get("CommonName") or device.serial or f"device-{device.id}")
    detail = {"cn": common, "email": values.get("Email") or "", "upn": values.get("UPN") or "",
              "dns": values.get("DNS") or "", "days": int(values.get("Days") or 365), "section": section}
    return await challenge(db, org, purpose="client", device_id=device.id, detail=detail), common


async def render(db: AsyncSession, profile: MdmProfile, sections: List[dict], device: MdmDevice, org: MdmOrg) -> bytes:
    """Das Profil dieser Richtlinie für dieses Gerät - mit eingesetzten Kennwörtern, noch ohne Unterschrift."""
    secrets = await store.get_json(db, f"profile/{profile.id}")
    known = variables(device, org)
    refs = {s["id"]: section_uuid(profile.uuid, s["id"]) for s in sections}
    base = identifier(profile.id)
    payloads: List[Dict[str, Any]] = []
    for section in sections:
        item = catalog.get(section["type"])
        values = substitute(catalog.join_secrets(section.get("values") or {}, secrets), known)
        frame = {"PayloadVersion": 1, "PayloadIdentifier": f"{base}.{section['id']}",
                 "PayloadUUID": refs[section["id"]],
                 "PayloadDisplayName": section.get("name") or item["title"],
                 "PayloadOrganization": orgs.display_name(org)}
        if section["type"] == "rimperio.device-cert":
            value, common = await client_challenge(db, org, device, values, f"{profile.id}/{section['id']}")
            payloads.append({**frame, "PayloadType": "com.apple.security.scep", "PayloadContent": scep_content(
                org, value, common_name=common, keysize=int(values.get("Keysize") or 2048))})
            continue
        if section["type"] == "rimperio.mobileconfig":
            for payload in read_mobileconfig(catalog.decode(values["File"]))["PayloadContent"]:
                payload = substitute(payload, known)
                payload.setdefault("PayloadUUID", str(uuid.uuid4()).upper())
                payload.setdefault("PayloadIdentifier", f"{frame['PayloadIdentifier']}.{payload['PayloadUUID']}")
                payload.setdefault("PayloadVersion", 1)
                payloads.append(payload)
            continue
        content = convert(section["type"], item.get("keys") or [], values, refs)
        auto = catalog.AUTO_UUID.get(section["type"])
        if auto and not content.get(auto):
            content[auto] = section_uuid(profile.uuid, section["id"], ":" + auto)
        payloads.append({**content, **frame, "PayloadType": section["type"].partition("#")[0]})
    return plistlib.dumps({
        "PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": base,
        "PayloadUUID": section_uuid(profile.uuid, f"v{profile.version}"), "PayloadDisplayName": profile.name,
        "PayloadDescription": profile.description or f"Verwaltet von {orgs.display_name(org)}",
        "PayloadOrganization": orgs.display_name(org), "PayloadRemovalDisallowed": True, "PayloadContent": payloads,
    })


async def signed(db: AsyncSession, org: MdmOrg, raw: bytes) -> bytes:
    cert, key = await pki.ensure_ca(db, org)
    return pki.sign(raw, cert, key)


# -----------------------------------------------------------------------------
# Registrierungsprofil
# -----------------------------------------------------------------------------
def mdm_settings(org: MdmOrg, topic: str, *, channel: str, ownership: str, assigned_id: str = "",
                 shared: bool = False) -> Dict[str, Any]:
    """Angaben, die ein registriertes Gerät nie mehr ändern lässt. Sie werden am
    Gerät gemerkt, damit eine Erneuerung Jahre später genau dieselben trägt."""
    base = orgs.server_url(org)
    out: Dict[str, Any] = {
        "Topic": topic, "ServerURL": f"{base}/api/mdm/apple/connect", "CheckInURL": f"{base}/api/mdm/apple/checkin",
        "AccessRights": RIGHTS_PERSONAL if ownership == "personal" else RIGHTS_ALL,
        "ServerCapabilities": ["com.apple.mdm.bootstraptoken", "com.apple.mdm.token"]
        + (["com.apple.mdm.per-user-connections"] if shared else []),
    }
    if channel == "user":
        out.update(AssignedManagedAppleID=assigned_id, EnrollmentMode="BYOD")
        out.pop("AccessRights")
    return out


def enrollment_profile(org: MdmOrg, mdm: Dict[str, Any], scep_value: str, *, removable: bool = True) -> bytes:
    """Profil, mit dem ein iPhone der Verwaltung beitritt - auch zum Erneuern."""
    name = orgs.display_name(org)
    identity = section_uuid(org.uuid, "identity")
    payloads: List[Dict[str, Any]] = []
    # Steht RIMPERIO hinter einem firmeneigenen TLS-Zertifikat, muss das iPhone
    # ihm vertrauen, bevor es sich melden kann.
    tls_ca = str((org.settings or {}).get("tls_ca") or "")
    if tls_ca:
        payloads.append({"PayloadType": "com.apple.security.root", "PayloadVersion": 1,
                         "PayloadIdentifier": f"{ENROLL_ID}.tls", "PayloadUUID": section_uuid(org.uuid, "tls"),
                         "PayloadDisplayName": f"{name} – Serverzertifikat",
                         "PayloadContent": pki.der(pki.load_cert(tls_ca))})
    payloads.append({"PayloadType": "com.apple.security.scep", "PayloadVersion": 1,
                     "PayloadIdentifier": f"{ENROLL_ID}.identity", "PayloadUUID": identity,
                     "PayloadDisplayName": "Gerätezertifikat",
                     "PayloadContent": scep_content(org, scep_value, common_name="RIMPERIO MDM")})
    payloads.append({"PayloadType": "com.apple.mdm", "PayloadVersion": 1, "PayloadIdentifier": f"{ENROLL_ID}.mdm",
                     "PayloadUUID": section_uuid(org.uuid, "mdm"), "PayloadDisplayName": "Geräteverwaltung",
                     "IdentityCertificateUUID": identity, "SignMessage": True, "CheckOutWhenRemoved": True, **mdm})
    outer = {"PayloadType": "Configuration", "PayloadVersion": 1, "PayloadIdentifier": ENROLL_ID,
             "PayloadUUID": section_uuid(org.uuid, "enroll"), "PayloadDisplayName": f"{name} – Geräteverwaltung",
             "PayloadDescription": f"Damit verwaltet {name} dieses Gerät: Einstellungen, Apps, Zertifikate und "
                                   "Schutz bei Verlust.",
             "PayloadOrganization": name, "PayloadContent": payloads}
    if not removable:
        outer["PayloadRemovalDisallowed"] = True
    return plistlib.dumps(outer)


# -----------------------------------------------------------------------------
# Beim Speichern prüfen: Dateien, die sonst erst auf dem Gerät auffallen
# -----------------------------------------------------------------------------
def normalize(section: Dict[str, Any], secrets: Dict[str, str]) -> None:
    """Zertifikate und Profile prüfen und in die richtige Form bringen. Wirft ProfileError."""
    kind, values = section["type"], section.get("values") or {}
    title = section.get("name") or catalog.title(kind)
    try:
        if kind in ("com.apple.security.root", "com.apple.security.pkcs1", "com.apple.security.pem"):
            if isinstance(values.get("PayloadContent"), str):
                cert = pki.load_cert(catalog.decode(values["PayloadContent"]))
                raw = pki.pem(cert).encode() if kind.endswith("pem") else pki.der(cert)
                values["PayloadContent"] = base64.b64encode(raw).decode()
        elif kind == "com.apple.asset.credential.certificate" and isinstance(values.get("File"), str):
            values["File"] = base64.b64encode(pki.der(pki.load_cert(catalog.decode(values["File"])))).decode()
        elif kind in ("com.apple.security.pkcs12", "com.apple.asset.credential.identity"):
            field = "PayloadContent" if kind == "com.apple.security.pkcs12" else "Identity"
            plain = catalog.join_secrets(values, secrets)
            if plain.get(field):
                from cryptography.hazmat.primitives.serialization import pkcs12
                password = plain.get("Password")
                if password and catalog.has_variable(password):
                    return
                key, cert, _ = pkcs12.load_key_and_certificates(catalog.decode(plain[field]),
                                                                password.encode() if password else None)
                if key is None or cert is None:
                    raise ProfileError(f"{title}: In der Datei fehlt das Zertifikat oder der Schlüssel.")
        elif kind == "rimperio.mobileconfig":
            plain = catalog.join_secrets(values, secrets)
            read_mobileconfig(catalog.decode(plain.get("File") or ""))
    except ProfileError:
        raise
    except ValueError as exc:
        raise ProfileError(f"{title}: Datei nicht lesbar - richtige Datei und richtiges Kennwort?") from exc
