# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.30.00
# Beschreibung: RIMPERIO - Alarme und Meldungen zu Mobilgeräten
# ==============================================================================
"""
Mobilgeräte haben keinen RMM-Agent. Ihre Alarme stehen deshalb wie die von
SNMP-Geräten ohne ``agent_id`` in ``rmm_alerts``, erkennbar an ``mdm:<Gerät>:``.

Kunden sehen die Betreiber-Alarme nicht. Damit sie trotzdem erfahren, dass
etwas mit IHREM Handy ist, geht zusätzlich eine Meldung an ihren Mandanten.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import alerts, notify, tenancy
from ..models import MdmDevice, RmmAlert

RANK = {"info": 0, "warning": 1, "critical": 2}


async def _active(db: AsyncSession, kind: str) -> Optional[RmmAlert]:
    return (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id.is_(None), RmmAlert.kind == kind, RmmAlert.active.is_(True))
        .order_by(RmmAlert.id.desc()).limit(1).execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


async def raise_alert(db: AsyncSession, kind: str, severity: str, subject: str, message: str, *, link: str,
                      tenant_id: Optional[int] = None, device_id: Optional[int] = None) -> bool:
    """Alarm setzen oder fortschreiben (ohne commit). True = neu oder schlimmer geworden."""
    kind, message, now = kind[:128], message[:512], datetime.utcnow()
    row, worse = await _active(db, kind), False
    if row is not None:
        worse = RANK.get(severity, 1) > RANK.get(row.severity or "warning", 1)
        if row.message != message or row.severity != severity:
            row.updated_at = now
        row.message, row.severity = message, severity
        if not worse:
            return False
        row.acknowledged_at = row.acknowledged_by = row.ack_note = None
        row.notified_at = now
        alerts.forget(kind)
    else:
        db.add(RmmAlert(agent_id=None, kind=kind, subject=subject[:255], severity=severity, message=message,
                        detail={"link": link, "mdm_device_id": device_id}, notified_at=now, updated_at=now))
    level = "critical" if severity == "critical" else "warning"
    await alerts.dispatch("mdm_problem", f"RIMPERIO: {subject}", message, level=level, key=kind,
                          detail={"link": link, "mdm_device_id": device_id})
    await notify.push(db, category="mdm", level=level, title=f"{subject}: {message}"[:255], body="", link=link,
                      data={"mdm_device_id": device_id} if device_id else {}, commit=False, tenant_id=tenant_id)
    return True


async def resolve(db: AsyncSession, kind: str, *, quiet: bool = False) -> None:
    row = await _active(db, kind[:128])
    if row is None:
        return
    row.active, row.resolved_at = False, datetime.utcnow()
    alerts.forget(row.kind)
    if quiet:
        if row.acknowledged_at is None:
            row.acknowledged_at, row.acknowledged_by = row.resolved_at, "system"
        return
    await alerts.dispatch("recovered", f"RIMPERIO: {row.subject}", f"Behoben: {row.message}", level="info",
                          key=f"{row.kind}:ok", detail=dict(row.detail or {}))


def device_kind(device: MdmDevice, key: str) -> str:
    return f"mdm:{device.id}:{key}"


def device_link(device: MdmDevice) -> str:
    return f"/mdm/devices/{device.id}"


def device_name(device: MdmDevice) -> str:
    return device.name or device.model or device.serial or f"Gerät {device.id}"


async def for_device(db: AsyncSession, device: MdmDevice, key: str, severity: str, message: str) -> bool:
    return await raise_alert(db, device_kind(device, key), severity, device_name(device), message,
                             link=device_link(device), tenant_id=device.tenant_id, device_id=device.id)


async def clear_device(db: AsyncSession, device: MdmDevice, *, prefix: str = "", quiet: bool = False,
                       keep: Optional[set] = None) -> None:
    """Alle Alarme eines Geräts beenden, die nicht in ``keep`` stehen."""
    start = device_kind(device, prefix)
    rows: List[RmmAlert] = list((await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id.is_(None), RmmAlert.active.is_(True), RmmAlert.kind.like(start + "%"))
        .execution_options(**tenancy.ALL_TENANTS))).scalars().all())
    for row in rows:
        if keep and row.kind in keep:
            continue
        await resolve(db, row.kind, quiet=quiet)


async def inform(db: AsyncSession, device: MdmDevice, title: str, body: str = "", *, level: str = "info",
                 data: Optional[Dict[str, Any]] = None) -> None:
    """Meldung in Glocke und App - ohne Alarm."""
    await notify.push(db, category="mdm", level=level, title=title[:255], body=body, link=device_link(device),
                      data={"mdm_device_id": device.id, **(data or {})}, commit=False, tenant_id=device.tenant_id)
