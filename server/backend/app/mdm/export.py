# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Mobilgerät als Backup-Auftrag: alles in eine Datei packen und wieder zurückholen
# ==============================================================================
"""
Die Sicherungen der Handys liegen auf dem RIMPERIO-Server. Ist der weg, sind auch
sie weg - darum geht ein Gerät als Auftrag ``mdm_device`` wie eine FRITZ!Box an
beliebig viele Orte (``app/backupjobs.py``), immer verschlüsselt.

Die Datei ist ein gewöhnliches ZIP: ``manifest.json``, ``geraet.json``, dazu
``apps/<Paket>/…``, ``bilder/<Pfad am Gerät>`` (auch alle anderen Dateien) und
``daten/…``: Kontakte, Kalender und SMS auch als vCard, iCalendar und XML (``portable``).
Was darin steht, braucht zum Lesen kein RIMPERIO.

Zurück geht es in zwei Schritten: Der Server holt die Datei vom Ort und legt
alles wieder bei sich ab (``start_import``). Von dort kommt es wie gewohnt aufs
Gerät.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, Iterator, List, Optional, Set, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import live
from ..models import MdmAppBackup, MdmCommand, MdmDataBackup, MdmDevice, MdmMedia, MdmOrg
from . import alerting, appbackup, appcontrol, commands, databackup, engine, mediabackup, offsite, portable, views
from . import org as orgs

logger = logging.getLogger("rimperio.mdm.export")
FORMAT = "rimperio-mobile"
VERSION = 1
FRESH_WAIT = 30 * 60                            # so lange darf das Gerät vorher noch selbst sichern (Sekunden)
POLL = 5
SPARE = 1024 ** 3
GIVE_UP = 3                                     # so viele Dateien nacheinander kommen nicht vom Ablageort: abbrechen
MANIFEST_LIMIT = 256 * 1024 ** 2
READABLE_LIMIT = 256 * 1024 ** 2                # größere Stände bleiben ohne vCard bzw. iCalendar
_importing: Set[int] = set()
_tasks: Set[asyncio.Task] = set()


class ExportError(ValueError):
    """Klartext für Protokoll und Oberfläche."""


def parts(device: MdmDevice, org: Optional[MdmOrg]) -> List[Dict[str, Any]]:
    """Was eine Sicherung dieses Geräts enthält - und warum etwas fehlt."""
    if not commands.is_apple(device):
        if not appbackup.supported(device):
            why = "nur auf Android-Geräten ohne Arbeitsprofil"
        elif device.ownership == "personal":
            why = "das Gerät gehört laut Zuordnung der Person"
        else:
            why = "ausgeschaltet – nur im Family-Betrieb, unter Einrichtung → Sicherungen"
    else:
        why = "Apple gibt das an keine Verwaltung heraus – dafür die iCloud-Sicherung nutzen"
    apps, media, data = appbackup.active(device, org), mediabackup.active(device, org), _data(device, org)
    off = "ausgeschaltet – unter Einrichtung → Sicherungen einschalten" if apps else why
    return [{"key": "device", "label": "Gerätedaten, Richtlinien und App-Liste", "ok": True, "why": ""},
            {"key": "apps", "label": "Apps, ihre Rechte und abgelegte Dateien", "ok": apps, "why": "" if apps else why},
            {"key": "media", "label": "Alle Dateien im gemeinsamen Speicher" if media and mediabackup.folders(device, org) == [""]
             else "Bilder und Videos", "ok": media, "why": "" if media else off},
            {"key": "data", "label": ", ".join(databackup.KINDS[k].label for k in data or databackup.KINDS), "ok": bool(data),
             "why": "" if data else off},
            {"key": "inside", "label": "Anmeldungen, Nachrichten und Spielstände in den Apps", "ok": False,
             "why": "gibt das Gerät an keine Verwaltung heraus – dafür die Sicherung von Google bzw. iCloud nutzen"}]


def _data(device: MdmDevice, org: Optional[MdmOrg]) -> List[str]:
    """Kontakte, Kalender ...: was eingeschaltet ist, ohne das, was die Person am Handy abgeschaltet hat."""
    saves = (device.state or {}).get("saves") or {}
    return [k for k in databackup.wanted(device, org) if saves.get(k) != "off"]


# =============================================================================
# Packen
# =============================================================================
async def _refresh(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg], log: Callable[[str], None]) -> bool:
    """Das Gerät vorher noch einmal sichern lassen. Klappt das nicht, zählt sein letzter Stand."""
    if not appbackup.active(device, org) or not appbackup.ready(device):
        return False
    if not views.online(device):
        log("Das Gerät war seit einem Tag nicht erreichbar – gesichert wird der letzte Stand auf dem Server.")
        return False
    command = await commands.enqueue(db, device, "app_backup", origin="system", user="Backup")
    await engine.wake(db, device)
    await db.commit()
    command_id = command.id
    log("Das Gerät sichert zuerst, was sich geändert hat …")
    await db.commit()
    until = datetime.utcnow() + timedelta(seconds=FRESH_WAIT)
    while datetime.utcnow() < until:
        found = (await db.execute(select(MdmCommand.status, MdmCommand.error).where(MdmCommand.id == command_id)
                                  .execution_options(**appbackup.ALL))).first()
        await db.commit()                       # nicht mit offener Transaktion warten
        if found is None or found.status not in commands.OPEN:
            if found is not None and found.status == "done":
                return True
            log(f"Das Gerät konnte nicht sichern ({(found.error if found else '') or 'abgebrochen'}) – gesichert wird der letzte Stand.")
            return False
        await asyncio.sleep(POLL)
    log(f"Das Gerät ist nach {FRESH_WAIT // 60} Minuten nicht fertig – gesichert wird der letzte Stand.")
    return False


def _facts(device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    """Wie die Oberfläche es zeigt, aber ohne Standort und ohne Knöpfe. Schlüssel und Codes sind dort nie dabei."""
    return {k: v for k, v in views.device_detail(device, org).items() if k not in ("location", "commands", "approval", "users")}


async def create(db: AsyncSession, device: MdmDevice, target: Path, *, media: bool, log: Callable[[str], None],
                 tick: Callable[[int, int], None] = lambda done, total: None) -> Dict[str, Any]:
    org = await orgs.find(db, device.tenant_id)
    fresh = device.status == "enrolled" and await _refresh(db, device, org, log)
    with offsite.hold():                        # sonst zögen Dateien um, während sie gepackt werden
        return await _create(db, device, org, target, media=media, log=log, fresh=fresh, tick=tick)


async def _create(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg], target: Path, *, media: bool, log: Callable[[str], None],
                  fresh: bool, tick: Callable[[int, int], None]) -> Dict[str, Any]:
    """Sicherung nach ``target`` schreiben. Rückgabe: Zahlen für den Lauf - bewusst ohne Namen von Apps und Dateien."""
    if device.status != "enrolled":
        raise ExportError("Das Gerät wird nicht mehr verwaltet. Frühere Sicherungen bleiben liegen.")
    await db.refresh(device)
    saves, tenant_id = appbackup.active(device, org), device.tenant_id
    newest: Dict[str, MdmAppBackup] = {}
    if saves:
        rows = await appbackup._rows(db, device.id)
        here = await appbackup.present(db, tenant_id, rows)
        for row in rows:
            if row.status == "ready" and not appbackup.missing(row, here):
                newest.setdefault(row.package, row)
        if not newest:
            raise ExportError("Von diesem Gerät liegt noch keine Sicherung vor. Es sichert im WLAN am Ladekabel, "
                              "oder beim Gerät unter Sicherungen → Jetzt sichern.")
    pictures: List[MdmMedia] = []
    if media and mediabackup.active(device, org):
        pictures = [r for r in await mediabackup.rows(db, device.id) if r.status == "ready" and r.deleted_at is None]
    chosen = _data(device, org)
    data = {k: r for k, r in (await databackup.newest(db, device)).items() if k in chosen}
    facts = {"device": _facts(device, org), "policies": await views.device_policies(db, device), "apps": await appcontrol.rows(db, device)}
    manifest = {"format": FORMAT, "version": VERSION, "created_at": datetime.utcnow().isoformat() + "Z",
                "device": {"name": alerting.device_name(device), "platform": device.platform, "model": device.model or "",
                           "serial": facts["device"]["serial"]}, "fresh": fresh, "apps": [], "media": [], "data": []}
    files: List[Tuple[str, Iterator[bytes]]] = []
    found = await offsite.sources(db, tenant_id, {p["sha256"] for row in newest.values() for p in appbackup.parts(row)} | {r.sha256 for r in pictures})
    for row in newest.values():
        manifest["apps"].append({"package": row.package, "name": row.name, "version": row.version, "version_code": row.version_code,
                                 "mark": row.mark, "apks": row.apks or [], "data": row.data, "permissions": row.permissions or [],
                                 "note": row.note or "", "created_at": row.created_at.isoformat() + "Z"})
        files += [(f"apps/{row.package}/{p['name']}", _blob(found, p["sha256"])) for p in row.apks or []]
        if row.data:
            files.append((f"apps/{row.package}/dateien.zip", _blob(found, row.data["sha256"])))
    for row in pictures:
        manifest["media"].append({"path": row.path, "sha256": row.sha256, "size": row.size, "modified": row.modified})
        files.append((f"bilder/{row.path}", _blob(found, row.sha256)))
    for kind, row in data.items():
        manifest["data"].append({"kind": kind, "sha256": row.sha256, "size": row.size, "count": row.count, "created_at": row.created_at.isoformat() + "Z"})
        path, secret = await databackup.content(db, row, device, org)
        files.append((f"daten/{databackup.KINDS[kind].file}", databackup.read(path, secret)))
        files += await asyncio.to_thread(_readable, row, path, secret)
    size = sum(p["size"] for row in newest.values() for p in appbackup.parts(row)) + sum(r.size for r in (*pictures, *data.values()))
    # Das ZIP und gleich danach seine verschlüsselte Fassung liegen kurz nebeneinander.
    if shutil.disk_usage(target.parent).free < 2 * size + SPARE:
        raise ExportError(f"Zum Packen fehlt Platz auf dem Server (nötig: {(2 * size + SPARE) / 1024 ** 3:.1f} GB).")
    await db.commit()
    log(", ".join([f"Wird gepackt: {len(newest)} Apps", f"{len(pictures)} Dateien", *(databackup.KINDS[k].label for k in data)]) + ".")
    lost = await asyncio.to_thread(_pack, target, manifest, facts, files, lambda done: tick(done, size))
    if lost:
        log(f"{lost} Dateien fehlten und sind nicht dabei.")
    for part in parts(device, org):
        if not part["ok"]:
            log(f"Nicht dabei: {part['label']} – {part['why']}.")
    if not media and mediabackup.active(device, org):
        log("Nicht dabei: Bilder und Dateien – im Auftrag abgewählt.")
    for kind in chosen:
        if kind not in data:
            log(f"Nicht dabei: {databackup.KINDS[kind].label} – davon gibt es noch keinen Stand.")
    return {"device_id": device.id, "model": device.model, "os_version": device.os_version, "fresh": fresh,
            "apps": len(newest), "media": len(pictures), "data": len(data), "lost": lost}


def _blob(found: Dict[str, offsite.Source], sha256: str) -> Iterator[bytes]:
    if sha256 not in found:
        raise FileNotFoundError(sha256)
    yield from found[sha256].blocks()


def _readable(row: MdmDataBackup, path: offsite.Source, secret: str) -> List[Tuple[str, Iterator[bytes]]]:
    """Kontakte, Kalender und SMS noch einmal so, dass man sie auch ohne RIMPERIO lesen kann. Klappt das nicht, bleibt das Original."""
    if row.kind not in ("contacts", "calendar", "sms") or row.size > READABLE_LIMIT:
        return []
    try:
        raw = b"".join(databackup.read(path, secret))
        if row.kind == "contacts":
            return [("daten/kontakte.vcf", iter([portable.vcards(raw)]))]
        if row.kind == "sms":
            return [("daten/sms.xml", iter([portable.smses(raw)]))]
        return [(f"daten/kalender/{name}.ics", iter([content])) for name, content in portable.calendars(raw)]
    except Exception:                           # etwas, das wir noch nicht kennen
        logger.exception("%s nicht umgewandelt", row.kind)
        return []


def _pack(target: Path, manifest: Dict[str, Any], facts: Dict[str, Any], files: List[Tuple[str, Iterator[bytes]]],
          tick: Callable[[int], None] = lambda done: None) -> int:
    lost, row, done = 0, 0, 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:      # APKs, JPEGs: längst gepackt
        for name, value in (("manifest.json", manifest), ("geraet.json", facts)):
            archive.writestr(name, json.dumps(value, ensure_ascii=False, indent=1, default=str), zipfile.ZIP_DEFLATED)
        for name, blocks in files:
            try:
                block: Optional[bytes] = next(blocks, b"")
            except (FileNotFoundError, databackup.BackupError) as exc:
                lost, row = lost + 1, row + 1 if isinstance(exc, offsite.Unreachable) else 0
                if row == GIVE_UP:              # nicht eine Datei ist weg, sondern der Ort: lieber keine Sicherung als eine leere
                    raise ExportError(str(exc)) from exc
                continue
            row = 0
            with archive.open(zipfile.ZipInfo(name, datetime.now().timetuple()[:6]), "w", force_zip64=True) as out:
                while block:
                    out.write(block)
                    done += len(block)
                    tick(done)
                    block = next(blocks, None)
    return lost


# =============================================================================
# Zurückholen
# =============================================================================
async def start_import(db: AsyncSession, run_id: int, device: MdmDevice, user: str) -> None:
    """Sicherung vom Ort holen und für ``device`` ablegen - im Hintergrund, das kann lange dauern."""
    if not appbackup.active(device, await orgs.find(db, device.tenant_id)):
        raise ExportError("Auf diesem Gerät sind Sicherungen ausgeschaltet oder nicht möglich.")
    if device.id in _importing:
        raise ExportError("Für dieses Gerät wird gerade schon eine Sicherung zurückgeholt.")
    _importing.add(device.id)
    task = asyncio.create_task(_import(run_id, device.id, user))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _import(run_id: int, device_id: int, user: str) -> None:
    from .. import backupjobs, tenancy
    from ..database import async_session
    from ..models import BackupRun
    tenancy.set_scope(None)                     # eigener Ablauf; geprüft hat das schon die Anfrage
    path: Optional[Path] = None
    try:
        async with async_session() as db:
            device = await db.get(MdmDevice, device_id)
            try:
                with live.watch("phone", f"mdm:{device_id}", "Sicherung vom Backup-Ort holen", target=alerting.device_name(device),
                                tenant_id=device.tenant_id, link=f"/mdm/devices/{device_id}") as seen:
                    live.say("Die Datei wird vom Ort geladen und entschlüsselt …")
                    path, _ = await backupjobs.fetch(db, await db.get(BackupRun, run_id), decrypt=True)
                    text, level = await bring_back(db, device, path), "info"
                    seen.finish("done", text)
            except Exception as exc:            # Ort nicht erreichbar, Schlüssel fehlt, Datei beschädigt ...
                await db.rollback()
                logger.warning("Sicherung aus Lauf %s nicht zurückgeholt: %s", run_id, exc)
                device = await db.get(MdmDevice, device_id)
                text, level = f"Sicherung ließ sich nicht vom Ort holen: {exc}", "error"
            if device is not None:
                commands.event(db, device, "backup_import", text, level=level, actor=user)
                await db.commit()
    finally:
        _importing.discard(device_id)
        if path is not None:
            path.unlink(missing_ok=True)


def _manifest(archive: zipfile.ZipFile) -> Dict[str, Any]:
    try:
        if archive.getinfo("manifest.json").file_size > MANIFEST_LIMIT:
            raise ExportError("Die Sicherung ist unlesbar.")
        out = json.loads(archive.read("manifest.json"))
    except (KeyError, ValueError) as exc:
        raise ExportError("Das ist keine Sicherung eines Mobilgeräts.") from exc
    if not isinstance(out, dict) or out.get("format") != FORMAT:
        raise ExportError("Das ist keine Sicherung eines Mobilgeräts.")
    if out.get("version") != VERSION:
        raise ExportError("Die Sicherung stammt von einer neueren RIMPERIO-Fassung.")
    return out


def _unpack(archive: zipfile.ZipFile, tenant_id: Optional[int], name: str, sha256: str) -> bool:
    """Eine Datei in die Ablage legen, wenn ihre Prüfsumme stimmt."""
    target = appbackup._folder(tenant_id) / sha256[:2] / sha256
    target.parent.mkdir(parents=True, exist_ok=True)
    temp, digest = target.parent / f".upload-{os.urandom(6).hex()}", hashlib.sha256()
    try:
        with archive.open(name) as source, temp.open("wb") as out:
            while block := source.read(1024 * 1024):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != sha256:
            return False
        temp.replace(target)
        return True
    except (KeyError, zipfile.BadZipFile):
        return False
    finally:
        temp.unlink(missing_ok=True)


async def _inside(archive: zipfile.ZipFile, name: str) -> AsyncIterator[bytes]:
    with archive.open(name) as source:
        while block := await asyncio.to_thread(source.read, 1024 * 1024):
            yield block


async def _bring_data(db: AsyncSession, device: MdmDevice, org: MdmOrg, archive: zipfile.ZipFile, entries: List[Any]) -> Tuple[List[str], int]:
    """Kontakte, Kalender ... als Stände eintragen, mit ihrem alten Datum. Rückgabe: (was dazukam, wie viel beschädigt war)."""
    came, broken = [], 0
    rows = await databackup.rows(db, device.id)
    here = await databackup.present(db, device.tenant_id, rows)
    known = {(r.kind, r.sha256) for r in rows if databackup.complete(r, here)}
    for item in entries:
        kind = databackup.KINDS.get(str(item.get("kind") or ""))
        try:
            if kind is None:
                raise databackup.BackupError("Unbekannte Art")
            part = appbackup._part(item, name=False)
            if (kind.key, part["sha256"]) in known:
                continue
            at = datetime.fromisoformat(str(item.get("created_at") or "").removesuffix("Z"))
            await databackup.keep(db, device, org, kind.key, _inside(archive, f"daten/{kind.file}"), sha256=part["sha256"], size=part["size"],
                                  count=max(0, part["count"]), note=databackup.FETCHED, at=at.replace(tzinfo=None))
        except (databackup.BackupError, KeyError, ValueError, zipfile.BadZipFile):
            broken += 1
            continue
        came.append(kind.label)
    return came, broken


async def bring_back(db: AsyncSession, device: MdmDevice, path: Path) -> str:
    """Apps und Daten als Stände, Dateien als „gelöscht“ eintragen: So stehen sie zur Auswahl. Am Gerät ändert sich nichts."""
    tenant_id, apps, pictures, broken = device.tenant_id, 0, 0, 0
    with zipfile.ZipFile(path) as archive:
        manifest = await asyncio.to_thread(_manifest, archive)
        if reason := appbackup.full(path.stat().st_size):
            raise ExportError(reason)
        known = {(r.package, r.mark, r.version_code) for r in await appbackup._rows(db, device.id) if r.status == "ready"}
        for item in manifest.get("apps") or []:
            package = str(item.get("package") or "")
            if not appbackup._PACKAGE.fullmatch(package):
                broken += 1
                continue
            if (package, item.get("mark"), item.get("version_code")) in known:
                continue
            apks = [appbackup._part(p, name=True) for p in item.get("apks") or []]
            data = appbackup._part(item["data"], name=False) if item.get("data") else None
            wanted = [(f"apps/{package}/{p['name']}", p["sha256"]) for p in apks] + ([(f"apps/{package}/dateien.zip", data["sha256"])] if data else [])
            here = await offsite.present(db, tenant_id, {sha256 for _, sha256 in wanted})
            if not apks or not all([await asyncio.to_thread(_unpack, archive, tenant_id, *w) for w in wanted if w[1] not in here]):
                broken += 1
                continue
            row = MdmAppBackup(device_id=device.id, package=package, name=appbackup._text(item.get("name"), 255) or package,
                               version=appbackup._text(item.get("version"), 64), version_code=appbackup._text(item.get("version_code"), 32),
                               status="ready", mark=appbackup._text(item.get("mark"), 64), apks=apks, data=data,
                               permissions=[p for p in item.get("permissions") or [] if isinstance(p, str) and appbackup._PERMISSION.fullmatch(p)],
                               note=databackup.FETCHED)
            row.size = sum({p["sha256"]: p["size"] for p in appbackup.parts(row)}.values())
            db.add(row)
            await db.commit()                   # sonst räumte „cleanup“ frisch abgelegte Dateien wieder weg
            apps += 1
            live.say(f"App „{row.name}“")
        have = {(r.path, r.sha256) for r in await mediabackup.rows(db, device.id) if r.status == "ready"}
        for item in manifest.get("media") or []:
            try:
                name, part = mediabackup.clean_path(item.get("path")), appbackup._part(item, name=False)
            except appbackup.BackupError:
                broken += 1
                continue
            here = bool(await offsite.present(db, tenant_id, [part["sha256"]]))
            if here and (name, part["sha256"]) in have:
                continue
            if not here and not await asyncio.to_thread(_unpack, archive, tenant_id, f"bilder/{name}", part["sha256"]):
                broken += 1
                continue
            if (name, part["sha256"]) not in have:
                modified = item.get("modified")
                db.add(MdmMedia(device_id=device.id, path=name, sha256=part["sha256"], size=part["size"], status="ready",
                                modified=modified if type(modified) is int else 0, deleted_at=datetime.utcnow()))
                await db.commit()
            pictures += 1
            live.say(name)
        came, bad = await _bring_data(db, device, await orgs.ensure(db, tenant_id), archive, manifest.get("data") or [])
        broken += bad
    text = ", ".join([f"Vom Backup-Ort zurückgeholt: {apps} Apps", f"{pictures} Bilder und Dateien", *came]) + ". Das steht jetzt unter Sicherungen zur Auswahl."
    return text + (f" {broken} Einträge waren beschädigt." if broken else "")
