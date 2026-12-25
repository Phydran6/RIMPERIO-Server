# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.13.30.00
# Beschreibung: RIMPERIO - deklarative Verwaltung (Apple, ab iOS 15/16): Soll beschreiben, Ist melden lassen
# ==============================================================================
"""
Bei der deklarativen Verwaltung bekommt das Gerät keine Befehle, sondern eine
Beschreibung des Soll-Zustands. Es setzt ihn selbst um, hält ihn ein und meldet
Änderungen von sich aus - ohne dass der Server nachfragt.

Ablauf: Der Server schickt den Befehl ``DeclarativeManagement`` mit einer
Prüfsumme über alles (``DeclarationsToken``). Weicht sie von der des Geräts ab,
holt es sich erst die Liste (``declaration-items``) und dann jede geänderte
Beschreibung einzeln. Entscheidend ist dabei ``ServerToken``: er muss sich
genau dann ändern, wenn sich der Inhalt ändert - hier eine Prüfsumme des Inhalts.

Seit iOS 27 gibt es Betriebssystem-Updates NUR noch auf diesem Weg.
"""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmDevice, MdmOrg, MdmProfile
from . import catalog, links, profiles, store
from . import org as orgs

PREFIX = "de.phytech.rimperio"
CONFIGURATION, ASSET, ACTIVATION, MANAGEMENT = "Configurations", "Assets", "Activations", "Management"
PATHS = {"configuration": CONFIGURATION, "asset": ASSET, "activation": ACTIVATION, "management": MANAGEMENT}
# Was das Gerät von sich aus melden soll. Nicht dabei: Konten des Benutzers (geht
# niemanden etwas an) und Push-Angaben (kommen beim Check-in).
SUBSCRIBE = [
    "app.managed.list", "device.model.marketing-name", "device.model.number", "device.model.identifier",
    "device.identifier.serial-number", "device.operating-system.version", "device.operating-system.build-version",
    "device.operating-system.marketing-name", "device.operating-system.supplemental.build-version",
    "device.operating-system.supplemental.extra-version", "device.power.battery-health", "device.system.health",
    "management.client-capabilities", "management.declarations", "passcode.is-compliant", "passcode.is-present",
    "security.certificate.list", "security.lockdown-mode", "softwareupdate.beta-enrollment",
    "softwareupdate.device-id", "softwareupdate.failure-reason", "softwareupdate.install-reason",
    "softwareupdate.install-state", "softwareupdate.pending-version", "mdm.is-shared-ipad",
]


def declaration_id(profile_id: int, section_id: str) -> str:
    return f"{PREFIX}.p{profile_id}.{section_id}"


def _token(kind: str, payload: Any) -> str:
    raw = json.dumps([kind, payload], sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()[:40]


def _add(out: Dict[str, Dict[str, Any]], section: str, kind: str, identifier: str, payload: Dict[str, Any]) -> None:
    out[identifier] = {"section": section, "Type": kind, "Identifier": identifier,
                       "ServerToken": _token(kind, payload), "Payload": payload}


def _enrollment(device: MdmDevice) -> str:
    return "user" if profiles.is_byod(device) else "supervised" if device.supervised else "device"


def subscriptions(device: MdmDevice) -> List[str]:
    have, enrollment = catalog.version_tuple(device.os_version), _enrollment(device)
    known = {s["name"]: s for s in catalog.meta()["status"]}
    return [name for name in SUBSCRIBE if name in known and have >= catalog.version_tuple(known[name]["os"])
            and enrollment in (known[name].get("enr") or [enrollment])]


# -----------------------------------------------------------------------------
# Soll-Zustand eines Geräts
# -----------------------------------------------------------------------------
async def build(db: AsyncSession, device: MdmDevice, org: MdmOrg,
                assigned: List[Tuple[MdmProfile, List[dict]]], update: Optional[Dict[str, str]] = None,
                rounds: Optional[Dict[int, int]] = None) -> Dict[str, Dict[str, Any]]:
    """Alle Deklarationen für dieses Gerät. ``assigned``: Richtlinie und ihre deklarativen Bausteine.
    ``rounds``: steigt, wenn die Zertifikate einer Richtlinie neu ausgestellt werden sollen."""
    out: Dict[str, Dict[str, Any]] = {}
    if not profiles.ddm_ready(device):
        return out
    _add(out, MANAGEMENT, "com.apple.management.organization-info", f"{PREFIX}.org",
         {k: v for k, v in (("Name", orgs.display_name(org)), ("Email", org.email or ""),
                            ("URL", str((org.settings or {}).get("support_url") or ""))) if v})
    _add(out, MANAGEMENT, "com.apple.management.server-capabilities", f"{PREFIX}.caps",
         {"Version": "1.0.0", "SupportedFeatures": {}})
    status_id, base = f"{PREFIX}.status", [f"{PREFIX}.status"]
    _add(out, CONFIGURATION, "com.apple.configuration.management.status-subscriptions", status_id,
         {"StatusItems": [{"Name": name} for name in subscriptions(device)]})
    if update:
        _add(out, CONFIGURATION, "com.apple.configuration.softwareupdate.enforcement.specific", f"{PREFIX}.update", update)
        base.append(f"{PREFIX}.update")
    _add(out, ACTIVATION, "com.apple.activation.simple", f"{PREFIX}.act.base", {"StandardConfigurations": base})

    known = profiles.variables(device, org)
    for profile, sections in assigned:
        refs = {s["id"]: declaration_id(profile.id, s["id"]) for s in sections}
        active: List[str] = []
        for section in sections:
            item = catalog.get(section["type"])
            values = profiles.substitute(section.get("values") or {}, known)
            if item["kind"] == "asset":
                payload = await _asset(db, org, device, profile, section, values, (rounds or {}).get(profile.id, 0))
                _add(out, ASSET, section["type"], refs[section["id"]], payload)
                continue
            payload = _json(profiles.convert(section["type"], item.get("keys") or [], values, refs))
            _add(out, CONFIGURATION, section["type"], refs[section["id"]], payload)
            active.append(refs[section["id"]])
        if active:
            _add(out, ACTIVATION, "com.apple.activation.simple", f"{PREFIX}.act.p{profile.id}",
                 {"StandardConfigurations": active})
    return out


def _json(value: Any) -> Any:
    """Deklarationen sind JSON: Dateien als Base64, Zeiten als Text."""
    if isinstance(value, bytes):
        return base64.b64encode(value).decode("ascii")
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, dict):
        return {k: _json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json(v) for v in value]
    return value


async def _asset(db: AsyncSession, org: MdmOrg, device: MdmDevice, profile: MdmProfile, section: dict,
                 values: Dict[str, Any], cert_round: int = 0) -> Dict[str, Any]:
    if section["type"] == "com.apple.asset.useridentity":
        return {k: v for k, v in values.items() if v}
    # Kennwörter stehen nie in der Deklaration: dort steht nur, wo das Gerät sie
    # holt. Die Prüfsumme der Werte in der Adresse sorgt dafür, dass eine
    # Änderung ankommt.
    stamp = _token(section["type"], [values, profile.version if _has_secret(values) else 0, cert_round])[:16]
    token = await links.make(db, org, "asset", {"d": device.id, "p": profile.id, "s": section["id"], "v": stamp})
    payload: Dict[str, Any] = {
        "Reference": {"DataURL": links.url(org, f"/api/mdm/apple/asset/{token}"),
                      "ContentType": content_type(section["type"], values)},
        "Authentication": {"Type": "None"},
    }
    if values.get("Accessible"):
        payload["Accessible"] = values["Accessible"]
    return payload


def _has_secret(value: Any) -> bool:
    if catalog.is_secret(value):
        return True
    if isinstance(value, dict):
        return any(_has_secret(v) for v in value.values())
    return isinstance(value, list) and any(_has_secret(v) for v in value)


def content_type(kind: str, values: Dict[str, Any]) -> str:
    if kind == "com.apple.asset.data":
        return str(values.get("ContentType") or "application/octet-stream")
    return "application/pkcs1" if kind == "com.apple.asset.credential.certificate" else "application/json"


async def asset_content(db: AsyncSession, org: MdmOrg, device: MdmDevice, profile: MdmProfile,
                        section: dict) -> Tuple[bytes, str]:
    """Inhalt eines Bausteins, den das Gerät gerade abholt: (Daten, Dateityp)."""
    secrets = await store.get_json(db, f"profile/{profile.id}")
    values = profiles.substitute(catalog.join_secrets(section.get("values") or {}, secrets),
                                 profiles.variables(device, org))
    kind, mime = section["type"], content_type(section["type"], values)
    if kind in ("com.apple.asset.data", "com.apple.asset.credential.certificate"):
        return catalog.decode(values["File"]), mime
    if kind == "com.apple.asset.credential.scep":
        if values.get("Own", True):
            value, common = await profiles.client_challenge(db, org, device, values, f"{profile.id}/{section['id']}")
            document = profiles.scep_content(org, value, common_name=common, keysize=int(values.get("Keysize") or 2048))
            await db.commit()
        else:
            document = {k: values[k] for k in ("URL", "Name", "Challenge", "Keysize") if values.get(k)}
            document.update({"Key Type": "RSA", "Key Usage": 5, "Subject": catalog.parse_x500(
                values.get("Subject") or f"CN={values.get('CommonName') or device.serial or 'iPhone'}")})
            alt = {name: values[key] for name, key in (("rfc822Name", "Email"), ("ntPrincipalName", "UPN"),
                                                       ("dNSName", "DNS")) if values.get(key)}
            if alt:
                document["SubjectAltName"] = alt
    else:
        document = {k: v for k, v in values.items() if k != "Accessible"}
        if kind == "com.apple.asset.credential.acme":
            document["Subject"] = catalog.parse_x500(values.get("Subject") or "CN=iPhone")
    return json.dumps(document, ensure_ascii=False).encode(), mime


# -----------------------------------------------------------------------------
# Antworten an das Gerät
# -----------------------------------------------------------------------------
def declarations_token(declarations: Dict[str, Dict[str, Any]]) -> str:
    basis = sorted((d["Identifier"], d["ServerToken"]) for d in declarations.values())
    return hashlib.sha256(json.dumps(basis).encode()).hexdigest()[:40]


def tokens(declarations: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    return {"SyncTokens": {"DeclarationsToken": declarations_token(declarations),
                           "Timestamp": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}}


def items(declarations: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, List[Dict[str, str]]] = {name: [] for name in PATHS.values()}
    for declaration in declarations.values():
        out[declaration["section"]].append({"Identifier": declaration["Identifier"],
                                            "ServerToken": declaration["ServerToken"]})
    return {"Declarations": out, "DeclarationsToken": declarations_token(declarations)}


def answer(declarations: Dict[str, Dict[str, Any]], endpoint: str) -> Optional[Dict[str, Any]]:
    """Antwort auf eine Anfrage des Geräts - None heißt 404 (Gerät entfernt die Deklaration)."""
    if endpoint == "tokens":
        return tokens(declarations)
    if endpoint == "declaration-items":
        return items(declarations)
    parts = endpoint.split("/", 2)
    if len(parts) == 3 and parts[0] == "declaration" and parts[1] in PATHS:
        found = declarations.get(parts[2])
        if found and found["section"] == PATHS[parts[1]]:
            return {k: found[k] for k in ("Type", "Identifier", "ServerToken", "Payload")}
    return None


# -----------------------------------------------------------------------------
# Statusberichte
# -----------------------------------------------------------------------------
def merge(old: Dict[str, Any], report: Dict[str, Any]) -> Dict[str, Any]:
    """Statusbericht einarbeiten. Listen kommen stückweise: nur Geändertes, Entferntes mit ``_removed``."""
    new = report.get("StatusItems") or {}
    if report.get("FullReport"):
        old = {k: v for k, v in (old or {}).items() if k == "_errors"}

    def join(a: Any, b: Any) -> Any:
        if isinstance(a, dict) and isinstance(b, dict):
            out = dict(a)
            for key, value in b.items():
                out[key] = join(a.get(key), value)
            return out
        if isinstance(b, list) and b and all(isinstance(v, dict) and "identifier" in v for v in b):
            known = {v["identifier"]: v for v in a or [] if isinstance(v, dict) and "identifier" in v} \
                if isinstance(a, list) else {}
            for value in b:
                if value.get("_removed"):
                    known.pop(value["identifier"], None)
                else:
                    known[value["identifier"]] = value
            return list(known.values())
        return b

    merged = join(old or {}, new)
    # Deklarationen meldet das Gerät immer vollständig, nie stückweise.
    declarations = ((new.get("management") or {}).get("declarations"))
    if declarations is not None:
        merged.setdefault("management", {})["declarations"] = declarations
    if report.get("Errors"):
        merged["_errors"] = report["Errors"][:20]
    elif report.get("FullReport"):
        merged.pop("_errors", None)
    return merged


def pick(status: Dict[str, Any], path: str) -> Any:
    """``pick(status, "softwareupdate.install-state")``."""
    value: Any = status or {}
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def states(status: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Deklaration -> {active, valid, token, reason}."""
    out: Dict[str, Dict[str, Any]] = {}
    for group in (pick(status, "management.declarations") or {}).values():
        for entry in group if isinstance(group, list) else []:
            if not isinstance(entry, dict) or not entry.get("identifier"):
                continue
            reasons = [str(r.get("description") or r.get("code") or "") for r in entry.get("reasons") or []
                       if isinstance(r, dict)]
            out[entry["identifier"]] = {"active": bool(entry.get("active")), "valid": entry.get("valid") or "unknown",
                                        "token": entry.get("server-token") or "", "reason": "; ".join(reasons)[:400]}
    return out


def as_plist_data(value: Dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode()


__all__ = ["build", "answer", "tokens", "merge", "states", "pick", "asset_content"]
