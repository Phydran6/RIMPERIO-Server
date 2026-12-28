# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Endpunkte fuer Sicherung und Wiederherstellung
# ==============================================================================
"""
Alles unter *RIMPERIO-Server -> Sicherung*. Nur fuer Administratoren.

Bewusst zweistufig beim Zurueckspielen: erst `/inspect` (was steckt drin, passt
die Version?), dann `/restore` mit dem, was man davon wirklich will. So sieht
man vor dem Eingriff, was passiert - und nicht danach.
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import backup as backup_module
from .. import backupintake, journal, retention
from ..auth import admin_from_token, get_current_admin
from ..config import settings
from ..database import get_db
from ..guard import BackupDecision, ensure_backup_decision

logger = logging.getLogger("rimperio.routes.backup")

router = APIRouter(prefix="/api/backup", tags=["Backup"])


class CreateRequest(BaseModel):
    scopes: Optional[List[str]] = Field(default=None,
                                        description="Bereiche; leer = Standardumfang")
    passphrase: str = Field(default="", description="Eigenes Passwort; leer = Backup-Schlüssel des Servers")
    note: str = Field(default="", description="Freier Vermerk")


class RestoreRequest(BaseModel):
    name: str
    scopes: Optional[List[str]] = Field(default=None,
                                        description="Bereiche; leer = alles aus der Sicherung")
    passphrase: str = ""
    mode: str = Field(default="replace", description="replace oder merge")
    force_version_mismatch: bool = Field(
        default=False,
        description="Ohne Wirkung (nur noch aus Kompatibilität): eine Sicherung aus einer anderen "
                    "Hauptversion oder einer neueren Version wird nie zurückgespielt")
    confirm: str = Field(..., description="Muss 'RESTORE' lauten")
    vault_shares: List[str] = Field(default_factory=list, max_length=5,
                                    description="Teile des Wiederherstellungsschlüssels der Sicherung: "
                                                "dann auch den ganzen Tresor zurück (ab 0.61)")
    # Vor dem Zurueckspielen zaehlt dieselbe Regel wie vor einem Update.
    backup: Optional[BackupDecision] = None


# =============================================================================
# Uebersicht
# =============================================================================
@router.get("/overview")
async def overview(_=Depends(get_current_admin)):
    """Alles, was die Sicherungsseite beim Öffnen braucht."""
    return {
        "server_version": settings.app_version,
        "scopes": backup_module.scope_catalog(),
        "default_scopes": backup_module.DEFAULT_SCOPES,
        "backups": backup_module.list_backups(),
        # Vom ISO-Assistenten gefunden, noch mit dem Schluessel des alten Servers verschlossen.
        "waiting": backupintake.waiting(),
        "storage": backup_module.disk_usage(),
        "format_version": backup_module.FORMAT_VERSION,
    }


@router.get("")
async def list_all(_=Depends(get_current_admin)):
    """Nur die Liste der Sicherungen (neueste zuerst)."""
    return {"backups": backup_module.list_backups()}


# =============================================================================
# Erstellen
# =============================================================================
@router.post("/create")
async def create(data: CreateRequest, db: AsyncSession = Depends(get_db),
                 admin=Depends(get_current_admin)):
    """Legt eine Sicherung an."""
    try:
        manifest = await backup_module.create_backup(
            db,
            scopes=data.scopes,
            passphrase=data.passphrase,
            note=data.note,
            trigger="manual",
            created_by=admin.username,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Sicherung fehlgeschlagen")
        raise HTTPException(status_code=500, detail=f"Sicherung fehlgeschlagen: {exc}") from exc

    try:
        await backup_module.prune_auto(db)
    except Exception as exc:                                        # defensiv
        logger.warning("Aufbewahrung nach der Sicherung: %s", exc)
    return manifest


# =============================================================================
# Herunterladen / Hochladen / Loeschen
# =============================================================================
@router.get("/{name}/download")
async def download(name: str,
                   token: str = Query("", description="Download-Ticket (/api/auth/ticket), falls kein Kopf möglich"),
                   authorization: str = Header("")):
    """Sicherung als Datei herunterladen.

    Zwei Wege zur Anmeldung, weil ein Download meist ein schlichter Link ist und
    der Browser dabei keinen `Authorization`-Kopf mitschickt: entweder der Kopf
    (für Aufrufe aus Skripten) oder `?token=` (für den Link in der Oberfläche).
    Geprüft wird in beiden Fällen dasselbe.
    """
    # Link aus der Oberflaeche: nur ein kurzlebiges Ticket, nie der volle
    # Sitzungs-Token (der stuende sonst im Browserverlauf und im Proxy-Log).
    # Skripte schicken weiterhin den normalen Token im Kopf.
    if token.strip():
        admin = await admin_from_token(token.strip(), purpose="backup-download")
    elif authorization.startswith("Bearer "):
        admin = await admin_from_token(authorization[7:].strip())
    else:
        admin = None
    if not admin:
        raise HTTPException(status_code=401,
                            detail="Nicht angemeldet oder keine Administratorrechte.")

    try:
        path = backup_module.backup_path(name)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path, media_type="application/zip", filename=name)


@router.post("/upload", responses={409: {"description": "Passwort passt nicht (oder fehlt)"},
                                   413: {"description": "Datei oder entschlüsselter Inhalt zu groß"}})
async def upload(file: UploadFile = File(..., description="`.zip` oder `.rimpbak`"),
                 passphrase: str = Form("", max_length=1024, description="Für `.rimpbak`: Backup-Schlüssel des Servers, "
                                        "der sie gemacht hat; leer = Schlüssel dieses Servers"),
                 db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Sicherung von einem anderen Server hochladen (noch nicht zurückspielen).

    Nimmt `.zip` und die Dateien der Backup-Aufträge (`.zip.rimpbak`). Abgelegt wird nur verschlüsselt:
    Ein offener Inhalt wird vorher mit dem Backup-Schlüssel dieses Servers versiegelt."""
    return await _taken(backupintake.take(db, file.file, original_name=file.filename or "", passphrase=passphrase.strip()))


async def _taken(work) -> dict:
    try:
        return await work
    except backupintake.NeedsPassword as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except backupintake.TooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class TakeRequest(BaseModel):
    passphrase: str = Field(default="", max_length=1024,
                            description="Backup-Schlüssel des Servers, der sie gemacht hat; leer = Schlüssel dieses Servers")


@router.post("/waiting/{name}/take", responses={409: {"description": "Passwort passt nicht (oder fehlt)"}})
async def take_waiting(name: str, data: TakeRequest, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Eine Sicherung übernehmen, die der Assistent des ISO gefunden hat (`waiting` in der Übersicht).

    Danach liegt sie mit dem Backup-Schlüssel dieses Servers verschlüsselt in der Liste."""
    result = await _taken(backupintake.take_waiting(db, name, data.passphrase.strip()))
    journal.fire(category="backup", event="backup.taken", actor=admin.username, level="info", ok=True,
                 message=f"Gefundene Sicherung {name} übernommen als {result['name']}.")
    return result


@router.delete("/waiting/{name}")
async def discard_waiting(name: str, admin=Depends(get_current_admin)):
    """Eine gefundene Sicherung verwerfen. Am ursprünglichen Ort (USB, SMB, NFS) bleibt sie liegen."""
    try:
        backupintake.discard_waiting(name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.discarded", actor=admin.username, level="info", ok=True,
                 message=f"Gefundene Sicherung {name} aus dem Eingang gelöscht.")
    return {"deleted": True, "name": name}


@router.post("/{name}/seal")
async def seal(name: str, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Eine Sicherung aus älteren Versionen, deren Inhalt offen liegt (`open`), mit dem Backup-Schlüssel verschlüsseln."""
    try:
        result = await backupintake.seal(db, name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.sealed", actor=admin.username, level="info", ok=True,
                 message=f"Sicherung {name} nachträglich verschlüsselt.")
    return result


@router.delete("/{name}")
async def remove(name: str, _=Depends(get_current_admin)):
    """Sicherung löschen."""
    try:
        deleted = backup_module.delete_backup(name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Sicherung '{name}' gibt es nicht.")
    return {"deleted": True, "name": name}


@router.post("/prune")
async def prune(keep: int = Query(0, ge=0, le=200), db: AsyncSession = Depends(get_db),
                _=Depends(get_current_admin)):
    """Alte Sicherungen aufräumen - nach der gespeicherten Aufbewahrung (``keep`` > 0: nur die
    neuesten n behalten, wie früher)."""
    removed = backup_module.prune(keep) if keep else await backup_module.prune_auto(db)
    return {"removed": removed, "storage": backup_module.disk_usage()}


class RetentionIn(BaseModel):
    keep_last: int = Field(default=5, ge=0, le=1000, description="die neuesten n bleiben immer")
    keep_days: int = Field(default=0, ge=0, le=3650, description="alles jünger als n Tage bleibt")
    daily: int = Field(default=0, ge=0, le=3650, description="je Tag die neueste, für n Tage")
    weekly: int = Field(default=0, ge=0, le=520)
    monthly: int = Field(default=0, ge=0, le=240)
    yearly: int = Field(default=0, ge=0, le=100)
    max_days: int = Field(default=0, ge=0, le=36500, description="älter als n Tage geht weg (0 = aus)")
    max_gb: float = Field(default=0, ge=0, le=1_000_000, description="zusammen höchstens n GB (0 = aus)")
    min_free_pct: int = Field(default=0, ge=0, le=90, description="unter n % freiem Platz die ältesten löschen")


@router.get("/retention")
async def get_retention(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Aufbewahrung der Sicherungen von RIMPERIO selbst, Vorlagen und was sie jetzt löschen würde."""
    policy = await backup_module.get_retention(db)
    return {"policy": policy, "default": backup_module.default_retention(), "presets": retention.PRESETS,
            "plan": retention.public_plan(backup_module.retention_plan(policy))}


@router.post("/retention/preview")
async def preview_retention(data: RetentionIn, _=Depends(get_current_admin)):
    """Was die Regel jetzt löschen würde - ohne zu löschen."""
    return retention.public_plan(backup_module.retention_plan(data.model_dump()))


@router.put("/retention")
async def put_retention(data: RetentionIn, apply: bool = Query(False, description="gleich aufräumen"),
                        db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Aufbewahrung speichern; mit ``apply=true`` gleich danach aufräumen."""
    policy = await backup_module.set_retention(db, data.model_dump())
    removed = backup_module.prune_policy(policy) if apply else 0
    journal.fire(category="backup", event="backup.retention", actor=admin.username, level="info", ok=True,
                 message=f"Aufbewahrung der Server-Sicherungen: {retention.describe(policy)}"
                         + (f" – {removed} gelöscht" if removed else ""), detail={"policy": policy})
    return {"policy": policy, "removed": removed, "storage": backup_module.disk_usage(),
            "plan": retention.public_plan(backup_module.retention_plan(policy))}


# =============================================================================
# Vorschau und Zurueckspielen
# =============================================================================
@router.get("/{name}/inspect")
async def inspect(name: str, _=Depends(get_current_admin)):
    """Was steckt in der Sicherung — und passt sie zu diesem Server?"""
    try:
        return backup_module.inspect(name)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/restore")
async def restore(data: RestoreRequest, db: AsyncSession = Depends(get_db),
                  admin=Depends(get_current_admin)):
    """Spielt ausgewählte Bereiche einer Sicherung zurück.

    Vorher läuft — wie bei jedem Systemeingriff — die Sicherungsfrage. Wer
    Benutzer zurückspielt und sich dabei selbst aussperrt, hat dann wenigstens
    den Stand von vorher noch liegen.
    """
    if data.confirm != "RESTORE":
        raise HTTPException(status_code=400,
                            detail="Bestätigung fehlt: 'confirm' muss 'RESTORE' lauten.")

    pre = await ensure_backup_decision(db, data.backup, "Zurückspielen einer Sicherung",
                                       created_by=admin.username)

    try:
        result = await backup_module.restore_backup(
            db,
            name=data.name,
            scopes=data.scopes,
            passphrase=data.passphrase,
            mode=data.mode,
            force_version_mismatch=data.force_version_mismatch,
            vault_shares=data.vault_shares,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zurückspielen fehlgeschlagen")
        raise HTTPException(status_code=500,
                            detail=f"Zurückspielen fehlgeschlagen: {exc}") from exc

    result["pre_backup"] = pre
    result["note"] = ("Betrifft das Zurückspielen Benutzer oder Einstellungen, ist eine "
                      "neue Anmeldung nötig.")
    return result
