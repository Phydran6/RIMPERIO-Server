# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Assistent fuer Cloud-Backup-Orte (SharePoint,
#               OneDrive for Business, OneDrive privat, Google Drive, Dropbox)
# ==============================================================================
"""
`/api/backups/cloud/…` - der Assistent fuer Cloud-Orte (nur Administratoren).

Ablauf: ``POST /start`` (Art und ggf. Client-Daten) -> ``GET /{flow}`` abfragen,
bis ``status`` = ``ready`` (dabei Geraetecode anzeigen bzw. bei Dropbox den Code
mit ``POST /{flow}/code`` schicken) -> mit ``GET /{flow}/browse`` und
``POST /{flow}/create`` den Ort waehlen bzw. anlegen -> ``POST /{flow}/finish``
-> ``GET /{flow}`` bis ``done`` (``result.target`` ist der gespeicherte Ort).
Einzelheiten: ``app/backupcloud_setup.py``.
"""

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import backupcloud as bc
from .. import backupcloud_setup as setup
from .. import journal, vault
from ..auth import get_current_admin
from ..database import get_db
from ..models import BackupTarget, User

router = APIRouter(prefix="/api/backups/cloud", tags=["Backup"])


class StartIn(BaseModel):
    kind: str = Field(pattern="^(sharepoint|onedrive_biz|onedrive|gdrive|dropbox)$")
    target_id: Optional[int] = Field(default=None, description="Vorhandenen Cloud-Ort neu einrichten")
    client_id: str = Field(default="", description="OneDrive privat: vorhandene App-ID (leer = App anlegen) · "
                                                   "Google: Client-ID des OAuth-Clients")
    client_secret: str = Field(default="", description="Google: Clientschlüssel")
    service_account: str = Field(default="", description="Google Workspace: JSON-Schlüssel des Dienstkontos")
    app_key: str = Field(default="", description="Dropbox: App-Key")
    app_secret: str = Field(default="", description="Dropbox: App-Secret (optional)")


class CodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=512)


class CreateIn(BaseModel):
    what: str = Field(pattern="^(site|library|folder|shared_drive)$")
    name: str = Field(min_length=1, max_length=128)
    site: str = ""
    drive: str = ""
    path: str = ""
    parent: str = ""
    alias: str = ""
    member: str = ""
    space: str = ""
    private: bool = True


class FinishIn(BaseModel):
    name: str = Field(default="", max_length=128)
    enabled: bool = True
    restrict: bool = Field(default=True, description="SharePoint/OneDrive for Business: nur auf diesen Ort "
                                                     "(Sites.Selected) statt Files.ReadWrite.All")
    place: Dict[str, Any] = Field(default_factory=dict, description=(
        "SharePoint: site_id, site_name, drive_id, drive_name, path · OneDrive for Business: drive_id, site_id, "
        "user_name, path · OneDrive: path · Google: folder_id, path_label, drive_id, drive_name · "
        "Dropbox: path, space (home|team)"))


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, KeyError):
        return HTTPException(status_code=404, detail=str(exc.args[0] if exc.args else exc))
    return HTTPException(status_code=422, detail=str(exc))


@router.post("/start")
async def start(data: StartIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Assistent starten. Microsoft/Google: Gerätecode in der Antwort; Dropbox: ``auth_url`` zum Freigeben."""
    fields = data.model_dump()
    if data.target_id:
        t = await db.get(BackupTarget, data.target_id)
        if t is None or t.kind != data.kind:
            raise HTTPException(status_code=404, detail="Unbekannter Ort.")
        # Neu einrichten ohne erneute Eingabe: Client-Daten aus dem hinterlegten Zugang.
        if t.secret_id and data.kind in ("gdrive", "dropbox") and not (
                data.client_id or data.service_account or data.app_key):
            try:
                blob = bc.secret_blob(await vault.get(db, t.secret_id))
            except vault.VaultError as exc:
                raise HTTPException(status_code=422, detail=f"Hinterlegter Zugang nicht lesbar: {exc}") from exc
            if data.kind == "dropbox":
                fields.update(app_key=blob.get("app_key", ""), app_secret=blob.get("app_secret", ""))
            elif blob.get("service_account"):
                import json
                fields["service_account"] = json.dumps(blob["service_account"])
            else:
                fields.update(client_id=blob.get("client_id", ""), client_secret=blob.get("client_secret", ""))
        if data.kind == "onedrive" and not data.client_id and (t.options or {}).get("client_id") \
                and not (t.options or {}).get("app_object_id"):
            fields["client_id"] = t.options["client_id"]            # eigene App-ID wieder nehmen
    kind = fields.pop("kind")
    try:
        result = await setup.start(kind, user.username, **fields)
    except setup.SetupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    journal.fire(category="backup", event="backup.cloud.setup.started", actor=user.username,
                 message=f"Assistent für einen Backup-Ort ({bc.LABELS[kind]}) gestartet.")
    return result


@router.get("/{flow}")
async def status(flow: str, user: User = Depends(get_current_admin)) -> dict:
    """Stand des Assistenten (fragt dabei den Gerätecode bei Microsoft bzw. Google ab)."""
    try:
        return await setup.status(flow, user.username)
    except (KeyError, setup.SetupError) as exc:
        raise _http(exc) from exc


@router.delete("/{flow}")
async def cancel(flow: str, user: User = Depends(get_current_admin)) -> dict:
    """Abbrechen. Eine halb angelegte Entra-App wird wieder entfernt."""
    setup.cancel(flow, user.username)
    return {"status": "ok"}


@router.post("/{flow}/code")
async def dropbox_code(flow: str, data: CodeIn, user: User = Depends(get_current_admin)) -> dict:
    """Dropbox: den nach „Zulassen“ angezeigten Code einlösen."""
    try:
        return await setup.dropbox_code(flow, user.username, data.code)
    except (KeyError, setup.SetupError) as exc:
        raise _http(exc) from exc


@router.get("/{flow}/browse")
async def browse(flow: str, what: str, q: str = "", site: str = "", drive: str = "", path: str = "",
                 parent: str = "", user_id: str = "", space: str = "",
                 user: User = Depends(get_current_admin)) -> dict:
    """Auswahl: ``sites``, ``drives`` (Bibliotheken bzw. geteilte Ablagen), ``users``, ``userdrive``, ``folders``."""
    try:
        return await setup.browse(flow, user.username, what, q=q, site=site, drive=drive, path=path,
                                  parent=parent, user=user_id, space=space)
    except (KeyError, setup.SetupError) as exc:
        raise _http(exc) from exc


@router.post("/{flow}/create")
async def create(flow: str, data: CreateIn, user: User = Depends(get_current_admin)) -> dict:
    """Anlegen: ``site`` (SharePoint-Teamwebsite), ``library``, ``folder``, ``shared_drive`` (Google)."""
    fields = data.model_dump()
    what = fields.pop("what")
    try:
        result = await setup.create(flow, user.username, what, **fields)
    except (KeyError, setup.SetupError) as exc:
        raise _http(exc) from exc
    journal.fire(category="backup", event="backup.cloud.created", actor=user.username,
                 message=f"Backup-Assistent: {what} „{data.name}“ angelegt.")
    return result


@router.post("/{flow}/finish")
async def finish(flow: str, data: FinishIn, user: User = Depends(get_current_admin)) -> dict:
    """Ort festlegen: Rechte vergeben, speichern, testen. Danach ``GET /{flow}`` bis ``done``."""
    try:
        return await setup.finish(flow, user.username, name=data.name, place=data.place, enabled=data.enabled,
                                  restrict=data.restrict)
    except (KeyError, setup.SetupError) as exc:
        raise _http(exc) from exc
