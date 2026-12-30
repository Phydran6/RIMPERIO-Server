# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.30.23.00.00
# Beschreibung: RIMPERIO - App-Sicherungen: Apps der Familiengeräte aufheben und zurückholen (nur Family)
# ==============================================================================
"""
Was eine Sicherung enthält - und was Android nicht hergibt:

* **App** - alle Teile der APK, genau in dieser Fassung
* **Rechte** - welche Freigaben die App hatte (Kamera, Standort ...)
* **Dateien** - was die App offen ablegt: ``Android/media/<Paket>`` (dort liegt
  z. B. die eigene Sicherung von WhatsApp) und die Ordner, die jemand der App
  zugeordnet hat

Den inneren Speicher einer App (``/data/data``) gibt Android keiner anderen App,
auch der Geräteverwaltung nicht. Dafür ist die Sicherung von Google da; im
Family-Betrieb schaltet ``desired`` sie auf den Geräten frei.

Ablauf: Das Gerät fragt nach dem letzten Stand (``marks``), meldet je geänderter
App einen Eintrag an (``begin``), lädt fehlende Dateien hoch (``receive``) und
schließt ab (``finish``). Dateien liegen je Mandant unter ihrer Prüfsumme - eine
unveränderte App belegt den Platz nur einmal. Auf Wunsch bleiben sie nicht hier,
sondern gehen an einen Backup-Ort (``offsite``).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO, Callable, Dict, Iterable, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import FamilyDevice, MdmAppBackup, MdmCommand, MdmDataBackup, MdmDevice, MdmMedia, MdmOrg
from . import catalog, commands
from . import org as orgs

ALL = tenancy.ALL_TENANTS
logger = logging.getLogger("rimperio.mdm.appbackup")
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data")) / "mdm" / "backups"
AGENT = "1.4.0"                                 # ab dieser Verwaltungs-App
MAX_FILE = 4 * 1024 ** 3
RESERVE = 5 * 1024 ** 3                         # so viel bleibt auf dem Server immer frei
SMALL = 50 * 1024 ** 2                          # bis hierhin gilt eine Datei als klein: Kontakte, SMS und Ähnliches ...
SMALL_RESERVE = 512 * 1024 ** 2                 # ... und darf auch dann noch, wenn für Apps und Bilder kein Platz mehr ist
STALE = timedelta(days=2)                       # angefangene Sicherungen und verwaiste Dateien
_SHA = re.compile(r"[0-9a-f]{64}")
_PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+")
_PERMISSION = re.compile(r"[A-Za-z][A-Za-z0-9_.]{2,199}")
_APK = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,199}\.apk")


class BackupError(ValueError):
    """Klartext für Gerät und Oberfläche."""


# =============================================================================
# Wer darf?
# =============================================================================
def supported(device: MdmDevice) -> bool:
    return device.platform == "android" and device.channel in ("owner", "app")


def ready(device: MdmDevice) -> bool:
    return supported(device) and catalog.version_tuple(device.agent_version or "") >= catalog.version_tuple(AGENT)


def active(device: MdmDevice, org: Optional[MdmOrg]) -> bool:
    options = orgs.settings(org)
    # Gehört das Gerät ausdrücklich der Person, bleiben ihre Apps ihre Sache.
    return options["mode"] == "home" and options["app_backup"] and supported(device) and device.ownership != "personal"


async def of_child(db: AsyncSession, device_id: int) -> bool:
    return (await db.execute(select(FamilyDevice.id).where(FamilyDevice.mdm_device_id == device_id)
                             .execution_options(**ALL))).first() is not None


async def for_android(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> Optional[Dict[str, Any]]:
    """Teil „app_backup“ im Soll-Zustand. Auf Kindergeräten holen nur die Eltern Apps zurück."""
    from . import databackup, mediabackup
    if not active(device, org):
        return None
    options, media, data = orgs.settings(org), mediabackup.folders(device, org), databackup.for_phone(device, org)
    return {"files": bool(options["backup_files"]), "folders": options["backup_folders"],
            "self": bool(options["backup_self"]) and not await of_child(db, device.id),
            **({"media": media} if media else {}), **({"data": data} if data else {})}


# =============================================================================
# Dateien
# =============================================================================
def _folder(tenant_id: Optional[int]) -> Path:
    return DATA_DIR / f"t{tenant_id or 0}"


def blob(tenant_id: Optional[int], sha256: str) -> Optional[Path]:
    path = _folder(tenant_id) / sha256[:2] / sha256 if _SHA.fullmatch(sha256 or "") else None
    return path if path is not None and path.is_file() else None


def parts(row: MdmAppBackup) -> List[Dict[str, Any]]:
    return [*(row.apks or []), *([row.data] if row.data else [])]


def missing(row: MdmAppBackup, here: Set[str]) -> List[str]:
    """Was fehlt? ``here`` kommt aus ``present``."""
    return list(dict.fromkeys(p["sha256"] for p in parts(row) if p["sha256"] not in here))


async def present(db: AsyncSession, tenant_id: Optional[int], rows: Iterable[MdmAppBackup]) -> Set[str]:
    """Welche Dateien dieser Sicherungen gibt es - auf dem Server oder am Ablageort?"""
    from . import offsite
    return await offsite.present(db, tenant_id, {p["sha256"] for row in rows for p in parts(row)})


async def _rows(db: AsyncSession, device_id: int) -> List[MdmAppBackup]:
    return list((await db.execute(select(MdmAppBackup).where(MdmAppBackup.device_id == device_id)
                                  .order_by(MdmAppBackup.id.desc()).execution_options(**ALL))).scalars())


async def used(db: AsyncSession, device_id: int) -> int:
    """Belegter Platz eines Geräts. Gleiche Dateien zählen einmal."""
    return sum({p["sha256"]: p["size"] for row in await _rows(db, device_id) for p in parts(row)}.values())


# =============================================================================
# Sichern
# =============================================================================
async def marks(db: AsyncSession, device: MdmDevice) -> Dict[str, str]:
    """Je App der Stand der jüngsten vollständigen Sicherung - gleicher Stand: nichts zu tun."""
    newest: Dict[str, MdmAppBackup] = {}
    for row in await _rows(db, device.id):
        if row.status == "ready":
            newest.setdefault(row.package, row)
    here = await present(db, device.tenant_id, newest.values())
    out = {package: "" if missing(row, here) else row.mark or "" for package, row in newest.items()}
    return out


def _part(item: Any, *, name: bool) -> Dict[str, Any]:
    item = item if isinstance(item, dict) else {}
    size, digest = item.get("size"), str(item.get("sha256") or "").lower()
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_FILE or not _SHA.fullmatch(digest):
        raise BackupError("Die Angaben zur Datei sind ungültig.")
    if not name:
        count = item.get("count")
        return {"sha256": digest, "size": size, "count": count if isinstance(count, int) else 0,
                "roots": [r for r in (clean_folder(x) for x in (item.get("roots") or [])[:20]) if r]}
    if not _APK.fullmatch(str(item.get("name") or "")):
        raise BackupError("Die Angaben zur Datei sind ungültig.")
    return {"name": item["name"], "sha256": digest, "size": size}


def _text(value: Any, size: int) -> str:
    return "".join(c for c in str(value if value is not None else "") if c >= " ")[:size].strip()


def _gb(size: int) -> str:
    return f"{max(0, size) / 1024 ** 3:.1f}".replace(".", ",") + " GB"


def full(size: int) -> str:
    """Warum passen ``size`` Bytes nicht mehr auf den Server? "" = sie passen."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    free, reserve = shutil.disk_usage(DATA_DIR).free, SMALL_RESERVE if size <= SMALL else RESERVE
    if free - size >= reserve:
        return ""
    return (f"Auf dem Server ist zu wenig Speicher frei: noch {_gb(free)}, davon bleiben {_gb(reserve)} als Reserve. "
            "Dort Platz schaffen, die Festplatte vergrößern oder in RIMPERIO einen Ablageort außerhalb des Servers wählen.")


async def begin(db: AsyncSession, device: MdmDevice, org: MdmOrg, data: Dict[str, Any]) -> Dict[str, Any]:
    """Eintrag anlegen: {id, missing: [Prüfsummen, die noch hochzuladen sind]}."""
    from . import offsite
    if not active(device, org):
        raise BackupError("Die Sicherungen sind ausgeschaltet.")
    package = str(data.get("package") or "")
    if not _PACKAGE.fullmatch(package) or len(package) > 255:
        raise BackupError("Der Paketname fehlt.")
    apks = [_part(p, name=True) for p in (data.get("apks") or [])[:200]]
    if "base.apk" not in [p["name"] for p in apks] or len({p["name"] for p in apks}) != len(apks):
        raise BackupError("Die App-Datei fehlt.")
    row = MdmAppBackup(device_id=device.id, package=package, name=_text(data.get("name"), 255) or package,
                       version=_text(data.get("version"), 64), version_code=_text(data.get("version_code"), 32),
                       status="uploading", mark=_text(data.get("mark"), 64), apks=apks,
                       data=_part(data["data"], name=False) if data.get("data") else None,
                       permissions=[p for p in (data.get("permissions") or [])[:200] if isinstance(p, str) and _PERMISSION.fullmatch(p)],
                       note=_text(data.get("note"), 500))
    row.size = sum({p["sha256"]: p["size"] for p in parts(row)}.values())
    known = {p["sha256"] for old in await _rows(db, device.id) for p in parts(old)}
    sizes = {p["sha256"]: p["size"] for p in parts(row) if p["sha256"] not in known}
    fresh = sum(sizes.values())
    quota = orgs.settings(org)["backup_quota_gb"]
    if await used(db, device.id) + fresh > quota * 1024 ** 3:
        raise BackupError(f"Der Platz für dieses Gerät ist voll ({quota} GB). Alte Sicherungen löschen oder die Grenze erhöhen.")
    if fresh and (reason := offsite.full(org, sizes.values())):
        raise BackupError(reason)
    # Ein abgebrochener Versuch derselben App ist damit hinfällig.
    for old in await _rows(db, device.id):
        if old.package == package and old.status == "uploading":
            await db.delete(old)
    db.add(row)
    await db.flush()
    return {"id": row.id, "missing": missing(row, await present(db, device.tenant_id, [row]))}


async def wanted(db: AsyncSession, device: MdmDevice, sha256: str) -> int:
    """Größe einer angemeldeten Datei. Unangemeldetes nimmt der Server nicht an."""
    for row in await _rows(db, device.id):
        if row.status == "uploading":
            for part in parts(row):
                if part["sha256"] == sha256:
                    return part["size"]
    raise BackupError("Diese Datei ist nicht angemeldet.")


async def receive(tenant_id: Optional[int], sha256: str, size: int, chunks: AsyncIterator[bytes], *, name: str = "",
                  seal: Optional[Callable[[BinaryIO], Any]] = None) -> None:
    """Datei ablegen - nur, wenn Länge und Prüfsumme stimmen. ``seal`` verschlüsselt sie; dann liegt sie unter ``name``."""
    from . import offsite
    if size > SMALL or not seal:                # Kontakte und Ähnliches sind klein und warten nicht
        async with offsite.passing(tenant_id, size):
            await _store(tenant_id, sha256, size, chunks, name or sha256, seal)
    else:
        await _store(tenant_id, sha256, size, chunks, name or sha256, seal)


async def _store(tenant_id: Optional[int], sha256: str, size: int, chunks: AsyncIterator[bytes], name: str,
                 seal: Optional[Callable[[BinaryIO], Any]]) -> None:
    target = _folder(tenant_id) / name[:2] / name
    await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
    temp, digest, count = target.parent / f".upload-{os.urandom(6).hex()}", hashlib.sha256(), 0
    try:
        with temp.open("wb") as handle:
            out = await asyncio.to_thread(seal, handle) if seal else handle
            async for block in chunks:
                count += len(block)
                if count > size:
                    raise BackupError("Die Datei ist länger als angemeldet.")
                await asyncio.to_thread(out.write, block)
                digest.update(block)
            if seal:
                await asyncio.to_thread(out.close)
        if count != size or digest.hexdigest() != sha256:
            raise BackupError("Die Datei ist unterwegs beschädigt worden.")
        temp.replace(target)
    except OSError as exc:
        logger.error("Sicherung nicht gespeichert: %s", exc)
        raise BackupError("Der Server konnte die Datei nicht speichern.") from exc
    finally:
        temp.unlink(missing_ok=True)


async def finish(db: AsyncSession, device: MdmDevice, org: MdmOrg, backup_id: int) -> None:
    row = next((r for r in await _rows(db, device.id) if r.id == backup_id), None)
    if row is None or row.status != "uploading":
        raise BackupError("Diese Sicherung gibt es nicht.")
    if missing(row, await present(db, device.tenant_id, [row])):
        raise BackupError("Es fehlen noch Dateien.")
    row.status, row.created_at = "ready", datetime.utcnow()
    await db.flush()
    same = [r for r in await _rows(db, device.id) if r.package == row.package and r.status == "ready"]
    await remove(db, device.tenant_id, same[orgs.settings(org)["backup_keep"]:])


# =============================================================================
# Aufräumen
# =============================================================================
async def _referenced(db: AsyncSession, tenant_id: Optional[int]) -> Set[str]:
    crit = MdmDevice.tenant_id.is_(None) if tenant_id is None else MdmDevice.tenant_id == tenant_id
    rows = (await db.execute(select(MdmAppBackup).join(MdmDevice, MdmDevice.id == MdmAppBackup.device_id).where(crit)
                             .execution_options(**ALL))).scalars()
    media = (await db.execute(select(MdmMedia.sha256).join(MdmDevice, MdmDevice.id == MdmMedia.device_id).where(crit)
                              .distinct().execution_options(**ALL))).scalars()
    data = (await db.execute(select(MdmDataBackup.file).join(MdmDevice, MdmDevice.id == MdmDataBackup.device_id).where(crit)
                             .execution_options(**ALL))).scalars()
    return {p["sha256"] for row in rows for p in parts(row)} | set(media) | set(data)


async def remove(db: AsyncSession, tenant_id: Optional[int], rows: List[MdmAppBackup]) -> None:
    """Sicherungen löschen, dazu Dateien, die sonst niemand mehr braucht (ohne commit)."""
    if not rows:
        return
    hashes = {p["sha256"] for row in rows for p in parts(row)}
    for row in rows:
        await db.delete(row)
    await release(db, tenant_id, hashes)


async def release(db: AsyncSession, tenant_id: Optional[int], hashes: Set[str]) -> None:
    """Dateien löschen, auf die nach dem Löschen ihrer Zeilen nichts mehr zeigt - weder App noch Bild noch Kontakte."""
    from . import offsite
    await db.flush()
    unused = hashes - await _referenced(db, tenant_id)
    await offsite.forget(db, tenant_id, unused)
    for sha256 in unused:
        path = blob(tenant_id, sha256)
        if path is not None:
            path.unlink(missing_ok=True)


async def forget(db: AsyncSession, device: MdmDevice) -> None:
    """Vor dem Löschen eines Geräts."""
    from . import databackup, mediabackup
    await databackup.remove(db, device.tenant_id, await databackup.rows(db, device.id))
    await mediabackup.remove(db, device.tenant_id, await mediabackup.rows(db, device.id))
    await remove(db, device.tenant_id, await _rows(db, device.id))


async def cleanup(db: AsyncSession) -> None:
    """Täglich: abgebrochene Sicherungen und Dateien ohne Eintrag."""
    limit = datetime.utcnow() - STALE
    for row in (await db.execute(select(MdmAppBackup).where(MdmAppBackup.status == "uploading", MdmAppBackup.created_at < limit)
                                 .execution_options(**ALL))).scalars():
        await db.delete(row)
    await db.flush()
    from . import offsite
    await offsite.cleanup(db)
    if not DATA_DIR.is_dir():
        return
    for folder in DATA_DIR.glob("t*"):
        if not folder.name[1:].isdigit():
            continue
        known, old = await _referenced(db, int(folder.name[1:]) or None), time.time() - STALE.total_seconds()
        for path in folder.glob("*/*"):
            if path.name not in known and path.is_file() and path.stat().st_mtime < old:
                path.unlink(missing_ok=True)


# =============================================================================
# Zurückholen
# =============================================================================
PARTS = ("app", "permissions", "files")


def clean_parts(row: MdmAppBackup, values: Dict[str, Any]) -> Dict[str, bool]:
    out = {k: bool(values.get(k)) for k in PARTS}
    out["files"] = out["files"] and bool(row.data)
    out["permissions"] = out["permissions"] and bool(row.permissions)
    if not any(out.values()):
        raise BackupError("Bitte auswählen, was zurückkommen soll.")
    return out


async def order(db: AsyncSession, row: MdmAppBackup, target: MdmDevice, values: Dict[str, Any], user: str) -> MdmCommand:
    """Auftrag an ein Gerät: das alte oder ein neues desselben Mandanten (ohne commit)."""
    source = (await db.execute(select(MdmDevice).where(MdmDevice.id == row.device_id).execution_options(**ALL))).scalar_one()
    if source.tenant_id != target.tenant_id:
        raise BackupError("Dieses Gerät gibt es nicht.")
    if row.status != "ready" or missing(row, await present(db, source.tenant_id, [row])):
        raise BackupError("Diese Sicherung ist unvollständig - es fehlen Dateien.")
    if target.status != "enrolled" or not supported(target):
        raise BackupError("Das geht nur auf Android-Geräten ohne Arbeitsprofil.")
    if not ready(target):
        raise BackupError(f"Das Gerät braucht „MDM RIMPERIO“ ab {AGENT}. Es aktualisiert sich von selbst.")
    chosen = clean_parts(row, values)
    for command in await commands.open_commands(db, target.id, ["app_restore"]):
        if (command.payload or {}).get("backup_id") == row.id:
            raise BackupError("Diese Wiederherstellung läuft schon.")
    command = await commands.enqueue(db, target, "app_restore", {
        "backup_id": row.id, "package": row.package, "name": row.name, "version": row.version, **chosen,
        "replace": bool(values.get("replace"))}, origin="user", user=user, once=False)
    commands.event(db, target, "app_restore", f"„{row.name}“ wird wiederhergestellt.", actor=user)
    return command


async def allowed(db: AsyncSession, device: MdmDevice, org: MdmOrg, backup_id: int) -> MdmAppBackup:
    """Was ein Gerät abholen darf: eigene Sicherungen (wenn die Person das selbst darf) oder einen offenen Auftrag."""
    row = (await db.execute(select(MdmAppBackup).where(MdmAppBackup.id == backup_id, MdmAppBackup.status == "ready")
                            .execution_options(**ALL))).scalar_one_or_none()
    if row is not None:
        if row.device_id == device.id and ((await for_android(db, device, org)) or {}).get("self"):
            return row
        for command in await commands.open_commands(db, device.id, ["app_restore", "device_restore"]):
            payload = command.payload or {}
            if row.id == payload.get("backup_id") or row.id in (payload.get("apps") or []):
                return row
    raise BackupError("Diese Sicherung gibt es nicht.")


# =============================================================================
# Darstellung und Einstellungen
# =============================================================================
def public(row: MdmAppBackup, here: Set[str]) -> Dict[str, Any]:
    return {"id": row.id, "device_id": row.device_id, "package": row.package, "name": row.name, "version": row.version or "",
            "version_code": row.version_code or "", "size": row.size or 0, "permissions": len(row.permissions or []),
            "files": (row.data or {}).get("count", 0), "files_size": (row.data or {}).get("size", 0), "note": row.note or "",
            "complete": not missing(row, here), "created_at": row.created_at.isoformat() + "Z"}


async def listing(db: AsyncSession, device: MdmDevice) -> List[Dict[str, Any]]:
    done = [r for r in await _rows(db, device.id) if r.status == "ready"]
    here = await present(db, device.tenant_id, done)
    return [public(r, here) for r in done]


async def summary(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    rows, last = await _rows(db, device.id), (device.state or {}).get("app_backup") or {}
    done = [r for r in rows if r.status == "ready"]
    if not supported(device):
        problem = "Im Arbeitsprofil nicht möglich, nur auf Android-Geräten der Familie."
    elif device.ownership == "personal":
        problem = "Das Gerät gehört der Person - unter Übersicht → Zuordnung auf den Haushalt umstellen, dann wird es gesichert."
    elif not ready(device):
        problem = f"Braucht „MDM RIMPERIO“ ab {AGENT} - das Gerät aktualisiert sich von selbst."
    elif orgs.settings(org)["backup_files"] and last.get("access") is False:
        problem = "Für Dateien fehlt der Dateizugriff - am Gerät in MDM RIMPERIO einschalten. Apps werden trotzdem gesichert."
    else:
        problem = ""
    return {"device_id": device.id, "apps": len({r.package for r in done}), "backups": len(done), "used": await used(db, device.id),
            "last": last, "problem": problem, "active": active(device, org), "supported": supported(device), "ready": ready(device),
            "enrolled": device.status == "enrolled"}


def note(device: MdmDevice, data: Dict[str, Any]) -> None:
    """Ergebnis eines Laufs merken (ohne commit). ``partial``: nur Kontakte und Ähnliches, etwa gleich nach der Erlaubnis am Handy."""
    from . import databackup
    if data.get("partial") is True:
        last = (device.state or {}).get("app_backup") or {}
        device.state = {**(device.state or {}), "app_backup": {**last, "data": databackup.clean_report(data.get("data"))}}
        return
    failed = [{"package": _text(f.get("package"), 255), "name": _text(f.get("name"), 255), "text": _text(f.get("text"), 300)}
              for f in (data.get("failed") or [])[:100] if isinstance(f, dict)]
    count = data.get("saved")
    device.state = {**(device.state or {}), "app_backup": {
        "at": datetime.utcnow().isoformat() + "Z", "saved": count if isinstance(count, int) else 0, "failed": failed,
        "media": media if isinstance(media := data.get("media"), int) and not isinstance(media, bool) else None,
        "access": data.get("access") if isinstance(data.get("access"), bool) else None, "error": _text(data.get("error"), 300),
        "data": databackup.clean_report(data.get("data"))}}


def clean_folder(value: Any) -> str:
    """Ordner im gemeinsamen Speicher, ohne Anfangs-/Endstrich. "" = nicht erlaubt."""
    names = [n for n in str(value or "").strip().split("/") if n]
    if not names or any(n in (".", "..") or any(c < " " for c in n) for n in names):
        return ""
    # Android/data und Android/obb gibt Android ab Version 11 nicht heraus.
    if names[0].lower() == "android" and (len(names) < 3 or names[1].lower() != "media"):
        return ""
    return "/".join(names)[:300]


def clean_folders(value: Any) -> Dict[str, List[str]]:
    """{Paket: [Ordner]}. Wirft BackupError mit Klartext."""
    if not isinstance(value, dict) or len(value) > 200:
        raise BackupError("Ordner: ungültige Angabe")
    out: Dict[str, List[str]] = {}
    for package, folders in value.items():
        if not _PACKAGE.fullmatch(str(package)):
            raise BackupError(f"„{str(package)[:80]}“ ist kein Paketname.")
        if not isinstance(folders, list):
            raise BackupError("Ordner: ungültige Angabe")
        for folder in folders[:20]:
            path = clean_folder(folder)
            if not path:
                raise BackupError(f"Der Ordner „{str(folder)[:80]}“ geht nicht. Beispiel: Documents/MeineApp")
            out.setdefault(package, []).append(path)
    return out
