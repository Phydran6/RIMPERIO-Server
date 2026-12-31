# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Handy kaputt oder neu: alles Gesicherte eines Handys auf ein anderes holen (nur Family)
# ==============================================================================
"""
Der Auftrag (``device_restore``) nennt, was mitkommt: Apps samt Dateien, Kontakte und andere Daten, Bilder und Dateien.
Das Ziel ist ein neues Handy oder dasselbe, etwa nach dem Zurücksetzen.

Er wird nicht zugestellt wie andere Befehle, sondern steht im Soll-Zustand (``transfer``), bis das Handy „fertig“ meldet
oder ihn jemand abbricht. Am Handy erscheint eine Seite: Dort erlaubt die Person, was Android nur ihr erlaubt, und tippt
auf „Jetzt zurückholen“. Ohne volle Verwaltung fragt Android bei jeder App noch einmal nach. Was schon da ist, wird
übersprungen - nach einer Unterbrechung geht es also dort weiter, wo es aufgehört hat.

Einstellungen setzt der Server gleich selbst (``databackup.put_settings``).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmAppBackup, MdmCommand, MdmDataBackup, MdmDevice, MdmMedia, MdmOrg
from . import alerting, appbackup, commands, databackup, watch
from .appbackup import BackupError

ALL = tenancy.ALL_TENANTS
KIND = "device_restore"
PAGE = 500                                      # Dateien je Abfrage


def obstacle(target: MdmDevice) -> str:
    """Warum geht das auf dieses Handy nicht? "" = es geht."""
    if target.status != "enrolled" or not appbackup.supported(target):
        return "Das geht nur auf ein verwaltetes Android-Handy der Familie."
    return "" if databackup.ready(target) else databackup.too_old()


def _kind_obstacle(kind: str, target: MdmDevice, same: bool) -> str:
    """Dasselbe für eine einzelne Art."""
    if databackup.KINDS[kind].private and not same:
        return "Nur auf ein Handy derselben Person. Beim Zielgerät unter Übersicht → Zuordnung dieselbe Person eintragen, dann klappt es."
    return "" if databackup.ready(target, kind) else databackup.too_old(kind)


async def _apps(db: AsyncSession, source: MdmDevice) -> List[MdmAppBackup]:
    """Je App der jüngste vollständige Stand."""
    out: Dict[str, MdmAppBackup] = {}
    rows = await appbackup._rows(db, source.id)
    here = await appbackup.present(db, source.tenant_id, rows)
    for row in rows:
        if row.status == "ready" and row.package not in out and not appbackup.missing(row, here):
            out[row.package] = row
    return sorted(out.values(), key=lambda r: (r.name or r.package).casefold())


def _present(device_id: int):
    return MdmMedia.device_id == device_id, MdmMedia.status == "ready", MdmMedia.deleted_at.is_(None)


async def _files(db: AsyncSession, device_id: int) -> Dict[str, int]:
    count, size = (await db.execute(select(func.count(MdmMedia.id), func.coalesce(func.sum(MdmMedia.size), 0)).where(*_present(device_id))
                                    .execution_options(**ALL))).one()
    return {"count": int(count), "size": int(size)}


async def running(db: AsyncSession, device: MdmDevice) -> Optional[MdmCommand]:
    return next(iter(await commands.open_commands(db, device.id, [KIND])), None)


async def offer(db: AsyncSession, source: MdmDevice, target: MdmDevice) -> Dict[str, Any]:
    """Für die Oberfläche: Was gibt es von ``source``, und was davon darf auf ``target``?"""
    same, apps, order = await databackup.same_person(db, source, target), await _apps(db, source), await running(db, target)
    data = [{**databackup.public(row), "possible": not reason, "reason": reason}
            for kind, row in (await databackup.newest(db, source)).items() for reason in [_kind_obstacle(kind, target, same)]]
    return {"reason": obstacle(target), "same_person": same, "manual": target.channel != "owner",
            "apps": {"count": len(apps), "size": sum(r.size or 0 for r in apps)}, "data": data, "files": await _files(db, source.id),
            "running": commands.public(order) if order is not None else None}


async def place(db: AsyncSession, source: MdmDevice, target: MdmDevice, user: str, *, apps: Iterable[int] = (), data: Iterable[int] = (),
                files: bool = False) -> str:
    """Auftrag für die Seite „Daten zurückholen“ am Handy (ohne commit). Rückgabe: Klartext, was jetzt passiert."""
    if await running(db, target) is not None:
        raise BackupError("Auf dieses Handy wird gerade schon ein Stand geholt.")
    name = alerting.device_name(source)
    await commands.enqueue(db, target, KIND, {"from": source.id, "name": name, "apps": list(apps), "data": list(data), "files": files},
                           origin="user", user=user, once=False)
    commands.event(db, target, KIND, f"Der Stand von „{name}“ steht zum Zurückholen bereit.", actor=user)
    return ("Am Handy erscheint ein Hinweis, spätestens nach etwa 15 Minuten. Sofort kommt er, wenn dort „MDM RIMPERIO“ geöffnet "
            "wird. Hinweis antippen, dann auf „Jetzt zurückholen“ gehen.")


async def order(db: AsyncSession, source: MdmDevice, target: MdmDevice, org: MdmOrg, *, apps: bool, data: Iterable[str], files: bool,
                user: str) -> List[str]:
    """Auftrag anlegen (ohne commit). Rückgabe: Klartext, was jetzt passiert."""
    if source.tenant_id != target.tenant_id:
        raise BackupError("Dieses Gerät gibt es nicht.")
    if reason := obstacle(target):
        raise BackupError(reason)
    if await running(db, target) is not None:
        raise BackupError("Auf dieses Handy wird gerade schon ein Stand geholt.")
    found, data, said, ids = await databackup.newest(db, source), list(dict.fromkeys(data)), [], []
    for kind in data:
        if kind not in found:
            raise BackupError("Davon gibt es keine Sicherung.")
        await databackup.check(db, found[kind], target)
        if databackup.KINDS[kind].phone:
            if not databackup.ready(target, kind):
                raise BackupError(f"{databackup.KINDS[kind].label}: {databackup.too_old(kind)}")
            ids.append(found[kind].id)
    chosen = [r.id for r in await _apps(db, source)] if apps else []
    files = files and (await _files(db, source.id))["count"] > 0
    if chosen or ids or files:
        said.append(await place(db, source, target, user, apps=chosen, data=ids, files=files))
    if "settings" in data:
        said.append(await databackup.put_settings(db, found["settings"], target, org, user))
    if not said:
        raise BackupError("Bitte auswählen, was zurückkommen soll.")
    return said


# =============================================================================
# Handy
# =============================================================================
async def for_android(db: AsyncSession, device: MdmDevice) -> Optional[Dict[str, Any]]:
    """Teil des Soll-Zustands. None = nichts zurückzuholen."""
    command = await running(db, device) if appbackup.supported(device) else None
    return {"uuid": command.uuid, "name": (command.payload or {}).get("name") or ""} if command is not None else None


async def _order(db: AsyncSession, device: MdmDevice) -> MdmCommand:
    command = await running(db, device)
    if command is None:
        raise BackupError("Diesen Auftrag gibt es nicht mehr.")
    return command


async def plan(db: AsyncSession, device: MdmDevice) -> Dict[str, Any]:
    """Was der offene Auftrag umfasst."""
    command = await _order(db, device)
    payload = command.payload or {}

    async def pick(model: Any, name: str) -> List[Any]:
        return list((await db.execute(select(model).where(model.id.in_(payload.get(name) or [0]), model.status == "ready").order_by(model.id)
                                      .execution_options(**ALL))).scalars())

    apps, data = await pick(MdmAppBackup, "apps"), await pick(MdmDataBackup, "data")
    here, there = await appbackup.present(db, device.tenant_id, apps), await databackup.present(db, device.tenant_id, data)
    apps, data = [r for r in apps if not appbackup.missing(r, here)], [r for r in data if databackup.complete(r, there)]
    return {"uuid": command.uuid, "name": payload.get("name") or "",
            "apps": [{"id": r.id, "package": r.package, "name": r.name or r.package, "version_code": r.version_code or "", "size": r.size or 0,
                      "files": bool(r.data), "permissions": bool(r.permissions)}
                     for r in sorted(apps, key=lambda r: (r.name or r.package).casefold())],
            "data": [databackup.public(r) for r in data],
            "files": await _files(db, payload["from"]) if payload.get("files") else {"count": 0, "size": 0}}


async def files(db: AsyncSession, device: MdmDevice, after: int) -> List[Dict[str, Any]]:
    """Die nächsten Dateien des Auftrags, nach ihrer Nummer."""
    payload = (await _order(db, device)).payload or {}
    if not payload.get("files"):
        return []
    found = (await db.execute(select(MdmMedia.id, MdmMedia.path, MdmMedia.size, MdmMedia.modified, MdmMedia.sha256)
                              .where(*_present(payload["from"]), MdmMedia.id > after).order_by(MdmMedia.id).limit(PAGE)
                              .execution_options(**ALL))).all()
    return [dict(row._mapping) for row in found]


async def report(db: AsyncSession, device: MdmDevice, data: Dict[str, Any]) -> bool:
    """Zwischenstand oder Ergebnis (ohne commit). Rückgabe: Ist der Auftrag damit erledigt?"""
    command, text = await _order(db, device), appbackup._text(data.get("text"), 500)
    watch.moving(device, text, str(data.get("state") or ""))
    command.result = {"text": text}
    if data.get("state") not in ("done", "stopped"):
        command.status = "sent"
        return False
    done = data["state"] == "done"
    commands.finish(command, "done" if done else "canceled", error="" if done else "Am Handy abgebrochen.")
    name = (command.payload or {}).get("name") or ""
    commands.event(db, device, KIND, f"Stand von „{name}“ {'zurückgeholt' if done else 'nicht weiter geholt, am Handy abgebrochen'}"
                   + (f": {text}" if text else "."), actor=device.user_name or "Gerät")
    return True
