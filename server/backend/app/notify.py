# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Eingang fuer Oberflaeche und App (Freigaben, Fehlschlaege)
# ==============================================================================
"""
Der Eingang: was jemand sehen oder entscheiden muss.

Jede Meldung landet in `notifications` - dort holt die App sie ab
(`/api/app/notifications?since_id=…`), die Oberflaeche zeigt sie an der Glocke.
Zusaetzlich geht sie ueber das allgemeine Meldesystem (alerts.py: Mail,
Telegram, Webhook/n8n), sofern die Ereignisart dort eingeschaltet ist.

Eine Meldung mit `action` (etwa "approve") wartet auf eine Entscheidung. Sie
wird `resolved`, sobald die Entscheidung gefallen ist - egal ob in der App, in
der Oberflaeche oder automatisch.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import alerts, tenancy
from .events import bus
from .models import Notification

logger = logging.getLogger("rimperio.notify")

NOTIFICATION_EVENT = "notification"


def public(n: Notification) -> dict:
    return {
        "id": n.id, "created_at": _iso(n.created_at), "category": n.category, "level": n.level,
        "title": n.title, "body": n.body, "link": n.link, "action": n.action,
        "data": n.data or {}, "read": n.read_at is not None,
        "resolved": n.resolved_at is not None,
        "target": target_of(n.category, n.action, n.link, n.data),
    }


_LINK_TARGETS = (
    (re.compile(r"^/devices/nas/(\d+)"), "nas"),
    (re.compile(r"^/devices/fritzbox/(\d+)"), "fritzbox"),
    (re.compile(r"^/rmm/snmp/(\d+)"), "snmp"),
    (re.compile(r"^/mdm/devices/(\d+)"), "mdm"),
    (re.compile(r"^/family/(\d+)"), "family"),
    (re.compile(r"^/rmm/agents/([A-Za-z0-9_-]+)"), "agent"),
)


def target_of(category: str, action: str, link: str, data: Optional[dict]) -> Optional[dict]:
    """Worum geht es? Ein System (Rechner, NAS, FRITZ!Box, SNMP-Gerät) oder ein
    Vorgang (Patch-Lauf, DB-Update, Sicherung, Server-Update) - damit App und
    Oberfläche beim Antippen direkt dorthin führen, nicht nur zur Liste.
    ``kind`` ist eines von agent, nas, fritzbox, snmp, mdm, family, patch_run, db_update,
    backup, server, proxmox, logs; dazu ``id`` und, wo bekannt, ``name`` und
    ``agent_uid`` (der Rechner hinter einem Vorgang)."""
    d = data or {}
    link = link or ""
    uid, host = d.get("agent_uid"), d.get("hostname") or d.get("host")
    if d.get("nas_id"):
        return {"kind": "nas", "id": d["nas_id"], "name": d.get("nas_name")}
    if d.get("fritz_id"):
        return {"kind": "fritzbox", "id": d["fritz_id"]}
    if category == "snmp" and d.get("device_id"):
        return {"kind": "snmp", "id": d["device_id"], "name": host}
    if d.get("migration_id"):
        return {"kind": "db_update", "id": d["migration_id"], "agent_uid": uid}
    if category == "backup" or link.startswith("/backups"):
        return {"kind": "backup", "id": d.get("job_id"), "run_id": d.get("run_id")}
    if action == "rimperio_update" or link.startswith("/updates"):
        return {"kind": "server", "id": d.get("version")}
    if d.get("pve_run") or d.get("pve_job"):
        return {"kind": "proxmox", "id": d.get("pve_run") or d.get("pve_job"), "name": d.get("node")}
    if category == "patch" and d.get("run_id"):
        return {"kind": "patch_run", "id": d["run_id"], "agent_uid": uid, "name": host}
    if uid:
        return {"kind": "agent", "id": uid, "agent_uid": uid, "name": host}
    for rx, kind in _LINK_TARGETS:
        m = rx.match(link)
        if m:
            ident: object = m.group(1)
            if kind != "agent":
                ident = int(m.group(1))
            return {"kind": kind, "id": ident, **({"agent_uid": ident} if kind == "agent" else {})}
    if host:
        return {"kind": "logs", "id": host, "name": host}
    return None


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


async def tenant_for(db: AsyncSession, data: Optional[dict]) -> Optional[int]:
    """Zu welchem Mandanten gehoert eine Meldung? Aus dem, worum es geht.

    Meldungen entstehen meist in Hintergrundaufgaben ohne Mandanten-Kontext
    (Patch-Lauf, SNMP-Abfrage). Damit sie trotzdem beim richtigen Kunden
    landen, wird der Mandant aus Geraet, Lauf oder DB-Update abgeleitet.
    """
    from .models import Agent, DbMigration, PatchRun, SnmpDevice
    data = data or {}
    opts = tenancy.ALL_TENANTS
    try:
        if data.get("agent_uid"):
            return (await db.execute(select(Agent.tenant_id).where(Agent.agent_uid == data["agent_uid"])
                                     .execution_options(**opts))).scalar_one_or_none()
        if data.get("run_id"):
            return (await db.execute(select(Agent.tenant_id).join(PatchRun, PatchRun.agent_id == Agent.id)
                                     .where(PatchRun.id == int(data["run_id"]))
                                     .execution_options(**opts))).scalar_one_or_none()
        if data.get("migration_id"):
            return (await db.execute(select(Agent.tenant_id).join(DbMigration, DbMigration.agent_id == Agent.id)
                                     .where(DbMigration.id == int(data["migration_id"]))
                                     .execution_options(**opts))).scalar_one_or_none()
        if data.get("device_id"):
            return (await db.execute(select(SnmpDevice.tenant_id).where(SnmpDevice.id == int(data["device_id"]))
                                     .execution_options(**opts))).scalar_one_or_none()
    except Exception as exc:                                        # defensiv
        logger.debug("Mandant der Meldung nicht ermittelt: %s", exc)
    return None


async def _mail_tenant(db: AsyncSession, tenant_id: Optional[int], subject: str, text: str) -> None:
    """Meldung zusaetzlich an die Adressen des Mandanten (Benutzer → Mandanten)."""
    if not tenant_id:
        return
    from .models import Tenant
    try:
        tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id)
                                   .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
        recipients = tenancy.alert_recipients(tenant)
        if not recipients:
            return
        mail_config = alerts._current_mail()
        if not mail_config or mail_config.get("mode") == "off":
            return
        from . import mail
        await mail.send(mail_config, recipients, f"[{tenant.name}] {subject}", text)
    except Exception as exc:                                        # defensiv
        logger.warning("Meldung an den Mandanten nicht verschickt: %s", exc)


async def push(db: AsyncSession, *, category: str, title: str, body: str = "",
               level: str = "info", link: str = "", action: str = "",
               data: Optional[dict] = None, event: str = "", key: Optional[str] = None,
               commit: bool = True, tenant_id: Optional[int] = None) -> Notification:
    """Legt eine Meldung an und schickt sie - wenn gewuenscht - nach aussen."""
    if tenant_id is None:
        tenant_id = tenancy.current() or None
    if tenant_id is None:
        tenant_id = await tenant_for(db, data)
    n = Notification(category=category, title=title[:255], body=body, level=level,
                     link=link, action=action, data=data or {}, tenant_id=tenant_id)
    db.add(n)
    if commit:
        await db.commit()
        await db.refresh(n)
    else:
        await db.flush()
    try:
        # Das geht an alle Angemeldeten - was ein Kind möchte, nur an seine Eltern (visible).
        bus.publish(NOTIFICATION_EVENT, {"id": n.id, "level": level,
                                         "title": "Neuer Wunsch" if category == "family" else n.title,
                                         "category": category}, sticky=False)
    except Exception:                                               # defensiv
        pass
    if event:
        text = body if not link else f"{body}\n\nIn RIMPERIO: {link}"
        await _mail_tenant(db, tenant_id, title, text)
        await alerts.dispatch(event, f"RIMPERIO: {title}", text,
                              level="critical" if level == "critical" else
                              ("warning" if level == "warning" else "info"),
                              key=key, detail={"category": category, "action": action,
                                               "notification_id": n.id, **(data or {})})
    return n


async def visible(db: AsyncSession, user: Any):
    """Bedingung für Abfragen: Meldungen aus „Familie“ sehen nur Admins und die Eltern des Kindes."""
    if user.role == "admin":
        return true()
    from .models import FamilyChild
    mine = [f"/family/{c.id}" for c in (await db.execute(select(FamilyChild))).scalars() if user.id in (c.guardians or [])]
    return or_(Notification.category != "family", Notification.link.in_(mine))


async def resolve(db: AsyncSession, *, action: str, match: dict, commit: bool = True) -> int:
    """Schliesst offene Meldungen mit dieser Aktion, deren data alle Werte aus `match` traegt."""
    rows = (await db.execute(select(Notification).where(
        Notification.action == action, Notification.resolved_at.is_(None)))).scalars().all()
    done = 0
    for n in rows:
        data = n.data or {}
        if all(data.get(k) == v for k, v in match.items()):
            n.resolved_at = datetime.utcnow()
            done += 1
    if commit and done:
        await db.commit()
    return done


async def mark_read(db: AsyncSession, ids: Optional[list] = None) -> int:
    q = update(Notification).where(Notification.read_at.is_(None))
    if ids:
        q = q.where(Notification.id.in_(ids))
    result = await db.execute(q.values(read_at=datetime.utcnow()))
    await db.commit()
    return result.rowcount or 0
