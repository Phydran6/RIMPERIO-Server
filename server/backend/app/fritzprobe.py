# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.06.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - FRITZ!Box ueber einen Agent im selben Netz (Sonde):
#               TR-064 und Weboberflaeche, Zustand, Ereignisprotokoll, Aktionen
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
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import journal, relay, vault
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

# Feste Steueradressen der FRITZ!Box - falls /tr64desc.xml etwas nicht nennt.
FALLBACK_CONTROL = {
    SVC_DEVICEINFO: "/upnp/control/deviceinfo",
    SVC_DEVICECONFIG: "/upnp/control/deviceconfig",
    SVC_USERIF: "/upnp/control/userif",
    SVC_WANCOMMON: "/upnp/control/wancommonifconfig1",
    SVC_WANIP: "/upnp/control/wanipconnection1",
    SVC_WANPPP: "/upnp/control/wanpppconn1",
    SVC_HOSTS: "/upnp/control/hosts",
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
    "867": "zusätzliche Bestätigung an der Box gesperrt",
    "868": "zusätzliche Bestätigung an der Box läuft bereits",
}
# Nur diese Codes heissen "Anmeldung/Berechtigung" - der Rest ist ein
# gewoehnlicher Fehler, der z. B. nur einen Teil des Zustands betrifft.
UPNP_AUTH_CODES = {"606", "866", "867", "868"}


class FritzError(Exception):
    """Die Box hat abgelehnt oder ist (ueber die Sonde) nicht erreichbar."""


class FritzAuthError(FritzError):
    """Benutzer oder Kennwort falsch."""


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
    for svc in root.iter():
        if _local(svc.tag) != "service":
            continue
        stype = _find_text(svc, "serviceType")
        ctrl = _find_text(svc, "controlURL")
        if stype and ctrl and stype not in services:
            services[stype] = ctrl
    friendly = _find_text(root, "friendlyName")
    model = _find_text(root, "modelName") or _find_text(root, "modelDescription")
    version = _find_text(root, "Display") or _find_text(root, "modelNumber")
    manufacturer = _find_text(root, "manufacturer")
    return {"friendly_name": friendly, "model": model, "version": version, "manufacturer": manufacturer,
            "services": services}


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
    return FritzAuthError(msg) if code in UPNP_AUTH_CODES else FritzError(msg)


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
                   auth: bool = True) -> Dict[str, str]:
        assert self._c
        ctrl = self._control(service)
        if not ctrl:
            raise FritzError(f"Die Box kennt den Dienst {service.rsplit(':', 2)[-2]} nicht.")
        body_args = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in (args or {}).items())
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                f'<s:Envelope xmlns:s="{SOAP_NS}" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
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
            logger.warning("FRITZ!Box %s: %s#%s an %s -> HTTP %s, UPnP-Fehler %s (%s)", self.host,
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
    if not dev.secret_id:
        raise FritzError("Für diese FRITZ!Box ist keine Anmeldung hinterlegt.")
    cred = await vault.get(db, dev.secret_id)
    return cred.get("username", ""), cred.get("password", "")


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
                              level="info", key=f"fritz-ok:{dev.id}", detail={"link": link})
    upd = (dev.state or {}).get("update") or {}
    if upd.get("available") and (dev.state or {}).get("_notified_update") != upd.get("version"):
        st = dict(dev.state or {})
        st["_notified_update"] = upd.get("version")
        dev.state = st
        await alerts.dispatch("fritzbox_update_available",
                              f"RIMPERIO: FRITZ!OS-Update für „{dev.name}“",
                              upd.get("version") or "neue Version", level="info",
                              key=f"fritz-upd:{dev.id}:{upd.get('version')}", detail={"link": link})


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


async def action(db: AsyncSession, dev: FritzDevice, what: str, actor: str, mac: str = "") -> dict:
    """reboot | update | wake"""
    user, pw = await _credentials(db, dev)
    async with _box_for(dev, user, pw) as box:
        await box.describe()
        if what == "reboot":
            await box.reboot()
            text = f"FRITZ!Box „{dev.name}“ wird neu gestartet."
        elif what == "update":
            await box.start_update()
            text = f"FRITZ!OS-Update auf „{dev.name}“ gestartet (die Box startet danach neu)."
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
# Takt
# -----------------------------------------------------------------------------
_busy: Dict[int, bool] = {}


async def tick() -> None:
    from .database import async_session
    async with async_session() as db:
        devices = (await db.execute(select(FritzDevice).where(FritzDevice.enabled.is_(True)))).scalars().all()
        now = datetime.utcnow()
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
    from .database import Base, engine
    from .models import FRITZ_TABLES, VAULT_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=VAULT_TABLES + FRITZ_TABLES))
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
