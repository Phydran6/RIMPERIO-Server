# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.30.00.30.00
# Beschreibung: RIMPERIO - Kontakte, Kalender, Anrufliste, SMS, Hintergrundbild und Einstellungen der Familiengeräte sichern
# ==============================================================================
"""
Was ein Handy neben Apps (``appbackup``) und Dateien (``mediabackup``) noch enthält.

Bevor etwas davon hier landet, müssen drei zustimmen: Die Verwaltung schaltet die Art ein (``backup_data``), die Person
erlaubt sie am Handy, und Android fragt sie dafür noch einmal selbst. Was davon fehlt, meldet das Handy (``saves``).

Der Inhalt liegt verschlüsselt auf der Platte und kommt nur auf ein Handy zurück. Oberfläche und Protokoll kennen bloß
die Anzahl. Kontakte, Termine, Anrufe und SMS gehen nur auf ein Handy derselben Person.

Ablauf: Das Handy meldet seinen Stand an (``declare``). Hat sich nichts geändert, war es das; sonst lädt es ihn hoch.
Alte Stände werden dünner, je älter sie sind: eine Woche täglich, einen Monat wöchentlich, ein Jahr monatlich.
Die Einstellungen stellt der Server selbst zusammen (``settings``) - er kennt sie schon aus ``controls``.

SMS lässt Android nur eintragen, wenn die Person am Handy zustimmt - darum gehen sie über die Seite „Daten zurückholen“ (``transfer``) statt über einen Befehl.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, BinaryIO, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import retention, tenancy
from ..models import FamilyDevice, MdmDataBackup, MdmDevice, MdmDeviceControl, MdmOrg
from . import appbackup, catalog, commands, controls, offsite, store
from . import org as orgs
from .appbackup import BackupError

ALL = tenancy.ALL_TENANTS
logger = logging.getLogger("rimperio.mdm.databackup")
AGENT = "1.10.0"                                # ab dieser Verwaltungs-App (je Art: ``Kind.agent``)
MAX_SIZE = 2 * 1024 ** 3
FORMAT = "rimperio-einstellungen"
ITERATIONS = 1000                               # Der Schlüssel ist zufällig; mehr Runden schützen nur ausgedachte Kennwörter.
FETCHED = "Von einem Backup-Ort zurückgeholt"
FETCHED_STAYS = timedelta(days=30)              # so lange dünnt sie niemand aus, auch wenn sie alt sind


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    one: str
    many: str
    file: str                                   # Name in der Datei an den Backup-Orten (export)
    about: str                                  # was dazugehört, für die Oberflächen
    phone: bool = True                          # liest das Handy - sonst stellt der Server es zusammen
    private: bool = True                        # nur auf ein Handy derselben Person
    agent: str = AGENT                          # ab dieser Verwaltungs-App
    attended: bool = False                      # zurück nur, wenn die Person am Handy mitmacht


KINDS: Dict[str, Kind] = {k.key: k for k in (
    Kind("contacts", "Kontakte", "ein Kontakt", "{} Kontakte", "kontakte.json.gz", "Namen, Nummern, Adressen, Geburtstage, Notizen und Bilder"),
    Kind("calendar", "Kalender", "ein Termin", "{} Termine", "kalender.json.gz", "Termine und Erinnerungen"),
    Kind("calls", "Anrufliste", "ein Anruf", "{} Anrufe", "anrufliste.json.gz", "Wer wann angerufen hat, keine Gespräche"),
    Kind("sms", "SMS", "eine SMS", "{} SMS", "sms.json.gz", "Textnachrichten aus Eingang und Gesendet, ohne Bilder", agent="1.14.0",
         attended=True),
    Kind("wallpaper", "Hintergrundbild", "ein Bild", "{} Bilder", "hintergrundbild.zip", "Start- und Sperrbildschirm"),
    Kind("settings", "Einstellungen", "eine Einstellung", "{} Einstellungen", "einstellungen.json",
         "Helligkeit, Töne, Internet und alles andere, was sich aus der Ferne einstellen lässt", phone=False, private=False),
)}
# Pausiert: nicht einschalten, nicht sichern, nicht zurückholen. Vorhandene Stände bleiben. Mit den Rechten für SMS sperrt Google Play Protect
# die Installation von MDM RIMPERIO aus dem Browser, darum hat die App sie ab 1.15.0 nicht mehr.
PAUSED: Dict[str, str] = {
    "sms": "RIMPERIO sichert und überträgt gerade keine SMS, weil Google sonst die Installation von „MDM RIMPERIO“ sperren kann. Schon Gesichertes bleibt."}
# So meldet es das Handy: Was fehlt noch, damit es diese Art sichern kann?
STATES = {"grant": "Am Handy noch nicht erlaubt. Dort in MDM RIMPERIO unter „Sicherung“ auf „Ansehen und entscheiden“ tippen.",
          "off": "Am Handy ausgeschaltet."}
PART = "part"                                   # nur bei Dateien: Bilder und Videos ja, alles andere nein


def choices() -> List[Dict[str, Any]]:
    """Was sich einschalten lässt, für die Oberflächen."""
    return [{"key": k.key, "label": k.label, "text": k.about} for k in KINDS.values() if k.key not in PAUSED]


def amount(kind: str, count: int) -> str:
    spec = KINDS[kind]
    return spec.one if count == 1 else spec.many.format(count)


def clean_kinds(value: Any) -> List[str]:
    """Einstellung ``backup_data``. Wirft BackupError mit Klartext."""
    if not isinstance(value, list) or any(v not in KINDS for v in value):
        raise BackupError("Was gesichert werden soll: ungültige Angabe")
    return [k for k in KINDS if k in value]


# =============================================================================
# Wer, was?
# =============================================================================
def ready(device: MdmDevice, kind: str = "") -> bool:
    """Ist die Verwaltungs-App neu genug und die Art nicht pausiert? Ohne ``kind``: für irgendetwas davon."""
    if kind in PAUSED:
        return False
    least = KINDS[kind].agent if kind else AGENT
    return appbackup.supported(device) and catalog.version_tuple(device.agent_version or "") >= catalog.version_tuple(least)


def too_old(kind: str = "") -> str:
    """Der Grund, wenn ``ready`` nein sagt."""
    if kind in PAUSED:
        return PAUSED[kind]
    return f"Braucht „MDM RIMPERIO“ ab {KINDS[kind].agent if kind else AGENT}. Das Handy aktualisiert sich von selbst."


def wanted(device: MdmDevice, org: Optional[MdmOrg]) -> List[str]:
    """Diese Arten sollen von diesem Gerät gesichert werden."""
    return [k for k in orgs.settings(org)["backup_data"] if k not in PAUSED] if appbackup.active(device, org) else []


def for_phone(device: MdmDevice, org: Optional[MdmOrg]) -> List[str]:
    """Teil des Soll-Zustands: was das Handy selbst lesen soll."""
    return [k for k in wanted(device, org) if KINDS[k].phone and ready(device, k)]


async def same_person(db: AsyncSession, one: MdmDevice, other: MdmDevice) -> bool:
    if one.id == other.id:
        return True
    kids = dict((await db.execute(select(FamilyDevice.mdm_device_id, FamilyDevice.child_id).where(
        FamilyDevice.mdm_device_id.in_([one.id, other.id])).execution_options(**ALL))).all())
    if kids:
        return len(kids) == 2 and kids[one.id] == kids[other.id]
    mails = [(d.user_email or "").strip().lower() for d in (one, other)]
    if all(mails):
        return mails[0] == mails[1]
    names = [(d.user_name or "").strip().casefold() for d in (one, other)]
    return bool(names[0]) and names[0] == names[1]


# =============================================================================
# Ablage
# =============================================================================
async def key(db: AsyncSession, org: MdmOrg) -> str:
    """Schlüssel der Ablage, je Mandant einer. Liegt bei den Geheimnissen (OpenBao oder verschlüsselt in der Datenbank)."""
    name = f"org/{org.id}/data"
    raw = await store.get(db, name)
    if not raw:
        raw = secrets.token_hex(32)
        await store.put(db, name, raw, org.tenant_id)
        await db.commit()
    return raw


def seal(secret: str) -> Callable[[BinaryIO], Any]:
    """Für ``appbackup.receive``: schreibt verschlüsselt."""
    from .. import backupjobs
    return lambda handle: backupjobs.Encryptor(handle, secret, {"content": "rimperio-mobile"}, ITERATIONS)


def read(found: offsite.Source, secret: str) -> Iterator[bytes]:
    """Entschlüsselt, Stück für Stück. Wirft BackupError, wenn Schlüssel oder Datei nicht stimmen."""
    from .. import backupjobs
    try:
        with found.open() as source:
            yield from backupjobs.decrypt_blocks(source, secret)
    except (backupjobs.BackupError, OSError) as exc:
        logger.error("Sicherung %s nicht lesbar: %s", found.path.name[:12], exc)
        raise BackupError("Die Sicherung lässt sich nicht entschlüsseln.") from exc


async def rows(db: AsyncSession, device_id: int, kind: str = "") -> List[MdmDataBackup]:
    """Neueste zuerst. Von einem Backup-Ort Geholtes steht dort, wo es seinem Alter nach hingehört."""
    crit = [MdmDataBackup.device_id == device_id] + ([MdmDataBackup.kind == kind] if kind else [])
    return list((await db.execute(select(MdmDataBackup).where(*crit)
                                  .order_by(MdmDataBackup.created_at.desc(), MdmDataBackup.id.desc())
                                  .execution_options(**ALL))).scalars())


async def used(db: AsyncSession, device_id: int) -> int:
    return int((await db.execute(select(func.coalesce(func.sum(MdmDataBackup.size), 0)).where(MdmDataBackup.device_id == device_id)
                                 .execution_options(**ALL))).scalar() or 0)


async def present(db: AsyncSession, tenant_id: Optional[int], found: Iterable[MdmDataBackup]) -> Set[str]:
    return await offsite.present(db, tenant_id, {r.file for r in found})


def complete(row: MdmDataBackup, here: Set[str]) -> bool:
    """``here`` kommt aus ``present``."""
    return row.status == "ready" and row.file in here


async def newest(db: AsyncSession, device: MdmDevice) -> Dict[str, MdmDataBackup]:
    """Je Art der jüngste Stand, der vollständig ist."""
    out: Dict[str, MdmDataBackup] = {}
    found = await rows(db, device.id)
    here = await present(db, device.tenant_id, found)
    for row in found:
        if row.kind in KINDS and row.kind not in out and complete(row, here):
            out[row.kind] = row
    return {k: out[k] for k in KINDS if k in out}


# =============================================================================
# Sichern
# =============================================================================
async def declare(db: AsyncSession, device: MdmDevice, org: MdmOrg, data: Dict[str, Any]) -> Dict[str, Any]:
    """Stand anmelden: {id, missing: muss er hochgeladen werden?} (ohne commit)."""
    kind = KINDS.get(str(data.get("kind") or ""))
    if kind is None or kind.key not in for_phone(device, org):
        raise BackupError("Das wird auf diesem Gerät nicht gesichert.")
    part = appbackup._part(data, name=False)
    if part["size"] > MAX_SIZE:
        raise BackupError("Der Stand ist zu groß.")
    return await _declare(db, device, kind.key, part["sha256"], part["size"], max(0, part["count"]), appbackup._text(data.get("note"), 500))


async def _declare(db: AsyncSession, device: MdmDevice, kind: str, sha256: str, size: int, count: int, note: str) -> Dict[str, Any]:
    found, now = await rows(db, device.id, kind), datetime.utcnow()
    last = next((r for r in found if r.status == "ready"), None)
    if last is not None and last.sha256 == sha256 and complete(last, await present(db, device.tenant_id, [last])):
        last.seen_at, last.note = now, note
        return {"id": last.id, "missing": False}
    if reason := appbackup.full(size):
        raise BackupError(reason)
    for old in found:                           # ein abgebrochener Versuch
        if old.status == "uploading":
            await db.delete(old)
    row = MdmDataBackup(device_id=device.id, kind=kind, status="uploading", sha256=sha256, size=size, count=count, note=note,
                        file=secrets.token_hex(32), created_at=now)
    db.add(row)
    await db.flush()
    return {"id": row.id, "missing": True}


async def waiting(db: AsyncSession, device: MdmDevice, backup_id: int) -> MdmDataBackup:
    row = next((r for r in await rows(db, device.id) if r.id == backup_id and r.status == "uploading"), None)
    if row is None:
        raise BackupError("Diese Sicherung ist nicht angemeldet.")
    return row


async def uploaded(db: AsyncSession, device: MdmDevice, backup_id: int, at: Optional[datetime] = None) -> None:
    """Der Stand liegt vollständig hier. Ältere werden ausgedünnt (ohne commit). ``at``: So alt ist er schon."""
    row, now = await waiting(db, device, backup_id), datetime.utcnow()
    if not await present(db, device.tenant_id, [row]):
        raise BackupError("Die Datei fehlt noch.")
    row.status, row.created_at, row.seen_at = "ready", min(at or now, now), now
    await db.flush()
    done = [r for r in await rows(db, device.id, row.kind) if r.status == "ready"
            and not (r.note == FETCHED and r.seen_at > now - FETCHED_STAYS)]
    plan = retention.plan([{"id": r.id, "at": r.created_at, "size": r.size} for r in done], retention.SMART_DEFAULT)
    gone = {entry["id"] for entry in plan["delete"]}
    await remove(db, device.tenant_id, [r for r in done if r.id in gone])


async def keep(db: AsyncSession, device: MdmDevice, org: MdmOrg, kind: str, blocks: AsyncIterator[bytes], *, sha256: str, size: int,
               count: int, note: str = "", at: Optional[datetime] = None) -> None:
    """Einen Stand ablegen, den der Server schon hat (mit commit)."""
    secret = await key(db, org)
    out = await _declare(db, device, kind, sha256, size, count, note)
    await db.commit()
    if out["missing"]:
        name = (await waiting(db, device, out["id"])).file
        await db.commit()                       # nicht mit offener Transaktion schreiben
        await appbackup.receive(device.tenant_id, sha256, size, blocks, name=name, seal=seal(secret))
        await uploaded(db, device, out["id"], at)
        await db.commit()


async def _once(raw: bytes) -> AsyncIterator[bytes]:
    yield raw


async def settings(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> None:
    """Einstellungen des Handys festhalten, wie sie gerade gelten (mit commit)."""
    if "settings" not in wanted(device, org) or not ready(device):
        return
    values = controls.snapshot(((await db.get(MdmDeviceControl, device.id)) or MdmDeviceControl()).seen or {})
    if values:
        raw = json.dumps({"format": FORMAT, "version": 1, "values": values}, ensure_ascii=False, sort_keys=True, indent=1).encode("utf-8")
        await keep(db, device, org, "settings", _once(raw), sha256=hashlib.sha256(raw).hexdigest(), size=len(raw), count=len(values))


# =============================================================================
# Aufräumen
# =============================================================================
async def remove(db: AsyncSession, tenant_id: Optional[int], found: Iterable[MdmDataBackup]) -> None:
    """Stände löschen, samt Dateien (ohne commit)."""
    files = set()
    for row in found:
        files.add(row.file)
        await db.delete(row)
    if files:
        await appbackup.release(db, tenant_id, files)


async def cleanup(db: AsyncSession) -> None:
    """Täglich: abgebrochene Übertragungen. Ihre Dateien nimmt ``appbackup.cleanup`` mit."""
    for row in (await db.execute(select(MdmDataBackup).where(
            MdmDataBackup.status == "uploading", MdmDataBackup.created_at < datetime.utcnow() - appbackup.STALE)
            .execution_options(**ALL))).scalars():
        await db.delete(row)
    await db.flush()


# =============================================================================
# Zurückholen
# =============================================================================
async def _source(db: AsyncSession, row: MdmDataBackup, target: MdmDevice) -> MdmDevice:
    source = (await db.execute(select(MdmDevice).where(MdmDevice.id == row.device_id).execution_options(**ALL))).scalar_one()
    if source.tenant_id != target.tenant_id:
        raise BackupError("Dieses Gerät gibt es nicht.")
    return source


async def check(db: AsyncSession, row: MdmDataBackup, target: MdmDevice) -> None:
    """Darf dieser Stand auf dieses Handy? Wirft BackupError mit Klartext."""
    source, kind = await _source(db, row, target), KINDS[row.kind]
    if not complete(row, await present(db, source.tenant_id, [row])):
        raise BackupError("Diese Sicherung ist unvollständig - die Datei fehlt.")
    if target.status != "enrolled" or not appbackup.supported(target):
        raise BackupError("Das geht nur auf einem verwalteten Android-Handy der Familie.")
    if kind.private and not await same_person(db, source, target):
        raise BackupError(f"{kind.label}: Das geht nur auf ein Handy derselben Person. Beim Zielgerät unter Übersicht → Zuordnung "
                          "dieselbe Person eintragen, dann klappt es.")


async def order(db: AsyncSession, row: MdmDataBackup, target: MdmDevice, org: MdmOrg, user: str) -> str:
    """Stand auf ein Handy holen (ohne commit). Rückgabe: Klartext, was jetzt passiert."""
    await check(db, row, target)
    if row.kind == "settings":
        return await put_settings(db, row, target, org, user)
    if not ready(target, row.kind):
        raise BackupError(f"{KINDS[row.kind].label}: {too_old(row.kind)}")
    kind, state = KINDS[row.kind], ((target.state or {}).get("saves") or {}).get(row.kind)
    if kind.attended:                           # Die Person entscheidet auf der Seite am Handy, eine Erlaubnis im Voraus braucht es nicht.
        from . import transfer
        return await transfer.place(db, await _source(db, row, target), target, user, data=[row.id])
    if row.kind not in for_phone(target, org):
        raise BackupError(f"{kind.label}: Bitte zuerst unter Einrichtung → Sicherungen einschalten. Sonst darf das Handy nicht daran.")
    if state in STATES:
        raise BackupError(f"{kind.label}: {STATES[state]}")
    for command in await commands.open_commands(db, target.id, ["data_restore"]):
        if (command.payload or {}).get("backup_id") == row.id:
            raise BackupError("Das läuft schon.")
    await commands.enqueue(db, target, "data_restore", {"backup_id": row.id, "kind": row.kind, "name": kind.label},
                           origin="user", user=user, once=False)
    commands.event(db, target, "data_restore", f"{kind.label}: Der Stand vom {_day(row.created_at)} wird zurückgeholt.", actor=user)
    return "Das Handy holt den Stand jetzt. Dazu kommt nur, was fehlt; das Ergebnis steht im Verlauf."


def _day(at: datetime) -> str:
    return retention._local(at, "Europe/Berlin").strftime("%d.%m.%Y")


async def put_settings(db: AsyncSession, row: MdmDataBackup, target: MdmDevice, org: MdmOrg, user: str) -> str:
    """Einstellungen eines Standes vorgeben. Was schon so ist, bleibt außen vor."""
    source = await _source(db, row, target)
    with offsite.hold():
        path, secret = await content(db, row, target, org)
        saved = json.loads(await asyncio.to_thread(lambda: b"".join(read(path, secret)))).get("values") or {}
    values = {k: v for k, v in saved.items() if isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)}
    if target.id != source.id:
        values.pop("device_name", None)
    reason = controls.supported(target)
    if reason:
        raise BackupError(reason)
    count, later, left = await controls.put_back(db, target, values, user)
    said = ["Eine Einstellung wird zurückgestellt." if count == 1 else f"{count} Einstellungen werden zurückgestellt." if count else
            "Einstellungen: Es gibt nichts zurückzustellen." if later or left else "Das Handy ist schon so eingestellt."]
    if later:
        said.append(f"Für {'eine' if len(later) == 1 else len(later)} weitere fehlt am Handy noch eine Freigabe (beim Gerät unter Einstellungen). "
                    "Danach noch einmal zurückholen.")
    if left:
        said.append(f"Hier nicht möglich: {', '.join(left[:8])}{' …' if len(left) > 8 else ''}.")
    return " ".join(said)


async def allowed(db: AsyncSession, device: MdmDevice, org: MdmOrg, backup_id: int) -> MdmDataBackup:
    """Was ein Handy abholen darf: Eigenes (wenn die Person das selbst darf) oder einen offenen Auftrag."""
    row = (await db.execute(select(MdmDataBackup).where(MdmDataBackup.id == backup_id, MdmDataBackup.status == "ready")
                            .execution_options(**ALL))).scalar_one_or_none()
    if row is not None:
        if row.device_id == device.id and await self_service(db, device, org):
            return row
        for command in await commands.open_commands(db, device.id, ["data_restore", "device_restore"]):
            payload = command.payload or {}
            if row.id == payload.get("backup_id") or row.id in (payload.get("data") or []):
                return row
    raise BackupError("Diese Sicherung gibt es nicht.")


async def content(db: AsyncSession, row: MdmDataBackup, device: MdmDevice, org: MdmOrg) -> Tuple[offsite.Source, str]:
    """(Datei, Schlüssel) zum Ausliefern."""
    path, secret = await offsite.source(db, (await _source(db, row, device)).tenant_id, row.file), await key(db, org)
    if path is None:
        raise BackupError("Die Datei fehlt.")
    return path, secret


async def self_service(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> bool:
    return bool((await appbackup.for_android(db, device, org) or {}).get("self"))


# =============================================================================
# Darstellung
# =============================================================================
def public(row: MdmDataBackup) -> Dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "label": KINDS[row.kind].label, "count": row.count or 0, "text": amount(row.kind, row.count or 0),
            "size": row.size or 0, "note": row.note or "", "created_at": row.created_at.isoformat() + "Z",
            "seen_at": (row.seen_at or row.created_at).isoformat() + "Z"}


async def listing(db: AsyncSession, device: MdmDevice, *, phone: bool = False) -> List[Dict[str, Any]]:
    found = await rows(db, device.id)
    here = await present(db, device.tenant_id, found)
    return [public(r) for r in found if r.kind in KINDS and complete(r, here) and (KINDS[r.kind].phone or not phone)]


def note_states(device: MdmDevice, data: Any) -> None:
    """Meldung des Handys: je Art ok, grant (Erlaubnis fehlt), off (von der Person ausgeschaltet) oder ``PART`` - ohne commit."""
    if not isinstance(data, dict):
        return
    saves = {k: v for k, v in data.items() if (k in KINDS or k == "media") and v in ("ok", *STATES) or k == "media" and v == PART}
    if saves != (device.state or {}).get("saves"):
        device.state = {**(device.state or {}), "saves": saves}


def clean_report(data: Any) -> Dict[str, Dict[str, Any]]:
    """Je Art das Ergebnis des letzten Laufs: {count, error}."""
    out: Dict[str, Dict[str, Any]] = {}
    for kind, entry in (data.items() if isinstance(data, dict) else ()):
        if kind in KINDS and isinstance(entry, dict):
            count = entry.get("count")
            out[kind] = {"count": count if type(count) is int and count >= 0 else None, "error": appbackup._text(entry.get("error"), 300)}
    return out


async def brief(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> List[Dict[str, Any]]:
    """Kurz für die Übersicht: jede Art, die an ist oder von der etwas da ist."""
    return [{"key": k["key"], "label": k["label"], "state": k["state"], "error": k["error"],
             "text": k["versions"][0]["text"] if k["versions"] else "", "at": k["versions"][0]["seen_at"] if k["versions"] else None}
            for k in (await overview(db, device, org))["kinds"] if k["versions"] or k["state"] != "disabled"]


async def overview(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    """Je Art: eingeschaltet, erlaubt, letzter Stand, alle Stände."""
    on, state = wanted(device, org), device.state or {}
    saves, last = state.get("saves") or {}, (state.get("app_backup") or {}).get("data") or {}
    found, kinds = await listing(db, device), []
    for kind in KINDS.values():
        versions, have = [r for r in found if r["kind"] == kind.key], saves.get(kind.key) if kind.phone else "ok"
        told = last.get(kind.key) or {}
        if kind.key not in on:
            status, text = "disabled", PAUSED.get(kind.key, "") if versions else ""
        elif not ready(device, kind.key):
            status, text = "waiting", too_old(kind.key)
        elif have in STATES:
            status, text = have, STATES[have]
        elif told.get("error") and told["count"] != 0:
            status, text = "error", told["error"]
        elif versions:
            status, text = "ok", ""
        elif told.get("count") == 0:            # mit Grund: Das Gerät kann es nicht, etwa ein Tablet ohne SMS
            status, text = "empty", told["error"] or "Auf dem Handy gibt es davon nichts."
        else:
            status, text = "waiting", "Kommt mit der nächsten Sicherung."
        kinds.append({"key": kind.key, "label": kind.label, "private": kind.private, "attended": kind.attended, "state": status, "error": text, "versions": versions})
    return {"active": appbackup.active(device, org), "on": bool(on), "ready": ready(device), "used": await used(db, device.id), "kinds": kinds}
