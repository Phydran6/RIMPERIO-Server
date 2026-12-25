# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.12.30.00
# Beschreibung: RIMPERIO - Katalog aller MDM-Einstellungen, Prüfung der Eingaben
# ==============================================================================
"""
Woher die Einstellungen kommen:

* ``schema/apple.json``    - aus Apples veröffentlichtem Schema erzeugt
  (``scripts/mdm-catalog.py``). Kommt eine neue iOS-Version, wird die Datei neu
  erzeugt; neue Schalter stehen dann ohne Programmierung in der Oberfläche.
* ``schema/de.json``       - deutsche Bezeichnungen, von Hand gepflegt
* ``schema/rimperio.json`` - eigene Bausteine
* ``schema/android.json``  - Einstellungen des Android-Agents (gleicher Aufbau)

Die Oberfläche baut ihre Formulare aus genau diesen Angaben, und der Server
prüft damit, was hereinkommt. Eine zweite Liste gibt es nicht.
"""
from __future__ import annotations

import base64
import binascii
import functools
import json
import re
import secrets as pysecrets
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DIR = Path(__file__).parent / "schema"

# Felder, deren Inhalt nie in der Datenbanktabelle oder einer Antwort steht.
SECRET_KEYS = {
    "AuthPassword", "CalDAVPassword", "CardDAVPassword", "CertificatePassword", "Challenge", "HTTPProxyPassword",
    "IncomingPassword", "LDAPAccountPassword", "OutgoingPassword", "PIRAuthenticationToken", "Password",
    "ProxyPassword", "RemovalPassword", "SharedSecret", "SubCalAccountPassword", "UserPassword", "XAuthPassword",
    "password",
}
SECRET_AT = {("com.apple.security.pkcs12", "PayloadContent"), ("com.apple.configuration.softwareupdate.settings", "Token")}
# Verweise auf einen anderen Baustein derselben Richtlinie: Feld -> erlaubte Arten.
CERT_IDENTITY = ["com.apple.security.pkcs12", "com.apple.security.scep", "com.apple.security.acme",
                 "rimperio.device-cert"]
CERT_ANCHOR = ["com.apple.security.root", "com.apple.security.pkcs1", "com.apple.security.pem"]
REFS = {
    "PayloadCertificateUUID": CERT_IDENTITY, "ResourcePayloadCertificateUUID": CERT_IDENTITY,
    "SMIMESigningCertificateUUID": CERT_IDENTITY, "SMIMEEncryptionCertificateUUID": CERT_IDENTITY,
    "certificateUUID": CERT_IDENTITY, "PayloadCertificateAnchorUUID": CERT_ANCHOR,
    "CertificateAnchorUUID": CERT_ANCHOR, "LeaderPayloadCertificateAnchorUUID": CERT_ANCHOR,
    "MemberPayloadCertificateAnchorUUID": CERT_ANCHOR,
}
# Felder, die der Server selbst füllt (Kennung für „VPN nur für diese App“ usw.)
AUTO_UUID = {"com.apple.vpn.managed.applayer": "VPNUUID", "com.apple.webcontent-filter": "ContentFilterUUID",
             "com.apple.dnsProxy.managed": "DNSProxyUUID", "com.apple.relay.managed": "RelayUUID"}
FILE_KEYS = {"com.apple.security.root": ".cer,.crt,.pem,.der", "com.apple.security.pkcs1": ".cer,.crt,.pem,.der",
             "com.apple.security.pem": ".pem,.crt,.cer", "com.apple.security.pkcs12": ".p12,.pfx",
             "com.apple.font": ".ttf,.otf"}
MAX_DATA = 12 * 1024 * 1024
VARIABLE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")
VERSION = re.compile(r"^\d{1,3}(\.\d{1,3}){0,2}$")
VARIABLES = {
    "device.serial": "Seriennummer", "device.name": "Gerätename", "device.udid": "UDID", "device.model": "Modell",
    "device.imei": "IMEI", "device.id": "Nummer in RIMPERIO", "user.name": "Name der Person",
    "user.email": "Mailadresse der Person", "user.login": "Teil vor dem @ der Mailadresse", "org.name": "Firma",
}


class CatalogError(ValueError):
    """Eingaben passen nicht: Liste von Klartext-Meldungen in ``problems``."""

    def __init__(self, problems: List[str]):
        super().__init__("; ".join(problems[:8]))
        self.problems = problems


def _load(name: str) -> Dict[str, Any]:
    path = DIR / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _pretty(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name.replace("_", " ")).strip()


def _finish(item_type: str, keys: Optional[List[dict]], de: Dict[str, Any], own: Dict[str, str], top: bool) -> List[dict]:
    """Bezeichnungen eintragen und Sonderfelder kennzeichnen (Geheimnis, Verweis, Datei)."""
    out: List[dict] = []
    for raw in keys or []:
        key = dict(raw)
        name = key.get("k") or ""
        label = own.get(name) or de["keys"].get(name)
        key["l"] = label or key.get("l") or _pretty(name)
        if label:
            key["de"] = 1
        values = de["enums"].get(name)
        if values and key.get("e"):
            known = {str(v): values[str(v)] for v in key["e"] if str(v) in values}
            if known:
                key["ev"] = {**known, **(key.get("ev") or {})}
        if name in SECRET_KEYS or (item_type, name) in SECRET_AT:
            key["secret"] = True
        if name in REFS and "asset" not in key:
            key["ref"] = REFS[name]
        elif key.get("asset"):
            key["ref"] = key["asset"]
        elif name.endswith("AssetReference"):
            key["ref"] = ["com.apple.asset.data"]
        if name in AUTO_UUID.values() and top and AUTO_UUID.get(item_type) == name:
            key["auto"] = True
        if key["t"] == "data" and name in ("PayloadContent", "Font") and item_type in FILE_KEYS:
            key["file"] = FILE_KEYS[item_type]
        if name == "Subject" and key["t"] == "array":
            # Apples verschachtelte Listen [[["CN","x"]]] tippt niemand - dafür steht hier Text.
            key.update(t="string", fmt2="x500", d="Zum Beispiel CN={{device.serial}},O=Muster GmbH")
            key.pop("keys", None)
        if key.get("keys"):
            key["keys"] = _finish(item_type, key["keys"], de, own, False)
        out.append(key)
    return out


@functools.lru_cache(maxsize=1)
def items() -> Dict[str, Dict[str, Any]]:
    """Alle Bausteine: Art -> Beschreibung samt Feldern."""
    apple, de, own, android = _load("apple.json"), _load("de.json"), _load("rimperio.json"), _load("android.json")
    out: Dict[str, Dict[str, Any]] = {}
    for item_type, raw in apple["items"].items():
        item = dict(raw)
        group, title, text = (de["items"].get(item_type) or ["device", raw.get("title") or item_type, ""])
        form = own["forms"].get(item_type)
        item.update(type=item_type, platform="apple", group=group, title=title, text=text or raw.get("text", ""),
                    title_en=raw.get("title") or "", keys=form or _finish(item_type, raw.get("keys"), de,
                                                                          de["own"].get(item_type) or {}, True))
        out[item_type] = item
    for item_type, raw in own["items"].items():
        out[item_type] = {**raw, "type": item_type, "platform": "apple", "own": True}
    for item_type, raw in (android.get("items") or {}).items():
        out[item_type] = {**raw, "type": item_type, "platform": "android"}
    return out


@functools.lru_cache(maxsize=1)
def meta() -> Dict[str, Any]:
    apple, de, android = _load("apple.json"), _load("de.json"), _load("android.json")
    return {"source": apple.get("source") or {}, "groups": de["groups"],
            "android_groups": android.get("groups") or [], "status": apple.get("status") or [],
            "skip": [{**s, "l": de["skip"].get(s["key"], s.get("title") or s["key"])} for s in apple.get("skip") or []],
            "variables": VARIABLES}


def get(item_type: str) -> Optional[Dict[str, Any]]:
    return items().get(item_type)


def title(item_type: str) -> str:
    item = get(item_type)
    return item["title"] if item else item_type


def summary(platform: Optional[str] = None) -> List[Dict[str, Any]]:
    """Auswahl „Baustein hinzufügen“ - ohne die Felder."""
    out = []
    for item in items().values():
        if platform and item["platform"] != platform:
            continue
        out.append({k: item[k] for k in ("type", "platform", "kind", "group", "title", "text", "os", "dep", "rem",
                                         "multi", "s", "nb", "own", "mode") if item.get(k) not in (None, "")})
    return sorted(out, key=lambda i: (i.get("own") is None, i["title"].lower()))


def search(text: str, platform: Optional[str] = None, limit: int = 60) -> List[Dict[str, Any]]:
    """„Kamera“ -> alle Schalter, in deren Bezeichnung, Name oder Erklärung das vorkommt."""
    words = [w for w in re.split(r"\s+", (text or "").lower()) if w]
    hits: List[Tuple[int, Dict[str, Any]]] = []
    if not words:
        return []

    def walk(item: Dict[str, Any], keys: Iterable[dict], path: Tuple[str, ...]) -> None:
        for key in keys or ():
            label, name = str(key.get("l") or ""), str(key.get("k") or "")
            hay = f"{label} {name} {key.get('d') or ''}".lower()
            if all(w in hay for w in words):
                rank = 0 if all(w in label.lower() for w in words) else 1 if all(w in name.lower() for w in words) else 2
                hits.append((rank, {"type": item["type"], "title": item["title"], "path": [*path, name],
                                    "label": label, "text": str(key.get("d") or "")[:160]}))
            walk(item, key.get("keys") or (), (*path, name))

    for item in items().values():
        if platform and item["platform"] != platform:
            continue
        hay = f"{item['title']} {item['type']} {item.get('text') or ''}".lower()
        if all(w in hay for w in words):
            hits.append((0, {"type": item["type"], "title": item["title"], "path": [], "label": item["title"],
                             "text": item.get("text") or ""}))
        walk(item, item.get("keys") or (), ())
    hits.sort(key=lambda h: h[0])
    return [h[1] for h in hits[:limit]]


# -----------------------------------------------------------------------------
# Prüfen
# -----------------------------------------------------------------------------
def has_variable(value: Any) -> bool:
    return isinstance(value, str) and "{{" in value


def is_secret(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == {"$secret"}


def parse_x500(text: str) -> List[List[List[str]]]:
    """``CN=iPhone,O=Muster GmbH`` -> Apples Schreibweise. Komma im Wert: ``\\,``."""
    out: List[List[List[str]]] = []
    for part in re.split(r"(?<!\\),", text or ""):
        part = part.strip()
        if not part:
            continue
        name, sep, value = part.partition("=")
        if not sep or not value.strip():
            raise ValueError(f"„{part}“ - erwartet wird zum Beispiel CN=Name")
        out.append([[name.strip(), value.strip().replace("\\,", ",")]])
    return out


def decode(value: str) -> bytes:
    """Base64 aus der Oberfläche, auch als data:-Adresse."""
    if value.startswith("data:"):
        value = value.partition(",")[2]
    return base64.b64decode("".join(value.split()), validate=True)


def _check_value(key: dict, value: Any, path: str, problems: List[str]) -> Any:
    kind = key["t"]
    if is_secret(value):
        return value
    if kind == "string":
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            problems.append(f"{path}: Text erwartet")
            return None
        value = str(value)
        if key.get("e") and value not in [str(e) for e in key["e"]] and not has_variable(value):
            problems.append(f"{path}: „{value}“ ist nicht erlaubt")
        if key.get("fmt") and not has_variable(value) and not re.search(key["fmt"], value) \
                and not (key.get("ref") and re.fullmatch(r"[a-z0-9]{4,16}", value)):
            problems.append(f"{path}: falsches Format")
        if key.get("fmt2") == "x500":
            try:
                parse_x500(value)
            except ValueError as exc:
                problems.append(f"{path}: {exc}")
        for name in VARIABLE.findall(value):
            if name not in VARIABLES:
                problems.append(f"{path}: Platzhalter {{{{{name}}}}} gibt es nicht")
        return value
    if kind in ("integer", "real"):
        if isinstance(value, bool):
            problems.append(f"{path}: Zahl erwartet")
            return None
        try:
            number: Any = float(value) if kind == "real" else int(value)
            if kind == "integer" and isinstance(value, float) and value != number:
                raise ValueError
        except (TypeError, ValueError):
            problems.append(f"{path}: {'Zahl' if kind == 'real' else 'ganze Zahl'} erwartet")
            return None
        if key.get("e") and number not in key["e"]:
            problems.append(f"{path}: {number} ist nicht erlaubt")
        if key.get("min") is not None and number < key["min"]:
            problems.append(f"{path}: mindestens {key['min']}")
        if key.get("max") is not None and number > key["max"]:
            problems.append(f"{path}: höchstens {key['max']}")
        return number
    if kind == "boolean":
        if not isinstance(value, bool):
            problems.append(f"{path}: Ja oder Nein erwartet")
            return None
        return value
    if kind == "date":
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00")).strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            problems.append(f"{path}: Datum erwartet (JJJJ-MM-TTThh:mm:ssZ)")
            return None
    if kind == "data":
        try:
            raw = decode(str(value))
        except (binascii.Error, ValueError):
            problems.append(f"{path}: Datei nicht lesbar")
            return None
        if len(raw) > MAX_DATA:
            problems.append(f"{path}: Datei ist größer als {MAX_DATA // 1024 // 1024} MB")
            return None
        return base64.b64encode(raw).decode("ascii")
    if kind == "array":
        if not isinstance(value, list):
            problems.append(f"{path}: Liste erwartet")
            return None
        element = (key.get("keys") or [{"k": "", "t": "any"}])[0]
        if key.get("ref") and element["t"] == "string":
            element = {**element, "ref": key["ref"], "fmt": None}
        out = [_check_value(element, v, f"{path} [{i + 1}]", problems) for i, v in enumerate(value)]
        return [v for v in out if v is not None]
    if kind == "dictionary":
        if not isinstance(value, dict):
            problems.append(f"{path}: Felder erwartet")
            return None
        return _check_dict(key.get("keys") or [], value, path, problems)
    return value                                                    # any


def _empty(value: Any) -> bool:
    return value is None or value == "" or value == {} or value == []


def _check_dict(keys: List[dict], values: Dict[str, Any], path: str, problems: List[str]) -> Dict[str, Any]:
    known = {k["k"]: k for k in keys}
    free = next((k for k in keys if str(k.get("k", "")).startswith("ANY")), None)
    out: Dict[str, Any] = {}
    for name, value in values.items():
        if _empty(value):
            continue
        key = known.get(name)
        label = f"{path}: {key['l']}" if key else f"{path}: {name}"
        if key is None or key is free:
            if free is None and keys:
                problems.append(f"{label} gibt es hier nicht")
                continue
            if free is not None and free["t"] != "any":
                out[name] = _check_value(free, value, label, problems)
                continue
            out[name] = value
            continue
        checked = _check_value(key, value, label, problems)
        if not _empty(checked):
            out[name] = checked
    for name, key in known.items():
        if key.get("r") and key is not free and name not in out and key.get("def") is None and not key.get("auto"):
            problems.append(f"{path}: „{key['l']}“ fehlt")
    return out


def check(item_type: str, values: Dict[str, Any]) -> Dict[str, Any]:
    """Eingaben eines Bausteins prüfen und bereinigen. Wirft CatalogError."""
    item = get(item_type)
    if item is None:
        raise CatalogError([f"Baustein {item_type} gibt es nicht"])
    problems: List[str] = []
    out = _check_dict(item.get("keys") or [], values or {}, item["title"], problems)
    if problems:
        raise CatalogError(problems)
    return out


# -----------------------------------------------------------------------------
# Geheimnisse abtrennen und einsetzen
# -----------------------------------------------------------------------------
def split_secrets(item_type: str, values: Dict[str, Any], known: Dict[str, str]) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Kennwörter herausnehmen: (Werte mit Merkern, {Merker: Klartext}).

    Schickt die Oberfläche einen Merker zurück (Feld nicht angefasst), bleibt der
    bisherige Inhalt; unbekannte Merker fallen weg - sonst ließe sich mit einem
    geratenen Merker fremder Inhalt einbinden.
    """
    item = get(item_type) or {}
    kept: Dict[str, str] = {}

    def walk(keys: List[dict], data: Dict[str, Any]) -> Dict[str, Any]:
        by_name = {k["k"]: k for k in keys}
        out: Dict[str, Any] = {}
        for name, value in data.items():
            key = by_name.get(name)
            if key is None:
                out[name] = value
            elif is_secret(value):
                if key.get("secret") and value["$secret"] in known:
                    kept[value["$secret"]] = known[value["$secret"]]
                    out[name] = value
            elif key.get("secret") and isinstance(value, str) and value:
                if has_variable(value):                             # Platzhalter sind kein Geheimnis
                    out[name] = value
                    continue
                marker = pysecrets.token_hex(6)
                kept[marker] = value
                out[name] = {"$secret": marker}
            elif isinstance(value, dict) and key.get("keys"):
                out[name] = walk(key["keys"], value)
            elif isinstance(value, list) and key.get("keys") and key["keys"][0].get("keys"):
                out[name] = [walk(key["keys"][0]["keys"], v) if isinstance(v, dict) else v for v in value]
            else:
                out[name] = value
        return out

    return walk(item.get("keys") or [], values), kept


def join_secrets(value: Any, known: Dict[str, str]) -> Any:
    if is_secret(value):
        return known.get(value["$secret"])
    if isinstance(value, dict):
        return {k: v for k, v in ((k, join_secrets(v, known)) for k, v in value.items()) if v is not None}
    if isinstance(value, list):
        return [v for v in (join_secrets(v, known) for v in value) if v is not None]
    return value


def new_section_id() -> str:
    return pysecrets.token_hex(4)


# -----------------------------------------------------------------------------
# Passt ein Baustein auf ein Gerät?
# -----------------------------------------------------------------------------
def version_tuple(value: Any) -> Tuple[int, ...]:
    """Ohne Nullen am Ende - sonst wäre Android „15“ älter als „15.0“."""
    out = [int(p) for p in re.findall(r"\d+", str(value or ""))[:3]] or [0]
    while len(out) > 1 and not out[-1]:
        out.pop()
    return tuple(out)


def fits(item: Dict[str, Any], *, os_version: str, supervised: bool, byod: bool) -> str:
    """"" = passt, sonst der Grund in Klartext (Apple)."""
    have = version_tuple(os_version)
    if item.get("os") and have != (0,) and have < version_tuple(item["os"]):
        return f"braucht iOS {item['os']}"
    if item.get("rem") and have != (0,) and have >= version_tuple(item["rem"]):
        return f"gibt es seit iOS {item['rem']} nicht mehr"
    if item.get("s") and not supervised:
        return "braucht ein betreutes Gerät"
    if item.get("nb") and byod:
        return "nicht möglich auf einem privaten Gerät (Benutzerregistrierung)"
    return ""
