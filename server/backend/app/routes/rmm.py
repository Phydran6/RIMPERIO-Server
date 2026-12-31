# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - RMM-API: Agent-Schnittstelle und Verwaltung
# ==============================================================================
"""
Zwei Router:

* ``agent_router`` (/api/rmm/agent/…) — spricht der RIMPERIO-Agent. Anmeldung
  mit einem Zugangsschlüssel (Generalschlüssel oder Einladung, wie bei den
  Log-Agents), danach mit seinem persönlichen Token.
* ``router`` (/api/rmm/…) — die Oberfläche. Lesen darf jeder angemeldete
  Benutzer, Eingriffe (Befehle, Skripte, Checks, Patches) nur Administratoren.
  Jeder Eingriff steht im Systemtagebuch.
"""

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import agentwake, background, cluster, dbserver, diskguard, gpopackage, hwhealth, hypervisor, live, vulns, logingest, modules, noisefilter, patchmgmt, raid, relay, rmm, snmpmon, sshharden, tenancy, tokens, vulnfix
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..family import engine as family
from ..limiter import client_ip
from ..schemas import LogIngestEntry
from ..models import (AGENT_SLIM, Agent, AgentToken, Check, CheckResult, Command, Log, PatchItem,
                      PatchReport, PatchRun, PveLink, RmmAlert, Script, Telemetry, User)

router = APIRouter(prefix="/api/rmm", tags=["RMM"])
agent_router = APIRouter(prefix="/api/rmm/agent", tags=["RMM-Agent"])

SHELLS = {"powershell", "cmd", "bash", "sh"}
CHECK_TYPES = {"cpu", "mem", "disk", "service", "port", "ping", "script"}
CHECK_STATUSES = {"pass", "fail", "warn", "unknown"}
# Obergrenze fuer eine Inventur. Ein echter Rechner liegt weit darunter; ohne
# Grenze koennte ein uebernommener Agent die Datenbank mit Muell fuellen.
logger = logging.getLogger("rimperio.rmm")
MAX_INVENTORY_BYTES = 4 * 1024 * 1024
MAX_RAID_BYTES = 512 * 1024


def _now() -> datetime:
    return datetime.utcnow()


def _naive(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


# ==============================================================================
# Schemas
# ==============================================================================

class EnrollIn(BaseModel):
    enroll_secret: str
    hostname: str
    os: str = ""
    platform: str = ""
    arch: str = ""
    version: str = ""
    local_ip: Optional[str] = None
    site: str = "Standard"
    description: str = ""


class DiskIn(BaseModel):
    mount: str
    percent: float = 0.0
    used_gb: float = 0.0
    total_gb: float = 0.0


class ProcIn(BaseModel):
    name: str
    cpu: float = 0.0
    mem: float = 0.0


class TelemetryIn(BaseModel):
    cpu_percent: float = 0.0
    mem_percent: float = 0.0
    mem_used_mb: float = 0.0
    mem_total_mb: float = 0.0
    uptime_seconds: int = 0
    boot_time: Optional[datetime] = None
    disk: List[DiskIn] = []
    top_procs: List[ProcIn] = []


class CheckinIn(BaseModel):
    version: Optional[str] = None
    local_ip: Optional[str] = None
    public_ip: Optional[str] = None
    telemetry: Optional[TelemetryIn] = None
    # Erster Check-in nach dem Start des Agents: Was vorher als "läuft" galt,
    # ist mit dem alten Prozess untergegangen.
    restarted: bool = False
    # RAID-Zustand (Agent ab 0.25.0, alle 5 Minuten) - app/raid.py
    raid: Optional[Dict[str, Any]] = None
    # Hardware-Zustand (Agent ab 0.27.0, alle 15 Minuten) - app/hwhealth.py
    hwhealth: Optional[Dict[str, Any]] = None
    # Hypervisor (Hyper-V; Agent ab 0.36.0, alle 5 Minuten) - app/hypervisor.py
    hypervisor: Optional[Dict[str, Any]] = None
    # Was der Rauschfilter im Agent weggelassen hat (ab 0.64.0) - app/noisefilter.py
    log_noise: Optional[Dict[str, Any]] = None
    # Kindersicherung (Agent ab 0.67.0): Benutzer und Minuten - app/family/engine.py
    family: Optional[Dict[str, Any]] = None


class ProgressIn(BaseModel):
    id: int
    offset: int = Field(default=0, ge=0)
    text: str = Field(default="", max_length=100_000)


class CommandResultIn(BaseModel):
    id: int
    status: str = "done"
    exit_code: Optional[int] = None
    stdout: Optional[str] = None
    stderr: Optional[str] = None


class CheckResultIn(BaseModel):
    check_id: int
    status: str = "unknown"
    value: str = ""
    output: Optional[str] = None


class AgentUpdate(BaseModel):
    site: Optional[str] = None
    description: Optional[str] = None
    # Offline-Meldung: auto (aus dem Betriebssystem) | server | workstation | never
    offline_alert: Optional[str] = Field(default=None, pattern="^(auto|server|workstation|never)$")


class GoodbyeIn(BaseModel):
    reason: str = "stop"


class CommandIn(BaseModel):
    shell: str = "powershell"
    command: str = Field(min_length=1)
    timeout: int = Field(default=300, ge=1, le=86400)


class ScriptIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    shell: str = "powershell"
    body: str = Field(min_length=1)
    default_timeout: int = Field(default=300, ge=1, le=86400)
    platform: str = "any"
    category: str = "Allgemein"


class CheckIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    type: str
    params: Dict[str, Any] = {}
    interval_sec: int = Field(default=300, ge=30, le=86400)
    scope_type: str = "global"
    scope_value: str = ""
    severity: str = "warning"
    enabled: bool = True


class ThresholdsIn(BaseModel):
    cpu_percent: float = Field(default=90, ge=1, le=100)
    mem_percent: float = Field(default=90, ge=1, le=100)
    disk_percent: float = Field(default=90, ge=1, le=100)
    offline_after: int = Field(default=300, ge=60, le=86400)
    reboot_grace_minutes: int = Field(default=30, ge=1, le=1440)
    workstation_offline_hours: int = Field(default=0, ge=0, le=720)
    remind_hours: int = Field(default=12, ge=0, le=720)


# ==============================================================================
# Ausgabe
# ==============================================================================

def _command(c: Command) -> dict:
    return {"id": c.id, "agent_id": c.agent_id, "shell": c.shell, "command": c.command,
            "timeout": c.timeout, "kind": c.kind, "source": c.source, "status": c.status,
            "created_by": c.created_by, "created_at": rmm.iso(c.created_at),
            "picked_at": rmm.iso(c.picked_at), "finished_at": rmm.iso(c.finished_at),
            "exit_code": c.exit_code, "stdout": c.stdout, "stderr": c.stderr}


def _script(s: Script) -> dict:
    return {"id": s.id, "name": s.name, "description": s.description, "shell": s.shell,
            "body": s.body, "default_timeout": s.default_timeout, "platform": s.platform,
            "category": s.category, "created_by": s.created_by,
            "created_at": rmm.iso(s.created_at), "updated_at": rmm.iso(s.updated_at)}


def _check(c: Check) -> dict:
    return {"id": c.id, "name": c.name, "type": c.type, "params": c.params or {},
            "interval_sec": c.interval_sec, "scope_type": c.scope_type,
            "scope_value": c.scope_value, "severity": c.severity, "enabled": c.enabled,
            "created_at": rmm.iso(c.created_at)}


def _alert(a: RmmAlert, hostname: str = "", agent_uid: Optional[str] = None) -> dict:
    return {"id": a.id, "agent_id": a.agent_id, "agent_uid": agent_uid, "hostname": hostname,
            "kind": a.kind, "category": rmm.alert_category(a.kind, a.agent_id),
            "severity": a.severity, "message": a.message, "active": a.active,
            "open": rmm.is_open(a),
            "acknowledged": a.acknowledged_at is not None,
            "acknowledged_at": rmm.iso(a.acknowledged_at), "acknowledged_by": a.acknowledged_by,
            "ack_note": a.ack_note, "resolved_by": a.resolved_by,
            "created_at": rmm.iso(a.created_at), "updated_at": rmm.iso(a.updated_at),
            "resolved_at": rmm.iso(a.resolved_at), "detail": a.detail or {}}


# ==============================================================================
# Entfernen
# ==============================================================================

_RMM_COLUMNS = ("agent_uid", "rmm_token_hash", "enrolled_at", "rmm_last_seen", "boot_time",
                "last_cpu", "last_mem", "last_disk", "inventory", "agent_version")


def _foreign_logs(agent_id: int):
    """Logzeilen des Geräts, die NICHT vom RIMPERIO-Agent selbst stammen
    (Syslog, früherer Log-Agent, Sammler). Nur sie halten ein Gerät nach dem
    Abmelden des Agents am Leben - die eigenen Logs des Agents gehören zu ihm
    und bleiben nach dem Löschen ohne Gerätebezug in der Suche (SET NULL)."""
    return (select(Log.id)
            .where(Log.agent_id == agent_id,
                   func.coalesce(Log.extra_data["ingested_via"].as_string(), "") != "agent")
            .limit(1))


async def _remove_rmm(db: AsyncSession, agent: Agent) -> bool:
    """Nimmt den RMM-Agent vom Gerät: Messwerte, Befehle, Check-Ergebnisse,
    Patch-Stand und Alarme gehen. Gehört dem Gerät sonst nichts (keine Logs,
    kein eigener Log-Agent-Schlüssel), verschwindet es ganz; sonst bleibt es
    mit seinen Logs unter Geräte stehen. Liefert True, wenn es ganz weg ist."""
    for model in (Telemetry, Command, CheckResult, PatchReport, RmmAlert, PatchItem, PatchRun,
                  PveLink):
        await db.execute(delete(model).where(model.agent_id == agent.id))
    has_logs = (await db.execute(_foreign_logs(agent.id))).first() is not None
    has_key = (await db.execute(
        select(AgentToken.id).where(AgentToken.agent_id == agent.id).limit(1))).first() is not None
    if has_logs or has_key:
        for col in _RMM_COLUMNS:
            setattr(agent, col, None)
    else:
        await db.delete(agent)
    await db.commit()
    return not (has_logs or has_key)


async def _uninstall_pending(db: AsyncSession) -> set:
    """Geräte, bei denen eine Deinstallation eingereiht ist oder gerade läuft."""
    return set((await db.execute(select(Command.agent_id).where(
        Command.kind == "uninstall", Command.status.in_(("pending", "running"))))).scalars())


# ==============================================================================
# Agent-Schnittstelle
# ==============================================================================

async def current_agent(authorization: str = Header(default=""),
                        db: AsyncSession = Depends(get_db)) -> Agent:
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else ""
    if not token:
        raise HTTPException(status_code=401, detail="Agent-Token fehlt.")
    agent = (await db.execute(
        select(Agent).where(Agent.rmm_token_hash == rmm.hash_token(token))
    )).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=401, detail="Agent-Token unbekannt.")
    # Ab hier gilt der Mandant des Geraets: Checks, Skripte und Befehle nur
    # aus seinem Mandanten (und die gemeinsamen des Betreibers).
    if agent.tenant_id is not None:
        tenancy.set_scope(int(agent.tenant_id), force=True)
    return agent


# Abgewiesene Anmeldungen: hoechstens ein Tagebucheintrag je Absender und
# Grund alle 10 Minuten. Der Weg ist ohne Anmeldung erreichbar - sonst liesse
# sich das Systemtagebuch mit geratenen Schluesseln beliebig fuellen.
_ENROLL_DENIED_EVERY = 600
_enroll_denied: Dict[tuple, float] = {}


def _enroll_denied_due(ip: str, reason: str) -> bool:
    now = time.monotonic()
    key = (ip, reason)
    last = _enroll_denied.get(key)
    if last is not None and now - last < _ENROLL_DENIED_EVERY:
        return False
    if len(_enroll_denied) > 10_000:
        _enroll_denied.clear()
    _enroll_denied[key] = now
    return True


@agent_router.post("/enroll")
async def enroll(data: EnrollIn, request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    """Erst-Anmeldung. Der Zugangsschlüssel (Generalschlüssel oder Einladung)
    ist der Vertrauensanker. Ein Gerät mit gleichem Hostnamen — etwa eines,
    das schon Logs schickt — wird weiterverwendet, statt ein zweites anzulegen."""
    ip = client_ip(request)
    key, reason = await tokens.resolve(db, data.enroll_secret, ip)
    if key is None or not tokens.may_enroll(key):
        why = reason or "Schlüssel darf keine Geräte anmelden."
        if _enroll_denied_due(ip, why):
            rmm.record("enroll.denied", f"RMM-Anmeldung von {data.hostname} abgelehnt: {why}",
                       actor=data.hostname, target=data.hostname, source_ip=ip)
        raise HTTPException(status_code=401, detail="Zugangsschlüssel ungültig.")
    tokens.note_use(key, ip)
    if key.tenant_id is not None:
        # Einladung eines Mandanten: das Geraet gehoert ihm, und nur unter
        # seinen Geraeten wird nach dem Hostnamen gesucht.
        tenancy.set_scope(int(key.tenant_id), force=True)
    elif (key.kind or "agent").lower() != "global":
        # Einladung des Betreibers: nur Geraete des Betreibers. Ohne diese
        # Grenze fand die Suche nach dem Hostnamen auch die Geraete der
        # Mandanten - und der neue Agent liefe danach in deren Mandant.
        tenancy.set_scope(tenancy.UNASSIGNED, force=True)

    hostname = data.hostname.strip()[:255]
    agent = (await db.execute(
        select(Agent).where(func.lower(Agent.hostname) == hostname.lower()).order_by(Agent.id)
    )).scalars().first()
    # Uebernahme-Schutz: Ein Geraet, das schon als RMM-Agent angemeldet ist,
    # bekommt nicht einfach einen neuen Token, nur weil jemand denselben
    # Hostnamen nennt. Sonst koennte jeder mit einer Einladung ein fremdes
    # Geraet "uebernehmen": er bekaeme dessen Befehle (samt evtl. Geheimnissen
    # darin), koennte Ergebnisse faelschen, und der echte Agent waere
    # ausgesperrt. Neu anmelden darf ein solches Geraet nur der
    # Generalschluessel, ein an genau dieses Geraet gebundener Schluessel -
    # oder nachdem es in der Oberflaeche entfernt bzw. vom Agent abgemeldet
    # wurde.
    if agent is not None and agent.rmm_token_hash:
        kind = (key.kind or "agent").lower()
        bound_here = key.agent_id is not None and key.agent_id == agent.id
        if kind != "global" and not bound_here:
            # Name vor dem Rollback lesen: danach ist das Objekt abgelaufen, und
            # ein Nachladen im async-Kontext endete in HTTP 500 statt 409.
            key_name = key.name
            await db.rollback()
            rmm.record("enroll.denied",
                       f"RMM-Anmeldung für {hostname} abgelehnt: das Gerät ist bereits angemeldet "
                       f"(Schlüssel '{key_name}').", actor=hostname, target=hostname, source_ip=ip)
            raise HTTPException(
                status_code=409,
                detail=("Ein Gerät mit diesem Namen ist bereits angemeldet. Für eine Neuinstallation "
                        "das Gerät zuerst in der Oberfläche entfernen oder den Generalschlüssel "
                        "verwenden."))
        rmm.record("enroll.reenrolled",
                   f"RMM-Agent auf {hostname} neu angemeldet – der bisherige Agent-Token ist ungültig.",
                   actor=key.name or "Schlüssel", target=hostname, source_ip=ip)
    elif agent is not None:
        # Ein Geraet ohne RMM-Agent (nur Logs, Log-Agent oder frueher entfernt)
        # uebernimmt eine Einladung nur, wenn die Anmeldung von dort kommt -
        # sonst bekaeme ein beliebiger Rechner mit Einladung die Karte des
        # Geraets samt dessen Verlauf, und Befehle gingen an ihn.
        allowed, why = await tokens.may_adopt(db, key, agent, ip)
        if not allowed:
            key_name = key.name
            await db.rollback()
            if _enroll_denied_due(ip, "adopt:" + hostname.lower()):
                rmm.record("enroll.denied",
                           f"RMM-Anmeldung für {hostname} abgelehnt: {why} (Schlüssel '{key_name}').",
                           actor=hostname, target=hostname, source_ip=ip)
            raise HTTPException(status_code=409, detail=why)
    if agent is None:
        agent = Agent(hostname=hostname, device_type=data.platform or "unknown",
                      first_seen=_now(), last_seen=_now(), extra_data={})
        db.add(agent)
    token, token_hash = rmm.new_agent_token()
    agent.agent_uid = agent.agent_uid or rmm.new_uid()
    agent.rmm_token_hash = token_hash
    agent.site = data.site or agent.site or "Standard"
    agent.description = data.description or agent.description or ""
    agent.os, agent.platform, agent.arch = data.os, data.platform, data.arch
    agent.agent_version = data.version
    if data.local_ip:
        agent.ip_address = data.local_ip[:45]
    # Echte Absender-Adresse (nicht faelschbar, anders als local_ip): an ihr
    # erkennt eine spaetere Anmeldung desselben Rechners das Geraet wieder
    # (tokens.may_adopt) - der Check-in haelt sie danach aktuell.
    if ip and ip != "unknown":
        agent.public_ip = ip[:64]
    if agent.device_type in (None, "", "unknown") and data.platform:
        agent.device_type = data.platform
    agent.enrolled_at = agent.enrolled_at or _now()
    agent.rmm_last_seen = _now()
    await db.commit()
    rmm.record("enroll", f"RMM-Agent auf {hostname} angemeldet.", actor=key.name or "Schlüssel",
               target=hostname, source_ip=ip)
    return {"agent_uid": agent.agent_uid, "agent_token": token,
            "checkin_interval": rmm.CHECKIN_INTERVAL}


@agent_router.post("/unregister")
async def unregister(request: Request, agent: Agent = Depends(current_agent),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """Abmeldung durch den Agent selbst — beim Deinstallieren am Rechner oder
    nach einem „Entfernen und deinstallieren“ aus der Oberfläche."""
    hostname = agent.hostname
    deleted = await _remove_rmm(db, agent)
    rmm.record("agent.unregistered",
               f"RMM-Agent auf {hostname} hat sich abgemeldet"
               + (" – Gerät gelöscht." if deleted else " – das Gerät bleibt mit seinen Logs."),
               actor=hostname, target=hostname, source_ip=client_ip(request))
    return {"status": "ok", "device_deleted": deleted}


# Lange Warte-Anfrage: so lange hält der Server sie offen, wenn nichts ansteht.
# Deutlich unter den 60 s, nach denen Proxys (nginx, Caddy) gern abbrechen.
WAIT_SECONDS = 25.0
# Auch ohne Weckruf schaut die Warte-Anfrage so oft selbst nach.
WAIT_RECHECK = 5.0


async def _claim_pending(db: AsyncSession, agent_id: int, *, live: bool = False) -> List[dict]:
    """Holt die wartenden Aufträge und setzt sie auf "läuft". Zeilensperre mit
    SKIP LOCKED, damit Check-in und Warte-Anfrage denselben Auftrag nicht
    beide bekommen. Die Warte-Anfrage lässt die Deinstallation dem Check-in."""
    q = (select(Command).where(Command.agent_id == agent_id, Command.status == "pending")
         .order_by(Command.id).with_for_update(skip_locked=True))
    if live:
        q = q.where(Command.kind != "uninstall")
    out = []
    for c in (await db.execute(q)).scalars().all():
        if dbserver.stale(c):       # z. B. ein Loeschen von gestern (app/dbserver.py)
            dbserver.drop(c)
            continue
        c.status, c.picked_at = "running", _now()
        out.append({"id": c.id, "shell": c.shell, "command": c.command,
                    "timeout": c.timeout, "kind": c.kind})
    return out


async def _abandon_running(db: AsyncSession, agent_id: int) -> None:
    """Der Agent wurde neu gestartet: laufende Aufträge kommen nicht mehr zurück."""
    rows = (await db.execute(select(Command).where(
        Command.agent_id == agent_id, Command.status == "running"))).scalars().all()
    for c in rows:
        c.status, c.finished_at, c.exit_code = "error", _now(), -1
        c.stderr = ((c.stderr or "") + "\nAbgebrochen: Der Agent wurde neu gestartet, "
                    "bevor der Auftrag fertig war.").strip()
    dbserver.on_results(rows)


@agent_router.post("/wait")
async def wait(request: Request, payload: Optional[Dict[str, Any]] = Body(None), agent: Agent = Depends(current_agent),
               db: AsyncSession = Depends(get_db)) -> dict:
    """Long-Poll für die Sofort-Zustellung. Antwortet, sobald ein Auftrag für
    diesen Agent ansteht, spätestens nach WAIT_SECONDS mit leerer Liste. Die
    Datenbankverbindung wird während des Wartens freigegeben (commit).

    Ab 0.5.0 kündigt der Agent im Körper an, was er kann (``{"caps":
    ["relay"]}``). Dann kommen hier auch HTTP-Anfragen für die Weiterleitung
    mit (``relay``, siehe app/relay.py) - etwa an ein NAS in seinem Netz.
    Ab 0.23.0 auf demselben Weg: Geschwindigkeitstests der Leitung
    (``"speedtest"``, Provider-Check, app/linecheck.py).

    Zustellen darf nur die jüngste Anfrage eines Agents und nur, solange die
    Verbindung steht. Eine abgelöste wartet still bis zum Ende ihrer Runde:
    Käme sie sofort leer zurück, würden sich zwei Agents mit demselben Token
    (geklonter Rechner) ohne Pause gegenseitig ablösen."""
    agent_id = agent.id
    number = agentwake.begin_wait(agent_id)
    if isinstance(payload, dict) and "caps" in payload:
        relay.set_caps(agent_id, payload.get("caps"))
    ev = agentwake.event(agent_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_SECONDS
    while True:
        if await request.is_disconnected():
            return {"commands": [], "relay": []}
        if not agentwake.is_current(agent_id, number):
            await asyncio.sleep(max(0.0, deadline - loop.time()))
            return {"commands": [], "relay": []}
        agentwake.mark_waiting(agent_id)
        ev.clear()
        commands = await _claim_pending(db, agent_id, live=True)
        await db.commit()
        forwards = relay.take(agent_id) if relay.capable(agent_id) or relay.speedtest_capable(agent_id) else []
        news = family.take_pc_news(agent_id)
        if commands or forwards or news:
            answer: Dict[str, Any] = {"commands": commands, "relay": forwards}
            if news:
                answer["family"] = await family.for_pc(db, agent_id)
                await db.commit()
            return answer
        left = deadline - loop.time()
        if left <= 0:
            return {"commands": [], "relay": []}
        try:
            await asyncio.wait_for(ev.wait(), timeout=min(left, WAIT_RECHECK))
        except asyncio.TimeoutError:
            pass


@agent_router.post("/checkin")
async def checkin(data: CheckinIn, request: Request, agent: Agent = Depends(current_agent),
                  db: AsyncSession = Depends(get_db)) -> dict:
    agent.rmm_last_seen = _now()
    if data.version:
        agent.agent_version = data.version
    if data.local_ip:
        agent.ip_address = data.local_ip[:45]
    agent.public_ip = data.public_ip or client_ip(request) or agent.public_ip
    th = await rmm.get_thresholds(db)

    # Ohne RMM bleibt der Check-in offen (Logs, Kindersicherung), aber Messwerte,
    # Checks und SNMP ruhen (app/modules.py).
    rmm_on = modules.active("rmm")
    if rmm_on and data.telemetry is not None:
        t = data.telemetry
        disk = [d.model_dump() for d in t.disk]
        db.add(Telemetry(agent_id=agent.id, cpu_percent=t.cpu_percent, mem_percent=t.mem_percent,
                         mem_used_mb=t.mem_used_mb, mem_total_mb=t.mem_total_mb,
                         uptime_seconds=t.uptime_seconds, disk=disk,
                         top_procs=[p.model_dump() for p in t.top_procs]))
        worst = max((d["percent"] for d in disk), default=0.0)
        agent.last_cpu, agent.last_mem, agent.last_disk = t.cpu_percent, t.mem_percent, worst
        if t.boot_time:
            agent.boot_time = _naive(t.boot_time)
        await rmm.evaluate_thresholds(db, agent, t.cpu_percent, t.mem_percent, worst, th)

    if rmm_on and data.raid is not None:
        if len(json.dumps(data.raid, default=str)) <= MAX_RAID_BYTES:
            try:
                await raid.ingest(db, agent, data.raid)
            except Exception as exc:                                # defensiv: Check-in geht vor
                logger.warning("RAID-Bericht von %s nicht ausgewertet: %s", agent.hostname, exc)
    if rmm_on and data.hwhealth is not None:
        if len(json.dumps(data.hwhealth, default=str)) <= MAX_RAID_BYTES:
            try:
                await hwhealth.ingest(db, agent, data.hwhealth)
            except Exception as exc:                                # defensiv: Check-in geht vor
                logger.warning("Hardware-Bericht von %s nicht ausgewertet: %s", agent.hostname, exc)
    if rmm_on and data.hypervisor is not None:
        if len(json.dumps(data.hypervisor, default=str)) <= hypervisor.MAX_REPORT_BYTES:
            try:
                await hypervisor.ingest_agent(db, agent, data.hypervisor)
            except Exception as exc:                                # defensiv: Check-in geht vor
                logger.warning("Hypervisor-Bericht von %s nicht ausgewertet: %s", agent.hostname, exc)

    effects, plans = None, None
    if data.family is not None and modules.active("mdm"):
        try:
            effects = await family.from_pc(db, agent, data.family)
            plans = await family.for_pc(db, agent.id)
        except Exception as exc:                                    # defensiv: Check-in geht vor
            logger.warning("Familien-Bericht von %s nicht ausgewertet: %s", agent.hostname, exc)
    if data.restarted:
        agentwake.begin_wait(agent.id)      # Warte-Anfrage des alten Prozesses ablösen
        await _abandon_running(db, agent.id)
    commands = await _claim_pending(db, agent.id)

    checks = []
    for ck in (await db.execute(select(Check).where(Check.enabled.is_(True)))).scalars() if rmm_on else ():
        if (ck.scope_type == "global"
                or (ck.scope_type == "site" and ck.scope_value == (agent.site or "Standard"))
                or (ck.scope_type == "agent" and ck.scope_value == agent.agent_uid)):
            checks.append({"id": ck.id, "type": ck.type, "params": ck.params or {},
                           "interval": ck.interval_sec})
    await db.commit()
    if effects is not None:
        effects.pcs.discard(agent.id)       # bekommt den neuen Plan mit dieser Antwort
        effects.fire()
    snmp_tasks = await snmpmon.tasks_for_agent(db, agent) if rmm_on else []
    if data.log_noise:
        noisefilter.reported(agent.id, data.log_noise)
    logs = rmm.logs_for_agent(agent, await rmm.get_log_shipping(db))
    result = {"interval": rmm.CHECKIN_INTERVAL, "offline_after": th["offline_after"],
              "commands": commands, "checks": checks, "snmp": snmp_tasks, "logs": logs}
    if plans is not None:
        result["family"] = plans
    # Cluster: beide Knoten als Ausweichziele (der Agent probiert sie der Reihe
    # nach, wenn die Cluster-Adresse nicht antwortet).
    nodes = cluster.agent_endpoints()
    if nodes:
        result["cluster"] = {"nodes": nodes}
    return result


@agent_router.post("/goodbye")
async def goodbye(data: Optional[GoodbyeIn] = Body(None), agent: Agent = Depends(current_agent),
                  db: AsyncSession = Depends(get_db)) -> dict:
    """Der Agent meldet sich ab, bevor der Rechner herunterfährt, schläft oder
    der Dienst stoppt. Dann ist das folgende Schweigen kein Ausfall: ein
    Arbeitsplatz gilt als ausgeschaltet, ein Server bekommt Zeit für den
    Neustart (app/rmm.py: offline_alarm)."""
    reason = (data.reason if data else "stop").lower()
    agent.goodbye_at = _now()
    agent.goodbye_reason = reason if reason in rmm.GOODBYE_REASONS else "stop"
    await db.commit()
    return {"status": "ok"}


class AgentLogsIn(BaseModel):
    events: List[LogIngestEntry] = Field(..., max_length=5000)


@agent_router.post("/logs")
async def agent_logs(data: AgentLogsIn, request: Request, agent: Agent = Depends(current_agent),
                     db: AsyncSession = Depends(get_db)) -> dict:
    """Logzeilen vom RIMPERIO-Agent (journald bzw. Windows-Ereignisprotokoll).

    Angemeldet ist der Agent schon über seinen persönlichen Token - ein
    eigener Log-Schlüssel wie beim früheren Log-Agent ist nicht nötig. Die
    Zeilen landen auf demselben Gerät wie Messwerte und Inventur und laufen
    durch dieselbe Verarbeitung wie /api/agents/ingest (app/logingest.py).
    """
    if diskguard.ingest_blocked():
        # Der Agent behält seine Leseposition und schickt dasselbe Paket später.
        raise HTTPException(status_code=503, detail="Platte fast voll - Annahme pausiert.",
                            headers={"Retry-After": "300"})
    agent.last_seen = _now()
    agent.rmm_last_seen = _now()
    hostname = agent.hostname
    device_ip = agent.ip_address or client_ip(request)
    inserted = await logingest.store_events(db, agent, hostname, device_ip, agent.device_type,
                                            data.events, via="agent")
    return {"accepted": inserted, "duplicates": len(data.events) - inserted}


@agent_router.post("/inventory")
async def inventory(payload: dict = Body(...), agent: Agent = Depends(current_agent),
                    db: AsyncSession = Depends(get_db)) -> dict:
    """Vollständige Inventur (OS, Hardware, Software, Dienste, Netzwerk)."""
    if len(json.dumps(payload, default=str)) > MAX_INVENTORY_BYTES:
        raise HTTPException(status_code=413, detail="Inventur zu groß.")
    # Namen der Benutzer für die Kindersicherung kommen mit dem Check-in, nicht mit der Inventur.
    agent.inventory = {**payload, **{k: v for k, v in (agent.inventory or {}).items() if k == "family_users"}}
    agent.rmm_last_seen = _now()
    for key in ("os", "platform", "arch"):
        val = payload.get(key)
        if isinstance(val, str) and val:
            setattr(agent, key, val)
    try:
        if modules.active("rmm"):
            await vulns.ingest_inventory(db, agent)                 # Konfiguration, Support-Ende
    except Exception as exc:                                        # defensiv: Inventur geht vor
        logger.warning("Sicherheitslage von %s nicht bewertet: %s", agent.hostname, exc)
    await db.commit()
    return {"status": "ok"}


@agent_router.post("/progress")
async def command_progress(items: List[ProgressIn], agent: Agent = Depends(current_agent), db: AsyncSession = Depends(get_db)) -> dict:
    """Ausgabe laufender Aufträge, während sie entsteht (ab Agent 0.98.0) - nur zum Zusehen, app/live.py.

    ``offset`` zählt Zeichen. Zurück kommt je Auftrag, wie weit der Server ist. Was am Ende gilt, kommt mit /results.
    """
    ids = [i.id for i in items[:20]]
    mine = set((await db.execute(select(Command.id).where(
        Command.id.in_(ids or [0]), Command.agent_id == agent.id, Command.status == "running"))).scalars())
    return {"offsets": {str(i.id): live.output(i.id, i.offset, i.text) for i in items[:20] if i.id in mine}}


@agent_router.post("/results")
async def results(items: List[CommandResultIn], agent: Agent = Depends(current_agent),
                  db: AsyncSession = Depends(get_db)) -> dict:
    updated, found_patches = 0, 0
    scans: List[Command] = []
    touched: List[Command] = []
    for item in items:
        cmd = (await db.execute(select(Command).where(
            Command.id == item.id, Command.agent_id == agent.id))).scalar_one_or_none()
        if cmd is None:
            continue
        cmd.status = item.status if item.status in {"done", "error", "timeout"} else "done"
        cmd.exit_code = item.exit_code
        cmd.stdout = (item.stdout or "")[:2_000_000]
        cmd.stderr = (item.stderr or "")[:200_000]
        cmd.finished_at = _now()
        updated += 1
        live.forget_output(cmd.id)
        touched.append(cmd)
        if cmd.kind in ("patch_scan", "docker_scan") and cmd.status == "done":
            scans.append(cmd)
        elif cmd.kind == "patch_apply":
            report = (await db.execute(select(PatchReport).where(
                PatchReport.agent_id == agent.id))).scalar_one_or_none()
            if report is None:
                report = PatchReport(agent_id=agent.id, updates=[], count=0)
                db.add(report)
            report.last_apply_at = _now()
            report.last_apply_output = ((cmd.stdout or "") + "\n" + (cmd.stderr or ""))[:200_000]
    agent.rmm_last_seen = _now()
    await db.commit()
    dbserver.on_results(touched)
    try:
        await sshharden.on_results(db, agent, touched)              # SSH-Härtung (ab 0.55)
    except Exception as exc:                                        # defensiv
        await db.rollback()
        logger.warning("SSH-Härtung von %s nicht ausgewertet: %s", agent.hostname, exc)
    for cmd in scans:
        try:
            payload = json.loads(cmd.stdout or "{}")
        except ValueError:
            payload = {}
        try:
            if cmd.kind == "patch_scan":
                found_patches += (await patchmgmt.ingest_os_scan(db, agent, payload))["new"]
            else:
                await patchmgmt.ingest_docker_scan(db, agent, payload)
        except Exception as exc:                                    # defensiv
            await db.rollback()
            rmm.record("patch.ingest.failed", f"{agent.hostname}: Scan nicht übernommen: {exc}",
                       target=agent.hostname)
    if found_patches:
        await rmm.alerts.dispatch("rmm_patches", f"RIMPERIO: {agent.hostname}",
                                  f"{agent.hostname}: {found_patches} neue Updates gefunden.",
                                  level="info", key=f"rmm:{agent.id}:patches",
                                  detail={"agent_uid": agent.agent_uid, "hostname": agent.hostname,
                                          "link": f"/rmm/agents/{agent.agent_uid}"})
    return {"status": "ok", "updated": updated}


@agent_router.post("/relay-results")
async def relay_results(items: List[Dict[str, Any]], agent: Agent = Depends(current_agent)) -> dict:
    """Antworten auf weitergeleitete HTTP-Anfragen (app/relay.py)."""
    return {"status": "ok", "accepted": relay.deliver(agent.id, items)}


@agent_router.post("/snmp-results")
async def snmp_results(items: List[Dict[str, Any]], agent: Agent = Depends(current_agent),
                       db: AsyncSession = Depends(get_db)) -> dict:
    """Rohwerte der SNMP-Geräte, die dieser Agent abfragt."""
    done = await snmpmon.ingest_agent_results(db, agent, items)
    return {"status": "ok", "accepted": done}


@agent_router.post("/check-results")
async def check_results(items: List[CheckResultIn], agent: Agent = Depends(current_agent),
                        db: AsyncSession = Depends(get_db)) -> dict:
    for item in items:
        check = await db.get(Check, item.check_id)
        if check is None:
            continue
        row = (await db.execute(select(CheckResult).where(
            CheckResult.check_id == item.check_id, CheckResult.agent_id == agent.id
        ))).scalar_one_or_none()
        if row is None:
            row = CheckResult(check_id=item.check_id, agent_id=agent.id)
            db.add(row)
        row.status = item.status if item.status in CHECK_STATUSES else "unknown"
        row.value = (item.value or "")[:255]
        row.output = (item.output or "")[:20000] or None
        row.ts = _now()
        kind = f"check:{item.check_id}"
        if item.status == "fail":
            await rmm.raise_alert(db, agent, kind, check.severity,
                                  f"{agent.hostname}: Check „{check.name}“ fehlgeschlagen ({item.value})")
        elif item.status == "pass":
            await rmm.resolve_alert(db, agent, kind)
    agent.rmm_last_seen = _now()
    await db.commit()
    return {"status": "ok"}


# ==============================================================================
# Verwaltung — Geräte
# ==============================================================================

async def _agent(db: AsyncSession, uid: str) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Agent.")
    return agent


async def _queue(db: AsyncSession, agent: Agent, user: User, *, shell: str, command: str,
                 timeout: int, kind: str = "shell", source: str = "") -> dict:
    if kind == "shell" and shell not in SHELLS:
        raise HTTPException(status_code=422, detail=f"Unbekannte Shell: {shell}")
    cmd = Command(agent_id=agent.id, shell=shell, command=command, timeout=timeout,
                  kind=kind, source=source, created_by=user.username)
    db.add(cmd)
    await db.commit()
    await db.refresh(cmd)
    what = source or (command[:80] if kind == "shell" else kind)
    rmm.record(f"command.{kind}", f"{user.username} → {agent.hostname}: {what}",
               actor=user.username, target=agent.hostname, command_id=cmd.id)
    agentwake.notify(agent.id)
    return _command(cmd)


@router.get("/agents")
async def list_agents(site: Optional[str] = None, db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_user)) -> List[dict]:
    th = await rmm.get_thresholds(db)
    q = select(Agent).where(Agent.agent_uid.is_not(None)).order_by(Agent.hostname).options(*AGENT_SLIM)
    if site:
        q = q.where(Agent.site == site)
    pending = await _uninstall_pending(db)
    return [{**rmm.agent_public(a, th), "uninstall_pending": a.id in pending,
             "live": agentwake.is_live(a.id)}
            for a in (await db.execute(q)).scalars()]


@router.get("/agents/{uid}")
async def get_agent(uid: str, db: AsyncSession = Depends(get_db),
                    _: User = Depends(get_current_user)) -> dict:
    th = await rmm.get_thresholds(db)
    agent = await _agent(db, uid)
    from .. import agentupdate, guestagent
    target = agentupdate.target_version()
    changed = await agentupdate.changed_between(db, agent.agent_version or "", target)
    await guestagent.track(db, agent)
    await db.commit()
    guest = await guestagent.guest_of(db, agent)
    return {**rmm.agent_public(agent, th, detail=True),
            "uninstall_pending": agent.id in await _uninstall_pending(db),
            "live": agentwake.is_live(agent.id),
            # Agent-Update (app/agentupdate.py): Zielversion, Zustand, ob es angestossen werden kann
            "agent_update": agentupdate.status_of(agent, target, changed),
            # QEMU-Gastagent (app/guestagent.py); null, wo er nicht hingehört
            "guest_agent": guestagent.view(agent, guest)}


@router.patch("/agents/{uid}")
async def update_agent(uid: str, data: AgentUpdate, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    if data.site is not None:
        agent.site = data.site.strip() or "Standard"
    if data.description is not None:
        agent.description = data.description.strip()
    if data.offline_alert is not None and data.offline_alert != (agent.offline_alert or "auto"):
        agent.offline_alert = None if data.offline_alert == "auto" else data.offline_alert
        rmm.record("agent.offline_alert", f"{user.username}: Offline-Meldung für {agent.hostname} "
                   f"auf „{data.offline_alert}“ gestellt.", actor=user.username, target=agent.hostname)
    await db.commit()
    th = await rmm.get_thresholds(db)
    return rmm.agent_public(agent, th, detail=True)


@router.delete("/agents/{uid}")
async def detach_agent(uid: str, uninstall: bool = False, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    """Entfernt den RMM-Agent.

    * ``uninstall=true``: Der Agent bekommt beim nächsten Check-in den Auftrag,
      sich vom Rechner zu deinstallieren, und meldet sich dabei selbst ab. Erst
      dann verschwindet er hier. Ist der Rechner aus, wartet der Auftrag.
    * sonst sofort: nur der Eintrag geht, der Agent auf dem Rechner bleibt
      (und wird abgewiesen, bis man ihn dort deinstalliert).

    Ein Gerät mit Logs bleibt in beiden Fällen unter Geräte stehen."""
    agent = await _agent(db, uid)
    hostname = agent.hostname
    if uninstall:
        if agent.id in await _uninstall_pending(db):
            return {"status": "uninstall_queued"}
        await _queue(db, agent, user, shell="", command="Agent deinstallieren", timeout=300,
                     kind="uninstall", source="Agent deinstallieren")
        return {"status": "uninstall_queued"}
    deleted = await _remove_rmm(db, agent)
    rmm.record("agent.detached",
               f"RMM-Agent von {hostname} entfernt"
               + (" – Gerät gelöscht." if deleted else " – das Gerät bleibt mit seinen Logs."),
               actor=user.username, target=hostname)
    return {"status": "ok", "device_deleted": deleted}


@router.get("/agents/{uid}/telemetry")
async def telemetry(uid: str, hours: int = 24, db: AsyncSession = Depends(get_db),
                    _: User = Depends(get_current_user)) -> List[dict]:
    agent = await _agent(db, uid)
    since = _now() - timedelta(hours=max(1, min(hours, 24 * 14)))
    rows = (await db.execute(select(Telemetry).where(
        Telemetry.agent_id == agent.id, Telemetry.ts >= since).order_by(Telemetry.ts))).scalars()
    return [{"ts": rmm.iso(t.ts), "cpu": t.cpu_percent, "mem": t.mem_percent,
             "mem_used_mb": t.mem_used_mb, "mem_total_mb": t.mem_total_mb,
             "uptime": t.uptime_seconds, "disk": t.disk or [], "top_procs": t.top_procs or []}
            for t in rows]


@router.post("/agents/{uid}/commands", status_code=201)
async def create_command(uid: str, data: CommandIn, db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    return await _queue(db, agent, user, shell=data.shell, command=data.command, timeout=data.timeout)


PI_CHECK = r"""echo "== Modell"; tr -d '\0' < /proc/device-tree/model 2>/dev/null; echo
echo "== System"; uname -srm; (. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME"); uptime
echo "== Temperatur und Drosselung"
if command -v vcgencmd >/dev/null 2>&1; then
  vcgencmd measure_temp 2>&1; vcgencmd get_throttled 2>&1; vcgencmd measure_volts core 2>&1
  vcgencmd get_throttled 2>&1 | grep -q 'failed\|denied' && echo "Hinweis: Dienstkonto braucht die Gruppe video (sudo usermod -aG video rimperio)"
else
  awk '{printf "SoC: %.1f C\n", $1/1000}' /sys/class/thermal/thermal_zone0/temp 2>/dev/null; echo "vcgencmd fehlt (nur Raspberry Pi OS hat es)"
fi
echo "== Speicher"; df -h / /boot /boot/firmware 2>/dev/null | awk '!seen[$0]++'; free -h
echo "== Dateisystem schreibgeschuetzt?"; awk '$2=="/" {print ($4 ~ /(^|,)ro(,|$)/) ? "JA - Wurzel ist read-only (SD-Karte defekt?)" : "nein"}' /proc/mounts
echo "== SD-Karten-Fehler im Kernel-Log"; (journalctl -k -b --no-pager 2>/dev/null || dmesg 2>/dev/null) | grep -iE 'mmc[0-9].*(error|timeout)|EXT4-fs error|I/O error|under-voltage' | tail -n 15 || true
echo "== Dienste mit Fehler"; systemctl --failed --no-legend 2>/dev/null | head -n 15
"""


@router.post("/agents/{uid}/reboot", status_code=201)
async def reboot_agent(uid: str, delay: int = Query(1, ge=0, le=1440), db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    """Neustart planen (der Agent nutzt sein Hilfsskript bzw. shutdown)."""
    agent = await _agent(db, uid)
    return await _queue(db, agent, user, shell="sh", command=json.dumps({"delay": delay}), timeout=120,
                        kind="reboot", source=f"Neustart in {delay} Min.")


@router.post("/agents/{uid}/pi-check", status_code=201)
async def pi_check(uid: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Zustand eines Einplatinenrechners: Temperatur, Drosselung, SD-Karte, Speicher, Fehler."""
    agent = await _agent(db, uid)
    if (agent.platform or "linux") != "linux":
        raise HTTPException(status_code=422, detail="Nur für Linux-Rechner (Raspberry Pi & Co.).")
    return await _queue(db, agent, user, shell="sh", command=PI_CHECK, timeout=60, source="Pi-Zustand prüfen")


@router.get("/agents/{uid}/commands")
async def list_commands(uid: str, limit: int = 50, db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)) -> List[dict]:
    agent = await _agent(db, uid)
    rows = (await db.execute(select(Command).where(Command.agent_id == agent.id)
                             .order_by(Command.id.desc()).limit(max(1, min(limit, 500))))).scalars()
    return [_command(c) for c in rows]


# ==============================================================================
# Skripte
# ==============================================================================

@router.get("/scripts")
async def list_scripts(db: AsyncSession = Depends(get_db),
                       _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(Script).order_by(Script.category, Script.name))).scalars()
    return [_script(s) for s in rows]


@router.post("/scripts", status_code=201)
async def create_script(data: ScriptIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    s = Script(**data.model_dump(), created_by=user.username)
    db.add(s)
    await db.commit()
    await db.refresh(s)
    rmm.record("script.created", f"Skript „{s.name}“ angelegt.", actor=user.username, target=s.name)
    return _script(s)


@router.put("/scripts/{script_id}")
async def update_script(script_id: int, data: ScriptIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    s = await db.get(Script, script_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekanntes Skript.")
    for key, value in data.model_dump().items():
        setattr(s, key, value)
    await db.commit()
    rmm.record("script.updated", f"Skript „{s.name}“ geändert.", actor=user.username, target=s.name)
    return _script(s)


@router.delete("/scripts/{script_id}")
async def delete_script(script_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    s = await db.get(Script, script_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekanntes Skript.")
    await db.delete(s)
    await db.commit()
    rmm.record("script.deleted", f"Skript „{s.name}“ gelöscht.", actor=user.username, target=s.name)
    return {"status": "ok"}


@router.post("/agents/{uid}/run-script/{script_id}", status_code=201)
async def run_script(uid: str, script_id: int, timeout: Optional[int] = None,
                     db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    s = await db.get(Script, script_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekanntes Skript.")
    return await _queue(db, agent, user, shell=s.shell, command=s.body,
                        timeout=timeout or s.default_timeout, source=f"Skript: {s.name}")


# ==============================================================================
# Checks
# ==============================================================================

def _validate_check(data: CheckIn) -> None:
    if data.type not in CHECK_TYPES:
        raise HTTPException(status_code=422, detail=f"Unbekannter Check-Typ: {data.type}")
    if data.scope_type not in {"global", "site", "agent"}:
        raise HTTPException(status_code=422, detail="Geltungsbereich: global, site oder agent.")


@router.get("/checks")
async def list_checks(db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_user)) -> List[dict]:
    return [_check(c) for c in (await db.execute(select(Check).order_by(Check.name))).scalars()]


@router.post("/checks", status_code=201)
async def create_check(data: CheckIn, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    _validate_check(data)
    c = Check(**data.model_dump())
    db.add(c)
    await db.commit()
    await db.refresh(c)
    rmm.record("check.created", f"Check „{c.name}“ angelegt.", actor=user.username, target=c.name)
    return _check(c)


@router.put("/checks/{check_id}")
async def update_check(check_id: int, data: CheckIn, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    _validate_check(data)
    c = await db.get(Check, check_id)
    if c is None:
        raise HTTPException(status_code=404, detail="Unbekannter Check.")
    for key, value in data.model_dump().items():
        setattr(c, key, value)
    await db.commit()
    rmm.record("check.updated", f"Check „{c.name}“ geändert.", actor=user.username, target=c.name)
    return _check(c)


@router.delete("/checks/{check_id}")
async def delete_check(check_id: int, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    c = await db.get(Check, check_id)
    if c is None:
        raise HTTPException(status_code=404, detail="Unbekannter Check.")
    await db.execute(delete(RmmAlert).where(RmmAlert.kind == f"check:{check_id}"))
    await db.delete(c)
    await db.commit()
    rmm.record("check.deleted", f"Check „{c.name}“ gelöscht.", actor=user.username, target=c.name)
    return {"status": "ok"}


@router.get("/checks/results")
async def check_results_overview(uid: Optional[str] = None, db: AsyncSession = Depends(get_db),
                                 _: User = Depends(get_current_user)) -> List[dict]:
    q = (select(CheckResult, Check, Agent)
         .join(Check, Check.id == CheckResult.check_id)
         .join(Agent, Agent.id == CheckResult.agent_id)
         .order_by(Agent.hostname, Check.name).options(*AGENT_SLIM))
    if uid:
        q = q.where(Agent.agent_uid == uid)
    return [{"check_id": c.id, "agent_uid": a.agent_uid, "hostname": a.hostname, "name": c.name,
             "type": c.type, "status": r.status, "value": r.value, "output": r.output,
             "ts": rmm.iso(r.ts)} for r, c, a in (await db.execute(q)).all()]


# ==============================================================================
# Patches
# ==============================================================================

def _patch(report: Optional[PatchReport]) -> dict:
    if report is None:
        return {"count": 0, "updates": [], "scanned_at": None, "last_apply_at": None,
                "last_apply_output": None}
    return {"count": report.count, "updates": report.updates or [],
            "scanned_at": rmm.iso(report.scanned_at), "last_apply_at": rmm.iso(report.last_apply_at),
            "last_apply_output": report.last_apply_output}


@router.get("/patches")
async def patches_overview(db: AsyncSession = Depends(get_db),
                           _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(PatchReport, Agent).join(Agent, Agent.id == PatchReport.agent_id)
                             .order_by(PatchReport.count.desc(), Agent.hostname).options(*AGENT_SLIM))).all()
    return [{"agent_uid": a.agent_uid, "hostname": a.hostname, "platform": a.platform,
             "site": a.site or "Standard", **_patch(r)} for r, a in rows]


@router.get("/agents/{uid}/patches")
async def agent_patches(uid: str, db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)) -> dict:
    agent = await _agent(db, uid)
    return _patch((await db.execute(select(PatchReport).where(
        PatchReport.agent_id == agent.id))).scalar_one_or_none())


@router.post("/agents/{uid}/patches/{action}", status_code=201)
async def patch_action(uid: str, action: str, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    """scan: sofort suchen. apply: alle offenen Updates jetzt installieren
    (gilt als Freigabe; läuft über das Patch-Center mit Sicherung und Prüfung)."""
    if action not in ("scan", "apply"):
        raise HTTPException(status_code=404, detail="Aktion: scan oder apply.")
    agent = await _agent(db, uid)
    if action == "scan":
        _, settings = await patchmgmt.policy_for(db, agent)
        ids = await patchmgmt.queue_scan(db, agent, settings, user.username)
        await db.commit()
        rmm.record("command.patch_scan", f"{user.username} → {agent.hostname}: Patch-Suche",
                   actor=user.username, target=agent.hostname)
        return {"status": "queued", "commands": ids}
    open_ids = [i for (i,) in (await db.execute(select(PatchItem.id).where(
        PatchItem.agent_id == agent.id,
        PatchItem.status.in_(("auto", "approved", "needs_approval", "review"))))).all()]
    try:
        run = await patchmgmt.install_now(db, agent, open_ids, user.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if run is None:
        return {"status": "db_update", "message": "Datenbank-Container laufen als DB-Update mit Probelauf."}
    return patchmgmt.public_run(run, agent)


# ==============================================================================
# Alarme, Übersicht, Einstellungen
# ==============================================================================

ALERT_STATES = ("open", "active", "unacknowledged", "acknowledged", "resolved", "all")


class AckIn(BaseModel):
    note: Optional[str] = Field(default=None, max_length=512)


class BulkAckIn(BaseModel):
    ids: List[int] = Field(default_factory=list, max_length=1000)
    note: Optional[str] = Field(default=None, max_length=512)
    # Statt ids: alle offenen, die noch niemand quittiert hat (optional nur ein Rechner)
    all_open: bool = False
    agent_uid: Optional[str] = None


def _alert_filter(q, state: str):
    if state == "active":
        return q.where(RmmAlert.active.is_(True))
    if state == "unacknowledged":
        return q.where(RmmAlert.acknowledged_at.is_(None),
                       (RmmAlert.active.is_(True)) | (RmmAlert.severity == "critical"))
    if state == "acknowledged":
        return q.where(RmmAlert.acknowledged_at.is_not(None), RmmAlert.active.is_(True))
    if state == "resolved":
        return q.where(RmmAlert.active.is_(False))
    if state == "open":
        return q.where((RmmAlert.active.is_(True))
                       | ((RmmAlert.acknowledged_at.is_(None)) & (RmmAlert.severity == "critical")))
    return q


@router.get("/alerts")
async def list_alerts(state: Optional[str] = None, active: Optional[bool] = None,
                      agent_uid: Optional[str] = None, category: Optional[str] = None,
                      limit: int = 200, db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_user)) -> List[dict]:
    """Alarme. `state`: open (Vorgabe in der Oberfläche: aktiv oder kritisch und
    nie quittiert) | active | unacknowledged | acknowledged | resolved | all.
    Ältere Aufrufer schicken `active=true|false` (= active bzw. all)."""
    if state not in ALERT_STATES:
        state = "active" if active is None or active else "all"
    q = (select(RmmAlert, Agent.hostname, Agent.agent_uid)
         .join(Agent, Agent.id == RmmAlert.agent_id, isouter=True)
         .order_by(RmmAlert.active.desc(), RmmAlert.created_at.desc())
         .limit(max(1, min(limit, 1000))))
    q = _alert_filter(q, state)
    if agent_uid:
        q = q.where(Agent.agent_uid == agent_uid)
    rows = [_alert(a, h or a.subject or "", uid) for a, h, uid in (await db.execute(q)).all()]
    if category:
        rows = [r for r in rows if r["category"] == category]
    return rows


@router.get("/alerts/counts")
async def alert_counts(db: AsyncSession = Depends(get_db),
                       _: User = Depends(get_current_user)) -> dict:
    """Zahlen für Menü, Dashboard und App."""
    rows = (await db.execute(select(RmmAlert).where(
        (RmmAlert.active.is_(True))
        | ((RmmAlert.acknowledged_at.is_(None)) & (RmmAlert.severity == "critical"))))).scalars().all()
    unacked = [a for a in rows if a.acknowledged_at is None]
    return {"open": len(rows), "active": sum(1 for a in rows if a.active),
            "unacknowledged": len(unacked),
            "critical_unacknowledged": sum(1 for a in unacked if a.severity == "critical"),
            "raid": sum(1 for a in rows if a.active and a.kind.startswith("raid"))}


async def _get_alert(db: AsyncSession, alert_id: int) -> RmmAlert:
    a = await db.get(RmmAlert, alert_id)
    if a is None:
        raise HTTPException(status_code=404, detail="Unbekannter Alarm.")
    return a


@router.post("/alerts/{alert_id}/ack")
async def acknowledge(alert_id: int, data: Optional[AckIn] = Body(None), db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_user)) -> dict:
    """Quittieren: gesehen, wird erledigt. Bleibt sichtbar, bis der Zustand
    behoben ist, erinnert aber nicht mehr."""
    a = await _get_alert(db, alert_id)
    rmm.acknowledge(a, user.username, data.note if data else None)
    await db.commit()
    rmm.record("alert.acknowledged", f"{user.username} hat quittiert: {a.message}"
               + (f" – Notiz: {a.ack_note}" if a.ack_note else ""), actor=user.username)
    return _alert(a)


@router.post("/alerts/{alert_id}/unack")
async def unacknowledge(alert_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_user)) -> dict:
    a = await _get_alert(db, alert_id)
    a.acknowledged_at = a.acknowledged_by = None
    await db.commit()
    rmm.record("alert.unacknowledged", f"{user.username} hat die Quittung zurückgenommen: {a.message}",
               actor=user.username)
    return _alert(a)


@router.post("/alerts/ack")
async def acknowledge_many(data: BulkAckIn, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_user)) -> dict:
    """Mehrere auf einmal quittieren: per ids oder alle offenen (eines Rechners)."""
    if data.all_open:
        q = select(RmmAlert).where(RmmAlert.acknowledged_at.is_(None),
                                   (RmmAlert.active.is_(True)) | (RmmAlert.severity == "critical"))
        if data.agent_uid:
            agent = await _agent(db, data.agent_uid)
            q = q.where(RmmAlert.agent_id == agent.id)
        items = (await db.execute(q)).scalars().all()
    elif data.ids:
        items = (await db.execute(select(RmmAlert).where(RmmAlert.id.in_(data.ids)))).scalars().all()
    else:
        items = []
    count = 0
    for a in items:
        if a.acknowledged_at is None:
            rmm.acknowledge(a, user.username, data.note)
            count += 1
    await db.commit()
    if count:
        rmm.record("alert.acknowledged", f"{user.username} hat {count} Alarm(e) quittiert"
                   + (f" – Notiz: {data.note}" if data.note else ""), actor=user.username)
    return {"acknowledged": count}


@router.post("/alerts/{alert_id}/resolve")
async def resolve(alert_id: int, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)) -> dict:
    """Von Hand schließen (Zustand gilt als erledigt). Schließt die Quittung
    mit ein. Ein RAID-Verbund, der „nicht mehr gefunden“ war, wird vergessen."""
    a = await _get_alert(db, alert_id)
    now = _now()
    a.active, a.resolved_at, a.resolved_by = False, a.resolved_at or now, user.username
    if a.acknowledged_at is None:
        rmm.acknowledge(a, user.username)
    if a.agent_id and a.kind.startswith("raid:"):
        agent = await db.get(Agent, a.agent_id)
        if agent is not None and raid.forget(agent, a.kind):
            rmm.record("raid.forgotten", f"{user.username}: RAID-Verbund vergessen ({a.kind[5:]})",
                       actor=user.username, target=agent.hostname)
    if a.kind.startswith("hv:"):
        state = await hypervisor.state_for_alert(db, a)
        if state is not None and hypervisor.forget(state, a.kind):
            rmm.record("hypervisor.forgotten", f"{user.username}: Gast wird nicht mehr als „läuft nicht mehr“ "
                       f"gemeldet ({a.message})", actor=user.username, target=state.name)
    await db.commit()
    rmm.record("alert.closed", f"{user.username} hat geschlossen: {a.message}", actor=user.username)
    return {"status": "ok"}


@router.get("/agents/{uid}/raid")
async def agent_raid(uid: str, db: AsyncSession = Depends(get_db),
                     _: User = Depends(get_current_user)) -> dict:
    """RAID-Zustand eines Rechners (letzter Bericht des Agents)."""
    agent = await _agent(db, uid)
    return raid.public(agent) or {"collected_at": None, "arrays": [], "sources": [], "unmonitored": [],
                                  "errors": [], "summary": raid.summary(None), "missing": [],
                                  "source_labels": raid.SOURCE_LABEL}


class RaidIgnoreIn(BaseModel):
    key: str = Field(min_length=1, max_length=128)
    ignored: bool


@router.put("/agents/{uid}/raid/ignored")
async def raid_ignore(uid: str, data: RaidIgnoreIn, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)) -> dict:
    """Einen Verbund nicht (mehr) überwachen - etwa eine Datenrettung, die
    absichtlich eingeschränkt läuft. Ein laufender Alarm endet still."""
    agent = await _agent(db, uid)
    if not raid.set_ignored(agent, data.key, data.ignored):
        raise HTTPException(status_code=404, detail="Diesen Verbund gibt es auf dem Rechner nicht.")
    if data.ignored:
        await rmm.resolve_alert(db, agent, data.key, quiet=True)
    await db.commit()
    rmm.record("raid.ignored", f"{user.username}: RAID-Verbund {data.key[5:]} wird "
               f"{'nicht mehr' if data.ignored else 'wieder'} überwacht", actor=user.username, target=agent.hostname)
    return raid.public(agent)


@router.get("/raid")
async def raid_overview(db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)) -> List[dict]:
    """Alle Rechner mit RAID: je Verbund eine Zeile - für die Übersicht."""
    th = await rmm.get_thresholds(db)
    out = []
    for agent in (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                                   .order_by(Agent.hostname).options(*AGENT_SLIM))).scalars():
        info = raid.public(agent)
        if not info or not (info["arrays"] or info["unmonitored"] or info["missing"]):
            continue
        out.append({"agent_uid": agent.agent_uid, "hostname": agent.hostname,
                    "site": agent.site or "Standard",
                    "power_state": rmm.power_state(agent, th["offline_after"]), **info})
    return out


@router.get("/agents/{uid}/hardware")
async def agent_hardware(uid: str, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_user)) -> dict:
    """Specs (aus der Inventur) und Hardware-Zustand eines Rechners."""
    return hwhealth.public(await _agent(db, uid))


@router.get("/specs")
async def specs_overview(db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_user)) -> List[dict]:
    """Asset-Liste: je Rechner Hersteller, Modell, Seriennummer, CPU, RAM, Platten …"""
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                               .order_by(Agent.hostname))).scalars().all()
    return [hwhealth.fleet_row(a) for a in agents]


@router.get("/agents/{uid}/vulns")
async def agent_vulns(uid: str, db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_user)) -> dict:
    """Schwachstellen eines Rechners: CVEs mit Update, fehlende Sicherheitsupdates,
    Konfigurationsmängel, Support-Ende."""
    return vulns.public(await _agent(db, uid))


@router.get("/vulns")
async def vulns_overview(db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_user)) -> dict:
    """Alle Rechner (Zählung je Schwere) und alle Lücken mit betroffenen Rechnern."""
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                               .order_by(Agent.hostname).options(*AGENT_SLIM))).scalars().all()
    return {"hosts": [vulns.fleet_row(a) for a in agents], "cves": vulns.by_cve(agents)[:1000],
            "status": vulns.status(), "fix_status": vulnfix.status(), "config": await vulns.load_config(db),
            "autofix_catalog": vulnfix.catalog(),
            "severity_labels": vulns.SEVERITY_LABEL}


@router.post("/vulns/scan")
async def vulns_scan(agent_uid: Optional[str] = None, user: User = Depends(get_current_admin)) -> dict:
    """Abgleich jetzt starten (alle Rechner oder einer) - läuft im Hintergrund."""
    if vulns.status()["running"]:
        return {"status": "running"}
    background.spawn(vulns.scan_all(force=True, agent_uid=agent_uid))
    rmm.record("vulns.scan", f"{user.username}: Schwachstellen-Abgleich gestartet", actor=user.username)
    return {"status": "started"}


class VulnConfigIn(BaseModel):
    enabled: Optional[bool] = None
    interval_hours: Optional[int] = Field(None, ge=1, le=168)
    osv_url: Optional[str] = None
    autofix: Optional[bool] = None                       # automatisch beheben (Standard: an)
    autofix_skip: Optional[List[str]] = Field(None, max_length=50)   # Prüfungen ohne automatische Behebung
    kev_grace_hours: Optional[int] = Field(None, ge=1, le=720)
    cve_grace_hours: Optional[int] = Field(None, ge=1, le=720)


class VulnFixIn(BaseModel):
    key: str = Field(..., min_length=1, max_length=40, pattern=r"^[a-z0-9_]+$")


@router.post("/agents/{uid}/vulns/fix")
async def agent_vuln_fix(uid: str, data: VulnFixIn, db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_admin)) -> dict:
    """Einen Mangel jetzt automatisch beheben (auch nach Fehlversuchen oder wenn
    die automatische Behebung dafür aus ist; ein Neustart startet sofort)."""
    agent = await _agent(db, uid)
    try:
        st = await vulnfix.fix_now(db, agent, data.key, user.username)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    await db.commit()
    return {"status": "started", "fix": st}


@router.put("/vulns/config")
async def vulns_config(data: VulnConfigIn, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    before = await vulns.load_config(db)
    cfg = await vulns.save_config(db, data.model_dump(exclude_none=True))
    await vulns.report_config_change(db, before, cfg, user.username)
    return cfg


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db),
                  _: User = Depends(get_current_user)) -> dict:
    th = await rmm.get_thresholds(db)
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)).options(*AGENT_SLIM))).scalars().all()
    online = sum(1 for a in agents if rmm.is_online(a, th["offline_after"]))
    # Ausgeschaltete Arbeitsplätze & Co.: weg, aber kein Problem
    expected = sum(1 for a in agents
                   if not rmm.is_online(a, th["offline_after"]) and rmm.offline_alarm(a, th) is None)
    by_platform: Dict[str, int] = {}
    by_site: Dict[str, int] = {}
    for a in agents:
        by_platform[a.platform or "unbekannt"] = by_platform.get(a.platform or "unbekannt", 0) + 1
        by_site[a.site or "Standard"] = by_site.get(a.site or "Standard", 0) + 1
    alerts_active = (await db.execute(select(func.count()).select_from(RmmAlert)
                                      .where(RmmAlert.active.is_(True)))).scalar_one()
    alerts_unacked = (await db.execute(select(func.count()).select_from(RmmAlert).where(
        RmmAlert.acknowledged_at.is_(None),
        (RmmAlert.active.is_(True)) | (RmmAlert.severity == "critical")))).scalar_one()
    raid_bad = sum(1 for a in agents if isinstance(a.raid, dict)
                   and ((a.raid.get("summary") or {}).get("state") in ("degraded", "failed", "rebuilding")))
    pending = (await db.execute(select(func.count()).select_from(Command)
                                .where(Command.status.in_(("pending", "running"))))).scalar_one()
    patches = (await db.execute(select(func.coalesce(func.sum(PatchReport.count), 0)))).scalar_one()
    return {"agents_total": len(agents), "agents_online": online,
            "agents_offline": len(agents) - online - expected, "agents_off": expected,
            "alerts_active": alerts_active, "alerts_unacknowledged": alerts_unacked,
            "raid_problems": raid_bad,
            "vuln_problems": sum(1 for a in agents if isinstance(a.vulns, dict) and (
                (a.vulns.get("summary") or {}).get("state") in ("critical", "high"))),
            "hardware_problems": sum(1 for a in agents if isinstance(a.hwhealth, dict) and (
                (a.hwhealth.get("summary") or {}).get("state") in ("warning", "critical"))),
            "commands_pending": pending, "patches_pending": int(patches or 0),
            "by_platform": by_platform, "by_site": by_site}


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db),
                       _: User = Depends(get_current_user)) -> dict:
    return {"thresholds": await rmm.get_thresholds(db),
            "checkin_interval": rmm.CHECKIN_INTERVAL,
            "logs": await rmm.get_log_shipping(db)}


class LogShippingIn(BaseModel):
    enabled: bool = True
    min_level: str = Field("info", pattern="^(debug|info|notice|warning|error|critical)$")


@router.put("/settings/logs")
async def put_log_shipping(data: LogShippingIn, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_admin)) -> dict:
    """Logs über den RIMPERIO-Agent: an/aus und Mindeststufe (für alle Geräte)."""
    saved = await rmm.set_log_shipping(db, data.model_dump())
    rmm.record("settings.logs", "Logs über den Agent geändert: "
               + (f"an, ab {saved['min_level']}" if saved["enabled"] else "aus") + ".",
               actor=user.username)
    return saved


@router.put("/settings/thresholds")
async def put_thresholds(data: ThresholdsIn, db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_admin)) -> dict:
    saved = await rmm.set_thresholds(db, data.model_dump())
    rmm.record("settings.thresholds", "RMM-Schwellen geändert.", actor=user.username, **saved)
    return saved


# -----------------------------------------------------------------------------
# Active Directory: Agent per Gruppenrichtlinie (GPO-Paket)
# -----------------------------------------------------------------------------
class GpoPackageIn(BaseModel):
    server: str = Field(default="", max_length=300, description="Leer = Adresse, unter der RIMPERIO gerade erreicht wird")
    site: str = Field(default="Standard", max_length=100)
    site_from_ad: bool = Field(default=False, description="Standort = AD-Standort des Rechners (Sites and Services)")
    insecure: bool = False
    upgrade: bool = Field(default=True, description="Ältere Agents beim Start per MSI aktualisieren")
    skip_domain_controllers: bool = False
    gpo_name: str = Field(default="RIMPERIO Agent", max_length=64)
    share_folder: str = Field(default="RIMPERIO", max_length=64)
    expires_days: int = Field(default=365, ge=1, le=5 * 365)
    max_uses: int = Field(default=500, ge=1, le=10000)
    allowed_cidrs: str = Field(default="", max_length=500, description="Nur aus diesen Netzen anmelden, z.B. '10.0.0.0/8'")


@router.post("/gpo-package")
async def gpo_package(data: GpoPackageIn, request: Request, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)) -> Response:
    """ZIP für den Domänencontroller: MSI, Startskript, Einrichtungsskript (GPO) und
    Konfiguration mit einer eigenen Einladung. Der Agent installiert sich danach beim
    Start jedes Rechners in den verknüpften OUs selbst."""
    import ipaddress
    from .. import public_url

    server = (data.server or "").strip().rstrip("/") or public_url.base_url(request).rstrip("/")
    if not server.startswith(("http://", "https://")) or any(c in server for c in (" ", '"', "'", "\\")):
        raise HTTPException(status_code=422, detail="Server-Adresse mit http:// oder https:// angeben.")
    gpo_name = data.gpo_name.strip() or "RIMPERIO Agent"
    folder = data.share_folder.strip() or "RIMPERIO"
    if not gpopackage.SAFE_NAME.match(gpo_name):
        raise HTTPException(status_code=422, detail="GPO-Name: Buchstaben, Ziffern, Leerzeichen und . _ - ( ) – höchstens 64 Zeichen.")
    if not gpopackage.SAFE_FOLDER.match(folder):
        raise HTTPException(status_code=422, detail="Ordnername: Buchstaben, Ziffern und . _ - – ohne Leerzeichen.")
    site = (data.site or "").strip().replace('"', "") or "Standard"
    cidrs = [c.strip() for c in data.allowed_cidrs.replace(";", ",").split(",") if c.strip()]
    for c in cidrs:
        try:
            ipaddress.ip_network(c, strict=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Netzbereich '{c}' ist ungültig.") from exc

    row, secret = await tokens.create(
        db, name=f"GPO {gpo_name}"[:100], kind="enroll", allowed_cidrs=",".join(cidrs),
        expires_in_hours=data.expires_days * 24, max_uses=data.max_uses, created_by=user.username,
        note=f"Für die Verteilung per Active Directory (GPO '{gpo_name}', Ordner NETLOGON\\{folder}) erzeugt.")
    await db.commit()
    cfg = gpopackage.config(server, secret, site=site, site_from_ad=data.site_from_ad, insecure=data.insecure,
                            upgrade=data.upgrade, skip_domain_controllers=data.skip_domain_controllers,
                            gpo_name=gpo_name, share_folder=folder, invite_expires=row.expires_at)
    pkg = await gpopackage.build_zip(cfg)
    rmm.record("gpo.package", f"GPO-Paket „{gpo_name}“ erzeugt (Einladung {row.prefix}…, "
               f"{data.max_uses} Rechner, {data.expires_days} Tage"
               + ("" if pkg["msi"] else ", ohne MSI – lädt das Skript") + ").",
               actor=user.username, target=gpo_name, token_prefix=row.prefix)
    return Response(content=pkg["data"], media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{pkg["filename"]}"',
                             "X-Rimperio-Msi": "1" if pkg["msi"] else "0", "Cache-Control": "no-store"})
