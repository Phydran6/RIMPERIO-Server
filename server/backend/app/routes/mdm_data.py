# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Kontakte, Kalender, Einstellungen ... sichern, dazu der Umzug auf ein anderes Handy
# ==============================================================================
"""
Gegenstück zu ``mdm_backup`` für ``mdm/databackup.py`` und ``mdm/transfer.py``.

Was in einer Sicherung steht, gibt es hier für niemanden zu sehen, auch nicht für Admins: Die Oberfläche bekommt die
Anzahl, den Inhalt bekommt nur ein Handy.
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_admin
from ..database import async_session, get_db
from ..limiter import limiter
from ..mdm import alerting, appbackup, commands, databackup, engine, mediabackup, offsite, transfer
from ..mdm import org as orgs
from ..mdm import watch
from ..models import MdmDataBackup, User
from .mdm import _device, _get, _log
from .mdm_backup import TROUBLE, _no, _who
from .mdm_device import SCEP_LIMIT, _json

router = APIRouter(prefix="/api/mdm", tags=["Mobilgeräte"])


def _conflict(exc: Exception) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


# =============================================================================
# Verwaltung
# =============================================================================
@router.get("/devices/{device_id}/data")
async def of_device(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    return await databackup.overview(db, device, await orgs.find(db, device.tenant_id))


class RestoreIn(BaseModel):
    device_id: Optional[int] = None         # leer = das Handy, von dem der Stand stammt


@router.post("/data/{backup_id}/restore")
async def restore(backup_id: int, data: RestoreIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmDataBackup, backup_id, "Sicherung")
    target, label = await _device(db, data.device_id or row.device_id), databackup.KINDS[row.kind].label
    try:
        text = await databackup.order(db, row, target, await orgs.ensure(db, target.tenant_id), admin.username)
    except appbackup.BackupError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    await db.commit()
    engine.touch([target.id])
    name = alerting.device_name(target)
    _log(admin, "data.restore", f"{name}: {label} zurückholen", target=name)
    return {"text": text}


@router.delete("/data/{backup_id}")
async def delete(backup_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmDataBackup, backup_id, "Sicherung")
    device, label = await _device(db, row.device_id), databackup.KINDS[row.kind].label
    await databackup.remove(db, device.tenant_id, [row])
    await db.commit()
    _log(admin, "data.deleted", f"{alerting.device_name(device)}: einen Stand gelöscht ({label})")
    return {"ok": True}


@router.delete("/devices/{device_id}/data")
async def clear(device_id: int, kind: str = Query(max_length=16), db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Alle Stände einer Art vom Server löschen. Am Handy ändert sich nichts."""
    device = await _device(db, device_id)
    if kind not in databackup.KINDS:
        raise HTTPException(status_code=404, detail="Das gibt es nicht.")
    await databackup.remove(db, device.tenant_id, await databackup.rows(db, device.id, kind))
    await db.commit()
    _log(admin, "data.deleted", f"{alerting.device_name(device)}: alle Stände gelöscht ({databackup.KINDS[kind].label})", level="warning")
    return {"ok": True}


# --- Umzug ---------------------------------------------------------------------
@router.get("/devices/{device_id}/transfer")
async def offer(device_id: int, to: int = Query(), db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Was lässt sich von diesem Handy auf das Handy ``to`` holen?"""
    return await transfer.offer(db, await _device(db, device_id), await _device(db, to))


class TransferIn(BaseModel):
    device_id: int                          # dorthin
    apps: bool = False
    data: List[str] = Field(default_factory=list, max_length=20)
    files: bool = False


@router.post("/devices/{device_id}/transfer")
async def move(device_id: int, data: TransferIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    source, target = await _device(db, device_id), await _device(db, data.device_id)
    try:
        said = await transfer.order(db, source, target, await orgs.ensure(db, target.tenant_id), apps=data.apps, data=data.data,
                                    files=data.files, user=admin.username)
    except appbackup.BackupError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    await db.commit()
    engine.touch([target.id])
    name = alerting.device_name(target)
    _log(admin, "device.transfer", f"{name}: Stand von „{alerting.device_name(source)}“ holen", target=name)
    return {"text": said}


# =============================================================================
# Handy
# =============================================================================
@router.post("/android/data", include_in_schema=False)
async def declare(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, org = await _who(request, db, lock=True)
        out = await databackup.declare(db, device, org, data)
        watch.record(device, str(data.get("kind") or ""), data.get("count"), out["missing"])
        await db.commit()
        return out
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.put("/android/data/{backup_id}/content", include_in_schema=False)
async def upload(request: Request, backup_id: int):
    # Ohne offene Datenbankverbindung, solange das Handy sendet.
    try:
        async with async_session() as db:
            device, org = await _who(request, db)
            row, secret = await databackup.waiting(db, device, backup_id), await databackup.key(db, org)
            tenant_id, sha256, size, name = device.tenant_id, row.sha256, row.size, row.file
        await appbackup.receive(tenant_id, sha256, size, request.stream(), name=name, seal=databackup.seal(secret))
        async with async_session() as db:
            device, _ = await _who(request, db, lock=True)
            await databackup.uploaded(db, device, backup_id)
            await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/data", include_in_schema=False)
async def mine(request: Request, db: AsyncSession = Depends(get_db)):
    """Eigene Stände zur Auswahl am Handy."""
    try:
        device, org = await _who(request, db)
        if not await databackup.self_service(db, device, org):
            raise appbackup.BackupError("Auf diesem Handy holt die Verwaltung Daten zurück.")
        return await databackup.listing(db, device, phone=True)
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/data/forget", include_in_schema=False)
@limiter.limit("30/minute")
async def forget(request: Request, db: AsyncSession = Depends(get_db)):
    """Die Person hat eine Art am Handy ausgeschaltet und will auch die Stände auf dem Server loswerden."""
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, _ = await _who(request, db, lock=True)
        name = str(data.get("kind") or "")
        kind = databackup.KINDS.get(name)
        if name != "media" and (kind is None or not kind.phone) or await appbackup.of_child(db, device.id):
            raise appbackup.BackupError("Das geht nur in der Verwaltung.")
        if kind is None:
            await mediabackup.remove(db, device.tenant_id, await mediabackup.rows(db, device.id))
        else:
            await databackup.remove(db, device.tenant_id, await databackup.rows(db, device.id, name))
        what = f"{kind.label}: am Handy alle Stände" if kind else "Bilder und Dateien: am Handy alles"
        commands.event(db, device, "data_deleted", f"{what} auf dem Server gelöscht.", actor=device.user_name or "Gerät")
        await db.commit()
        return {"ok": True}
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)


@router.get("/android/data/{backup_id}", include_in_schema=False)
async def item(request: Request, backup_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await databackup.allowed(db, device, org, backup_id)
        return {**databackup.public(row), "sha256": row.sha256}
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/data/{backup_id}/content", include_in_schema=False)
async def content(request: Request, backup_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await _who(request, db)
        row = await databackup.allowed(db, device, org, backup_id)
        with offsite.hold():
            path, secret = await databackup.content(db, row, device, org)
            blocks = await offsite.eager(databackup.read(path, secret))
        watch.fetching(device, databackup.KINDS[row.kind].label, row.size, None)
        # „identity“: Der Stand ist schon gepackt, und die Länge soll stehen bleiben.
        return StreamingResponse(blocks, media_type="application/octet-stream",
                                 headers={"Content-Length": str(row.size), "Content-Encoding": "identity", "Cache-Control": "no-store"})
    except TROUBLE as exc:
        return _no(exc)


# --- Umzug ---------------------------------------------------------------------
@router.get("/android/transfer", include_in_schema=False)
async def plan(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await _who(request, db)
        return await transfer.plan(db, device)
    except TROUBLE as exc:
        return _no(exc)


@router.get("/android/transfer/files", include_in_schema=False)
async def transfer_files(request: Request, after: int = Query(default=0, ge=0), db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await _who(request, db)
        return await transfer.files(db, device, after)
    except TROUBLE as exc:
        return _no(exc)


@router.post("/android/transfer", include_in_schema=False)
async def report(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        await _who(request, db)
        data = await _json(request, SCEP_LIMIT)
        device, _ = await _who(request, db, lock=True)
        done = await transfer.report(db, device, data)
        await db.commit()
        if done:
            engine.touch([device.id])
        return {"ok": True}
    except TROUBLE as exc:
        await db.rollback()
        return _no(exc)
