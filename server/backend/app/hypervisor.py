# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Hypervisor-Überwachung (Proxmox VE, VMware, Hyper-V): ein
#               gemeinsames Datenmodell, Auswertung, Alarme, Verlauf, Takt
# ==============================================================================
"""
Hypervisor-Überwachung.

Alle Hypervisoren kommen in dieselbe Form („Bericht“), egal woher:

* **Proxmox VE** fragt der Server selbst über die API ab (app/hvpve.py) –
  mit dem API-Token, das beim Anbinden ohnehin gespeichert wurde. Kein Agent
  auf den Knoten nötig. Takt: alle 5 Minuten (einstellbar).
* **VMware vCenter/ESXi** fragt der Server über die vSphere-API ab
  (app/hvvmw.py) - mit einem Lesekonto, direkt oder über einen Agent am
  Standort. Takt wie bei Proxmox.
* **Hyper-V** meldet der RIMPERIO-Agent auf dem Hyper-V-Host alle 5 Minuten
  mit dem Check-in (agent/internal/core/hyperv.go).

Ein Bericht enthält Knoten (CPU, RAM, Laufzeit, Version, Zertifikat), alle
Gäste (Zustand, CPU, RAM, Platten, Netz, Laufzeit, Takt-Signal, Replikation,
Prüfpunkte/Snapshots, HA), Speicher (Belegung, Zustand), bei Proxmox dazu
physische Platten (SMART, Verschleiß), ZFS-Pools, Replikationsjobs,
HA-Dienste und Sicherungen, bei VMware Sensoren, vCenter-Alarme, Lizenzen,
Cluster (HA, DRS), Appliance-Zustand und Ereignisse, bei Hyper-V Switches und
die Fehler der Hyper-V-Ereignisprotokolle.

Daraus werden **Alarme** (quittierbar, über Mail, Telegram, n8n und die App;
Ereignis ``rmm_hypervisor``):

* kritisch – Knoten offline, Cluster ohne Quorum, Hyper-V-Dienst steht, VM
  ohne Zugriff auf ihren Speicher, Speicher offline oder fast voll, Platte
  laut SMART defekt, ZFS-Pool eingeschränkt, HA-Fehler, Replikation kritisch,
  Zertifikat abgelaufen, Proxmox/VMware mehrfach nicht erreichbar,
  Hardware-Sensor rot, vCenter-Alarm rot, Lizenz abgelaufen,
* Warnung – Gast läuft nicht mehr (lief beim letzten Mal), Gast angehalten,
  Gast reagiert nicht (Takt-Signal verloren), Speicher über der Warnschwelle,
  Knoten-RAM knapp, SSD verschlissen, Replikation mit Fehlern, alter
  Prüfpunkt/Snapshot, Sicherung (vzdump) fehlgeschlagen, Zertifikat läuft ab,
  Sensor gelb, vCenter-Alarm gelb, VM-Platten müssen konsolidiert werden,
  Lizenz läuft ab, vCenter-Appliance meldet ein Problem.

Alarme eines Hyper-V-Hosts hängen am Rechner (``hv:<schlüssel>``), die eines
Proxmox- bzw. VMware-Hosts haben keinen Rechner (``hv:pve<id>:<schlüssel>``,
``hv:vmw<id>:<schlüssel>``, Betreff = Name des Hosts).

**Verlauf** (``hv_samples``): CPU, RAM, Platte und – bei Proxmox und VMware –
Netz- und Plattenraten je Knoten, Gast und Speicher, 14 Tage.
"""

from __future__ import annotations

import asyncio
import re
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import alerts, rmm
from .database import Base, async_session, engine
from .models import Agent, HvSample, HvState, PveHost, RmmAlert, Setting, VmwHost

logger = logging.getLogger("rimperio.hypervisor")

SETTINGS_KEY = "hypervisor_monitor"
DEFAULTS: Dict[str, Any] = {
    "interval": 300,          # Proxmox/VMware: Sekunden zwischen zwei Abfragen
    "storage_warn": 85,       # Speicher: Warnung ab … % belegt
    "storage_crit": 95,       # … kritisch ab
    "mem_warn": 95,           # Knoten-RAM: Warnung ab … %
    "checkpoint_days": 7,     # Prüfpunkt/Snapshot älter als … Tage (0 = aus)
    "guest_down": True,       # Gast lief und läuft nicht mehr: melden
    "cert_days": 14,          # Zertifikat läuft in weniger als … Tagen ab
    "wearout_warn": 10,       # SSD: Warnung ab … % Restlebensdauer
    "pve_smart": False,       # Proxmox: SMART je Platte mit abfragen (ruft dort smartctl auf)
    "unreachable_after": 3,   # Proxmox/VMware: nach … Fehlversuchen in Folge melden
    "license_days": 30,       # VMware: Lizenz läuft in weniger als … Tagen ab
    "vcenter_alarms": True,   # VMware: ausgelöste vCenter-Alarme übernehmen
}
_LIMITS = {"interval": (60, 3600), "storage_warn": (50, 99), "storage_crit": (51, 100), "mem_warn": (50, 100),
           "checkpoint_days": (0, 365), "cert_days": (0, 90), "wearout_warn": (0, 50), "unreachable_after": (1, 20),
           "license_days": (0, 180)}

SAMPLE_RETENTION_DAYS = 14
STALE_AFTER = timedelta(minutes=20)
MAX_GUESTS = 2000
MAX_REPORT_BYTES = 4 * 1024 * 1024
TICK_SECONDS = 60

# vCenter-Standardalarme, die RIMPERIO ohnehin selbst prüft (Datastore-Füllstand,
# Host nicht erreichbar, Konsolidierung): sie erscheinen in der Alarmliste, lösen
# aber keinen zweiten Alarm aus.
DUPLICATE_ALARMS = {"alarm.DatastoreDiskUsageAlarm", "alarm.HostConnectionStateAlarm",
                    "alarm.HostConnectivityAlarm", "alarm.VmConsolidationNeededAlarm"}

PLATFORM_LABEL = {"proxmox": "Proxmox VE", "hyperv": "Hyper-V", "vmware": "VMware vSphere"}
KIND_LABEL = {"vcenter": "VMware vCenter", "esxi": "VMware ESXi"}
GUEST_STATES = ("running", "stopped", "paused", "saved", "starting", "stopping", "critical", "unknown")
_BAD_HEALTH_OK = ("PASSED", "OK", "", "UNKNOWN")
APPLIANCE_LABEL = {"system": "Gesamtzustand", "storage": "Speicherplatz", "mem": "Arbeitsspeicher",
                   "swap": "Auslagerung", "load": "Last", "database-storage": "Datenbank-Speicher",
                   "applmgmt": "Dienste", "software-packages": "Updates"}
UNREACHABLE_SCOPE = ["node", "guest", "storage", "disk", "pool", "repl", "backup", "cert", "quorum", "sensor",
                     "alarm", "license", "vcsa"]


# =============================================================================
# Einstellungen
# =============================================================================
def clean_settings(values: dict) -> dict:
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        if key not in (values or {}):
            continue
        raw = values[key]
        if isinstance(default, bool):
            out[key] = bool(raw)
            continue
        try:
            num = int(float(raw))
        except (TypeError, ValueError):
            continue
        lo, hi = _LIMITS[key]
        out[key] = max(lo, min(hi, num))
    if out["storage_crit"] <= out["storage_warn"]:
        out["storage_crit"] = min(100, out["storage_warn"] + 1)
    return out


async def get_settings(db: AsyncSession) -> dict:
    row = (await db.execute(select(Setting).where(Setting.key == SETTINGS_KEY))).scalar_one_or_none()
    return clean_settings(row.value if row is not None and isinstance(row.value, dict) else {})


async def set_settings(db: AsyncSession, values: dict) -> dict:
    merged = clean_settings({**(await get_settings(db)), **(values or {})})
    row = (await db.execute(select(Setting).where(Setting.key == SETTINGS_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=SETTINGS_KEY, value=merged, description="Hypervisor-Überwachung: Takt und Schwellen"))
    else:
        row.value = merged
    await db.commit()
    return merged


# =============================================================================
# Hilfen
# =============================================================================
def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_time(value: Any) -> Optional[datetime]:
    """ISO-8601 (auch mit Z oder Offset) oder Unix-Zeit → naive UTC-Zeit."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.utcfromtimestamp(float(value))
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # PowerShell liefert 7 Nachkommastellen - Python versteht höchstens 6.
    if "." in text:
        head, _, tail = text.partition(".")
        digits = re.match(r"\d*", tail).group(0)
        rest = tail[len(digits):]
        text = f"{head}.{digits[:6]}{rest}" if digits else head + rest
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def _pct(used: Any, total: Any) -> Optional[float]:
    t = _num(total)
    if t <= 0:
        return None
    return max(0.0, min(100.0, _num(used) * 100.0 / t))


def _gb(value: Any) -> str:
    v = _num(value)
    if v >= 1024 ** 4:
        return f"{v / 1024 ** 4:.1f} TB"
    return f"{v / 1024 ** 3:.0f} GB"


def _list(report: dict, key: str) -> List[dict]:
    return [x for x in (report.get(key) or []) if isinstance(x, dict)]


def guest_label(report: dict, g: dict) -> str:
    kind = "Container" if g.get("type") == "lxc" else "VM"
    name = g.get("name") or g.get("id") or "?"
    if report.get("platform") == "proxmox" and g.get("vmid") not in (None, ""):
        return f"{kind} {name} ({g.get('vmid')})"
    return f"{kind} {name}"


def _first_up(report: dict) -> str:
    up = sorted((n.get("name") or "").lower() for n in _list(report, "nodes") if n.get("state") == "online")
    return up[0] if up else ""


def clean_report(raw: dict) -> dict:
    """Bericht des Agents in Form bringen (Listen statt null, Grenzen)."""
    report = dict(raw or {})
    report["platform"] = report.get("platform") or "hyperv"
    for key in ("nodes", "guests", "storages", "switches", "events", "disks", "pools", "replication",
                "ha", "tasks_failed", "errors"):
        val = report.get(key)
        report[key] = list(val) if isinstance(val, list) else []
    report["guests"] = [g for g in report["guests"] if isinstance(g, dict)][:MAX_GUESTS]
    for g in report["guests"]:
        g["id"] = str(g.get("id") or g.get("name") or "")[:64]
        if g.get("state") not in GUEST_STATES:
            g["state"] = "unknown"
        for key in ("checkpoints", "disks", "nets"):
            if not isinstance(g.get(key), list):
                g[key] = []
    report["events"] = report["events"][:50]
    return report


# =============================================================================
# Auswertung
# =============================================================================
Finding = Tuple[str, str, dict]


def evaluate(report: dict, known: Optional[dict], st: dict, *, reporter: Optional[str] = None,
             now: Optional[datetime] = None) -> Tuple[Dict[str, Finding], dict, List[str]]:
    """Was gemeldet werden muss.

    Liefert (findings, known, uncovered):
      findings:  Schlüssel → (Schwere, Text, Zusatz)
      known:     Gedächtnis für den nächsten Bericht (lief, läuft nicht mehr seit)
      uncovered: Schlüssel-Anfänge, über die dieser Bericht nichts aussagt
                 (Knoten nicht gelesen) - deren Alarme bleiben, wie sie sind.

    `reporter`: Hyper-V-Cluster - jeder Knoten meldet die anderen. Einen
    ausgefallenen Knoten meldet nur der erste laufende (nach Namen), sonst
    käme derselbe Alarm von jedem Knoten.
    """
    now = now or datetime.utcnow()
    name = report.get("name") or "Hypervisor"
    platform = report.get("platform") or ""
    known = dict(known or {})
    was_running = set(known.get("running") or [])
    down: Dict[str, str] = dict(known.get("down") or {})
    findings: Dict[str, Finding] = {}
    uncovered: List[str] = []
    snap_word = "Prüfpunkt" if platform == "hyperv" else "Snapshot"

    def add(key: str, severity: str, text: str, **extra) -> None:
        findings[key[:110]] = (severity, f"{name}: {text}"[:512], extra)

    # --- Dienst, Cluster, Knoten ---------------------------------------------
    service = (report.get("service") or "").lower()
    if platform == "hyperv" and service and service != "running":
        add("service", "critical", f"Hyper-V-Verwaltungsdienst (vmms) läuft nicht ({report.get('service')}) – "
                                   f"VMs lassen sich nicht verwalten.")
    if report.get("quorate") is False:
        add("quorum", "critical", f"Cluster {report.get('cluster') or ''} hat kein Quorum – "
                                  f"Gäste lassen sich nicht starten, HA greift nicht.".replace("  ", " "))
    first_up = _first_up(report)
    offline_nodes = set()
    for n in _list(report, "nodes"):
        node = n.get("name") or "?"
        state = n.get("state") or "unknown"
        if state == "offline":
            offline_nodes.add(node)
            if reporter is None or reporter.lower() == first_up:
                add(f"node:{node}", "critical", f"Knoten {node} ist offline.", node=node)
            continue
        if state != "online":
            continue
        mem = _pct(n.get("mem"), n.get("maxmem"))
        if mem is not None and mem >= st["mem_warn"]:
            add(f"node:{node}:mem", "warning", f"Knoten {node}: Arbeitsspeicher bei {mem:.0f} % "
                                                f"({_gb(n.get('mem'))} von {_gb(n.get('maxmem'))}).", node=node)
        expires = _parse_time(n.get("cert_expires"))
        if expires is not None and st["cert_days"] > 0:
            days = (expires - now).total_seconds() / 86400
            if days < 0:
                add(f"cert:{node}", "critical", f"Knoten {node}: Zertifikat ist abgelaufen "
                                                f"({expires:%d.%m.%Y}) – Browser und API melden Fehler.", node=node)
            elif days < st["cert_days"]:
                add(f"cert:{node}", "warning", f"Knoten {node}: Zertifikat läuft in {max(1, int(days))} Tag(en) ab "
                                               f"({expires:%d.%m.%Y}).", node=node)
        for sensor in _list(n, "sensors"):
            sev = "critical" if sensor.get("state") == "red" else "warning" if sensor.get("state") == "yellow" else ""
            if not sev:
                continue
            what = sensor.get("name") or "?"
            kind = f" ({sensor.get('type')})" if sensor.get("type") else ""
            add(f"sensor:{node}:{what}"[:110], sev, f"Knoten {node}: Hardware {what}{kind} meldet "
                                                   f"{'Fehler' if sev == 'critical' else 'Warnung'}"
                                                   + (f" – {sensor.get('label')}" if sensor.get("label") else "") + ".",
                node=node)
    unread = set(report.get("unread") or []) | offline_nodes
    for node in unread:
        uncovered += [f"disk:{node}:", f"pool:{node}:", f"cert:{node}", f"repl:{node}:", f"node:{node}:mem",
                      f"sensor:{node}:"]
    expires = _parse_time(report.get("cert_expires"))
    if expires is not None and st["cert_days"] > 0:
        days = (expires - now).total_seconds() / 86400
        if days < 0:
            add("cert:server", "critical", f"Zertifikat der Weboberfläche ist abgelaufen ({expires:%d.%m.%Y}).")
        elif days < st["cert_days"]:
            add("cert:server", "warning", f"Zertifikat der Weboberfläche läuft in {max(1, int(days))} Tag(en) ab "
                                          f"({expires:%d.%m.%Y}).")

    # --- Gäste -----------------------------------------------------------------
    present, running = set(), set()
    for g in _list(report, "guests"):
        gid = str(g.get("id") or "")
        if not gid or g.get("template"):
            continue
        present.add(gid)
        label = guest_label(report, g)
        state = g.get("state") or "unknown"
        detail = {"guest": gid, "node": g.get("node")}
        if state == "running":
            running.add(gid)
            down.pop(gid, None)
        elif st["guest_down"] and gid in was_running and state in ("stopped", "saved"):
            down.setdefault(gid, now.isoformat(timespec="seconds"))
        if state == "critical":
            add(f"guest:{gid}:state", "critical", f"{label} hat keinen Zugriff mehr auf ihren Speicher "
                                                  f"(Zustand {g.get('raw_state') or state}).", **detail)
        elif state == "paused":
            add(f"guest:{gid}:state", "warning", f"{label} ist angehalten (pausiert) – oft ein voller Speicher.",
                **detail)
        if gid in down and state != "running":
            since = _parse_time(down[gid])
            when = f" seit {since:%d.%m. %H:%M} UTC" if since else ""
            add(f"guest:{gid}:down", "warning", f"{label} läuft nicht mehr{when} (Zustand: "
                                                f"{g.get('raw_state') or state}).", **detail)
        beat = g.get("heartbeat") or ""
        if state == "running" and beat in ("lost", "error"):
            what = "reagiert nicht mehr (Takt-Signal verloren)" if beat == "lost" else \
                "meldet einen Fehler im Gast (Takt-Signal: Anwendungen kritisch)"
            add(f"guest:{gid}:heartbeat", "warning", f"{label} {what}.", **detail)
        repl = g.get("replication") if isinstance(g.get("replication"), dict) else None
        if repl and repl.get("health") in ("warning", "critical"):
            sev = "critical" if repl["health"] == "critical" else "warning"
            last = _parse_time(repl.get("last"))
            add(f"guest:{gid}:repl", sev, f"{label}: Replikation {'kritisch' if sev == 'critical' else 'mit Warnung'} "
                                          f"({repl.get('state') or '?'}"
                                          + (f", zuletzt {last:%d.%m. %H:%M} UTC" if last else "") + ").", **detail)
        if g.get("consolidate"):
            add(f"guest:{gid}:consolidate", "warning", f"{label}: Platten müssen konsolidiert werden – "
                                                       f"Snapshot-Dateien wachsen weiter (Snapshots → Konsolidieren).",
                **detail)
        ha = g.get("ha")
        if isinstance(ha, str) and ha in ("error", "fence", "recovery"):
            add(f"guest:{gid}:ha", "critical", f"{label}: HA-Zustand „{ha}“ – der Cluster bekommt den Gast "
                                               f"nicht in Gang.", **detail)
        if st["checkpoint_days"] > 0:
            dated = [(c, _parse_time(c.get("created"))) for c in (g.get("checkpoints") or []) if isinstance(c, dict)]
            dated = [(c, t) for c, t in dated if t is not None]
            if dated:
                oldest, when = min(dated, key=lambda x: x[1])
                age = (now - when).total_seconds() / 86400
                if age >= st["checkpoint_days"]:
                    add(f"guest:{gid}:checkpoint", "warning",
                        f"{label}: {snap_word} „{oldest.get('name') or '?'}“ ist {int(age)} Tage alt – "
                        f"alte {snap_word}e kosten Platz und Leistung.", **detail)
    down = {k: v for k, v in down.items() if k in present}

    # --- Speicher --------------------------------------------------------------
    for s in _list(report, "storages"):
        sname = s.get("name") or "?"
        node = s.get("node") or ""
        if node and node in offline_nodes:
            continue
        if platform == "hyperv" and not s.get("vms") and s.get("type") != "csv":
            continue                     # Systemplatte & Co. prüft der Agent ohnehin (Schwellen)
        key = f"storage:{node}/{sname}" if node and not s.get("shared") else f"storage:{sname}"
        where = f" auf {node}" if node and not s.get("shared") else ""
        state = s.get("state") or "unknown"
        if state == "offline":
            add(key, "critical", f"Speicher {sname}{where} ist offline.", storage=sname, node=node)
            continue
        if state == "unknown":
            add(key, "warning", f"Speicher {sname}{where} ist nicht erreichbar.", storage=sname, node=node)
            continue
        pct = _pct(s.get("used"), s.get("total"))
        if pct is None:
            continue
        free = _gb(max(0.0, _num(s.get("total")) - _num(s.get("used"))))
        if pct >= st["storage_crit"]:
            add(key, "critical", f"Speicher {sname}{where} ist zu {pct:.0f} % voll (frei {free}) – "
                                 f"Gäste bleiben stehen, wenn er vollläuft.", storage=sname, node=node)
        elif pct >= st["storage_warn"]:
            add(key, "warning", f"Speicher {sname}{where} ist zu {pct:.0f} % belegt (frei {free}).",
                storage=sname, node=node)

    # --- Platten, Pools, Replikation, HA, Sicherungen (Proxmox) ---------------
    if platform == "proxmox" and report.get("smart") is False:
        uncovered.append("disk:")        # SMART nicht abgefragt: keine falsche Entwarnung
    for d in _list(report, "disks"):
        node, dev = d.get("node") or "?", d.get("dev") or "?"
        health = str(d.get("health") or "").upper()
        what = " ".join(x for x in (dev, d.get("model") or "") if x)
        if health not in _BAD_HEALTH_OK:
            add(f"disk:{node}:{dev}", "critical", f"Knoten {node}: Platte {what} meldet SMART „{health}“ – "
                                                  f"bald tauschen.", node=node)
            continue
        wear = d.get("wearout")
        if isinstance(wear, (int, float)) and st["wearout_warn"] > 0 and wear <= st["wearout_warn"]:
            add(f"disk:{node}:{dev}", "warning", f"Knoten {node}: SSD {what} ist verschlissen "
                                                 f"(Restlebensdauer {wear:.0f} %).", node=node)
    for p in _list(report, "pools"):
        node, pool = p.get("node") or "?", p.get("name") or "?"
        health = str(p.get("health") or "").upper()
        if health and health != "ONLINE":
            add(f"pool:{node}:{pool}", "critical", f"Knoten {node}: ZFS-Pool {pool} ist {health}.", node=node)
    for r in _list(report, "replication"):
        fails = int(_num(r.get("fail_count")))
        if fails <= 0 and not r.get("error"):
            continue
        node = r.get("source") or r.get("node") or "?"
        sev = "critical" if fails >= 3 else "warning"
        err = str(r.get("error") or "").strip()
        add(f"repl:{node}:{r.get('id') or '?'}", sev,
            f"Replikation {r.get('id') or '?'} ({node} → {r.get('target') or '?'}) schlägt fehl"
            + (f" ({fails}× in Folge)" if fails else "") + (f": {err[:200]}" if err else "."), node=node)
    for node, b in (report.get("backups") or {}).items():
        if isinstance(b, dict) and b.get("ok") is False:
            when = _parse_time(b.get("end"))
            add(f"backup:{node}", "warning", f"Sicherung (vzdump) auf {node} fehlgeschlagen"
                + (f" ({when:%d.%m. %H:%M} UTC)" if when else "") + f": {str(b.get('status') or '?')[:200]}",
                node=node, upid=b.get("upid"))

    # --- VMware: vCenter-Alarme, Lizenzen, Appliance --------------------------
    if st.get("vcenter_alarms", True):
        for a in _list(report, "alarms"):
            if a.get("acknowledged") or a.get("status") not in ("red", "yellow"):
                continue
            if a.get("system") in DUPLICATE_ALARMS:
                continue   # prüft RIMPERIO selbst (mit eigenen Schwellen) - nicht doppelt melden
            sev = "critical" if a["status"] == "red" else "warning"
            where = a.get("entity_name") or a.get("entity") or "?"
            add(f"alarm:{a.get('entity')}:{a.get('alarm')}", sev, f"vCenter-Alarm „{a.get('name') or '?'}“ an {where}.",
                entity=a.get("entity"), alarm=a.get("alarm"))
    for lic in _list(report, "licenses"):
        expires = _parse_time(lic.get("expires"))
        if expires is None or st.get("license_days", 30) <= 0:
            continue
        days = (expires - now).total_seconds() / 86400
        what = lic.get("name") or lic.get("edition") or "Lizenz"
        key = f"license:{lic.get('key') or what}"
        if days < 0:
            add(key, "critical", f"Lizenz „{what}“ ist abgelaufen ({expires:%d.%m.%Y}) – Hosts und VMs lassen sich "
                                 f"nicht mehr starten bzw. verbinden.")
        elif days < st.get("license_days", 30):
            add(key, "warning", f"Lizenz „{what}“ läuft in {max(1, int(days))} Tag(en) ab ({expires:%d.%m.%Y}).")
    health = (report.get("appliance") or {}).get("health") if isinstance(report.get("appliance"), dict) else None
    for part, color in (health or {}).items():
        if color in ("orange", "red"):
            add(f"vcsa:{part}", "critical", f"vCenter-Appliance: {APPLIANCE_LABEL.get(part, part)} meldet „{color}“.")
        elif color == "yellow":
            add(f"vcsa:{part}", "warning", f"vCenter-Appliance: {APPLIANCE_LABEL.get(part, part)} meldet „{color}“.")

    return findings, {"running": sorted(running), "down": down}, uncovered


# =============================================================================
# Alarme
# =============================================================================
def vmw_id(state: HvState) -> Optional[int]:
    src = state.source or ""
    return int(src[4:]) if src.startswith("vmw:") and src[4:].isdigit() else None


def alert_prefix(state: HvState) -> str:
    if state.agent_id:
        return "hv:"
    vid = vmw_id(state)
    return f"hv:vmw{vid}:" if vid is not None else f"hv:pve{state.pve_host_id}:"


def _link(state: HvState) -> str:
    return f"/rmm/hypervisors/{state.source}"


async def _active_subject(db: AsyncSession, kind: str) -> Optional[RmmAlert]:
    return (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id.is_(None), RmmAlert.kind == kind, RmmAlert.active.is_(True)
    ).order_by(RmmAlert.id.desc()).limit(1))).scalar_one_or_none()


async def _raise_subject(db: AsyncSession, state: HvState, kind: str, severity: str, message: str,
                         detail: dict) -> None:
    """Wie rmm.raise_alert, aber ohne Rechner (Proxmox-Host)."""
    now = datetime.utcnow()
    level = "critical" if severity == "critical" else "warning"
    info = {"hostname": state.name, "kind": kind, "severity": severity, "link": _link(state), **detail}
    existing = await _active_subject(db, kind)
    if existing is not None:
        worse = rmm.SEVERITY_RANK.get(severity, 1) > rmm.SEVERITY_RANK.get(existing.severity or "warning", 1)
        if existing.message != message or existing.severity != severity:
            existing.updated_at = now
        existing.message, existing.severity, existing.detail = message, severity, detail
        if worse:
            existing.acknowledged_at = existing.acknowledged_by = existing.ack_note = None
            existing.notified_at = now
            alerts.forget(kind)
            await alerts.dispatch("rmm_hypervisor", f"RIMPERIO: {state.name}", f"Verschlechtert: {message}",
                                  level=level, key=kind, detail={**info, "alert_id": existing.id})
        return
    db.add(RmmAlert(agent_id=None, kind=kind, subject=state.name[:255], severity=severity, message=message,
                    detail=detail, notified_at=now, updated_at=now))
    await alerts.dispatch("rmm_hypervisor", f"RIMPERIO: {state.name}", message, level=level, key=kind, detail=info)


async def _resolve_subject(db: AsyncSession, state: HvState, alert: RmmAlert, quiet: bool = False) -> None:
    alert.active, alert.resolved_at = False, datetime.utcnow()
    alerts.forget(alert.kind)
    if quiet:
        if alert.acknowledged_at is None:
            alert.acknowledged_at, alert.acknowledged_by = alert.resolved_at, "system"
        return
    await alerts.dispatch("recovered", f"RIMPERIO: {state.name}", f"Behoben: {alert.message}", level="info",
                          key=f"{alert.kind}:ok", detail={"hostname": state.name, "link": _link(state)})


async def active_alerts(db: AsyncSession, state: HvState) -> List[RmmAlert]:
    prefix = alert_prefix(state)
    q = select(RmmAlert).where(RmmAlert.active.is_(True), RmmAlert.kind.like(prefix + "%"))
    if state.agent_id:
        q = q.where(RmmAlert.agent_id == state.agent_id, ~RmmAlert.kind.like("hv:pve%"),
                    ~RmmAlert.kind.like("hv:vmw%"))
    else:
        q = q.where(RmmAlert.agent_id.is_(None))
    return list((await db.execute(q.order_by(RmmAlert.id))).scalars().all())


async def apply_findings(db: AsyncSession, state: HvState, findings: Dict[str, Finding],
                         uncovered: Iterable[str] = (), agent: Optional[Agent] = None) -> None:
    """Alarme setzen, fortschreiben und entwarnen."""
    prefix = alert_prefix(state)
    skip = tuple(prefix + u for u in uncovered)
    for key, (severity, text, extra) in findings.items():
        kind = (prefix + key)[:128]
        detail = {**extra, "hypervisor": state.source, "link": _link(state)}
        if agent is not None:
            await rmm.raise_alert(db, agent, kind, severity, text, detail=detail)
        else:
            await _raise_subject(db, state, kind, severity, text, detail)
    wanted = {(prefix + k)[:128] for k in findings}
    for a in await active_alerts(db, state):
        if a.kind in wanted or (skip and a.kind.startswith(skip)):
            continue
        if agent is not None:
            await rmm.resolve_alert(db, agent, a.kind)
        else:
            await _resolve_subject(db, state, a)


async def close_all(db: AsyncSession, state: HvState, quiet: bool = True) -> None:
    """Alle Alarme eines Hypervisors beenden (Host ausgeschaltet/entfernt)."""
    for a in await active_alerts(db, state):
        if state.agent_id:
            agent = await db.get(Agent, state.agent_id)
            if agent is not None:
                await rmm.resolve_alert(db, agent, a.kind, quiet=quiet)
                continue
        await _resolve_subject(db, state, a, quiet=quiet)


def forget(state: HvState, kind: str) -> bool:
    """Alarm „läuft nicht mehr“ von Hand geschlossen: den Gast nicht weiter melden."""
    prefix = alert_prefix(state)
    if not kind.startswith(prefix + "guest:") or not kind.endswith(":down"):
        return False
    gid = kind[len(prefix) + len("guest:"):-len(":down")]
    known = dict(state.known or {})
    down = dict(known.get("down") or {})
    if gid not in down:
        return False
    down.pop(gid)
    state.known = {**known, "down": down}
    return True


async def state_for_alert(db: AsyncSession, alert: RmmAlert) -> Optional[HvState]:
    """Der Hypervisor zu einem Alarm (für „von Hand schließen“)."""
    if not alert.kind.startswith("hv:"):
        return None
    if alert.agent_id and not alert.kind.startswith(("hv:pve", "hv:vmw")):
        return (await db.execute(select(HvState).where(HvState.source == f"agent:{alert.agent_id}"))).scalar_one_or_none()
    source = _subject_source(alert.kind)
    if source:
        return (await db.execute(select(HvState).where(HvState.source == source))).scalar_one_or_none()
    return None


def _subject_source(kind: str) -> Optional[str]:
    """``hv:pve3:…`` → ``pve:3``, ``hv:vmw2:…`` → ``vmw:2`` (Alarme ohne Rechner)."""
    head = kind.split(":", 2)[1] if kind.count(":") >= 2 else ""
    for tag in ("pve", "vmw"):
        if head.startswith(tag) and head[3:].isdigit():
            return f"{tag}:{int(head[3:])}"
    return None


# =============================================================================
# Verlauf
# =============================================================================
def samples_for(state_id: int, report: dict, ts: datetime) -> List[HvSample]:
    out: List[HvSample] = []

    def opt(value: Any) -> Optional[float]:
        return None if value is None else _num(value)

    for n in _list(report, "nodes"):
        if n.get("state") != "online" or (report.get("platform") == "hyperv" and not n.get("local")):
            continue
        out.append(HvSample(state_id=state_id, obj=f"node:{n.get('name')}"[:160], ts=ts, cpu=opt(n.get("cpu")),
                            mem=opt(n.get("mem")), maxmem=opt(n.get("maxmem")), disk=opt(n.get("disk")),
                            maxdisk=opt(n.get("maxdisk"))))
    for g in _list(report, "guests"):
        if g.get("template") or not g.get("id"):
            continue
        out.append(HvSample(state_id=state_id, obj=f"guest:{g['id']}"[:160], ts=ts, cpu=opt(g.get("cpu")),
                            mem=opt(g.get("mem")), maxmem=opt(g.get("maxmem")), disk=opt(g.get("disk")),
                            maxdisk=opt(g.get("maxdisk")), netin=opt(g.get("netin_bps")),
                            netout=opt(g.get("netout_bps")), diskread=opt(g.get("diskread_bps")),
                            diskwrite=opt(g.get("diskwrite_bps"))))
    for s in _list(report, "storages"):
        if not s.get("total"):
            continue
        node = "" if s.get("shared") else (s.get("node") or "")
        out.append(HvSample(state_id=state_id, obj=f"storage:{node}/{s.get('name')}"[:160], ts=ts,
                            disk=opt(s.get("used")), maxdisk=opt(s.get("total"))))
    return out


async def history(db: AsyncSession, state: HvState, obj: str, hours: int = 24, points: int = 288) -> dict:
    """Verlauf eines Objekts, auf höchstens `points` Punkte gemittelt."""
    hours = max(1, min(24 * SAMPLE_RETENTION_DAYS, int(hours)))
    since = datetime.utcnow() - timedelta(hours=hours)
    rows = (await db.execute(select(HvSample).where(
        HvSample.state_id == state.id, HvSample.obj == obj[:160], HvSample.ts >= since
    ).order_by(HvSample.ts))).scalars().all()
    fields = ("cpu", "mem", "maxmem", "disk", "maxdisk", "netin", "netout", "diskread", "diskwrite")
    step = max(1, -(-len(rows) // max(10, points)))
    out = []
    for i in range(0, len(rows), step):
        chunk = rows[i:i + step]
        point = {"ts": rmm.iso(chunk[-1].ts)}
        for f in fields:
            vals = [getattr(r, f) for r in chunk if getattr(r, f) is not None]
            point[f] = (sum(vals) / len(vals)) if vals else None
        out.append(point)
    return {"obj": obj, "hours": hours, "points": out}


# =============================================================================
# Speichern
# =============================================================================
async def _state(db: AsyncSession, source: str, **create) -> HvState:
    state = (await db.execute(select(HvState).where(HvState.source == source))).scalar_one_or_none()
    if state is None:
        state = HvState(source=source, known={}, fails=0, **create)
        db.add(state)
        await db.flush()
    return state


async def store(db: AsyncSession, state: HvState, report: dict, st: dict, *, agent: Optional[Agent] = None,
                reporter: Optional[str] = None) -> None:
    """Bericht auswerten, Alarme pflegen, Verlauf schreiben."""
    now = datetime.utcnow()
    findings, known, uncovered = evaluate(report, state.known, st, reporter=reporter, now=now)
    await apply_findings(db, state, findings, uncovered, agent=agent)
    state.report, state.known = report, known
    state.collected_at = state.updated_at = now
    state.fails, state.last_error = 0, None
    state.name = (report.get("name") or state.name or "")[:255]
    for s in samples_for(state.id, report, now):
        db.add(s)


async def ingest_agent(db: AsyncSession, agent: Agent, raw: dict) -> None:
    """Hyper-V-Bericht aus dem Check-in."""
    report = clean_report(raw)
    report["name"] = report.get("name") or agent.hostname
    state = await _state(db, f"agent:{agent.id}", platform=report["platform"], agent_id=agent.id,
                         tenant_id=agent.tenant_id, name=agent.hostname)
    state.tenant_id = agent.tenant_id
    st = await get_settings(db)
    await store(db, state, report, st, agent=agent, reporter=report["name"])


async def poll_pve(db: AsyncSession, host: PveHost, st: Optional[dict] = None) -> HvState:
    """Einen Proxmox-Host jetzt abfragen und auswerten."""
    from . import hvpve
    st = st or await get_settings(db)
    state = await _state(db, f"pve:{host.id}", platform="proxmox", pve_host_id=host.id,
                         tenant_id=host.tenant_id, name=host.name)
    state.tenant_id = host.tenant_id
    try:
        report = await hvpve.collect(host, state.report if isinstance(state.report, dict) else None,
                                     smart=bool(st.get("pve_smart")))
    except Exception as exc:                                        # PveError, Netz, Unerwartetes
        state.fails = int(state.fails or 0) + 1
        state.last_error = str(exc)[:1000] or exc.__class__.__name__
        state.updated_at = datetime.utcnow()
        if state.fails >= st["unreachable_after"]:
            await apply_findings(db, state, {"unreachable": (
                "critical", f"{host.name}: Proxmox seit {state.fails} Abfragen nicht erreichbar – {state.last_error}"[:512],
                {})}, uncovered=UNREACHABLE_SCOPE)
        await db.commit()
        return state
    await store(db, state, report, st)
    await db.commit()
    return state


async def poll_vmw(db: AsyncSession, host: VmwHost, st: Optional[dict] = None) -> HvState:
    """Ein vCenter bzw. einen ESXi-Host jetzt abfragen und auswerten."""
    from . import hvvmw, vault
    st = st or await get_settings(db)
    state = await _state(db, f"vmw:{host.id}", platform="vmware", tenant_id=host.tenant_id, name=host.name)
    state.tenant_id = host.tenant_id
    try:
        cred = await vault.get(db, host.secret_id)
        report = await hvvmw.collect(host, cred.get("username") or "", cred.get("password") or "",
                                     state.report if isinstance(state.report, dict) else None)
        report["cert_expires"] = await _server_cert(host)
    except Exception as exc:                                        # VmwError, Vault, Netz, Unerwartetes
        state.fails = int(state.fails or 0) + 1
        state.last_error = str(exc)[:1000] or exc.__class__.__name__
        state.updated_at = datetime.utcnow()
        row = await db.get(VmwHost, host.id)
        if row is not None:
            row.last_error = state.last_error
        if state.fails >= st["unreachable_after"]:
            await apply_findings(db, state, {"unreachable": (
                "critical", f"{host.name}: VMware seit {state.fails} Abfragen nicht erreichbar – {state.last_error}"[:512],
                {})}, uncovered=UNREACHABLE_SCOPE)
        await db.commit()
        return state
    await store(db, state, report, st)
    row = await db.get(VmwHost, host.id)
    if row is not None:
        row.kind, row.version = report.get("kind") or "", (report.get("version") or "")[:128]
        row.last_ok_at, row.last_error = datetime.utcnow(), None
    await db.commit()
    return state


async def _server_cert(host: VmwHost) -> Optional[str]:
    """Ablauf des Zertifikats der Weboberfläche (vCenter bzw. ESXi)."""
    from urllib.parse import urlsplit
    from . import hvvmw, nas
    try:
        parts = urlsplit(hvvmw.base_url(host.url))
        if parts.scheme != "https":
            return None
        cert = await nas.certificate(parts.hostname or "", parts.port or 443, host.via_agent_id)
    except Exception:                                               # defensiv: nur eine Zusatzangabe
        return None
    return (cert or {}).get("not_after")


async def ensure_schema() -> None:
    """Tabellen anlegen. Wirft nie.

    ``stored_secrets`` (Zugänge) mit: auf einer frischen Installation legt sie
    sonst erst app/nas.py nach uns an - und ``vmware_hosts`` zeigt darauf."""
    from .models import VAULT_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(
                c, tables=[*VAULT_TABLES, VmwHost.__table__, HvState.__table__, HvSample.__table__]))
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_hv_samples_state_obj_ts ON hv_samples (state_id, obj, ts)")
            await conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_hv_samples_ts ON hv_samples (ts)")
        logger.info("Hypervisor-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("Hypervisor-Schema nicht angelegt: %s", exc)


# =============================================================================
# Takt
# =============================================================================
_last_cleanup: Optional[datetime] = None


async def _poll_one(source: str, st: Optional[dict]) -> None:
    tag, _, raw_id = source.partition(":")
    async with async_session() as db:
        model = VmwHost if tag == "vmw" else PveHost
        host = await db.get(model, int(raw_id))
        if host is None or not host.enabled:
            return
        db.expunge(host)
        if tag == "vmw":
            await poll_vmw(db, host, st)
        else:
            await poll_pve(db, host, st)


async def tick() -> None:
    """Fällige Proxmox- und VMware-Hosts abfragen, Ausgeschaltetes aufräumen, Verlauf kürzen."""
    global _last_cleanup
    async with async_session() as db:
        st = await get_settings(db)
        hosts = [(f"pve:{h.id}", h) for h in (await db.execute(select(PveHost))).scalars().all()]
        hosts += [(f"vmw:{h.id}", h) for h in (await db.execute(select(VmwHost))).scalars().all()]
        states = {s.source: s for s in (await db.execute(select(HvState))).scalars().all()}
        now = datetime.utcnow()
        due = []
        for source, h in hosts:
            state = states.get(source)
            if not h.enabled:
                if state is not None:
                    await close_all(db, state)
                    await db.delete(state)
                continue
            last = state.updated_at if state is not None else None
            if last is None or (now - last).total_seconds() >= st["interval"] - 5:
                due.append(source)
        # Stände und Alarme von Hosts, die es nicht mehr gibt, still schließen
        live = {source for source, h in hosts if h.enabled}
        for source, state in states.items():
            if source.startswith("vmw:") and source not in live:
                await close_all(db, state)
                await db.delete(state)
        orphans = (await db.execute(select(RmmAlert).where(
            RmmAlert.agent_id.is_(None), RmmAlert.active.is_(True),
            RmmAlert.kind.like("hv:%")))).scalars().all()
        for a in orphans:
            source = _subject_source(a.kind)
            if source and source not in live:
                a.active, a.resolved_at = False, now
                if a.acknowledged_at is None:
                    a.acknowledged_at, a.acknowledged_by = now, "system"
        await db.commit()
    gate = asyncio.Semaphore(4)

    async def run(source: str) -> None:
        async with gate:
            try:
                await _poll_one(source, st)
            except Exception as exc:                                # defensiv: andere Hosts weiter
                logger.warning("Hypervisor-Überwachung %s: %s", source, exc)

    await asyncio.gather(*(run(h) for h in due))
    if _last_cleanup is None or datetime.utcnow() - _last_cleanup >= timedelta(hours=1):
        _last_cleanup = datetime.utcnow()
        async with async_session() as db:
            cutoff = datetime.utcnow() - timedelta(days=SAMPLE_RETENTION_DAYS)
            await db.execute(delete(HvSample).where(HvSample.ts < cutoff))
            await db.commit()


async def loop() -> None:
    from . import modules
    await asyncio.sleep(20)
    while True:
        await modules.wait_active("rmm")
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.warning("Hypervisor-Überwachung: %s", exc)
        await asyncio.sleep(TICK_SECONDS)


# =============================================================================
# Für die Oberfläche
# =============================================================================
def summary(state: HvState, problems: int = 0, link: Optional[dict] = None) -> dict:
    report = state.report if isinstance(state.report, dict) else {}
    nodes, guests, storages = _list(report, "nodes"), _list(report, "guests"), _list(report, "storages")
    guests = [g for g in guests if not g.get("template")]
    metered = [n for n in nodes if n.get("state") == "online" and n.get("maxmem")]
    cpus = sum(int(_num(n.get("cpus"))) for n in metered)
    cpu = (sum(_num(n.get("cpu")) * max(1, int(_num(n.get("cpus")))) for n in metered) / max(1, cpus)) \
        if metered else None
    stale = state.collected_at is None or datetime.utcnow() - state.collected_at > STALE_AFTER
    return {
        "key": state.source, "platform": state.platform,
        "platform_label": KIND_LABEL.get(report.get("kind") or "") or PLATFORM_LABEL.get(state.platform, state.platform),
        "kind": report.get("kind") or None,
        "name": state.name or report.get("name") or "", "cluster": report.get("cluster") or None,
        "quorate": report.get("quorate"), "version": report.get("version") or "",
        "collected_at": rmm.iso(state.collected_at), "stale": stale,
        "error": state.last_error, "fails": int(state.fails or 0),
        "nodes": len(nodes), "nodes_online": sum(1 for n in nodes if n.get("state") == "online"),
        "guests": len(guests), "running": sum(1 for g in guests if g.get("state") == "running"),
        "stopped": sum(1 for g in guests if g.get("state") in ("stopped", "saved")),
        "storages": len(storages), "cpu": cpu, "cpus": cpus,
        "mem": sum(int(_num(n.get("mem"))) for n in metered),
        "maxmem": sum(int(_num(n.get("maxmem"))) for n in metered),
        "problems": problems, **(link or {}),
    }


def alert_public(a: RmmAlert) -> dict:
    return {"id": a.id, "kind": a.kind, "severity": a.severity, "message": a.message,
            "created_at": rmm.iso(a.created_at), "acknowledged_at": rmm.iso(a.acknowledged_at),
            "acknowledged_by": a.acknowledged_by, "detail": a.detail or {}}


async def problem_counts(db: AsyncSession) -> Dict[str, int]:
    """Aktive Hypervisor-Alarme je Quelle (``agent:<id>`` / ``pve:<id>`` / ``vmw:<id>``)."""
    rows = (await db.execute(select(RmmAlert.agent_id, RmmAlert.kind).where(
        RmmAlert.active.is_(True), RmmAlert.kind.like("hv:%")))).all()
    out: Dict[str, int] = {}
    for agent_id, kind in rows:
        source = _subject_source(kind) if not agent_id else None
        if source:
            key = source
        elif agent_id:
            key = f"agent:{agent_id}"
        else:
            continue
        out[key] = out.get(key, 0) + 1
    return out

