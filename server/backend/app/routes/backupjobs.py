# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Backup-Bereich (Orte inkl. STRATO HiDrive/WebDAV und Cloud-Orten,
#               Auftraege, Laeufe, Upload); Cloud-Assistent in routes/backupcloud.py
# ==============================================================================
"""
`/api/backups/…` - der Backup-Bereich. Lesen: angemeldete Benutzer; Orte,
Auftraege, Starten, Herunterladen und Wiederherstellen: Administratoren.

`PUT /api/backup-upload/{run_id}` nimmt den Datenstrom eines Agents an - ohne
Benutzeranmeldung, nur mit dem Einmal-Schluessel des Laufs (Header
``X-Upload-Token``). Der Schluessel gilt fuer genau einen Upload.
"""

import hashlib
import hmac
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import backupjobs as bj
from .. import journal, retention, vault
from ..auth import admin_from_token, get_current_admin, get_current_user
from ..database import get_db
from ..mdm import offsite
from ..models import (Agent, BackupJob, BackupRun, BackupTarget, FritzDevice, MdmDevice, NasDevice, PveHost, StoredSecret,
                      User)

router = APIRouter(prefix="/api/backups", tags=["Backup"])
upload_router = APIRouter(prefix="/api/backup-upload", tags=["Backup"])


class TargetIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(pattern="^(local|smb|sftp|ftp|ftps|s3|hidrive|webdav|sharepoint|onedrive_biz|onedrive|gdrive|dropbox)$",
                      description="Cloud-Orte (sharepoint, onedrive_biz, onedrive, gdrive, dropbox) legt nur der "
                                  "Assistent an (/api/backups/cloud/…); hier lassen sich nur Name und aktiv ändern.")
    host: str = ""
    port: Optional[int] = Field(default=None, ge=1, le=65535)
    share: str = ""
    path: str = ""
    username: str = ""
    password: str = Field(default="", description="Leer = unverändert")
    nas_id: Optional[int] = None
    options: Dict[str, Any] = Field(default_factory=dict, description=(
        "S3: region, path_style, storage_class, insecure, provider · HiDrive: protocol (webdav|sftp) · "
        "HiDrive/WebDAV/SFTP: window, window_start, window_end, streams, part_mb, small_now, ipv4 · WebDAV: insecure"))
    enabled: bool = True


class HiDriveSetupIn(BaseModel):
    target_id: Optional[int] = Field(default=None, description="Vorhandenen Ort aktualisieren (Passwort leer = hinterlegtes)")
    name: str = Field(default="STRATO HiDrive", min_length=1, max_length=128)
    username: str = ""
    password: str = ""
    path: str = "rimperio"
    options: Dict[str, Any] = Field(default_factory=dict, description="Übertragung (window, streams, …), protocol = zuerst probieren")
    enabled: bool = True


class JobIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(pattern="^(rimperio|files|nas_config|nas_task|pve|fritz_config|mdm_device)$")
    source: Dict[str, Any] = Field(default_factory=dict)
    target_id: Optional[int] = Field(default=None, description="Erster Ort (ältere Apps); maßgeblich ist target_ids")
    target_ids: List[int] = Field(default_factory=list, description=(
        "Die Orte des Auftrags (ab 0.48.0): RIMPERIO holt die Daten einmal und legt sie an jedem Ort ab - "
        "je Ort ein Lauf mit eigenem Verlauf und eigener Aufbewahrung. Fehlt es beim Ändern, bleiben die Orte "
        "(ein geänderter target_id ersetzt den ersten)."))
    encrypt: bool = True
    own_key: bool = Field(default=False, description="Eigenen Schlüssel statt des Standard-Backup-Schlüssels")
    schedule: Dict[str, Any] = Field(default_factory=lambda: {"type": "daily", "time": "02:30", "tz": "Europe/Berlin"})
    keep_last: int = Field(default=14, ge=0, le=1000, description="0 = nur nach keep_days")
    keep_days: int = Field(default=0, ge=0, le=3650)
    max_age_hours: int = Field(default=0, ge=0, le=24 * 90)
    retention: Optional[Dict[str, Any]] = Field(default=None, description=(
        "Weitere Aufbewahrung: daily, weekly, monthly, yearly (Generationen), max_days (Höchstalter), "
        "max_gb (Speichergrenze). Fehlt es beim Ändern, bleibt die bisherige; fehlt es beim Anlegen, "
        "gilt die Empfehlung (7 Tage, 4 Wochen, 12 Monate), außer keep_last/keep_days sind angegeben."))
    enabled: bool = True
    note: str = ""


# =============================================================================
# Uebersicht
# =============================================================================
@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    jobs = (await db.execute(select(BackupJob))).scalars().all()
    targets = (await db.execute(select(BackupTarget))).scalars().all()
    pj = [bj.public_job(j) for j in jobs]
    total = (await db.execute(select(func.sum(BackupRun.size_bytes)).where(BackupRun.status == "done"))).scalar() or 0
    key_id = await bj.default_key(db, create=False)
    key = await db.get(StoredSecret, key_id) if key_id else None
    return {"jobs": len(jobs), "enabled": sum(1 for j in jobs if j.enabled),
            "ok": sum(1 for j in jobs if j.last_status == "done"),
            "failed": sum(1 for j in jobs if j.last_status == "error"),
            "overdue": sum(1 for j in pj if j["overdue"]), "targets": len(targets),
            "usable_targets": sum(1 for t in targets if t.enabled and t.kind != "local"),
            "stored_bytes": total, "kinds": bj.KINDS, "target_kinds": bj.TARGET_KINDS,
            "new_target_kinds": list(bj.NEW_TARGET_KINDS), "s3_presets": bj.S3_PRESETS,
            "key": vault.public_secret(key), "vault_active": await vault.is_active(db)}


# =============================================================================
# Orte
# =============================================================================
@router.get("/targets")
async def targets(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(BackupTarget).order_by(BackupTarget.name))).scalars().all()
    users = await _target_users(db)
    out = []
    for t in rows:
        secret = await db.get(StoredSecret, t.secret_id) if t.secret_id else None
        item = {**bj.public_target(t, secret), "jobs": users.get(t.id, 0)}
        if secret is not None and secret.backend == "vaultwarden":
            # RIMPERIO kennt nur die Referenz - den Benutzer fuer die Anzeige live lesen.
            try:
                item["username"] = (await vault.get(db, secret.id)).get("username", "")
            except vault.VaultError:
                item["username"] = ""
        out.append(item)
    return out


async def _target_users(db: AsyncSession) -> Dict[int, int]:
    """Wie viele Auftraege je Ort sichern (ein Auftrag kann mehrere Orte haben)."""
    out: Dict[int, int] = {}
    for j in (await db.execute(select(BackupJob))).scalars():
        for tid in bj.job_target_ids(j):
            out[tid] = out.get(tid, 0) + 1
    return out


def _check_target(data: TargetIn, current: Optional[BackupTarget] = None) -> None:
    if data.kind in bj.backupcloud.CLOUD_KINDS:
        if current is None or current.kind != data.kind:
            raise HTTPException(status_code=422, detail="SharePoint, OneDrive, Google Drive und Dropbox bitte mit dem "
                                "Assistenten einrichten (Backup → Orte → Ort anlegen → Art wählen).")
        return
    if current is not None and current.kind in bj.backupcloud.CLOUD_KINDS:
        raise HTTPException(status_code=422, detail="Die Art eines Cloud-Orts lässt sich nicht ändern – neuen Ort anlegen.")
    if data.kind == "local" and not (current is not None and current.kind == "local"):
        raise HTTPException(status_code=422, detail="RIMPERIO speichert selbst keine Sicherungen. Bitte einen Ort "
                            "außerhalb des Servers wählen: SMB-Freigabe (NAS), SFTP, FTPS, Cloud-Speicher (S3) "
                            "oder STRATO HiDrive.")
    if data.kind == "s3":
        if not data.share.strip():
            raise HTTPException(status_code=422, detail="Für S3 bitte den Bucket angeben.")
        if not data.username.strip() and not (current is not None and current.secret_id):
            raise HTTPException(status_code=422, detail="Für S3 bitte Access Key und Secret Key angeben.")
        if not data.password and not (current is not None and current.secret_id):
            raise HTTPException(status_code=422, detail="Für S3 bitte den Secret Key angeben.")
        return
    opts = data.options or {}
    if opts.get("window"):
        for key in ("window_start", "window_end"):
            if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(opts.get(key) or "")):
                raise HTTPException(status_code=422, detail="Übertragungsfenster bitte als HH:MM angeben (z. B. 22:00).")
    if str(opts.get("part_mb") or "").strip() and not (str(opts["part_mb"]).isdigit() and 16 <= int(opts["part_mb"]) <= 3072):
        raise HTTPException(status_code=422, detail="Teilgröße bitte zwischen 16 und 3072 MB.")
    if data.kind == "hidrive":
        user = data.username.strip()
        if not user and not (current is not None and current.secret_id):
            raise HTTPException(status_code=422, detail="Für HiDrive bitte den HiDrive-Benutzernamen angeben.")
        if user and user != user.lower():
            raise HTTPException(status_code=422, detail="Den HiDrive-Benutzernamen bitte in Kleinbuchstaben angeben – "
                                "STRATO verlangt das bei WebDAV und SFTP.")
        if not data.password and not (current is not None and current.secret_id):
            raise HTTPException(status_code=422, detail="Für HiDrive bitte das Passwort angeben.")
        return
    if data.kind != "local" and not data.host.strip():
        raise HTTPException(status_code=422, detail="Bitte Server bzw. NAS-Adresse angeben.")
    if data.kind == "smb" and not data.share.strip():
        raise HTTPException(status_code=422, detail="Für SMB bitte die Freigabe angeben (z. B. Backup).")
    if data.kind == "local" and data.path and (".." in data.path or not data.path.startswith("/")):
        raise HTTPException(status_code=422, detail="Lokaler Pfad bitte absolut (z. B. /backups/extern) oder leer.")


def _uri(data: TargetIn, t: BackupTarget) -> str:
    if data.kind == "hidrive":
        proto = "sftp" if (data.options or {}).get("protocol") == "sftp" else "webdav"
        return ("sftp://" if proto == "sftp" else "https://") + bj.HIDRIVE_HOSTS[proto]
    if data.kind == "webdav":
        return t.host if "://" in t.host else f"https://{t.host}"
    return f"{data.kind}://{t.host}" + (f"/{t.share}" if t.share else "")


TRANSFER_OPTIONS = ("window", "window_start", "window_end", "streams", "part_mb", "small_now")
TARGET_OPTIONS = {
    "s3": ("region", "path_style", "storage_class", "insecure", "provider"),
    "hidrive": ("protocol", "ipv4", *TRANSFER_OPTIONS),
    "webdav": ("insecure", *TRANSFER_OPTIONS),
    "sftp": TRANSFER_OPTIONS,
}


async def _save_target(db: AsyncSession, t: BackupTarget, data: TargetIn) -> BackupTarget:
    if data.kind in bj.backupcloud.CLOUD_KINDS:
        # Ort und Zugang gehoeren dem Assistenten - hier nur Name und aktiv.
        t.name, t.enabled = data.name.strip(), data.enabled
        await db.commit()
        await db.refresh(t)
        return t
    t.name, t.kind, t.host, t.port = data.name.strip(), data.kind, data.host.strip(), data.port
    t.share, t.path, t.nas_id, t.enabled = data.share.strip(), data.path.strip(), data.nas_id, data.enabled
    opts = data.options or {}
    t.options = {k: opts[k] for k in TARGET_OPTIONS.get(data.kind, ()) if k in opts}
    if data.kind != "local" and (data.username or data.password or t.secret_id):
        if data.password or not t.secret_id:
            secret = await vault.put(db, secret_id=t.secret_id, kind="backup_target", name=f"Backup-Ort {t.name}",
                                     username=data.username, password=data.password if data.password else None,
                                     uri=_uri(data, t))
            t.secret_id = secret.id
        else:
            # Leerer Benutzer = unveraendert (die Anzeige liest ihn live; war Vaultwarden kurz
            # nicht erreichbar, darf ein leeres Feld den Benutzer im Tresor nicht loeschen).
            secret = await vault.put(db, secret_id=t.secret_id, kind="backup_target", name=f"Backup-Ort {t.name}",
                                     username=data.username.strip() or None, password=None,
                                     uri=_uri(data, t))
    await db.commit()
    await db.refresh(t)
    return t


@router.post("/targets", status_code=201)
async def create_target(data: TargetIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    _check_target(data)
    t = BackupTarget()
    db.add(t)
    try:
        t = await _save_target(db, t, data)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.target.created", actor=user.username,
                 message=f"Backup-Ort „{t.name}“ ({t.kind}) angelegt.")
    return bj.public_target(t)


@router.put("/targets/{target_id}")
async def update_target(target_id: int, data: TargetIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    t = await db.get(BackupTarget, target_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Unbekannter Ort.")
    _check_target(data, t)
    try:
        t = await _save_target(db, t, data)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return bj.public_target(t)


@router.delete("/targets/{target_id}")
async def delete_target(target_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    t = await db.get(BackupTarget, target_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Unbekannter Ort.")
    used = (await _target_users(db)).get(t.id, 0)
    if used:
        raise HTTPException(status_code=409, detail=f"Der Ort wird noch von {used} Auftrag/Aufträgen benutzt.")
    if await offsite.in_use(db, t.id):
        raise HTTPException(status_code=409, detail="Hier liegen Sicherungen von Handys, oder der Ort ist dafür gewählt "
                            "(Mobilgeräte → Einrichtung → Sicherungen). Erst dort umstellen und die Sicherungen löschen.")
    sid = t.secret_id
    await db.delete(t)
    await db.commit()
    await vault.remove(db, sid)
    journal.fire(category="backup", event="backup.target.deleted", actor=user.username,
                 message=f"Backup-Ort „{t.name}“ entfernt (Dateien am Ort bleiben).")
    return {"status": "ok"}


@router.post("/targets/{target_id}/test")
async def test_target(target_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    import asyncio
    t = await db.get(BackupTarget, target_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Unbekannter Ort.")
    try:
        store = await bj.store_for(db, t)
        # Obergrenze, falls eine Bibliothek ihr eigenes Zeitlimit nicht einhaelt -
        # die Oberflaeche wartet sonst ohne Rueckmeldung.
        res = await asyncio.wait_for(asyncio.to_thread(store.test), timeout=90)
    except asyncio.TimeoutError:
        t.last_error = "Zeitüberschreitung beim Verbindungstest (90 s)."
        await db.commit()
        return {"ok": False, "message": "Keine Antwort vom Ort innerhalb von 90 s – Adresse, Port und Firewall prüfen."}
    except Exception as exc:
        msg = str(exc) or exc.__class__.__name__
        t.last_error = msg[:500]
        await db.commit()
        return {"ok": False, "message": f"Nicht beschreibbar: {msg}"}
    t.last_ok_at, t.last_error, t.free_bytes = datetime.utcnow(), None, res.get("free_bytes")
    await db.commit()
    return {"ok": res["ok"], "message": f"Schreiben, Lesen, Löschen ok: {res['where']}", **res}


@router.post("/hidrive/setup")
async def hidrive_setup(data: HiDriveSetupIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    """Assistent: probiert WebDAV und SFTP, legt den Ordner an, testet und speichert den Ort
    mit dem Weg, der funktioniert. Speichert nur, wenn ein Weg geht."""
    import asyncio
    t = await db.get(BackupTarget, data.target_id) if data.target_id else None
    if data.target_id and t is None:
        raise HTTPException(status_code=404, detail="Unbekannter Ort.")
    username, password = data.username.strip(), data.password
    if t is not None and t.secret_id and (not username or not password):
        try:
            cred = await vault.get(db, t.secret_id)
        except vault.VaultError as exc:
            raise HTTPException(status_code=422, detail=f"Hinterlegte Zugangsdaten nicht lesbar: {exc}") from exc
        username = username or (cred.get("username") or "").strip()
        password = password or cred.get("password") or ""
    if not username or not password:
        raise HTTPException(status_code=422, detail="Bitte HiDrive-Benutzer und Passwort angeben.")
    opts = dict(data.options or {})
    try:
        res = await asyncio.wait_for(asyncio.to_thread(
            bj.hidrive_setup, username, password, data.path, str(opts.get("protocol") or "webdav"),
            opts.get("ipv4") is not False), timeout=240)
    except asyncio.TimeoutError:
        return {"ok": False, "steps": [], "todo": "HiDrive hat innerhalb von 4 Minuten nicht geantwortet – "
                "Internetverbindung des RIMPERIO-Servers prüfen (Port 443 und 22 nach außen)."}
    if not res["ok"]:
        if t is not None:
            t.last_error = (res.get("todo") or "")[:500]
            await db.commit()
        return res
    opts.update(protocol=res["protocol"], ipv4=opts.get("ipv4") is not False)
    tin = TargetIn(name=data.name, kind="hidrive", path=res["path"], username=res["username"],
                   password=data.password if data.password else ("" if t is not None and t.secret_id else password),
                   options=opts, enabled=data.enabled)
    _check_target(tin, t)
    new = t is None
    if new:
        t = BackupTarget()
        db.add(t)
    try:
        t = await _save_target(db, t, tin)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    t.last_ok_at, t.last_error, t.free_bytes = datetime.utcnow(), None, res.get("free_bytes")
    await db.commit()
    if new:
        journal.fire(category="backup", event="backup.target.created", actor=user.username,
                     message=f"Backup-Ort „{t.name}“ (STRATO HiDrive, {res['protocol']}) per Assistent angelegt.")
    return {**res, "target": bj.public_target(t)}


# =============================================================================
# Auftraege
# =============================================================================
def _wanted_targets(data: JobIn, job: Optional[BackupJob] = None) -> List[int]:
    """Die Orte, die der Auftrag haben soll. Aeltere Apps schicken nur ``target_id``: beim Aendern
    bleiben dann die uebrigen Orte, ein anderer ``target_id`` ersetzt den ersten."""
    if data.kind == "nas_task":
        return []
    if "target_ids" in data.model_fields_set or (job is None and data.target_ids):
        return list(dict.fromkeys(i for i in data.target_ids if i))
    if job is None:
        return [data.target_id] if data.target_id else []
    have = bj.job_target_ids(job)
    if not data.target_id:
        return []
    if data.target_id in have:
        return have
    return [data.target_id] + have[1:]


def _keeps(data: JobIn, ids: Optional[List[int]] = None) -> bool:
    """Legt RIMPERIO die Dateien selbst am Ort ab (Verschluesselung, Aufbewahrung)?"""
    ids = _wanted_targets(data) if ids is None else ids
    return data.kind != "nas_task" and (data.kind != "pve" or bool(ids))


async def _validate_job(db: AsyncSession, data: JobIn, job: Optional[BackupJob] = None) -> None:
    src = data.source
    ids = _wanted_targets(data, job)
    # Proxmox: ohne Ort bleibt die Sicherung auf dem Proxmox-Speicher, mit Ort geht sie weiter (HiDrive, S3 …).
    if data.kind not in ("nas_task", "pve") and not ids:
        raise HTTPException(status_code=422, detail="Bitte mindestens einen Ort wählen, wohin gesichert wird.")
    for tid in ids:
        target = await db.get(BackupTarget, tid)
        if target is None:
            raise HTTPException(status_code=422, detail="Unbekannter Ort.")
        if target.kind == "local":
            raise HTTPException(status_code=422, detail=f"„{target.name}“ ist ein Ordner auf dem RIMPERIO-Server – "
                                "RIMPERIO speichert selbst keine Sicherungen. Bitte einen Ort außerhalb wählen.")
    if data.kind == "rimperio" and not data.encrypt:
        from .. import backup as backup_module
        if backup_module.has_sensitive(src.get("scopes") or backup_module.DEFAULT_SCOPES):
            raise HTTPException(status_code=422, detail="Sensible Bereiche (Benutzer, Token, Zugangsdaten) nur "
                                "verschlüsselt sichern – bitte „Verschlüsseln“ einschalten oder die Bereiche abwählen.")
    if data.kind == "files":
        if not src.get("agent_uid") or not (await db.execute(select(Agent).where(Agent.agent_uid == src["agent_uid"]))).scalars().first():
            raise HTTPException(status_code=422, detail="Bitte einen Rechner wählen.")
        paths = [p.strip() for p in src.get("paths") or [] if str(p).strip()]
        if not paths:
            raise HTTPException(status_code=422, detail="Bitte mindestens einen Ordner angeben.")
        src["paths"] = paths
        src["excludes"] = [e.strip() for e in src.get("excludes") or [] if str(e).strip()]
    if data.kind in ("nas_config", "nas_task"):
        n = await db.get(NasDevice, src.get("nas_id")) if src.get("nas_id") else None
        if n is None:
            raise HTTPException(status_code=422, detail="Bitte ein NAS wählen.")
        if n.vendor != "synology":
            raise HTTPException(status_code=422, detail="Das geht bisher nur mit Synology.")
        if data.kind == "nas_task" and src.get("task_id") in (None, ""):
            raise HTTPException(status_code=422, detail="Bitte die Hyper-Backup-Aufgabe wählen.")
    if data.kind == "fritz_config":
        if not src.get("fritz_id") or await db.get(FritzDevice, src["fritz_id"]) is None:
            raise HTTPException(status_code=422, detail="Bitte eine FRITZ!Box wählen.")
    if data.kind == "mdm_device":
        if not src.get("device_id") or await db.get(MdmDevice, src["device_id"]) is None:
            raise HTTPException(status_code=422, detail="Bitte ein Mobilgerät wählen.")
        if not data.encrypt:
            raise HTTPException(status_code=422, detail="Mobilgeräte nur verschlüsselt sichern – darin stecken Bilder, "
                                "Apps und Dateien einer Person.")
        data.source = {"device_id": src["device_id"], "media": src.get("media", True) is not False}
    if data.kind == "pve":
        if not src.get("host_id") or await db.get(PveHost, src["host_id"]) is None or not src.get("vmid") or not src.get("node"):
            raise HTTPException(status_code=422, detail="Bitte Proxmox-Host und VM/Container wählen.")
    if _keeps(data, ids) and data.retention is not None and not retention.has_rule(
            {**retention.clean(data.retention), "keep_last": data.keep_last, "keep_days": data.keep_days}):
        raise HTTPException(status_code=422, detail="Bitte angeben, wie viele Sicherungen behalten werden "
                                                    "(letzte n, Tage oder Generationen).")
    if _keeps(data, ids) and data.retention is None and not data.keep_last and not data.keep_days:
        raise HTTPException(status_code=422, detail="Bitte angeben, wie viele Sicherungen (oder wie viele Tage) behalten werden.")
    st = data.schedule or {}
    if st.get("type", "daily") not in ("daily", "weekly", "hourly", "manual"):
        raise HTTPException(status_code=422, detail="Zeitplan: daily, weekly, hourly oder manual.")


async def job_targets(db: AsyncSession, job: BackupJob) -> List[BackupTarget]:
    out = []
    for tid in bj.job_target_ids(job):
        t = await db.get(BackupTarget, tid)
        if t is not None:
            out.append(t)
    return out


async def last_runs(db: AsyncSession, job: BackupJob) -> tuple:
    """(letzter Lauf, {Ort: letzter Lauf dort})."""
    recent = (await db.execute(select(BackupRun).where(BackupRun.job_id == job.id)
                               .order_by(desc(BackupRun.started_at), desc(BackupRun.id)).limit(60))).scalars().all()
    per: Dict[int, BackupRun] = {}
    for r in recent:
        tid = bj.run_target_id(r)
        if tid is not None and tid not in per:
            per[tid] = r
    return (recent[0] if recent else None), per


async def _jobs_out(db: AsyncSession, jobs: List[BackupJob]) -> List[dict]:
    out = []
    for j in jobs:
        last, per = await last_runs(db, j)
        out.append({**bj.public_job(j, await job_targets(db, j), last, await bj.describe_source(db, j), per),
                    "running": bj.running(j.id)})
    return out


@router.get("/jobs")
async def jobs(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(BackupJob).order_by(BackupJob.name))).scalars().all()
    return await _jobs_out(db, rows)


async def _apply_job(db: AsyncSession, job: BackupJob, data: JobIn, new: bool = False) -> None:
    ids = _wanted_targets(data, None if new else job)
    job.name, job.kind, job.source = data.name.strip(), data.kind, dict(data.source)
    bj.set_targets(job, ids)
    job.encrypt = data.encrypt and _keeps(data, ids)
    job.schedule = {"tz": "Europe/Berlin", **(data.schedule or {})}
    job.keep_last, job.keep_days, job.max_age_hours = data.keep_last, data.keep_days, data.max_age_hours
    extra = {k: v for k, v in retention.SMART_DEFAULT.items() if k not in ("keep_last", "keep_days")}
    if data.retention is not None:
        rules = retention.clean(data.retention)
        job.retention = {k: rules[k] for k in extra}
    elif new and not ({"keep_last", "keep_days"} & data.model_fields_set):
        job.retention, job.keep_last = extra, retention.SMART_DEFAULT["keep_last"]   # neu ohne Angabe: Empfehlung
    elif job.retention is None:
        job.retention = {}
    job.enabled, job.note = data.enabled, data.note
    if job.encrypt:
        if data.own_key and not job.key_secret_id:
            import secrets as _s
            key = await vault.put(db, secret_id=None, kind="backup_key", name=f"Backup-Schlüssel {job.name}",
                                  username="rimperio-backup", password=_s.token_urlsafe(32),
                                  notes=f"Passwort der Sicherungen des Auftrags „{job.name}“ (RIMPBAK1). Nicht löschen!")
            job.key_secret_id = key.id
        elif not data.own_key:
            job.key_secret_id = None
            await bj.default_key(db)
    job.next_run_at = bj.next_run(job.schedule, datetime.utcnow())


@router.post("/jobs", status_code=201)
async def create_job(data: JobIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Auftrag anlegen - ein Auftrag je System, mit ``target_ids`` beliebig viele Orte.

    Gibt es für dieselbe Quelle schon einen Auftrag mit gleichen Einstellungen (Zeitplan,
    Aufbewahrung, Verschlüsselung), bekommt der die neuen Orte dazu, statt dass ein zweiter
    entsteht (``merged: true``) - so legen auch ältere Apps keine Doppel mehr an."""
    await _validate_job(db, data)
    job = BackupJob(created_by=user.username)
    db.add(job)
    try:
        await _apply_job(db, job, data, new=True)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    await db.refresh(job)
    new_id, name = job.id, job.name
    kept = await bj.merge_duplicates(db, only=[new_id])
    if kept and kept[0] != new_id:
        survivor = await db.get(BackupJob, kept[0])
        journal.fire(category="backup", event="backup.job.extended", actor=user.username,
                     message=f"Backup-Auftrag „{survivor.name}“: Orte ergänzt (statt eines zweiten Auftrags „{name}“).")
        return {**(await _jobs_out(db, [survivor]))[0], "merged": True}
    journal.fire(category="backup", event="backup.job.created", actor=user.username,
                 message=f"Backup-Auftrag „{name}“ ({bj.KINDS.get(job.kind)}) angelegt.")
    return (await _jobs_out(db, [job]))[0]


class MergeIn(BaseModel):
    job_ids: List[int] = Field(min_length=1, description="Aufträge, die in diesen aufgehen (gleiche Quelle)")


@router.post("/jobs/{job_id}/merge")
async def merge_jobs(job_id: int, data: MergeIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    """Aufträge desselben Systems zu diesem zusammenführen: Orte vereint, Verlauf übernommen,
    Zeitplan/Aufbewahrung/Schlüssel von diesem Auftrag. Die Dateien an den Orten bleiben."""
    keep = await db.get(BackupJob, job_id)
    if keep is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    others = []
    for oid in dict.fromkeys(data.job_ids):
        o = await db.get(BackupJob, oid)
        if o is None:
            raise HTTPException(status_code=404, detail=f"Unbekannter Auftrag {oid}.")
        others.append(o)
    try:
        keep = await bj.merge_jobs(db, keep, others, actor=user.username)
    except bj.BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await db.refresh(keep)
    return (await _jobs_out(db, [keep]))[0]


@router.put("/jobs/{job_id}")
async def update_job(job_id: int, data: JobIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    job = await db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    await _validate_job(db, data, job)
    try:
        await _apply_job(db, job, data)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    return (await _jobs_out(db, [job]))[0]


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: int, delete_files: bool = Query(False), db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    job = await db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    removed = 0
    if delete_files:
        for r in (await db.execute(select(BackupRun).where(BackupRun.job_id == job.id, BackupRun.status == "done"))).scalars():
            try:
                await bj.delete_run_file(db, r)
                removed += 1
            except Exception:                                       # defensiv
                pass
    name = job.name
    await db.delete(job)
    await db.commit()
    journal.fire(category="backup", event="backup.job.deleted", actor=user.username,
                 message=f"Backup-Auftrag „{name}“ entfernt" + (f", {removed} Dateien gelöscht." if delete_files else
                                                                 " (Dateien bleiben am Ort)."))
    return {"status": "ok", "removed": removed}


class RetentionPreviewIn(BaseModel):
    keep_last: Optional[int] = Field(default=None, ge=0, le=1000)
    keep_days: Optional[int] = Field(default=None, ge=0, le=3650)
    retention: Optional[Dict[str, Any]] = None


@router.get("/retention/presets")
async def retention_presets(_: User = Depends(get_current_user)) -> dict:
    """Vorlagen für die Aufbewahrung (Smart, Sparsam, Langes Archiv, Einfach)."""
    return {"presets": retention.PRESETS, "default": retention.SMART_DEFAULT}


@router.post("/jobs/{job_id}/retention/preview")
async def retention_preview(job_id: int, data: RetentionPreviewIn, db: AsyncSession = Depends(get_db),
                            _: User = Depends(get_current_admin)) -> dict:
    """Was die (geänderte) Aufbewahrung jetzt behalten bzw. löschen würde – es wird nichts gelöscht."""
    job = await db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    policy = {**(data.retention or {})}
    if data.keep_last is not None:
        policy["keep_last"] = data.keep_last
    if data.keep_days is not None:
        policy["keep_days"] = data.keep_days
    out = retention.public_plan(await bj.retention_plan(db, job, policy))
    out["managed"] = not bj.own_retention(job)
    return out


@router.post("/jobs/{job_id}/retention/apply")
async def retention_apply(job_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Jetzt aufräumen: Sicherungen, die die Aufbewahrung nicht mehr behält, am Ort löschen."""
    job = await db.get(BackupJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    if bj.own_retention(job):
        raise HTTPException(status_code=422, detail="Die Aufbewahrung regelt hier das Zielsystem.")
    if bj.running(job.id):
        raise HTTPException(status_code=409, detail="Der Auftrag läuft gerade – bitte danach aufräumen.")
    try:
        removed = await bj.prune(db, job)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Aufräumen am Ort fehlgeschlagen: {exc}") from exc
    journal.fire(category="backup", event="backupjob.prune", actor=user.username, level="info", ok=True,
                 message=f"Aufbewahrung „{job.name}“: {removed} alte Sicherung(en) gelöscht",
                 detail={"job_id": job.id, "removed": removed})
    return {"removed": removed, "plan": retention.public_plan(await bj.retention_plan(db, job))}


@router.post("/jobs/{job_id}/run")
async def run_job(job_id: int, user: User = Depends(get_current_admin)) -> dict:
    try:
        run_id = await bj.start(job_id, user.username, trigger="manual")
    except bj.BackupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"run_id": run_id}


# =============================================================================
# Laeufe
# =============================================================================
@router.get("/runs")
async def runs(job_id: Optional[int] = None, status: Optional[str] = None, limit: int = Query(100, ge=1, le=1000),
               db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    q = select(BackupRun).order_by(desc(BackupRun.started_at)).limit(limit)
    if job_id:
        q = q.where(BackupRun.job_id == job_id)
    if status:
        q = q.where(BackupRun.status == status)
    rows = (await db.execute(q)).scalars().all()
    names = {j.id: j.name for j in (await db.execute(select(BackupJob))).scalars()}
    tnames = {t.id: t.name for t in (await db.execute(select(BackupTarget))).scalars()}
    return [{**bj.public_run(r), "job_name": names.get(r.job_id, ""),
             "target_name": tnames.get(bj.run_target_id(r) or 0, "")} for r in rows]


async def _run(db: AsyncSession, run_id: int) -> BackupRun:
    r = await db.get(BackupRun, run_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Unbekannter Lauf.")
    return r


@router.get("/runs/{run_id}")
async def run_detail(run_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return bj.public_run(await _run(db, run_id))


@router.get("/runs/{run_id}/download")
async def download(run_id: int, background: BackgroundTasks, decrypt: bool = Query(True),
                   token: str = Query("", description="Download-Ticket (/api/auth/ticket, Zweck backup-download)"),
                   authorization: str = Header(""), db: AsyncSession = Depends(get_db)) -> FileResponse:
    """Datei holen (entschluesselt, wenn nicht ``decrypt=false``). Anmeldung per
    Kopf oder - fuer den Link in der Oberflaeche - per kurzlebigem Ticket."""
    if token.strip():
        user = await admin_from_token(token.strip(), purpose="backup-download")
    elif authorization.startswith("Bearer "):
        user = await admin_from_token(authorization[7:].strip())
    else:
        user = None
    if not user:
        raise HTTPException(status_code=401, detail="Nicht angemeldet oder keine Administratorrechte.")
    r = await _run(db, run_id)
    try:
        path, name = await bj.fetch(db, r, decrypt=decrypt)
    except (bj.BackupError, vault.VaultError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background.add_task(path.unlink, missing_ok=True)
    journal.fire(category="backup", event="backup.download", actor=user.username,
                 message=f"Sicherung {name} heruntergeladen ({'entschlüsselt' if decrypt and r.encrypted else 'wie gespeichert'}).")
    return FileResponse(path, filename=name, media_type="application/octet-stream")


@router.post("/runs/{run_id}/verify")
async def verify(run_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    r = await _run(db, run_id)
    try:
        return {"ok": True, **(await bj.verify(db, r))}
    except (bj.BackupError, vault.VaultError, OSError) as exc:
        return {"ok": False, "message": str(exc)}


@router.post("/runs/{run_id}/to-restore")
async def to_restore(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    r = await _run(db, run_id)
    try:
        name = await bj.to_restore(db, r)
    except (bj.BackupError, vault.VaultError, OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.prepare_restore", actor=user.username,
                 message=f"Sicherung aus Lauf {run_id} zum Zurückspielen bereitgelegt: {name}.")
    return {"name": name}


class ToDeviceIn(BaseModel):
    device_id: Optional[int] = Field(default=None, description="Leer = das Gerät, von dem die Sicherung stammt")


@router.post("/runs/{run_id}/to-device", status_code=202)
async def to_device(run_id: int, data: ToDeviceIn, db: AsyncSession = Depends(get_db),
                    user: User = Depends(get_current_admin)) -> dict:
    """Mobilgerät: Apps und Bilder vom Ort zurück auf den Server holen. Danach lassen sie sich beim Gerät
    unter *Sicherungen* einzeln wiederherstellen. Läuft im Hintergrund; das Ergebnis steht im Verlauf des Geräts."""
    from ..mdm import export
    r = await _run(db, run_id)
    job = await db.get(BackupJob, r.job_id)
    if job is None or job.kind != "mdm_device" or r.status != "done" or not r.file_name:
        raise HTTPException(status_code=422, detail="Das ist keine fertige Sicherung eines Mobilgeräts.")
    device = await db.get(MdmDevice, data.device_id or (job.source or {}).get("device_id") or 0)
    if device is None:
        raise HTTPException(status_code=422, detail="Bitte ein Gerät wählen – das ursprüngliche gibt es nicht mehr.")
    try:
        await export.start_import(db, r.id, device, user.username)
    except export.ExportError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.to_device", actor=user.username,
                 message=f"Sicherung aus Lauf {run_id} wird für „{device.name or device.model or device.id}“ zurückgeholt.")
    return {"device_id": device.id}


@router.delete("/runs/{run_id}")
async def delete_run(run_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    r = await _run(db, run_id)
    if r.status in ("running", "waiting"):
        raise HTTPException(status_code=409, detail="Der Lauf ist noch nicht fertig.")
    try:
        await bj.delete_run_file(db, r)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Löschen am Ort fehlgeschlagen: {exc}") from exc
    await db.commit()
    return {"status": "ok"}


# =============================================================================
# Upload vom Agent
# =============================================================================
@upload_router.put("/{run_id}")
@upload_router.post("/{run_id}")
async def upload(run_id: int, request: Request, x_upload_token: str = Header(default=""),
                 db: AsyncSession = Depends(get_db)) -> dict:
    r = await db.get(BackupRun, run_id)
    want = r.upload_token_hash if r else ""
    got = hashlib.sha256(x_upload_token.encode()).hexdigest() if x_upload_token else ""
    if not r or not want or r.status != "waiting" or not hmac.compare_digest(want, got):
        raise HTTPException(status_code=403, detail="Upload nicht erlaubt (Schlüssel falsch oder schon verbraucht).")
    try:
        await bj.receive_upload(db, r, request.stream())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Sicherung nicht abgelegt: {exc}") from exc
    return {"status": "ok", "size": r.size_bytes}
