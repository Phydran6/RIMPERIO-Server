# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - RMM-Kern: Schema, Schwellen, Alarme (quittierbar),
#               Erinnerungen, Offline-Wächter
# ==============================================================================
"""
Fernwartung über den RIMPERIO-Agent.

Ein Gerät ist eine Zeile in `agents` — dieselbe, in der auch seine Logs hängen.
Meldet sich der RMM-Agent an, wird ein Gerät mit gleichem Hostnamen
weiterverwendet statt ein zweites anzulegen.

**Ausgeschaltet ist nicht ausgefallen.** Ein Arbeitsplatz wird abends
ausgeschaltet oder legt sich schlafen – das ist kein Alarm wert. Der Agent
meldet sich davor ab (`/api/rmm/agent/goodbye`). Je Gerät gilt eine Rolle
(automatisch aus dem Betriebssystem, je Gerät umstellbar):

* **server**       – meldet, wenn er ohne Abmeldung verstummt (nach
                     `offline_after`), und wenn er sich abgemeldet hat, aber
                     nach `reboot_grace_minutes` nicht zurück ist.
* **workstation**  – Ausschalten/Ruhezustand ist normal: nie ein Alarm.
                     Verstummt er ohne Abmeldung (Absturz, Strom, Netz),
                     nur nach `workstation_offline_hours` (0 = nie).
* **never**        – meldet nie.

Alarme landen in `rmm_alerts` (sichtbar in der Oberfläche) und gehen
zusätzlich über das allgemeine Meldesystem (alerts.py: Mail, Telegram,
Webhook/n8n) hinaus — dort lässt sich je Ereignisart ein- und ausschalten,
was gemeldet wird.

**Quittieren.** Ein Alarm ist *aktiv*, solange der Zustand besteht. Quittieren
heißt „gesehen, ich kümmere mich“ (wer, wann, Notiz): Der Alarm bleibt
sichtbar, bis der Zustand behoben ist, erinnert aber nicht mehr. Unquittierte
kritische Alarme erinnern alle `remind_hours` Stunden erneut. Wird ein Alarm
schlimmer (Warnung → kritisch), ist die Quittung hinfällig und er geht neu
raus. Ein kritischer Alarm, der sich von selbst erledigt hat, bleibt *offen*,
bis ihn jemand quittiert — ein RAID, das kurz ausgefallen war, verschwindet
nicht still.
"""

import asyncio
import hashlib
import logging
import secrets
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import alerts, journal, modules, noisefilter, schema
from .database import Base, async_session, engine
from .models import AGENT_SLIM, RMM_TABLES, Agent, RmmAlert, Setting

logger = logging.getLogger("rimperio.rmm")

CHECKIN_INTERVAL = 60                       # Sekunden zwischen zwei Check-ins
TELEMETRY_RETENTION_DAYS = 14
SWEEP_SECONDS = 60
THRESHOLD_KEY = "rmm_thresholds"
DEFAULT_THRESHOLDS = {"cpu_percent": 90.0, "mem_percent": 90.0,
                      "disk_percent": 90.0, "offline_after": 300,
                      # Server nach Abmeldung (Neustart, Updates): so lange Ruhe
                      "reboot_grace_minutes": 30,
                      # Arbeitsplatz ohne Abmeldung verstummt: erst dann melden (0 = nie)
                      "workstation_offline_hours": 0,
                      # Unquittierte kritische Alarme erneut melden (0 = nie)
                      "remind_hours": 12}

SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}

OFFLINE_MODES = ("auto", "server", "workstation", "never")
GOODBYE_REASONS = {"shutdown": "heruntergefahren", "sleep": "Ruhezustand",
                   "stop": "Agent-Dienst gestoppt"}
# Ein Check-in, der sich mit der Abmeldung überkreuzt, hebt sie nicht auf.
GOODBYE_SLACK = timedelta(seconds=30)

# Neue Spalten an `agents` — idempotent, für bestehende Installationen.
_AGENT_COLUMNS = [
    "agent_uid VARCHAR(64)", "rmm_token_hash VARCHAR(64)", "site VARCHAR(128)",
    "description VARCHAR(255)", "os VARCHAR(128)", "platform VARCHAR(32)",
    "arch VARCHAR(32)", "agent_version VARCHAR(64)", "public_ip VARCHAR(64)",
    "enrolled_at TIMESTAMP", "rmm_last_seen TIMESTAMP", "boot_time TIMESTAMP",
    "last_cpu DOUBLE PRECISION", "last_mem DOUBLE PRECISION",
    "last_disk DOUBLE PRECISION", "inventory JSON",
    # Patchmanagement (app/patchmgmt.py)
    "patch_scan_queued_at TIMESTAMP", "maintenance_until TIMESTAMP",
    "docker_inventory JSON", "docker_scanned_at TIMESTAMP",
    # Ausschalten statt Ausfall
    "goodbye_at TIMESTAMP", "goodbye_reason VARCHAR(16)", "offline_alert VARCHAR(16)",
    # RAID (app/raid.py)
    "raid JSON", "raid_at TIMESTAMP",
    # Hardware-Zustand (app/hwhealth.py)
    "hwhealth JSON", "hwhealth_at TIMESTAMP",
    # Schwachstellen (app/vulns.py)
    "vulns JSON", "vulns_at TIMESTAMP",
]

# Neue Spalten an `rmm_alerts` — Quittieren, Erinnerungen, Zusatzangaben.
_ALERT_COLUMNS = [
    "subject VARCHAR(255)", "acknowledged_at TIMESTAMP", "acknowledged_by VARCHAR(128)",
    "ack_note VARCHAR(512)", "updated_at TIMESTAMP", "notified_at TIMESTAMP",
    "resolved_by VARCHAR(128)", "detail JSON",
]


async def ensure_schema() -> None:
    """Legt die RMM-Tabellen an und erweitert `agents`. Wirft nie."""
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=RMM_TABLES))
            await schema.add_columns(conn, "agents", _AGENT_COLUMNS)
            await schema.add_columns(conn, "rmm_alerts", _ALERT_COLUMNS)
            # RAID-Alarme tragen den Namen des Verbunds in der Art (früher 32 Zeichen)
            await schema.set_type(conn, "rmm_alerts", "kind", "character varying(128)")
            await conn.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS ix_agents_agent_uid ON agents (agent_uid)")
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_agents_rmm_token_hash ON agents (rmm_token_hash)")
        logger.info("RMM-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("RMM-Schema nicht angelegt: %s", exc)


# --- Token ---------------------------------------------------------------------

def new_agent_token() -> tuple[str, str]:
    """(Klartext, SHA-256). Der Klartext geht genau einmal an den Agent."""
    token = "rma_" + secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_uid() -> str:
    return secrets.token_hex(16)


# --- Einstellungen -------------------------------------------------------------

async def get_thresholds(db: AsyncSession) -> dict:
    row = (await db.execute(select(Setting).where(Setting.key == THRESHOLD_KEY))).scalar_one_or_none()
    out = dict(DEFAULT_THRESHOLDS)
    if row is not None and isinstance(row.value, dict):
        out.update({k: v for k, v in row.value.items() if k in out})
    return out


async def set_thresholds(db: AsyncSession, values: dict) -> dict:
    merged = {**DEFAULT_THRESHOLDS, **{k: v for k, v in values.items() if k in DEFAULT_THRESHOLDS}}
    row = (await db.execute(select(Setting).where(Setting.key == THRESHOLD_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=THRESHOLD_KEY, value=merged,
                       description="RMM: Alarmschwellen und Offline-Grenze"))
    else:
        row.value = merged
    await db.commit()
    return merged


# --- Logs über den RIMPERIO-Agent -------------------------------------------------
# Der Agent liest die Logs seines Rechners selbst (Linux: journald, Windows:
# Ereignisprotokoll) und schickt sie an /api/rmm/agent/logs - ein Agent für
# alles, kein zweiter Dienst und kein zweiter Schlüssel. Der Check-in sagt ihm,
# ob und ab welcher Stufe. Je Gerät abschaltbar über extra_data["agent_logs"]
# = "off" (etwa, wenn das Gerät seine Logs schon per Syslog schickt).
LOGS_KEY = "rmm_agent_logs"
LOG_LEVELS = ("debug", "info", "notice", "warning", "error", "critical")
DEFAULT_LOGS = {"enabled": True, "min_level": "info"}


async def get_log_shipping(db: AsyncSession) -> dict:
    row = (await db.execute(select(Setting).where(Setting.key == LOGS_KEY))).scalar_one_or_none()
    out = dict(DEFAULT_LOGS)
    if row is not None and isinstance(row.value, dict):
        out.update({k: v for k, v in row.value.items() if k in out})
    if out.get("min_level") not in LOG_LEVELS:
        out["min_level"] = DEFAULT_LOGS["min_level"]
    out["enabled"] = bool(out.get("enabled"))
    return out


async def set_log_shipping(db: AsyncSession, values: dict) -> dict:
    merged = {**await get_log_shipping(db), **{k: v for k, v in values.items() if k in DEFAULT_LOGS}}
    if merged.get("min_level") not in LOG_LEVELS:
        merged["min_level"] = DEFAULT_LOGS["min_level"]
    merged["enabled"] = bool(merged.get("enabled"))
    row = (await db.execute(select(Setting).where(Setting.key == LOGS_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=LOGS_KEY, value=merged,
                       description="RMM: Logs über den RIMPERIO-Agent (an/aus, Mindeststufe)"))
    else:
        row.value = merged
    await db.commit()
    return merged


def logs_for_agent(agent, shipping: dict) -> dict:
    """Was der Check-in dem Agent zu Logs sagt."""
    extra = agent.extra_data if isinstance(agent.extra_data, dict) else {}
    enabled = modules.active("logs") and shipping["enabled"] and str(extra.get("agent_logs") or "").lower() != "off"
    # noise: der Agent laesst bekannte Routine selbst weg (ab 0.64.0) - was gar
    # nicht erst uebertragen wird, kostet nirgends etwas.
    return {"enabled": enabled, "min_level": shipping["min_level"], "noise": noisefilter.for_agent()}


# --- Status ---------------------------------------------------------------------

def iso(dt: Optional[datetime]) -> Optional[str]:
    """UTC-Zeitpunkt eindeutig als ISO mit 'Z' (die DB speichert ohne Zone)."""
    return dt.isoformat(timespec="seconds") + "Z" if dt else None




def is_online(agent: Agent, offline_after: int) -> bool:
    seen = agent.rmm_last_seen
    return bool(seen) and (datetime.utcnow() - seen) <= timedelta(seconds=offline_after)


def device_role(agent: Agent) -> str:
    """Arbeitsplatz oder Server - aus dem Betriebssystem geraten."""
    platform = (agent.platform or "").lower()
    os_name = (agent.os or "").lower()
    if platform == "windows":
        return "server" if "server" in os_name else "workstation"
    if platform == "darwin":
        return "workstation"
    return "server"


def offline_mode(agent: Agent) -> str:
    """Was beim Verstummen gilt: server | workstation | never."""
    mode = (agent.offline_alert or "auto").lower()
    return device_role(agent) if mode not in OFFLINE_MODES or mode == "auto" else mode


def said_goodbye(agent: Agent) -> bool:
    """Hat sich der Agent abgemeldet und seitdem nicht wieder eingecheckt?"""
    bye, seen = agent.goodbye_at, agent.rmm_last_seen
    return bool(bye) and (seen is None or bye >= seen - GOODBYE_SLACK)


def power_state(agent: Agent, offline_after: int) -> str:
    """online | off (abgemeldet: ausgeschaltet/schläft) | offline (verstummt)."""
    if is_online(agent, offline_after):
        return "online"
    return "off" if said_goodbye(agent) else "offline"


def _span(seconds: float) -> str:
    seconds = int(seconds)
    if seconds >= 7200 and seconds % 3600 == 0:
        return f"{seconds // 3600} h"
    if seconds >= 120:
        return f"{seconds // 60} min"
    return f"{seconds} s"


def offline_alarm(agent: Agent, th: dict, now: Optional[datetime] = None) -> Optional[tuple]:
    """(Schwere, Text), wenn das Schweigen dieses Geräts ein Alarm ist - sonst None."""
    now = now or datetime.utcnow()
    offline_after = int(th["offline_after"])
    if is_online(agent, offline_after):
        return None
    mode = offline_mode(agent)
    if mode == "never":
        return None
    seen = agent.rmm_last_seen or agent.enrolled_at
    if seen is None:
        return None
    if said_goodbye(agent):
        if mode == "workstation":
            return None                  # ausgeschaltet oder schläft: ganz normal
        grace = max(int(th.get("reboot_grace_minutes") or 0) * 60, offline_after)
        if now - agent.goodbye_at <= timedelta(seconds=grace):
            return None                  # Neustart läuft noch
        why = GOODBYE_REASONS.get(agent.goodbye_reason or "", "abgemeldet")
        return ("critical", f"{agent.hostname}: hat sich abgemeldet ({why}) und ist seit "
                            f"über {_span(grace)} nicht zurück.")
    if mode == "workstation":
        hours = int(th.get("workstation_offline_hours") or 0)
        if hours <= 0 or now - seen <= timedelta(hours=hours):
            return None
        return ("warning", f"{agent.hostname}: seit über {hours} h kein Lebenszeichen, ohne sich "
                           f"abzumelden (Absturz, Stromausfall oder Netz weg?).")
    return ("critical", f"{agent.hostname}: seit über {_span(offline_after)} kein Lebenszeichen, "
                        f"ohne sich abzumelden (Absturz, Stromausfall oder Netz weg?).")


def agent_public(agent: Agent, th, detail: bool = False) -> dict:
    """Für die Oberfläche. `th` sind die Schwellen (oder nur offline_after)."""
    if not isinstance(th, dict):
        th = {**DEFAULT_THRESHOLDS, "offline_after": int(th)}
    offline_after = int(th["offline_after"])
    state = power_state(agent, offline_after)
    out = {
        "id": agent.id, "agent_uid": agent.agent_uid, "hostname": agent.hostname,
        "site": agent.site or "Standard", "description": agent.description or "",
        "os": agent.os or "", "platform": agent.platform or "", "arch": agent.arch or "",
        "version": agent.agent_version or "", "public_ip": agent.public_ip,
        "local_ip": agent.ip_address, "enrolled_at": iso(agent.enrolled_at),
        "last_seen": iso(agent.rmm_last_seen), "last_cpu": agent.last_cpu,
        "last_mem": agent.last_mem, "last_disk": agent.last_disk,
        "online": state == "online",
        # Ausgeschaltet ist nicht ausgefallen
        "power_state": state, "role": device_role(agent),
        "offline_alert": agent.offline_alert or "auto", "offline_mode": offline_mode(agent),
        "goodbye_at": iso(agent.goodbye_at) if state == "off" else None,
        "goodbye_reason": agent.goodbye_reason if state == "off" else None,
        # Weg, aber so gewollt (kein Alarm): gehört nicht auf die To-do-Liste
        "offline_expected": state != "online" and offline_alarm(agent, th) is None,
        # RAID: schlechtester Zustand und Anzahl Verbünde (app/raid.py)
        "raid": (agent.raid or {}).get("summary") if isinstance(agent.raid, dict) else None,
        # Hardware: schlechtester Zustand (app/hwhealth.py)
        "hardware": (agent.hwhealth or {}).get("summary") if isinstance(agent.hwhealth, dict) else None,
        # Schwachstellen: Zählung je Schwere, Zustand, Kennzahl (app/vulns.py)
        "vulns": (agent.vulns or {}).get("summary") if isinstance(agent.vulns, dict) else None,
    }
    if detail:
        out["boot_time"] = iso(agent.boot_time)
        out["inventory"] = agent.inventory
    return out


# --- Alarme --------------------------------------------------------------------

_EVENT_FOR_KIND = {"offline": "rmm_offline", "cpu": "rmm_threshold",
                   "mem": "rmm_threshold", "disk": "rmm_threshold"}


def _event(kind: str) -> str:
    if kind.startswith("hv:"):
        return "rmm_hypervisor"
    if kind.startswith("raid"):
        return "rmm_raid"
    if kind.startswith("hw:"):
        return "rmm_hardware"
    if kind.startswith("vuln:"):
        return "rmm_security"
    if kind.startswith("mdm:"):
        return "mdm_problem"
    return "rmm_check" if kind.startswith("check:") else _EVENT_FOR_KIND.get(kind, "rmm_check")


def alert_category(kind: str, agent_id: Optional[int] = 1) -> str:
    """Grobe Einordnung für Filter und Anzeige."""
    if kind.startswith("hv:"):
        return "hypervisor"
    if kind.startswith("raid"):
        return "raid"
    if kind.startswith("check:"):
        return "check"
    if kind in ("cpu", "mem", "disk"):
        return "threshold"
    if kind == "offline":
        return "offline"
    if kind.startswith("hw:"):
        return "hardware"
    if kind.startswith("vuln"):
        return "security"
    if kind.startswith("mdm:"):
        return "mdm"
    return "snmp" if agent_id is None else "other"


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds >= 2 * 86400:
        return f"{seconds // 86400} Tagen"
    if seconds >= 7200:
        return f"{seconds // 3600} h"
    return f"{max(1, seconds // 60)} min"


def is_open(a: RmmAlert) -> bool:
    """Braucht noch jemanden: aktiv, oder kritisch gewesen und nie quittiert."""
    return bool(a.active) or (a.acknowledged_at is None and a.severity == "critical")


async def _active(db: AsyncSession, agent_id: Optional[int], kind: str) -> Optional[RmmAlert]:
    return (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id == agent_id, RmmAlert.kind == kind, RmmAlert.active.is_(True)
    ).order_by(RmmAlert.id.desc()).limit(1))).scalar_one_or_none()


def _agent_detail(agent: Agent, kind: str, severity: str, extra: Optional[dict] = None) -> dict:
    return {"agent_uid": agent.agent_uid, "hostname": agent.hostname, "kind": kind,
            "severity": severity, "link": f"/rmm/agents/{agent.agent_uid}", **(extra or {})}


async def raise_alert(db: AsyncSession, agent: Agent, kind: str, severity: str, message: str,
                      detail: Optional[dict] = None, escalate: bool = False) -> None:
    """Alarm setzen bzw. fortschreiben. Gemeldet wird beim ersten Auftreten und
    wenn er schlimmer wird - dann gilt eine Quittung nicht mehr. `escalate`:
    schlimmer geworden, auch wenn die Schwere gleich bleibt (RAID: noch eine
    Platte weg)."""
    kind, message = kind[:128], message[:512]
    now = datetime.utcnow()
    existing = await _active(db, agent.id, kind)
    level = "critical" if severity == "critical" else "warning"
    if existing is not None:
        worse = escalate or SEVERITY_RANK.get(severity, 1) > SEVERITY_RANK.get(existing.severity or "warning", 1)
        if existing.message != message or existing.severity != severity:
            existing.updated_at = now
        existing.message, existing.severity = message, severity
        if detail is not None:
            existing.detail = detail
        if worse:
            existing.acknowledged_at = existing.acknowledged_by = existing.ack_note = None
            existing.notified_at = now
            alerts.forget(f"rmm:{agent.id}:{kind}")
            await alerts.dispatch(_event(kind), f"RIMPERIO: {agent.hostname}",
                                  f"Verschlechtert: {message}", level=level,
                                  key=f"rmm:{agent.id}:{kind}",
                                  detail=_agent_detail(agent, kind, severity, {"alert_id": existing.id}))
        return
    alert = RmmAlert(agent_id=agent.id, kind=kind, severity=severity, message=message,
                     detail=detail, notified_at=now, updated_at=now)
    db.add(alert)
    await alerts.dispatch(_event(kind), f"RIMPERIO: {agent.hostname}", message, level=level,
                          key=f"rmm:{agent.id}:{kind}",
                          detail=_agent_detail(agent, kind, severity))


async def resolve_alert(db: AsyncSession, agent: Agent, kind: str, quiet: bool = False) -> None:
    """Alarm beenden. `quiet`: ohne Entwarnung (der Zustand ist nicht behoben,
    er ist nur kein Alarm mehr - etwa ein Arbeitsplatz, der aus sein darf)."""
    existing = await _active(db, agent.id, kind[:128])
    if existing is None:
        return
    existing.active = False
    existing.resolved_at = datetime.utcnow()
    alerts.forget(f"rmm:{agent.id}:{kind[:128]}")
    if quiet:
        # Kein echtes Problem gewesen: nichts mehr offen lassen
        if existing.acknowledged_at is None:
            existing.acknowledged_at, existing.acknowledged_by = existing.resolved_at, "system"
        return
    await alerts.dispatch("recovered", f"RIMPERIO: {agent.hostname}",
                          f"Behoben: {existing.message}", level="info",
                          key=f"rmm:{agent.id}:{kind[:128]}:ok",
                          detail={"agent_uid": agent.agent_uid, "hostname": agent.hostname,
                                  "link": f"/rmm/agents/{agent.agent_uid}"})


def acknowledge(a: RmmAlert, user: str, note: Optional[str] = None) -> None:
    a.acknowledged_at = datetime.utcnow()
    a.acknowledged_by = (user or "")[:128]
    if note is not None:
        a.ack_note = note.strip()[:512] or None


def reminder_due(a: RmmAlert, hours: float, now: Optional[datetime] = None) -> bool:
    """Unquittierter, aktiver kritischer Alarm, seit `hours` nicht gemeldet?"""
    if hours <= 0 or not a.active or a.acknowledged_at is not None or a.severity != "critical":
        return False
    last = a.notified_at or a.created_at
    now = now or datetime.utcnow()
    return last is not None and now - last >= timedelta(hours=hours)


async def remind_unacknowledged(db: AsyncSession, hours: float) -> int:
    """Erinnert an aktive, kritische, unquittierte Alarme. Liefert die Anzahl."""
    if hours <= 0:
        return 0
    rows = (await db.execute(
        select(RmmAlert, Agent.hostname, Agent.agent_uid)
        .join(Agent, Agent.id == RmmAlert.agent_id, isouter=True)
        .where(RmmAlert.active.is_(True), RmmAlert.acknowledged_at.is_(None),
               RmmAlert.severity == "critical"))).all()
    now, sent = datetime.utcnow(), 0
    for a, hostname, uid in rows:
        if not reminder_due(a, hours, now):
            continue
        since = _duration((now - a.created_at).total_seconds()) if a.created_at else "?"
        name = hostname or a.subject or "?"
        a.notified_at = now
        sent += 1
        event = _event(a.kind) if a.agent_id or a.kind.startswith("hv:") else "snmp_alert"
        await alerts.dispatch(event, f"RIMPERIO: {name}",
                              f"Erinnerung – seit {since} offen und nicht quittiert: {a.message}",
                              level="critical", key=f"rmm-remind:{a.id}",
                              detail={"hostname": name, "kind": a.kind, "alert_id": a.id,
                                      "link": f"/rmm/agents/{uid}" if uid else
                                      (a.detail or {}).get("link") or "/rmm/alerts"})
    return sent


async def evaluate_thresholds(db: AsyncSession, agent: Agent, cpu: float, mem: float,
                              disk: float, th: dict) -> None:
    for kind, value, label in (("cpu", cpu, "CPU"), ("mem", mem, "RAM"), ("disk", disk, "Platte")):
        limit = float(th[f"{kind}_percent"])
        if value >= limit:
            await raise_alert(db, agent, kind, "warning",
                              f"{agent.hostname}: {label} bei {value:.0f} % (Schwelle {limit:.0f} %)")
        else:
            await resolve_alert(db, agent, kind)


# --- Hintergrund ---------------------------------------------------------------

async def sweep_once() -> None:
    """Offline-Alarme pflegen und alte Telemetrie aufräumen."""
    from .models import Telemetry
    from sqlalchemy import delete
    async with async_session() as db:
        th = await get_thresholds(db)
        # Ohne RMM keine Offline-Alarme; Erinnerungen und Aufraeumen laufen weiter
        # (Alarme gibt es auch vom MDM).
        rows = [] if not modules.active("rmm") else (await db.execute(
            select(Agent).where(Agent.agent_uid.is_not(None)).options(*AGENT_SLIM))).scalars().all()
        now = datetime.utcnow()
        for agent in rows:
            if is_online(agent, th["offline_after"]):
                await resolve_alert(db, agent, "offline")
            elif agent.maintenance_until and agent.maintenance_until > now:
                continue                     # Patch-Lauf mit Neustart: kein Offline-Alarm
            else:
                due = offline_alarm(agent, th, now)
                if due is not None:
                    await raise_alert(db, agent, "offline", *due)
                else:
                    # Ausgeschaltet oder (nicht mehr) überwacht: still beenden
                    await resolve_alert(db, agent, "offline", quiet=True)
        try:
            await remind_unacknowledged(db, float(th.get("remind_hours") or 0))
        except Exception as exc:                                    # defensiv
            logger.warning("Erinnerungen: %s", exc)
        cutoff = datetime.utcnow() - timedelta(days=TELEMETRY_RETENTION_DAYS)
        await db.execute(delete(Telemetry).where(Telemetry.ts < cutoff))
        await db.commit()


async def sweep_loop() -> None:
    while True:
        try:
            await sweep_once()
        except Exception as exc:                                    # defensiv
            logger.warning("RMM-Wächter: %s", exc)
        await asyncio.sleep(SWEEP_SECONDS)


def record(event: str, message: str, actor: str = "system", target: str = "", **detail) -> None:
    """Eintrag ins Systemtagebuch (Kategorie rmm), ohne zu warten."""
    journal.fire(category="rmm", event=event, message=message, actor=actor,
                 target=target, detail=detail or {})
