# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.22.30.00
# Beschreibung: RIMPERIO - App-Sicherungen: Adressen für die Verwaltung und für das Gerät selbst
# ==============================================================================
"""
Welche Apps jemand hat, ist privat - darum sieht und bedient das nur ein Admin.
Das Gerät weist sich mit seinem Geräteschlüssel aus und kommt nur an die eigenen
Sicherungen (oder an die eine, die ihm gerade jemand zurückspielt).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_admin
from ..database import async_session, get_db
from ..limiter import limiter
from ..mdm import alerting, android, appbackup, commands, engine
from ..mdm import org as orgs
from ..models import MdmAppBackup, MdmDevice, User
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
    for device in (await db.execute(select(MdmDevice).where(MdmDevice.platform == "android").order_by(MdmDevice.name, MdmDevice.id))).scalars():
        row = await appbackup.summary(db, device, await orgs.find(db, device.tenant_id))
        if row["backups"] or device.status == "enrolled":
            out.append({**row, "name": alerting.device_name(device), "user_name": device.user_name or "",
                        "child": await appbackup.of_child(db, device.id)})
    return {"mode": orgs.settings(org)["mode"], "devices": out}


@router.get("/devices/{device_id}/backups")
async def of_device(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    return {**await appbackup.summary(db, device, await orgs.find(db, device.tenant_id)), "rows": await appbackup.listing(db, device)}


@router.post("/devices/{device_id}/backups/run")
async def run(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    state = await appbackup.summary(db, device, await orgs.find(db, device.tenant_id))
    if not state["active"] or not state["enrolled"] or not state["ready"]:
        raise HTTPException(status_code=409, detail=state["problem"] or "App-Sicherungen sind für dieses Gerät ausgeschaltet.")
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
# Gerät
# =============================================================================
def _no(exc: Exception) -> JSONResponse:
    return _refused(exc) if isinstance(exc, android.Refused) else JSONResponse({"error": str(exc)}, status_code=409)


TROUBLE = (android.Refused, appbackup.BackupError)


async def _who(request: Request, db: AsyncSession, *, lock: bool = False):
    return await android.identify(db, request.headers.get("authorization") or "", lock=lock)


@router.get("/android/backup/marks", include_in_schema=False)
async def marks(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await _who(request, db)
        return await appbackup.marks(db, device)
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/backup", include_in_schema=False)
async def begin(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        await _who(request, db)
        data: Dict[str, Any] = await _json(request, SCEP_LIMIT)
        device, org = await _who(request, db, lock=True)
        out = await appbackup.begin(db, device, org, data)
        await db.commit()
        return out
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.put("/android/backup/files/{sha256}", include_in_schema=False)
async def upload(request: Request, sha256: str):
    # Ohne offene Datenbankverbindung: Eine große App lädt minutenlang.
    try:
        async with async_session() as db:
            device, _ = await _who(request, db)
            tenant_id, size = device.tenant_id, await appbackup.wanted(db, device, sha256)
        await appbackup.receive(tenant_id, sha256, size, request.stream())
        return {"ok": True}
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/backup/{backup_id}/done", include_in_schema=False)
async def done(request: Request, backup_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db, lock=True)
        await appbackup.finish(db, device, org, backup_id)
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
        device, _ = await _who(request, db, lock=True)
        if isinstance(data.get("restored"), dict):
            name, error = (appbackup._text(data["restored"].get(k), n) for k, n in (("name", 255), ("error", 300)))
            commands.event(db, device, "app_restore", f"„{name}“ am Gerät wiederhergestellt." if not error else
                           f"„{name}“ ließ sich am Gerät nicht wiederherstellen: {error}",
                           level="error" if error else "info", actor=device.user_name or "Gerät")
        else:
            appbackup.note(device, data)
        await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        await db.rollback()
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
        path = appbackup.blob(owner, sha256) if sha256 in {p["sha256"] for p in appbackup.parts(row)} else None
        if path is None:
            raise android.Refused(404, "Unbekannt")
        return FileResponse(path, media_type="application/octet-stream")
    except TROUBLE as exc:
        return _no(exc)
