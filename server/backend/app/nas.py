# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - NAS per HTTPS: Synology DSM (voll), TrueNAS (Basis),
#               Erkennung, Systemzustand, Firmware- und Paket-Updates, SNMP
# ==============================================================================
"""
NAS-Systeme ohne Agent, nur ueber ihre Web-API.

Ein NAS laesst selten fremde Software zu - jedes NAS spricht aber HTTPS. Genau
darueber laeuft hier alles: dieselben Aufrufe, die auch die Weboberflaeche des
NAS benutzt.

Synology DSM (Schwerpunkt)
--------------------------
* **Erkennung** ohne Anmeldung: ``/webapi/query.cgi?api=SYNO.API.Info`` - das
  beantwortet nur DSM. Die Netzwerksuche fragt so jedes System mit Port
  5000/5001 und schreibt "Synology DSM" an den Eintrag.
* **Anmeldung** mit einem Benutzer der Gruppe *administrators*. Ist fuer ihn
  Zwei-Faktor (TOTP) aktiv, fragt RIMPERIO beim Einrichten einmal den Code ab
  und laesst sich von DSM ein **Geraete-Token** geben ("diesem Geraet
  vertrauen"). Spaetere Anmeldungen brauchen dann keinen Code mehr. Wer das
  TOTP-Geheimnis hinterlegt (in Vaultwarden als TOTP des Eintrags), dem
  erzeugt RIMPERIO den Code notfalls selbst.
* **Zustand**: Modell, DSM-Version, Laufzeit, Temperatur, CPU/RAM,
  Speicherpools, Volumes, Platten (S.M.A.R.T., Temperatur), Pakete,
  verfuegbare Updates, SNMP, Auto-Update-Einstellungen, Hyper-Backup-Aufgaben.
* **Updates**: Paket-Updates (Download -> Upgrade) und DSM-Updates (Download ->
  Installation -> Neustart -> warten -> Version pruefen); von Hand oder im
  Wartungsfenster (``automation``).
* **Container** (Container Manager): Liste, Start/Stopp/Neustart, Image-Updates
  (von Hand oder im Wartungsfenster), Compose-Projekte - siehe app/nascontainers.py.
* **SNMP**: Beim Einrichten wird SNMP v2c mit einer zufaelligen Community
  eingeschaltet, von RIMPERIO aus geprueft und das NAS unter SNMP-Geraete
  angelegt (Vorlagen System, Schnittstellen, Host, Synology, Last).

Die DSM-Web-API ist nicht vollstaendig dokumentiert. Jeder Schritt schreibt
deshalb ins Protokoll des Vorgangs, was er gefragt und was DSM geantwortet
hat - faellt ein Aufruf in einer neuen DSM-Version weg, steht dort genau,
welcher.

TrueNAS
-------
REST-API v2.0 mit API-Schluessel: Systeminfo, Pools, Alarme, Update pruefen
und einspielen.

Andere NAS / Geraete mit Weboberflaeche
---------------------------------------
Nur Erreichbarkeit und Ablauf des Zertifikats.

NAS an einem anderen Standort
-----------------------------
Ist das NAS vom Server aus nicht erreichbar (anderes Netz, anderer Ort, kein
VPN), laufen dieselben Aufrufe ueber einen Agent an diesem Standort
(``via_agent_id``, siehe app/relay.py). Der Agent baut nur ausgehend HTTPS zum
Server auf; am Standort wird kein Port geoeffnet. Steht dort nichts ausser dem
NAS, laeuft der Agent als Synology-Paket auf dem NAS selbst und spricht mit
``127.0.0.1:5001``. SNMP fragt dann ebenfalls dieser Agent ab.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import socket
import ssl
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import journal, live, nascontainers, nasplan, relay, vault
from .models import (Agent, DiscoveredDevice, NasDevice, NasJob, SnmpCredential, SnmpDevice)

logger = logging.getLogger("rimperio.nas")

VENDOR_LABELS = {"synology": "Synology DSM", "truenas": "TrueNAS", "qnap": "QNAP QTS", "generic": "Weboberfläche"}
PROBE_PORTS = ((5001, "https"), (5000, "http"), (443, "https"), (80, "http"))
# Automatik und Stufen der Updates: app/nasplan.py
DEFAULT_AUTOMATION: Dict[str, Any] = nasplan.DEFAULT_AUTOMATION
UPDATE_CHECK_HOURS = 12

# Raspberry-Pi-Hersteller-Kennungen (MAC-OUI): Raspberry Pi Foundation / Trading.
PI_OUIS = ("b8:27:eb", "dc:a6:32", "e4:5f:01", "28:cd:c1", "d8:3a:dd", "2c:cf:67", "88:a2:9e")


class NasError(Exception):
    """Das NAS hat abgelehnt oder ist nicht erreichbar."""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


class NasNeedsOtp(NasError):
    """DSM verlangt einen Zwei-Faktor-Code."""


def is_raspberry_mac(mac: Optional[str]) -> bool:
    return bool(mac) and mac.lower()[:8] in PI_OUIS


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def base_url(scheme: str, host: str, port: Optional[int]) -> str:
    h = host.strip()
    if ":" in h and not h.startswith("["):
        h = f"[{h}]"
    default = 443 if scheme == "https" else 80
    return f"{scheme}://{h}" + (f":{port}" if port and port != default else "")


def _net_error(where: str, exc: Exception) -> NasError:
    text = str(exc)
    if text.startswith("über Agent:"):
        # Fehler auf dem Weg ueber den Agent am Standort: dessen Klartext zeigen.
        if "CERTIFICATE_VERIFY_FAILED" in text:
            return NasError(f"{where} ({text.replace(' (CERTIFICATE_VERIFY_FAILED)', '')}): Zertifikat nicht "
                            "vertrauenswürdig – „Zertifikat prüfen“ ausschalten.")
        return NasError(f"{where} – {text}")
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return NasError(f"{where}: Zertifikat nicht vertrauenswürdig – „Zertifikat prüfen“ ausschalten "
                        "oder in DSM ein gültiges Zertifikat einrichten.")
    if isinstance(exc, httpx.ConnectTimeout):
        return NasError(f"{where}: keine Antwort (Firewall? falsche IP?)")
    if isinstance(exc, httpx.TimeoutException):
        return NasError(f"{where}: Zeitüberschreitung")
    if isinstance(exc, httpx.ConnectError):
        return NasError(f"{where}: keine Verbindung – stimmen IP und Port (Synology: 5001 für HTTPS)?")
    return NasError(f"{where}: {text or exc.__class__.__name__}")


# =============================================================================
# Erkennung (ohne Anmeldung)
# =============================================================================
async def probe(host: str, port: Optional[int] = None, scheme: Optional[str] = None,
                timeout: float = 4.0, via_agent: Optional[int] = None) -> Optional[dict]:
    """Was antwortet unter dieser Adresse? None = kein bekanntes NAS.
    ``via_agent``: vom Agent am Standort aus fragen statt vom Server."""
    candidates = [(port, scheme or ("https" if port in (5001, 443, 8443) else "http"))] if port else list(PROBE_PORTS)
    if via_agent and not relay.ready(via_agent):
        raise NasError(f"{host}: Der Agent am Standort ist gerade nicht verbunden (oder zu alt für die "
                       "Weiterleitung – ab Version 0.5.0).")
    async with httpx.AsyncClient(verify=False, timeout=timeout, follow_redirects=False,
                                 transport=relay.transport(via_agent)) as c:
        for p, sch in candidates:
            base = base_url(sch, host, p)
            try:
                r = await c.get(base + "/webapi/query.cgi", params={
                    "api": "SYNO.API.Info", "version": "1", "method": "query",
                    "query": "SYNO.API.Auth,SYNO.Core.System,SYNO.Core.Upgrade.Server"})
            except httpx.HTTPError:
                continue
            try:
                data = r.json()
            except ValueError:
                data = None
            if isinstance(data, dict) and data.get("success") and "SYNO.API.Auth" in (data.get("data") or {}):
                auth = data["data"]["SYNO.API.Auth"]
                return {"vendor": "synology", "label": "Synology DSM", "host": host, "port": p, "scheme": sch,
                        "url": base, "dsm7": int(auth.get("maxVersion", 0)) >= 7,
                        "auth_max": auth.get("maxVersion"), "tls": sch == "https", "via_agent_id": via_agent}
            # Kein DSM - vielleicht etwas anderes mit Weboberflaeche?
            try:
                root = await c.get(base + "/")
                text = root.text[:20000]
            except httpx.HTTPError:
                continue
            low = text.lower()
            if "truenas" in low or "freenas" in low:
                return {"vendor": "truenas", "label": "TrueNAS", "host": host, "port": p, "scheme": sch,
                        "url": base, "tls": sch == "https", "via_agent_id": via_agent}
            if "qnap" in low or "qts" in low and "cgi-bin" in low:
                return {"vendor": "qnap", "label": "QNAP", "host": host, "port": p, "scheme": sch,
                        "url": base, "tls": sch == "https", "via_agent_id": via_agent}
    return None


def cert_info(host: str, port: int, timeout: float = 4.0) -> Optional[dict]:
    """Ablauf und Aussteller des Zertifikats (ohne es zu pruefen)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as tls:
                der = tls.getpeercert(binary_form=True)
    except OSError:
        return None
    return cert_from_der(der)


async def certificate(host: str, port: int, via_agent: Optional[int] = None) -> Optional[dict]:
    """Wie ``cert_info`` - mit ``via_agent`` vom Agent am Standort aus gesehen."""
    if via_agent:
        der = await relay.peer_certificate(via_agent, base_url("https", host, port) + "/")
        return cert_from_der(der) if der else None
    return await asyncio.to_thread(cert_info, host, port)


def cert_from_der(der: Optional[bytes]) -> Optional[dict]:
    if not der:
        return None
    try:
        from cryptography import x509
        cert = x509.load_der_x509_certificate(der)
        not_after = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after
        if not_after.tzinfo is not None:
            not_after = not_after.replace(tzinfo=None)
        issuer = cert.issuer.rfc4514_string()
        subject = cert.subject.rfc4514_string()
        return {"not_after": _iso(not_after), "days_left": (not_after - datetime.utcnow()).days,
                "issuer": issuer[:200], "subject": subject[:200], "self_signed": issuer == subject}
    except Exception:                                               # defensiv
        return None


# =============================================================================
# Synology DSM
# =============================================================================
DSM_ERRORS = {
    100: "unbekannter Fehler", 101: "Angabe fehlt oder ungültig", 102: "Schnittstelle gibt es nicht",
    103: "Methode gibt es nicht", 104: "Version wird nicht unterstützt", 105: "keine Berechtigung (Konto ist kein Administrator?)",
    106: "Sitzung abgelaufen", 107: "Sitzung durch zweite Anmeldung beendet", 114: "Angabe fehlt",
    117: "Funktion nur im Netz des NAS", 119: "Sitzung unbekannt", 120: "Angabe ungültig",
}
# Paketzentrum (SYNO.Core.Package.*): DSM liefert nur Nummern.
PACKAGE_ERRORS = {
    4500: "Paketzentrum: allgemeiner Fehler", 4501: "Paket nicht gefunden bzw. Download nicht möglich",
    4502: "Paketdatei ungültig oder beschädigt (Prüfsumme)", 4503: "nicht genug freier Speicher auf dem Volume",
    4504: "Paket passt nicht zu diesem Modell bzw. dieser DSM-Version",
    4505: "Abhängigkeit fehlt (anderes Paket muss zuerst installiert/aktualisiert werden)",
    4506: "Paket läuft noch und lässt sich nicht anhalten", 4507: "Signatur des Pakets ungültig",
    4508: "Paket wird gerade von DSM installiert oder aktualisiert",
    4520: "Download fehlgeschlagen (Internetverbindung des NAS?)",
}
AUTH_ERRORS = {
    400: "Benutzer oder Passwort falsch", 401: "Konto deaktiviert", 402: "Anmeldung für dieses Konto nicht erlaubt",
    403: "Zwei-Faktor-Code nötig", 404: "Zwei-Faktor-Code falsch", 406: "DSM verlangt für dieses Konto Zwei-Faktor – bitte erst in DSM einrichten",
    407: "IP-Adresse gesperrt (zu viele Fehlversuche) – in DSM unter Sicherheit → Schutz entsperren",
    408: "Passwort abgelaufen", 409: "Passwort abgelaufen", 410: "Passwort muss geändert werden",
}


def _encode(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return str(v)


class Synology:
    """Eine Verbindung zu einem DSM. ``async with`` oder login()/logout()."""

    def __init__(self, base: str, verify: bool = False, timeout: float = 30.0,
                 via_agent: Optional[int] = None) -> None:
        self.base = base.rstrip("/")
        self.verify = verify
        self.timeout = timeout
        self.via_agent = via_agent
        self.apis: Dict[str, dict] = {}
        self.sid = ""
        self.synotoken = ""
        self.device_token = ""
        self.otp_used = False
        self.account = ""
        # Eigener Sitzungsname je Verbindung: DSM beendet beim Abmelden alle
        # Sitzungen mit diesem Namen. Mit einem gemeinsamen Namen ("RIMPERIO")
        # warf die regelmaessige Zustandsabfrage einen laufenden Paket-Download
        # mitten drin hinaus ("Sitzung abgelaufen" beim Paket-Update).
        self.session_name = f"RIMPERIO-{secrets.token_hex(4)}"
        self._relogin: Optional[tuple] = None
        self._c: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "Synology":
        self._c = httpx.AsyncClient(verify=self.verify, timeout=self.timeout,
                                    transport=relay.transport(self.via_agent, self.verify))
        return self

    async def __aexit__(self, *exc) -> None:
        try:
            if self.sid:
                await self.logout()
        finally:
            if self._c:
                await self._c.aclose()

    async def info(self) -> Dict[str, dict]:
        assert self._c
        try:
            r = await self._c.get(self.base + "/webapi/query.cgi",
                                  params={"api": "SYNO.API.Info", "version": "1", "method": "query"})
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise _net_error(self.base, exc) from exc
        if not data.get("success"):
            raise NasError("Keine Synology-Schnittstelle unter dieser Adresse.")
        self.apis = data.get("data") or {}
        return self.apis

    def has(self, api: str) -> bool:
        return api in self.apis

    def _version(self, api: str, wanted: Optional[int]) -> int:
        spec = self.apis.get(api) or {}
        hi, lo = int(spec.get("maxVersion", 1)), int(spec.get("minVersion", 1))
        if wanted is None:
            return hi
        return max(lo, min(hi, int(wanted)))

    async def login(self, account: str, password: str, otp: str = "", device_token: str = "") -> dict:
        if not self.apis:
            await self.info()
        if "SYNO.API.Auth" not in self.apis:
            raise NasError("DSM meldet keine Anmelde-Schnittstelle.")
        ver = self._version("SYNO.API.Auth", 7)
        params = {"api": "SYNO.API.Auth", "version": str(ver), "method": "login", "account": account,
                  "passwd": password, "session": self.session_name, "format": "sid", "enable_syno_token": "yes",
                  "device_name": "RIMPERIO"}
        if otp:
            params.update({"otp_code": otp.replace(" ", ""), "enable_device_token": "yes"})
        elif device_token:
            params["device_id"] = device_token
        path = (self.apis["SYNO.API.Auth"].get("path") or "entry.cgi")
        assert self._c
        try:
            r = await self._c.post(f"{self.base}/webapi/{path}", data=params)
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise _net_error(self.base, exc) from exc
        if not data.get("success"):
            code = int((data.get("error") or {}).get("code", 0) or 0)
            if code in (403, 406) or (code == 404 and not otp and device_token):
                raise NasNeedsOtp(AUTH_ERRORS.get(code, "Zwei-Faktor-Code nötig"), code)
            raise NasError(f"Anmeldung abgelehnt: {AUTH_ERRORS.get(code, DSM_ERRORS.get(code, f'Fehler {code}'))}", code)
        d = data.get("data") or {}
        self.sid = d.get("sid", "")
        self.synotoken = d.get("synotoken", "")
        self.device_token = d.get("did") or d.get("device_id") or device_token or ""
        self.otp_used = bool(otp or device_token)
        self.account = account
        # Fuer eine erneute Anmeldung, falls DSM die Sitzung unterwegs verwirft -
        # nur mit Geraete-Token (ein TOTP-Code gilt nur einmal).
        self._relogin = (account, password, self.device_token) if (self.device_token or not otp) else None
        return d

    async def logout(self) -> None:
        try:
            await self.call("SYNO.API.Auth", "logout", version=self._version("SYNO.API.Auth", 6),
                            session=self.session_name, _retry=False)
        except NasError:
            pass
        self.sid = ""

    async def call(self, api: str, method: str, version: Optional[int] = None,
                   raw: bool = False, timeout: Optional[float] = None, _retry: bool = True, **params) -> Any:
        try:
            return await self._call(api, method, version, raw, timeout, **params)
        except NasError as exc:
            # Sitzung abgelaufen/verdraengt (106/107/119): einmal neu anmelden und wiederholen.
            if not (_retry and exc.code in (106, 107, 119) and self._relogin and api != "SYNO.API.Auth"):
                raise
            account, password, token = self._relogin
            logger.info("DSM %s: Sitzung verloren (%s) - melde neu an", self.base, exc.code)
            self.sid = ""
            await self.login(account, password, device_token=token)
            return await self._call(api, method, version, raw, timeout, **params)

    async def _call(self, api: str, method: str, version: Optional[int] = None,
                    raw: bool = False, timeout: Optional[float] = None, **params) -> Any:
        if api not in self.apis:
            raise NasError(f"{api} gibt es auf diesem DSM nicht.", 102)
        spec = self.apis[api]
        form = {"api": api, "version": str(self._version(api, version)), "method": method}
        form.update({k: _encode(v) for k, v in params.items() if v is not None})
        if self.sid:
            form["_sid"] = self.sid
        headers = {"X-SYNO-TOKEN": self.synotoken} if self.synotoken else {}
        assert self._c
        try:
            r = await self._c.post(f"{self.base}/webapi/{spec.get('path') or 'entry.cgi'}", data=form,
                                   headers=headers, timeout=timeout or self.timeout)
        except httpx.HTTPError as exc:
            raise _net_error(self.base, exc) from exc
        if raw:
            ctype = r.headers.get("content-type", "")
            if "json" in ctype:
                data = r.json()
                if not data.get("success", True):
                    code = int((data.get("error") or {}).get("code", 0) or 0)
                    raise NasError(f"{api}.{method}: {DSM_ERRORS.get(code, f'Fehler {code}')}", code)
            return r.content
        try:
            data = r.json()
        except ValueError as exc:
            raise NasError(f"{api}.{method}: keine lesbare Antwort (HTTP {r.status_code}).") from exc
        if not data.get("success"):
            err = data.get("error") or {}
            code = int(err.get("code", 0) or 0)
            text = DSM_ERRORS.get(code) or f"Fehler {code}"
            if api.startswith("SYNO.Core.Package") and code in PACKAGE_ERRORS:
                text = f"{PACKAGE_ERRORS[code]} (Fehler {code})"
            extra = err.get("errors")
            if isinstance(extra, (dict, list)) and extra:
                text += f" ({json.dumps(extra, ensure_ascii=False)[:200]})"
            raise NasError(f"{api}.{method}: {text}", code)
        return data.get("data") if data.get("data") is not None else {}

    async def try_call(self, api: str, method: str, **kw) -> Tuple[Any, Optional[str]]:
        try:
            return await self.call(api, method, **kw), None
        except NasError as exc:
            return None, str(exc)


async def synology_session(db: AsyncSession, nas: NasDevice, otp: str = "") -> Synology:
    """Angemeldete DSM-Verbindung (der Aufrufer schliesst mit __aexit__)."""
    if not nas.secret_id:
        raise NasError("Für dieses NAS ist keine Anmeldung hinterlegt.")
    cred = await vault.get(db, nas.secret_id)
    dsm = Synology(base_url(nas.scheme, nas.host, nas.port), verify=bool(nas.verify_tls),
                   via_agent=nas.via_agent_id)
    await dsm.__aenter__()
    try:
        token = (cred.get("fields") or {}).get("device_token", "")
        code = otp
        if not code and not token and cred.get("totp"):
            code = vault.totp_now(cred["totp"])
        try:
            await dsm.login(cred.get("username", ""), cred.get("password", ""), otp=code, device_token=token)
        except NasNeedsOtp:
            if not code and cred.get("totp"):
                await dsm.login(cred.get("username", ""), cred.get("password", ""),
                                otp=vault.totp_now(cred["totp"]))
            else:
                raise
        if dsm.device_token and dsm.device_token != token:
            await vault.set_field(db, nas.secret_id, "device_token", dsm.device_token)
        return dsm
    except BaseException:
        await dsm.__aexit__(None, None, None)
        raise


# -----------------------------------------------------------------------------
# Zustand lesen
# -----------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _size(d: Any) -> Tuple[Optional[float], Optional[float]]:
    if not isinstance(d, dict):
        return None, None
    return _num(d.get("total")), _num(d.get("used"))


async def synology_state(dsm: Synology) -> dict:
    """Gesamtzustand. Fehlende Teile stehen in ``errors`` - der Rest kommt trotzdem."""
    st: Dict[str, Any] = {"vendor": "synology", "errors": {}, "read_at": _iso(datetime.utcnow())}

    async def part(key: str, api: str, method: str, **kw):
        if not dsm.has(api):
            return None
        data, err = await dsm.try_call(api, method, **kw)
        if err:
            st["errors"][key] = err
        return data

    sysinfo = await part("system", "SYNO.Core.System", "info", version=1) or {}
    dsminfo = await part("dsm", "SYNO.DSM.Info", "getinfo", version=2) or {}
    st["system"] = {
        "model": sysinfo.get("model") or dsminfo.get("model") or "",
        "serial": sysinfo.get("serial") or dsminfo.get("serial") or "",
        "firmware": sysinfo.get("firmware_ver") or dsminfo.get("version_string") or "",
        "firmware_date": sysinfo.get("firmware_date", ""),
        "uptime": sysinfo.get("up_time") or dsminfo.get("uptime") or "",
        "temperature": _num(sysinfo.get("sys_temp") or dsminfo.get("temperature")),
        "temperature_warning": bool(sysinfo.get("temperature_warning") or dsminfo.get("temperature_warn")),
        "ram_mb": _num(sysinfo.get("ram_size") or dsminfo.get("ram")),
        "cpu": " ".join(str(sysinfo.get(k, "")) for k in ("cpu_vendor", "cpu_family", "cpu_series")).strip(),
        "cpu_cores": sysinfo.get("cpu_cores"),
        "time": sysinfo.get("time", ""),
        "ntp": sysinfo.get("enabled_ntp"),
    }
    util = await part("utilization", "SYNO.Core.System.Utilization", "get", version=1) or {}
    cpu = util.get("cpu") or {}
    mem = util.get("memory") or {}
    st["load"] = {
        "cpu": sum(_num(cpu.get(k)) or 0 for k in ("user_load", "system_load", "other_load")) if cpu else None,
        "load1": _num(cpu.get("1min_load")),
        "mem": _num(mem.get("real_usage")),
        "mem_total_kb": _num(mem.get("total_real")),
        "net": [{"device": n.get("device"), "rx": _num(n.get("rx")), "tx": _num(n.get("tx"))}
                for n in (util.get("network") or []) if isinstance(n, dict)],
    }
    storage = await part("storage", "SYNO.Storage.CGI.Storage", "load_info", version=1) or {}
    st["disks"] = [{
        "id": d.get("id"), "name": d.get("name") or d.get("longName") or d.get("id"), "model": d.get("model", "").strip(),
        "vendor": (d.get("vendor") or "").strip(), "serial": d.get("serial", ""), "status": d.get("status", ""),
        "smart": d.get("smart_status", ""), "temp": _num(d.get("temp")), "size": _num(d.get("size_total")),
        "type": d.get("diskType", ""), "pool": d.get("used_by", ""), "remain_life": d.get("remain_life"),
    } for d in (storage.get("disks") or []) if isinstance(d, dict)]
    st["pools"] = []
    for p in storage.get("storagePools") or []:
        total, used = _size(p.get("size"))
        st["pools"].append({"id": p.get("id"), "name": p.get("display_name") or p.get("id"), "status": p.get("status", ""),
                            "raid": p.get("device_type") or p.get("raidType", ""), "total": total, "used": used})
    st["volumes"] = []
    for v in storage.get("volumes") or []:
        total, used = _size(v.get("size"))
        st["volumes"].append({"id": v.get("id"), "name": v.get("display_name") or v.get("vol_path") or v.get("id"),
                              "path": v.get("vol_path", ""), "status": v.get("status", ""), "fs": v.get("fs_type", ""),
                              "total": total, "used": used,
                              "percent": round(used / total * 100, 1) if total and used is not None else None})
    pk = await part("packages", "SYNO.Core.Package", "list", additional=["status"]) or {}
    st["packages"] = [{"id": p.get("id"), "name": p.get("name") or p.get("id"), "version": p.get("version", ""),
                       "status": ((p.get("additional") or {}).get("status") or "")}
                      for p in (pk.get("packages") or []) if isinstance(p, dict)]
    snmp_cfg = await part("snmp", "SYNO.Core.SNMP", "get") or {}
    st["snmp"] = {k: v for k, v in snmp_cfg.items() if "pass" not in k.lower()} if isinstance(snmp_cfg, dict) else {}
    st["snmp_enabled"] = _snmp_enabled(snmp_cfg)
    st["dsm_autoupdate"] = await part("upgrade_setting", "SYNO.Core.Upgrade.Setting", "get") or {}
    st["pkg_autoupdate"] = await part("package_setting", "SYNO.Core.Package.Setting", "get") or {}
    tasks = await part("hyperbackup", "SYNO.Backup.Task", "list", version=1,
                       additional=["last_bkp_time", "next_bkp_time", "last_bkp_result", "is_modified",
                                   "last_bkp_progress"]) or {}
    st["backup_tasks"] = [_hb_task(t) for t in (tasks.get("task_list") or tasks.get("tasks") or [])
                          if isinstance(t, dict)]
    try:
        st["containers"] = await nascontainers.synology_read(dsm)
    except Exception as exc:                                        # defensiv - Rest des Zustands bleibt
        st["errors"]["containers"] = str(exc)
    return st


def _hb_task(t: dict) -> dict:
    add = t.get("additional") or {}
    return {"id": t.get("task_id"), "name": t.get("name", ""), "state": t.get("state", ""),
            "status": t.get("status", ""), "type": t.get("type", ""), "target": t.get("target_type") or t.get("repo_id"),
            "last_time": add.get("last_bkp_time") or t.get("last_bkp_time"),
            "last_result": add.get("last_bkp_result") or t.get("last_bkp_result"),
            "next_time": add.get("next_bkp_time") or t.get("next_bkp_time"),
            "progress": add.get("last_bkp_progress")}


def _snmp_enabled(cfg: Any) -> Optional[bool]:
    if not isinstance(cfg, dict) or not cfg:
        return None
    for k, v in cfg.items():
        kl = k.lower()
        if "enable" in kl and "v3" not in kl and isinstance(v, bool):
            if not v:
                return False
    flags = [v for k, v in cfg.items() if "enable" in k.lower() and isinstance(v, bool)]
    return any(flags) if flags else None


def evaluate(st: dict) -> Tuple[str, List[dict]]:
    """Status und Probleme aus dem Zustand."""
    problems: List[dict] = []

    def add(level: str, what: str, text: str) -> None:
        problems.append({"level": level, "what": what, "text": text})

    for d in st.get("disks") or []:
        s, smart = (d.get("status") or "").lower(), (d.get("smart") or "").lower()
        if s and s not in ("normal", "initialized", "not_use", "notuse", "hotspare"):
            add("critical" if s in ("crashed", "failing", "broken", "abnormal") else "warning",
                f"disk:{d.get('id')}", f"Platte {d.get('name')}: {d.get('status')}")
        if smart and smart not in ("normal", "safe", "ok", ""):
            add("critical" if smart in ("failing", "damage", "abnormal") else "warning",
                f"smart:{d.get('id')}", f"Platte {d.get('name')}: S.M.A.R.T. {d.get('smart')}")
        if d.get("temp") and d["temp"] >= 60:
            add("warning", f"disktemp:{d.get('id')}", f"Platte {d.get('name')}: {d['temp']:.0f} °C")
    for p in st.get("pools") or []:
        s = (p.get("status") or "").lower()
        if s and s != "normal":
            add("critical" if s in ("crashed", "degrade", "degraded") else "warning",
                f"pool:{p.get('id')}", f"Speicherpool {p.get('name')}: {p.get('status')}")
    for v in st.get("volumes") or []:
        s = (v.get("status") or "").lower()
        if s and s not in ("normal", "background"):
            add("critical" if s in ("crashed", "degrade", "degraded", "read_only") else "warning",
                f"vol:{v.get('id')}", f"Volume {v.get('name')}: {v.get('status')}")
        pct = v.get("percent")
        if pct is not None and pct >= 90:
            add("critical" if pct >= 95 else "warning", f"volfull:{v.get('id')}", f"Volume {v.get('name')} zu {pct:.0f} % belegt")
        elif pct is not None and pct >= 80:
            add("warning", f"volfull:{v.get('id')}", f"Volume {v.get('name')} zu {pct:.0f} % belegt")
    sysd = st.get("system") or {}
    if sysd.get("temperature_warning"):
        add("warning", "temp", f"Temperatur zu hoch ({sysd.get('temperature')} °C)")
    for t in st.get("backup_tasks") or []:
        res = (t.get("last_result") or "").lower()
        if res and res not in ("done", "success", "backingup", "none", "resuming", ""):
            add("warning", f"hb:{t.get('id')}", f"Hyper Backup „{t.get('name')}“: letzter Lauf {t.get('last_result')}")
    for key, err in (st.get("errors") or {}).items():
        if key in ("system", "storage"):
            add("warning", f"api:{key}", f"Nicht lesbar ({key}): {err}")
    level = "ok"
    if any(p["level"] == "critical" for p in problems):
        level = "critical"
    elif problems:
        level = "warning"
    return level, problems


# -----------------------------------------------------------------------------
# Updates
# -----------------------------------------------------------------------------
def version_key(v: str) -> Tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


async def synology_updates(dsm: Synology, installed: Optional[List[dict]] = None) -> dict:
    out: Dict[str, Any] = {"dsm": None, "packages": [], "errors": {}, "checked_at": _iso(datetime.utcnow())}
    if dsm.has("SYNO.Core.Upgrade.Server"):
        data, err = await dsm.try_call("SYNO.Core.Upgrade.Server", "check", user_reading=True,
                                       need_auto_smallupdate=True, need_promotion=False, timeout=60)
        if err:
            out["errors"]["dsm"] = err
        elif isinstance(data, dict):
            upd = data.get("update") or {}
            out["dsm"] = {"available": bool(upd.get("available")), "version": upd.get("version", ""),
                          "reboot": upd.get("reboot", ""), "type": upd.get("type", ""),
                          "restart": upd.get("restart", ""),
                          "major": bool(upd.get("type") == "upgrade" or upd.get("is_major")),
                          "detail": {k: v for k, v in upd.items() if isinstance(v, (str, int, bool, float))}}
    if installed is None:
        pk, err = await dsm.try_call("SYNO.Core.Package", "list")
        installed = [{"id": p.get("id"), "version": p.get("version", ""), "name": p.get("name", "")}
                     for p in ((pk or {}).get("packages") or [])]
    if dsm.has("SYNO.Core.Package.Server"):
        data, err = await dsm.try_call("SYNO.Core.Package.Server", "list", blforcereload=True,
                                       blloadothers=False, timeout=90)
        if err:
            out["errors"]["packages"] = err
        else:
            have = {p["id"]: p for p in installed if p.get("id")}
            for p in (data or {}).get("packages") or []:
                pid = p.get("id")
                if pid in have and p.get("version") and version_key(p["version"]) > version_key(have[pid]["version"]):
                    if p.get("beta"):
                        continue
                    out["packages"].append({
                        "id": pid, "name": have[pid].get("name") or p.get("dname") or pid,
                        "installed": have[pid]["version"], "available": p["version"],
                        "link": p.get("link", ""), "md5": p.get("md5", ""), "size": p.get("size", ""),
                        "changelog": (p.get("changelog") or "")[:2000],
                        "reboot": bool(p.get("install_reboot"))})
    return out


async def _wait(seconds: float) -> None:
    await asyncio.sleep(seconds)


# Leere Zusatzangaben fuer Installation.install/upgrade - als JSON-Zeichenkette kodiert.
_EXTRA_VALUES = json.dumps(json.dumps({}))


def _json_str(v: Any) -> Any:
    """Wie die DSM-Oberflaeche: Zeichenketten JSON-kodiert ("name" statt name)."""
    return json.dumps(v) if isinstance(v, str) else v


async def _installed_version(dsm: Synology, pid: str) -> Optional[str]:
    """Installierte Version eines Pakets laut DSM (None, wenn nicht ermittelbar)."""
    if not dsm.has("SYNO.Core.Package"):
        return None
    data, _ = await dsm.try_call("SYNO.Core.Package", "get", id=pid)
    if isinstance(data, dict) and data.get("version"):
        return str(data["version"])
    data, _ = await dsm.try_call("SYNO.Core.Package", "list")
    for p in (data or {}).get("packages") or []:
        if p.get("id") == pid:
            return str(p.get("version") or "")
    return None


def _brief(d: Any, keys: Tuple[str, ...]) -> str:
    """Die fuer die Fehlersuche wichtigen Felder einer DSM-Antwort, knapp."""
    if not isinstance(d, dict):
        return str(d)[:200]
    return ", ".join(f"{k}={d[k]}" for k in keys if d.get(k) not in (None, "")) or "keine Angaben"


async def _pkg_download(dsm: Synology, pkg: dict, log) -> Tuple[str, dict, dict]:
    """Paket aufs NAS laden. Liefert (task_id, letzter Status, Download.check)."""
    pid = pkg["id"]
    api = "SYNO.Core.Package.Installation"
    params = dict(operation="install", type=0, blqinst=False, url=pkg["link"], name=pid,
                  checksum=pkg.get("md5", ""), filesize=str(pkg.get("size", "")))
    try:
        data = await dsm.call(api, "install", version=1, **params)
    except NasError as exc:
        # Manche DSM-Staende lesen die Angaben nur JSON-kodiert (so schickt sie die eigene Oberflaeche).
        if exc.code not in (101, 114, 120, 4500, 4501):
            raise
        log(f"{pid}: zweiter Versuch mit DSM-Kodierung ({exc})")
        data = await dsm.call(api, "install", version=1, **{k: _json_str(v) for k, v in params.items()})
    task_id = (data or {}).get("taskid") or (data or {}).get("task_id")
    if not task_id:
        raise NasError(f"{pid}: DSM hat den Download nicht gestartet (Antwort: {str(data)[:200]}).")
    started = asyncio.get_running_loop().time()
    st: dict = {}
    for _ in range(360):                          # bis 30 min
        st = await dsm.call(api, "status", version=1, task_id=task_id) or {}
        if str(st.get("status", "")).lower() in ("error", "failed", "fail", "broken") or st.get("success") is False:
            raise NasError(f"{pid}: Download fehlgeschlagen ("
                           + _brief(st, ("status", "error", "error_code", "progress", "remote_link")) + ").")
        if st.get("finished"):
            break
        await _wait(5)
    else:
        raise NasError(f"{pid}: Download nach 30 Minuten nicht fertig.")
    secs = asyncio.get_running_loop().time() - started
    log(f"{pid}: Download fertig nach {secs:.0f} s ({_brief(st, ('progress', 'size', 'tmp_folder'))})")
    chk: dict = {}
    if dsm.has("SYNO.Core.Package.Installation.Download"):
        res, err = await dsm.try_call("SYNO.Core.Package.Installation.Download", "check", version=1, taskid=task_id)
        if err:
            log(f"{pid}: Prüfung des Downloads: {err}")
        elif isinstance(res, dict):
            chk = res
            log(f"{pid}: Download geprüft ({_brief(chk, ('version', 'status', 'status_description', 'filename'))})")
    return str(task_id), st, chk


async def _pkg_discard_download(dsm: Synology, st: dict, chk: dict, task_id: str) -> None:
    path = chk.get("filename") or (f"{st['tmp_folder']}/{task_id}" if st.get("tmp_folder") else "")
    if path:
        await dsm.try_call("SYNO.Core.Package.Installation", "delete", version=1, path=path)


async def synology_update_package(dsm: Synology, pkg: dict, log) -> None:
    """Ein Paket aktualisieren: herunterladen, pruefen, upgraden, Version nachpruefen.

    Ablauf wie die DSM-Oberflaeche (Installation.install -> status -> Download.check ->
    Installation.check -> Installation.upgrade). Lehnt DSM das ``upgrade`` ab (z. B. 4501),
    wird es noch JSON-kodiert und zuletzt als ``install`` der geladenen Datei versucht -
    so wie eine manuelle Installation eines neueren .spk."""
    pid = pkg["id"]
    if not pkg.get("link"):
        raise NasError(f"{pid}: kein Download-Link im Paketzentrum – bitte im DSM-Paketzentrum aktualisieren "
                       "(kostenpflichtige oder Drittanbieter-Pakete lassen sich nicht aus der Ferne laden).")
    api = "SYNO.Core.Package.Installation"
    log(f"{pid}: Download {pkg.get('installed')} → {pkg.get('available')}")
    task_id, st, chk = await _pkg_download(dsm, pkg, log)
    # Ein alter, liegengebliebener Download-Auftrag (frueherer Versuch) meldet sofort
    # "fertig", die Datei ist aber eine andere Version oder schon weg -> verwerfen, neu laden.
    want = pkg.get("available") or ""
    stale = bool(chk.get("version") and want and version_key(str(chk["version"])) != version_key(want))
    if stale:
        log(f"{pid}: geladene Datei passt nicht (Version {chk.get('version') or '?'} statt {want}) – lade neu")
        await _pkg_discard_download(dsm, st, chk, task_id)
        task_id, st, chk = await _pkg_download(dsm, pkg, log)
    filename = chk.get("filename") or (f"{st['tmp_folder']}/{task_id}" if st.get("tmp_folder") else "")

    volume = ""
    pre, err = await dsm.try_call(api, "check", version=1, id=pid, install_type="", install_on_cold_storage=False,
                                  blCheckDep=False, replacepkgs=json.dumps({}))
    if err:
        log(f"{pid}: Vorprüfung: {err}")
    elif isinstance(pre, dict):
        volume = pre.get("volume_path") or ""

    log(f"{pid}: installiere …")
    # extra_values will DSM als JSON-Zeichenkette ("{}"), ein JSON-Objekt ({}) lehnt
    # install mit {"name": "extra_values", "reason": "type"} ab.
    common = dict(type=0, check_codesign=False, installrunpackage=True, extra_values=_EXTRA_VALUES)
    attempts: List[Tuple[str, str, dict]] = [("upgrade", "", dict(common, force=False, task_id=task_id))]
    if filename:
        attempts += [
            ("upgrade", "mit Dateipfad", dict(common, force=False, task_id=task_id, path=filename)),
            ("install", "Datei aus dem Download", dict(common, force=True, path=filename,
                                                       volume_path=volume or "/volume1")),
        ]
    res: Any = None
    errors: List[str] = []
    for method, label, params in attempts:
        try:
            res = await dsm.call(api, method, version=1, timeout=900, **params)
            break
        except NasError as exc:
            errors.append(str(exc))
            if exc.code in (105, 4503, 4504, 4505, 4506, 4508):    # Weitere Versuche aendern daran nichts.
                break
            log(f"{pid}: {method}{' (' + label + ')' if label else ''} abgelehnt: {exc}")
    if res is None:
        await _pkg_discard_download(dsm, st, chk, task_id)
        raise NasError("; ".join(dict.fromkeys(errors)))

    # Nachpruefen: DSM meldet Erfolg, ehe das Paket wieder laeuft - kurz warten.
    now = None
    for _ in range(36):                           # bis 3 min
        now = await _installed_version(dsm, pid)
        if now is None or not want or version_key(now) >= version_key(want):
            break
        await _wait(5)
    if now is not None and want and version_key(now) < version_key(want):
        raise NasError(f"{pid}: DSM meldet Erfolg, installiert ist aber weiterhin {now} (erwartet {want}).")
    msg = (res or {}).get("message") if isinstance(res, dict) else None
    log(f"{pid}: aktualisiert auf {now or want}" + (f" ({msg})" if msg else ""))


async def synology_start_dsm_update(dsm: Synology, log) -> None:
    """DSM-Update herunterladen und Installation anstossen (das NAS startet danach neu)."""
    if dsm.has("SYNO.Core.Upgrade.Server.Download"):
        prog, err = await dsm.try_call("SYNO.Core.Upgrade.Server.Download", "progress")
        if err or not (prog or {}).get("finished", (prog or {}).get("percent") == 100):
            started, err2 = await dsm.try_call("SYNO.Core.Upgrade.Server.Download", "start")
            log("Download gestartet" if not err2 else f"Download starten: {err2}")
            for _ in range(720):                  # bis 60 min
                await _wait(5)
                prog, err = await dsm.try_call("SYNO.Core.Upgrade.Server.Download", "progress")
                if err:
                    log(f"Fortschritt: {err}")
                    continue
                p = prog or {}
                if p.get("finished") or p.get("status") in ("finish", "finished", "downloaded") or p.get("percent") == 100:
                    break
                if p.get("status") in ("error", "failed"):
                    raise NasError(f"DSM-Download fehlgeschlagen: {p}")
            log("Download fertig")
    if dsm.has("SYNO.Core.Upgrade.PreCheck"):
        res, err = await dsm.try_call("SYNO.Core.Upgrade.PreCheck", "start")
        log(f"Vorprüfung: {err or 'ok'}")
    last_err = None
    for params in ({}, {"updatetype": "system"}, {"type": "system"}):
        res, err = await dsm.try_call("SYNO.Core.Upgrade", "start", **params)
        if not err:
            log("Installation gestartet – das NAS startet gleich neu")
            return
        last_err = err
        log(f"Installation starten ({params or 'ohne Angaben'}): {err}")
    raise NasError(f"DSM-Installation ließ sich nicht starten: {last_err}. In DSM unter Systemsteuerung → "
                   "Update & Wiederherstellung von Hand fertigstellen.")


# -----------------------------------------------------------------------------
# SNMP
# -----------------------------------------------------------------------------
def snmp_set_params(current: dict, community: str) -> dict:
    """Aus der aktuellen SNMP-Einstellung die zum Einschalten (v1/v2c) bauen."""
    out: Dict[str, Any] = {}
    for k, v in (current or {}).items():
        kl = k.lower()
        if "pass" in kl or "privacy" in kl and "key" in kl:
            continue
        if "community" in kl:
            out[k] = community
        elif "enable" in kl and isinstance(v, bool):
            out[k] = v if "v3" in kl else True          # v3 bleibt, wie es ist
        elif isinstance(v, (str, int, float, bool)):
            out[k] = v
    if not any("community" in k.lower() for k in out):
        out["rocommunity"] = community
    if not any("enable" in k.lower() for k in out):
        out.update({"enable_snmp": True, "enable_snmpv1v2": True})
    return out


async def synology_enable_snmp(dsm: Synology, community: str, log) -> dict:
    if not dsm.has("SYNO.Core.SNMP"):
        raise NasError("Diese DSM-Version bietet SNMP nicht über die Web-API an.")
    current = await dsm.call("SYNO.Core.SNMP", "get")
    log(f"SNMP vorher: {_snmp_enabled(current)}")
    params = snmp_set_params(current if isinstance(current, dict) else {}, community)
    await dsm.call("SYNO.Core.SNMP", "set", **params)
    after = await dsm.call("SYNO.Core.SNMP", "get")
    log(f"SNMP nachher: {_snmp_enabled(after)}")
    return after if isinstance(after, dict) else {}


# =============================================================================
# TrueNAS (REST v2.0, API-Schluessel)
# =============================================================================
class TrueNas:
    def __init__(self, base: str, api_key: str, verify: bool = False, via_agent: Optional[int] = None) -> None:
        self.base = base.rstrip("/") + "/api/v2.0"
        self.c = httpx.AsyncClient(verify=verify, timeout=30.0, transport=relay.transport(via_agent, verify),
                                   headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"})

    async def req(self, method: str, path: str, **kw) -> Any:
        try:
            r = await self.c.request(method, self.base + path, **kw)
        except httpx.HTTPError as exc:
            raise _net_error(self.base, exc) from exc
        if r.status_code == 401:
            raise NasError("TrueNAS: API-Schlüssel abgelehnt.")
        if r.status_code >= 400:
            raise NasError(f"TrueNAS {path}: HTTP {r.status_code} {r.text[:200]}")
        return r.json() if r.content else None

    async def close(self) -> None:
        await self.c.aclose()


async def truenas_state(t: TrueNas) -> dict:
    st: Dict[str, Any] = {"vendor": "truenas", "errors": {}, "read_at": _iso(datetime.utcnow())}
    try:
        info = await t.req("GET", "/system/info")
        st["system"] = {"model": info.get("system_product") or info.get("model", ""), "serial": info.get("system_serial", ""),
                        "firmware": info.get("version", ""), "uptime": info.get("uptime", ""),
                        "ram_mb": (_num(info.get("physmem")) or 0) / 1048576 or None, "cpu": info.get("model", ""),
                        "cpu_cores": info.get("cores")}
    except NasError as exc:
        st["errors"]["system"] = str(exc)
        st["system"] = {}
    try:
        st["pools"] = [{"id": p.get("id"), "name": p.get("name"), "status": p.get("status", ""),
                        "healthy": p.get("healthy"), "total": _num(p.get("size")), "used": _num(p.get("allocated"))}
                       for p in await t.req("GET", "/pool")]
        st["volumes"] = [{"id": p["id"], "name": p["name"], "status": "normal" if p.get("healthy") else p.get("status"),
                          "total": p["total"], "used": p["used"],
                          "percent": round(p["used"] / p["total"] * 100, 1) if p["total"] and p["used"] is not None else None}
                         for p in st["pools"]]
    except NasError as exc:
        st["errors"]["storage"] = str(exc)
    try:
        st["alerts"] = [{"level": a.get("level"), "text": a.get("formatted") or a.get("text")}
                        for a in await t.req("GET", "/alert/list") if not a.get("dismissed")]
    except NasError as exc:
        st["errors"]["alerts"] = str(exc)
    return st


# =============================================================================
# Ablauf mit Datenbank
# =============================================================================
def public(nas: NasDevice, detail: bool = False) -> dict:
    st = nas.state or {}
    out = {"id": nas.id, "name": nas.name, "vendor": nas.vendor, "vendor_label": VENDOR_LABELS.get(nas.vendor, nas.vendor),
           "host": nas.host, "port": nas.port, "scheme": nas.scheme, "verify_tls": nas.verify_tls,
           "enabled": nas.enabled, "site": nas.site, "status": nas.status, "model": nas.model,
           "serial": nas.serial, "firmware": nas.firmware, "secret_id": nas.secret_id,
           "snmp_device_id": nas.snmp_device_id, "poll_interval_sec": nas.poll_interval_sec,
           "last_poll_at": _iso(nas.last_poll_at), "last_ok_at": _iso(nas.last_ok_at), "last_error": nas.last_error,
           "problems": st.get("problems", []), "automation": nasplan.effective(nas.automation),
           "updates_summary": _upd_summary(nas.updates or {}, update_plan(nas)),
           "url": base_url(nas.scheme, nas.host, nas.port),
           "via_agent_id": nas.via_agent_id, "relay": relay.status(nas.via_agent_id) if nas.via_agent_id else None}
    if detail:
        out.update({"state": {k: v for k, v in st.items() if not k.startswith("_upd_")}, "checks": nas.checks or [],
                    "updates": nas.updates or {}, "update_plan": update_plan(nas),
                    "update_results": {"verified": st.get("_upd_verified") or {}, "failed": st.get("_upd_failed") or {}},
                    "tiers": [{"key": k, "label": nasplan.TIER_LABEL[k], "hint": nasplan.TIER_HINT[k]}
                              for k in nasplan.TIERS]})
    else:
        vols = st.get("volumes") or []
        out["volumes"] = [{"name": v.get("name"), "percent": v.get("percent"), "status": v.get("status")} for v in vols]
        out["load"] = st.get("load") or {}
        out["temperature"] = (st.get("system") or {}).get("temperature")
    return out


def update_plan(nas: NasDevice) -> List[dict]:
    """Anstehende Updates mit Stufe und Freigabebedarf (app/nasplan.py)."""
    return nasplan.plan(nas.updates, nasplan.effective(nas.automation), nas.state, nas.firmware or "", nas.vendor)


def _upd_summary(u: dict, plan: Optional[List[dict]] = None) -> dict:
    dsm = u.get("dsm") or {}
    plan = plan or []
    return {"dsm": dsm.get("version") if dsm.get("available") else None,
            "packages": len(u.get("packages") or []), "containers": len(u.get("containers") or []),
            "needs_approval": sum(1 for i in plan if i["needs_approval"] and not i["approved"]),
            "automatic": sum(1 for i in plan if i["auto"]),
            "checked_at": u.get("checked_at")}


def _keep_registry_result(new: dict, old: Optional[dict]) -> None:
    """Zwischen zwei Update-Pruefungen das Ergebnis der Registry-Abfrage behalten (gleiches Image)."""
    prev = {(i.get("name"), i.get("digest")): i for i in (old or {}).get("items") or []
            if i.get("update_source") == "registry"}
    for it in new.get("items") or []:
        p = prev.get((it.get("name"), it.get("digest")))
        if it.get("update") is None and p:
            it.update(update=p.get("update"), update_source="registry", remote_digest=p.get("remote_digest", ""))


async def _job(db: AsyncSession, nas: NasDevice, kind: str, actor: str, trigger: str = "manual",
               target: Optional[dict] = None) -> NasJob:
    job = NasJob(nas_id=nas.id, kind=kind, trigger=trigger, status="running", target=target or {},
                 log=[], created_by=actor)
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


def _logger(job: NasJob):
    def log(text: str) -> None:
        entries = list(job.log or [])
        entries.append({"at": _iso(datetime.utcnow()), "text": str(text)[:2000]})
        job.log = entries[-300:]
        live.note("nas", job.id, job.log)
        logger.info("NAS-Vorgang %s: %s", job.id, text)
    return log


async def refresh(db: AsyncSession, nas: NasDevice, with_updates: bool = False) -> dict:
    """Zustand lesen und speichern. Meldet neue Probleme."""
    old_status = nas.status
    nas.last_poll_at = datetime.utcnow()
    try:
        if nas.vendor == "synology":
            dsm = await synology_session(db, nas)
            try:
                st = await synology_state(dsm)
                if with_updates or _updates_due(nas):
                    nas.updates = await synology_updates(dsm, st.get("packages"))
                    if st.get("containers"):
                        await nascontainers.registry_check(st["containers"])
                elif st.get("containers"):
                    _keep_registry_result(st["containers"], (nas.state or {}).get("containers"))
            finally:
                await dsm.__aexit__(None, None, None)
        elif nas.vendor == "truenas":
            cred = await vault.get(db, nas.secret_id)
            t = TrueNas(base_url(nas.scheme, nas.host, nas.port), cred.get("password", ""), bool(nas.verify_tls),
                        via_agent=nas.via_agent_id)
            try:
                st = await truenas_state(t)
                st["containers"] = await nascontainers.truenas_read(t)
                if with_updates or _updates_due(nas):
                    try:
                        avail = await t.req("POST", "/update/check_available", json={})
                        nas.updates = {"dsm": {"available": (avail or {}).get("status") == "AVAILABLE",
                                               "version": (avail or {}).get("version", "")},
                                       "packages": [], "checked_at": _iso(datetime.utcnow())}
                    except NasError as exc:
                        nas.updates = {"errors": {"dsm": str(exc)}, "checked_at": _iso(datetime.utcnow())}
            finally:
                await t.close()
        else:
            p = await probe(nas.host, nas.port, nas.scheme, via_agent=nas.via_agent_id)
            st = {"vendor": nas.vendor, "reachable": True, "probe": p, "errors": {}, "read_at": _iso(datetime.utcnow())}
        if nas.scheme == "https":
            st["certificate"] = await certificate(nas.host, nas.port or 443, nas.via_agent_id)
        level, problems = evaluate(st)
        cprob = nascontainers.problems(st.get("containers"))
        if cprob:
            problems += cprob
            level = "warning" if level == "ok" else level
        cert = st.get("certificate") or {}
        if cert and cert.get("days_left") is not None and cert["days_left"] < 14 and not cert.get("self_signed"):
            problems.append({"level": "warning", "what": "cert", "text": f"Zertifikat läuft in {cert['days_left']} Tagen ab"})
            level = "warning" if level == "ok" else level
        st["problems"] = problems
        # Was RIMPERIO selbst am NAS fuehrt (Ergebnisse, Freigaben, gemeldeter
        # Stand), ueberlebt das Neulesen - sonst kaeme dieselbe Meldung bei
        # jeder Abfrage neu.
        st.update({k: v for k, v in (nas.state or {}).items() if k.startswith("_")})
        nas.state = st
        if st.get("containers", {}).get("supported"):
            nas.updates = {**(nas.updates or {}), "containers": nascontainers.pending(st["containers"])}
        sysd = st.get("system") or {}
        nas.model = (sysd.get("model") or nas.model or "")[:128]
        nas.serial = (sysd.get("serial") or nas.serial or "")[:128]
        nas.firmware = (sysd.get("firmware") or nas.firmware or "")[:128]
        nas.status, nas.last_ok_at, nas.last_error = level, datetime.utcnow(), None
    except (NasError, vault.VaultError) as exc:
        nas.status, nas.last_error = "down", str(exc)
        problems = [{"level": "critical", "what": "down", "text": str(exc)}]
        st = dict(nas.state or {})
        st["problems"] = problems
        nas.state = st
    await db.commit()
    await _notify_change(nas, old_status)
    return public(nas, detail=True)


def _updates_due(nas: NasDevice) -> bool:
    at = (nas.updates or {}).get("checked_at")
    if not at:
        return True
    try:
        when = datetime.fromisoformat(at.rstrip("Z"))
    except ValueError:
        return True
    return datetime.utcnow() - when > timedelta(hours=UPDATE_CHECK_HOURS)


async def _notify_change(nas: NasDevice, old: str) -> None:
    from . import alerts
    rank = {"ok": 0, "unknown": 0, "warning": 1, "critical": 2, "down": 3}
    new = nas.status
    if rank.get(new, 0) > rank.get(old, 0):
        text = "\n".join(p["text"] for p in (nas.state or {}).get("problems", [])[:8])
        await alerts.dispatch("nas_problem", f"RIMPERIO: NAS „{nas.name}“ – {'nicht erreichbar' if new == 'down' else 'Problem'}",
                              text, level="critical" if new in ("critical", "down") else "warning",
                              key=f"nas:{nas.id}", detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})
    elif rank.get(new, 0) == 0 and rank.get(old, 0) > 0:
        alerts.forget(f"nas:{nas.id}")
        await alerts.dispatch("recovered", f"RIMPERIO: NAS „{nas.name}“ wieder in Ordnung", "", level="info",
                              key=f"nas-ok:{nas.id}", detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})


# -----------------------------------------------------------------------------
# Einrichten: anmelden, pruefen, SNMP
# -----------------------------------------------------------------------------
def _check(key: str, label: str, status: str, detail: str = "") -> dict:
    return {"key": key, "label": label, "status": status, "detail": detail}


async def onboarding_checks(dsm: Synology, st: dict, upd: dict, probe_info: dict, cert: Optional[dict],
                            secret_backend: str, used_otp: bool) -> List[dict]:
    checks = [_check("reach", "Erreichbar", "ok", f"{dsm.base} – {probe_info.get('label', 'DSM')}")]
    if probe_info.get("scheme") != "https":
        checks.append(_check("tls", "Verschlüsselung", "warn",
                             "Nur HTTP (Port 5000). In DSM HTTPS einschalten und Port 5001 nehmen."))
    elif cert:
        if cert.get("self_signed"):
            checks.append(_check("tls", "Zertifikat", "info", f"selbst signiert, gültig bis {cert.get('not_after')}"))
        elif (cert.get("days_left") or 0) < 14:
            checks.append(_check("tls", "Zertifikat", "warn", f"läuft in {cert.get('days_left')} Tagen ab"))
        else:
            checks.append(_check("tls", "Zertifikat", "ok", f"{cert.get('issuer')}, noch {cert.get('days_left')} Tage"))
    checks.append(_check("login", "Anmeldung", "ok", f"als {dsm.account}"))
    checks.append(_check("2fa", "Zwei-Faktor", "ok" if used_otp else "warn",
                         "TOTP aktiv, RIMPERIO ist als vertrauenswürdiges Gerät angemeldet" if used_otp else
                         "Für dieses Konto ist kein Zwei-Faktor aktiv – in DSM unter Persönlich → Sicherheit einschalten "
                         "und neu verbinden."))
    if dsm.account.lower() == "admin":
        checks.append(_check("account", "Konto", "warn", "Standardkonto „admin“ – besser ein eigenes Administratorkonto."))
    errs = st.get("errors") or {}
    admin_ok = "upgrade_setting" not in errs and "snmp" not in errs
    checks.append(_check("admin", "Administratorrechte", "ok" if admin_ok else "fail",
                         "Updates und SNMP einstellbar" if admin_ok else
                         "Das Konto darf Einstellungen nicht lesen – es muss zur Gruppe administrators gehören."))
    sysd = st.get("system") or {}
    fw = str(sysd.get("firmware") or "?")
    checks.append(_check("dsm", "System", "ok", f"{sysd.get('model', '?')} · {fw if fw.startswith('DSM') else 'DSM ' + fw}"))
    level, problems = evaluate(st)
    checks.append(_check("storage", "Speicher", {"ok": "ok", "warning": "warn", "critical": "fail"}[level],
                         "; ".join(p["text"] for p in problems[:5]) or
                         f"{len(st.get('pools') or [])} Pool(s), {len(st.get('volumes') or [])} Volume(s), "
                         f"{len(st.get('disks') or [])} Platte(n) – alles normal"))
    dsm_u = upd.get("dsm") or {}
    if (upd.get("errors") or {}).get("dsm"):
        checks.append(_check("dsm_update", "DSM-Update", "warn", upd["errors"]["dsm"]))
    else:
        checks.append(_check("dsm_update", "DSM-Update", "info" if dsm_u.get("available") else "ok",
                             f"verfügbar: {dsm_u.get('version')}" if dsm_u.get("available") else "aktuell"))
    n = len(upd.get("packages") or [])
    checks.append(_check("pkg_update", "Paket-Updates", "info" if n else "ok",
                         f"{n} verfügbar: " + ", ".join(p["name"] for p in upd["packages"][:6]) if n else "alle Pakete aktuell"))
    cont = st.get("containers") or {}
    if cont.get("supported"):
        n_ct, n_up = len(cont.get("items") or []), len(nascontainers.pending(cont))
        checks.append(_check("containers", "Container", "info" if n_up else "ok",
                             f"{cont.get('engine', 'Container Manager')}: {n_ct} Container"
                             + (f", {n_up} mit neuem Image" if n_up else "")))
    tasks = st.get("backup_tasks") or []
    checks.append(_check("hyperbackup", "Hyper Backup", "ok" if tasks else "info",
                         f"{len(tasks)} Aufgabe(n)" if tasks else "keine Sicherungsaufgabe auf dem NAS – unter Backup einrichtbar"))
    checks.append(_check("secret", "Zugangsdaten", "ok" if secret_backend == "vaultwarden" else "info",
                         "in Vaultwarden" if secret_backend == "vaultwarden" else
                         "lokal verschlüsselt – mit Vaultwarden (Integrationen) zentral ablegen"))
    return checks


async def ensure_snmp_device(db: AsyncSession, nas: NasDevice, community: str,
                             poller: str = "server") -> SnmpDevice:
    """SNMP-Zugang und -Geraet fuer das NAS anlegen bzw. auffrischen. ``poller``:
    "server" oder die agent_uid des Agents am Standort, der SNMP abfragt."""
    dev = await db.get(SnmpDevice, nas.snmp_device_id) if nas.snmp_device_id else None
    cred = await db.get(SnmpCredential, dev.credential_id) if dev and dev.credential_id else None
    if cred is None:
        cred = SnmpCredential(name=f"NAS {nas.name}", version="2c", community=community, port=161)
        db.add(cred)
        await db.flush()
    else:
        cred.version, cred.community = "2c", community
    if dev is None:
        # 127.0.0.1 (Agent auf dem NAS) gibt es an jedem Standort - dort zaehlt der Abfragende mit.
        dev = (await db.execute(select(SnmpDevice).where(SnmpDevice.host == nas.host,
                                                         SnmpDevice.poller == poller))).scalars().first()
    templates = ["system", "interfaces", "host", "synology", "ucd"] if nas.vendor == "synology" else ["system", "interfaces", "host"]
    if dev is None:
        dev = SnmpDevice(name=nas.name, host=nas.host, credential_id=cred.id, poller=poller, site=nas.site,
                         templates=templates, custom=[], overrides={}, interval_sec=300, enabled=True,
                         status="unknown", state={}, system={}, discovered_device_id=nas.discovered_device_id)
        db.add(dev)
    else:
        dev.credential_id = cred.id
        dev.templates = sorted(set((dev.templates or []) + templates))
        dev.enabled = True
        dev.poller = poller
    await db.flush()
    nas.snmp_device_id = dev.id
    await db.commit()
    return dev


async def snmp_reachable(host: str, community: str, tries: int = 4) -> Optional[dict]:
    from . import snmp
    for i in range(tries):
        info = await snmp.system_info(host, community, timeout=2.0)
        if info:
            return info
        await asyncio.sleep(2 + i * 2)
    return None


async def enable_snmp(db: AsyncSession, nas: NasDevice, actor: str, dsm: Optional[Synology] = None) -> dict:
    """SNMP v2c einschalten, pruefen, als SNMP-Geraet anlegen. Gibt ein Pruef-Ergebnis zurueck."""
    job = await _job(db, nas, "snmp_enable", actor)
    log = _logger(job)
    own = dsm is None
    community = "rimp" + secrets.token_hex(8)
    try:
        if nas.vendor != "synology":
            raise NasError("SNMP automatisch einschalten geht bisher nur bei Synology.")
        if own:
            dsm = await synology_session(db, nas)
        via = await db.get(Agent, nas.via_agent_id) if nas.via_agent_id else None
        existing = await db.get(SnmpDevice, nas.snmp_device_id) if nas.snmp_device_id else None
        if existing and existing.credential_id:
            cred = await db.get(SnmpCredential, existing.credential_id)
            if cred and cred.community and (via is not None or await snmp_reachable(nas.host, cred.community, tries=1)):
                community = cred.community
                log("Hinterlegte SNMP-Community wird weiter benutzt.")
        await synology_enable_snmp(dsm, community, log)
        if via is not None and via.agent_uid:
            # Vom Server aus ist das NAS nicht erreichbar - SNMP fragt der Agent am Standort ab.
            await ensure_snmp_device(db, nas, community, poller=via.agent_uid)
            log(f"SNMP fragt der Agent {via.hostname} am Standort ab.")
            result = _check("snmp", "SNMP v2c", "ok",
                            f"eingeschaltet – der Agent {via.hostname} am Standort fragt es ab "
                            "(unter SNMP-Geräte angelegt; erste Werte nach dem nächsten Check-in).")
        else:
            info = await snmp_reachable(nas.host, community)
            await ensure_snmp_device(db, nas, community)
            if info:
                log(f"SNMP antwortet: {info.get('sys_descr', '')[:120]}")
                result = _check("snmp", "SNMP v2c", "ok", "eingeschaltet und von RIMPERIO aus erreichbar – unter SNMP-Geräte angelegt")
            else:
                log("SNMP antwortet nicht – Firewall des NAS?")
                result = _check("snmp", "SNMP v2c", "warn",
                                "in DSM eingeschaltet, antwortet aber nicht. Firewall des NAS prüfen: UDP 161 für den "
                                "RIMPERIO-Server freigeben (Systemsteuerung → Sicherheit → Firewall).")
        job.status = "done"
    except (NasError, vault.VaultError) as exc:
        log(f"Fehler: {exc}")
        job.status, job.error = "error", str(exc)
        result = _check("snmp", "SNMP v2c", "fail",
                        f"{exc} – von Hand: Systemsteuerung → Terminal & SNMP → SNMP → SNMPv1, SNMPv2c einschalten.")
    finally:
        job.finished_at = datetime.utcnow()
        await db.commit()
        if own and dsm is not None:
            await dsm.__aexit__(None, None, None)
    checks = [c for c in (nas.checks or []) if c.get("key") != "snmp"] + [result]
    nas.checks = checks
    await db.commit()
    return result


async def connect(db: AsyncSession, *, actor: str, host: str, username: str, password: str,
                  otp: str = "", totp_secret: str = "", name: str = "", port: Optional[int] = None,
                  scheme: Optional[str] = None, verify_tls: bool = False, enable_snmp_now: bool = True,
                  site: str = "Standard", nas_id: Optional[int] = None, vendor: Optional[str] = None,
                  via_agent_id: Optional[int] = None) -> dict:
    """Erstes Einrichten (oder neu anmelden). Wirft NasNeedsOtp, wenn ein Code fehlt.
    ``via_agent_id``: das NAS steht an einem anderen Standort, alles laeuft ueber diesen Agent."""
    via = None
    if via_agent_id:
        via = (await db.execute(select(Agent).where(Agent.id == via_agent_id))).scalars().first()
        if via is None:
            raise NasError("Unbekannter Agent für die Weiterleitung.")
    info = await probe(host, port, scheme, via_agent=via_agent_id)
    if info is None:
        if vendor == "generic":
            info = {"vendor": "generic", "label": "Weboberfläche", "host": host, "port": port or 443,
                    "scheme": scheme or "https", "url": base_url(scheme or "https", host, port or 443)}
        else:
            raise NasError(f"Unter {host} antwortet kein bekanntes NAS (Synology: Port 5000/5001)"
                           + (f" – gefragt vom Agent {via.hostname}." if via else "."))
    vendor = info["vendor"] if info["vendor"] in ("synology", "truenas") else "generic"
    existing = await db.get(NasDevice, nas_id) if nas_id else None
    if existing is None:
        # Gleiche Adresse und gleicher Weg = dasselbe NAS (127.0.0.1 gibt es an jedem Standort).
        q = select(NasDevice).where(NasDevice.host == host)
        q = q.where(NasDevice.via_agent_id == via_agent_id) if via_agent_id else q.where(NasDevice.via_agent_id.is_(None))
        existing = (await db.execute(q)).scalars().first()
    cert = await certificate(host, info["port"], via_agent_id) if info["scheme"] == "https" else None

    st: dict = {}
    upd: dict = {}
    checks: List[dict] = []
    dsm: Optional[Synology] = None
    try:
        if vendor == "synology":
            dsm = Synology(info["url"], verify=verify_tls, via_agent=via_agent_id)
            await dsm.__aenter__()
            code = otp or (vault.totp_now(totp_secret) if totp_secret else "")
            await dsm.login(username, password, otp=code)
            st = await synology_state(dsm)
            upd = await synology_updates(dsm, st.get("packages"))
        elif vendor == "truenas":
            t = TrueNas(info["url"], password, verify_tls, via_agent=via_agent_id)
            try:
                st = await truenas_state(t)
                if st.get("errors", {}).get("system"):
                    raise NasError(st["errors"]["system"])
            finally:
                await t.close()
        fields = {"device_token": dsm.device_token} if dsm and dsm.device_token else {}
        secret = await vault.put(db, secret_id=existing.secret_id if existing else None, kind="nas",
                                 name=f"NAS {name or (st.get('system') or {}).get('model') or host}",
                                 username=username, password=password, totp=totp_secret or None,
                                 uri=info["url"], fields=fields)
        nas = existing or NasDevice(host=host)
        nas.name = name.strip() or (existing.name if existing else "") or (st.get("system") or {}).get("model") or host
        nas.vendor, nas.port, nas.scheme = vendor, info["port"], info["scheme"]
        nas.verify_tls, nas.secret_id, nas.site, nas.enabled = verify_tls, secret.id, site or "Standard", True
        nas.via_agent_id = via_agent_id
        nas.automation = nasplan.effective(nas.automation)
        disc = None if via_agent_id else (await db.execute(
            select(DiscoveredDevice).where(DiscoveredDevice.ip_address == host))).scalars().first()
        if disc:
            nas.discovered_device_id = disc.id
        if existing is None:
            db.add(nas)
        st["problems"] = evaluate(st)[1] if st else []
        if cert:
            st["certificate"] = cert
        nas.state, nas.updates = st, upd
        sysd = st.get("system") or {}
        nas.model, nas.serial, nas.firmware = sysd.get("model", "")[:128], sysd.get("serial", "")[:128], sysd.get("firmware", "")[:128]
        nas.status = evaluate(st)[0] if st else "unknown"
        nas.last_ok_at = nas.last_poll_at = datetime.utcnow()
        nas.last_error = None
        await db.commit()
        await db.refresh(nas)
        if dsm:
            checks = await onboarding_checks(dsm, st, upd, info, cert, secret.backend,
                                             used_otp=bool(code or dsm.device_token))
        if via is not None:
            checks.insert(1, _check("relay", "Weg", "ok",
                                    f"über den Agent {via.hostname} am Standort {via.site or 'Standard'} – nur "
                                    "ausgehendes HTTPS, kein offener Port"))
        else:
            checks = [_check("reach", "Erreichbar", "ok", info["url"]),
                      _check("login", "Anmeldung", "ok" if vendor == "truenas" else "info",
                             "API-Schlüssel gültig" if vendor == "truenas" else "nur Erreichbarkeit")]
        nas.checks = checks
        await db.commit()
        if dsm and enable_snmp_now:
            if st.get("snmp_enabled") is True and nas.snmp_device_id:
                pass
            else:
                await enable_snmp(db, nas, actor, dsm=dsm)
        journal.fire(category="rmm", event="nas.connected", actor=actor,
                     message=f"NAS „{nas.name}“ ({info['label']}, {host}) verbunden"
                             + (f" – über den Agent {via.hostname}." if via else "."))
        await db.refresh(nas)
        return public(nas, detail=True)
    finally:
        if dsm:
            await dsm.__aexit__(None, None, None)


# -----------------------------------------------------------------------------
# Updates ausfuehren
# -----------------------------------------------------------------------------
_running: Dict[int, asyncio.Task] = {}


def busy(nas_id: int) -> bool:
    t = _running.get(nas_id)
    return bool(t and not t.done())


async def run_update(nas_id: int, what: str, packages: Optional[List[str]], actor: str,
                     trigger: str = "manual") -> int:
    """Startet ein Update im Hintergrund. Gibt die Vorgangs-ID zurueck."""
    from .database import async_session
    if busy(nas_id):
        raise NasError("Am NAS läuft schon ein Vorgang.")
    async with async_session() as db:
        nas = await db.get(NasDevice, nas_id)
        if nas is None:
            raise NasError("Unbekanntes NAS.")
        if what == "containers":
            job = await _job(db, nas, "container_update", actor, trigger, {"containers": packages or []})
        else:
            job = await _job(db, nas, "dsm_update" if what == "dsm" else "package_update", actor, trigger,
                             {"packages": packages or []} if what != "dsm" else
                             {"version": ((nas.updates or {}).get("dsm") or {}).get("version", "")})
        job_id = job.id
    if what == "containers":
        task = asyncio.create_task(_execute_containers(nas_id, job_id, {"op": "update", "names": packages or []}))
    else:
        task = asyncio.create_task(_execute(nas_id, job_id, what, packages))
    _running[nas_id] = task
    return job_id


async def synology_snapshot(dsm: Synology) -> dict:
    """Was laeuft gerade (Pakete, Container, Volumes)? Fuer den Dienste-Check."""
    pk, _ = await dsm.try_call("SYNO.Core.Package", "list", additional=["status"]) \
        if dsm.has("SYNO.Core.Package") else (None, None)
    packages = [{"id": p.get("id"), "name": p.get("name") or p.get("id"),
                 "status": (p.get("additional") or {}).get("status") or ""}
                for p in ((pk or {}).get("packages") or []) if isinstance(p, dict)]
    storage, _ = await dsm.try_call("SYNO.Storage.CGI.Storage", "load_info", version=1) \
        if dsm.has("SYNO.Storage.CGI.Storage") else (None, None)
    volumes = [{"id": v.get("id"), "status": v.get("status", "")}
               for v in ((storage or {}).get("volumes") or []) if isinstance(v, dict)]
    try:
        cont = await nascontainers.synology_read(dsm)
    except Exception:                                               # defensiv - ohne Container Manager
        cont = None
    if pk is None and storage is None:
        raise NasError("Pakete und Speicher nicht lesbar.")
    return nasplan.snapshot_from(packages, cont, volumes)


async def truenas_snapshot(t: TrueNas) -> dict:
    """TrueNAS: laufende Dienste, Pools und Apps."""
    services: Dict[str, str] = {}
    for svc in await t.req("GET", "/service") or []:
        if isinstance(svc, dict) and svc.get("service"):
            services[str(svc["service"])] = str(svc.get("state") or "")
    volumes = [{"id": p.get("name") or p.get("id"), "status": "normal" if p.get("healthy") else (p.get("status") or "")}
               for p in await t.req("GET", "/pool") or [] if isinstance(p, dict)]
    try:
        apps = await nascontainers.truenas_read(t)
    except Exception:                                               # defensiv
        apps = None
    return nasplan.snapshot_from([], apps, volumes, services)


async def _service_check(read, before: Optional[dict], log, minutes: float, focus: Optional[List[str]] = None,
                         updated_containers: Optional[List[str]] = None) -> List[str]:
    """Dienste-Check: so lange nachsehen, bis wieder alles laeuft, was vorher lief
    (hoechstens ``minutes``). Leere Liste = bestanden."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.5, minutes) * 60
    problems: List[str] = []
    while True:
        try:
            after = await read()
            problems = nasplan.compare(before, after, focus, updated_containers)
        except (NasError, vault.VaultError) as exc:
            problems = [f"Zustand nicht lesbar: {exc}"]
        if not problems or loop.time() >= deadline:
            return problems
        await _wait(15)


async def _synology_read_fresh(db: AsyncSession, nas: NasDevice) -> dict:
    dsm = await synology_session(db, nas)
    try:
        return await synology_snapshot(dsm)
    finally:
        await dsm.__aexit__(None, None, None)


def _check_log(log, label: str, problems: List[str]) -> None:
    if problems:
        log(f"{label}: Dienste-Check NICHT bestanden – " + "; ".join(problems[:6]))
    else:
        log(f"{label}: Dienste-Check bestanden – alles läuft wieder, Update bestätigt.")


async def _execute(nas_id: int, job_id: int, what: str, packages: Optional[List[str]]) -> None:
    from . import alerts
    from .database import async_session
    async with async_session() as db:
        nas = await db.get(NasDevice, nas_id)
        job = await db.get(NasJob, job_id)
        log = _logger(job)
        auto = nasplan.effective(nas.automation)
        check = bool(auto.get("service_check", True))
        minutes = float(auto.get("check_minutes") or 5)
        results: List[dict] = []                    # je Update: Schluessel, Version, ok, Probleme

        def result(key: str, name: str, cur: str, new: str, good: bool, problems: List[str]) -> None:
            results.append({"key": key, "name": name, "from": cur, "to": new, "ok": good,
                            "checked": check, "problems": problems[:10]})

        try:
            if nas.vendor == "truenas":
                cred = await vault.get(db, nas.secret_id)
                t = TrueNas(base_url(nas.scheme, nas.host, nas.port), cred.get("password", ""), bool(nas.verify_tls),
                            via_agent=nas.via_agent_id)
                new = ((nas.updates or {}).get("dsm") or {}).get("version", "")
                try:
                    before = None
                    if check:
                        try:
                            before = await truenas_snapshot(t)
                        except NasError as exc:
                            log(f"Stand vor dem Update nicht lesbar ({exc}) – Dienste-Check nur eingeschränkt.")
                    log("TrueNAS-Update starten (mit Neustart)")
                    await t.req("POST", "/update/update", json={"reboot": True})
                finally:
                    await t.close()
                await _await_back(db, nas, log, old_version=nas.firmware)
                problems: List[str] = []
                if check:
                    log("Dienste-Check nach dem Neustart …")

                    async def read_truenas() -> dict:
                        c = await vault.get(db, nas.secret_id)
                        t2 = TrueNas(base_url(nas.scheme, nas.host, nas.port), c.get("password", ""),
                                     bool(nas.verify_tls), via_agent=nas.via_agent_id)
                        try:
                            return await truenas_snapshot(t2)
                        finally:
                            await t2.close()
                    problems = await _service_check(read_truenas, before, log, minutes * 3)
                    _check_log(log, "Firmware", problems)
                result(nasplan.key_of("dsm", "firmware"), "Firmware", nas.firmware or "", new, not problems, problems)
                if problems:
                    raise NasError("Update eingespielt, aber der Dienste-Check ist nicht bestanden: "
                                   + "; ".join(problems[:4]))
            elif nas.vendor != "synology":
                raise NasError("Updates gehen nur bei Synology und TrueNAS.")
            else:
                if auto.get("backup_config_first", True):
                    await _config_backup_before(db, nas, log)
                dsm = await synology_session(db, nas)
                before: Optional[dict] = None
                dsm_started = False
                info: dict = {}
                try:
                    upd = await synology_updates(dsm)
                    nas.updates = upd
                    await db.commit()
                    if check:
                        try:
                            before = await synology_snapshot(dsm)
                            log(f"Stand vor dem Update: {sum(1 for v in before['packages'].values() if v in nasplan.RUNNING)} "
                                f"Pakete und {sum(1 for v in before['containers'].values() if v in nasplan.RUNNING)} "
                                "Container laufen.")
                        except NasError as exc:
                            log(f"Stand vor dem Update nicht lesbar ({exc}) – Dienste-Check nur eingeschränkt.")
                    if what == "dsm":
                        info = upd.get("dsm") or {}
                        if not info.get("available"):
                            log("Kein DSM-Update verfügbar.")
                        else:
                            log(f"DSM {nas.firmware} → {info.get('version')}")
                            await synology_start_dsm_update(dsm, log)
                            dsm_started = True
                    else:
                        todo = [p for p in upd.get("packages") or [] if not packages or p["id"] in packages]
                        if not todo:
                            log("Keine Paket-Updates (mehr) verfügbar.")
                        failed = []
                        for p in todo:
                            key = nasplan.key_of("packages", p["id"])
                            try:
                                await synology_update_package(dsm, p, log)
                            except NasError as exc:
                                failed.append(p["id"])
                                log(f"{p['id']}: FEHLER {exc}")
                                result(key, p.get("name") or p["id"], p.get("installed", ""), p.get("available", ""),
                                       False, [str(exc)])
                                continue
                            problems = []
                            if check:
                                log(f"{p['id']}: Dienste-Check …")
                                problems = await _service_check(lambda: synology_snapshot(dsm), before, log, minutes,
                                                                focus=[p["id"]])
                                _check_log(log, p["id"], problems)
                                # Der naechste Check misst am Stand danach - ein Fehler
                                # dieses Pakets wird dem naechsten nicht angelastet.
                                try:
                                    before = await synology_snapshot(dsm)
                                except NasError:
                                    pass
                            if problems:
                                failed.append(p["id"])
                            result(key, p.get("name") or p["id"], p.get("installed", ""), p.get("available", ""),
                                   not problems, problems)
                        if failed:
                            raise NasError(f"Nicht aktualisiert oder Dienste-Check nicht bestanden: {', '.join(failed)}")
                finally:
                    await dsm.__aexit__(None, None, None)
                if what == "dsm" and dsm_started:
                    await _await_back(db, nas, log, old_version=nas.firmware)
                    problems = []
                    if check:
                        log("Dienste-Check nach dem Neustart …")
                        problems = await _service_check(lambda: _synology_read_fresh(db, nas), before, log, minutes * 3)
                        _check_log(log, "DSM", problems)
                    result(nasplan.key_of("dsm", "firmware"), "DSM", nas.firmware or "", info.get("version", ""),
                           not problems, problems)
                    if problems:
                        raise NasError("DSM-Update eingespielt, aber der Dienste-Check ist nicht bestanden: "
                                       + "; ".join(problems[:4]))
            job.status = "done"
        except (NasError, vault.VaultError) as exc:
            log(f"Abgebrochen: {exc}")
            job.status, job.error = "error", str(exc)
            if what == "dsm" and not any(r["key"].startswith("dsm:") for r in results):
                new = ((nas.updates or {}).get("dsm") or {}).get("version", "")
                result(nasplan.key_of("dsm", "firmware"), "Firmware", nas.firmware or "", new, False, [str(exc)])
        except Exception as exc:                                    # defensiv
            logger.exception("NAS-Update fehlgeschlagen")
            job.status, job.error = "error", str(exc)
        job.target = {**(job.target or {}), "results": results, "service_check": check}
        st = nas.state
        for r in results:
            st = nasplan.record_result(st, [(r["key"], r["to"])], r["ok"], "; ".join(r["problems"][:2]), job.id)
        nas.state = st
        job.finished_at = datetime.utcnow()
        await db.commit()
        try:
            await refresh(db, nas, with_updates=True)
        except Exception:                                           # defensiv
            pass
        label = "DSM-Update" if what == "dsm" else "Paket-Updates"
        verified = [r for r in results if r["ok"]]
        summary = "\n".join(f"{'✓' if r['ok'] else '✗'} {r['name']} {r['to']}"
                             + ("" if r["ok"] else f" – {'; '.join(r['problems'][:2])}") for r in results[:12])
        if job.status == "done":
            await alerts.dispatch("nas_update", f"RIMPERIO: {label} auf „{nas.name}“ erledigt und geprüft"
                                  if check else f"RIMPERIO: {label} auf „{nas.name}“ erledigt",
                                  summary or "\n".join(e["text"] for e in (job.log or [])[-6:]), level="info",
                                  key=f"nas-upd:{job.id}", detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})
        else:
            await alerts.dispatch("nas_update_failed", f"RIMPERIO: {label} auf „{nas.name}“ fehlgeschlagen",
                                  (summary + "\n\n" if summary else "") + (job.error or ""), level="warning",
                                  key=f"nas-upd:{job.id}", detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})
        journal.fire(category="rmm", event=f"nas.{job.kind}", actor=job.created_by or "system",
                     level="info" if job.status == "done" else "warning", ok=job.status == "done",
                     message=f"{label} auf NAS „{nas.name}“: {'erledigt' if job.status == 'done' else job.error}"
                             + (f" ({len(verified)} bestätigt)" if check and verified else ""))


# -----------------------------------------------------------------------------
# Container auf dem NAS (app/nascontainers.py): Updates, Start/Stopp/Neustart,
# Compose-Projekt aendern - jeweils als Vorgang mit Protokoll
# -----------------------------------------------------------------------------
CONTAINER_JOB_LABELS = {"container_update": "Container-Updates", "container_action": "Container",
                        "project_action": "Projekt", "project_save": "Projekt ändern"}


async def run_container_job(nas_id: int, kind: str, target: dict, actor: str, trigger: str = "manual") -> int:
    """Startet einen Container-Vorgang im Hintergrund (kind: container_action | project_action | project_save)."""
    from .database import async_session
    if busy(nas_id):
        raise NasError("Am NAS läuft schon ein Vorgang.")
    async with async_session() as db:
        nas = await db.get(NasDevice, nas_id)
        if nas is None:
            raise NasError("Unbekanntes NAS.")
        if nas.vendor not in ("synology", "truenas"):
            raise NasError("Container gehen bei Synology (Container Manager) und TrueNAS (Apps).")
        # Der Compose-Text gehoert nicht ins Ziel des Vorgangs (steht nur im Protokoll als Laenge).
        job = await _job(db, nas, kind, actor, trigger, {k: v for k, v in target.items() if k != "content"})
        job_id = job.id
    op = {"container_action": "action", "project_action": "project", "project_save": "save"}[kind]
    _running[nas_id] = asyncio.create_task(_execute_containers(nas_id, job_id, {"op": op, **target}))
    return job_id


def _find_items(nas: NasDevice, names: List[str]) -> List[dict]:
    items = ((nas.state or {}).get("containers") or {}).get("items") or []
    if not names:
        return [i for i in items if i.get("update") and not i.get("package")]
    want = set(names)
    return [i for i in items if i.get("name") in want]


async def _execute_containers(nas_id: int, job_id: int, spec: dict) -> None:
    from . import alerts
    from .database import async_session
    async with async_session() as db:
        nas = await db.get(NasDevice, nas_id)
        job = await db.get(NasJob, job_id)
        log = _logger(job)
        op = spec.get("op")
        auto = nasplan.effective(nas.automation)
        check = op == "update" and bool(auto.get("service_check", True))
        minutes = float(auto.get("check_minutes") or 5)
        results: List[dict] = []

        def results_for(items: List[dict], failed: List[str], problems: List[str]) -> None:
            for it in items:
                bad = it["name"] in failed
                results.append({"key": nasplan.key_of("containers", it["name"]), "name": it["name"],
                                "from": it.get("version", ""),
                                "to": it.get("available") or (it.get("remote_digest") or "")[:19] or "neues Image",
                                "ok": not bad and not problems, "checked": check,
                                "problems": (["Update fehlgeschlagen"] if bad else []) + problems[:10]})

        def keep(name: str, profile: Any) -> None:
            tgt = dict(job.target or {})
            tgt.setdefault("profiles", {})[name] = profile
            job.target = tgt

        try:
            if nas.vendor == "synology":
                dsm = await synology_session(db, nas)
                try:
                    cont = await nascontainers.synology_read(dsm)
                    _keep_registry_result(cont, (nas.state or {}).get("containers"))
                    if not cont.get("supported"):
                        raise NasError(cont.get("reason") or "Container Manager fehlt.")
                    st = dict(nas.state or {})
                    st["containers"] = cont
                    nas.state = st
                    projects = cont.get("projects") or []
                    if op == "update":
                        items = _find_items(nas, spec.get("names") or [])
                        if not items:
                            log("Keine Container-Updates (mehr) verfügbar.")
                        before = nasplan.snapshot_from([], cont, []) if check else None
                        failed = await nascontainers.synology_update(
                            dsm, items, projects, log, recreate_single=bool(auto.get("container_recreate")), keep=keep)
                        problems: List[str] = []
                        if check and items:
                            log("Dienste-Check der Container …")

                            async def read_ct() -> dict:
                                return nasplan.snapshot_from([], await nascontainers.synology_read(dsm), [])
                            problems = await _service_check(read_ct, before, log, minutes,
                                                            updated_containers=[i["name"] for i in items])
                            _check_log(log, "Container", problems)
                        results_for(items, failed, problems)
                        if failed:
                            raise NasError(f"Nicht aktualisiert: {', '.join(failed)}")
                        if problems:
                            raise NasError("Container aktualisiert, aber der Dienste-Check ist nicht bestanden: "
                                           + "; ".join(problems[:4]))
                    elif op == "action":
                        await nascontainers.synology_action(dsm, spec["name"], spec["action"], log)
                    elif op in ("project", "save"):
                        p = next((x for x in projects if x["id"] == spec.get("project_id")), None)
                        if p is None:
                            raise NasError("Projekt nicht gefunden.")
                        if op == "save":
                            await nascontainers.synology_project_save(dsm, p["id"], spec.get("content") or "", log)
                            if spec.get("restart"):
                                await nascontainers.synology_project_action(dsm, p, "restart", log)
                        else:
                            await nascontainers.synology_project_action(dsm, p, spec["action"], log)
                finally:
                    await dsm.__aexit__(None, None, None)
            else:
                cred = await vault.get(db, nas.secret_id)
                t = TrueNas(base_url(nas.scheme, nas.host, nas.port), cred.get("password", ""), bool(nas.verify_tls),
                            via_agent=nas.via_agent_id)
                try:
                    if op == "update":
                        cont = await nascontainers.truenas_read(t)
                        st = dict(nas.state or {})
                        st["containers"] = cont
                        nas.state = st
                        items = _find_items(nas, spec.get("names") or [])
                        if not items:
                            log("Keine App-Updates (mehr) verfügbar.")
                        before = nasplan.snapshot_from([], cont, []) if check else None
                        failed = await nascontainers.truenas_update(t, items, log)
                        problems = []
                        if check and items:
                            log("Dienste-Check der Apps …")

                            async def read_apps() -> dict:
                                return nasplan.snapshot_from([], await nascontainers.truenas_read(t), [])
                            problems = await _service_check(read_apps, before, log, minutes,
                                                            updated_containers=[i["name"] for i in items])
                            _check_log(log, "Apps", problems)
                        results_for(items, failed, problems)
                        if failed:
                            raise NasError(f"Nicht aktualisiert: {', '.join(failed)}")
                        if problems:
                            raise NasError("Apps aktualisiert, aber der Dienste-Check ist nicht bestanden: "
                                           + "; ".join(problems[:4]))
                    elif op == "action":
                        await nascontainers.truenas_action(t, spec["name"], spec["action"], log)
                    else:
                        raise NasError("Projekte gibt es nur bei Synology (Container Manager).")
                finally:
                    await t.close()
            job.status = "done"
        except (NasError, vault.VaultError, nascontainers.ContainerError) as exc:
            log(f"Abgebrochen: {exc}")
            job.status, job.error = "error", str(exc)
        except Exception as exc:                                    # defensiv
            logger.exception("NAS-Container-Vorgang fehlgeschlagen")
            job.status, job.error = "error", str(exc)
        if op == "update":
            job.target = {**(job.target or {}), "results": results, "service_check": check}
            st = nas.state
            for r in results:
                st = nasplan.record_result(st, [(r["key"], r["to"])], r["ok"], "; ".join(r["problems"][:2]), job.id)
            nas.state = st
        job.finished_at = datetime.utcnow()
        await db.commit()
        try:
            await refresh(db, nas)
        except Exception:                                           # defensiv
            pass
        what = {"update": "Container-Updates", "action": f"{spec.get('name')}: {spec.get('action')}",
                "project": f"Projekt {spec.get('project_name') or ''}: {spec.get('action')}",
                "save": f"Projekt {spec.get('project_name') or ''} geändert"}.get(op, "Container")
        ok = job.status == "done"
        if op == "update" or not ok:
            await alerts.dispatch("nas_update" if ok else "nas_update_failed",
                                  f"RIMPERIO: {what} auf „{nas.name}“ {'erledigt' if ok else 'fehlgeschlagen'}",
                                  "\n".join(e["text"] for e in (job.log or [])[-6:]) if ok else (job.error or ""),
                                  level="info" if ok else "warning", key=f"nas-ct:{job.id}",
                                  detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})
        journal.fire(category="rmm", event=f"nas.{job.kind}", actor=job.created_by or "system",
                     level="info" if ok else "warning", ok=ok,
                     message=f"{what} auf NAS „{nas.name}“: {'erledigt' if ok else job.error}")


async def _await_back(db: AsyncSession, nas: NasDevice, log, old_version: str, minutes: int = 40) -> None:
    """Nach dem Neustart warten, bis das NAS wieder antwortet, und Version vergleichen."""
    log("Warte auf den Neustart …")
    await _wait(90)
    deadline = datetime.utcnow() + timedelta(minutes=minutes)
    while datetime.utcnow() < deadline:
        try:
            back = await probe(nas.host, nas.port, nas.scheme, timeout=5, via_agent=nas.via_agent_id)
        except NasError:
            back = None                                     # Agent (auf dem NAS) startet noch
        if back:
            await _wait(30)
            try:
                if nas.vendor == "synology":
                    dsm = await synology_session(db, nas)
                    try:
                        st = await synology_state(dsm)
                    finally:
                        await dsm.__aexit__(None, None, None)
                    new = (st.get("system") or {}).get("firmware", "")
                else:
                    new = nas.firmware
                log(f"Wieder erreichbar. Version jetzt: {new or '?'}")
                if new and old_version and new == old_version:
                    log("Achtung: Versionsnummer unverändert – Update in DSM prüfen.")
                return
            except (NasError, vault.VaultError) as exc:
                log(f"Noch nicht bereit: {exc}")
        await _wait(20)
    raise NasError(f"Das NAS ist nach {minutes} Minuten nicht wieder erreichbar.")


async def _config_backup_before(db: AsyncSession, nas: NasDevice, log) -> None:
    """Vor einem Update die NAS-Konfiguration sichern (Backup-Auftrag, falls vorhanden)."""
    try:
        from . import backupjobs
        run = await backupjobs.run_nas_config_before_update(db, nas)
        if run:
            log(f"Konfiguration gesichert ({run})")
    except Exception as exc:                                        # defensiv - Update deshalb nicht verhindern
        log(f"Konfigurationssicherung vorher nicht möglich: {exc}")


# -----------------------------------------------------------------------------
# RIMPERIO-Paket (app/dsmpackage.py) direkt installieren
# -----------------------------------------------------------------------------
async def install_spk(db: AsyncSession, nas: NasDevice, data: bytes, filename: str) -> dict:
    """Laedt das .spk ueber die DSM-API hoch und installiert es.

    Wie die Oberflaeche von DSM: SYNO.Core.Package.Installation upload (multipart),
    danach install mit dem hochgeladenen Pfad. Klappt das nicht (aeltere DSM-Staende,
    Vertrauensebene), sagt die Meldung, wie es von Hand geht."""
    dsm = await synology_session(db, nas)
    try:
        api = "SYNO.Core.Package.Installation"
        if not dsm.has(api):
            raise NasError("Dieses DSM bietet keine Paket-Installation über die API – bitte von Hand installieren.")
        # Drittanbieter-Pakete erlauben (Vertrauensebene), sonst lehnt DSM ab.
        if dsm.has("SYNO.Core.Package.Setting"):
            cur, _ = await dsm.try_call("SYNO.Core.Package.Setting", "get")
            if isinstance(cur, dict) and cur.get("trust_level") not in (None, 1, 2, "1", "2"):
                await dsm.try_call("SYNO.Core.Package.Setting", "set", trust_level=1)
        spec = dsm.apis[api]
        assert dsm._c
        url = f"{dsm.base}/webapi/{spec.get('path') or 'entry.cgi'}"
        params = {"api": api, "version": str(dsm._version(api, 1)), "method": "upload", "_sid": dsm.sid}
        headers = {"X-SYNO-TOKEN": dsm.synotoken} if dsm.synotoken else {}
        try:
            r = await dsm._c.post(url, params=params, headers=headers, timeout=300,
                                  files={"file": (filename, data, "application/octet-stream")})
            up = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise NasError(f"Hochladen fehlgeschlagen: {exc}") from exc
        if not up.get("success"):
            code = int((up.get("error") or {}).get("code", 0) or 0)
            raise NasError(f"DSM nimmt das Paket nicht an: {PACKAGE_ERRORS.get(code) or DSM_ERRORS.get(code) or f'Fehler {code}'}. "
                           "Paketzentrum → Einstellungen → Vertrauensebene auf „Alle Herausgeber“ stellen oder "
                           "das .spk unter „Manuelle Installation“ von Hand einspielen.", code)
        info = up.get("data") or {}
        task_id = info.get("task_id") or info.get("taskid")
        path = info.get("path") or (f"{info['tmp_folder']}/{filename}" if info.get("tmp_folder") else "")
        volume = info.get("volume_path") or ""
        if not volume and dsm.has("SYNO.Core.Storage.Volume"):
            vols, _ = await dsm.try_call("SYNO.Core.Storage.Volume", "list", offset=0, limit=-1, location="internal")
            vlist = (vols or {}).get("volumes") or []
            volume = (vlist[0].get("volume_path") if vlist else "") or "/volume1"
        res = await dsm.call(api, "install", version=1, type=0, volume_path=volume or "/volume1", path=path,
                             task_id=task_id, check_codesign=False, force=True, installrunpackage=True,
                             extra_values=_EXTRA_VALUES, timeout=600)
        return {"ok": True, "message": "Installiert – im DSM-Paketzentrum als „RIMPERIO Agent“ sichtbar. "
                                       "Der Agent meldet sich in einer Minute unter Geräte → Rechner.",
                "detail": res if isinstance(res, dict) else {}}
    finally:
        await dsm.__aexit__(None, None, None)


# -----------------------------------------------------------------------------
# Hyper Backup und Konfigurationssicherung (fuer backupjobs)
# -----------------------------------------------------------------------------
async def hyperbackup_run(db: AsyncSession, nas: NasDevice, task_id: Any) -> None:
    dsm = await synology_session(db, nas)
    try:
        await dsm.call("SYNO.Backup.Task", "backup", version=1, task_id=task_id)
    finally:
        await dsm.__aexit__(None, None, None)


async def hyperbackup_status(db: AsyncSession, nas: NasDevice, task_id: Any) -> dict:
    dsm = await synology_session(db, nas)
    try:
        data = await dsm.call("SYNO.Backup.Task", "status", version=1, task_id=task_id, blOnline=False,
                              additional=["last_bkp_time", "next_bkp_time", "last_bkp_result", "last_bkp_progress"])
        return _hb_task({**(data or {}), "task_id": task_id}) | {"raw_state": (data or {}).get("state")}
    finally:
        await dsm.__aexit__(None, None, None)


# So lange darf DSM fuer die Konfigurationssicherung brauchen (Sekunden)
CONFIG_BACKUP_WAIT = 600


async def config_backup(db: AsyncSession, nas: NasDevice) -> bytes:
    """Konfiguration des DSM als .dss-Datei holen."""
    dsm = await synology_session(db, nas)
    try:
        api = "SYNO.Backup.Config.Backup"
        if not dsm.has(api):
            raise NasError("Diese DSM-Version bietet die Konfigurationssicherung nicht über die Web-API an.")
        # Wie die Systemsteuerung (DSM 6.2 bis 7.2): Version 1, start nennt eine
        # Aufgabe, status meldet finish, download liefert die .dss dieser Aufgabe.
        # (Version 2 kennt start nicht - DSM antwortet mit 103.)
        res = await dsm.call(api, "start", version=1)
        task = (res or {}).get("task_id") if isinstance(res, dict) else None
        if not task:
            raise NasError(f"{api}.start: DSM nennt keine Aufgabe.")
        task_arg = json.dumps(task)
        for _ in range(CONFIG_BACKUP_WAIT // 3):
            st = await dsm.call(api, "status", version=1, task_id=task_arg)
            if isinstance(st, dict) and st.get("finish") is True:
                break
            await _wait(3)
        else:
            raise NasError(f"DSM ist mit der Konfigurationssicherung nach {CONFIG_BACKUP_WAIT // 60} Minuten "
                           "nicht fertig.")
        data = await dsm.call(api, "download", version=1, task_id=task_arg, raw=True, timeout=300)
        if not data or len(data) < 64:
            raise NasError("DSM hat keine Konfigurationsdatei geliefert.")
        return data
    finally:
        await dsm.__aexit__(None, None, None)


# -----------------------------------------------------------------------------
# Netzwerksuche und Spezialsysteme
# -----------------------------------------------------------------------------
async def annotate_discovered(session: AsyncSession) -> int:
    """Nach einer Suche: Systeme mit Port 5000/5001 (oder als NAS erkannt) fragen, ob DSM antwortet."""
    rows = (await session.execute(select(DiscoveredDevice))).scalars().all()
    cand = [r for r in rows if not r.ignored and (set(r.open_ports or []) & {5000, 5001} or r.kind == "nas")]
    sem = asyncio.Semaphore(16)

    async def one(r: DiscoveredDevice):
        async with sem:
            return r, await probe(r.ip_address, timeout=3.0)

    found = 0
    for r, info in await asyncio.gather(*(one(r) for r in cand)):
        details = dict(r.details or {})
        if info:
            details["nas"] = info
            r.kind = "nas"
            r.os_guess = info["label"]
            found += 1
        else:
            details.pop("nas", None)
        r.details = details
    pis = [r for r in rows if is_raspberry_mac(r.mac_address)]
    for r in pis:
        details = dict(r.details or {})
        details["raspberry_pi"] = True
        r.details = details
        if r.kind in ("unknown", "linux", "appliance") and "raspberry" not in (r.os_guess or "").lower():
            r.os_guess = ("Raspberry Pi · " + (r.os_guess or "")).strip(" ·")[:120]
    await session.commit()
    return found


async def discovered(db: AsyncSession, live: bool = False) -> List[dict]:
    rows = (await db.execute(select(DiscoveredDevice).order_by(DiscoveredDevice.ip_address))).scalars().all()
    known = {n.host for n in (await db.execute(select(NasDevice))).scalars().all() if not n.via_agent_id}
    cand = [r for r in rows if not r.ignored and ((r.details or {}).get("nas") or r.kind == "nas"
                                                  or set(r.open_ports or []) & {5000, 5001})]
    if live:
        results = await asyncio.gather(*(probe(r.ip_address, timeout=3.0) for r in cand))
        for r, info in zip(cand, results):
            d = dict(r.details or {})
            if info:
                d["nas"] = info
            r.details = d
        await db.commit()
    return [{"id": r.id, "ip": r.ip_address, "hostname": r.hostname, "mac": r.mac_address,
             "kind": r.kind, "os_guess": r.os_guess, "ports": r.open_ports or [], "nas": (r.details or {}).get("nas"),
             "connected": r.ip_address in known, "last_seen": _iso(r.last_seen)} for r in cand]


def _pi_hints(a: Agent, hw: dict, is_pi: bool) -> List[str]:
    hints = []
    temp = hw.get("temp_c")
    if is_pi and hw.get("throttled") is None and hw:
        hints.append("Drosselung nicht lesbar: das Dienstkonto braucht die Gruppe video "
                     "(sudo usermod -aG video rimperio && sudo systemctl restart rimperio-agent).")
    if temp is not None and temp >= 80:
        hints.append("SoC über 80 °C – Kühlkörper/Lüfter prüfen, der Pi drosselt sonst dauerhaft.")
    if any("Unterspannung" in t and "jetzt" in t for t in (hw.get("throttled_text") or [])):
        hints.append("Unterspannung jetzt: Netzteil (5,1 V / 3 A bzw. 5 A beim Pi 5) und Kabel tauschen.")
    if a.last_disk is not None and a.last_disk >= 90:
        hints.append(f"Speicherkarte zu {a.last_disk:.0f} % voll.")
    return hints


def sort_boards(agents: List[Agent], devices: List[DiscoveredDevice]) -> dict:
    """Teilt auf in Boards mit Fernwartung, Pis mit nur Logs und gefundene Pis ohne alles.

    Jeder Pi steht in genau einer Liste. Der Log-Agent meldet keine MAC-Adresse;
    dass er auf einem Pi laeuft, weiss nur die Netzwerksuche. Darum gilt hier
    derselbe Abgleich (MAC, IP, Name) wie dort.
    """
    from .discovery import match_agents

    def macs_of(a: Agent) -> set:
        macs = {m.lower().replace("-", ":") for m in (a.inventory or {}).get("macs") or [] if m}
        if a.mac_address:
            macs.add(a.mac_address.lower().replace("-", ":"))
        return macs

    boards: Dict[int, dict] = {}      # agent.id -> {"agent", "is_pi", "device"}
    log_only: Dict[int, dict] = {}
    pi_macs: set = set()
    pi_ips: set = set()
    for a in agents:
        inv = a.inventory or {}
        hw = inv.get("hardware") or {}
        macs = macs_of(a)
        arch = str(inv.get("arch") or a.arch or "")
        is_pi = "raspberry" in (hw.get("model") or "").lower() or any(is_raspberry_mac(m) for m in macs)
        is_arm = arch.startswith(("arm", "aarch")) or str(inv.get("kernel_arch", "")).startswith(("arm", "aarch"))
        # Auch aeltere Agents ohne Modell-Angabe: jede ARM-Linux-Maschine gehoert hierher.
        if a.agent_uid and (is_pi or hw.get("board") or is_arm):
            boards[a.id] = {"agent": a, "is_pi": is_pi, "device": None}
        elif not a.agent_uid and is_pi:
            log_only[a.id] = {"agent": a, "device": None}
        else:
            continue
        pi_macs |= macs
        pi_ips |= {ip for ip in (a.ip_address, inv.get("local_ip")) if ip}

    pis = [d for d in devices if is_raspberry_mac(d.mac_address)]
    matches = match_agents(pis, agents)
    loose = []
    for d in pis:
        a, how = matches.get(d.id, (None, ""))
        mac = (d.mac_address or "").lower()
        if a is not None and a.agent_uid and a.id not in boards:
            # IP oder Name koennen inzwischen einem anderen Rechner gehoeren:
            # meldet der Agent eigene MAC-Adressen und diese nicht, ist er es nicht.
            if (a.platform or "linux") != "linux" or (how != "mac" and macs_of(a) and mac not in macs_of(a)):
                a = None
        if a is not None:
            target = boards if a.agent_uid else log_only
            entry = target.setdefault(a.id, {"agent": a, "is_pi": True, "device": None})
            entry["device"] = entry["device"] or d
            continue
        if mac in pi_macs or d.ip_address in pi_ips or d.ignored:
            continue
        loose.append(d)
    return {"boards": list(boards.values()), "log_only": list(log_only.values()), "loose": loose}


async def special_systems(db: AsyncSession) -> dict:
    """Raspberry Pi & Co.: Rechner mit Agent auf Einplatinen-Hardware und gefundene Pis ohne Agent."""
    from . import patchmgmt as pm, systemlist
    from .models import PatchItem, PatchRun, SystemList
    from .rmm import is_online
    from sqlalchemy import func
    agents = (await db.execute(select(Agent))).scalars().all()
    devices = (await db.execute(select(DiscoveredDevice).order_by(DiscoveredDevice.ip_address))).scalars().all()
    found = sort_boards(agents, devices)

    ids = [b["agent"].id for b in found["boards"]]
    counts: Dict[int, Dict[str, int]] = {}
    running: set = set()
    pols: list = []
    lists: Dict[int, SystemList] = {}
    if ids:
        for agent_id, status, n in (await db.execute(
                select(PatchItem.agent_id, PatchItem.status, func.count())
                .where(PatchItem.agent_id.in_(ids)).group_by(PatchItem.agent_id, PatchItem.status))).all():
            counts.setdefault(agent_id, {})[status] = n
        running = set((await db.execute(select(PatchRun.agent_id).where(
            PatchRun.agent_id.in_(ids), PatchRun.status.in_(pm.ACTIVE_RUN)))).scalars())
        pols = await pm.policies(db)
        lists = {s.agent_id: s for s in (await db.execute(
            select(SystemList).where(SystemList.agent_id.in_(ids)))).scalars()}

    out_agents = []
    for b in found["boards"]:
        a, is_pi = b["agent"], b["is_pi"]
        inv = a.inventory or {}
        hw = inv.get("hardware") or {}
        c = counts.get(a.id, {})
        policy = pm.pick_policy(a, pols)
        # Vor dem ersten Update muss die Systemliste bestaetigt sein - sonst
        # wartet das Patchmanagement, und hier saehe es aus wie "tut nichts".
        needs_list = (systemlist.required(pm.effective_settings(policy))
                      and systemlist.public(lists.get(a.id), a)["status"] != "confirmed")
        out_agents.append({
            "agent_uid": a.agent_uid, "hostname": a.hostname,
            "model": hw.get("model") or ("Raspberry Pi" if is_pi else (inv.get("cpu_model") or "ARM-Rechner")),
            "arch": str(inv.get("arch") or a.arch or ""), "os": inv.get("os") or inv.get("platform") or a.os,
            "ip": (inv.get("local_ip") or a.ip_address),
            "online": is_online(a, 300), "raspberry_pi": is_pi,
            "temp_c": hw.get("temp_c"), "throttled": hw.get("throttled"),
            "throttled_text": hw.get("throttled_text"), "last_seen": _iso(a.rmm_last_seen),
            "agent_version": inv.get("agent_version") or a.agent_version,
            "cpu": a.last_cpu, "mem": a.last_mem, "disk": a.last_disk,
            "open_patches": sum(c.get(s, 0) for s in pm.OPEN_STATES),
            "patches": {"needs_approval": c.get("needs_approval", 0), "failed": c.get("failed", 0),
                        "planned": c.get("auto", 0) + c.get("approved", 0), "running": a.id in running,
                        "scanned_at": _iso(a.patch_scan_queued_at), "policy": policy.name if policy else None,
                        "systems_unconfirmed": needs_list,
                        "reboot_pending": bool((a.extra_data or {}).get("reboot_pending"))},
            "hints": _pi_hints(a, hw, is_pi)})
    out_agents.sort(key=lambda x: (x["hostname"] or "").lower())

    log_only = []
    for entry in found["log_only"]:
        a, d = entry["agent"], entry["device"]
        log_only.append({"id": a.id, "hostname": a.hostname, "ip": (d.ip_address if d else a.ip_address),
                         "mac": (d.mac_address if d else a.mac_address), "os_guess": d.os_guess if d else None,
                         # Nur was die Netzwerksuche kennt, laesst sich von hier per SSH nachruesten.
                         "device_id": d.id if d else None, "ssh": bool(d and 22 in (d.open_ports or [])),
                         "last_seen": _iso(a.last_seen)})
    loose = [{"id": r.id, "ip": r.ip_address, "hostname": r.hostname, "mac": r.mac_address, "os_guess": r.os_guess,
              "ports": r.open_ports or [], "ssh": 22 in (r.open_ports or [])} for r in found["loose"]]
    return {"agents": out_agents, "log_only": log_only, "discovered": loose}


# -----------------------------------------------------------------------------
# Takt: Zustand lesen, Updates im Wartungsfenster
# -----------------------------------------------------------------------------
def in_window(auto: dict, now_utc: Optional[datetime] = None) -> bool:
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(auto.get("tz") or "Europe/Berlin")
    except Exception:                                               # defensiv
        tz = ZoneInfo("UTC")
    now = (now_utc or datetime.utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    try:
        hh, mm = (int(x) for x in str(auto.get("start", "03:00")).split(":")[:2])
    except ValueError:
        hh, mm = 3, 0
    dur = timedelta(minutes=int(auto.get("duration_min") or 120))
    days = auto.get("days") or []
    for back in (0, 1):
        day = (now - timedelta(days=back))
        start = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if start.weekday() in days and start <= now < start + dur:
            return True
    return False


_last_auto: Dict[Tuple[int, str], datetime] = {}


async def tick() -> None:
    from .database import async_session
    async with async_session() as db:
        devices = (await db.execute(select(NasDevice).where(NasDevice.enabled.is_(True)))).scalars().all()
        now = datetime.utcnow()
        # Tresor gesperrt: Abfragen und Updates warten, statt im Takt zu scheitern.
        if devices and await vault.paused(db):
            return
        for nas in devices:
            if busy(nas.id):
                continue
            due = not nas.last_poll_at or (now - nas.last_poll_at).total_seconds() >= (nas.poll_interval_sec or 600)
            if due:
                try:
                    await refresh(db, nas)
                except Exception as exc:                            # defensiv
                    logger.warning("NAS %s: Zustand nicht gelesen: %s", nas.name, exc)
            await _automation(db, nas, now)


async def _automation(db: AsyncSession, nas: NasDevice, now: datetime) -> None:
    """Je Takt: Freigaben anfragen (nur Kritisches und nach Fehlschlaegen),
    „nur melden“ melden, im Wartungsfenster installieren, was nach Stufe darf."""
    from . import alerts, notify
    auto = nasplan.effective(nas.automation)
    plan = [i for i in update_plan(nas) if i["mode"] != "off"]
    st = dict(nas.state or {})

    # 1. Freigaben: einmal je Stand eine Meldung (App, Glocke, Mail …) - mit Weg zum NAS.
    waiting = [i for i in plan if i["needs_approval"] and not i["approved"]]
    fp = nasplan.fingerprint(waiting)
    if waiting and st.get("_approval_asked") != fp:
        st["_approval_asked"] = fp
        nas.state = st
        await db.commit()
        lines = [f"{i['name']} {i['available']} – {i['tier_label']}: {i['reason']}" for i in waiting[:10]]
        await notify.push(db, category="nas", level="warning",
                          title=f"NAS „{nas.name}“: {len(waiting)} Update(s) brauchen eine Freigabe",
                          body="\n".join(lines), link=f"/devices/nas/{nas.id}", action="nas_approve",
                          data={"nas_id": nas.id, "nas_name": nas.name, "keys": [i["key"] for i in waiting]},
                          event="patch_approval", key=f"nas-approve:{nas.id}:{fp}",
                          tenant_id=getattr(nas, "tenant_id", None))
    elif not waiting and st.get("_approval_asked"):
        st.pop("_approval_asked", None)
        nas.state = st
        await notify.resolve(db, action="nas_approve", match={"nas_id": nas.id}, commit=False)
        await db.commit()

    # 2. „Nur melden“: Hinweis auf neue Updates (einmal je Stand) - alles andere
    #    laeuft nach Stufe und meldet sich erst mit dem Ergebnis.
    only_notify = [i for i in plan if i["mode"] == "notify"]
    fp2 = nasplan.fingerprint(only_notify)
    if only_notify and st.get("_notified_updates") != fp2:
        st = dict(nas.state or {})
        st["_notified_updates"] = fp2
        nas.state = st
        await db.commit()
        lines = [f"{nasplan.AREA_LABEL[i['area']]} {i['name']} {i['available']}" for i in only_notify[:12]]
        await alerts.dispatch("nas_update_available", f"RIMPERIO: Updates für NAS „{nas.name}“",
                              "\n".join(lines), level="info", key=f"nas-avail:{nas.id}:{fp2}",
                              detail={"link": f"/devices/nas/{nas.id}", "nas_id": nas.id})

    if not in_window(auto, now):
        return
    day = now.strftime("%Y-%m-%d")
    # Reihenfolge im Fenster: Pakete, Container, Firmware (Neustart zuletzt).
    for area in ("packages", "containers", "dsm"):
        todo = [i for i in plan if i["area"] == area and i["auto"]]
        if not todo or _last_auto.get((nas.id, area)) == day:
            continue
        _last_auto[(nas.id, area)] = day
        await run_update(nas.id, area, [i["id"] for i in todo] if area != "dsm" else None, "Zeitplan",
                         trigger="schedule")
        return


async def approve(db: AsyncSession, nas: NasDevice, keys: List[str], user: str) -> List[str]:
    """Updates freigeben: sie laufen im naechsten Wartungsfenster (Firmware,
    Kritisches, nach einem Fehlschlag). Gibt die freigegebenen Schluessel zurueck."""
    from . import notify
    plan = {i["key"]: i for i in update_plan(nas)}
    st = dict(nas.state or {})
    approved = dict(st.get("_upd_approved") or {})
    done = []
    for key in keys or list(plan):
        it = plan.get(key)
        if it is None or not it["needs_approval"]:
            continue
        approved[key] = it["available"]
        done.append(key)
    st["_upd_approved"] = approved
    nas.state = st
    if not [i for i in update_plan(nas) if i["needs_approval"] and not i["approved"]]:
        st.pop("_approval_asked", None)
        nas.state = st
        await notify.resolve(db, action="nas_approve", match={"nas_id": nas.id}, commit=False)
    await db.commit()
    if done:
        journal.fire(category="rmm", event="nas.update.approved", actor=user,
                     message=f"{user}: {len(done)} Update(s) auf NAS „{nas.name}“ freigegeben ({', '.join(done[:8])}).")
    return done


async def ensure_schema() -> None:
    from . import schema
    from .database import Base, engine
    from .models import NAS_TABLES, VAULT_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=VAULT_TABLES + NAS_TABLES))
            await vault.upgrade_schema(conn)
            # 0.5.0: NAS an einem anderen Standort, ueber einen Agent dort
            await schema.add_columns(
                conn, "nas_devices", ("via_agent_id INTEGER REFERENCES agents(id) ON DELETE SET NULL",))
        # 0.17.0: Updates nach Stufe statt „nur melden“ (app/nasplan.py)
        from .database import async_session
        async with async_session() as db:
            changed = 0
            for n in (await db.execute(select(NasDevice))).scalars().all():
                new, did = nasplan.upgrade_automation(n.automation)
                if did:
                    n.automation, changed = new, changed + 1
            if changed:
                await db.commit()
                logger.info("NAS-Automatik auf Stufen umgestellt: %s NAS", changed)
        logger.info("NAS-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("NAS-Schema nicht angelegt: %s", exc)


async def loop() -> None:
    from . import modules
    await asyncio.sleep(45)
    while True:
        await modules.wait_active("rmm")
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.error("NAS-Takt: %s", exc)
        await asyncio.sleep(60)
