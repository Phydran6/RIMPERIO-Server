# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Hypervisor-Überwachung: VMware vCenter und ESXi über
#               die vSphere-API (SOAP) abfragen und in die gemeinsame Form
#               bringen (app/hypervisor.py)
# ==============================================================================
"""
VMware vSphere für die Hypervisor-Überwachung abfragen.

Ein schlanker Client für die vSphere-Web-Services-API (SOAP, ``/sdk``) auf
httpx - ohne pyVmomi. Damit geht derselbe Weg auch über einen Agent am
Standort (``relay.transport``), wie bei einem NAS.

Je Abfrage (Standard alle 5 Minuten), mit einem Lesekonto (Rolle
„Nur Lesen“ genügt):

* ``RetrieveServiceContent`` – Produkt und Version (vCenter oder ESXi),
* über eine ContainerView mit dem PropertyCollector alle
  - **Hosts**: Verbindung, Wartungsmodus, CPU/RAM (Schnellwerte), Laufzeit,
    Hardware, Version, Sensoren (Temperatur, Lüfter, Netzteil …),
    Speicher-/CPU-Status, Konfigurationsprobleme, Zertifikat,
  - **VMs**: Zustand, CPU (MHz → %), RAM (belegt/aktiv), Platten im Gast,
    Netz mit IPs, VMware Tools, Takt-Signal, Snapshots, „Konsolidierung
    nötig“, HA-Schutz, Laufzeit,
  - **Datastores**: Belegung, überbucht, erreichbar, Wartung, gemeinsam,
  - **Cluster**: Hosts, HA, DRS,
* ausgelöste **vCenter-Alarme** (am Wurzelordner, mit Alarmnamen),
* **Lizenzen** mit Ablaufdatum,
* **Ereignisse** der letzten 24 Stunden (Fehler, Warnungen),
* **Leistung** (Echtzeit, 20 s): Netz und Platte je Host und VM in Byte/s,
* bei vCenter (ab 6.5) über die REST-API der Appliance-Zustand
  (System, Speicher, RAM, Swap, Last, Datenbank, Dienste).

Was nicht lesbar ist (fehlendes Recht, ältere Version), fehlt einfach und
steht in ``errors`` – nur Anmeldung und Bestandsliste müssen gehen.
"""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import httpx

from . import relay
from .models import VmwHost

NS_SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
NS_XSI = "http://www.w3.org/2001/XMLSchema-instance"
XSI_TYPE = f"{{{NS_XSI}}}type"
FIRST_API = "6.5"                    # für den ersten Aufruf; danach die Version des Servers
PAGE = 200                           # Objekte je Antwort des PropertyCollectors
MAX_EVENTS = 30
_TYPES_INT = ("int", "long", "short", "byte")
_TYPES_FLOAT = ("float", "double")


class VmwError(Exception):
    """vSphere nicht erreichbar oder Anfrage abgelehnt."""


class VmwFault(VmwError):
    """SOAP-Fehler des Servers (``fault`` = Typ, z. B. InvalidLogin)."""

    def __init__(self, message: str, fault: str = "") -> None:
        super().__init__(message)
        self.fault = fault


_FAULT_TEXT = {
    "InvalidLogin": "Anmeldung abgelehnt – Benutzer oder Passwort falsch.",
    "NoPermission": "Dem Konto fehlt das Recht dafür.",
    "NotAuthenticated": "Sitzung abgelaufen bzw. nicht angemeldet.",
    "InvalidProperty": "Eigenschaft gibt es in dieser Version nicht.",
}


# =============================================================================
# XML
# =============================================================================
class Ref(str):
    """ManagedObjectReference: die ID (``vm-42``) mit ihrem Typ."""
    type: str = ""

    def __new__(cls, value: str, type_: str = "") -> "Ref":
        obj = str.__new__(cls, value)
        obj.type = type_
        return obj


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def to_py(el: ET.Element) -> Any:
    """SOAP-Element → Python: Objekte als dict, Wiederholungen als Liste,
    Referenzen als ``Ref``. Ein Feld, das nur einmal vorkommt, ist kein
    Liste - dafür gibt es ``L()``."""
    xtype = _local(el.get(XSI_TYPE, "")).split(":")[-1]
    children = list(el)
    if xtype.startswith("ArrayOf"):
        return [to_py(c) for c in children]
    if not children:
        text = (el.text or "").strip()
        if el.get("type") is not None and xtype in ("", "ManagedObjectReference"):
            return Ref(text, el.get("type") or "")
        try:
            if xtype in _TYPES_INT:
                return int(text)
            if xtype in _TYPES_FLOAT:
                return float(text)
        except ValueError:
            return text
        if xtype == "boolean":
            return text == "true"
        return text
    out: Dict[str, Any] = {}
    multi = set()
    if xtype:
        out["_type"] = xtype
    for c in children:
        k, v = _local(c.tag), to_py(c)
        if k in out:
            if k in multi:
                out[k].append(v)
            else:
                out[k] = [out[k], v]
                multi.add(k)
        else:
            out[k] = v
    return out


def L(value: Any) -> list:
    """Immer eine Liste (die API lässt bei einem Eintrag die Liste weg)."""
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def D(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _bool(value: Any) -> bool:
    return value is True or str(value).strip().lower() == "true"


def _x(value: Any) -> str:
    return escape(str(value))


def _ref(tag: str, ref: Ref) -> str:
    return f'<{tag} type="{_x(ref.type)}">{_x(ref)}</{tag}>'


def get(obj: Any, path: str, default: Any = None) -> Any:
    """``get(vm, "summary.quickStats.overallCpuUsage")``"""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return default if cur is None else cur


def _iso(value: Any) -> Optional[str]:
    """xsd:dateTime → ISO in UTC mit Z (oder None)."""
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    if "." in text:
        head, _, tail = text.partition(".")
        digits = re.match(r"\d*", tail).group(0)
        text = f"{head}.{digits[:6]}{tail[len(digits):]}" if digits else head + tail[len(digits):]
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt.isoformat(timespec="seconds") + "Z"


# =============================================================================
# Client
# =============================================================================
def base_url(url: str) -> str:
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise VmwError("Adresse fehlt.")
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise VmwError("Adresse ungültig (https://vcenter.example).")
    host = parts.hostname if ":" not in parts.hostname else f"[{parts.hostname}]"
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")


class VimClient:
    """Eine Sitzung an der vSphere-API."""

    def __init__(self, url: str, *, verify: bool = False, via_agent: Optional[int] = None,
                 timeout: float = 30.0) -> None:
        self.base = base_url(url)
        self.sdk = self.base + "/sdk"
        self.verify = verify
        self.via_agent = via_agent
        self.timeout = timeout
        self.api = FIRST_API
        self.content: dict = {}
        self.about: dict = {}
        self.http: Optional[httpx.AsyncClient] = None
        self.logged_in = False

    async def __aenter__(self) -> "VimClient":
        transport = relay.transport(self.via_agent, verify=self.verify)
        self.http = httpx.AsyncClient(verify=self.verify, timeout=self.timeout, transport=transport,
                                      headers={"User-Agent": "RIMPERIO"})
        try:
            got = await self.call("RetrieveServiceContent", Ref("ServiceInstance", "ServiceInstance"))
        except BaseException:
            await self.http.aclose()
            raise
        self.content = D(got[0] if got else {})
        self.about = D(self.content.get("about"))
        if not self.content.get("propertyCollector"):
            await self.http.aclose()
            raise VmwError("Unter dieser Adresse antwortet kein vCenter/ESXi (/sdk).")
        self.api = str(self.about.get("apiVersion") or FIRST_API)
        return self

    async def __aexit__(self, *exc) -> None:
        if self.http is None:
            return
        if self.logged_in:
            try:
                await self.call("Logout", self.content["sessionManager"])
            except Exception:                                       # Sitzung läuft ohnehin ab
                pass
        await self.http.aclose()

    @property
    def is_vcenter(self) -> bool:
        return self.about.get("apiType") == "VirtualCenter"

    async def call(self, method: str, this: Ref, body: str = "") -> list:
        """Eine Methode aufrufen; liefert die ``returnval``-Werte."""
        assert self.http is not None
        env = (f'<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="{NS_SOAP}" '
               f'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="{NS_XSI}"><soapenv:Body>'
               f'<{method} xmlns="urn:vim25">{_ref("_this", this)}{body}</{method}></soapenv:Body></soapenv:Envelope>')
        try:
            r = await self.http.post(self.sdk, content=env.encode("utf-8"), headers={
                "Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"urn:vim25/{self.api}"'})
        except httpx.TimeoutException as exc:
            raise VmwError(f"{self.base}: keine Antwort (Zeitüberschreitung).") from exc
        except httpx.HTTPError as exc:
            text = str(exc) or exc.__class__.__name__
            if "CERTIFICATE_VERIFY_FAILED" in text:
                text = "Zertifikat nicht vertrauenswürdig (selbst signiert? Dann „Zertifikat prüfen“ ausschalten)"
            raise VmwError(f"{self.base}: {text}") from exc
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as exc:
            raise VmwError(f"{self.base}: keine vSphere-Antwort (HTTP {r.status_code}).") from exc
        body_el = root.find(f"{{{NS_SOAP}}}Body")
        if body_el is None or not len(body_el):
            raise VmwError(f"{self.base}: leere Antwort (HTTP {r.status_code}).")
        first = body_el[0]
        if _local(first.tag) == "Fault":
            text = (first.findtext("faultstring") or "").strip()
            detail = first.find("detail")
            fault = _local(detail[0].tag).replace("Fault", "") if detail is not None and len(detail) else ""
            if fault == "" and text.startswith("The session is not authenticated"):
                fault = "NotAuthenticated"
            raise VmwFault(_FAULT_TEXT.get(fault) or text or fault or "SOAP-Fehler", fault)
        return [to_py(e) for e in first if _local(e.tag) == "returnval"]

    async def login(self, username: str, password: str) -> None:
        await self.call("Login", self.content["sessionManager"],
                        f"<userName>{_x(username)}</userName><password>{_x(password)}</password>")
        self.logged_in = True

    # --- PropertyCollector ---------------------------------------------------
    async def _retrieve(self, spec: str) -> List[dict]:
        pc = self.content["propertyCollector"]
        got = await self.call("RetrievePropertiesEx", pc,
                              f"{spec}<options><maxObjects>{PAGE}</maxObjects></options>")
        out: List[dict] = []
        while True:
            result = D(got[0] if got else {})
            for oc in L(result.get("objects")):
                row: Dict[str, Any] = {"_ref": oc.get("obj")}
                for prop in L(oc.get("propSet")):
                    row[prop.get("name")] = prop.get("val")
                out.append(row)
            token = result.get("token")
            if not token:
                return out
            got = await self.call("ContinueRetrievePropertiesEx", pc, f"<token>{_x(token)}</token>")

    @staticmethod
    def _prop_spec(kind: str, paths: Iterable[str]) -> str:
        return f"<propSet><type>{_x(kind)}</type>" + "".join(f"<pathSet>{_x(p)}</pathSet>" for p in paths) + \
            "</propSet>"

    async def inventory(self, kinds: Dict[str, List[str]]) -> List[dict]:
        """Alle Objekte dieser Typen unter dem Wurzelordner."""
        vm = self.content["viewManager"]
        types = "".join(f"<type>{_x(k)}</type>" for k in kinds)
        got = await self.call("CreateContainerView", vm,
                              f'{_ref("container", self.content["rootFolder"])}{types}<recursive>true</recursive>')
        view = got[0]
        try:
            spec = ("<specSet>" + "".join(self._prop_spec(k, p) for k, p in kinds.items())
                    + f'<objectSet>{_ref("obj", view)}<skip>true</skip>'
                    '<selectSet xsi:type="TraversalSpec"><name>view</name><type>ContainerView</type>'
                    "<path>view</path><skip>false</skip></selectSet></objectSet></specSet>")
            return await self._retrieve(spec)
        finally:
            try:
                await self.call("DestroyView", view)
            except VmwError:
                pass

    async def properties(self, objs: List[Ref], paths: List[str]) -> List[dict]:
        """Eigenschaften einzelner Objekte (gleichen Typs)."""
        if not objs:
            return []
        spec = ("<specSet>" + self._prop_spec(objs[0].type, paths)
                + "".join(f'<objectSet>{_ref("obj", o)}<skip>false</skip></objectSet>' for o in objs)
                + "</specSet>")
        return await self._retrieve(spec)


# =============================================================================
# Lesen
# =============================================================================
HOST_PATHS = ["name", "parent", "overallStatus", "runtime", "summary", "configIssue", "triggeredAlarmState"]
HOST_OPTIONAL = ["config.certificate"]
VM_PATHS = ["name", "summary", "runtime", "guest", "snapshot", "guestHeartbeatStatus", "datastore"]
DS_PATHS = ["name", "summary", "overallStatus", "host"]
CLUSTER_PATHS = ["name", "summary", "configuration.dasConfig.enabled", "configuration.drsConfig.enabled",
                 "configuration.drsConfig.defaultVmBehavior", "overallStatus", "host"]
PERF_COUNTERS = {"net.received.average": "netin", "net.transmitted.average": "netout",
                 "disk.read.average": "diskread", "disk.write.average": "diskwrite"}
# vCenter-Alarme, die RIMPERIO selbst (mit eigenen Schwellen) prüft - nicht doppelt melden.
APPLIANCE_PARTS = ("system", "storage", "mem", "swap", "load", "database-storage", "applmgmt", "software-packages")


def _host_state(h: dict) -> Tuple[str, str]:
    rt = D(h.get("runtime"))
    conn, power = str(rt.get("connectionState") or ""), str(rt.get("powerState") or "")
    raw = conn if conn != "connected" else power
    if conn == "notResponding":
        return "offline", raw
    if conn == "disconnected":
        return "disconnected", raw
    if _bool(rt.get("inMaintenanceMode")):
        return "maintenance", "inMaintenanceMode"
    if power == "standBy":
        return "standby", raw
    if power == "poweredOff":
        return "offline", raw
    if conn == "connected" and power in ("poweredOn", ""):
        return "online", raw or "poweredOn"
    return "unknown", raw


def cert_expiry(cert_bytes: Any) -> Optional[str]:
    """``config.certificate`` (xsd:byte-Liste, PEM) → Ablauf."""
    vals = L(cert_bytes)
    if not vals:
        return None
    try:
        raw = bytes((int(v) + 256) % 256 for v in vals)
    except (TypeError, ValueError):
        return None
    try:
        from cryptography import x509
        cert = x509.load_pem_x509_certificate(raw) if b"-----BEGIN" in raw else x509.load_der_x509_certificate(raw)
        na = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after
        if na.tzinfo is not None:
            na = na.replace(tzinfo=None) - (na.utcoffset() or timedelta(0))
        return na.isoformat(timespec="seconds") + "Z"
    except Exception:                                               # defensiv: kaputtes Zertifikat
        return None


def _sensors(rt: dict) -> List[dict]:
    """Sensoren und Hardware-Status, die nicht grün sind."""
    health = D(rt.get("healthSystemRuntime"))
    out = []
    for s in L(get(health, "systemHealthInfo.numericSensorInfo")):
        state = str(get(s, "healthState.key") or "").lower()
        if state in ("green", "unknown", ""):
            continue
        reading = _num(s.get("currentReading")) * (10 ** _num(s.get("unitModifier")))
        out.append({"name": str(s.get("name") or "?")[:120], "type": s.get("sensorType") or "",
                    "state": state, "reading": round(reading, 2), "unit": s.get("baseUnits") or "",
                    "label": str(get(s, "healthState.label") or "")})
    hw = D(health.get("hardwareStatusInfo"))
    for group, word in (("memoryStatusInfo", "Speicher"), ("cpuStatusInfo", "CPU"), ("storageStatusInfo", "Storage")):
        for s in L(hw.get(group)):
            state = str(get(s, "status.key") or "").lower()
            if state in ("green", "unknown", ""):
                continue
            out.append({"name": str(s.get("name") or "?")[:120], "type": word, "state": state,
                        "label": str(get(s, "status.label") or "")})
    return out[:50]


def shape_host(h: dict, cluster: Optional[str]) -> dict:
    summ, rt = D(h.get("summary")), D(h.get("runtime"))
    hw, qs, prod = D(summ.get("hardware")), D(summ.get("quickStats")), D(get(summ, "config.product"))
    state, raw = _host_state(h)
    mhz, cores = _num(hw.get("cpuMhz")), int(_num(hw.get("numCpuCores")))
    total_mhz = mhz * cores
    used_mhz = _num(qs.get("overallCpuUsage"))
    issues = []
    for i in L(h.get("configIssue")):
        text = str(D(i).get("fullFormattedMessage") or D(i).get("_type") or "").strip()
        if text:
            issues.append(text[:300])
    node = {"name": str(h.get("name") or h["_ref"]), "id": str(h["_ref"]), "state": state, "raw": raw,
            "cluster": cluster or None,
            "cpu": round(used_mhz * 100.0 / total_mhz, 2) if total_mhz and state == "online" else 0.0,
            "cpus": int(_num(hw.get("numCpuThreads"))) or cores, "cores": cores,
            "sockets": int(_num(hw.get("numCpuPkgs"))), "cpu_mhz": int(mhz), "cpu_used_mhz": int(used_mhz),
            "mem": int(_num(qs.get("overallMemoryUsage")) * 1024 * 1024) if state == "online" else 0,
            "maxmem": int(_num(hw.get("memorySize"))),
            "uptime": int(_num(qs.get("uptime"))) if state == "online" else 0,
            "version": str(prod.get("fullName") or ""), "build": str(prod.get("build") or ""),
            "cpu_model": str(hw.get("cpuModel") or "").strip(),
            "hardware": " ".join(x for x in (str(hw.get("vendor") or "").strip(), str(hw.get("model") or "").strip()) if x),
            "maintenance": _bool(rt.get("inMaintenanceMode")),
            "status": str(h.get("overallStatus") or ""), "sensors": _sensors(rt), "issues": issues[:20],
            "boot": _iso(rt.get("bootTime")), "cert_expires": cert_expiry(h.get("config.certificate"))}
    return node


def _snapshots(tree: Any) -> List[dict]:
    out = []
    for s in L(tree):
        s = D(s)
        out.append({"name": str(s.get("name") or "?"), "created": _iso(s.get("createTime")),
                    "kind": "mit RAM" if str(s.get("state") or "") == "poweredOn" else "",
                    "description": str(s.get("description") or "")[:200]})
        out += _snapshots(s.get("childSnapshotList"))
    return out


_VM_STATE = {"poweredOn": "running", "poweredOff": "stopped", "suspended": "saved"}
_BEAT = {"green": "ok", "yellow": "degraded", "red": "lost", "gray": ""}


def shape_vm(v: dict, hosts: Dict[str, dict], ds_names: Dict[str, str]) -> dict:
    summ, rt, guest = D(v.get("summary")), D(v.get("runtime")), D(v.get("guest"))
    cfg, qs, storage = D(summ.get("config")), D(summ.get("quickStats")), D(summ.get("storage"))
    power = str(rt.get("powerState") or get(summ, "runtime.powerState") or "")
    conn = str(rt.get("connectionState") or "connected")
    state = _VM_STATE.get(power, "unknown")
    raw = power or conn
    if conn == "inaccessible":
        state, raw = "critical", conn
    elif conn in ("orphaned", "invalid", "disconnected"):
        state, raw = "unknown", conn
    host = hosts.get(str(rt.get("host") or "")) or {}
    cpus = int(_num(cfg.get("numCpu")))
    per_core = _num(host.get("cpu_mhz"))
    running = state == "running"
    gdisks = []
    for d in L(guest.get("disk")):
        d = D(d)
        cap, free = int(_num(d.get("capacity"))), int(_num(d.get("freeSpace")))
        if cap > 0:
            gdisks.append({"name": str(d.get("diskPath") or "?"), "size": cap, "used": max(0, cap - free),
                           "type": "Gast"})
    nets = []
    for n in L(guest.get("net")):
        n = D(n)
        nets.append({"name": str(n.get("network") or n.get("deviceConfigId") or "?"), "mac": n.get("macAddress") or "",
                     "ips": [str(i) for i in L(n.get("ipAddress")) if i][:8],
                     "status": "verbunden" if _bool(n.get("connected")) else "getrennt"})
    committed, uncommitted = int(_num(storage.get("committed"))), int(_num(storage.get("uncommitted")))
    g = {"id": str(v["_ref"]), "name": str(v.get("name") or v["_ref"]), "node": host.get("name") or "",
         "type": "vm", "state": state, "raw_state": raw,
         "cpu": round(_num(qs.get("overallCpuUsage")) * 100.0 / (cpus * per_core), 2)
         if running and cpus and per_core else 0.0,
         "cpus": cpus, "cpu_mhz": int(_num(qs.get("overallCpuUsage"))) if running else 0,
         "mem": int(_num(qs.get("hostMemoryUsage")) * 1024 * 1024) if running else 0,
         "mem_active": int(_num(qs.get("guestMemoryUsage")) * 1024 * 1024) if running else 0,
         "maxmem": int(_num(cfg.get("memorySizeMB")) * 1024 * 1024),
         "disk": sum(d["used"] for d in gdisks), "maxdisk": sum(d["size"] for d in gdisks),
         "provisioned": committed + uncommitted, "committed": committed,
         "uptime": int(_num(qs.get("uptimeSeconds"))) if running else 0,
         "template": _bool(cfg.get("template")), "os": str(cfg.get("guestFullName") or guest.get("guestFullName") or ""),
         "ip": str(guest.get("ipAddress") or ""), "hostname": str(guest.get("hostName") or ""),
         "tools": {"running": str(guest.get("toolsRunningStatus") or "") == "guestToolsRunning",
                   "status": str(guest.get("toolsVersionStatus2") or guest.get("toolsStatus") or ""),
                   "version": str(guest.get("toolsVersion") or "")},
         "heartbeat": _BEAT.get(str(v.get("guestHeartbeatStatus") or ""), "") if running else "",
         "consolidate": _bool(rt.get("consolidationNeeded")),
         "ha": "geschützt" if _bool(get(rt, "dasVmProtection.dasProtected")) else None,
         "status": str(summ.get("overallStatus") or ""),
         "datastores": [ds_names.get(str(d), str(d)) for d in L(v.get("datastore"))],
         "checkpoints": sorted(_snapshots(get(v, "snapshot.rootSnapshotList")),
                               key=lambda c: c.get("created") or "", reverse=True),
         "disks": gdisks, "nets": nets}
    return g


def shape_datastore(d: dict, hosts: Dict[str, dict]) -> dict:
    summ = D(d.get("summary"))
    cap, free = int(_num(summ.get("capacity"))), int(_num(summ.get("freeSpace")))
    uncommitted = int(_num(summ.get("uncommitted")))
    mounts = [D(m) for m in L(d.get("host"))]
    names = sorted({(hosts.get(str(m.get("key"))) or {}).get("name") or str(m.get("key")) for m in mounts})
    shared = _bool(summ.get("multipleHostAccess")) or len(names) > 1
    accessible = _bool(summ.get("accessible")) if "accessible" in summ else True
    maint = str(summ.get("maintenanceMode") or "normal")
    state = "ok" if accessible else "offline"
    if accessible and maint not in ("normal", ""):
        state = "maintenance"
    return {"name": str(summ.get("name") or d.get("name") or d["_ref"]), "id": str(d["_ref"]),
            "node": "" if shared else (names[0] if names else ""), "type": str(summ.get("type") or ""),
            "state": state, "raw": "accessible" if accessible else "inaccessible", "shared": shared,
            "used": max(0, cap - free), "total": cap, "provisioned": max(0, cap - free) + uncommitted,
            "hosts": names, "status": str(d.get("overallStatus") or ""), "url": str(summ.get("url") or "")}


def shape_cluster(c: dict, hosts: Dict[str, dict]) -> dict:
    summ = D(c.get("summary"))
    members = [(hosts.get(str(h)) or {}).get("name") or str(h) for h in L(c.get("host"))]
    return {"name": str(c.get("name") or c["_ref"]), "id": str(c["_ref"]),
            "hosts": int(_num(summ.get("numHosts"))) or len(members),
            "effective_hosts": int(_num(summ.get("numEffectiveHosts"))),
            "ha": _bool(c.get("configuration.dasConfig.enabled")),
            "drs": _bool(c.get("configuration.drsConfig.enabled")),
            "drs_mode": str(c.get("configuration.drsConfig.defaultVmBehavior") or ""),
            "status": str(c.get("overallStatus") or ""), "members": sorted(members),
            "cpu_mhz": int(_num(summ.get("totalCpu"))), "maxmem": int(_num(summ.get("totalMemory")))}


def _mask(key: Any) -> str:
    text = str(key or "")
    return ("…" + text[-5:]) if len(text) > 5 else text


def shape_licenses(rows: Any) -> List[dict]:
    out = []
    for lic in L(rows):
        lic = D(lic)
        props = {str(D(p).get("key")): D(p).get("value") for p in L(lic.get("properties"))}
        expires = _iso(props.get("expirationDate"))
        hours = props.get("expirationHours")
        if expires is None and isinstance(hours, (int, float)) and hours > 0:
            expires = (datetime.utcnow() + timedelta(hours=float(hours))).isoformat(timespec="seconds") + "Z"
        out.append({"name": str(lic.get("name") or ""), "edition": str(lic.get("editionKey") or ""),
                    "key": _mask(lic.get("licenseKey")), "total": int(_num(lic.get("total"))),
                    "used": int(_num(lic.get("used"))), "unit": str(lic.get("costUnit") or ""),
                    "expires": expires})
    return out


def shape_alarms(states: Any, names: Dict[str, dict], entity_names: Dict[str, Tuple[str, str]]) -> List[dict]:
    out, seen = [], set()
    for a in L(states):
        a = D(a)
        status = str(a.get("overallStatus") or "").lower()
        if status not in ("red", "yellow"):
            continue
        alarm, entity = str(a.get("alarm") or ""), str(a.get("entity") or "")
        if (alarm, entity) in seen:
            continue
        seen.add((alarm, entity))
        info = names.get(alarm) or {}
        ename, etype = entity_names.get(entity) or (entity, getattr(a.get("entity"), "type", ""))
        out.append({"alarm": alarm, "entity": entity, "entity_name": ename, "entity_type": etype,
                    "name": info.get("name") or alarm, "system": info.get("system") or "",
                    "status": status, "time": _iso(a.get("time")), "acknowledged": _bool(a.get("acknowledged"))})
    out.sort(key=lambda x: (x["status"] != "red", x["time"] or ""), reverse=False)
    return out[:200]


def _event(e: Any, level: str) -> dict:
    e = D(e)
    return {"time": _iso(e.get("createdTime")), "level": level,
            "source": str(get(e, "vm.name") or get(e, "host.name") or get(e, "datastore.name") or e.get("_type") or ""),
            "id": int(_num(e.get("key"))), "type": str(e.get("eventTypeId") or e.get("_type") or ""),
            "message": str(e.get("fullFormattedMessage") or e.get("_type") or "")[:500],
            "user": str(e.get("userName") or "")}


# Gewöhnliche Vorgänge, die ältere Server (und der Simulator) trotz Kategorie mitliefern
_INFO_EVENTS = {"UserLoginSessionEvent", "UserLogoutSessionEvent", "SessionTerminatedEvent", "TaskEvent",
                "AlarmStatusChangedEvent", "VmPoweredOnEvent", "VmStartingEvent", "VmPoweredOffEvent"}


async def _events(c: VimClient, since: datetime) -> List[dict]:
    em = c.content.get("eventManager")
    if not em:
        return []
    out = []
    for category, level in (("error", "error"), ("warning", "warning")):
        got = await c.call("QueryEvents", em,
                           f"<filter><time><beginTime>{since.isoformat(timespec='seconds')}Z</beginTime></time>"
                           f"<category>{category}</category></filter>")
        out += [_event(e, level) for e in L(got) if D(e).get("_type") not in _INFO_EVENTS]
    out.sort(key=lambda e: e.get("time") or "", reverse=True)
    return out[:MAX_EVENTS]


async def _perf(c: VimClient, entities: List[Ref]) -> Dict[str, Dict[str, float]]:
    """Echtzeitwerte (letzte 20 s) je Host/VM: Byte/s."""
    pm = c.content.get("perfManager")
    if not pm or not entities:
        return {}
    rows = await c.properties([pm], ["perfCounter"])
    ids: Dict[int, str] = {}
    for info in L((rows[0] if rows else {}).get("perfCounter")):
        info = D(info)
        name = f"{get(info, 'groupInfo.key')}.{get(info, 'nameInfo.key')}.{info.get('rollupType')}"
        if name in PERF_COUNTERS:
            ids[int(_num(info.get("key")))] = PERF_COUNTERS[name]
    if not ids:
        return {}
    metrics = "".join(f"<metricId><counterId>{k}</counterId><instance></instance></metricId>" for k in ids)
    out: Dict[str, Dict[str, float]] = {}
    for i in range(0, len(entities), 100):
        specs = "".join(f"<querySpec>{_ref('entity', e)}<maxSample>1</maxSample>{metrics}"
                        f"<intervalId>20</intervalId><format>normal</format></querySpec>"
                        for e in entities[i:i + 100])
        for em in L(await c.call("QueryPerf", pm, specs)):
            em = D(em)
            vals: Dict[str, float] = {}
            for series in L(em.get("value")):
                series = D(series)
                key = ids.get(int(_num(get(series, "id.counterId"))))
                data = [x for x in L(series.get("value")) if _num(x, -1) >= 0]
                if key and data:
                    vals[f"{key}_bps"] = round(_num(data[-1]) * 1024.0, 1)       # KBps → Byte/s
            if vals:
                out[str(em.get("entity"))] = vals
    return out


async def _appliance(c: VimClient, username: str, password: str) -> Optional[dict]:
    """Zustand der vCenter-Appliance über die REST-API (7.x: /api, 6.5/6.7: /rest)."""
    assert c.http is not None
    auth = "Basic " + base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    for new in (True, False):
        session_url = c.base + ("/api/session" if new else "/rest/com/vmware/cis/session")
        try:
            r = await c.http.post(session_url, headers={"Authorization": auth})
        except httpx.HTTPError:
            return None
        if r.status_code in (404, 405):
            continue
        if r.status_code >= 400:
            return {"error": f"REST-Anmeldung: HTTP {r.status_code}"}
        try:
            body = r.json()
        except ValueError:
            return None
        token = body if new else D(body).get("value")
        if not isinstance(token, str) or not token:
            return None
        hdr = {"vmware-api-session-id": token}
        health: Dict[str, str] = {}
        try:
            for part in APPLIANCE_PARTS:
                url = c.base + (f"/api/appliance/health/{part}" if new else f"/rest/appliance/health/{part}")
                try:
                    pr = await c.http.get(url, headers=hdr)
                except httpx.HTTPError:
                    continue
                if pr.status_code != 200:
                    continue
                try:
                    val = pr.json()
                except ValueError:
                    continue
                val = val if new else D(val).get("value")
                if isinstance(val, str) and val:
                    health[part] = val.lower()
        finally:
            try:
                await c.http.delete(session_url, headers=hdr)
            except httpx.HTTPError:
                pass
        return {"health": health}
    return None


async def collect(host: VmwHost, username: str, password: str, previous: Optional[dict] = None) -> dict:
    """Ein vCenter bzw. einen ESXi-Host vollständig lesen."""
    now = datetime.utcnow()
    errors: List[str] = []
    async with VimClient(host.url, verify=bool(host.verify_tls), via_agent=host.via_agent_id) as c:
        await c.login(username, password)

        async def opt(what: str, coro, default):
            try:
                return await coro
            except VmwError as exc:
                errors.append(f"{what}: {exc}"[:300])
                return default

        kinds = {"HostSystem": HOST_PATHS + HOST_OPTIONAL, "VirtualMachine": VM_PATHS,
                 "Datastore": DS_PATHS, "ClusterComputeResource": CLUSTER_PATHS}
        try:
            rows = await c.inventory(kinds)
        except VmwFault as exc:
            if exc.fault != "InvalidProperty":
                raise
            # ältere Version oder Simulator: ohne die Felder, die es nicht überall gibt
            errors.append(f"Bestand: {exc}")
            kinds = {"HostSystem": HOST_PATHS, "VirtualMachine": VM_PATHS, "Datastore": DS_PATHS,
                     "ClusterComputeResource": ["name", "summary", "overallStatus", "host"]}
            rows = await c.inventory(kinds)
        by_type: Dict[str, List[dict]] = {}
        for r in rows:
            by_type.setdefault(getattr(r["_ref"], "type", ""), []).append(r)

        clusters_raw = by_type.get("ClusterComputeResource", [])
        host_cluster = {}
        for cl in clusters_raw:
            for h in L(cl.get("host")):
                host_cluster[str(h)] = str(cl.get("name") or "")
        nodes_by_ref: Dict[str, dict] = {}
        for h in by_type.get("HostSystem", []):
            nodes_by_ref[str(h["_ref"])] = shape_host(h, host_cluster.get(str(h["_ref"])))
        ds_rows = by_type.get("Datastore", [])
        ds_names = {str(d["_ref"]): str(D(d.get("summary")).get("name") or d.get("name") or d["_ref"]) for d in ds_rows}
        guests = [shape_vm(v, nodes_by_ref, ds_names) for v in by_type.get("VirtualMachine", [])]
        storages = [shape_datastore(d, nodes_by_ref) for d in ds_rows]
        clusters = [shape_cluster(cl, nodes_by_ref) for cl in clusters_raw]

        # ausgelöste Alarme: der Wurzelordner kennt alle darunter
        root = c.content["rootFolder"]
        got = await opt("Alarme", c.properties([root], ["triggeredAlarmState"]), [])
        alarm_states = L((got[0] if got else {}).get("triggeredAlarmState"))
        alarm_refs: Dict[str, Ref] = {}
        for a in alarm_states:
            ref = D(a).get("alarm")
            if isinstance(ref, Ref) and ref:
                alarm_refs[str(ref)] = ref
        alarm_names: Dict[str, dict] = {}
        if alarm_refs:
            for row in await opt("Alarmnamen", c.properties(list(alarm_refs.values()), ["info.name", "info.systemName"]), []):
                alarm_names[str(row["_ref"])] = {"name": str(row.get("info.name") or ""),
                                                 "system": str(row.get("info.systemName") or "")}
        entity_names: Dict[str, Tuple[str, str]] = {}
        for r in rows:
            entity_names[str(r["_ref"])] = (str(r.get("name") or D(r.get("summary")).get("name") or r["_ref"]),
                                            getattr(r["_ref"], "type", ""))
        alarms = shape_alarms(alarm_states, alarm_names, entity_names)

        licenses: List[dict] = []
        lm = c.content.get("licenseManager")
        if lm:
            got = await opt("Lizenzen", c.properties([lm], ["licenses"]), [])
            licenses = shape_licenses((got[0] if got else {}).get("licenses"))

        events = await opt("Ereignisse", _events(c, now - timedelta(hours=24)), [])
        online_refs = [Ref(k, "HostSystem") for k, n in nodes_by_ref.items() if n["state"] == "online"]
        vm_refs = [Ref(g["id"], "VirtualMachine") for g in guests if g["state"] == "running" and not g["template"]]
        perf = await opt("Leistung", _perf(c, online_refs + vm_refs), {})
        appliance = await _appliance(c, username, password) if c.is_vcenter else None
        about = dict(c.about)

    for ref, node in nodes_by_ref.items():
        node.update((perf or {}).get(ref) or {})
    for g in guests:
        g.update((perf or {}).get(g["id"]) or {})
    nodes = sorted(nodes_by_ref.values(), key=lambda n: (n.get("cluster") or "", n["name"].lower()))
    guests.sort(key=lambda g: (g["node"], g["name"].lower()))
    storages.sort(key=lambda s: (s["node"], s["name"].lower()))
    kind = "vcenter" if about.get("apiType") == "VirtualCenter" else "esxi"
    return {
        "platform": "vmware", "kind": kind, "collected_at": now.isoformat(timespec="seconds") + "Z",
        "name": host.name, "url": base_url(host.url),
        "version": str(about.get("fullName") or ""), "release": str(about.get("version") or ""),
        "build": str(about.get("build") or ""), "api": str(about.get("apiVersion") or ""),
        "instance": str(about.get("instanceUuid") or ""),
        "cluster": clusters[0]["name"] if len(clusters) == 1 else None, "quorate": None,
        "clusters": clusters, "nodes": nodes, "guests": guests, "storages": storages,
        "alarms": alarms, "licenses": licenses, "appliance": appliance,
        "events": events, "errors": errors[:20], "unread": [],
        "disks": [], "pools": [], "replication": [], "ha": [], "backups": {}, "tasks_failed": [], "switches": [],
    }


async def probe(url: str, *, verify: bool = False, via_agent: Optional[int] = None,
                username: str = "", password: str = "") -> dict:
    """Verbindung prüfen: was antwortet dort, geht die Anmeldung?"""
    async with VimClient(url, verify=verify, via_agent=via_agent, timeout=20.0) as c:
        about = dict(c.about)
        ok = None
        if username:
            await c.login(username, password)
            ok = True
    return {"kind": "vcenter" if about.get("apiType") == "VirtualCenter" else "esxi",
            "product": str(about.get("fullName") or about.get("name") or ""),
            "version": str(about.get("version") or ""), "api": str(about.get("apiVersion") or ""),
            "login": ok, "url": base_url(url)}
