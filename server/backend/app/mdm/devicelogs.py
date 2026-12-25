# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.21.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: alle Gerätedaten und Logs von Android
# ==============================================================================
"""
Zwei Dinge, die weit mehr verraten als der übliche Bestand - darum hier beisammen, mit eigenen Schaltern:

* **Gerätedaten** (``details``): alles, was Android der Verwaltung nennt. Nur auf Geräten der Firma bzw. des Haushalts.
* **Logs** (``device_logs``, ``network_logs``): nur auf vollständig verwalteten Geräten, von Haus aus aus.

Was erlaubt ist, entscheidet immer der Server: Er nimmt auch dann nichts an, wenn ein Gerät es trotzdem schickt.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmDevice, MdmDeviceDetail, MdmLog, MdmOrg
from . import groups
from . import org as orgs

ALL = tenancy.ALL_TENANTS
LEVELS = ("debug", "info", "warning", "error")
SOURCES = ("agent", "security", "network")
MAX_LINES = 2000                    # je Lieferung
MAX_ROWS = 200_000                  # je Gerät
APP_FIELDS = ("installer", "installed_at", "updated_at", "target_sdk", "enabled", "permissions")


def _text(value: Any, size: int) -> str:
    return "" if value is None else str(value).replace("\x00", "")[:size]


def details_allowed(device: MdmDevice, settings: Dict[str, Any]) -> bool:
    return bool(settings["details"]) and device.platform == "android" and device.ownership != "personal"


def sources(device: MdmDevice, settings: Dict[str, Any]) -> List[str]:
    """Welche Logs dieses Gerät liefern soll."""
    if device.platform != "android" or device.channel != "owner" or device.ownership == "personal":
        return []
    if not settings["device_logs"]:
        return []
    return ["agent", "security", *(["network"] if settings["network_logs"] else [])]


def wanted(device: MdmDevice, settings: Dict[str, Any]) -> Dict[str, Any]:
    return {"details": details_allowed(device, settings), "logs": sources(device, settings)}


# =============================================================================
# Gerätedaten
# =============================================================================
async def details_due(db: AsyncSession, device: MdmDevice, org: MdmOrg, before: datetime) -> bool:
    if not details_allowed(device, orgs.settings(org)):
        return False
    row = await db.get(MdmDeviceDetail, device.id)
    return row is None or row.updated_at is None or row.updated_at < before


async def save_details(db: AsyncSession, device: MdmDevice, org: MdmOrg, sections: List[Any]) -> None:
    if not details_allowed(device, orgs.settings(org)):
        return
    out = []
    for section in sections[:60]:
        if not isinstance(section, dict) or not isinstance(section.get("rows"), list):
            continue
        rows = [[_text(r[0], 200), _text(r[1], 2000)] for r in section["rows"][:3000] if isinstance(r, list) and len(r) == 2]
        if rows:
            out.append({"title": _text(section.get("title"), 80), "rows": rows})
    row = await db.get(MdmDeviceDetail, device.id)
    if row is None:
        row = MdmDeviceDetail(device_id=device.id)
        db.add(row)
    row.sections, row.updated_at = out, datetime.utcnow()


def app_details(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in APP_FIELDS:
        value = values.get(key)
        if key == "permissions":
            if isinstance(value, list):
                out[key] = [_text(v, 120) for v in value[:200]]
        elif isinstance(value, (bool, int)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = _text(value, 200)
    return out


async def details(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    allowed = details_allowed(device, orgs.settings(org))
    row = await db.get(MdmDeviceDetail, device.id) if allowed else None
    return {"allowed": allowed, "sections": (row.sections or []) if row else [],
            "at": row.updated_at.isoformat() + "Z" if row and row.updated_at else None}


# =============================================================================
# Logs
# =============================================================================
def _moment(value: Any, now: datetime) -> datetime:
    """Zeit in Millisekunden. Eine falsch gestellte Uhr darf Zeilen nicht in die Zukunft legen."""
    try:
        at = datetime.fromtimestamp(int(value) / 1000, timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError, OSError):
        return now
    return min(at, now)


async def store(db: AsyncSession, device: MdmDevice, org: MdmOrg, lines: Any) -> int:
    allowed, now, rows = sources(device, orgs.settings(org)), datetime.utcnow(), {}
    for line in (lines if isinstance(lines, list) else [])[:MAX_LINES]:
        if not isinstance(line, dict) or line.get("source") not in allowed or not line.get("key"):
            continue
        key = _text(line["key"], 64)
        rows[key] = {"device_id": device.id, "key": key, "at": _moment(line.get("at"), now), "source": line["source"],
                     "level": line["level"] if line.get("level") in LEVELS else "info", "message": _text(line.get("message"), 4000)}
    stored = 0
    if rows:
        done = await db.execute(insert(MdmLog).values(list(rows.values())).on_conflict_do_nothing(constraint="uq_mdm_log")
                                .returning(MdmLog.id))
        stored = len(done.all())
    await db.commit()
    return stored


async def search(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg], *, q: str, level: str, source: str, before: int,
                 limit: int) -> Dict[str, Any]:
    query = select(MdmLog).where(MdmLog.device_id == device.id)
    if q:
        query = query.where(MdmLog.message.icontains(q, autoescape=True))
    if level:
        query = query.where(MdmLog.level.in_(LEVELS[LEVELS.index(level):]))       # ab dieser Stufe
    if source:
        query = query.where(MdmLog.source == source)
    # ``before`` ist die letzte Zeile der vorigen Seite. Sortiert wird nach Zeit: Android liefert gebündelt nach.
    last = await db.get(MdmLog, before) if before else None
    if last is not None and last.device_id == device.id:
        query = query.where((MdmLog.at < last.at) | ((MdmLog.at == last.at) & (MdmLog.id < last.id)))
    rows = (await db.execute(query.order_by(MdmLog.at.desc(), MdmLog.id.desc()).limit(limit + 1))).scalars().all()
    return {"sources": sources(device, orgs.settings(org)), "more": len(rows) > limit,
            "lines": [{"id": r.id, "at": r.at.isoformat() + "Z", "level": r.level, "source": r.source, "message": r.message}
                      for r in rows[:limit]]}


async def cleanup(db: AsyncSession) -> None:
    now = datetime.utcnow()
    for org in (await db.execute(select(MdmOrg).execution_options(**ALL))).scalars().all():
        settings = orgs.settings(org)
        mine = select(MdmDevice.id).where(groups.of_tenant(MdmDevice, org.tenant_id))
        await db.execute(delete(MdmLog).where(MdmLog.device_id.in_(mine), MdmLog.at < now - timedelta(days=settings["logs_days"]))
                         .execution_options(synchronize_session=False, **ALL))
        if not settings["details"]:                 # abgeschaltet heißt: auch das Gesammelte verschwindet
            await db.execute(delete(MdmDeviceDetail).where(MdmDeviceDetail.device_id.in_(mine))
                             .execution_options(synchronize_session=False, **ALL))
    crowded = (await db.execute(select(MdmLog.device_id).group_by(MdmLog.device_id).having(func.count() > MAX_ROWS)
                                .execution_options(**ALL))).scalars().all()
    for device_id in crowded:
        oldest = (await db.execute(select(MdmLog.at).where(MdmLog.device_id == device_id).order_by(MdmLog.at.desc())
                                   .offset(MAX_ROWS).limit(1).execution_options(**ALL))).scalar()
        await db.execute(delete(MdmLog).where(MdmLog.device_id == device_id, MdmLog.at <= oldest)
                         .execution_options(synchronize_session=False, **ALL))
