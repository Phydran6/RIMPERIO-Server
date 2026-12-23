# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - FRITZ!Box ueber einen Agent im selben Netz (Sonde):
#               TR-064 und Weboberflaeche, Zustand, Ereignisprotokoll, Aktionen,
#               WLAN, Portfreigaben, Anrufliste, alle TR-064-Aktionen (Katalog),
#               Konfigurationssicherung (.export) - verlangt die Box dafuer
#               eine zusaetzliche Bestaetigung (2FA), beantwortet RIMPERIO sie
#               mit dem Einmalkennwort (TOTP) aus dem Zugang der Box - oder
#               aus einem anderen Vaultwarden-Eintrag derselben Box
#               - mit TOTP nie ein Tastendruck, sondern Fehler mit den Antworten
#               der Box (ohne SID/Code)
# ==============================================================================
"""
FRITZ!Box ansprechen - ueber einen RIMPERIO-Agent als Sonde.

Steht in einem Netz ein Windows- oder Linux-Rechner mit RIMPERIO-Agent, kann
RIMPERIO die FRITZ!Box dieses Netzes ueber genau diesen Agent erreichen. Der
Agent stellt die Anfragen im eigenen Netz und schickt die Antworten zurueck
(``app/relay.py``, dieselbe Weiterleitung wie fuer ein NAS an einem anderen
Standort). Am Standort wird kein Port geoeffnet, die Box braucht keinen
Fernzugang (MyFRITZ!), und der Server muss das Netz nicht kennen.

Zwei Schnittstellen der Box:

* **TR-064** (Port 49000, Digest-Anmeldung) - Modell, FRITZ!OS, Laufzeit,
  Internetverbindung (Art, Status, externe IP, Leitungsgeschwindigkeit,
  Datenmenge), WLAN-Funknetze, Geraete im Heimnetz, FRITZ!OS-Update,
  Neustart, Update einspielen, Wake-on-LAN. Die Steueradressen liest RIMPERIO
  aus ``/tr64desc.xml`` - die Box nennt sie selbst.
* **Weboberflaeche** (``/login_sid.lua`` mit PBKDF2-Challenge, ``/data.lua``)
  - das Ereignisprotokoll mit Ereignis-ID und Gruppe. Es landet in den Logs
  unter einer eigenen Geraetezeile (``device_type = "fritzbox"``), eingestuft
  von ``app/fritzbox.py``. Die Box liefert immer ihren ganzen Puffer; doppelte
  Zeilen verwirft die Datenbank ueber den Duplikatschluessel. Gibt die
  Weboberflaeche nichts her, kommt das Protokoll ersatzweise aus TR-064
  (``GetDeviceLog``, ohne Ereignis-ID).

Benoetigt wird ein Benutzer der Box mit dem Recht *FRITZ!Box Einstellungen*
(unter *System -> FRITZ!Box-Benutzer*). Fuer TR-064 muss *Heimnetz ->
Netzwerk -> Netzwerkeinstellungen -> Zugriff fuer Anwendungen zulassen* an sein
(ab Werk an).

Zusaetzliche Bestaetigung (2FA)
-------------------------------
Fuer manche Aktionen - allen voran die Konfigurationssicherung - verlangt
FRITZ!OS eine Bestaetigung (UPnP-Fehler 866). Ueber TR-064 kennt die Box dafuer
nur Taste und Telefon (``X_AVM-DE_Auth``, ``soap_confirmed``): RIMPERIO meldet
es an die App und wartet bis zu zwei Minuten. Ohne Menschen geht es mit
einem Einmalkennwort (Authenticator-App, *System -> FRITZ!Box-Benutzer ->
Bestaetigung per App*) geht es ueber die Weboberflaeche: anmelden,
``twofactor.lua`` (``tfa_start``, dann ``tfa_googleauth`` mit dem aktuellen
Code), dann die Sicherung ueber ``/cgi-bin/firmwarecfg``. TR-064 selbst kennt
kein Einmalkennwort (AVM: X_AVM-DE_Auth nur ``button`` und ``dtmf``). Den
Zugang samt TOTP-Schluessel liest RIMPERIO bei jedem Lauf live aus
Vaultwarden - in RIMPERIO liegt nur die verschluesselte Referenz auf den
Eintrag. Scheitert das Einmalkennwort, bleibt der Weg ueber die Taste - ausser
die Box sperrt schon (867): dann verlaengert jeder Versuch nur die Sperre.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import fritzlabels, journal, relay, vault
from .models import Agent, FritzDevice

logger = logging.getLogger("rimperio.fritzbox")

DEFAULT_HOST = "fritz.box"
WEB_PORT = 80
TR064_PORT = 49000
# Zeitzone der Box (das Ereignisprotokoll hat nur Ortszeit)
BOX_TZ = "Europe/Berlin"
# So viele Heimnetz-Geraete merkt sich RIMPERIO je Box
MAX_HOSTS = 500
# Kurzer Zeitrahmen fuer die Suche, normaler fuer alles andere
PROBE_TIMEOUT = 5.0
CALL_TIMEOUT = 20.0

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
UPNP_NS = "urn:dslforum-org:device-1-0"

# Dienste, die RIMPERIO benutzt (TR-064)
SVC_DEVICEINFO = "urn:dslforum-org:service:DeviceInfo:1"
SVC_DEVICECONFIG = "urn:dslforum-org:service:DeviceConfig:1"
SVC_USERIF = "urn:dslforum-org:service:UserInterface:1"
SVC_WANCOMMON = "urn:dslforum-org:service:WANCommonInterfaceConfig:1"
SVC_WANIP = "urn:dslforum-org:service:WANIPConnection:1"
SVC_WANPPP = "urn:dslforum-org:service:WANPPPConnection:1"
SVC_HOSTS = "urn:dslforum-org:service:Hosts:1"
SVC_WLAN = "urn:dslforum-org:service:WLANConfiguration:{n}"
SVC_ONTEL = "urn:dslforum-org:service:X_AVM-DE_OnTel:1"
# Zusaetzliche Bestaetigung an der Box (2FA, AVM "TR-064 Support - Authentication")
SVC_AUTH = "urn:dslforum-org:service:X_AVM-DE_Auth:1"
# Kennzeichen einer Konfigurationssicherung der Box (erste Zeile der .export-Datei)
EXPORT_MARK = b"CONFIGURATION EXPORT"

# Feste Steueradressen der FRITZ!Box - falls /tr64desc.xml etwas nicht nennt.
FALLBACK_CONTROL = {
    SVC_DEVICEINFO: "/upnp/control/deviceinfo",
    SVC_DEVICECONFIG: "/upnp/control/deviceconfig",
    SVC_USERIF: "/upnp/control/userif",
    SVC_WANCOMMON: "/upnp/control/wancommonifconfig1",
    SVC_WANIP: "/upnp/control/wanipconnection1",
    SVC_WANPPP: "/upnp/control/wanpppconn1",
    SVC_HOSTS: "/upnp/control/hosts",
    SVC_ONTEL: "/upnp/control/x_contact",
    SVC_AUTH: "/upnp/control/x_auth",
}

# Bestaetigung an der Box: so lange wartet RIMPERIO auf den Tastendruck bzw.
# die Wahl am Telefon (AVM: die Box selbst gibt nach ein paar Minuten auf).
CONFIRM_WAIT = 120.0
CONFIRM_POLL = 2.0
CONFIRM_STATES = {
    "disabled": "an der Box abgeschaltet",
    "anotherauthprocess": "läuft gerade für einen anderen Benutzer",
    "stopped": "abgebrochen",
    "blocked": "nach zu vielen Versuchen gesperrt – bis zu 60 Minuten warten",
    "failure": "interner Fehler der Box",
}

# UPnP-/TR-064-Fehlercodes (errorCode im SOAP-Fault). Achtung: 401 ist hier
# "Invalid Action" (die Box kennt die Aktion an dieser Adresse nicht), nicht
# das HTTP-401 der Anmeldung - nur 606 heisst "keine Berechtigung".
UPNP_ERRORS = {
    "401": "Aktion unbekannt – die Box kennt sie an dieser Steueradresse nicht",
    "402": "ungültige Angaben",
    "501": "Aktion fehlgeschlagen",
    "600": "ungültiger Wert",
    "606": "Aktion nicht erlaubt – angemeldet, aber ohne Berechtigung; fehlt das Recht „FRITZ!Box Einstellungen“?",
    "713": "Index außerhalb des Bereichs",
    "714": "Eintrag nicht vorhanden",
    "820": "interner Fehler der Box",
    "866": "zusätzliche Bestätigung an der Box nötig",
    "867": "zusätzliche Bestätigung an der Box gesperrt (zu viele Versuche – bis zu 60 Minuten warten)",
    "868": "zusätzliche Bestätigung an der Box läuft bereits (bis zu 2 Minuten warten)",
}
# Nur diese Codes heissen "Anmeldung/Berechtigung" - der Rest ist ein
# gewoehnlicher Fehler, der z. B. nur einen Teil des Zustands betrifft.
UPNP_AUTH_CODES = {"606", "866", "867", "868"}


class FritzError(Exception):
    """Die Box hat abgelehnt oder ist (ueber die Sonde) nicht erreichbar."""


class FritzAuthError(FritzError):
    """Benutzer oder Kennwort falsch."""


class FritzSecondFactor(FritzAuthError):
    """Die Box verlangt eine zusaetzliche Bestaetigung (2FA, UPnP 866/867/868)."""
    code = "866"


SECOND_FACTOR_CODES = {"866", "867", "868"}
TOTP_STEP = 30
_sleep = asyncio.sleep          # in Tests ersetzbar


def _scrub(v: Any) -> Any:
    """SID und Codes aus einer Antwort der Box entfernen (fuer Protokoll und Fehlermeldung)."""
    if isinstance(v, dict):
        return {k: ("…" if k.lower() in ("sid", "token", "tfa_googleauth", "code") else _scrub(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [_scrub(x) for x in v[:10]]
    return v


def _snippet(text: str) -> str:
    """Kurzer, lesbarer Auszug aus einer HTML-/Textantwort der Box (Titel oder Anfang)."""
    text = text or ""
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    plain = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.I | re.S)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = re.sub(r"\bsid=[0-9a-f]+", "sid=…", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    head = (m.group(1).strip() + " | ") if m else ""
    return (head + plain)[:120] or "leer"


def _with_code(exc: FritzError, code: str) -> FritzError:
    exc.code = code                                                 # type: ignore[attr-defined]
    return exc


def confirm_hint(methods: str) -> str:
    """NewMethods der Box als Anweisung: 'button,dtmf;*18136' ->
    'eine Taste an der Box drücken oder an einem Telefon der Box *18136 wählen'."""
    ways: List[str] = []
    for m in re.split(r"[,\s]+", methods or ""):
        kind, _, arg = m.partition(";")
        if kind == "button":
            ways.append("eine Taste an der Box drücken")
        elif kind == "dtmf" and arg:
            ways.append(f"an einem Telefon der Box {arg} wählen")
    return " oder ".join(ways) or "an der Box bestätigen"


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def base_url(host: str, port: Optional[int], scheme: str = "http") -> str:
    h = (host or DEFAULT_HOST).strip()
    if ":" in h and not h.startswith("["):
        h = f"[{h}]"
    default = 443 if scheme == "https" else 80
    return f"{scheme}://{h}" + (f":{port}" if port and port != default else "")


def _net_error(where: str, exc: Exception) -> FritzError:
    text = str(exc)
    if text.startswith("über Agent:"):
        return FritzError(f"{where} – {text}")
    if isinstance(exc, httpx.ConnectTimeout):
        return FritzError(f"{where}: keine Antwort (stimmt die Adresse?)")
    if isinstance(exc, httpx.TimeoutException):
        return FritzError(f"{where}: Zeitüberschreitung")
    if isinstance(exc, httpx.ConnectError):
        return FritzError(f"{where}: keine Verbindung – stimmt die Adresse, ist TR-064 an "
                          "(Heimnetz → Netzwerk → Netzwerkeinstellungen → „Zugriff für Anwendungen zulassen“)?")
    return FritzError(f"{where}: {text or exc.__class__.__name__}")


def _local(tag: str) -> str:
    """Name ohne Namensraum: '{urn:…}modelName' -> 'modelName'."""
    return tag.rsplit("}", 1)[-1]


def _xml(text: str) -> ET.Element:
    # Die Antwort kommt von der Box im eigenen Netz; DTDs/Entities braucht sie nie.
    if "<!DOCTYPE" in text[:500] or "<!ENTITY" in text:
        raise FritzError("Unerwartete Antwort der Box (XML mit DTD).")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise FritzError(f"Antwort der Box nicht lesbar: {exc}") from exc


def _find_text(el: ET.Element, name: str) -> str:
    for child in el.iter():
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


def _int(v: Any) -> Optional[int]:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _bool(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


# =============================================================================
# Beschreibung der Box (ohne Anmeldung)
# =============================================================================
def parse_description(text: str) -> dict:
    """``/tr64desc.xml``: Modell, Version und die Steueradressen der Dienste."""
    root = _xml(text)
    services: Dict[str, str] = {}
    scpd: Dict[str, str] = {}
    for svc in root.iter():
        if _local(svc.tag) != "service":
            continue
        stype = _find_text(svc, "serviceType")
        ctrl = _find_text(svc, "controlURL")
        if stype and ctrl and stype not in services:
            services[stype] = ctrl
            url = _find_text(svc, "SCPDURL")
            if url:
                scpd[stype] = url
    friendly = _find_text(root, "friendlyName")
    model = _find_text(root, "modelName") or _find_text(root, "modelDescription")
    version = _find_text(root, "Display") or _find_text(root, "modelNumber")
    manufacturer = _find_text(root, "manufacturer")
    return {"friendly_name": friendly, "model": model, "version": version, "manufacturer": manufacturer,
            "services": services, "scpd": scpd}


def is_fritzbox(desc: dict) -> bool:
    blob = " ".join(str(desc.get(k) or "") for k in ("friendly_name", "model", "manufacturer")).lower()
    return "fritz" in blob or "avm" in blob


# =============================================================================
# Anmeldung an der Weboberflaeche (login_sid.lua, PBKDF2 bzw. MD5)
# =============================================================================
def login_response(challenge: str, password: str) -> str:
    """Antwort auf die Challenge von ``/login_sid.lua?version=2``.

    ``2$<iter1>$<salt1>$<iter2>$<salt2>`` = PBKDF2-SHA256 (FRITZ!OS ab 7.24),
    sonst das alte Verfahren MD5 ueber UTF-16LE.
    """
    if challenge.startswith("2$"):
        parts = challenge.split("$")
        if len(parts) != 5:
            raise FritzError("Unbekanntes Anmeldeverfahren der Box.")
        iter1, salt1, iter2, salt2 = int(parts[1]), bytes.fromhex(parts[2]), int(parts[3]), bytes.fromhex(parts[4])
        hash1 = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt1, iter1)
        hash2 = hashlib.pbkdf2_hmac("sha256", hash1, salt2, iter2)
        return f"{parts[4]}${hash2.hex()}"
    # Altes Verfahren: Zeichen ausserhalb von Latin-1 ersetzt die Box durch '.'
    safe = "".join(c if ord(c) <= 255 else "." for c in password)
    digest = hashlib.md5(f"{challenge}-{safe}".encode("utf-16le")).hexdigest()  # nosec B324 - Vorgabe der Box
    return f"{challenge}-{digest}"


def parse_session(text: str) -> dict:
    root = _xml(text)
    users = []
    last = ""
    for u in root.iter():
        if _local(u.tag) == "User":
            name = (u.text or "").strip()
            if name:
                users.append(name)
                if u.attrib.get("last") == "1":
                    last = name
    return {"sid": _find_text(root, "SID"), "challenge": _find_text(root, "Challenge"),
            "block_time": _int(_find_text(root, "BlockTime")) or 0, "users": users, "last_user": last}


# =============================================================================
# Ereignisprotokoll
# =============================================================================
_DATE_RE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{2,4})$")
_LINE_RE = re.compile(r"^(\d{2}\.\d{2}\.\d{2,4})\s+(\d{2}:\d{2}:\d{2})\s+(.*)$")


def _box_time(date: str, time_: str, tz: str = BOX_TZ) -> Optional[datetime]:
    """'30.07.26' + '12:00:01' (Ortszeit der Box) -> UTC mit Zeitzone."""
    from zoneinfo import ZoneInfo
    m = _DATE_RE.match((date or "").strip())
    if not m:
        return None
    day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if year < 100:
        year += 2000
    try:
        hh, mm, ss = (int(x) for x in (time_ or "0:0:0").strip().split(":")[:3])
        try:
            zone = ZoneInfo(tz or BOX_TZ)
        except Exception:                                           # defensiv
            zone = ZoneInfo(BOX_TZ)
        return datetime(year, month, day, hh, mm, ss, tzinfo=zone).astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def parse_event_log(data: Any, tz: str = BOX_TZ) -> List[dict]:
    """Eintraege aus ``data.lua?page=log``.

    Neuere FRITZ!OS: ``{"date", "time", "msg", "id", "group", …}``;
    aeltere: ``[date, time, msg, id, group, helplink]``.
    """
    rows = data
    if isinstance(rows, dict):
        rows = (rows.get("data") or {}).get("log") if isinstance(rows.get("data"), dict) else rows.get("log")
    out: List[dict] = []
    for r in rows or []:
        if isinstance(r, dict):
            date, time_, msg = r.get("date", ""), r.get("time", ""), r.get("msg") or r.get("message") or ""
            eid, group = r.get("id"), r.get("group")
        elif isinstance(r, (list, tuple)) and len(r) >= 3:
            date, time_, msg = r[0], r[1], r[2]
            eid = r[3] if len(r) > 3 else None
            group = r[4] if len(r) > 4 else None
        else:
            continue
        msg = str(msg or "").strip()
        if not msg:
            continue
        group_s = str(group).strip().lower() if group not in (None, "") else None
        out.append({"timestamp": _box_time(str(date), str(time_), tz), "message": msg,
                    "event_id": _int(eid), "group": group_s if group_s and not group_s.isdigit() else None})
    return out


def parse_device_log(text: str, tz: str = BOX_TZ) -> List[dict]:
    """TR-064 ``GetDeviceLog``: Zeilen 'TT.MM.JJ HH:MM:SS Meldung' (neueste zuerst)."""
    out: List[dict] = []
    for line in (text or "").splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        out.append({"timestamp": _box_time(m.group(1), m.group(2), tz), "message": m.group(3).strip(),
                    "event_id": None, "group": None})
    return out


def parse_hosts(text: str) -> List[dict]:
    """Geraeteliste der Box (``X_AVM-DE_GetHostListPath``)."""
    root = _xml(text)
    out: List[dict] = []
    for item in root.iter():
        if _local(item.tag) != "Item":
            continue
        f = {_local(c.tag): (c.text or "").strip() for c in item}
        out.append({"name": f.get("HostName", ""), "ip": f.get("IPAddress", ""),
                    "mac": f.get("MACAddress", "").lower(), "active": _bool(f.get("Active")),
                    "interface": f.get("InterfaceType", ""),
                    "speed": _int(f.get("X_AVM-DE_Speed")), "port": f.get("X_AVM-DE_Port", ""),
                    "guest": _bool(f.get("X_AVM-DE_Guest"))})
        if len(out) >= MAX_HOSTS:
            break
    return out


def parse_scpd(text: str) -> dict:
    """Dienstbeschreibung (SCPD) eines TR-064-Dienstes: Aktionen mit Ein- und
    Ausgaben, dazu Typ und erlaubte Werte der Zustandsvariablen."""
    root = _xml(text)
    vars_: Dict[str, dict] = {}
    for sv in root.iter():
        if _local(sv.tag) != "stateVariable":
            continue
        name = ""
        info: dict = {"type": "string", "default": "", "allowed": []}
        for c in sv:
            tag = _local(c.tag)
            if tag == "name":
                name = (c.text or "").strip()
            elif tag == "dataType":
                info["type"] = (c.text or "string").strip()
            elif tag == "defaultValue":
                info["default"] = (c.text or "").strip()
            elif tag == "allowedValueList":
                info["allowed"] = [(v.text or "").strip() for v in c if _local(v.tag) == "allowedValue"]
            elif tag == "allowedValueRange":
                info["range"] = {_local(v.tag): (v.text or "").strip() for v in c}
        if name:
            vars_[name] = info
    actions: List[dict] = []
    for act in root.iter():
        if _local(act.tag) != "action":
            continue
        name = ""
        args_in: List[dict] = []
        args_out: List[dict] = []
        for c in act:
            tag = _local(c.tag)
            if tag == "name":
                name = (c.text or "").strip()
            elif tag == "argumentList":
                for a in c:
                    if _local(a.tag) != "argument":
                        continue
                    f = {_local(x.tag): (x.text or "").strip() for x in a}
                    var = vars_.get(f.get("relatedStateVariable", ""), {})
                    arg = {"name": f.get("name", ""), "type": var.get("type", "string"),
                           "allowed": var.get("allowed", []), "default": var.get("default", "")}
                    if var.get("range"):
                        arg["range"] = var["range"]
                    (args_out if f.get("direction", "in").lower() == "out" else args_in).append(arg)
        if name:
            actions.append({"name": name, "in": args_in, "out": args_out, "readonly": is_readonly(name)})
    actions.sort(key=lambda a: (not a["readonly"], a["name"].lower()))
    return {"actions": actions}


def is_readonly(action: str) -> bool:
    """Liest die Aktion nur? (Get…, X_AVM-DE_Get…, DialGetConfig) - alles andere aendert etwas."""
    bare = re.sub(r"^X_(AVM-DE_|AVM_)?", "", action or "")
    return bare.startswith(("Get", "DialGet"))


CALL_TYPES = {"1": "eingehend", "2": "verpasst", "3": "ausgehend", "9": "eingehend (aktiv)",
              "10": "abgewiesen", "11": "ausgehend (aktiv)"}


def parse_call_list(text: str, tz: str = BOX_TZ) -> List[dict]:
    """Anrufliste (``X_AVM-DE_OnTel#GetCallList``, XML)."""
    root = _xml(text)
    out: List[dict] = []
    for call in root.iter():
        if _local(call.tag) != "Call":
            continue
        f = {_local(c.tag): (c.text or "").strip() for c in call}
        date, _, time_ = (f.get("Date") or "").partition(" ")
        ts = _box_time(date, (time_ + ":00") if time_.count(":") == 1 else time_, tz) if date else None
        typ = f.get("Type", "")
        incoming = typ in ("1", "2", "9", "10")
        out.append({"id": _int(f.get("Id")), "type": typ, "type_label": CALL_TYPES.get(typ, typ),
                    "timestamp": _iso(ts.replace(tzinfo=None)) if ts else None,
                    "number": f.get("Caller") if incoming else f.get("Called"),
                    "own_number": (f.get("CalledNumber") or f.get("Called")) if incoming
                    else (f.get("CallerNumber") or f.get("Caller")),
                    "name": f.get("Name", ""), "device": f.get("Device", ""),
                    "duration": f.get("Duration", ""), "port": f.get("Port", "")})
    return out


def port_mapping(res: Dict[str, str]) -> dict:
    """Ein Eintrag aus ``GetGenericPortMappingEntry``."""
    return {"remote_host": res.get("NewRemoteHost", ""), "external_port": _int(res.get("NewExternalPort")),
            "protocol": res.get("NewProtocol", ""), "internal_port": _int(res.get("NewInternalPort")),
            "internal_client": res.get("NewInternalClient", ""), "enabled": _bool(res.get("NewEnabled")),
            "description": res.get("NewPortMappingDescription", ""),
            "lease": _int(res.get("NewLeaseDuration")) or 0}


# =============================================================================
# Verbindung zur Box
# =============================================================================
def soap_error(action: str, status: int, code: str, text: str, username: str = "") -> FritzError:
    """Fehler aus einem SOAP-Fault: unsere Deutung plus Code und Originaltext der Box.

    'GetInfo: Aktion nicht erlaubt … [Box: Fehler 606 „Action Not Authorized“, Benutzer „x“]'
    """
    meaning = UPNP_ERRORS.get(code, "")
    box = [f"Fehler {code}" if code else f"HTTP {status}"]
    if text:
        box[0] += f" „{text}“"
    if username and code in UPNP_AUTH_CODES:
        box.append(f"Benutzer „{username}“")
    msg = f"{action}: " + (f"{meaning} " if meaning else "") + f"[Box: {', '.join(box)}]"
    if code in SECOND_FACTOR_CODES:
        return _with_code(FritzSecondFactor(msg), code)
    return _with_code(FritzAuthError(msg) if code in UPNP_AUTH_CODES else FritzError(msg), code)


class FritzBox:
    """Eine Verbindung zur Box - direkt oder ueber den Agent ``via_agent`` (Sonde)."""

    def __init__(self, host: str, username: str = "", password: str = "", *, via_agent: Optional[int] = None,
                 web_port: Optional[int] = WEB_PORT, tr064_port: Optional[int] = TR064_PORT,
                 timeout: float = CALL_TIMEOUT, tz: str = BOX_TZ) -> None:
        self.host = (host or DEFAULT_HOST).strip()
        self.username = username or ""
        self.password = password or ""
        self.via_agent = via_agent
        self.web = base_url(self.host, web_port or WEB_PORT)
        self.tr = base_url(self.host, tr064_port or TR064_PORT)
        self.timeout = timeout
        self.tz = tz
        self.desc: dict = {}
        self.sid = ""
        self._c: Optional[httpx.AsyncClient] = None
        self._auth: Optional[httpx.DigestAuth] = None
        # Wird gerufen, wenn die Box eine Bestaetigung verlangt (Text: was zu tun ist)
        self.on_confirm: Optional[Callable[[str], Awaitable[None]]] = None
        # Warum es keine Bestaetigung per Einmalkennwort gab (kein TOTP, abgelehnt, …)
        self.confirm_note = ""
        # Was die Box bei der Bestaetigung per Einmalkennwort geantwortet hat (ohne SID/Code)
        self.tfa_trace: List[str] = []

    async def __aenter__(self) -> "FritzBox":
        if self.via_agent and not relay.ready(self.via_agent):
            raise FritzError("Der Agent im Netz der Box ist gerade nicht verbunden (oder zu alt für die "
                             "Weiterleitung – ab Version 0.5.0).")
        self._c = httpx.AsyncClient(verify=False, timeout=self.timeout, follow_redirects=False,
                                    transport=relay.transport(self.via_agent))
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            if self.sid:
                await self.logout()
        finally:
            if self._c:
                await self._c.aclose()

    # --- TR-064 -------------------------------------------------------------
    async def describe(self) -> dict:
        assert self._c
        try:
            r = await self._c.get(self.tr + "/tr64desc.xml")
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host}:{self.tr.rsplit(':', 1)[-1]}", exc) from exc
        if r.status_code != 200:
            raise FritzError(f"{self.host}: TR-064 antwortet nicht (HTTP {r.status_code}) – ist "
                             "„Zugriff für Anwendungen zulassen“ an?")
        self.desc = parse_description(r.text)
        if not is_fritzbox(self.desc):
            raise FritzError(f"Unter {self.host} antwortet keine FRITZ!Box "
                             f"({self.desc.get('friendly_name') or 'unbekanntes Gerät'}).")
        return self.desc

    def who(self) -> str:
        """Welche Box unter der Adresse antwortet: 'FRITZ!Box 6690 Cable (Version 275.08.22) unter fritz.box'."""
        name = self.desc.get("model") or self.desc.get("friendly_name") or "ein unbekanntes Gerät"
        ver = self.desc.get("version") or ""
        return f"{name}" + (f" (Version {ver})" if ver else "") + f" unter {self.host}"

    def has(self, service: str) -> bool:
        return service in (self.desc.get("services") or {})

    def _control(self, service: str) -> str:
        return (self.desc.get("services") or {}).get(service) or FALLBACK_CONTROL.get(service) or ""

    async def soap(self, service: str, action: str, args: Optional[Dict[str, Any]] = None,
                   auth: bool = True, token: str = "") -> Dict[str, str]:
        assert self._c
        ctrl = self._control(service)
        if not ctrl:
            raise FritzError(f"Die Box kennt den Dienst {service.rsplit(':', 2)[-2]} nicht.")
        body_args = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in (args or {}).items())
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                f'<s:Envelope xmlns:s="{SOAP_NS}" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                + (f'<s:Header><avm:token xmlns:avm="avm.de" s:mustUnderstand="1">{escape(token)}</avm:token>'
                   '</s:Header>' if token else '') +
                f'<s:Body><u:{action} xmlns:u="{service}">{body_args}</u:{action}></s:Body></s:Envelope>')
        if auth and self._auth is None:
            self._auth = httpx.DigestAuth(self.username, self.password)
        try:
            r = await self._c.post(self.tr + ctrl, content=body.encode("utf-8"),
                                   headers={"Content-Type": 'text/xml; charset="utf-8"',
                                            "SOAPAction": f'"{service}#{action}"'},
                                   auth=self._auth if auth else None)
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host} ({action})", exc) from exc
        if r.status_code == 401:
            raise FritzAuthError("Anmeldung an der FRITZ!Box abgelehnt – Benutzer oder Kennwort falsch "
                                 "(oder kurz gesperrt nach Fehlversuchen).")
        root = _xml(r.text) if r.text.strip() else None
        if r.status_code != 200:
            code = _find_text(root, "errorCode") if root is not None else ""
            text = _find_text(root, "errorDescription") if root is not None else ""
            # 713/714 = Ende einer Liste (Portfreigaben, Eintraege) - kein Grund zur Warnung
            logger.log(logging.INFO if code in ("713", "714") else logging.WARNING,
                       "FRITZ!Box %s: %s#%s an %s -> HTTP %s, UPnP-Fehler %s (%s)", self.host,
                       service, action, ctrl, r.status_code, code or "-", text or "-")
            raise soap_error(action, r.status_code, code, text, self.username)
        out: Dict[str, str] = {}
        if root is not None:
            for el in root.iter():
                if _local(el.tag) == f"{action}Response":
                    for c in el:
                        out[_local(c.tag)] = (c.text or "").strip()
                    break
        return out

    async def soap_confirmed(self, service: str, action: str, args: Optional[Dict[str, Any]] = None
                             ) -> Dict[str, str]:
        """Wie soap() - verlangt die Box eine Bestaetigung (866), wird sie
        eingeholt und die Aktion mit dem Token wiederholt."""
        try:
            return await self.soap(service, action, args)
        except FritzAuthError as exc:
            if getattr(exc, "code", "") != "866":
                raise
        token = await self.second_factor(action)
        return await self.soap(service, action, args, token=token)

    async def second_factor(self, action: str) -> str:
        """Bestaetigung an der Box einholen (X_AVM-DE_Auth). Gibt das Token zurueck.

        SetConfig(start) nennt Token und Wege (Taste, Telefon); dann fragt
        RIMPERIO mit dem Token im SOAP-Kopf GetState ab, bis die Box
        "authenticated" meldet - oder die Wartezeit um ist.
        """
        res = await self.soap(SVC_AUTH, "SetConfig", {"NewAction": "start"})
        token, state = res.get("NewToken", ""), res.get("NewState", "")
        how = confirm_hint(res.get("NewMethods", ""))
        if state == "authenticated" and token:
            return token
        if state != "waitingforauth" or not token:
            raise FritzAuthError(f"{action}: Bestätigung an der Box nicht möglich – "
                                 f"{CONFIRM_STATES.get(state, state or 'keine Antwort')}.")
        logger.info("FRITZ!Box %s: %s braucht eine Bestätigung an der Box (%s)", self.host, action, how)
        if self.on_confirm:
            try:
                await self.on_confirm(how)
            except Exception as exc:                                # defensiv - Hinweis ist Beiwerk
                logger.warning("FRITZ!Box %s: Hinweis zur Bestätigung nicht verschickt: %s", self.host, exc)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + CONFIRM_WAIT
        while loop.time() < deadline:
            await asyncio.sleep(CONFIRM_POLL)
            state = (await self.soap(SVC_AUTH, "GetState", token=token)).get("NewState", "")
            if state == "authenticated":
                return token
            if state != "waitingforauth":
                raise FritzAuthError(f"{action}: Bestätigung an der Box "
                                     f"{CONFIRM_STATES.get(state, state or 'ohne Ergebnis')}.")
        try:
            await self.soap(SVC_AUTH, "SetConfig", {"NewAction": "stop"}, token=token)
        except FritzError:
            pass
        raise FritzAuthError(f"{action}: an der Box nicht bestätigt – die Box verlangt dafür eine zusätzliche "
                             f"Bestätigung: {how} (innerhalb von {int(CONFIRM_WAIT // 60)} Minuten nach dem Start). "
                             f"Benutzer „{self.username}“.")

    async def try_soap(self, service: str, action: str, args: Optional[Dict[str, Any]] = None
                       ) -> Tuple[Optional[Dict[str, str]], Optional[str]]:
        try:
            return await self.soap(service, action, args), None
        except FritzAuthError:
            raise
        except FritzError as exc:
            return None, str(exc)

    async def get_tr(self, path: str) -> str:
        assert self._c
        try:
            r = await self._c.get(self.tr + path, auth=self._auth)
        except httpx.HTTPError as exc:
            raise _net_error(self.host, exc) from exc
        if r.status_code != 200:
            raise FritzError(f"{path}: HTTP {r.status_code}")
        return r.text

    # --- Weboberflaeche -----------------------------------------------------
    async def login(self) -> str:
        """Sitzung an der Weboberflaeche (fuer das Ereignisprotokoll)."""
        assert self._c
        url = self.web + "/login_sid.lua?version=2"
        try:
            r = await self._c.get(url)
            info = parse_session(r.text)
            if not info["challenge"]:
                raise FritzError("Die Weboberfläche der Box antwortet nicht wie erwartet.")
            if info["block_time"]:
                raise FritzAuthError(f"Die Box sperrt Anmeldungen noch {info['block_time']} s "
                                     "(nach Fehlversuchen).")
            user = self.username or info["last_user"] or (info["users"][0] if info["users"] else "")
            r = await self._c.post(url, data={"username": user,
                                              "response": login_response(info["challenge"], self.password)})
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host} (Weboberfläche)", exc) from exc
        res = parse_session(r.text)
        if not res["sid"] or set(res["sid"]) == {"0"}:
            raise FritzAuthError("Anmeldung an der FRITZ!Box abgelehnt – Benutzer oder Kennwort falsch.")
        if not self.username and user:
            self.username = user
        self.sid = res["sid"]
        return self.sid

    async def logout(self) -> None:
        if not self._c or not self.sid:
            return
        try:
            await self._c.get(self.web + "/login_sid.lua?version=2", params={"logout": "1", "sid": self.sid})
        except httpx.HTTPError:
            pass
        self.sid = ""

    async def event_log(self) -> List[dict]:
        """Ereignisprotokoll mit Ereignis-ID und Gruppe (Weboberflaeche)."""
        assert self._c
        if not self.sid:
            await self.login()
        try:
            r = await self._c.post(self.web + "/data.lua", data={
                "xhr": "1", "sid": self.sid, "lang": "de", "page": "log", "xhrId": "all", "filter": "0",
                "no_sidrenew": ""})
            data = r.json()
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host} (Ereignisprotokoll)", exc) from exc
        except ValueError as exc:
            raise FritzError("Ereignisprotokoll: Antwort nicht lesbar.") from exc
        return parse_event_log(data, self.tz)

    async def device_log(self) -> List[dict]:
        """Ersatz: Ereignisprotokoll ueber TR-064 (ohne Ereignis-ID)."""
        res = await self.soap(SVC_DEVICEINFO, "GetDeviceLog")
        return parse_device_log(res.get("NewDeviceLog", ""), self.tz)

    # --- Aktionen -------------------------------------------------------------
    async def reboot(self) -> None:
        await self.soap(SVC_DEVICECONFIG, "Reboot")

    async def start_update(self) -> Dict[str, str]:
        return await self.soap(SVC_USERIF, "X_AVM-DE_DoUpdate")

    async def wake(self, mac: str) -> None:
        await self.soap(SVC_HOSTS, "X_AVM-DE_WakeOnLANByMACAddress", {"NewMACAddress": mac})

    # --- Alles, was TR-064 kann (Katalog) --------------------------------------
    async def catalog(self) -> List[dict]:
        """Alle Dienste der Box mit ihren Aktionen (aus den SCPD-Beschreibungen)."""
        assert self._c
        scpd = self.desc.get("scpd") or {}
        sem = asyncio.Semaphore(6)

        async def one(stype: str, ctrl: str) -> dict:
            entry = {"service": stype, "name": stype.split(":")[-2] if stype.count(":") >= 2 else stype,
                     "version": stype.rsplit(":", 1)[-1], "control": ctrl, "actions": [], "error": None}
            url = scpd.get(stype)
            if not url:
                entry["error"] = "Die Box nennt keine Beschreibung (SCPD)."
                return entry
            async with sem:
                try:
                    r = await self._c.get(self.tr + (url if url.startswith("/") else "/" + url))
                    if r.status_code != 200:
                        raise FritzError(f"HTTP {r.status_code}")
                    entry["actions"] = parse_scpd(r.text)["actions"]
                except (httpx.HTTPError, FritzError) as exc:
                    entry["error"] = str(exc) or exc.__class__.__name__
            return entry

        items = list((self.desc.get("services") or {}).items())
        out = await asyncio.gather(*(one(t, c) for t, c in items))
        return sorted(out, key=lambda e: (e["name"].lower(), e["version"]))

    # --- Konfigurationssicherung ---------------------------------------------
    async def export_config(self, password: str, confirm: bool = True) -> bytes:
        """Konfiguration exportieren (wie *System -> Sicherung -> Sichern*).

        TR-064 ``DeviceConfig#X_AVM-DE_GetConfigFile`` legt die Datei auf der Box
        ab und nennt eine Adresse; von dort holt RIMPERIO sie (ueber die Sonde).
        Das Kennwort verschluesselt die Zugangsdaten in der Datei - ohne es
        nimmt die Box die Sicherung spaeter nicht wieder an.
        """
        assert self._c
        args = {"NewX_AVM-DE_Password": password}
        res = await (self.soap_confirmed(SVC_DEVICECONFIG, "X_AVM-DE_GetConfigFile", args) if confirm else
                     self.soap(SVC_DEVICECONFIG, "X_AVM-DE_GetConfigFile", args))
        url = res.get("NewX_AVM-DE_ConfigFileUrl", "")
        if not url:
            raise FritzError("Die Box nennt keine Adresse für die Sicherung.")
        tries = [url]
        u = httpx.URL(url)
        if u.host != self.host:
            # Die Box nennt ihre eigene Adresse - von der Sonde aus kann eine andere gelten.
            tries.append(str(u.copy_with(host=self.host.strip("[]"))))
        last: Optional[Exception] = None
        for target in tries:
            try:
                r = await self._c.get(target, auth=self._auth, timeout=max(self.timeout, 60.0))
            except httpx.HTTPError as exc:
                last = _net_error(f"{self.host} (Sicherung)", exc)
                continue
            if r.status_code != 200:
                last = FritzError(f"Sicherung: HTTP {r.status_code}")
                continue
            if EXPORT_MARK not in r.content[:400]:
                raise FritzError("Die Box hat keine Konfigurationssicherung geliefert.")
            return r.content
        raise last or FritzError("Sicherung nicht abholbar.")

    async def _web_json(self, path: str, data: Dict[str, str], where: str) -> Any:
        assert self._c
        step = next((k for k in data if k.startswith("tfa_")), path)
        try:
            r = await self._c.post(self.web + path, data=data)
        except httpx.HTTPError as exc:
            self._trace(step, f"nicht erreichbar ({exc.__class__.__name__})")
            raise _net_error(f"{self.host} ({where})", exc) from exc
        if r.status_code in (401, 403):
            self._trace(step, f"HTTP {r.status_code}")
            raise FritzAuthError(f"{where}: die Box hat die Sitzung abgelehnt (HTTP {r.status_code}).")
        if r.status_code != 200:
            self._trace(step, f"HTTP {r.status_code}")
            raise FritzError(f"{where}: HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            self._trace(step, "keine JSON-Antwort: " + _snippet(r.text))
            return {}
        self._trace(step, body)
        return body

    def _trace(self, step: str, answer: Any) -> None:
        """Antwort der Box fuer die Fehlermeldung merken - ohne SID, ohne Code."""
        if isinstance(answer, (dict, list)):
            import json as _json
            answer = _json.dumps(_scrub(answer), ensure_ascii=False, separators=(",", ":"))
        self.tfa_trace.append(f"{step} → {str(answer)[:160]}")
        del self.tfa_trace[:-12]

    def trace_text(self) -> str:
        return "; ".join(self.tfa_trace) if self.tfa_trace else "keine"

    async def confirm_totp(self, code_now) -> None:
        """Zusaetzliche Bestaetigung (2FA) mit einem Einmalkennwort der Authenticator-App.

        ``code_now`` liefert den aktuellen Code (z. B. ``pyotp.TOTP.now``). Die
        Weboberflaeche merkt sich die Bestaetigung fuer die naechste Aktion
        dieser Sitzung - wie ein Tastendruck an der Box.

        Ablauf wie die Oberflaeche der Box: ``tfa_googleauth_info`` (ist die
        App fuer den Benutzer eingerichtet?), ``tfa_start``, kurz warten,
        ``tfa_googleauth`` mit dem Code, dann ``tfa_active`` abfragen, bis der
        Vorgang abgeschlossen ist. Ob die Box den Code nimmt, sagt ``err`` der
        Antwort auf den Code. ``active: false`` heisst "abgeschlossen" - nicht
        "abgelehnt". Jede Antwort landet (ohne SID/Code) in ``tfa_trace``.
        """
        if not self.sid:
            await self.login()
        url, where = "/twofactor.lua", "Bestätigung per Einmalkennwort"
        base = {"xhr": "1", "sid": self.sid, "no_sidrenew": ""}
        # Erst fragen, dann starten: die Abfrage soll den gestarteten Vorgang nicht stoeren.
        info = await self._web_json(url, {**base, "tfa_googleauth_info": ""}, where)
        ga = info.get("googleauth") if isinstance(info, dict) else None
        if isinstance(ga, dict) and ga.get("isConfigured") is False:
            raise FritzSecondFactor(
                f"Für den Benutzer „{self.username}“ ist an der Box keine Bestätigung per App eingerichtet "
                "(System → FRITZ!Box-Benutzer → Benutzer bearbeiten → „Bestätigung per App (Einmalkennwort)“ → "
                "Authenticator einrichten).")
        await self._web_json(url, {**base, "tfa_start": ""}, where)
        await _sleep(0.5)
        accepted = False
        for attempt in range(2):
            res = await self._web_json(url, {**base, "tfa_googleauth": str(code_now())}, where)
            err = str(res.get("err", "0")).strip() if isinstance(res, dict) else "0"
            if err in ("", "0", "false", "False"):
                accepted = True
                break
            if attempt == 0:
                # Code knapp abgelaufen? Einmal mit dem naechsten Zeitfenster versuchen.
                await _sleep(TOTP_STEP - (datetime.now(timezone.utc).timestamp() % TOTP_STEP) + 1)
        if not accepted:
            raise FritzSecondFactor("Die Box hat das Einmalkennwort abgelehnt – stimmt der TOTP-Schlüssel im Zugang "
                                    f"(gehört er zum Benutzer „{self.username}“ dieser Box) und die Uhrzeit des Servers?")
        # Warten, bis die Box den Vorgang abgeschlossen hat (done). "active" ist
        # dabei egal - nach dem Abschluss laeuft eben kein Vorgang mehr.
        for _ in range(10):
            st = await self._web_json(url, {**base, "tfa_active": ""}, where)
            if not isinstance(st, dict) or "done" not in st or st.get("done"):
                break
            await _sleep(1)
        await _sleep(0.5)

    async def export_config_web(self, password: str) -> bytes:
        """Konfiguration ueber die Weboberflaeche sichern (``/cgi-bin/firmwarecfg``).

        Wie der Knopf *System -> Sicherung -> Sichern*; nach ``confirm_totp``
        auch dann, wenn die Box eine zusaetzliche Bestaetigung verlangt.
        """
        assert self._c
        if not self.sid:
            await self.login()
        form = {"sid": (None, self.sid), "ImportExportPassword": (None, password), "ConfigExport": (None, "")}
        try:
            r = await self._c.post(self.web + "/cgi-bin/firmwarecfg", files=form, timeout=max(self.timeout, 60.0))
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host} (Sicherung über die Weboberfläche)", exc) from exc
        if r.status_code != 200:
            self._trace("firmwarecfg", f"HTTP {r.status_code}")
            raise FritzError(f"Sicherung über die Weboberfläche: HTTP {r.status_code}")
        if EXPORT_MARK not in r.content[:400]:
            self._trace("firmwarecfg", f"keine Sicherung ({r.headers.get('content-type', '?')}): "
                                       + _snippet(r.content[:4000].decode("utf-8", "replace")))
            raise FritzError("Sicherung über die Weboberfläche: die Box hat keine Konfigurationssicherung geliefert "
                             "(Bestätigung nicht angenommen?).")
        self._trace("firmwarecfg", f"Sicherung erhalten ({len(r.content) // 1024} KB)")
        return r.content

    # --- Anrufliste -------------------------------------------------------------
    async def call_list(self, limit: int = 200) -> List[dict]:
        assert self._c
        res = await self.soap(SVC_ONTEL, "GetCallList")
        url = res.get("NewCallListURL", "")
        if not url:
            return []
        u = httpx.URL(url)
        if u.host != self.host:
            u = u.copy_with(host=self.host.strip("[]"))
        u = u.copy_merge_params({"max": str(max(1, min(limit, 999)))})
        try:
            r = await self._c.get(str(u))
        except httpx.HTTPError as exc:
            raise _net_error(f"{self.host} (Anrufliste)", exc) from exc
        if r.status_code != 200:
            raise FritzError(f"Anrufliste: HTTP {r.status_code}")
        return parse_call_list(r.text, self.tz)

    # --- Portfreigaben ----------------------------------------------------------
    def wan_service(self, preferred: str = "") -> str:
        """Der WAN-Dienst fuer Portfreigaben: der verbundene (PPP oder IP)."""
        if preferred == "PPP" and self.has(SVC_WANPPP):
            return SVC_WANPPP
        if self.has(SVC_WANIP) or not self.desc.get("services"):
            return SVC_WANIP
        return SVC_WANPPP

    async def port_mappings(self, service: str, limit: int = 200) -> List[dict]:
        out: List[dict] = []
        for i in range(limit):
            try:
                res = await self.soap(service, "GetGenericPortMappingEntry", {"NewPortMappingIndex": i})
            except FritzAuthError:
                raise
            except FritzError as exc:
                if "713" in str(exc) or "714" in str(exc) or i > 0:
                    break                                    # Ende der Liste
                raise
            out.append({**port_mapping(res), "index": i})
        return out

    async def add_port_mapping(self, service: str, m: dict) -> None:
        await self.soap(service, "AddPortMapping", {
            "NewRemoteHost": m.get("remote_host") or "", "NewExternalPort": int(m["external_port"]),
            "NewProtocol": m["protocol"], "NewInternalPort": int(m["internal_port"]),
            "NewInternalClient": m["internal_client"], "NewEnabled": 1 if m.get("enabled", True) else 0,
            "NewPortMappingDescription": m.get("description") or "", "NewLeaseDuration": 0})

    async def delete_port_mapping(self, service: str, remote_host: str, external_port: int, protocol: str) -> None:
        await self.soap(service, "DeletePortMapping", {"NewRemoteHost": remote_host or "",
                                                       "NewExternalPort": int(external_port),
                                                       "NewProtocol": protocol})

    # --- WLAN -------------------------------------------------------------------
    async def wlan_networks(self, with_keys: bool = False) -> List[dict]:
        out: List[dict] = []
        for n in range(1, 5):
            svc = SVC_WLAN.format(n=n)
            if self.desc.get("services") and not self.has(svc):
                continue
            w, _ = await self.try_soap(svc, "GetInfo")
            if not w:
                continue
            item = {"index": n, "ssid": w.get("NewSSID", ""), "enabled": _bool(w.get("NewEnable")),
                    "status": w.get("NewStatus", ""), "channel": _int(w.get("NewChannel")),
                    "standard": w.get("NewStandard", ""), "band": w.get("NewX_AVM-DE_FrequencyBand", ""),
                    "beacon": w.get("NewBeaconType", ""), "mode": w.get("NewBasicEncryptionModes", ""),
                    "possible_channels": []}
            ch, _ = await self.try_soap(svc, "GetChannelInfo")
            if ch:
                item["possible_channels"] = [c for c in (ch.get("NewPossibleChannels") or "").split(",") if c]
            bc, _ = await self.try_soap(svc, "GetBeaconAdvertisement")
            if bc is not None:
                item["visible"] = _bool(bc.get("NewBeaconAdvertisementEnabled"))
            if with_keys:
                k, _ = await self.try_soap(svc, "GetSecurityKeys")
                item["passphrase"] = (k or {}).get("NewKeyPassphrase", "")
            out.append(item)
        return out

    async def set_wlan(self, n: int, *, enabled: Optional[bool] = None, ssid: Optional[str] = None,
                       passphrase: Optional[str] = None, channel: Optional[int] = None,
                       visible: Optional[bool] = None) -> List[str]:
        svc = SVC_WLAN.format(n=n)
        done: List[str] = []
        if ssid is not None:
            await self.soap(svc, "SetSSID", {"NewSSID": ssid})
            done.append("Name")
        if passphrase is not None:
            cur = await self.soap(svc, "GetSecurityKeys")
            await self.soap(svc, "SetSecurityKeys", {
                "NewWEPKey0": cur.get("NewWEPKey0", ""), "NewWEPKey1": cur.get("NewWEPKey1", ""),
                "NewWEPKey2": cur.get("NewWEPKey2", ""), "NewWEPKey3": cur.get("NewWEPKey3", ""),
                "NewPreSharedKey": cur.get("NewPreSharedKey", ""), "NewKeyPassphrase": passphrase})
            done.append("Schlüssel")
        if channel is not None:
            await self.soap(svc, "SetChannel", {"NewChannel": channel})
            done.append("Kanal")
        if visible is not None:
            await self.soap(svc, "SetBeaconAdvertisement", {"NewBeaconAdvertisementEnabled": 1 if visible else 0})
            done.append("Sichtbarkeit")
        if enabled is not None:
            await self.soap(svc, "SetEnable", {"NewEnable": 1 if enabled else 0})
            done.append("an" if enabled else "aus")
        return done


async def connect_box(box: FritzBox) -> FritzBox:
    """Box beschreiben lassen und Anmeldung pruefen (TR-064)."""
    await box.describe()
    if not box.username:
        # Box ohne Benutzernamen (nur Kennwort): den Namen nennt die Weboberflaeche.
        try:
            await box.login()
        except FritzAuthError:
            raise
        except FritzError:
            pass
    try:
        await box.soap(SVC_DEVICEINFO, "GetInfo")
    except FritzError as exc:
        # Wer hat geantwortet? Hilft, wenn unter der Adresse eine andere Box
        # (Repeater, zweite FRITZ!Box davor) sitzt als gedacht.
        raise exc.__class__(f"{exc} – geantwortet hat {box.who()}") from exc
    return box


# =============================================================================
# Zustand
# =============================================================================
async def read_state(box: FritzBox, with_hosts: bool = True) -> dict:
    """Gesamtzustand ueber TR-064. Einzelne Teile duerfen fehlen (``errors``)."""
    st: dict = {"errors": {}, "read_at": _iso(datetime.now(timezone.utc).replace(tzinfo=None))}
    info = await box.soap(SVC_DEVICEINFO, "GetInfo")
    st["system"] = {"model": info.get("NewModelName") or box.desc.get("model", ""),
                    "firmware": info.get("NewSoftwareVersion", ""),
                    "hardware": info.get("NewHardwareVersion", ""),
                    "serial": info.get("NewSerialNumber", ""),
                    "uptime": _int(info.get("NewUpTime")),
                    "description": info.get("NewDescription", ""),
                    "friendly_name": box.desc.get("friendly_name", ""),
                    "display_version": box.desc.get("version", "")}

    ui, err = await box.try_soap(SVC_USERIF, "GetInfo")
    if ui is not None:
        st["update"] = {"available": _bool(ui.get("NewUpgradeAvailable")),
                        "version": ui.get("NewX_AVM-DE_Version", ""),
                        "info_url": ui.get("NewX_AVM-DE_InfoURL", ""),
                        "state": ui.get("NewX_AVM-DE_UpdateState", ""),
                        "build_type": ui.get("NewX_AVM-DE_BuildType", "")}
    else:
        st["errors"]["update"] = err

    wan: dict = {}
    link, err = await box.try_soap(SVC_WANCOMMON, "GetCommonLinkProperties")
    if link is not None:
        wan.update({"access_type": link.get("NewWANAccessType", ""),
                    "link_status": link.get("NewPhysicalLinkStatus", ""),
                    "max_up_bps": _int(link.get("NewLayer1UpstreamMaxBitRate")),
                    "max_down_bps": _int(link.get("NewLayer1DownstreamMaxBitRate"))})
    else:
        st["errors"]["link"] = err
    for svc in (SVC_WANIP, SVC_WANPPP):
        if box.desc.get("services") and not box.has(svc):
            continue
        conn, err = await box.try_soap(svc, "GetInfo")
        if conn is None or not conn.get("NewConnectionStatus"):
            continue
        status = conn.get("NewConnectionStatus", "")
        # Die Box fuehrt beide Dienste; der verbundene zaehlt.
        if wan.get("connection_status") == "Connected" and status != "Connected":
            continue
        wan.update({"connection_status": status, "connection_type": "PPP" if svc == SVC_WANPPP else "IP",
                    "uptime": _int(conn.get("NewUptime")),
                    "external_ip": conn.get("NewExternalIPAddress", ""),
                    "last_error": conn.get("NewLastConnectionError", "")})
        if status == "Connected" and not wan["external_ip"]:
            ext, _ = await box.try_soap(svc, "GetExternalIPAddress")
            wan["external_ip"] = (ext or {}).get("NewExternalIPAddress", "")
    for key, action, field in (("bytes_sent", "GetTotalBytesSent", "NewTotalBytesSent"),
                               ("bytes_received", "GetTotalBytesReceived", "NewTotalBytesReceived")):
        val, _ = await box.try_soap(SVC_WANCOMMON, action)
        if val is not None:
            wan[key] = _int(val.get(field))
    st["wan"] = wan

    wlans: List[dict] = []
    for n in range(1, 5):
        svc = SVC_WLAN.format(n=n)
        if box.desc.get("services") and not box.has(svc):
            continue
        w, _ = await box.try_soap(svc, "GetInfo")
        if not w:
            continue
        clients, _ = await box.try_soap(svc, "GetTotalAssociations")
        wlans.append({"index": n, "ssid": w.get("NewSSID", ""), "enabled": _bool(w.get("NewEnable")),
                      "status": w.get("NewStatus", ""), "channel": _int(w.get("NewChannel")),
                      "standard": w.get("NewStandard", ""), "band": w.get("NewX_AVM-DE_FrequencyBand", ""),
                      "clients": _int((clients or {}).get("NewTotalAssociations"))})
    st["wlan"] = wlans

    if with_hosts:
        try:
            path = (await box.soap(SVC_HOSTS, "X_AVM-DE_GetHostListPath")).get("NewX_AVM-DE_HostListPath", "")
            hosts = parse_hosts(await box.get_tr(path)) if path else []
            st["hosts"] = sorted(hosts, key=lambda h: (not h["active"], (h["name"] or "").lower()))
            st["hosts_active"] = sum(1 for h in hosts if h["active"])
        except FritzAuthError:
            raise
        except FritzError as exc:
            cnt, _ = await box.try_soap(SVC_HOSTS, "GetHostNumberOfEntries")
            st["hosts_total"] = _int((cnt or {}).get("NewHostNumberOfEntries"))
            st["errors"]["hosts"] = str(exc)
    return st


def evaluate(st: dict) -> Tuple[str, List[dict]]:
    """Ampel und Probleme aus dem Zustand."""
    problems: List[dict] = []
    wan = st.get("wan") or {}
    link = (wan.get("link_status") or "").lower()
    conn = wan.get("connection_status") or ""
    if link and link not in ("up",):
        problems.append({"level": "critical", "what": "link",
                         "text": f"Internet-Leitung nicht synchron ({wan.get('link_status')})"})
    elif conn and conn != "Connected":
        last = wan.get("last_error") or ""
        problems.append({"level": "critical", "what": "wan",
                         "text": f"Internetverbindung getrennt ({conn}"
                                 + (f", {last}" if last and last != "ERROR_NONE" else "") + ")"})
    upd = st.get("update") or {}
    if upd.get("available"):
        problems.append({"level": "warning", "what": "update",
                         "text": f"FRITZ!OS-Update verfügbar{(' – ' + upd['version']) if upd.get('version') else ''}"})
    level = "ok"
    if any(p["level"] == "critical" for p in problems):
        level = "critical"
    elif any(p["level"] == "warning" for p in problems):
        level = "warning"
    return level, problems


# =============================================================================
# Suche: welche Box sieht ein Agent?
# =============================================================================
def candidate_hosts(agent: Optional[Agent]) -> List[str]:
    """Wo im Netz des Agents eine Box stehen koennte: fritz.box, das Gateway
    seines Netzes (x.y.z.1) und die Werksadresse 192.168.178.1."""
    out = [DEFAULT_HOST]
    ips: List[str] = []
    if agent is not None:
        inv = agent.inventory if isinstance(agent.inventory, dict) else {}
        for ip in (inv.get("local_ip"), agent.ip_address):
            if ip and ip not in ips:
                ips.append(str(ip))
    for ip in ips:
        m = re.match(r"^(10|172|192)\.(\d+)\.(\d+)\.(\d+)$", ip)
        if m:
            gw = f"{m.group(1)}.{m.group(2)}.{m.group(3)}.1"
            if gw not in out:
                out.append(gw)
    if "192.168.178.1" not in out:
        out.append("192.168.178.1")
    return out


async def probe(host: str, via_agent: Optional[int] = None, tr064_port: Optional[int] = None,
                timeout: float = PROBE_TIMEOUT) -> Optional[dict]:
    """Antwortet unter ``host`` eine FRITZ!Box? (ohne Anmeldung)"""
    box = FritzBox(host, via_agent=via_agent, tr064_port=tr064_port or TR064_PORT, timeout=timeout)
    async with box:
        try:
            desc = await box.describe()
        except FritzError:
            return None
    return {"host": host, "model": desc.get("model", ""), "friendly_name": desc.get("friendly_name", ""),
            "version": desc.get("version", ""), "via_agent_id": via_agent,
            "tr064": bool(desc.get("services"))}


async def search(agent: Optional[Agent], via_agent: Optional[int]) -> List[dict]:
    """Alle Kandidaten gleichzeitig fragen; gefundene Boxen (ohne Doppelte)."""
    hosts = candidate_hosts(agent)
    results = await asyncio.gather(*(probe(h, via_agent) for h in hosts), return_exceptions=True)
    found: List[dict] = []
    seen = set()
    for r in results:
        if isinstance(r, dict):
            key = (r.get("model"), r.get("friendly_name"), r.get("version"))
            if key in seen:
                continue
            seen.add(key)
            found.append(r)
    return found


# =============================================================================
# Ablauf mit Datenbank
# =============================================================================
def public(dev: FritzDevice, detail: bool = False) -> dict:
    st = dev.state or {}
    wan = st.get("wan") or {}
    out = {"id": dev.id, "name": dev.name, "host": dev.host, "web_port": dev.web_port,
           "tr064_port": dev.tr064_port, "enabled": dev.enabled, "site": dev.site, "status": dev.status,
           "model": dev.model, "serial": dev.serial, "firmware": dev.firmware, "secret_id": dev.secret_id,
           "collect_logs": dev.collect_logs, "log_agent_id": dev.log_agent_id,
           "poll_interval_sec": dev.poll_interval_sec, "last_poll_at": _iso(dev.last_poll_at),
           "last_ok_at": _iso(dev.last_ok_at), "last_error": dev.last_error, "last_log_at": _iso(dev.last_log_at),
           "problems": st.get("problems", []),
           "internet": {"status": wan.get("connection_status"), "external_ip": wan.get("external_ip"),
                        "access_type": wan.get("access_type"), "max_down_bps": wan.get("max_down_bps"),
                        "max_up_bps": wan.get("max_up_bps")},
           "update": st.get("update") or {}, "hosts_active": st.get("hosts_active"),
           "uptime": (st.get("system") or {}).get("uptime"),
           "via_agent_id": dev.via_agent_id,
           "relay": relay.status(dev.via_agent_id) if dev.via_agent_id else None}
    if detail:
        out["state"] = st
    return out


async def _credentials(db: AsyncSession, dev: FritzDevice) -> Tuple[str, str]:
    cred = await _credential(db, dev)
    return cred.get("username", ""), cred.get("password", "")


async def _credential(db: AsyncSession, dev: FritzDevice, fresh: bool = False) -> dict:
    """Zugang der Box (username, password, totp, …) - aus Vaultwarden oder lokal."""
    if not dev.secret_id:
        raise FritzError("Für diese FRITZ!Box ist keine Anmeldung hinterlegt.")
    return await vault.get(db, dev.secret_id, fresh=fresh)


async def check_login(dev: FritzDevice, username: str, password: str) -> str:
    """Anmeldung mit diesen Zugangsdaten an der Box pruefen (ohne zu speichern). Liefert den Benutzer."""
    async with _box_for(dev, username, password) as box:
        await connect_box(box)
        return box.username


def _box_for(dev: FritzDevice, username: str, password: str) -> FritzBox:
    return FritzBox(dev.host, username, password, via_agent=dev.via_agent_id,
                    web_port=dev.web_port, tr064_port=dev.tr064_port)


async def _log_device(db: AsyncSession, dev: FritzDevice) -> Agent:
    """Geraetezeile fuer das Ereignisprotokoll (wie beim n8n-Sammler)."""
    row = await db.get(Agent, dev.log_agent_id) if dev.log_agent_id else None
    if row is None:
        row = Agent(hostname=dev.name[:255], ip_address=dev.host[:45], device_type="fritzbox",
                    extra_data={"auth": "probe", "fritz_id": dev.id})
        if dev.tenant_id is not None:
            row.tenant_id = dev.tenant_id
        db.add(row)
        await db.flush()
        dev.log_agent_id = row.id
    row.last_seen = datetime.utcnow()
    if row.device_type in (None, "", "unknown"):
        row.device_type = "fritzbox"
    return row


async def collect_logs(db: AsyncSession, dev: FritzDevice, box: FritzBox) -> Tuple[int, str]:
    """Ereignisprotokoll holen und in die Logs schreiben. Liefert (neu, Weg)."""
    from . import logingest
    way = "web"
    try:
        entries = await box.event_log()
    except FritzAuthError:
        raise
    except FritzError as exc:
        logger.info("FRITZ!Box %s: Weboberfläche liefert kein Protokoll (%s) – TR-064", dev.name, exc)
        entries = await box.device_log()
        way = "tr064"
    if not entries:
        return 0, way
    row = await _log_device(db, dev)
    events = [SimpleNamespace(level=None, source=None, message=e["message"], timestamp=e["timestamp"],
                              event_id=e["event_id"], group=e["group"], facility=None) for e in entries]
    inserted = await logingest.store_events(db, row, row.hostname, dev.host, "fritzbox", events,
                                            via="fritzbox-probe")
    dev.last_log_at = datetime.utcnow()
    return inserted, way


async def refresh(db: AsyncSession, dev: FritzDevice, with_logs: Optional[bool] = None) -> dict:
    """Zustand lesen (und Protokoll holen), speichern, Aenderungen melden."""
    old = dev.status
    dev.last_poll_at = datetime.utcnow()
    try:
        user, pw = await _credentials(db, dev)
        async with _box_for(dev, user, pw) as box:
            await box.describe()
            if not box.username:
                try:
                    await box.login()
                except FritzAuthError:
                    raise
                except FritzError:
                    pass
            st = await read_state(box)
            if with_logs if with_logs is not None else dev.collect_logs:
                try:
                    new, way = await collect_logs(db, dev, box)
                    st["logs"] = {"new": new, "via": way, "at": _iso(datetime.utcnow())}
                except FritzError as exc:
                    st["errors"]["logs"] = str(exc)
        level, problems = evaluate(st)
        st["problems"] = problems
        prev = dev.state or {}
        for k in ("_notified_update",):
            if k in prev:
                st[k] = prev[k]
        dev.state = st
        sysd = st.get("system") or {}
        dev.model = (sysd.get("model") or dev.model or "")[:128]
        dev.serial = (sysd.get("serial") or dev.serial or "")[:128]
        dev.firmware = (sysd.get("firmware") or dev.firmware or "")[:128]
        dev.status, dev.last_ok_at, dev.last_error = level, datetime.utcnow(), None
    except (FritzError, vault.VaultError) as exc:
        dev.status, dev.last_error = "down", str(exc)
        st = dict(dev.state or {})
        st["problems"] = [{"level": "critical", "what": "down", "text": str(exc)}]
        dev.state = st
    await db.commit()
    await _notify(dev, old)
    await db.commit()                       # _notify merkt sich, welches Update schon gemeldet ist
    return public(dev, detail=True)


async def _notify(dev: FritzDevice, old: str) -> None:
    from . import alerts
    rank = {"ok": 0, "unknown": 0, "warning": 1, "critical": 2, "down": 3}
    new = dev.status
    link = f"/devices/fritzbox/{dev.id}"
    if rank.get(new, 0) > rank.get(old, 0) and new != "warning":
        text = "\n".join(p["text"] for p in (dev.state or {}).get("problems", [])[:8])
        await alerts.dispatch("fritzbox_problem",
                              f"RIMPERIO: FRITZ!Box „{dev.name}“ – "
                              f"{'nicht erreichbar' if new == 'down' else 'Problem'}",
                              text, level="critical", key=f"fritz:{dev.id}",
                              detail={"link": link, "fritz_id": dev.id})
    elif rank.get(new, 0) <= 1 and rank.get(old, 0) >= 2:
        alerts.forget(f"fritz:{dev.id}")
        await alerts.dispatch("recovered", f"RIMPERIO: FRITZ!Box „{dev.name}“ wieder in Ordnung", "",
                              level="info", key=f"fritz-ok:{dev.id}", detail={"link": link, "fritz_id": dev.id})
    upd = (dev.state or {}).get("update") or {}
    if upd.get("available") and (dev.state or {}).get("_notified_update") != upd.get("version"):
        st = dict(dev.state or {})
        st["_notified_update"] = upd.get("version")
        dev.state = st
        await alerts.dispatch("fritzbox_update_available",
                              f"RIMPERIO: FRITZ!OS-Update für „{dev.name}“",
                              upd.get("version") or "neue Version", level="info",
                              key=f"fritz-upd:{dev.id}:{upd.get('version')}", detail={"link": link, "fritz_id": dev.id})


async def connect(db: AsyncSession, *, actor: str, host: str, username: str, password: str,
                  name: str = "", site: str = "Standard", via_agent_id: Optional[int] = None,
                  web_port: Optional[int] = None, tr064_port: Optional[int] = None,
                  collect: bool = True, fritz_id: Optional[int] = None) -> dict:
    """Einrichten (oder neu anmelden): Box suchen, anmelden, Zustand lesen, speichern."""
    via = None
    if via_agent_id:
        via = await db.get(Agent, via_agent_id)
        if via is None:
            raise FritzError("Unbekannter Agent für die Sonde.")
    host = (host or DEFAULT_HOST).strip()
    box = FritzBox(host, username, password, via_agent=via_agent_id, web_port=web_port or WEB_PORT,
                   tr064_port=tr064_port or TR064_PORT)
    async with box:
        await connect_box(box)
        st = await read_state(box)
        log_test: Optional[str] = None
        if collect:
            try:
                await box.event_log()
                log_test = "web"
            except FritzAuthError as exc:
                log_test = f"Weboberfläche: {exc}"
            except FritzError:
                log_test = "tr064"
    existing = await db.get(FritzDevice, fritz_id) if fritz_id else None
    if existing is None:
        q = select(FritzDevice).where(FritzDevice.host == host)
        q = q.where(FritzDevice.via_agent_id == via_agent_id) if via_agent_id else \
            q.where(FritzDevice.via_agent_id.is_(None))
        existing = (await db.execute(q)).scalars().first()
    sysd = st.get("system") or {}
    label = name.strip() or (existing.name if existing else "") or sysd.get("friendly_name") or \
        sysd.get("model") or host
    secret = await vault.put(db, secret_id=existing.secret_id if existing else None, kind="fritzbox",
                             name=f"FRITZ!Box {label}", username=box.username, password=password,
                             uri=box.web)
    dev = existing or FritzDevice(host=host)
    dev.name = label[:128]
    dev.web_port, dev.tr064_port = web_port or WEB_PORT, tr064_port or TR064_PORT
    dev.secret_id, dev.site, dev.enabled, dev.collect_logs = secret.id, site or "Standard", True, collect
    dev.via_agent_id = via_agent_id
    if via is not None and existing is None and via.tenant_id is not None:
        dev.tenant_id = via.tenant_id
    level, problems = evaluate(st)
    st["problems"] = problems
    st["setup"] = {"log_way": log_test, "by": actor, "at": _iso(datetime.utcnow())}
    dev.state = st
    dev.model = (sysd.get("model") or "")[:128]
    dev.serial = (sysd.get("serial") or "")[:128]
    dev.firmware = (sysd.get("firmware") or "")[:128]
    dev.status, dev.last_error = level, None
    dev.last_ok_at = dev.last_poll_at = datetime.utcnow()
    if existing is None:
        db.add(dev)
    await db.commit()
    await db.refresh(dev)
    journal.fire(category="rmm", event="fritzbox.connected", actor=actor,
                 message=f"FRITZ!Box „{dev.name}“ ({dev.model or host}) verbunden"
                         + (f" – über den Agent {via.hostname} als Sonde." if via else " – direkt vom Server."))
    # Protokoll gleich einmal holen (laeuft im naechsten Takt sonst ohnehin)
    if collect:
        try:
            async with _box_for(dev, box.username, password) as b2:
                await b2.describe()
                new, way = await collect_logs(db, dev, b2)
                st2 = dict(dev.state or {})
                st2["logs"] = {"new": new, "via": way, "at": _iso(datetime.utcnow())}
                dev.state = st2
                await db.commit()
        except (FritzError, vault.VaultError) as exc:
            logger.info("FRITZ!Box %s: Protokoll beim Einrichten nicht geholt: %s", dev.name, exc)
    await db.refresh(dev)
    return public(dev, detail=True)


async def _backup_before_update(db: AsyncSession, dev: FritzDevice) -> str:
    """Vor dem FRITZ!OS-Update: Backup-Auftrag der Box laufen lassen, falls es einen gibt."""
    try:
        from . import backupjobs
        where = await backupjobs.run_fritz_config_before_update(db, dev)
        return f" Konfiguration vorher gesichert: {where}." if where else ""
    except Exception as exc:                                        # defensiv - Update deshalb nicht verhindern
        logger.warning("FRITZ!Box %s: Sicherung vor dem Update nicht möglich: %s", dev.name, exc)
        return f" Achtung: Sicherung vorher nicht möglich ({exc})."


async def action(db: AsyncSession, dev: FritzDevice, what: str, actor: str, mac: str = "") -> dict:
    """reboot | update | wake"""
    user, pw = await _credentials(db, dev)
    async with _box_for(dev, user, pw) as box:
        await box.describe()
        if what == "reboot":
            await box.reboot()
            text = f"FRITZ!Box „{dev.name}“ wird neu gestartet."
        elif what == "update":
            saved = await _backup_before_update(db, dev)
            await box.start_update()
            text = f"FRITZ!OS-Update auf „{dev.name}“ gestartet (die Box startet danach neu)." + saved
        elif what == "wake":
            if not re.match(r"^[0-9a-fA-F]{2}([:-][0-9a-fA-F]{2}){5}$", mac or ""):
                raise FritzError("Ungültige MAC-Adresse.")
            await box.wake(mac.replace("-", ":").upper())
            text = f"Wake-on-LAN für {mac} über „{dev.name}“ gesendet."
        else:
            raise FritzError("Unbekannte Aktion.")
    journal.fire(category="rmm", event=f"fritzbox.{what}", actor=actor, message=text)
    return {"status": "ok", "message": text}


# -----------------------------------------------------------------------------
# Einstellungen, Katalog, Sicherung (Detailseite)
# -----------------------------------------------------------------------------
@asynccontextmanager
async def opened(db: AsyncSession, dev: FritzDevice, cred: Optional[dict] = None) -> AsyncIterator[FritzBox]:
    """Angemeldete Verbindung zur Box (TR-064 beschrieben, Benutzer bekannt)."""
    cred = cred if cred is not None else await _credential(db, dev)
    user, pw = cred.get("username", ""), cred.get("password", "")
    async with _box_for(dev, user, pw) as box:
        await box.describe()
        if not box.username:
            try:
                await box.login()
            except FritzAuthError:
                raise
            except FritzError:
                pass
        yield box


# Katalog je Box und FRITZ!OS-Stand - die Beschreibungen aendern sich nur mit einem Update.
_catalogs: Dict[Tuple[int, str], List[dict]] = {}


async def catalog(db: AsyncSession, dev: FritzDevice, fresh: bool = False) -> List[dict]:
    key = (dev.id, dev.firmware or "")
    if not fresh and key in _catalogs:
        return _catalogs[key]
    async with opened(db, dev) as box:
        cat = await box.catalog()
    for k in [k for k in _catalogs if k[0] == dev.id]:
        _catalogs.pop(k, None)
    _catalogs[key] = cat
    return cat


async def readable_catalog(db: AsyncSession, dev: FritzDevice, fresh: bool = False) -> List[dict]:
    """Katalog mit Titeln, Erklaerungen und Gruppen (``fritzlabels``)."""
    return fritzlabels.annotate(await catalog(db, dev, fresh=fresh), (dev.state or {}).get("wlan"))


async def readable_result(db: AsyncSession, dev: FritzDevice, service: str, action_name: str,
                          result: Dict[str, str]) -> List[dict]:
    """Antwort einer Aktion als Zeilen mit Bezeichnung und lesbarem Wert."""
    svc = next((s for s in await catalog(db, dev) if s["service"] == service), None)
    act = next((a for a in (svc or {}).get("actions", []) if a["name"] == action_name), None)
    return fritzlabels.describe_result(svc["name"], act, result) if svc and act else []


async def call(db: AsyncSession, dev: FritzDevice, service: str, action_name: str, args: Dict[str, Any],
               actor: str) -> Dict[str, str]:
    """Eine beliebige TR-064-Aktion - nur, was die Box selbst beschreibt."""
    cat = await catalog(db, dev)
    svc = next((s for s in cat if s["service"] == service), None)
    if svc is None:
        raise FritzError(f"Die Box kennt den Dienst {service} nicht.")
    act = next((a for a in svc["actions"] if a["name"] == action_name), None)
    if act is None:
        raise FritzError(f"Der Dienst {svc['name']} kennt die Aktion {action_name} nicht.")
    allowed = {a["name"] for a in act["in"]}
    unknown = set(args) - allowed
    if unknown:
        raise FritzError(f"Unbekannte Angaben für {action_name}: {', '.join(sorted(unknown))}")
    send = {a["name"]: args.get(a["name"], a.get("default") or "") for a in act["in"]}
    async with opened(db, dev) as box:
        res = await box.soap(service, action_name, send)
    if not act["readonly"]:
        journal.fire(category="rmm", event="fritzbox.tr064", actor=actor,
                     message=f"FRITZ!Box „{dev.name}“: {fritzlabels.action(svc['name'], action_name)['title']} "
                             f"({svc['name']}#{action_name}) ausgeführt.")
    return res


async def export_password(db: AsyncSession, dev: FritzDevice, create: bool = True) -> Optional[str]:
    """Kennwort der Konfigurationssicherungen (im Tresor, beim ersten Mal erzeugt)."""
    if dev.export_secret_id:
        try:
            return (await vault.get(db, dev.export_secret_id)).get("password", "")
        except vault.VaultError:
            if not create:
                raise
    if not create:
        return None
    import secrets as _secrets
    pw = _secrets.token_urlsafe(18)
    secret = await vault.put(db, secret_id=None, kind="fritzbox_export", name=f"FRITZ!Box {dev.name} · Sicherung",
                             username="Kennwort der .export-Datei", password=pw, uri=f"http://{dev.host}",
                             notes=f"Kennwort der Konfigurationssicherungen von „{dev.name}“ "
                                   "(System → Sicherung → Wiederherstellen). Nicht löschen!")
    dev.export_secret_id = secret.id
    await db.commit()
    return pw


def export_name(dev: FritzDevice) -> str:
    model = re.sub(r"[^A-Za-z0-9._-]+", "_", dev.model or "FRITZ.Box").strip("_") or "FRITZ.Box"
    return f"{model}_{datetime.utcnow().strftime('%Y-%m-%d_%H%M')}.export"


def second_factor_hint(username: str) -> str:
    who = f"„{username}“" if username else "der Box"
    return (f"Ohne Tastendruck: an der Box unter System → FRITZ!Box-Benutzer → {who} → „Bestätigung per App "
            "(Einmalkennwort)“ einen Authenticator einrichten und den Einrichtungsschlüssel als TOTP im Zugang "
            "der Box hinterlegen – oder ihr den Vaultwarden-Eintrag mit TOTP zuordnen (FRITZ!Box → Zugang). "
            "RIMPERIO bestätigt dann bei jedem Lauf selbst.")


async def _next_totp_window() -> None:
    """Bis ins naechste TOTP-Zeitfenster warten - einen Code nimmt die Box nur einmal."""
    await _sleep(TOTP_STEP - (datetime.now(timezone.utc).timestamp() % TOTP_STEP) + 1)


async def _export_totp(box: FritzBox, password: str, totp: str, first: FritzError) -> Tuple[bytes, str]:
    """Bestaetigung per Einmalkennwort ueber die Weboberflaeche, dann die Sicherung dort holen.

    Weg 1 (wie Skripte, die das seit FRITZ!OS 7.39 tun): bestaetigen, dann
    ``firmwarecfg``. Liefert die Box danach keine Sicherung, Weg 2: erst die
    Sicherung anfordern (die Box merkt sich die Aktion, die bestaetigt werden
    muss), im naechsten Zeitfenster bestaetigen, dann erneut anfordern.
    Scheitert beides, nennt die Fehlermeldung jede Antwort der Box.
    """
    try:
        gen = vault.totp_for(totp)
    except vault.VaultError as vexc:
        raise FritzSecondFactor(f"{first} – {vexc}") from vexc
    logger.info("FRITZ!Box %s: Sicherung verlangt Bestätigung – per Einmalkennwort über die Weboberfläche", box.host)
    box.tfa_trace = []
    try:
        await box.confirm_totp(gen.now)
    except FritzAuthError as exc:
        raise FritzSecondFactor(f"{first} – Bestätigung per Einmalkennwort gescheitert: {exc} "
                                f"[Antworten der Box: {box.trace_text()}]") from exc
    try:
        return await box.export_config_web(password), "Weboberfläche + Einmalkennwort"
    except FritzAuthError:
        raise
    except FritzError as web_exc:
        logger.warning("FRITZ!Box %s: nach dem Einmalkennwort keine Sicherung (%s) – zweiter Weg: Sicherung "
                       "anfordern, dann bestätigen. Box: %s", box.host, web_exc, box.trace_text())
    # Weg 2
    try:
        await _next_totp_window()
        try:
            return await box.export_config_web(password), "Weboberfläche + Einmalkennwort"
        except FritzAuthError:
            raise
        except FritzError:
            pass                                    # erwartet: die Box will erst die Bestaetigung
        await box.confirm_totp(gen.now)
        return await box.export_config_web(password), "Weboberfläche + Einmalkennwort (Aktion zuerst)"
    except FritzError as exc:
        raise FritzSecondFactor(
            f"{first} – Bestätigung per Einmalkennwort: die Box liefert die Sicherung trotzdem nicht ({exc}). "
            f"Antworten der Box: {box.trace_text()}") from exc


async def export_with_box(box: FritzBox, password: str, totp: str = "") -> Tuple[bytes, str]:
    """Sicherung holen. Liefert (Daten, Weg).

    Verlangt die Box eine Bestaetigung (866): mit TOTP im Zugang bestaetigt
    RIMPERIO selbst per Einmalkennwort (kein Warten, nie ein Tastendruck -
    scheitert es, kommt die Fehlermeldung samt Antworten der Box). Nur ohne
    TOTP bittet RIMPERIO um einen Tastendruck bzw. die Wahl am Telefon
    (``box.on_confirm`` meldet es) und wartet darauf.
    """
    if not totp:
        try:
            return await box.export_config(password), "TR-064"
        except FritzAuthError as exc:
            if getattr(exc, "code", "") in SECOND_FACTOR_CODES or "nicht bestätigt" in str(exc):
                raise exc.__class__(f"{exc} {box.confirm_note or second_factor_hint(box.username)}") from exc
            raise
    try:
        return await box.export_config(password, confirm=False), "TR-064"
    except FritzSecondFactor as exc:
        if exc.code != "866":
            raise
        first: FritzError = exc
    # Mit TOTP gibt es KEINEN Tastendruck: scheitert das Einmalkennwort, kommt
    # sofort eine Fehlermeldung mit den Antworten der Box (statt zwei Minuten
    # "Bitte an der Box bestaetigen" und weiterer Versuche, die die Box bis zu
    # 60 Minuten sperren koennen).
    try:
        return await _export_totp(box, password, totp, first)
    except FritzError as totp_exc:
        logger.warning("FRITZ!Box %s: Sicherung per Einmalkennwort gescheitert: %s", box.host, totp_exc)
        raise


# Je Box nur eine Sicherung zugleich - die Box fuehrt nur eine Bestaetigung zugleich.
_export_locks: Dict[int, asyncio.Lock] = {}


async def export_config(db: AsyncSession, dev: FritzDevice, actor: str = "system",
                        on_confirm: Optional[Callable[[str, str], Awaitable[None]]] = None) -> bytes:
    """Konfigurationssicherung der Box (Inhalt der .export-Datei).

    Der Zugang wird frisch gelesen - eine Aenderung in Vaultwarden (Passwort,
    TOTP) gilt damit sofort. Verlangt die Box eine Bestaetigung, bestaetigt
    RIMPERIO mit dem TOTP des Zugangs; ohne TOTP geht eine Meldung an die App
    (und ``on_confirm`` bekommt den Hinweis), dann wartet RIMPERIO auf den
    Tastendruck an der Box.
    """
    from . import alerts
    pw = await export_password(db, dev)
    cred = await _credential(db, dev, fresh=True)
    totp, note, source = await totp_for_export(db, dev, cred)

    async with _export_locks.setdefault(dev.id, asyncio.Lock()), opened(db, dev, cred) as box:
        box.confirm_note = note

        async def confirm(how: str) -> None:
            why = box.confirm_note
            await alerts.dispatch("fritzbox_confirm", f"RIMPERIO: FRITZ!Box „{dev.name}“ – bitte bestätigen",
                                  f"Für die Konfigurationssicherung: {how} (innerhalb von "
                                  f"{int(CONFIRM_WAIT // 60)} Minuten)." + (f"\n\n{why}" if why else ""),
                                  level="warning", key=f"fritz-confirm:{dev.id}:{datetime.utcnow().isoformat()}",
                                  detail={"link": f"/devices/fritzbox/{dev.id}", "fritz_id": dev.id})
            if on_confirm:
                await on_confirm(how, why)

        box.on_confirm = confirm
        data, way = await export_with_box(box, pw or "", totp)
    if source:
        way += f" (TOTP aus dem Vaultwarden-Eintrag „{source}“)"
    journal.fire(category="backup", event="fritzbox.export", actor=actor,
                 message=f"FRITZ!Box „{dev.name}“: Konfiguration gesichert ({len(data) // 1024} KB, über {way}).")
    return data


async def totp_for_export(db: AsyncSession, dev: FritzDevice, cred: dict) -> Tuple[str, str, str]:
    """TOTP fuer die Bestaetigung der Sicherung. Liefert (TOTP, Hinweis, Quelle).

    Zuerst der Zugang der Box. Hat der keins, sucht RIMPERIO in Vaultwarden
    einen anderen Eintrag dieser Box mit TOTP (gleicher Benutzer, Adresse mit
    dem Host der Box oder Name der Box im Eintrag) - etwa den, mit dem bisher
    n8n die Sicherung gemacht hat. Passt genau einer, wird sein TOTP benutzt
    (Quelle = dessen Name). Der Hinweis erklaert, warum ggf. doch jemand an die
    Box muss.
    """
    totp = (cred.get("totp") or "").strip()
    if totp:
        return totp, "", ""
    user = cred.get("username") or ""
    found, names = await vault.find_totp(db, dev.secret_id, user, [dev.host], [dev.name])
    if found:
        logger.info("FRITZ!Box %s: TOTP aus dem Vaultwarden-Eintrag „%s“", dev.name, found.get("name"))
        return found["totp"], "", found.get("name") or "Vaultwarden"
    entry = f"„{cred['name']}“" if cred.get("name") else "der Box"
    if names:
        return "", (f"Im Zugang {entry} ist kein TOTP hinterlegt, und in Vaultwarden passen mehrere Einträge "
                    f"mit TOTP ({', '.join(f'„{n}“' for n in names[:5])}) – bitte den richtigen unter "
                    "FRITZ!Box → Zugang zuordnen, dann bestätigt RIMPERIO selbst."), ""
    return "", (f"Im Zugang {entry} (Benutzer „{user}“) ist kein TOTP hinterlegt, und in Vaultwarden fand sich "
                f"kein Eintrag mit TOTP für „{user}“ und {dev.host}. Unter FRITZ!Box → Zugang den Eintrag mit "
                "TOTP zuordnen, dann bestätigt RIMPERIO selbst."), ""


async def wlan(db: AsyncSession, dev: FritzDevice, with_keys: bool = False) -> List[dict]:
    async with opened(db, dev) as box:
        return await box.wlan_networks(with_keys=with_keys)


async def set_wlan(db: AsyncSession, dev: FritzDevice, n: int, actor: str, **changes: Any) -> str:
    async with opened(db, dev) as box:
        done = await box.set_wlan(n, **changes)
    text = f"FRITZ!Box „{dev.name}“: WLAN {n} geändert ({', '.join(done) or 'nichts'})."
    journal.fire(category="rmm", event="fritzbox.wlan", actor=actor, message=text)
    return text


def _wan_pref(dev: FritzDevice) -> str:
    return ((dev.state or {}).get("wan") or {}).get("connection_type") or ""


async def ports(db: AsyncSession, dev: FritzDevice) -> dict:
    async with opened(db, dev) as box:
        svc = box.wan_service(_wan_pref(dev))
        items = await box.port_mappings(svc)
    return {"service": svc.split(":")[-2], "items": items}


async def set_port(db: AsyncSession, dev: FritzDevice, m: dict, actor: str) -> str:
    async with opened(db, dev) as box:
        await box.add_port_mapping(box.wan_service(_wan_pref(dev)), m)
    text = (f"FRITZ!Box „{dev.name}“: Portfreigabe {m['protocol']} {m['external_port']} → "
            f"{m['internal_client']}:{m['internal_port']} {'an' if m.get('enabled', True) else 'aus'}.")
    journal.fire(category="rmm", event="fritzbox.port", actor=actor, message=text)
    return text


async def delete_port(db: AsyncSession, dev: FritzDevice, remote_host: str, external_port: int, protocol: str,
                      actor: str) -> str:
    async with opened(db, dev) as box:
        await box.delete_port_mapping(box.wan_service(_wan_pref(dev)), remote_host, external_port, protocol)
    text = f"FRITZ!Box „{dev.name}“: Portfreigabe {protocol} {external_port} entfernt."
    journal.fire(category="rmm", event="fritzbox.port", actor=actor, message=text)
    return text


async def calls(db: AsyncSession, dev: FritzDevice, limit: int = 200) -> List[dict]:
    async with opened(db, dev) as box:
        return await box.call_list(limit)


# -----------------------------------------------------------------------------
# Takt
# -----------------------------------------------------------------------------
_busy: Dict[int, bool] = {}


async def tick() -> None:
    from .database import async_session
    async with async_session() as db:
        devices = (await db.execute(select(FritzDevice).where(FritzDevice.enabled.is_(True)))).scalars().all()
        now = datetime.utcnow()
        # Tresor gesperrt: warten, statt im Takt zu scheitern.
        if devices and await vault.paused(db):
            return
        for dev in devices:
            if _busy.get(dev.id):
                continue
            due = not dev.last_poll_at or \
                (now - dev.last_poll_at) >= timedelta(seconds=dev.poll_interval_sec or 300)
            # Sonde gerade nicht da: nicht fragen (sonst nur Zeitueberschreitungen),
            # aber nach 15 min als "nicht erreichbar" fuehren.
            if due and dev.via_agent_id and not relay.ready(dev.via_agent_id):
                if dev.last_ok_at and now - dev.last_ok_at > timedelta(minutes=15) and dev.status != "down":
                    old = dev.status
                    dev.status = "down"
                    dev.last_error = "Der Agent im Netz der Box (Sonde) ist nicht verbunden."
                    st = dict(dev.state or {})
                    st["problems"] = [{"level": "critical", "what": "probe", "text": dev.last_error}]
                    dev.state = st
                    dev.last_poll_at = now
                    await db.commit()
                    await _notify(dev, old)
                continue
            if due:
                _busy[dev.id] = True
                try:
                    await refresh(db, dev)
                except Exception as exc:                            # defensiv
                    logger.warning("FRITZ!Box %s: Zustand nicht gelesen: %s", dev.name, exc)
                    await db.rollback()
                finally:
                    _busy.pop(dev.id, None)


async def ensure_schema() -> None:
    from sqlalchemy import text
    from .database import Base, engine
    from .models import FRITZ_TABLES, VAULT_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=VAULT_TABLES + FRITZ_TABLES))
            for sql in vault.SCHEMA_SQL:             # 0.21.0: zugeordnete Vaultwarden-Eintraege
                await conn.exec_driver_sql(sql)
            # Spalten, die nach der ersten Fassung dazukamen
            await conn.execute(text("ALTER TABLE fritz_devices ADD COLUMN IF NOT EXISTS export_secret_id INTEGER"))
        logger.info("FRITZ!Box-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("FRITZ!Box-Schema nicht angelegt: %s", exc)


async def loop() -> None:
    await asyncio.sleep(50)
    while True:
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.error("FRITZ!Box-Takt: %s", exc)
        await asyncio.sleep(60)
