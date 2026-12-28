# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.09.01.00
# Beschreibung: RIMPERIO - Mobilgeräte für Oberfläche und App aufbereiten
# ==============================================================================
"""
Was die Oberfläche zu sehen bekommt. Nie dabei: Push-Schlüssel, Codes,
Kennwörter und die Nummern (UDID) privat registrierter Geräte.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (FamilyChild, FamilyDevice, MdmAdeDevice, MdmAdeProfile, MdmApp, MdmAssignment, MdmCertificate, MdmCommand, MdmCompliance,
                      MdmConnection, MdmDevice, MdmDeviceApp, MdmDeviceProfile, MdmEnrollment, MdmEvent, MdmGroup,
                      MdmGroupMember, MdmOrg, MdmProfile, MdmPushCert, MdmUpdatePlan, User)
from ..rmm import iso
from . import apns, apple, catalog, commands, ddm, groups, osupdates, profiles
from . import org as orgs

CHANNELS = groups.FIELDS["channel"]["values"]
STATUS = {"pending": "Registrierung läuft", "enrolled": "Verwaltet", "wiping": "Wird zurückgesetzt",
          "wiped": "Zurückgesetzt", "unenrolled": "Nicht mehr verwaltet"}


def online(device: MdmDevice, now: Optional[datetime] = None) -> bool:
    """Zuletzt in den vergangenen 24 Stunden gesehen."""
    return bool(device.last_seen_at and ((now or datetime.utcnow()) - device.last_seen_at).total_seconds() < 86400)


async def children(db: AsyncSession, ids: Optional[Iterable[int]] = None) -> Dict[int, Dict[str, Any]]:
    """{Gerät: Kind} - welche Geräte unter der Kindersicherung stehen."""
    query = select(FamilyDevice.mdm_device_id, FamilyChild.id, FamilyChild.name).join(FamilyChild, FamilyChild.id == FamilyDevice.child_id) \
        .where(FamilyDevice.mdm_device_id.is_not(None))
    if ids is not None:
        query = query.where(FamilyDevice.mdm_device_id.in_(list(ids) or [0]))
    return {device_id: {"id": child_id, "name": name} for device_id, child_id, name in (await db.execute(query)).all()}


def device_row(device: MdmDevice) -> Dict[str, Any]:
    return {"id": device.id, "tenant_id": device.tenant_id, "platform": device.platform, "name": device.name or "",
            "display_name": device.name or device.model or device.serial or f"Gerät {device.id}",
            "model": device.model or device.product or "", "product": device.product or "", "serial": device.serial or "",
            "os_version": device.os_version or "", "status": device.status,
            "status_label": STATUS.get(device.status, device.status), "status_reason": device.status_reason or "",
            "channel": device.channel, "channel_label": CHANNELS.get(device.channel, device.channel),
            "ownership": device.ownership, "supervised": bool(device.supervised), "lost_mode": bool(device.lost_mode),
            "user_name": device.user_name or "", "user_email": device.user_email or "",
            "compliance": device.compliance or "unknown", "battery": device.battery, "online": online(device),
            "last_seen_at": iso(device.last_seen_at), "enrolled_at": iso(device.enrolled_at),
            "push_error": device.push_error or "", "security_patch": device.security_patch or ""}


def update_state(device: MdmDevice) -> Dict[str, Any]:
    """Wie weit ist das Betriebssystem-Update?"""
    status, goal = (device.ddm or {}).get("status") or {}, (device.state or {}).get("os_target")
    pending = ddm.pick(status, "softwareupdate.pending-version") or {}
    failed = ddm.pick(status, "softwareupdate.failure-reason") or {}
    return {"target": goal, "state": ddm.pick(status, "softwareupdate.install-state") or "",
            "pending": pending.get("os-version") or "" if isinstance(pending, dict) else "",
            "failure": failed.get("reason") or "" if isinstance(failed, dict) else ""}


def leftover(device: MdmDevice, org: Optional[MdmOrg]) -> str:
    """Family: Trägt das Handy noch ein Arbeitsprofil von früher? "" = nein."""
    if device.platform != "android" or device.channel != "work" or device.status != "enrolled" or not orgs.is_home(org):
        return ""
    return ("RIMPERIO steckt auf diesem Handy noch in einem Arbeitsprofil und erreicht darum nur, was darin liegt. In der Familie "
            "braucht es das nicht: Mit einer neuen Einladung meldet sich das Handy im privaten Bereich an, danach entfernt sich "
            "das Arbeitsprofil von selbst. Private Apps und Daten bleiben unberührt.")


def device_detail(device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    info = {k: v for k, v in (device.info or {}).items() if k != "Users"}
    personal = profiles.is_byod(device)
    return {**device_row(device), "note": device.note or "", "udid": "" if personal else device.udid or "",
            "imei": device.imei or "", "phone": "" if device.ownership == "personal" else device.phone or "",
            "manufacturer": device.manufacturer or "", "build": device.build or "",
            "security_patch": device.security_patch or "", "agent_version": device.agent_version or "",
            "awaiting": bool(device.awaiting), "storage_total": device.storage_total, "storage_free": device.storage_free,
            "info": info, "security": device.security or {}, "users": (device.info or {}).get("Users") or [],
            "location": device.location, "update": update_state(device),
            "ddm": {"ready": commands.is_apple(device) and profiles.ddm_ready(device),
                    "at": (device.ddm or {}).get("at"), "errors": ((device.ddm or {}).get("status") or {}).get("_errors")},
            "compliance_detail": device.compliance_detail or [], "violation_since": iso(device.violation_since),
            "quarantine": bool((device.state or {}).get("quarantine")), "bypass": bool((device.state or {}).get("bypass")),
            "pushed_at": iso(device.pushed_at), "inventory_at": iso(device.inventory_at),
            "unenrolled_at": iso(device.unenrolled_at), "created_at": iso(device.created_at),
            "commands": commands.available(device) if device.status == "enrolled" else [],
            "convert": leftover(device, org), "approval": orgs.settings(org)["approval"], "home": orgs.is_home(org)}


async def device_policies(db: AsyncSession, device: MdmDevice) -> List[Dict[str, Any]]:
    """Richtlinien eines Geräts: Soll, Ist und warum etwas fehlt - eine Zeile je Richtlinie."""
    rows = (await db.execute(select(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id)
                             .order_by(MdmDeviceProfile.id))).scalars().all()
    known = {p.id: p for p in (await db.execute(select(MdmProfile).where(
        MdmProfile.id.in_([r.profile_id for r in rows if r.profile_id] or [0])))).scalars()}
    out: Dict[Any, Dict[str, Any]] = {}
    rank = {"skipped": 0, "installed": 1, "removing": 2, "pending": 3, "partial": 4, "failed": 5}
    for row in rows:
        profile = known.get(row.profile_id)
        entry = out.setdefault(row.profile_id or row.identifier, {
            "profile_id": row.profile_id, "name": profile.name if profile else "Gelöschte Richtlinie",
            "status": "skipped", "errors": [], "skipped": [], "updated_at": None})
        if rank.get(row.status, 3) > rank.get(entry["status"], 0):
            entry["status"] = row.status
        if row.error:
            entry["errors"].append(row.error)
        titles = {s["id"]: s.get("name") or catalog.title(s["type"]) for s in (profile.content if profile else []) or []}
        for section, reason in ((row.detail or {}).get("skipped") or {}).items():
            line = {"section": titles.get(section, section), "reason": reason}
            if line not in entry["skipped"]:
                entry["skipped"].append(line)
        entry["updated_at"] = max(filter(None, (entry["updated_at"], iso(row.updated_at))), default=None)
    return list(out.values())


def app_row(row: MdmDeviceApp) -> Dict[str, Any]:
    return {"identifier": row.identifier, "name": row.name or row.identifier, "version": row.version or "",
            "managed": bool(row.managed), "installed": bool(row.installed), "system": bool(row.system),
            "status": row.status, "error": row.error or "", "size_mb": row.size_mb, "app_id": row.app_id,
            "license": row.license or "", "update_available": bool(row.update_available),
            "details": row.details or {}}


def event_row(row: MdmEvent) -> Dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "level": row.level, "message": row.message, "actor": row.actor,
            "at": iso(row.created_at)}


def certificate_row(row: MdmCertificate, device: MdmDevice) -> Dict[str, Any]:
    _, renew = apple.certificate_state(device, row)
    return {"id": row.id, "purpose": row.purpose, "subject": row.subject, "serial": row.serial,
            "not_after": iso(row.not_after), "renew": renew, "revoked": row.revoked_at is not None}


# -----------------------------------------------------------------------------
# Gruppen, Richtlinien, Apps, Regeln
# -----------------------------------------------------------------------------
async def assignments(db: AsyncSession, kind: str, ids: Optional[Iterable[int]] = None) -> Dict[int, List[dict]]:
    query = select(MdmAssignment).where(MdmAssignment.kind == kind).order_by(MdmAssignment.id)
    if ids is not None:
        query = query.where(MdmAssignment.object_id.in_(list(ids) or [0]))
    rows = (await db.execute(query)).scalars().all()
    names = {("group", i): n for i, n in (await db.execute(select(MdmGroup.id, MdmGroup.name))).all()}
    targets = {r.target_id for r in rows if r.target == "device"}
    if targets:
        names.update({("device", i): n or f"Gerät {i}" for i, n in (await db.execute(
            select(MdmDevice.id, MdmDevice.name).where(MdmDevice.id.in_(targets)))).all()})
    out: Dict[int, List[dict]] = {}
    for row in rows:
        out.setdefault(row.object_id, []).append({
            "target": row.target, "target_id": row.target_id, "mode": row.mode, "intent": row.intent,
            "name": "Alle Geräte" if row.target == "all" else names.get((row.target, row.target_id), "gelöscht")})
    return out


async def counts(db: AsyncSession, column, model) -> Dict[int, Dict[str, int]]:
    """{Objekt: {Zustand: Anzahl}} über alle Geräte."""
    out: Dict[int, Dict[str, int]] = {}
    for key, status, number in (await db.execute(select(column, model.status, func.count(func.distinct(model.device_id)))
                                                 .where(column.isnot(None)).group_by(column, model.status))).all():
        out.setdefault(key, {})[status] = number
    return out


def group_row(group: MdmGroup, members: int = 0) -> Dict[str, Any]:
    return {"id": group.id, "name": group.name, "description": group.description or "", "kind": group.kind,
            "rule": group.rule or {}, "members": members}


async def member_counts(db: AsyncSession) -> Dict[int, int]:
    return dict((await db.execute(select(MdmGroupMember.group_id, func.count()).group_by(MdmGroupMember.group_id))).all())


def profile_row(profile: MdmProfile, *, content: bool = False) -> Dict[str, Any]:
    out = {"id": profile.id, "platform": profile.platform, "name": profile.name, "description": profile.description or "",
           "version": profile.version, "enabled": bool(profile.enabled), "priority": profile.priority,
           "options": profile.options or {}, "updated_at": iso(profile.updated_at), "created_by": profile.created_by or "",
           "sections": [{"id": s["id"], "type": s["type"], "title": s.get("name") or catalog.title(s["type"])}
                        for s in profile.content or []]}
    if content:
        out["content"] = profile.content or []
    return out


def catalog_app(app: MdmApp) -> Dict[str, Any]:
    file = {k: v for k, v in (app.file or {}).items() if k in ("name", "size", "min_os", "signer", "expires", "warnings")}
    return {"id": app.id, "platform": app.platform, "kind": app.kind, "name": app.name, "identifier": app.identifier or "",
            "store_id": app.store_id or "", "publisher": app.publisher or "", "version": app.version or "",
            "icon_url": app.icon_url or "", "file": file, "config": app.config or {}, "options": app.options or {},
            "licenses": app.licenses or {}, "enabled": bool(app.enabled), "revision": app.revision,
            "updated_at": iso(app.updated_at)}


def compliance_row(row: MdmCompliance) -> Dict[str, Any]:
    return {"id": row.id, "platform": row.platform, "name": row.name, "description": row.description or "",
            "rules": row.rules or {}, "actions": row.actions or [], "enabled": bool(row.enabled)}


def plan_row(row: MdmUpdatePlan) -> Dict[str, Any]:
    return {"id": row.id, "platform": row.platform, "name": row.name, "config": row.config or {},
            "enabled": bool(row.enabled), "deadlines": (row.state or {}).get("deadlines") or {}}


def enrollment_row(row: MdmEnrollment, org: Optional[MdmOrg] = None) -> Dict[str, Any]:
    from . import enroll
    channel = enroll.android_channel(org, row.channel) if row.platform == "android" else row.channel
    return {"id": row.id, "label": row.label or "", "platform": row.platform, "channel": channel,
            "channel_label": CHANNELS.get(channel, channel), "ownership": row.ownership,
            "user_name": row.user_name or "", "user_email": row.user_email or "", "group_ids": row.group_ids or [],
            "max_uses": row.max_uses, "uses": row.uses or 0, "expires_at": iso(row.expires_at),
            "last_used_at": iso(row.last_used_at), "created_at": iso(row.created_at), "created_by": row.created_by or "",
            "blocked": enroll.usable(row), "renewable": not enroll.renewable(row), "child_id": (row.options or {}).get("child_id"),
            "replaces": (row.options or {}).get("replaces"), "progress": enroll.progress(row)}


def connection_row(row: MdmConnection) -> Dict[str, Any]:
    state = {k: v for k, v in (row.state or {}).items() if not k.startswith("cursor")}
    return {"id": row.id, "kind": row.kind, "name": row.name or "", "status": row.status, "error": row.error or "",
            "state": state, "used_by": (row.config or {}).get("used_by") or "",
            "discovery": (row.config or {}).get("discovery") or "", "has_key": bool((row.config or {}).get("cert")),
            "expires_at": iso(row.expires_at), "synced_at": iso(row.synced_at),
            "days_left": (row.expires_at - datetime.utcnow()).days if row.expires_at else None}


def ade_profile_row(row: MdmAdeProfile) -> Dict[str, Any]:
    from . import ade
    return {"id": row.id, "connection_id": row.connection_id, "name": row.name, "published": bool(row.profile_uuid),
            "settings": {**ade.PROFILE_DEFAULTS, **(row.settings or {})}, "group_ids": row.group_ids or [],
            "is_default": bool(row.is_default), "error": row.error or "", "updated_at": iso(row.updated_at)}


def ade_device_row(row: MdmAdeDevice) -> Dict[str, Any]:
    return {"id": row.id, "connection_id": row.connection_id, "serial": row.serial, "model": row.model or "",
            "description": row.description or "", "color": row.color or "", "family": row.family or "",
            "profile_id": row.profile_id, "profile_status": row.profile_status, "user_name": row.user_name or "",
            "user_email": row.user_email or "", "assigned_at": iso(row.assigned_at), "error": row.error or ""}


# -----------------------------------------------------------------------------
# Übersicht
# -----------------------------------------------------------------------------
async def second_admin(db: AsyncSession, tenant_id: Optional[int], user: str) -> bool:
    """Gibt es überhaupt jemanden, der freigeben könnte?"""
    from .. import tenancy
    own = User.tenant_id.is_(None) if tenant_id is None else (User.tenant_id.is_(None)) | (User.tenant_id == tenant_id)
    return (await db.execute(select(User.id).where(User.role == "admin", User.is_active.is_(True), User.username != user, own)
                             .limit(1).execution_options(**tenancy.ALL_TENANTS))).first() is not None


async def overview(db: AsyncSession, org: MdmOrg) -> Dict[str, Any]:
    devices = (await db.execute(select(MdmDevice))).scalars().all()
    active = [d for d in devices if d.status in ("enrolled", "wiping")]

    def tally(key) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for device in active:
            name = key(device)
            out[name] = out.get(name, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))

    push, kids = await apns.active(db, org.tenant_id), await children(db)
    approvals = (await db.execute(select(func.count()).select_from(MdmCommand).where(
        MdmCommand.status == commands.APPROVAL))).scalar() or 0
    failed = (await db.execute(select(func.count()).select_from(MdmDeviceProfile).where(
        MdmDeviceProfile.status.in_(("failed", "partial"))))).scalar() or 0
    failed_apps = (await db.execute(select(func.count()).select_from(MdmDeviceApp).where(
        MdmDeviceApp.status == "failed"))).scalar() or 0
    recent = (await db.execute(select(MdmEvent, MdmDevice.name).join(MdmDevice, MdmDevice.id == MdmEvent.device_id)
                               .order_by(MdmEvent.id.desc()).limit(12))).all()
    return {
        "org": orgs.public(org), "push": apns.public(push) if push else None,
        "devices": {"total": len(active), "online": sum(online(d) for d in active),
                    "lost": sum(bool(d.lost_mode) for d in active),
                    "pending": sum(d.status == "pending" for d in devices),
                    "platform": tally(lambda d: d.platform), "compliance": tally(lambda d: d.compliance or "unknown"),
                    "os": dict(list(tally(lambda d: f"{'Android' if d.platform == 'android' else 'iPadOS' if d.platform == 'ipados' else 'iOS'} {d.os_version or '?'}").items())[:8]),
                    "ownership": tally(lambda d: d.ownership or "company"),
                    "children": sum(d.id in kids for d in active),
                    "outdated": sum(bool((d.state or {}).get("os_target")) for d in active)},
        "problems": {"profiles": failed, "apps": failed_apps, "push": sum(bool(d.push_error) for d in active)},
        "approvals": approvals, "steps": await steps(db, org, push, devices),
        "events": [{**event_row(e), "device_id": e.device_id, "device": n or f"Gerät {e.device_id}"} for e, n in recent],
        "os_catalog": {"at": (await osupdates.load(db)).get("at") or ""}}


async def steps(db: AsyncSession, org: MdmOrg, push: Optional[MdmPushCert], devices: List[MdmDevice]) -> List[Dict[str, Any]]:
    """Was bis zum ersten verwalteten Gerät noch fehlt."""
    async def some(model, *criteria) -> bool:
        return (await db.execute(select(model.id).where(*criteria).limit(1))).first() is not None

    home = orgs.settings(org)["mode"] == "home"
    out = [
        {"key": "mode", "done": bool((org.settings or {}).get("mode")), "title": "Enterprise oder Family?",
         "text": "Legt fest, welche Bereiche und Vorgaben es gibt.", "link": "/mdm/setup"},
        {"key": "address", "done": bool(orgs.server_url(org)), "title": "Adresse mit HTTPS",
         "text": "Die Geräte melden sich von überall unter dieser Adresse - später lässt sie sich nicht mehr ändern.",
         "link": "/mdm/setup"},
        {"key": "push", "done": push is not None, "title": "Push-Zertifikat von Apple",
         "text": "Nur für iPhone und iPad. Kostenlos, gilt ein Jahr.", "link": "/mdm/setup",
         "optional": any(d.platform == "android" for d in devices)},
        {"key": "policy", "done": await some(MdmProfile), "title": "Erste Richtlinie",
         "text": "Am schnellsten mit einer Vorlage.", "link": "/mdm/policies"},
        {"key": "device", "done": bool(devices), "title": "Erstes Gerät registrieren",
         "text": "Link oder QR-Code erzeugen und auf dem Gerät öffnen.", "link": "/mdm/enroll"},
        {"key": "compliance", "done": await some(MdmCompliance), "title": "Regeln prüfen lassen", "optional": True,
         "text": "Melden, wenn ein Code fehlt oder das System veraltet ist.", "link": "/mdm/compliance"},
    ]
    if not home:
        out.append({"key": "ade", "done": await some(MdmConnection, MdmConnection.kind == "ade", MdmConnection.status == "ok"),
                    "title": "Apple Business verbinden", "optional": True, "link": "/mdm/setup",
                    "text": "Neue iPhones richten sich beim ersten Einschalten selbst ein."})
    return out
