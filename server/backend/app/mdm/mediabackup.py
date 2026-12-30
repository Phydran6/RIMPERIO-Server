# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.30.00.30.00
# Beschreibung: RIMPERIO - Bilder und andere Dateien der Familiengeräte sichern, Gelöschtes zurückholen (nur Family)
# ==============================================================================
"""
Läuft mit der App-Sicherung (``appbackup``) mit und teilt sich deren Ablage: Eine
Datei liegt je Mandant einmal unter ihrer Prüfsumme. Gesichert werden die
eingestellten Ordner oder mit ``backup_all_files`` der ganze gemeinsame Speicher.

Ablauf: Das Gerät holt, was der Server schon hat (``state``), meldet Neues an
(``declare``), lädt fehlende Dateien hoch (``uploaded``) und nennt, was es nicht
mehr gibt (``gone``). Gelöschtes bleibt noch ``backup_media_days`` Tage liegen -
aus Versehen gelöscht heißt so: noch da.
"""
from __future__ import annotations

import asyncio
import io
import logging
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmCommand, MdmDevice, MdmMedia, MdmOrg
from . import appbackup, catalog, commands, databackup, offsite
from . import org as orgs
from .appbackup import BackupError

ALL = tenancy.ALL_TENANTS
logger = logging.getLogger("rimperio.mdm.mediabackup")
AGENT = "1.5.0"                                 # ab dieser Verwaltungs-App
ALL_FILES = "1.10.0"                            # ab hier auch den ganzen Speicher statt einzelner Ordner
MAX_RESTORE = 500                               # Dateien je Auftrag
MAX_PATHS = 5000                                # Pfade je Meldung
IMAGES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".gif": "GIF"}
PICTURES = (*IMAGES, ".heic", ".heif", ".avif", ".bmp", ".dng")
VIDEOS = (".mp4", ".mov", ".3gp", ".mkv", ".webm", ".avi", ".m4v")
SOUNDS = (".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac", ".aac", ".amr", ".wma")
CLOSED = ("android/data/", "android/obb/")      # gibt Android ab Version 11 keiner App
MAX_PREVIEW = 64 * 1024 ** 2                    # größere Bilder bekommen keine Vorschau
_thumbs = asyncio.Semaphore(4)


class Full(BackupError):
    """Kein Platz mehr - das Gerät braucht es mit weiteren Dateien nicht zu versuchen."""


def clean_folders(value: Any) -> List[str]:
    """Ordner im gemeinsamen Speicher. Wirft BackupError mit Klartext."""
    if not isinstance(value, list) or len(value) > 20:
        raise BackupError("Ordner für Bilder: ungültige Angabe")
    out: List[str] = []
    for item in value:
        folder = appbackup.clean_folder(item)
        if not folder:
            raise BackupError(f"Der Ordner „{str(item)[:80]}“ geht nicht. Beispiel: DCIM")
        if folder not in out:
            out.append(folder)
    if not out:
        raise BackupError("Bitte mindestens einen Ordner für Bilder angeben.")
    return out


def active(device: MdmDevice, org: Optional[MdmOrg]) -> bool:
    options = orgs.settings(org)
    return appbackup.active(device, org) and (options["backup_media"] or options["backup_all_files"])


def folders(device: MdmDevice, org: Optional[MdmOrg]) -> List[str]:
    """Diese Ordner soll das Handy sichern. "" = der ganze gemeinsame Speicher."""
    if not active(device, org):
        return []
    options = orgs.settings(org)
    whole = catalog.version_tuple(device.agent_version or "") >= catalog.version_tuple(ALL_FILES)
    return [""] if options["backup_all_files"] and whole else options["backup_media_folders"]


def ready(device: MdmDevice) -> bool:
    return appbackup.supported(device) and catalog.version_tuple(device.agent_version or "") >= catalog.version_tuple(AGENT)


def clean_path(value: Any) -> str:
    """Pfad einer Datei ab dem gemeinsamen Speicher. Lieber ablehnen als zurechtbiegen."""
    path = str(value or "")
    names = path.split("/")
    if not path or len(path) > 1000 or any(n in ("", ".", "..") or any(c < " " for c in n) for n in names):
        raise BackupError("Der Pfad der Datei ist ungültig.")
    return path


async def rows(db: AsyncSession, device_id: int) -> List[MdmMedia]:
    return list((await db.execute(select(MdmMedia).where(MdmMedia.device_id == device_id)
                                  .order_by(MdmMedia.id).execution_options(**ALL))).scalars())


async def used(db: AsyncSession, device_id: int) -> int:
    once = select(MdmMedia.sha256, MdmMedia.size).where(MdmMedia.device_id == device_id).distinct().subquery()
    return int((await db.execute(select(func.coalesce(func.sum(once.c.size), 0)).execution_options(**ALL))).scalar() or 0)


# =============================================================================
# Sichern
# =============================================================================
async def state(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> List[List[Any]]:
    """[Pfad, Größe, Änderungszeit] von allem, was vollständig hier liegt."""
    if not active(device, org):
        raise BackupError("Bilder werden auf diesem Gerät nicht gesichert.")
    found = [r for r in await rows(db, device.id) if r.status == "ready" and r.deleted_at is None]
    here = await offsite.present(db, device.tenant_id, {r.sha256 for r in found})
    return [[r.path, r.size, r.modified] for r in found if r.sha256 in here]


def _done(found: List[MdmMedia], row: MdmMedia) -> None:
    """Die Datei ist da: Eine frühere Fassung desselben Pfads gilt ab jetzt als ersetzt."""
    row.status, row.deleted_at = "ready", None
    for old in found:
        if old is not row and old.deleted_at is None:
            old.deleted_at = datetime.utcnow()


async def _same_path(db: AsyncSession, device_id: int, path: str) -> List[MdmMedia]:
    return list((await db.execute(select(MdmMedia).where(MdmMedia.device_id == device_id, MdmMedia.path == path)
                                  .execution_options(**ALL))).scalars())


async def declare(db: AsyncSession, device: MdmDevice, org: MdmOrg, data: Dict[str, Any]) -> Dict[str, Any]:
    """Datei anmelden: {missing: muss sie noch hochgeladen werden?} (ohne commit)."""
    if not active(device, org):
        raise BackupError("Bilder werden auf diesem Gerät nicht gesichert.")
    options, path, part = orgs.settings(org), clean_path(data.get("path")), appbackup._part(data, name=False)
    if path.lower().startswith(CLOSED) or not any(not f or path.startswith(f"{f}/") for f in folders(device, org)):
        raise BackupError("Dieser Ordner wird nicht gesichert.")
    modified = data.get("modified") if type(data.get("modified")) is int and 0 <= data["modified"] < 2 ** 53 else 0
    found = await _same_path(db, device.id, path)
    row = next((r for r in found if r.sha256 == part["sha256"]), None)
    here = bool(await offsite.present(db, device.tenant_id, [part["sha256"]]))
    if row is None:
        if await used(db, device.id) + part["size"] > options["backup_media_gb"] * 1024 ** 3:
            raise Full(f"Der Platz für Bilder und Dateien ist voll ({options['backup_media_gb']} GB).")
        row = MdmMedia(device_id=device.id, path=path, sha256=part["sha256"], size=part["size"], status="uploading")
        db.add(row)
    if not here:
        # Bilder sind einzeln klein und zusammen groß: Für sie gilt immer die volle Reserve.
        if reason := offsite.full(org, [part["size"]], least=appbackup.SMALL + 1):
            raise Full(reason)
    row.modified = modified
    if here:
        _done(found, row)
    else:
        row.status, row.deleted_at, row.created_at = "uploading", None, datetime.utcnow()
    await db.flush()
    return {"id": row.id, "missing": not here}


async def _waiting(db: AsyncSession, device_id: int, sha256: str) -> List[MdmMedia]:
    return list((await db.execute(select(MdmMedia).where(
        MdmMedia.device_id == device_id, MdmMedia.sha256 == sha256, MdmMedia.status == "uploading")
        .execution_options(**ALL))).scalars())


async def wanted(db: AsyncSession, device: MdmDevice, sha256: str) -> int:
    found = await _waiting(db, device.id, sha256)
    if not found:
        raise BackupError("Diese Datei ist nicht angemeldet.")
    return found[0].size


async def uploaded(db: AsyncSession, device: MdmDevice, sha256: str) -> None:
    for row in await _waiting(db, device.id, sha256):
        _done(await _same_path(db, device.id, row.path), row)
    await db.flush()


async def gone(db: AsyncSession, device: MdmDevice, org: MdmOrg, paths: Any) -> int:
    """Am Gerät nicht mehr da. Gelöscht wird hier noch nichts - nur die Frist beginnt."""
    if not active(device, org):
        raise BackupError("Bilder werden auf diesem Gerät nicht gesichert.")
    if not isinstance(paths, list) or len(paths) > MAX_PATHS:
        raise BackupError("Die Liste der Dateien ist ungültig.")
    out = await db.execute(update(MdmMedia).where(
        MdmMedia.device_id == device.id, MdmMedia.path.in_([p for p in paths if isinstance(p, str)]),
        MdmMedia.deleted_at.is_(None), MdmMedia.status == "ready").values(deleted_at=datetime.utcnow())
        .execution_options(synchronize_session=False, **ALL))
    return out.rowcount or 0


# =============================================================================
# Aufräumen
# =============================================================================
async def remove(db: AsyncSession, tenant_id: Optional[int], found: List[MdmMedia]) -> None:
    """Endgültig löschen, samt Dateien, die sonst niemand braucht (ohne commit)."""
    if not found:
        return
    hashes, ids = {r.sha256 for r in found}, [r.id for r in found]
    for start in range(0, len(ids), 5000):
        await db.execute(delete(MdmMedia).where(MdmMedia.id.in_(ids[start:start + 5000]))
                         .execution_options(synchronize_session="fetch", **ALL))
    await appbackup.release(db, tenant_id, hashes)


async def cleanup(db: AsyncSession) -> None:
    """Täglich: Gelöschtes nach Ablauf der Frist und abgebrochene Übertragungen."""
    now, days = datetime.utcnow(), {}
    for org in (await db.execute(select(MdmOrg).order_by(MdmOrg.id.desc()).execution_options(**ALL))).scalars():
        days[org.tenant_id] = orgs.settings(org)["backup_media_days"]
    old: Dict[Optional[int], List[MdmMedia]] = {}
    for row, tenant_id in (await db.execute(select(MdmMedia, MdmDevice.tenant_id).join(MdmDevice, MdmDevice.id == MdmMedia.device_id).where(
            MdmMedia.deleted_at.is_not(None) | (MdmMedia.status == "uploading")).execution_options(**ALL))).all():
        limit = appbackup.STALE if row.status == "uploading" else timedelta(days=days.get(tenant_id, orgs.DEFAULTS["backup_media_days"]))
        if (row.created_at if row.status == "uploading" else row.deleted_at) < now - limit:
            old.setdefault(tenant_id, []).append(row)
    for tenant_id, found in old.items():
        await remove(db, tenant_id, found)


# =============================================================================
# Zurückholen
# =============================================================================
async def order(db: AsyncSession, found: List[MdmMedia], target: MdmDevice, user: str) -> MdmCommand:
    """Auftrag an ein Gerät: das alte oder ein anderes desselben Mandanten (ohne commit)."""
    if not 0 < len(found) <= MAX_RESTORE:
        raise BackupError(f"Bitte 1 bis {MAX_RESTORE} Dateien auswählen.")
    owners = set((await db.execute(select(MdmDevice.tenant_id).where(MdmDevice.id.in_({r.device_id for r in found}))
                                   .execution_options(**ALL))).scalars())
    if owners != {target.tenant_id}:
        raise BackupError("Dieses Gerät gibt es nicht.")
    here = await offsite.present(db, target.tenant_id, {r.sha256 for r in found})
    if any(r.status != "ready" or r.sha256 not in here for r in found):
        raise BackupError("Mindestens eine Datei ist nicht vollständig gesichert.")
    if target.status != "enrolled" or not appbackup.supported(target):
        raise BackupError("Das geht nur auf Android-Geräten ohne Arbeitsprofil.")
    if not ready(target):
        raise BackupError(f"Das Gerät braucht „MDM RIMPERIO“ ab {AGENT}. Es aktualisiert sich von selbst.")
    if ((target.state or {}).get("app_backup") or {}).get("access") is False:
        raise BackupError("Am Gerät fehlt der Dateizugriff. Bitte dort in MDM RIMPERIO einschalten.")
    command = await commands.enqueue(db, target, "file_restore", {"ids": sorted(r.id for r in found)},
                                     origin="user", user=user, once=False)
    one, many = ("Ein Bild", "Bilder") if all(kind(r.path) == "image" for r in found) else ("Eine Datei", "Dateien")
    count = f"{one} wird" if len(found) == 1 else f"{len(found)} {many} werden"
    commands.event(db, target, "file_restore", f"{count} zurückgeholt.", actor=user)
    return command


async def allowed(db: AsyncSession, device: MdmDevice, org: MdmOrg, media_id: int) -> MdmMedia:
    """Was ein Gerät abholen darf: Eigenes (wenn die Person das selbst darf) oder einen offenen Auftrag."""
    row = (await db.execute(select(MdmMedia).where(MdmMedia.id == media_id, MdmMedia.status == "ready")
                            .execution_options(**ALL))).scalar_one_or_none()
    if row is not None:
        if row.device_id == device.id and await self_service(db, device, org):
            return row
        for command in await commands.open_commands(db, device.id, ["file_restore", "device_restore"]):
            payload = command.payload or {}
            if row.id in (payload.get("ids") or []) or payload.get("files") and payload.get("from") == row.device_id:
                return row
    raise BackupError("Diese Datei gibt es nicht.")


async def self_service(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> bool:
    return active(device, org) and bool((await appbackup.for_android(db, device, org) or {}).get("self"))


# =============================================================================
# Darstellung
# =============================================================================
def kind(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    return "image" if suffix in PICTURES else "video" if suffix in VIDEOS else "audio" if suffix in SOUNDS else "file"


def public(row: MdmMedia, current: bool = False) -> Dict[str, Any]:
    return {"id": row.id, "path": row.path, "name": row.path.rsplit("/", 1)[-1], "folder": row.path.rpartition("/")[0],
            "kind": kind(row.path), "size": row.size or 0, "modified": row.modified or 0,
            "preview": PurePosixPath(row.path).suffix.lower() in IMAGES,
            "deleted_at": row.deleted_at.isoformat() + "Z" if row.deleted_at else None,
            "replaced": current}                # am Gerät liegt unter diesem Namen eine andere Fassung


async def listing(db: AsyncSession, device: MdmDevice, *, deleted: bool, q: str = "", what: str = "", limit: int = 60, offset: int = 0
                  ) -> Dict[str, Any]:
    """``what``: media = nur Bilder und Videos, files = nur das Übrige."""
    crit = [MdmMedia.device_id == device.id, MdmMedia.status == "ready",
            MdmMedia.deleted_at.is_not(None) if deleted else MdmMedia.deleted_at.is_(None)]
    if what:
        shown = func.lower(MdmMedia.path).regexp_match(rf"\.({'|'.join(s[1:] for s in (*PICTURES, *VIDEOS))})$")
        crit.append(shown if what == "media" else ~shown)
    if q.strip():
        crit.append(func.lower(MdmMedia.path).contains(q.strip().lower(), autoescape=True))
    total = (await db.execute(select(func.count(MdmMedia.id)).where(*crit).execution_options(**ALL))).scalar() or 0
    order_by = MdmMedia.deleted_at.desc() if deleted else MdmMedia.modified.desc()
    found = list((await db.execute(select(MdmMedia).where(*crit).order_by(order_by, MdmMedia.id.desc()).limit(limit).offset(offset)
                                   .execution_options(**ALL))).scalars())
    current = set((await db.execute(select(MdmMedia.path).where(
        MdmMedia.device_id == device.id, MdmMedia.deleted_at.is_(None), MdmMedia.path.in_([r.path for r in found]))
        .execution_options(**ALL))).scalars()) if deleted and found else set()
    return {"total": total, "rows": [public(r, r.path in current) for r in found]}


async def summary(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    counts = dict((await db.execute(select(MdmMedia.deleted_at.is_not(None), func.count(MdmMedia.id)).where(
        MdmMedia.device_id == device.id, MdmMedia.status == "ready").group_by(MdmMedia.deleted_at.is_not(None))
        .execution_options(**ALL))).all())
    options, last = orgs.settings(org), (device.state or {}).get("app_backup") or {}
    problem, state = "", ((device.state or {}).get("saves") or {}).get("media")
    if active(device, org):
        if not ready(device):
            problem = f"Bilder brauchen „MDM RIMPERIO“ ab {AGENT} - das Gerät aktualisiert sich von selbst."
        elif state in databackup.STATES:
            problem = databackup.STATES[state]
        elif state == databackup.PART:
            problem = "Am Handy sind nur Bilder und Videos erlaubt, nicht alle Dateien."
        elif last.get("access") is False:
            problem = "Für Bilder fehlt der Dateizugriff - am Gerät in MDM RIMPERIO einschalten."
        elif options["backup_all_files"] and folders(device, org) != [""]:
            problem = f"Alle Dateien brauchen „MDM RIMPERIO“ ab {ALL_FILES} - bis dahin nur Bilder und Videos."
    return {"active": active(device, org), "all": folders(device, org) == [""], "state": state or "", "problem": problem,
            "present": counts.get(False, 0), "deleted": counts.get(True, 0),
            "used": await used(db, device.id), "days": options["backup_media_days"], "quota_gb": options["backup_media_gb"]}


def _thumbnail(found: offsite.Source, name: str) -> Optional[bytes]:
    from PIL import Image, ImageOps
    wanted_format = IMAGES.get(PurePosixPath(name).suffix.lower())
    if wanted_format is None:
        return None
    try:
        with found.open() as raw, Image.open(raw if raw.seekable() else io.BytesIO(raw.read()), formats=sorted(set(IMAGES.values()))) as image:
            image.draft("RGB", (640, 640))
            small = ImageOps.exif_transpose(image)
            small.thumbnail((320, 320))
            out = io.BytesIO()
            small.convert("RGB").save(out, "JPEG", quality=75)
            return out.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        logger.info("Keine Vorschau: %s", exc.__class__.__name__)
        return None


async def thumbnail(db: AsyncSession, tenant_id: Optional[int], row: MdmMedia) -> Optional[bytes]:
    if PurePosixPath(row.path).suffix.lower() not in IMAGES or (row.size or 0) > MAX_PREVIEW:
        return None
    name = row.path
    with offsite.hold():
        found = await offsite.source(db, tenant_id, row.sha256)
        await db.commit()                       # nicht mit offener Transaktion auf den Ablageort warten
        if found is None:
            return None
        async with _thumbs:
            return await asyncio.to_thread(_thumbnail, found, name)
