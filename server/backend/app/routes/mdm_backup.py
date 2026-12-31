# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Sicherungen der Handys: Apps, Bilder und Dateien; Adressen für die Verwaltung und für das Gerät selbst
# ==============================================================================
"""
Welche Apps jemand hat, ist privat - darum sieht und bedient das nur ein Admin.
Das Gerät weist sich mit seinem Geräteschlüssel aus und kommt nur an die eigenen
Sicherungen (oder an die eine, die ihm gerade jemand zurückspielt).
"""
from __future__ import annotations

import contextlib
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_admin
from ..database import async_session, get_db
from ..limiter import limiter
from ..mdm import alerting, android, appbackup, commands, databackup, engine, export, mediabackup, offsite, transfer
from ..mdm import org as orgs
from ..mdm import watch
from ..models import BackupJob, BackupRun, MdmAppBackup, MdmDevice, MdmMedia, User
from .mdm import _device, _get, _log
from .mdm_device import SCEP_LIMIT, _json, _refused

router = APIRouter(prefix="/api/mdm", tags=["Mobilgeräte"])


# =============================================================================
# Verwaltung
# =============================================================================
@router.get("/backups")
async def overview(db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Je Gerät: wie viel ist gesichert, wann zuletzt, was fehlt."""
    org = await orgs.find(db, orgs.current_tenant())
    out = []
    for device in list((await db.execute(select(MdmDevice).where(MdmDevice.platform == "android").order_by(MdmDevice.name, MdmDevice.id))).scalars()):
        own = await orgs.find(db, device.tenant_id)
        row, media = await appbackup.summary(db, device, own), await mediabackup.summary(db, device, own)
        data, order = await databackup.brief(db, device, own), await transfer.running(db, device)
        if row["backups"] or media["present"] or data or device.status == "enrolled":
            out.append({**row, "name": alerting.device_name(device), "user_name": device.user_name or "",
                        "child": await appbackup.of_child(db, device.id), "used": row["used"] + media["used"],
                        "media": {k: v for k, v in media.items() if k not in ("days", "quota_gb")}, "data": data,
                        "transfer": commands.public(order) if order is not None else None})
    return {"mode": orgs.settings(org)["mode"], "kinds": databackup.choices(), "place": await offsite.status(db, org), "devices": out}


@router.get("/devices/{device_id}/backups")
async def of_device(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    return {**await appbackup.summary(db, device, await orgs.find(db, device.tenant_id)), "rows": await appbackup.listing(db, device)}


@router.post("/devices/{device_id}/backups/run")
async def run(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    state = await appbackup.summary(db, device, await orgs.find(db, device.tenant_id))
    if not state["active"] or not state["enrolled"] or not state["ready"]:
        raise HTTPException(status_code=409, detail=state["problem"] or "Von diesem Gerät wird nichts gesichert.")
    command = await commands.enqueue(db, device, "app_backup", origin="user", user=admin.username)
    await engine.wake(db, device)
    await db.commit()
    return commands.public(command)


class RestoreIn(BaseModel):
    device_id: Optional[int] = None         # leer = das Gerät, von dem die Sicherung stammt
    app: bool = True
    permissions: bool = True
    files: bool = False
    replace: bool = False                   # eine neuere Fassung vorher entfernen - ihre Daten gehen verloren


@router.post("/backups/{backup_id}/restore")
async def restore(backup_id: int, data: RestoreIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmAppBackup, backup_id, "Sicherung")
    target = await _device(db, data.device_id or row.device_id)
    try:
        command = await appbackup.order(db, row, target, data.model_dump(), admin.username)
    except appbackup.BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await engine.wake(db, target)
    await db.commit()
    name = alerting.device_name(target)
    _log(admin, "app.restore", f"{name}: „{row.name}“ wiederherstellen", target=name)
    return commands.public(command)


@router.delete("/backups/{backup_id}")
async def delete(backup_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmAppBackup, backup_id, "Sicherung")
    device, name = await _device(db, row.device_id), row.name
    await appbackup.remove(db, device.tenant_id, [row])
    await db.commit()
    _log(admin, "app.backup_deleted", f"{alerting.device_name(device)}: Sicherung von „{name}“ gelöscht")
    return {"ok": True}


# =============================================================================
# Bilder und Videos
# =============================================================================
@router.get("/devices/{device_id}/media")
async def media(device_id: int, deleted: bool = True, q: str = Query(default="", max_length=200),
                what: str = Query(default="", pattern="^(|media|files)$"), limit: int = Query(default=60, ge=1, le=200), offset: int = Query(default=0, ge=0),
                db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    return {**await mediabackup.summary(db, device, await orgs.find(db, device.tenant_id)),
            **await mediabackup.listing(db, device, deleted=deleted, q=q, what=what, limit=limit, offset=offset)}


async def _media(db: AsyncSession, media_id: int):
    row = await _get(db, MdmMedia, media_id, "Datei")
    return row, await _device(db, row.device_id)


@router.get("/media/{media_id}/thumb")
async def media_thumb(media_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row, device = await _media(db, media_id)
    return _thumb(await mediabackup.thumbnail(db, device.tenant_id, row))


def _thumb(raw: Optional[bytes]) -> Response:
    if raw is None:
        return Response(status_code=204)
    return Response(raw, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.get("/media/{media_id}/file")
async def media_file(media_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row, device = await _media(db, media_id)
    name = row.path.rsplit("/", 1)[-1]
    try:
        out = await offsite.deliver(db, device.tenant_id, row.sha256, name) if row.status == "ready" else None
    except appbackup.BackupError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if out is None:
        raise HTTPException(status_code=404, detail="Die Datei ist nicht gesichert.")
    _log(admin, "media.download", f"{alerting.device_name(device)}: gesicherte Datei heruntergeladen")
    return out


class MediaIn(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=mediabackup.MAX_RESTORE)
    device_id: Optional[int] = None         # leer = das Gerät, von dem die Dateien stammen


async def _chosen(db: AsyncSession, device: MdmDevice, ids: List[int]) -> List[MdmMedia]:
    found = list((await db.execute(select(MdmMedia).where(MdmMedia.id.in_(ids), MdmMedia.device_id == device.id))).scalars())
    if len(found) != len(set(ids)):
        raise HTTPException(status_code=404, detail="Mindestens eine Datei gibt es nicht mehr. Bitte neu laden.")
    return found


@router.post("/devices/{device_id}/media/restore")
async def media_restore(device_id: int, data: MediaIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    found = await _chosen(db, await _device(db, device_id), data.ids)
    target = await _device(db, data.device_id or device_id)
    try:
        command = await mediabackup.order(db, found, target, admin.username)
    except appbackup.BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await engine.wake(db, target)
    await db.commit()
    name = alerting.device_name(target)
    _log(admin, "media.restore", f"{name}: {len(found)} gesicherte Dateien zurückholen", target=name)
    return commands.public(command)


@router.post("/devices/{device_id}/media/delete")
async def media_delete(device_id: int, data: MediaIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    await mediabackup.remove(db, device.tenant_id, await _chosen(db, device, data.ids))
    await db.commit()
    _log(admin, "media.deleted", f"{alerting.device_name(device)}: {len(set(data.ids))} gesicherte Dateien vom Server gelöscht")
    return {"ok": True}


@router.delete("/devices/{device_id}/media")
async def media_clear(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Alle gesicherten Bilder dieses Geräts vom Server löschen. Am Gerät ändert sich nichts."""
    device = await _device(db, device_id)
    await mediabackup.remove(db, device.tenant_id, await mediabackup.rows(db, device.id))
    await db.commit()
    _log(admin, "media.deleted", f"{alerting.device_name(device)}: alle gesicherten Bilder und Dateien vom Server gelöscht", level="warning")
    return {"ok": True}


# =============================================================================
# Ganzes Gerät als Backup-Auftrag
# =============================================================================
@router.get("/devices/{device_id}/jobs")
async def jobs(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Backup-Aufträge dieses Geräts, ihre letzten Läufe und was darin steckt."""
    from .. import backupjobs as bj
    from .backupjobs import _jobs_out
    device = await _device(db, device_id)
    found = [j for j in (await db.execute(select(BackupJob).where(BackupJob.kind == "mdm_device"))).scalars()
             if (j.source or {}).get("device_id") == device.id]
    runs = (await db.execute(select(BackupRun).where(BackupRun.job_id.in_([j.id for j in found] or [0]))
                             .order_by(desc(BackupRun.started_at)).limit(20))).scalars().all()
    return {"jobs": await _jobs_out(db, found), "runs": [bj.public_run(r) for r in runs],
            "parts": export.parts(device, await orgs.find(db, device.tenant_id))}


# =============================================================================
# Gerät
# =============================================================================
def _no(exc: Exception) -> JSONResponse:
    return _refused(exc) if isinstance(exc, android.Refused) else JSONResponse({"error": str(exc)}, status_code=409)


TROUBLE = (android.Refused, appbackup.BackupError)


async def _who(request: Request, db: AsyncSession, *, lock: bool = False):
    return await android.identify(db, request.headers.get("authorization") or "", lock=lock)


async def _tell(request: Request, db: AsyncSession, what: Any, exc: Exception) -> None:
    """Abgelehnt: Das soll sehen, wer gerade zusieht."""
    if isinstance(exc, appbackup.BackupError):
        with contextlib.suppress(android.Refused):
            watch.refused((await _who(request, db))[0], what, exc)


@router.get("/android/backup/marks", include_in_schema=False)
async def marks(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await _who(request, db)
        out = await appbackup.marks(db, device)
        watch.comparing(device, len(out))
        return out
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/backup", include_in_schema=False)
async def begin(request: Request, db: AsyncSession = Depends(get_db)):
    data: Dict[str, Any] = {}
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, org = await _who(request, db, lock=True)
        out = await appbackup.begin(db, device, org, data)
        watch.app(device, data, out)
        await db.commit()
        return out
    except TROUBLE as exc:
        await db.rollback()
        await _tell(request, db, data.get("name") or data.get("package"), exc)
        return _no(exc)


@router.put("/android/backup/files/{sha256}", include_in_schema=False)
async def upload(request: Request, sha256: str):
    # Ohne offene Datenbankverbindung: Eine große App lädt minutenlang.
    try:
        async with async_session() as db:
            device, _ = await _who(request, db)
            tenant_id, size = device.tenant_id, await appbackup.wanted(db, device, sha256)
            stream, _ = watch.incoming(device, sha256, size, request.stream())
        await appbackup.receive(tenant_id, sha256, size, stream)
        return {"ok": True}
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/backup/{backup_id}/done", include_in_schema=False)
async def done(request: Request, backup_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db, lock=True)
        await appbackup.finish(db, device, org, backup_id)
        watch.app_saved(device, backup_id)
        await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.post("/android/backup/report", include_in_schema=False)
@limiter.limit("60/minute")
async def report(request: Request, db: AsyncSession = Depends(get_db)):
    """Lauf fertig oder - vom Gerät selbst angestoßen - eine App wiederhergestellt."""
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, org = await _who(request, db, lock=True)
        if isinstance(data.get("restored"), dict):
            name, error = (appbackup._text(data["restored"].get(k), n) for k, n in (("name", 255), ("error", 300)))
            commands.event(db, device, "app_restore", f"„{name}“ am Gerät wiederhergestellt." if not error else
                           f"„{name}“ ließ sich am Gerät nicht wiederherstellen: {error}",
                           level="error" if error else "info", actor=device.user_name or "Gerät")
            watch.restored(device, name, error)
        else:
            appbackup.note(device, data)
            watch.reported(device, data)
            await db.commit()
            await databackup.settings(db, device, org)
        await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.post("/android/live", include_in_schema=False)
@limiter.limit("900/minute")                # mehrere Handys hinter einer Adresse
async def live(request: Request, db: AsyncSession = Depends(get_db)):
    """Was die Verwaltungs-App gerade macht (ab 1.18.0), siehe mdm/watch.py. Bleibt nur im Speicher."""
    try:
        device, _ = await _who(request, db)
        watch.phone(device, await _json(request, SCEP_LIMIT))
        return {"ok": True}
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/backup/list", include_in_schema=False)
async def mine(request: Request, db: AsyncSession = Depends(get_db)):
    """Auswahl für die Person am Gerät."""
    try:
        device, org = await _who(request, db)
        if not (await appbackup.for_android(db, device, org) or {}).get("self"):
            raise appbackup.BackupError("Auf diesem Gerät stellt die Verwaltung Apps wieder her.")
        return [r for r in await appbackup.listing(db, device) if r["complete"]]
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/backup/{backup_id}", include_in_schema=False)
async def manifest(request: Request, backup_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await appbackup.allowed(db, device, org, backup_id)
        return {"id": row.id, "package": row.package, "name": row.name, "version": row.version, "version_code": row.version_code,
                "apks": row.apks or [], "data": row.data, "permissions": row.permissions or []}
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/backup/{backup_id}/files/{sha256}", include_in_schema=False)
async def download(request: Request, backup_id: int, sha256: str, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await appbackup.allowed(db, device, org, backup_id)
        owner = (await db.execute(select(MdmDevice.tenant_id).where(MdmDevice.id == row.device_id)
                                  .execution_options(**android.ALL))).scalar_one()
        out = await offsite.deliver(db, owner, sha256) if sha256 in {p["sha256"] for p in appbackup.parts(row)} else None
        if out is None:
            raise android.Refused(404, "Unbekannt")
        part = next(p for p in appbackup.parts(row) if p["sha256"] == sha256)
        watch.fetching(device, f"App „{row.name}“ – {part.get('name') or 'Dateien der App'}", part["size"], out)
        return out
    except TROUBLE as exc:
        return _no(exc)


# --- Bilder ------------------------------------------------------------------
MEDIA_LIMIT = 8 * 1024 * 1024               # Liste gelöschter Pfade


def _full(exc: Exception) -> JSONResponse:
    return JSONResponse({"error": str(exc)}, status_code=507) if isinstance(exc, mediabackup.Full) else _no(exc)


@router.get("/android/media/state", include_in_schema=False)
async def media_state(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        out = await mediabackup.state(db, device, org)
        watch.files(device, len(out))
        return out
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/media", include_in_schema=False)
async def media_declare(request: Request, db: AsyncSession = Depends(get_db)):
    data: Dict[str, Any] = {}
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, org = await _who(request, db, lock=True)
        out = await mediabackup.declare(db, device, org, data)
        watch.file(device, data, out)
        await db.commit()
        return out
    except TROUBLE as exc:
        await db.rollback()
        await _tell(request, db, data.get("path"), exc)
        return _full(exc)


@router.put("/android/media/files/{sha256}", include_in_schema=False)
async def media_upload(request: Request, sha256: str):
    try:
        async with async_session() as db:
            device, _ = await _who(request, db)
            tenant_id, size = device.tenant_id, await mediabackup.wanted(db, device, sha256)
            stream, name = watch.incoming(device, sha256, size, request.stream())
        await appbackup.receive(tenant_id, sha256, size, stream)
        async with async_session() as db:
            device, _ = await _who(request, db, lock=True)
            await mediabackup.uploaded(db, device, sha256)
            watch.file_saved(device, name, size)
            await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/media/gone", include_in_schema=False)
async def media_gone(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        await _who(request, db)
        data = await _json(request, MEDIA_LIMIT)
        device, org = await _who(request, db, lock=True)
        count = await mediabackup.gone(db, device, org, data.get("paths"))
        watch.gone(device, count)
        await db.commit()
        return {"count": count}
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.get("/android/media/list", include_in_schema=False)
async def media_mine(request: Request, offset: int = Query(default=0, ge=0), db: AsyncSession = Depends(get_db)):
    """Gelöschte Bilder zur Auswahl für die Person am Gerät."""
    try:
        device, org = await _who(request, db)
        if not await mediabackup.self_service(db, device, org):
            raise appbackup.BackupError("Auf diesem Gerät holt die Verwaltung Bilder zurück.")
        return await mediabackup.listing(db, device, deleted=True, offset=offset)
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/media/{media_id}", include_in_schema=False)
async def media_item(request: Request, media_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await mediabackup.allowed(db, device, org, media_id)
        return {"id": row.id, "path": row.path, "size": row.size, "modified": row.modified, "sha256": row.sha256}
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/media/{media_id}/{what}", include_in_schema=False)
async def media_content(request: Request, media_id: int, what: str, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await mediabackup.allowed(db, device, org, media_id)
        owner = (await db.execute(select(MdmDevice.tenant_id).where(MdmDevice.id == row.device_id)
                                  .execution_options(**android.ALL))).scalar_one()
        if what == "thumb":
            return _thumb(await mediabackup.thumbnail(db, owner, row))
        out = await offsite.deliver(db, owner, row.sha256) if what == "file" else None
        if out is None:
            raise android.Refused(404, "Unbekannt")
        watch.fetching(device, row.path, row.size, out)
        return out
    except TROUBLE as exc:
        return _no(exc)
