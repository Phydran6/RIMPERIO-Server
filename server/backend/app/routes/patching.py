# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Patchmanagement, Proxmox, Update-Quellen, Eingang
# ==============================================================================
"""
`/api/patching/…` - Patch-Center, Richtlinien, Proxmox-Anbindung, Update-Quellen.
`/api/notifications/…` - der Eingang (Glocke in der Oberflaeche, Liste in der App).

Lesen darf jeder angemeldete Benutzer, entscheiden und einstellen nur
Administratoren. Jede Entscheidung steht im Systemtagebuch.
"""

import asyncio
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import advisories, journal, notify, patchmgmt as pm, pve, snapsync, systemlist, vault
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import (AGENT_NO_INVENTORY, AGENT_SLIM, Advisory, Agent, Notification, PatchItem, PatchPolicy, PatchRun,
                      PveHost, PveLink, SystemList, UpdateSource, User)
from ..rmm import is_online

logger = logging.getLogger("rimperio.patching")

router = APIRouter(prefix="/api/patching", tags=["Patchmanagement"])
notifications_router = APIRouter(prefix="/api/notifications", tags=["Eingang"])


# ==============================================================================
# Schemas
# ==============================================================================
class DecisionIn(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=2000)
    decision: str = Field(pattern="^(approve|reject|defer|reset)$")
    defer_days: int = Field(default=7, ge=1, le=90)


class IdsIn(BaseModel):
    ids: List[int] = Field(default_factory=list, max_length=2000)


class SnapshotDeleteIn(BaseModel):
    run_ids: List[int] = Field(min_length=1, max_length=500)
    force: bool = False


class ForeignSnapshotIn(BaseModel):
    host_id: int
    vmid: int
    name: str = Field(min_length=1, max_length=40)


class ForeignSnapshotsDeleteIn(BaseModel):
    items: List[ForeignSnapshotIn] = Field(min_length=1, max_length=500)


class InstallIn(BaseModel):
    item_ids: List[int] = Field(default_factory=list, max_length=2000)
    snapshot: Optional[bool] = None


class SystemRef(BaseModel):
    kind: str = Field(pattern="^(service|container|guest)$")
    name: str = Field(min_length=1, max_length=512)


class SystemsConfirmIn(BaseModel):
    # Eintraege der erkannten Liste, die NICHT geprueft werden sollen
    exclude: List[SystemRef] = Field(default_factory=list, max_length=5000)
    # Ausdruecklich als wichtig angehakt (ab 0.73.0). Fehlt es (aeltere App),
    # gilt fuer alles Uebrige der Vorschlag.
    include: Optional[List[SystemRef]] = Field(default=None, max_length=5000)


class PolicyIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=10000)
    scope_type: str = Field(default="global", pattern="^(global|site|agent)$")
    scope_value: str = ""
    settings: Dict[str, Any] = Field(default_factory=dict)


class PveHostIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    url: str = Field(min_length=8, max_length=255)
    auth_type: str = Field(default="token", pattern="^(token|password)$")
    token_id: str = ""
    username: str = ""
    secret: str = Field(default="", description="Leer lassen = unverändert")
    verify_tls: bool = False
    enabled: bool = True
    default_storage: str = ""


class PveConnectIn(BaseModel):
    """Einrichten mit Proxmox-Login: RIMPERIO legt sich den API-Token selbst an."""
    host_id: Optional[int] = None          # gesetzt = vorhandenen Host neu verbinden
    name: str = Field(default="", max_length=128)
    url: str = Field(min_length=1, max_length=255)
    username: str = Field(default="root@pam", max_length=128)
    password: str = Field(min_length=1, max_length=512)
    verify_tls: bool = False
    enabled: bool = True
    default_storage: str = ""


class PveLinkIn(BaseModel):
    host_id: int
    node: str = Field(min_length=1)
    vmid: int = Field(ge=1)
    guest_type: str = Field(default="qemu", pattern="^(qemu|lxc)$")
    guest_name: str = ""


class SourceIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    kind: str = Field(default="rss", pattern="^(rss|kev|github)$")
    url: str = Field(min_length=8, max_length=1024)
    platforms: List[str] = Field(default_factory=lambda: ["windows", "linux", "docker"])
    enabled: bool = True
    interval_minutes: int = Field(default=360, ge=15, le=10080)
    language: str = "en"
    note: str = ""


class SourcePatch(BaseModel):
    enabled: Optional[bool] = None
    interval_minutes: Optional[int] = Field(default=None, ge=15, le=10080)
    name: Optional[str] = None
    url: Optional[str] = None
    platforms: Optional[List[str]] = None
    note: Optional[str] = None


class SearchTestIn(BaseModel):
    query: str = Field(min_length=2, max_length=300)


# ==============================================================================
# Helfer
# ==============================================================================
async def _agent(db: AsyncSession, uid: str) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    return agent


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


# ==============================================================================
# Übersicht
# ==============================================================================
@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                               .order_by(Agent.hostname).options(*AGENT_NO_INVENTORY))).scalars().all()
    pols = await pm.policies(db)
    counts: Dict[int, Dict[str, int]] = {}
    for agent_id, status, n in (await db.execute(
            select(PatchItem.agent_id, PatchItem.status, func.count())
            .group_by(PatchItem.agent_id, PatchItem.status))).all():
        counts.setdefault(agent_id, {})[status] = n
    # Offene Updates nach Stufe und Dringlichkeit (fuer die Kacheln)
    by_tier: Dict[str, Dict[str, int]] = {}
    by_urgency: Dict[str, int] = {}
    for tier, urgency, status, n in (await db.execute(
            select(PatchItem.tier, PatchItem.urgency, PatchItem.status, func.count())
            .where(PatchItem.status.in_(pm.OPEN_STATES))
            .group_by(PatchItem.tier, PatchItem.urgency, PatchItem.status))).all():
        t = by_tier.setdefault(tier or "", {"open": 0, "needs_approval": 0})
        t["open"] += n
        if status == "needs_approval":
            t["needs_approval"] += n
        by_urgency[urgency or ""] = by_urgency.get(urgency or "", 0) + n
    active = {r.agent_id: r for r in (await db.execute(
        select(PatchRun).where(PatchRun.status.in_(pm.ACTIVE_RUN)))).scalars()}
    last = {}
    for r in (await db.execute(select(PatchRun).order_by(desc(PatchRun.id)).limit(500))).scalars():
        last.setdefault(r.agent_id, r)
    links = {l.agent_id: l for l in (await db.execute(select(PveLink))).scalars()}
    rows = []
    totals = {"needs_approval": 0, "auto": 0, "approved": 0, "failed": 0, "review": 0}
    for a in agents:
        policy = pm.pick_policy(a, pols)
        settings = pm.effective_settings(policy)
        is_open, begin, end = pm.window_state(settings)
        c = counts.get(a.id, {})
        for k in totals:
            totals[k] += c.get(k, 0)
        lr = last.get(a.id)
        rows.append({
            "agent_uid": a.agent_uid, "hostname": a.hostname, "site": a.site or "Standard",
            "platform": a.platform, "os": a.os, "online": is_online(a, 300),
            "policy": {"id": policy.id, "name": policy.name} if policy else None,
            "counts": c, "scan_queued_at": pm._iso(a.patch_scan_queued_at),
            "window_open": is_open, "window_next": pm._iso(begin if not is_open else None),
            "window_end": pm._iso(end), "reboot_pending": bool((a.extra_data or {}).get("reboot_pending")),
            "docker": bool((a.docker_inventory or {}).get("available")),
            "docker_scanned_at": pm._iso(a.docker_scanned_at),
            "pve": pve.public_link(links[a.id]) if a.id in links else None,
            "active_run": pm.public_run(active[a.id]) if a.id in active else None,
            "last_run": {"id": lr.id, "status": lr.status, "finished_at": pm._iso(lr.finished_at)} if lr else None,
        })
    return {"agents": rows, "totals": totals, "by_tier": by_tier, "by_urgency": by_urgency}


@router.get("/items")
async def list_items(status: Optional[str] = None, agent_uid: Optional[str] = None,
                     kind: Optional[str] = None, platform: Optional[str] = None,
                     q: Optional[str] = None, tier: Optional[str] = None,
                     urgency: Optional[str] = None, limit: int = Query(500, ge=1, le=5000),
                     db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    query = select(PatchItem, Agent).join(Agent, Agent.id == PatchItem.agent_id).options(*AGENT_SLIM)
    if status:
        query = query.where(PatchItem.status.in_(status.split(",")))
    if agent_uid:
        query = query.where(Agent.agent_uid == agent_uid)
    if kind:
        query = query.where(PatchItem.kind == kind)
    if platform:
        query = query.where(PatchItem.platform == platform)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(PatchItem.title.ilike(like), PatchItem.kb.ilike(like),
                                PatchItem.key.ilike(like), Agent.hostname.ilike(like)))
    if tier:
        query = query.where(PatchItem.tier.in_(tier.split(",")))
    if urgency:
        query = query.where(PatchItem.urgency.in_(urgency.split(",")))
    query = query.order_by(desc(PatchItem.urgent), PatchItem.status, Agent.hostname, PatchItem.title).limit(limit)
    rows = (await db.execute(query)).all()
    # Dringendes und Kritisches zuerst (stabil: sonst wie bisher).
    rows.sort(key=lambda r: pm.sort_key(r[0]))
    return [pm.public_item(i, a) for i, a in rows]


@router.get("/items/{item_id}")
async def get_item(item_id: int, db: AsyncSession = Depends(get_db),
                   _: User = Depends(get_current_user)) -> dict:
    it = await db.get(PatchItem, item_id)
    if it is None:
        raise HTTPException(status_code=404, detail="Unbekanntes Update.")
    return pm.public_item(it, await db.get(Agent, it.agent_id))


@router.post("/items/decision")
async def decision(data: DecisionIn, db: AsyncSession = Depends(get_db),
                   user: User = Depends(get_current_admin)) -> dict:
    try:
        n = await pm.decide(db, data.ids, data.decision, user.username, data.defer_days)
    except ValueError as exc:
        raise _bad(exc) from exc
    return {"changed": n}


@router.post("/items/reassess")
async def reassess(data: IdsIn, db: AsyncSession = Depends(get_db),
                   user: User = Depends(get_current_admin)) -> dict:
    """KI-Einschätzung verwerfen und neu anstoßen."""
    rows = (await db.execute(select(PatchItem).where(PatchItem.id.in_(data.ids)))).scalars().all()
    for it in rows:
        if it.status in ("auto", "needs_approval", "review"):
            it.data = {**(it.data or {}), "_planned": it.status if it.status != "review" else (it.data or {}).get("_planned", "auto")}
            it.ai, it.status = None, "review"
    await db.commit()
    return {"queued": len(rows)}


@router.post("/agents/{uid}/scan", status_code=201)
async def scan(uid: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    _, settings = await pm.policy_for(db, agent)
    ids = await pm.queue_scan(db, agent, settings, user.username)
    await db.commit()
    return {"commands": ids}


@router.post("/scan-all", status_code=201)
async def scan_all(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)))).scalars().all()
    pols = await pm.policies(db)
    n = 0
    for a in agents:
        n += len(await pm.queue_scan(db, a, pm.effective_settings(pm.pick_policy(a, pols)), user.username))
    await db.commit()
    return {"commands": n, "agents": len(agents)}


@router.post("/agents/{uid}/install", status_code=201)
async def install(uid: str, data: InstallIn, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    try:
        run = await pm.install_now(db, agent, data.item_ids, user.username, data.snapshot)
    except ValueError as exc:
        raise _bad(exc) from exc
    if run is None:
        return {"id": None, "status": "db_update", "hostname": agent.hostname,
                "message": "Datenbank-Container: DB-Update mit Sicherung und Probelauf gestartet (Patchmanagement → DB-Updates)."}
    return pm.public_run(run, agent)


@router.get("/agents/{uid}/docker")
async def docker_inventory(uid: str, db: AsyncSession = Depends(get_db),
                           _: User = Depends(get_current_user)) -> dict:
    agent = await _agent(db, uid)
    return {"scanned_at": pm._iso(agent.docker_scanned_at), **(agent.docker_inventory or {"available": False})}


# ==============================================================================
# Systemliste: erkennen, einmal bestätigen, vor dem Löschen der Sicherung prüfen
# ==============================================================================
@router.get("/systems")
async def systems_overview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    """Alle Rechner mit dem Stand ihrer Systemliste (unbestätigte zuerst)."""
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                               .order_by(Agent.hostname).options(*AGENT_SLIM))).scalars().all()
    pols = await pm.policies(db)
    lists = {s.agent_id: s for s in (await db.execute(select(SystemList))).scalars()}
    out = []
    for a in agents:
        d = systemlist.public(lists.get(a.id), a)
        settings = pm.effective_settings(pm.pick_policy(a, pols))
        d["required"] = systemlist.required(settings)
        d["online"] = is_online(a, 300)
        # Ohne Details – die Liste je Rechner holt /agents/{uid}/systems
        d["detected_count"], d["confirmed_count"] = len(d.pop("detected")), len(d.pop("confirmed"))
        d["new_count"], d["gone_count"] = len(d.pop("new")), len(d.pop("gone"))
        out.append(d)
    order = {"pending": 0, "detecting": 1, "none": 2, "confirmed": 3}
    out.sort(key=lambda d: (not d["required"] or d["status"] == "confirmed", order.get(d["status"], 9),
                            (d["hostname"] or "").lower()))
    return out


@router.get("/agents/{uid}/systems")
async def agent_systems(uid: str, db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_user)) -> dict:
    agent = await _agent(db, uid)
    _, settings = await pm.policy_for(db, agent)
    return {**systemlist.public(await systemlist.get(db, agent), agent),
            "required": systemlist.required(settings)}


@router.post("/agents/{uid}/systems/detect", status_code=201)
async def agent_systems_detect(uid: str, db: AsyncSession = Depends(get_db),
                               user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    sl = await systemlist.detect(db, agent, user.username)
    await db.commit()
    return systemlist.public(sl, agent)


@router.post("/agents/{uid}/systems/confirm")
async def agent_systems_confirm(uid: str, data: SystemsConfirmIn, db: AsyncSession = Depends(get_db),
                                user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    try:
        sl = await systemlist.confirm(db, agent, user.username, [e.model_dump() for e in data.exclude],
                                      None if data.include is None else [e.model_dump() for e in data.include])
    except ValueError as exc:
        raise _bad(exc) from exc
    await pm.recheck_agent(db, agent)
    await db.commit()
    return systemlist.public(sl, agent)


@router.post("/agents/{uid}/systems/revoke")
async def agent_systems_revoke(uid: str, db: AsyncSession = Depends(get_db),
                               user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    try:
        sl = await systemlist.revoke(db, agent, user.username)
    except ValueError as exc:
        raise _bad(exc) from exc
    await db.commit()
    return systemlist.public(sl, agent)


# ==============================================================================
# Läufe
# ==============================================================================
@router.get("/runs")
async def runs(agent_uid: Optional[str] = None, status: Optional[str] = None,
               limit: int = Query(100, ge=1, le=1000), db: AsyncSession = Depends(get_db),
               _: User = Depends(get_current_user)) -> List[dict]:
    query = select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id)
    if agent_uid:
        query = query.where(Agent.agent_uid == agent_uid)
    if status:
        query = query.where(PatchRun.status.in_(status.split(",")))
    rows = (await db.execute(query.order_by(desc(PatchRun.id)).limit(limit))).all()
    return [pm.public_run(r, a) for r, a in rows]


@router.get("/runs/{run_id}")
async def get_run(run_id: int, db: AsyncSession = Depends(get_db),
                  _: User = Depends(get_current_user)) -> dict:
    run = await db.get(PatchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unbekannter Lauf.")
    agent = await db.get(Agent, run.agent_id)
    items = (await db.execute(select(PatchItem).where(PatchItem.id.in_(run.items or [])))).scalars().all()
    out = pm.public_run(run, agent)
    out["item_details"] = [pm.public_item(i, agent) for i in items]
    out["baseline"], out["after"] = run.baseline, run.after
    return out


@router.post("/runs/{run_id}/rollback")
async def run_rollback(run_id: int, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    try:
        run = await pm.rollback(db, run_id, user.username)
    except (ValueError, pve.PveError) as exc:
        raise _bad(exc) from exc
    return pm.public_run(run)


@router.post("/runs/{run_id}/snapshot/delete")
async def run_snapshot_delete(run_id: int, force: bool = False, db: AsyncSession = Depends(get_db),
                              user: User = Depends(get_current_admin)) -> dict:
    """Ohne `force` werden erst alle Systeme des Rechners geprüft; gelöscht
    wird danach von selbst – nur wenn alle laufen."""
    try:
        run = await pm.delete_snapshot_now(db, run_id, user.username, force)
    except (ValueError, pve.PveError) as exc:
        raise _bad(exc) from exc
    return pm.public_run(run)


@router.post("/snapshots/delete")
async def snapshots_delete(data: SnapshotDeleteIn, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_admin)) -> dict:
    """Mehrere Sicherungen auf einmal löschen. Vorgemerkt wird sofort, gelöscht
    im Takt - je VM eine nach der anderen; ohne `force` nach der Prüfung aller
    Systeme des Rechners."""
    results = await pm.delete_snapshots(db, data.run_ids, user.username, data.force)
    ok = [r["run_id"] for r in results if r["ok"]]
    if ok:
        journal.fire(category="rmm", event="patch.snapshots.delete", actor=user.username,
                     detail={"run_ids": ok, "force": data.force},
                     message=f"{len(ok)} Sicherung(en) zum Löschen vorgemerkt"
                             + (" (ohne Prüfung)." if data.force else "."))
    return {"items": results, "queued": len(ok)}


@router.post("/runs/{run_id}/snapshot/keep")
async def run_snapshot_keep(run_id: int, keep: bool = True, db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_admin)) -> dict:
    try:
        run = await pm.keep_snapshot(db, run_id, user.username, keep)
    except ValueError as exc:
        raise _bad(exc) from exc
    return pm.public_run(run)


@router.post("/runs/{run_id}/cancel")
async def run_cancel(run_id: int, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    run = await db.get(PatchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unbekannter Lauf.")
    if run.status not in ("pending", "snapshotting", "baseline"):
        raise HTTPException(status_code=409, detail="Nur vor der Installation abbrechbar.")
    pm._stage(run, "cancelled", f"{user.username}: abgebrochen.", "warning")
    run.finished_at = datetime.utcnow()
    for it in (await db.execute(select(PatchItem).where(PatchItem.id.in_(run.items or [])))).scalars():
        it.run_id = None
    await db.commit()
    return pm.public_run(run)


# ==============================================================================
# Richtlinien
# ==============================================================================
@router.get("/policies")
async def list_policies(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    return [pm.public_policy(p) for p in await pm.policies(db)]


@router.get("/policies/defaults")
async def policy_defaults(_: User = Depends(get_current_user)) -> dict:
    return {"settings": pm.DEFAULT_POLICY, "status_labels": pm.STATUS_LABEL,
            "rule_fields": ["category", "title", "package", "image", "container", "kind",
                            "severity", "kb", "security", "major", "reboot"],
            "rule_ops": ["equals", "contains", "in", "glob", "regex", "is_true", "is_false"],
            "rule_actions": list(pm.RULE_ACTIONS),
            "tiers": [{"key": k, "label": pm.TIER_LABEL[k], "hint": pm.TIER_HINT[k]} for k in pm.TIERS],
            "urgencies": [{"key": k, "label": pm.URGENCY_LABEL[k], "hint": pm.URGENCY_HINT[k]}
                          for k in pm.URGENCIES],
            "signals": [{"key": k, "label": v} for k, v in pm.SIGNALS.items()]}


@router.post("/policies", status_code=201)
async def create_policy(data: PolicyIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    try:
        settings = pm.validate_settings(data.settings)
    except ValueError as exc:
        raise _bad(exc) from exc
    p = PatchPolicy(**{**data.model_dump(), "settings": settings})
    db.add(p)
    await db.commit()
    await db.refresh(p)
    await pm.reclassify(db)
    journal.fire(category="rmm", event="patch.policy.created", actor=user.username,
                 message=f"Patch-Richtlinie „{p.name}“ angelegt.")
    return pm.public_policy(p)


@router.put("/policies/{policy_id}")
async def update_policy(policy_id: int, data: PolicyIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    p = await db.get(PatchPolicy, policy_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Unbekannte Richtlinie.")
    try:
        settings = pm.validate_settings(data.settings)
    except ValueError as exc:
        raise _bad(exc) from exc
    for key, value in data.model_dump().items():
        if p.builtin and key in ("scope_type", "scope_value"):
            continue                      # die Standardrichtlinie gilt immer global
        setattr(p, key, value)
    p.settings = settings
    if p.builtin:
        p.enabled = True
    await db.commit()
    changed = await pm.reclassify(db)
    journal.fire(category="rmm", event="patch.policy.updated", actor=user.username,
                 message=f"Patch-Richtlinie „{p.name}“ geändert ({changed} Updates neu eingestuft).")
    return pm.public_policy(p)


@router.delete("/policies/{policy_id}")
async def delete_policy(policy_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    p = await db.get(PatchPolicy, policy_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Unbekannte Richtlinie.")
    if p.builtin:
        raise HTTPException(status_code=409, detail="Die Standardrichtlinie lässt sich nur ändern, nicht löschen.")
    await db.delete(p)
    await db.commit()
    await pm.reclassify(db)
    journal.fire(category="rmm", event="patch.policy.deleted", actor=user.username,
                 message=f"Patch-Richtlinie „{p.name}“ gelöscht.")
    return {"status": "ok"}


@router.get("/policies/{policy_id}/preview")
async def policy_preview(policy_id: int, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_user)) -> dict:
    """Für welche Rechner gilt die Richtlinie, und wann ist das nächste Fenster?"""
    p = await db.get(PatchPolicy, policy_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Unbekannte Richtlinie.")
    pols = await pm.policies(db)
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)).options(*AGENT_SLIM))).scalars().all()
    applies = [a.hostname for a in agents if (pm.pick_policy(a, pols) or PatchPolicy(id=-1)).id == p.id]
    settings = pm.effective_settings(p)
    is_open, begin, end = pm.window_state(settings)
    return {"agents": applies, "window_open": is_open, "window_next": pm._iso(begin),
            "window_end": pm._iso(end)}


# ==============================================================================
# Proxmox
# ==============================================================================
@router.get("/pve/hosts")
async def pve_hosts(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    return [pve.public_host(h) for h in (await db.execute(select(PveHost).order_by(PveHost.name))).scalars()]


def _check_pve(data: PveHostIn, existing: Optional[PveHost] = None) -> None:
    try:
        data.url = pve.normalize_url(data.url)
    except pve.PveError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if data.auth_type == "token" and "!" not in data.token_id:
        raise HTTPException(status_code=422, detail="Token-ID bitte als benutzer@realm!tokenname.")
    if data.auth_type == "password" and "@" not in data.username:
        raise HTTPException(status_code=422, detail="Benutzer bitte mit Realm, z. B. root@pam.")
    if not data.secret and not (existing and (existing.secret or existing.secret_id)):
        raise HTTPException(status_code=422, detail="Geheimnis bzw. Passwort fehlt.")


async def _save_login(db: AsyncSession, h: PveHost, user: str, secret: Optional[str]) -> None:
    """Zugang in den Tresor (Vaultwarden live, sonst lokal verschluesselt) - nie in pve_hosts."""
    try:
        await pve.store_login(db, h, user, secret)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=f"Zugang nicht im Tresor gespeichert: {exc}") from exc


@router.post("/pve/hosts", status_code=201)
async def pve_create(data: PveHostIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    _check_pve(data)
    h = PveHost(**{k: v for k, v in data.model_dump().items() if k != "secret"})
    db.add(h)
    await db.commit()
    await db.refresh(h)
    host_id = h.id
    try:
        await _save_login(db, h, data.token_id if data.auth_type == "token" else data.username, data.secret)
    except HTTPException:
        await db.execute(delete(PveHost).where(PveHost.id == host_id))   # ohne Zugang kein halber Host
        await db.commit()
        raise
    journal.fire(category="rmm", event="pve.created", actor=user.username,
                 message=f"Proxmox-Host „{h.name}“ ({h.url}) angelegt.")
    try:
        await pve.refresh_guests(db, h)
        await pve.automatch(db)
    except pve.PveError:
        pass
    return pve.public_host(h)


@router.post("/pve/hosts/connect")
async def pve_connect(data: PveConnectIn, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)) -> dict:
    """Einmal mit root + Passwort anmelden; gespeichert wird nur der neue API-Token."""
    existing = None
    if data.host_id is not None:
        existing = await db.get(PveHost, data.host_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    try:
        info = await pve.connect_with_login(data.url, data.username, data.password, data.verify_tls)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    if existing is None:
        # Derselbe Host schon (z. B. mit kaputter Anmeldung) angelegt? Dann den reparieren,
        # statt einen zweiten anzulegen - dessen alter Token wurde eben ohnehin ersetzt.
        existing = (await db.execute(select(PveHost).where(PveHost.url == info["url"]))).scalars().first()
    h = existing or PveHost()
    h.name = data.name.strip() or (existing.name if existing else "") or (info["nodes"] or ["proxmox"])[0]
    h.url, h.auth_type = info["url"], "token"
    h.token_id, h.username = info["token_id"], ""
    h.verify_tls, h.enabled, h.default_storage = data.verify_tls, data.enabled, data.default_storage
    h.last_ok_at, h.last_error = datetime.utcnow(), None
    if existing is None:
        db.add(h)
    await db.commit()
    await db.refresh(h)
    # Der neue Token kommt in den Tresor (Vaultwarden), in pve_hosts steht nur die Referenz.
    host_id, created = h.id, existing is None
    try:
        await _save_login(db, h, info["token_id"], info["secret"])
    except HTTPException:
        if created:
            await db.execute(delete(PveHost).where(PveHost.id == host_id))
            await db.commit()
        raise
    journal.fire(category="rmm", event="pve.connected", actor=user.username,
                 message=f"Proxmox-Host „{h.name}“ ({h.url}) per Anmeldung verbunden, API-Token {h.token_id} angelegt.")
    guests, matched = [], 0
    try:
        guests = await pve.refresh_guests(db, h)
        matched = await pve.automatch(db)
    except pve.PveError:
        pass
    return {**pve.public_host(h), "message":
            f"Verbunden: Proxmox VE {info['version']}, Knoten {', '.join(info['nodes'])} — "
            f"API-Token {info['token_id']} angelegt, {len(guests)} Gäste gelesen, {matched} Rechner zugeordnet."}


@router.put("/pve/hosts/{host_id}")
async def pve_update(host_id: int, data: PveHostIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    _check_pve(data, h)
    login_user = data.token_id if data.auth_type == "token" else data.username
    old_user = h.token_id if h.auth_type == "token" else h.username
    for key, value in data.model_dump().items():
        if key in ("secret", "token_id", "username", "auth_type"):
            continue
        setattr(h, key, value)
    await db.commit()
    if data.secret or login_user != old_user or not h.secret_id:
        await _save_login(db, h, login_user, data.secret or (h.secret or None))
    journal.fire(category="rmm", event="pve.updated", actor=user.username,
                 message=f"Proxmox-Host „{h.name}“ geändert.")
    return pve.public_host(h)


@router.delete("/pve/hosts/{host_id}")
async def pve_delete(host_id: int, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    try:
        await pve.forget_login(db, h)           # eigenen Tresor-Eintrag aufraeumen
    except vault.VaultError:
        pass
    await db.delete(h)
    await db.commit()
    journal.fire(category="rmm", event="pve.deleted", actor=user.username,
                 message=f"Proxmox-Host „{h.name}“ entfernt.")
    return {"status": "ok"}


@router.post("/pve/hosts/{host_id}/test")
async def pve_test(host_id: int, db: AsyncSession = Depends(get_db),
                   _: User = Depends(get_current_admin)) -> dict:
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    try:
        info = await pve.test(h)
    except pve.PveError as exc:
        h.last_error = str(exc)
        await db.commit()
        return {"ok": False, "message": str(exc)}
    h.last_ok_at, h.last_error = datetime.utcnow(), None
    await db.commit()
    return {"ok": True, **info, "message": f"Verbunden: Proxmox VE {info.get('version')}, Knoten {', '.join(info.get('nodes') or [])}."}


@router.post("/pve/hosts/{host_id}/refresh")
async def pve_refresh(host_id: int, db: AsyncSession = Depends(get_db),
                      _: User = Depends(get_current_admin)) -> dict:
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    try:
        guests = await pve.refresh_guests(db, h)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    matched = await pve.automatch(db)
    return {"guests": guests, "matched": matched}


@router.get("/pve/links")
async def pve_links(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(PveLink, Agent).join(Agent, Agent.id == PveLink.agent_id))).all()
    return [{**pve.public_link(l), "agent_uid": a.agent_uid, "hostname": a.hostname} for l, a in rows]


@router.post("/pve/automatch")
async def pve_automatch(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    return {"matched": await pve.automatch(db)}


@router.put("/pve/links/{uid}")
async def pve_link_set(uid: str, data: PveLinkIn, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    if await db.get(PveHost, data.host_id) is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    link = (await db.execute(select(PveLink).where(PveLink.agent_id == agent.id))).scalar_one_or_none()
    if link is None:
        link = PveLink(agent_id=agent.id, **data.model_dump())
        db.add(link)
    else:
        for k, v in data.model_dump().items():
            setattr(link, k, v)
    link.matched_by = "manual"
    await db.commit()
    journal.fire(category="rmm", event="pve.linked", actor=user.username, target=agent.hostname,
                 message=f"{agent.hostname} → Proxmox VM {data.vmid} auf {data.node}.")
    return pve.public_link(link)


@router.delete("/pve/links/{uid}")
async def pve_link_delete(uid: str, db: AsyncSession = Depends(get_db),
                          _: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    link = (await db.execute(select(PveLink).where(PveLink.agent_id == agent.id))).scalar_one_or_none()
    if link:
        await db.delete(link)
        await db.commit()
    return {"status": "ok"}


@router.get("/pve/snapshots")
async def pve_snapshots(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    """Alle Sicherungen, die RIMPERIO angelegt und noch nicht gelöscht hat."""
    rows = (await db.execute(select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id)
                             .order_by(desc(PatchRun.id)).limit(500))).all()
    out = []
    for r, a in rows:
        s = r.snapshot or {}
        if (s.get("name") or s.get("volid")) and not s.get("deleted_at"):
            out.append({"run_id": r.id, "status": r.status, "hostname": a.hostname,
                        "agent_uid": a.agent_uid, **s})
    return out


@router.get("/pve/snapshots/foreign")
async def pve_snapshots_foreign(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    """Snapshots aus Patch-Läufen, die in Proxmox liegen, aber oben fehlen
    (live gelesen, darum eine eigene Abfrage)."""
    return await snapsync.foreign(db)


@router.post("/pve/snapshots/foreign/delete")
async def pve_snapshots_foreign_delete(data: ForeignSnapshotsDeleteIn, db: AsyncSession = Depends(get_db),
                                       user: User = Depends(get_current_admin)) -> dict:
    """Snapshots ohne Lauf löschen – im Hintergrund, je Gast einer nach dem anderen."""
    out = await snapsync.delete_foreign(db, [(i.host_id, i.vmid, i.name) for i in data.items], user.username)
    if out["queued"]:
        journal.fire(category="rmm", event="patch.snapshots.delete", actor=user.username,
                     detail={"items": [i.model_dump() for i in data.items]},
                     message=f"{out['queued']} Snapshot(s) ohne Lauf zum Löschen vorgemerkt.")
    return out


# ==============================================================================
# Update-Quellen
# ==============================================================================
# Updates, die noch nicht erledigt sind — nur für sie zählt, was eine Quelle beiträgt.
_OPEN_ITEM_STATUSES = ("review", "auto", "needs_approval", "approved", "installing", "failed")


async def _source_usage(db: AsyncSession, rows: List[UpdateSource]) -> Dict[str, Any]:
    """Wie die Quellen gerade wirken: je Quelle die Zahl offener Updates, denen
    eine ihrer Meldungen zugeordnet ist (bzw. bei CISA KEV: die sie dringend
    macht), dazu die Gesamtzahlen für die Erklärung oben auf der Seite."""
    items = (await db.execute(select(PatchItem.advisories, PatchItem.urgent).where(
        PatchItem.status.in_(_OPEN_ITEM_STATUSES)))).all()
    by_name: Dict[str, int] = {}
    with_any, urgent = 0, 0
    for advs, is_urgent in items:
        names = {a.get("source") for a in (advs or []) if isinstance(a, dict) and a.get("source")}
        for n in names:
            by_name[n] = by_name.get(n, 0) + 1
        with_any += 1 if names else 0
        urgent += 1 if is_urgent else 0
    per_source = {s.id: (urgent if s.kind == "kev" else by_name.get(s.name, 0)) for s in rows}
    return {"per_source": per_source,
            "totals": {"open": len(items), "with_advisories": with_any, "urgent": urgent}}


@router.get("/sources")
async def sources(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    await advisories.ensure_builtin(db)
    rows = (await db.execute(select(UpdateSource).order_by(desc(UpdateSource.builtin), UpdateSource.name))).scalars().all()
    cfg = await advisories.load_config(db)
    usage = await _source_usage(db, rows)
    return {"sources": [{**advisories.public_source(s), "matched_open": usage["per_source"].get(s.id, 0)}
                        for s in rows],
            "usage": usage["totals"], "config": advisories.public_config(cfg)}


@router.post("/sources/refresh-all")
async def refresh_all_sources(user: User = Depends(get_current_admin)) -> dict:
    """Alle eingeschalteten Quellen jetzt abrufen (je vier gleichzeitig)."""
    from ..database import async_session

    async with async_session() as db:
        ids = [i for (i,) in (await db.execute(
            select(UpdateSource.id).where(UpdateSource.enabled.is_(True)))).all()]
    gate = asyncio.Semaphore(4)

    async def one(source_id: int) -> tuple:
        async with gate, async_session() as db:
            s = await db.get(UpdateSource, source_id)
            if s is None:
                return 0, False
            added = await advisories.refresh_source(db, s)
            return added, (s.last_status or "").startswith("Fehler")

    results = await asyncio.gather(*(one(i) for i in ids))
    added = sum(a for a, _ in results)
    failed = sum(1 for _, f in results if f)
    journal.fire(category="rmm", event="source.refresh_all", actor=user.username,
                 message=f"Alle Update-Quellen abgerufen: {added} neue Meldungen, {failed} Fehler.")
    return {"sources": len(ids), "added": added, "failed": failed}


@router.post("/sources", status_code=201)
async def create_source(data: SourceIn, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    if not data.url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422, detail="Die Adresse muss mit http:// oder https:// beginnen.")
    s = UpdateSource(**data.model_dump(), builtin=False)
    db.add(s)
    await db.commit()
    await db.refresh(s)
    added = await advisories.refresh_source(db, s)
    journal.fire(category="rmm", event="source.created", actor=user.username,
                 message=f"Update-Quelle „{s.name}“ angelegt ({added} Meldungen).")
    return advisories.public_source(s)


@router.patch("/sources/{source_id}")
async def patch_source(source_id: int, data: SourcePatch, db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    s = await db.get(UpdateSource, source_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekannte Quelle.")
    for key, value in data.model_dump(exclude_none=True).items():
        if s.builtin and key in ("url", "name"):
            continue
        setattr(s, key, value)
    await db.commit()
    return advisories.public_source(s)


@router.delete("/sources/{source_id}")
async def delete_source(source_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    s = await db.get(UpdateSource, source_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekannte Quelle.")
    if s.builtin:
        raise HTTPException(status_code=409, detail="Mitgelieferte Quellen lassen sich nur abschalten.")
    await db.delete(s)
    await db.commit()
    journal.fire(category="rmm", event="source.deleted", actor=user.username,
                 message=f"Update-Quelle „{s.name}“ gelöscht.")
    return {"status": "ok"}


@router.post("/sources/{source_id}/refresh")
async def refresh_source(source_id: int, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_admin)) -> dict:
    s = await db.get(UpdateSource, source_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Unbekannte Quelle.")
    added = await advisories.refresh_source(db, s)
    return {"added": added, "source": advisories.public_source(s)}


@router.get("/advisories")
async def list_advisories(source_id: Optional[int] = None, q: Optional[str] = None,
                          limit: int = Query(100, ge=1, le=1000), db: AsyncSession = Depends(get_db),
                          _: User = Depends(get_current_user)) -> List[dict]:
    query = select(Advisory, UpdateSource.name).join(UpdateSource, UpdateSource.id == Advisory.source_id)
    if source_id:
        query = query.where(Advisory.source_id == source_id)
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(Advisory.title.ilike(like), Advisory.summary.ilike(like)))
    rows = (await db.execute(query.order_by(desc(Advisory.published_at)).limit(limit))).all()
    return [advisories.public_advisory(a, n) for a, n in rows]


@router.put("/sources/config")
async def put_sources_config(data: Dict[str, Any], db: AsyncSession = Depends(get_db),
                             user: User = Depends(get_current_admin)) -> dict:
    try:
        cfg = await advisories.save_config(db, data)
    except (ValueError, TypeError) as exc:
        raise _bad(exc) from exc
    journal.fire(category="rmm", event="source.config", actor=user.username,
                 message="Einstellungen der Update-Quellen geändert.")
    return cfg


@router.post("/sources/websearch-test")
async def websearch_test(data: SearchTestIn, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_admin)) -> dict:
    cfg = await advisories.load_config(db)
    if cfg["websearch"]["provider"] == "ai":
        return {"results": [], "note": "Die Websuche läuft über die KI (Claude) direkt bei der Einschätzung."}
    return {"results": await advisories.web_search(cfg, data.query)}


# ==============================================================================
# Eingang
# ==============================================================================
@notifications_router.get("")
async def list_notifications(unread: bool = False, open_only: bool = False,
                             since_id: Optional[int] = None, category: Optional[str] = None,
                             limit: int = Query(50, ge=1, le=500), db: AsyncSession = Depends(get_db),
                             user: User = Depends(get_current_user)) -> dict:
    allowed = await notify.visible(db, user)
    query = select(Notification).where(allowed)
    if unread:
        query = query.where(Notification.read_at.is_(None))
    if open_only:
        query = query.where(Notification.action != "", Notification.resolved_at.is_(None))
    if since_id:
        query = query.where(Notification.id > since_id)
    if category:
        query = query.where(Notification.category == category)
    rows = (await db.execute(query.order_by(desc(Notification.id)).limit(limit))).scalars().all()
    unread_count = (await db.execute(select(func.count()).select_from(Notification)
                                     .where(Notification.read_at.is_(None), allowed))).scalar_one()
    return {"items": [notify.public(n) for n in rows], "unread": unread_count,
            "newest_id": rows[0].id if rows else since_id}


@notifications_router.post("/read")
async def read_notifications(data: IdsIn, db: AsyncSession = Depends(get_db),
                             _: User = Depends(get_current_user)) -> dict:
    return {"marked": await notify.mark_read(db, data.ids or None)}


# ==============================================================================
# Proxmox-Gaeste als Rechner einbinden
# ==============================================================================
# VMs mit QEMU-Gastagent: RIMPERIO fuehrt den Installations-Einzeiler ueber
# Proxmox direkt in der VM aus (als root bzw. SYSTEM). Container (LXC) kennt
# die Proxmox-API nicht von innen - dafuer zeigt die Oberflaeche einen
# "pct exec"-Befehl fuer die Proxmox-Shell an.
class PveInstallIn(BaseModel):
    node: str = Field(..., min_length=1, max_length=100)
    vmid: int = Field(..., ge=1)
    os: str = Field("linux", pattern="^(linux|windows)$")
    secret: str = Field(..., min_length=8, max_length=200)
    site: str = Field("Standard", max_length=100)


@router.post("/pve/hosts/{host_id}/guests/install")
async def pve_guest_install(host_id: int, data: PveInstallIn, request: Request,
                            db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_admin)) -> dict:
    from .. import public_url
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    server = public_url.base_url(request).rstrip("/")
    command = await pve.install_command(data.os, server, data.secret, data.site or "Standard")
    try:
        result = await pve.install_via_guest_agent(h, data.node, data.vmid, data.os, command)
    except pve.PveError as exc:
        raise _bad(exc) from exc
    except Exception as exc:  # nie ein nacktes HTTP 500 - die Oberflaeche soll sagen koennen, was los ist
        logger.exception("QEMU-Gastagent: Installation in VM %s fehlgeschlagen", data.vmid)
        raise HTTPException(status_code=502, detail=f"Installation über den Gastagent fehlgeschlagen: {exc}") from exc
    journal.fire(category="rmm", event="pve.guest.install", actor=user.username,
                 message=f"RIMPERIO-Agent über den QEMU-Gastagent in VM {data.vmid} ({h.name}/{data.node}) gestartet.")
    return {"started": True, **result}


@router.get("/pve/hosts/{host_id}/guests/exec-status")
async def pve_guest_exec_status(host_id: int, node: str, vmid: int, pid: int,
                                db: AsyncSession = Depends(get_db),
                                _: User = Depends(get_current_admin)) -> dict:
    h = await db.get(PveHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannter Proxmox-Host.")
    try:
        return await pve.guest_exec_status(h, node, vmid, pid)
    except pve.PveError as exc:
        raise _bad(exc) from exc
