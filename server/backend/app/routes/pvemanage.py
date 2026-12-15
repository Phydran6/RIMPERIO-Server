# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Proxmox VE verwalten (Weboberfläche und App):
#               Übersicht, Gäste, Snapshots, Sicherungen, Hardware, Migration,
#               Klonen, Löschen, Knoten-Aktionen, Tasks
# ==============================================================================
"""
    GET    /api/pve/manage                                     Übersicht aller Hosts (live)
    GET    /api/pve/manage/{id}/nodes/{node}                   Knoten: Status, Speicher, Dienste, Tasks
    POST   /api/pve/manage/{id}/nodes/{node}/action            reboot | shutdown | startall | stopall (Admin)
    GET    /api/pve/manage/{id}/guests/{node}/{type}/{vmid}    ein Gast: Status, Konfiguration, Snapshots,
                                                               Sicherungen, Tasks
    POST   …/{vmid}/power                                      start | shutdown | reboot | stop | reset |
                                                               suspend | resume                    (Admin)
    PUT    …/{vmid}/config                                     Name, CPU, RAM, Autostart, Notiz, Tags (Admin)
    POST   …/{vmid}/resize                                     Platte vergrößern                     (Admin)
    POST   …/{vmid}/snapshots                                  Snapshot anlegen                      (Admin)
    POST   …/{vmid}/snapshots/{name}/rollback                  zurückrollen (Wort ROLLBACK)          (Admin)
    DELETE …/{vmid}/snapshots/{name}                           Snapshot löschen                      (Admin)
    POST   …/{vmid}/snapshots/delete                           mehrere löschen, nacheinander {names} (Admin)
    GET    /api/pve/manage/{id}/snapshot-jobs/{job}            Stand eines solchen Löschauftrags
    POST   …/{vmid}/backup                                     Sicherung jetzt (vzdump)              (Admin)
    POST   …/{vmid}/migrate                                    auf einen anderen Knoten              (Admin)
    POST   …/{vmid}/clone                                      klonen                                (Admin)
    POST   …/{vmid}/destroy                                    löschen (VM-ID als Bestätigung)       (Admin)
    POST   /api/pve/manage/{id}/restore                        Sicherung wiederherstellen            (Admin)
    POST   /api/pve/manage/{id}/backups/delete                 Sicherungsdatei löschen               (Admin)
    GET    /api/pve/manage/{id}/tasks                          letzte Tasks (Filter: node, vmid)
    GET    /api/pve/manage/{id}/task?upid=…                    Status und Protokoll eines Tasks
    POST   /api/pve/manage/{id}/task/stop                      Task abbrechen                        (Admin)

Schreibende Aufrufe liefern {"upid": …} - die App fragt damit /task ab.
"""

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, pve, pvemanage as pm
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent, PveHost, PveLink, User

router = APIRouter(prefix="/api/pve/manage", tags=["Proxmox verwalten"])

_GUEST = "/{host_id}/guests/{node}/{guest_type}/{vmid}"
_ACTION_LABEL = {"start": "gestartet", "shutdown": "heruntergefahren", "reboot": "neu gestartet",
                 "stop": "hart gestoppt", "reset": "zurückgesetzt (Reset)", "suspend": "pausiert",
                 "resume": "fortgesetzt"}
_NODE_LABEL = {"reboot": "Neustart", "shutdown": "Herunterfahren", "startall": "alle Gäste starten",
               "stopall": "alle Gäste stoppen"}


async def _host(db: AsyncSession, host_id: int) -> PveHost:
    h = await db.get(PveHost, host_id)      # Mandanten-Filter greift (app/tenancy.py)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    if not h.enabled:
        raise HTTPException(status_code=409, detail=f"Proxmox-Host „{h.name}“ ist ausgeschaltet.")
    db.expunge(h)
    return h


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _log(user: User, h: PveHost, event: str, target: str, message: str, level: str = "info", **extra) -> None:
    journal.fire(category="rmm", event=f"pve.{event}", level=level, actor=user.username,
                 target=f"{h.name}/{target}", message=message, **extra)


# =============================================================================
# Eingaben
# =============================================================================
class ConfirmIn(BaseModel):
    confirm: str = Field("", max_length=40)


class SnapshotBulkDeleteIn(BaseModel):
    names: list[str] = Field(min_length=1, max_length=100)


class NodeActionIn(ConfirmIn):
    action: str = Field(..., pattern="^(reboot|shutdown|startall|stopall)$")


class PowerIn(ConfirmIn):
    action: str = Field(..., pattern="^(start|shutdown|reboot|stop|reset|suspend|resume)$")


class ConfigIn(BaseModel):
    changes: Dict[str, Any] = Field(default_factory=dict)


class ResizeIn(BaseModel):
    disk: str = Field(..., max_length=20)
    size: str = Field(..., max_length=20)


class SnapshotIn(BaseModel):
    name: str = Field(..., max_length=40)
    description: str = Field("", max_length=500)
    vmstate: bool = False


class RollbackIn(ConfirmIn):
    start: bool = False


class BackupIn(BaseModel):
    storage: str = Field("", max_length=100)
    mode: str = Field("snapshot", pattern="^(snapshot|suspend|stop)$")
    compress: str = Field("zstd", pattern="^(zstd|lzo|gzip|0)$")
    notes: str = Field("", max_length=200)
    protected: bool = False


class MigrateIn(BaseModel):
    target: str = Field(..., max_length=100)
    online: bool = True


class CloneIn(BaseModel):
    name: str = Field("", max_length=63)
    newid: Optional[int] = None
    full: bool = True
    target: str = Field("", max_length=100)
    storage: str = Field("", max_length=100)


class DestroyIn(ConfirmIn):
    purge: bool = True


class RestoreIn(ConfirmIn):
    node: str = Field(..., max_length=100)
    type: str = Field(..., pattern="^(qemu|lxc)$")
    volid: str = Field(..., max_length=360)
    vmid: Optional[int] = None            # leer = nächste freie ID (neuer Gast)
    overwrite: bool = False               # vorhandenen Gast mit dieser ID ersetzen (Wort RESTORE)
    storage: str = Field("", max_length=100)
    start: bool = False
    unique: bool = True


class VolumeIn(ConfirmIn):
    node: str = Field(..., max_length=100)
    volid: str = Field(..., max_length=360)


class TaskStopIn(BaseModel):
    upid: str = Field(..., max_length=300)


# =============================================================================
# Übersicht und Knoten
# =============================================================================
@router.get("")
async def overview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    """Alle Proxmox-Hosts live: Knoten, Gäste (mit zugeordnetem Rechner), Speicher."""
    hosts = (await db.execute(select(PveHost).order_by(PveHost.name))).scalars().all()
    links = (await db.execute(select(PveLink, Agent).join(Agent, Agent.id == PveLink.agent_id))).all()
    by_guest = {(l.host_id, int(l.vmid)): {"agent_uid": a.agent_uid, "hostname": a.hostname} for l, a in links}
    for h in hosts:
        db.expunge(h)
    active = [h for h in hosts if h.enabled]
    results = list(await asyncio.gather(*(pm.overview(h) for h in active)))
    for r in results:
        for g in r["guests"]:
            g["agent"] = by_guest.get((r["host_id"], g["vmid"]))
    off = [{"host_id": h.id, "host": h.name, "url": h.url, "disabled": True, "nodes": [], "guests": [],
            "templates": [], "storages": [], "error": None} for h in hosts if not h.enabled]
    return {"hosts": results + off,
            "totals": {"nodes": sum(len(r["nodes"]) for r in results),
                       "guests": sum(len(r["guests"]) for r in results),
                       "running": sum(1 for r in results for g in r["guests"] if g["status"] == "running")}}


@router.get("/{host_id}/nodes/{node}")
async def node_detail(host_id: int, node: str, db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_user)):
    h = await _host(db, host_id)
    try:
        return await pm.node_detail(h, node)
    except pve.PveError as exc:
        raise _bad(exc) from exc


@router.post("/{host_id}/nodes/{node}/action", status_code=202)
async def node_action(host_id: int, node: str, data: NodeActionIn, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.node_action(h, node, data.action, data.confirm)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, f"node.{data.action}", node, level="warning",
         message=f"Proxmox-Knoten {node} ({h.name}): {_NODE_LABEL[data.action]} angestoßen.")
    return {"upid": upid}


# =============================================================================
# Gäste
# =============================================================================
@router.get(_GUEST)
async def guest(host_id: int, node: str, guest_type: str, vmid: int, db: AsyncSession = Depends(get_db),
                _: User = Depends(get_current_user)):
    h = await _host(db, host_id)
    try:
        out = await pm.guest_detail(h, node, guest_type, vmid)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    row = (await db.execute(select(PveLink, Agent).join(Agent, Agent.id == PveLink.agent_id)
                            .where(PveLink.host_id == h.id, PveLink.vmid == vmid))).first()
    out["agent"] = {"agent_uid": row[1].agent_uid, "hostname": row[1].hostname} if row else None
    out["host_id"], out["host"], out["default_storage"] = h.id, h.name, h.default_storage or ""
    return out


@router.post(_GUEST + "/power", status_code=202)
async def power(host_id: int, node: str, guest_type: str, vmid: int, data: PowerIn,
                db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.power(h, node, guest_type, vmid, data.action, data.confirm)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, f"guest.{data.action}", f"{node}/{vmid}",
         level="warning" if data.action in ("stop", "reset") else "info",
         message=f"Proxmox-Gast {vmid} ({h.name}/{node}) {_ACTION_LABEL[data.action]}.")
    return {"upid": upid}


@router.put(_GUEST + "/config")
async def config(host_id: int, node: str, guest_type: str, vmid: int, data: ConfigIn,
                 db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.update_config(h, node, guest_type, vmid, data.changes)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "guest.config", f"{node}/{vmid}", detail={"changes": data.changes},
         message=f"Proxmox-Gast {vmid} ({h.name}/{node}) geändert: {', '.join(sorted(data.changes))}.")
    return {"upid": upid}


@router.post(_GUEST + "/resize", status_code=202)
async def resize(host_id: int, node: str, guest_type: str, vmid: int, data: ResizeIn,
                 db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.resize_disk(h, node, guest_type, vmid, data.disk, data.size)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "guest.resize", f"{node}/{vmid}",
         message=f"Laufwerk {data.disk} von Proxmox-Gast {vmid} ({h.name}/{node}) auf {data.size} vergrößert.")
    return {"upid": upid}


@router.post(_GUEST + "/snapshots", status_code=202)
async def snapshot_create(host_id: int, node: str, guest_type: str, vmid: int, data: SnapshotIn,
                          db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.snapshot_create(h, node, guest_type, vmid, data.name, data.description, data.vmstate)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "snapshot.created", f"{node}/{vmid}",
         message=f"Snapshot „{data.name}“ von Proxmox-Gast {vmid} ({h.name}/{node}) angelegt.")
    return {"upid": upid}


@router.post(_GUEST + "/snapshots/{name}/rollback", status_code=202)
async def snapshot_rollback(host_id: int, node: str, guest_type: str, vmid: int, name: str, data: RollbackIn,
                            db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    if data.confirm != "ROLLBACK":
        raise HTTPException(status_code=400, detail="Bestätigung fehlt: bitte „ROLLBACK“ eingeben.")
    h = await _host(db, host_id)
    try:
        upid = await pm.snapshot_rollback(h, node, guest_type, vmid, name, data.start)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "snapshot.rollback", f"{node}/{vmid}", level="warning",
         message=f"Proxmox-Gast {vmid} ({h.name}/{node}) auf Snapshot „{name}“ zurückgerollt.")
    return {"upid": upid}


@router.post(_GUEST + "/snapshots/delete", status_code=202)
async def snapshot_bulk_delete(host_id: int, node: str, guest_type: str, vmid: int, data: SnapshotBulkDeleteIn,
                               db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    """Mehrere Snapshots löschen - nacheinander im Hintergrund (Proxmox sperrt
    den Gast je Löschung). Den Stand liefert GET /{host_id}/snapshot-jobs/{job}."""
    h = await _host(db, host_id)
    try:
        job = pm.start_snapshot_bulk_delete(h, node, guest_type, vmid, data.names, user.username)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "snapshot.bulk_delete", f"{node}/{vmid}",
         message=f"{job['total']} Snapshot(s) von Proxmox-Gast {vmid} ({h.name}/{node}) werden gelöscht: "
                 + ", ".join(i["name"] for i in job["items"])[:400] + ".")
    return {"job": job}


@router.get("/{host_id}/snapshot-jobs/{job_id}")
async def snapshot_bulk_job(host_id: int, job_id: str, db: AsyncSession = Depends(get_db),
                            _: User = Depends(get_current_user)):
    h = await _host(db, host_id)
    job = pm.snapshot_job(job_id)
    if job is None or job["host_id"] != h.id:
        raise HTTPException(status_code=404, detail="Unbekannter Löschauftrag (nach einem Neustart des Servers vergessen).")
    return {"job": job}


@router.delete(_GUEST + "/snapshots/{name}")
async def snapshot_delete(host_id: int, node: str, guest_type: str, vmid: int, name: str,
                          db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.snapshot_delete(h, node, guest_type, vmid, name)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "snapshot.deleted", f"{node}/{vmid}",
         message=f"Snapshot „{name}“ von Proxmox-Gast {vmid} ({h.name}/{node}) gelöscht.")
    return {"upid": upid}


@router.post(_GUEST + "/backup", status_code=202)
async def backup(host_id: int, node: str, guest_type: str, vmid: int, data: BackupIn,
                 db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.backup_now(h, node, guest_type, vmid, data.storage, data.mode, data.compress,
                                   data.notes, data.protected)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "backup.started", f"{node}/{vmid}",
         message=f"Sicherung (vzdump, {data.mode}) von Proxmox-Gast {vmid} ({h.name}/{node}) gestartet"
                 f"{' nach ' + (data.storage or h.default_storage) if (data.storage or h.default_storage) else ''}.")
    return {"upid": upid}


@router.post(_GUEST + "/migrate", status_code=202)
async def migrate(host_id: int, node: str, guest_type: str, vmid: int, data: MigrateIn,
                  db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.migrate(h, node, guest_type, vmid, data.target, data.online)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "guest.migrate", f"{node}/{vmid}", level="warning",
         message=f"Proxmox-Gast {vmid} ({h.name}) wird von {node} nach {data.target} migriert.")
    return {"upid": upid}


@router.post(_GUEST + "/clone", status_code=202)
async def clone(host_id: int, node: str, guest_type: str, vmid: int, data: CloneIn,
                db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        result = await pm.clone(h, node, guest_type, vmid, data.name, data.newid, data.full, data.target, data.storage)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "guest.clone", f"{node}/{vmid}",
         message=f"Proxmox-Gast {vmid} ({h.name}/{node}) wird als {result['vmid']} "
                 f"{('„' + data.name + '“ ') if data.name else ''}geklont.")
    return result


@router.post(_GUEST + "/destroy", status_code=202)
async def destroy(host_id: int, node: str, guest_type: str, vmid: int, data: DestroyIn,
                  db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        upid = await pm.destroy(h, node, guest_type, vmid, data.confirm, data.purge)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    link = (await db.execute(select(PveLink).where(PveLink.host_id == h.id, PveLink.vmid == vmid))).scalar_one_or_none()
    if link is not None:
        await db.delete(link)
        await db.commit()
    _log(user, h, "guest.destroyed", f"{node}/{vmid}", level="warning",
         message=f"Proxmox-Gast {vmid} ({h.name}/{node}) gelöscht.")
    return {"upid": upid}


@router.post("/{host_id}/restore", status_code=202)
async def restore(host_id: int, data: RestoreIn, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)):
    force = data.overwrite
    if force and not data.vmid:
        raise HTTPException(status_code=400, detail="Zum Überschreiben die VM-ID des vorhandenen Gastes angeben.")
    if force and data.confirm != "RESTORE":
        raise HTTPException(status_code=400, detail="Über einen vorhandenen Gast wiederherstellen überschreibt ihn: "
                                                    "bitte „RESTORE“ eingeben.")
    h = await _host(db, host_id)
    try:
        result = await pm.restore(h, data.node, data.type, data.volid, data.vmid, data.storage, force=force,
                                  start=data.start, unique=data.unique)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "backup.restore", f"{data.node}/{result['vmid']}", level="warning" if force else "info",
         message=f"Sicherung {data.volid} wird auf {h.name}/{data.node} als Gast {result['vmid']} "
                 f"{'(überschreibt den vorhandenen) ' if force else ''}wiederhergestellt.")
    return result


@router.post("/{host_id}/backups/delete")
async def backup_delete(host_id: int, data: VolumeIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)):
    if data.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Bestätigung fehlt: bitte „DELETE“ eingeben.")
    h = await _host(db, host_id)
    try:
        upid = await pm.backup_delete(h, data.node, data.volid)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "backup.deleted", data.node, level="warning",
         message=f"Sicherung {data.volid} auf {h.name}/{data.node} gelöscht.")
    return {"upid": upid}


# =============================================================================
# Tasks
# =============================================================================
@router.get("/{host_id}/tasks")
async def tasks(host_id: int, node: str = Query("", max_length=100), vmid: Optional[int] = Query(None),
                limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                _: User = Depends(get_current_user)):
    h = await _host(db, host_id)
    try:
        if node:
            pm.check_node(node)
        return {"items": await pm.tasks(h, node, vmid, limit)}
    except pve.PveError as exc:
        raise _bad(exc) from exc


@router.get("/{host_id}/task")
async def task(host_id: int, upid: str = Query(..., max_length=300), db: AsyncSession = Depends(get_db),
               _: User = Depends(get_current_user)):
    h = await _host(db, host_id)
    try:
        return await pm.task_detail(h, upid)
    except pve.PveError as exc:
        raise _bad(exc) from exc


@router.post("/{host_id}/task/stop")
async def task_stop(host_id: int, data: TaskStopIn, db: AsyncSession = Depends(get_db),
                    user: User = Depends(get_current_admin)):
    h = await _host(db, host_id)
    try:
        await pm.stop_task(h, data.upid)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    _log(user, h, "task.stopped", pve.node_of_upid(data.upid, "?"), message=f"Proxmox-Task {data.upid} abgebrochen.")
    return {"status": "ok"}
