# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2027.01.01.04.00.00
# Beschreibung: RIMPERIO - Live zusehen: Backup-Läufe, NAS, Patches, Proxmox, Container ... in der Form von live.py
# ==============================================================================
"""
Übersetzt Aufträge, die ihren Zustand selbst führen, in die Form von ``live.view``.

Jede Quelle kann zweierlei: auflisten, was läuft oder eben fertig wurde, und zu einer Kennung („backup:12“) das
Protokoll liefern. Was in der Datenbank steht, filtert die Mandantentrennung (``tenancy``) wie überall von selbst;
was nur im Speicher liegt und dem Server gehört (Container, Netzwerksuche, Updates), sieht nur der Betreiber.
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy import desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import live, modules, tenancy
from .models import Agent, BackupJob, BackupRun, Command, DbMigration, MdmCommand, MdmDevice, NasDevice, NasJob, PatchRun, PveHost

logger = logging.getLogger("rimperio.live")

RECENT = timedelta(hours=1)                 # so lange stehen fertige Aufträge noch in der Liste
EACH = 40                                   # höchstens je Quelle
TAIL = 600                                  # Zeilen im Protokoll

AREAS: Dict[str, Tuple[str, Tuple[str, ...]]] = {      # Bereich: (Name, Module - leer = immer)
    "phone": ("Handys", (modules.MDM,)),
    "backup": ("Backups", ()),
    "nas": ("NAS", (modules.RMM,)),
    "patch": ("Updates auf Geräten", (modules.RMM,)),
    "database": ("Datenbank-Updates", (modules.RMM,)),
    "proxmox": ("Proxmox", (modules.RMM,)),
    "command": ("Aufträge an Rechner", (modules.RMM, modules.LOGS)),
    "network": ("Netzwerk", (modules.RMM,)),
    "logs": ("Logs", (modules.LOGS,)),
    "container": ("Container des Servers", ()),
    "server": ("RIMPERIO-Server", ()),
}

Row = Dict[str, Any]


def allowed(area: str) -> bool:
    needs = AREAS.get(area, ("", ()))[1]
    return not needs or modules.active(*needs)


def provider() -> bool:
    return tenancy.current() in (None, tenancy.UNASSIGNED)


def _when(value: Any) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.utcfromtimestamp(value)
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at.astimezone(timezone.utc).replace(tzinfo=None) if at.tzinfo else at


def _fresh(finished: Any) -> bool:
    at = _when(finished)
    return at is None or datetime.utcnow() - at < RECENT


def lines(entries: Any) -> List[Row]:
    """Protokoll in einer Form: {at, level, text}."""
    out = []
    for e in entries or []:
        e = e if isinstance(e, dict) else {"text": e}
        out.append({"at": e.get("at") or e.get("ts"), "level": e.get("level") or "info", "text": str(e.get("text") or "")[:2000]})
    return out[-TAIL:]


def text_lines(text: Any) -> List[Row]:
    """Ausgabe eines Programms. Ein „\\r“ überschreibt die Zeile, wie im Terminal."""
    from .pveterm import strip_ansi
    rows = [strip_ansi(r.rstrip("\r").rsplit("\r", 1)[-1]).rstrip() for r in str(text or "")[-200_000:].split("\n")]
    while rows and not rows[-1]:
        rows.pop()
    return [{"at": None, "level": "output", "text": r[:2000]} for r in rows][-TAIL:]


def _last(entries: Any) -> str:
    return str(entries[-1].get("text") or "")[:300] if entries and isinstance(entries[-1], dict) else ""


# =============================================================================
# Eigene Läufe (live.py)
# =============================================================================
def _mine(run: live.Run) -> bool:
    scope = tenancy.current()
    return scope is None or run.tenant_id == (scope or None)


async def _runs(db: AsyncSession) -> List[Row]:
    return [r.public() for r in live.every() if _mine(r) and (r.open or _fresh(r.finished_at))]


async def _run(db: AsyncSession, key: str, after: int) -> Optional[Tuple[Row, List[Row]]]:
    run = live.get(f"run:{key}")
    return (run.public(), [x for x in run.lines if x["n"] > after]) if run is not None and _mine(run) else None


# =============================================================================
# Backup-Läufe
# =============================================================================
BACKUP_STATE = {"running": "running", "waiting": "running", "paused": "waiting", "done": "done", "error": "error", "deleted": "done"}


def _backup_entries(r: BackupRun) -> List[dict]:
    """Protokoll, wie es gerade ist. Bei mehreren Orten holt der erste Lauf die Daten: Bis ein Ort dran ist, zeigt er dessen Protokoll."""
    if r.status not in ("running", "waiting", "paused"):
        return r.log or []
    log = live.noted("backup", r.id)
    log = log if log is not None and len(log) >= len(r.log or []) else r.log or []
    return log or (live.noted("backup", r.batch_id) if r.batch_id else None) or []


def _backup(r: BackupRun, job: BackupJob) -> Row:
    log, det, src = _backup_entries(r), r.detail or {}, job.source or {}
    about = [f"backupjob:{job.id}"]
    about += [f"{name}:{src[key]}" for key, name in (("device_id", "mdm"), ("nas_id", "nas"), ("agent_uid", "agent"), ("host_id", "pve"),
                                                     ("fritz_id", "fritz")) if src.get(key)]
    parts, state = det.get("parts_total"), BACKUP_STATE.get(r.status, "running")
    flow = live.flowing("backup", r.id) if state == "running" else None
    if flow is None and state == "running" and r.batch_id and not r.log and not live.noted("backup", r.id):
        flow = live.flowing("backup", r.batch_id)
    done, total, percent = (len(det.get("parts_done") or []), parts, None) if parts else (None, None, None)
    if flow and flow["total"]:
        percent = min(100, int(100 * flow["done"] / flow["total"]))
    step = _last(log)
    if flow:
        step = f"{live.size(flow['done'])}{' von ' + live.size(flow['total']) if flow['total'] else ''} {flow['verb']}"
    return live.view(f"backup:{r.id}", "phone" if job.kind == "mdm_device" and allowed("phone") else "backup", about, "Backup", job.name,
                     f"/backups/runs?job={job.id}", state, step=r.error or step if state == "error" else step, done=done, total=total,
                     percent=percent, size_done=flow["done"] if flow else None, rate=flow["rate"] if flow else None, started=r.started_at, finished=r.finished_at, last=_last(log))


async def _backups(db: AsyncSession) -> List[Row]:
    rows = (await db.execute(select(BackupRun, BackupJob).join(BackupJob, BackupJob.id == BackupRun.job_id).where(
        or_(BackupRun.status.in_(("running", "waiting", "paused")), BackupRun.finished_at > datetime.utcnow() - RECENT),
        BackupRun.status != "deleted").order_by(desc(BackupRun.id)).limit(EACH))).all()
    return [_backup(r, job) for r, job in rows]


async def _backup_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(BackupRun, BackupJob).join(BackupJob, BackupJob.id == BackupRun.job_id)
                              .where(BackupRun.id == int(key)))).first()
    if found is None:
        return None
    r, job = found
    head = _backup(r, job)
    return head, lines(_backup_entries(r)) + await _command_output(db, r.command_id if head["open"] else None)


# =============================================================================
# NAS, Patches, Datenbanken
# =============================================================================
NAS_TITLES = {"dsm_update": "DSM-Update", "package_update": "Paket-Updates", "snmp_enable": "SNMP einschalten", "config_backup": "Konfiguration sichern",
              "container_update": "Container-Updates", "container_action": "Container", "project_action": "Projekt", "project_save": "Projekt ändern"}


def _log_of(kind: str, row: Any, is_open: bool) -> List[dict]:
    noted = live.noted(kind, row.id) if is_open else None
    return noted if noted is not None and len(noted) >= len(row.log or []) else row.log or []


def _nas(j: NasJob, nas: NasDevice) -> Row:
    log = _log_of("nas", j, j.status == "running")
    return live.view(f"nas:{j.id}", "nas", [f"nas:{nas.id}"], NAS_TITLES.get(j.kind, "Vorgang"), nas.name, f"/devices/nas/{nas.id}",
                     j.status if j.status in live.STATES else "running", step=j.error or _last(log), started=j.started_at,
                     finished=j.finished_at, last=_last(log))


async def _nas_jobs(db: AsyncSession) -> List[Row]:
    rows = (await db.execute(select(NasJob, NasDevice).join(NasDevice, NasDevice.id == NasJob.nas_id).where(
        or_(NasJob.status == "running", NasJob.finished_at > datetime.utcnow() - RECENT)).order_by(desc(NasJob.id)).limit(EACH))).all()
    return [_nas(j, nas) for j, nas in rows]


async def _nas_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(NasJob, NasDevice).join(NasDevice, NasDevice.id == NasJob.nas_id).where(NasJob.id == int(key)))).first()
    return (_nas(*found), lines(_log_of("nas", found[0], found[0].status == "running"))) if found else None


PATCH_STEPS = {"pending": "Wird vorbereitet", "snapshotting": "Sicherung vorher", "baseline": "Zustand vorher", "installing": "Installation",
               "rebooting": "Neustart", "settling": "Kommt zur Ruhe", "verifying": "Prüfung", "rolling_back": "Wird zurückgerollt",
               "succeeded": "Erfolgreich", "failed": "Fehlgeschlagen", "rolled_back": "Zurückgerollt", "cancelled": "Abgebrochen"}
PATCH_ORDER = ("pending", "snapshotting", "baseline", "installing", "rebooting", "settling", "verifying")
ENDED = {"succeeded": "done", "failed": "error", "rolled_back": "error", "dryrun_failed": "error", "cancelled": "canceled"}


def _patch(r: PatchRun, agent: Agent) -> Row:
    state = ENDED.get(r.status, "running")
    log = _log_of("patch", r, state == "running")
    at = PATCH_ORDER.index(r.status) if r.status in PATCH_ORDER else None
    return live.view(f"patch:{r.id}", "patch", [f"agent:{agent.agent_uid}"], "Updates installieren", agent.hostname, f"/rmm/agents/{agent.agent_uid}",
                     state, step=r.error or PATCH_STEPS.get(r.status, r.status), done=at, total=len(PATCH_ORDER) if at is not None else None,
                     started=r.started_at or r.created_at, finished=r.finished_at, last=_last(log))


async def _patches(db: AsyncSession) -> List[Row]:
    from . import patchmgmt
    rows = (await db.execute(select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id).where(
        or_(PatchRun.status.in_(patchmgmt.ACTIVE_RUN), PatchRun.finished_at > datetime.utcnow() - RECENT))
        .order_by(desc(PatchRun.id)).limit(EACH))).all()
    return [_patch(r, a) for r, a in rows]


async def _patch_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id).where(PatchRun.id == int(key)))).first()
    if found is None:
        return None
    head = _patch(*found)
    return head, lines(_log_of("patch", found[0], head["open"])) + await _stage_output(db, found[0], head["open"])


def _database(m: DbMigration, agent: Agent) -> Row:
    from . import dbmigrate
    state = ENDED.get(m.status, "waiting" if m.status in dbmigrate.WAITING + ("new",) else "running")
    log = _log_of("db", m, state in live.OPEN)
    return live.view(f"db:{m.id}", "database", [f"agent:{agent.agent_uid}", f"dbupdate:{m.id}"], "Datenbank-Update", f"{agent.hostname}: {m.container}",
                     f"/rmm/db-updates?id={m.id}", state, step=m.error or dbmigrate.STATUS_LABEL.get(m.status, m.status),
                     started=m.created_at, finished=m.finished_at, updated=m.stage_since, last=_last(log))


async def _databases(db: AsyncSession) -> List[Row]:
    from . import dbmigrate
    # Was auf eine Freigabe wartet, kann Wochen liegen - zu sehen gibt es da nichts.
    rows = (await db.execute(select(DbMigration, Agent).join(Agent, Agent.id == DbMigration.agent_id).where(
        or_(DbMigration.status.in_(dbmigrate.ACTIVE), DbMigration.finished_at > datetime.utcnow() - RECENT))
        .order_by(desc(DbMigration.id)).limit(EACH))).all()
    return [_database(m, a) for m, a in rows]


async def _database_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(DbMigration, Agent).join(Agent, Agent.id == DbMigration.agent_id).where(DbMigration.id == int(key)))).first()
    if found is None:
        return None
    head = _database(*found)
    return head, lines(_log_of("db", found[0], head["open"])) + await _stage_output(db, found[0], head["open"])


# =============================================================================
# Aufträge an Rechner
# =============================================================================
COMMANDS = {"shell": "Befehl", "patch_scan": "Suche nach Updates", "docker_scan": "Suche nach Container-Updates", "patch_apply": "Updates installieren",
            "docker_update": "Container-Update", "docker_release": "Sicherung freigeben", "health_snapshot": "Zustand prüfen", "reboot": "Neustart",
            "software_inventory": "Software-Inventar", "uninstall": "Agent entfernen", "agent_update": "Agent-Update"}
QUIET_COMMANDS = ("tunnel",)                # Wege, keine Vorgänge
OWNED_COMMANDS = ("patch", "dbmigrate")       # stehen beim Lauf, zu dem sie gehören


async def _command_output(db: AsyncSession, command_id: Optional[int]) -> List[Row]:
    """Was der laufende Auftrag am Rechner gerade ausgibt."""
    text = live.shown(command_id) if command_id else ""
    return text_lines(text)[-200:]


async def _stage_output(db: AsyncSession, row: Any, is_open: bool) -> List[Row]:
    ids = [v for v in (row.commands or {}).values() if isinstance(v, int)]
    return await _command_output(db, max(ids)) if is_open and ids else []


def _command(c: Command, agent: Agent) -> Row:
    state = {"pending": "waiting", "running": "running", "done": "done", "timeout": "error"}.get(c.status, "error")
    if c.status == "done" and c.exit_code not in (0, None):
        state = "error"
    step = {"pending": "Wartet auf den Rechner", "running": "Läuft", "timeout": "Zeitlimit überschritten"}.get(c.status, "")
    if not step and c.exit_code is not None:
        step = "Fertig" if c.exit_code == 0 else f"Beendet mit Code {c.exit_code}"
    # Den Befehl selbst nie zeigen: Darin können Schlüssel stehen.
    return live.view(f"command:{c.id}", "command", [f"agent:{agent.agent_uid}"], c.source or COMMANDS.get(c.kind, "Auftrag"), agent.hostname,
                     f"/rmm/agents/{agent.agent_uid}", state, step=step, started=c.picked_at or c.created_at, finished=c.finished_at)


async def _commands(db: AsyncSession) -> List[Row]:
    now = datetime.utcnow()
    rows = (await db.execute(select(Command, Agent).join(Agent, Agent.id == Command.agent_id).where(
        Command.kind.notin_(QUIET_COMMANDS), Command.created_by.notin_(OWNED_COMMANDS),
        Command.id.notin_(select(BackupRun.command_id).where(BackupRun.command_id.isnot(None))),
        or_(Command.status == "running", (Command.status == "pending") & (Command.created_at > now - timedelta(days=1)),
            Command.finished_at > now - RECENT)).order_by(desc(Command.id)).limit(EACH))).all()
    return [_command(c, a) for c, a in rows]


async def _command_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(Command, Agent).join(Agent, Agent.id == Command.agent_id).where(Command.id == int(key)))).first()
    if found is None:
        return None
    c, agent = found
    if c.status in ("pending", "running"):
        return _command(c, agent), text_lines(live.shown(c.id))
    errors = [{**row, "level": "error"} for row in text_lines(c.stderr)]
    if str(c.stdout or "").lstrip()[:1] in ("{", "[") and c.kind != "shell":        # Daten für die Auswertung, nichts zum Lesen
        return _command(c, agent), [{"at": live.iso(c.finished_at), "level": "success", "text": "Ergebnis ist da und ausgewertet."}] + errors
    return _command(c, agent), (text_lines(c.stdout) + errors)[-TAIL:]


# =============================================================================
# Aufträge an Handys
# =============================================================================
async def _phones(db: AsyncSession) -> List[Row]:
    """Was von Hand bestellt wurde und noch auf das Handy wartet oder eben zurückkam. Läuft es, zeigt es der Lauf aus mdm/watch.py."""
    from .mdm import commands
    now = datetime.utcnow()
    rows = (await db.execute(select(MdmCommand, MdmDevice).join(MdmDevice, MdmDevice.id == MdmCommand.device_id).where(
        MdmCommand.origin == "user", or_(MdmCommand.status.in_(commands.OPEN), MdmCommand.finished_at > now - RECENT))
        .order_by(desc(MdmCommand.id)).limit(EACH))).all()
    busy = {a for r in live.every() if r.area == "phone" and r.open for a in r.about}
    return [_phone(c, d) for c, d in rows if not (c.status in commands.OPEN and c.kind in WATCHED and f"mdm:{d.id}" in busy)]


WATCHED = ("app_backup", "app_restore", "file_restore", "data_restore", "transfer")


def _phone(c: MdmCommand, d: MdmDevice) -> Row:
    from .mdm import alerting, commands
    state = {"done": "done", "error": "error", "canceled": "canceled", "sent": "running"}.get(c.status, "waiting")
    step = c.error or str((c.result or {}).get("text") or "") if state != "waiting" else "Wartet auf das Handy"
    return live.view(f"phone:{c.id}", "phone", [f"mdm:{d.id}"], commands.label(c.kind), alerting.device_name(d), f"/mdm/devices/{d.id}", state,
                     step=step or ("Liegt beim Handy" if state == "running" else ""), started=c.created_at, finished=c.finished_at)


async def _phone_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    found = (await db.execute(select(MdmCommand, MdmDevice).join(MdmDevice, MdmDevice.id == MdmCommand.device_id)
                              .where(MdmCommand.id == int(key)))).first()
    if found is None:
        return None
    c, d = found
    head = _phone(c, d)
    log = [{"at": live.iso(c.created_at), "text": "Bestellt" + (f" von {c.created_by}" if c.created_by else "")},
           {"at": live.iso(c.sent_at), "text": "Vom Handy abgeholt"} if c.sent_at else None,
           {"at": live.iso(c.finished_at), "level": {"error": "error", "canceled": "warning"}.get(c.status, "success"),
            "text": head["step"] or "Erledigt"} if c.finished_at else None]
    return head, lines([x for x in log if x])


# =============================================================================
# Proxmox
# =============================================================================
async def _hosts(db: AsyncSession) -> set:
    return set((await db.execute(select(PveHost.id))).scalars())


def _pve(kind: str, job: dict) -> Row:
    from . import pvemanage
    link, about = "/devices/proxmox/patching", [f"pve:{job['host_id']}"]
    state = {"succeeded": "done", "done": "done", "failed": "error", "error": "error", "stopped": "canceled", "partial": "error"}.get(job["status"], "running")
    if kind == "pvepatch":
        nodes = job.get("nodes") or []
        done = sum(1 for n in nodes if isinstance(n, dict) and n.get("status") in ("done", "current", "skipped", "failed"))
        return live.view(f"pvepatch:{job['id']}", "proxmox", about, "Proxmox-Knoten aktualisieren", job["host"], link, state,
                         step=job.get("error") or _last(job["log"]), done=done if nodes else None, total=len(nodes) or None,
                         started=_when(job["started_at"]), finished=_when(job["finished_at"]), last=_last(job["log"]))
    if kind == "pveupgrade":
        return live.view(f"pveupgrade:{job['id']}", "proxmox", about, "Upgrade", f"{job['host']}: {job['node']}", link, state,
                         step=job.get("error") or "", started=_when(job["started_at"]), finished=_when(job["finished_at"]))
    seen = pvemanage._job_view(job)
    return live.view(f"snapshots:{job['id']}", "proxmox", about, "Snapshots löschen", f"{job['host']}: {job['guest_type']}/{job['vmid']}",
                     "/devices/proxmox", state, step=f"{seen['done']} gelöscht" + (f", {seen['failed']} nicht" if seen["failed"] else ""),
                     done=seen["done"] + seen["failed"], total=seen["total"], started=_when(job["started_at"]), finished=_when(job["finished_at"]))


def _pve_store(kind: str) -> Dict[str, dict]:
    from . import pvemanage, pvepatch, pveterm
    return {"pvepatch": pvepatch.RUNS, "pveupgrade": pveterm.JOBS, "snapshots": pvemanage.SNAPSHOT_JOBS}[kind]


async def _proxmox(db: AsyncSession) -> List[Row]:
    found = [(k, j) for k in ("pvepatch", "pveupgrade", "snapshots") for j in _pve_store(k).values() if _fresh(j["finished_at"])]
    mine = await _hosts(db) if found else set()
    rolling = {j["host_id"] for k, j in found if k == "pvepatch" and j["status"] == "running"}
    return [_pve(k, j) for k, j in found if j["host_id"] in mine and not (k == "pveupgrade" and j["host_id"] in rolling)]


def _pve_log(kind: str) -> Callable[[AsyncSession, str], Awaitable[Optional[Tuple[Row, List[Row]]]]]:
    async def read(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
        job = _pve_store(kind).get(key)
        if job is None or job["host_id"] not in await _hosts(db):
            return None
        if kind == "pvepatch":
            log = lines(job["log"])
            log += [x for j in _pve_store("pveupgrade").values() if j["host_id"] == job["host_id"] and j["status"] == job["status"] == "running"
                    for x in text_lines(j["output"])[-200:]]
        elif kind == "pveupgrade":
            log = text_lines(job["output"]) + ([{"at": job["finished_at"], "level": "error", "text": job["error"]}] if job.get("error") else [])
        else:
            words = {"pending": "wartet", "running": "wird gelöscht", "deleting": "wird gelöscht", "deleted": "gelöscht", "failed": "nicht gelöscht"}
            log = [{"at": None, "level": "error" if i["status"] == "failed" else "info",
                    "text": f"{i['name']}: {words.get(i['status'], i['status'])}" + (f" ({i['error']})" if i.get("error") else "")} for i in job["items"]]
        return _pve(kind, job), log
    return read


# =============================================================================
# Der Server selbst - nur für den Betreiber
# =============================================================================
def _container(job: dict) -> Row:
    state = {"running": "running", "done": "done"}.get(job["status"], "error")
    return live.view(f"container:{job['component']}", "container", [f"container:{job['component']}"],
                     "Einstellungen anwenden" if job.get("kind") == "config" else "Container-Update", job["component"], "/containers", state,
                     step=job.get("message") or "", started=_when(job["started_at"]), finished=_when(job["finished_at"]))


async def _containers(db: AsyncSession) -> List[Row]:
    from . import containers
    return [_container(j) for j in containers.jobs() if _fresh(j["finished_at"])] if provider() else []


async def _container_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    from . import containers
    job = containers.job(key) if provider() else None
    return (_container(job), lines(job.get("log")) + text_lines(job.get("output"))) if job else None


def _scan() -> Row:
    from . import discovery
    s = discovery.STATE
    state = "running" if s.running else "error" if s.error else "done"
    return live.view("discovery:scan", "network", ["discovery"], "Netzwerksuche", "", "/discovery", state,
                     step=s.error or s.phase or f"{s.found} Geräte gefunden", done=s.done or None, total=s.total or None,
                     started=_when(s.started_at), finished=_when(s.finished_at))


async def _discovery(db: AsyncSession) -> List[Row]:
    from . import discovery, onboard
    if not provider():
        return []
    out = [_scan()] if discovery.STATE.running or discovery.STATE.finished_at and _fresh(discovery.STATE.finished_at) else []
    return out + [_onboard(s) for s in onboard.STATES.values() if _fresh(s.finished_at)]


async def _discovery_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    from . import discovery
    if not provider() or not discovery.STATE.started_at:
        return None
    s = discovery.STATE
    log = [{"at": live.iso(_when(s.started_at)), "text": "Suche gestartet"}] + [{"text": n} for n in s.notes]
    log.append({"level": "error", "text": s.error} if s.error else {"text": f"{s.phase or 'Fertig'}: {s.done} von {s.total}, {s.found} gefunden"})
    return _scan(), lines(log)


def _onboard(s: Any) -> Row:
    return live.view(f"onboard:{s.device_id}", "network", [f"discovered:{s.device_id}"], "Agent installieren", s.agent_hostname or f"Gerät {s.device_id}",
                     "/discovery", "running" if s.running else "done" if s.ok else "error", step=s.error or s.phase,
                     started=_when(s.started_at), finished=_when(s.finished_at))


async def _onboard_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    from . import onboard
    s = onboard.STATES.get(int(key)) if provider() else None
    if s is None:
        return None
    log = [{"level": "info" if x["ok"] else "error", "text": x["text"]} for x in s.steps]
    return _onboard(s), lines(log + ([{"level": "error", "text": s.error}] if s.error else []))


_update: Dict[str, Any] = {"at": 0.0, "state": {}}


async def _update_state() -> dict:
    """Der Host-Helfer liest dafür eine Datei - nicht für jeden Betrachter neu."""
    from . import updater
    if time.monotonic() - _update["at"] > 2:
        _update["state"], _update["at"] = await updater.read_run_state(), time.monotonic()
    return _update["state"]


UPDATE_TITLES = {"apply": "Update von RIMPERIO", "rollback": "Zurück zur vorigen Fassung", "os-upgrade": "Updates des Betriebssystems",
                 "reboot": "Neustart des Servers"}


def _update_view(s: dict) -> Optional[Row]:
    state = {"running": "running", "success": "done", "failed": "error"}.get(str(s.get("status")))
    if state is None:
        return None
    percent = s.get("progress") if isinstance(s.get("progress"), int) else None
    return live.view("update:server", "server", ["update"], UPDATE_TITLES.get(str(s.get("action")), "Wartungslauf"),
                     str(s.get("version_after") or ""), "/updates", state, step=str(s.get("message") or s.get("step") or ""), percent=percent,
                     started=_when(s.get("started_at")), updated=_when(s.get("updated_at")),
                     finished=_when(s.get("updated_at")) if state != "running" else None)


async def _updates(db: AsyncSession) -> List[Row]:
    row = _update_view(await _update_state()) if provider() else None
    return [row] if row and (row["open"] or row["finished_at"] and _fresh(row["finished_at"])) else []


async def _update_log(db: AsyncSession, key: str) -> Optional[Tuple[Row, List[Row]]]:
    from . import updater
    row = _update_view(await _update_state()) if provider() else None
    return (row, text_lines("\n".join(await updater.read_run_log(TAIL)))) if row else None


# =============================================================================
# Alles zusammen
# =============================================================================
LISTS = (_runs, _backups, _nas_jobs, _patches, _databases, _commands, _phones, _proxmox, _containers, _discovery, _updates)
LOGS: Dict[str, Callable[[AsyncSession, str], Awaitable[Optional[Tuple[Row, List[Row]]]]]] = {
    "backup": _backup_log, "nas": _nas_log, "patch": _patch_log, "db": _database_log, "command": _command_log, "phone": _phone_log,
    "pvepatch": _pve_log("pvepatch"), "pveupgrade": _pve_log("pveupgrade"), "snapshots": _pve_log("snapshots"),
    "container": _container_log, "discovery": _discovery_log, "onboard": _onboard_log, "update": _update_log,
}


async def listing(db: AsyncSession, about: str = "", areas: Tuple[str, ...] = ()) -> List[Row]:
    """Was läuft (neuestes zuerst), danach was eben fertig wurde."""
    out: List[Row] = []
    for source in LISTS:
        try:
            out += await source(db)
        except Exception as exc:                # eine Quelle, die klemmt, nimmt die anderen nicht mit
            logger.warning("Live-Ansicht, %s: %s", source.__name__, exc)
            await db.rollback()
    out = [r for r in out if allowed(r["area"]) and (not about or about in r["about"]) and (not areas or r["area"] in areas)]
    out.sort(key=lambda r: r["finished_at"] or r["started_at"] or "", reverse=True)
    out.sort(key=lambda r: not r["open"])
    return out[:200]


async def detail(db: AsyncSession, run_id: str, after: int = 0) -> Optional[Tuple[Row, List[Row], bool]]:
    """(Kopf, Zeilen, sind das nur die neuen?)"""
    kind, _, key = run_id.partition(":")
    if kind == "run":
        found = await _run(db, key, after)
    else:
        try:
            found = await LOGS[kind](db, key) if kind in LOGS else None
        except ValueError:                      # keine Nummer
            found = None
    if found is None or not allowed(found[0]["area"]):
        return None
    return found[0], found[1], kind == "run"
