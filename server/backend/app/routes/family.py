# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: Schnittstelle für Eltern, Administration und die Seite des Kindes
# ==============================================================================
"""
Rechte: Kinder anlegen und Geräte verbinden darf ein Admin. Alles Tägliche -
Regeln, Pause, Extrazeit, Wünsche - dürfen auch eingetragene Eltern. Wer nicht
beim Kind eingetragen ist, sieht es nicht; auch nicht seine Nutzungszeiten.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, tenancy
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..family import engine, page, plan
from ..limiter import limiter
from ..mdm import alerting, commands
from ..mdm import org as orgs
from ..mdm.pages import CSP, message
from ..models import (Agent, FamilyChild, FamilyDevice, FamilyEvent, FamilyUsage, FritzDevice, MdmDevice, MdmDeviceApp, User)

router = APIRouter(prefix="/api/family", tags=["Familie"])
MINUTES = Field(default=0, ge=0, le=1440)
PC_WINDOW = timedelta(minutes=5)


class ChildIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    color: str = Field(default="", max_length=16, pattern="^[a-z]*$")
    timezone: str = Field(default="Europe/Berlin", max_length=64)
    guardians: List[int] = Field(default_factory=list, max_length=20)


class RulesIn(BaseModel):
    rules: Dict[str, Any]


class ActionIn(BaseModel):
    do: str = Field(max_length=16)
    minutes: int = MINUTES
    until: str = Field(default="", max_length=10)


class DeviceIn(BaseModel):
    kind: str = Field(pattern="^(mdm|pc|fritz)$")
    id: int
    user: str = Field(default="", max_length=200)
    mac: str = Field(default="", max_length=17)
    label: str = Field(default="", max_length=200)


class DecisionIn(BaseModel):
    approve: bool
    minutes: int = MINUTES


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def _allowed(child: Optional[FamilyChild], user: User) -> bool:
    return child is not None and (user.role == "admin" or user.id in (child.guardians or []))


async def _child(db: AsyncSession, child_id: int, user: User, *, lock: bool = False) -> FamilyChild:
    query = select(FamilyChild).where(FamilyChild.id == child_id)
    child = (await db.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    if not _allowed(child, user):
        raise HTTPException(status_code=404, detail="Kind nicht gefunden")
    return child


async def _finish(db: AsyncSession, effects: engine.Effects) -> None:
    await db.commit()
    effects.fire()


def _log(user: User, event: str, text: str) -> None:
    journal.fire(category="family", event=event, actor=user.username, message=text[:500])


# =============================================================================
# Darstellung
# =============================================================================
def _verdict(verdict: plan.Verdict) -> Dict[str, Any]:
    return {"mode": verdict.mode, "reason": verdict.reason, "until": verdict.until, "left": verdict.left}


async def _device_rows(db: AsyncSession, child: FamilyChild, minutes: Dict[int, int]) -> List[Dict[str, Any]]:
    out, now = [], datetime.utcnow()
    for link in await engine.devices(db, child.id):
        state, row = link.state or {}, {"id": link.id, "kind": link.kind, "label": link.label, "minutes": minutes.get(link.id, 0),
                                        "seen_at": link.seen_at.isoformat() + "Z" if link.seen_at else None, "problem": "", "hint": ""}
        if link.kind == "mdm":
            device = await db.get(MdmDevice, link.mdm_device_id)
            row.update(target=link.mdm_device_id, name=alerting.device_name(device), platform=device.platform)
            row["seen_at"] = device.last_seen_at.isoformat() + "Z" if device.last_seen_at else None
            if device.status != "enrolled":
                row["problem"] = "Wird nicht mehr verwaltet – die Regeln wirken nicht."
            elif commands.is_apple(device):
                row["hint"] = "Zeiten und Pause wirken, sobald das Gerät Netz hat. Minuten zählt Apple nicht mit."
                if not device.supervised:
                    row["problem"] = "Nicht betreut: Zeiten, Pause und App-Sperren wirken hier nicht. Dafür muss das Gerät über den " \
                                     "Apple Configurator oder Apple Business neu eingerichtet werden."
            elif device.channel != "owner":
                row["problem"] = "Nur ein Arbeitsprofil: Die Regeln wirken nicht auf das ganze Gerät."
            elif link.seen_at is None:
                row["problem"] = "Noch nicht bestätigt. Zeiten und Pause brauchen „RIMPERIO Verwaltung“ ab Version 1.1.0 auf dem Gerät."
            elif engine.rules_of(child)["app_limits"] and state.get("usage_access") is False:
                row["problem"] = "Für die Zeit je App fehlt der „Nutzungsdatenzugriff“ – am Gerät in RIMPERIO Verwaltung einschalten."
            row["problem"] = row["problem"] or state.get("error") or ""
        elif link.kind == "pc":
            agent = await db.get(Agent, link.agent_id)
            row.update(target=link.agent_id, name=f"{agent.hostname if agent else '?'} · {link.os_user}", platform=(agent and agent.platform) or "pc")
            if agent is None:
                row["problem"] = "Diesen Rechner gibt es in RIMPERIO nicht mehr."
            elif link.seen_at is None:
                row["problem"] = "Der Agent auf diesem PC hat noch nicht geantwortet – er braucht Version 0.67.0."
        else:
            box = await db.get(FritzDevice, link.fritz_id)
            host = next((h for h in ((box.state if box else None) or {}).get("hosts") or [] if h.get("mac") == link.mac), {})
            row.update(target=link.fritz_id, name=host.get("name") or link.mac, platform="fritz", hint=f"Internet über {box.name}" if box else "",
                       blocked=bool(state.get("blocked")), problem=(state.get("error") or "") if box else "Diese FRITZ!Box gibt es in RIMPERIO nicht mehr.")
        row["online"] = bool(link.seen_at and now - link.seen_at < PC_WINDOW) if link.kind == "pc" else None
        out.append(row)
    return out


async def _card(db: AsyncSession, child: FamilyChild, open_requests: int) -> Dict[str, Any]:
    now = engine.now_utc()
    built, verdict, minutes = await engine.current(db, child, now)
    return {"id": child.id, "name": child.name, "color": child.color or "", "now": _verdict(verdict), "used": sum(minutes.values()),
            "limit": built["days"][0]["limit"], "requests": open_requests, "devices": await _device_rows(db, child, minutes),
            "holiday_until": plan.tidy(child.state, child.timezone, now)["holiday_until"]}


def _event(row: FamilyEvent, name: str = "") -> Dict[str, Any]:
    return {"id": row.id, "child_id": row.child_id, "child": name, "kind": row.kind, "status": row.status, "text": row.text,
            "data": row.data or {}, "actor": row.actor or "", "created_at": row.created_at.isoformat() + "Z",
            "decided_at": row.decided_at.isoformat() + "Z" if row.decided_at else None}


async def _detail(db: AsyncSession, child: FamilyChild) -> Dict[str, Any]:
    open_requests = (await engine.open_requests(db, [child.id])).get(child.id, 0)
    return {**await _card(db, child, open_requests), "rules": engine.rules_of(child), "timezone": child.timezone,
            "guardians": child.guardians or [], "ask_url": await engine.ask_url(db, child)}


# =============================================================================
# Kinder
# =============================================================================
async def _mine(db: AsyncSession, user: User) -> List[FamilyChild]:
    return [c for c in (await db.execute(select(FamilyChild).order_by(FamilyChild.name))).scalars() if _allowed(c, user)]


@router.get("")
async def overview(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    children = await _mine(db, user)
    counts = await engine.open_requests(db, [c.id for c in children])
    org = await orgs.find(db, orgs.current_tenant())
    return {"children": [await _card(db, c, counts.get(c.id, 0)) for c in children], "mode": orgs.settings(org)["mode"],
            "address": bool(orgs.server_url(org)), "can_manage": user.role == "admin"}


async def _check_child(db: AsyncSession, data: ChildIn) -> None:
    if str(plan.zone(data.timezone)) != data.timezone:
        raise HTTPException(status_code=400, detail="Diese Zeitzone gibt es nicht.")
    if data.guardians:
        found = set((await db.execute(select(User.id).where(User.id.in_(data.guardians)))).scalars())
        if set(data.guardians) - found:
            raise HTTPException(status_code=400, detail="Einen der Eltern gibt es nicht als Benutzer.")


@router.post("/children")
async def create(data: ChildIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    await _check_child(db, data)
    child = FamilyChild(tenant_id=orgs.current_tenant(), name=data.name.strip(), color=data.color, timezone=data.timezone,
                        guardians=data.guardians, rules=plan.clean_rules({}), state={}, applied={}, profiles={}, ask_token=engine.new_token())
    db.add(child)
    await db.commit()
    _log(admin, "child.created", f"Kind „{child.name}“ angelegt")
    return await _detail(db, child)


@router.get("/children/{child_id}")
async def detail(child_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await _detail(db, await _child(db, child_id, user))


@router.put("/children/{child_id}")
async def update(child_id: int, data: ChildIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    child = await _child(db, child_id, admin, lock=True)
    await _check_child(db, data)
    child.name, child.color, child.timezone, child.guardians = data.name.strip(), data.color, data.timezone, data.guardians
    await _finish(db, await engine.sync(db, child))
    return await _detail(db, child)


@router.delete("/children/{child_id}")
async def remove(child_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    child = await _child(db, child_id, admin, lock=True)
    effects, name = await _unlink(db, await engine.devices(db, child.id)), child.name
    await engine.drop_policies(db, child)
    await db.delete(child)
    await _finish(db, effects)
    _log(admin, "child.deleted", f"Kind „{name}“ mit Regeln und Nutzungszeiten gelöscht")
    return {"ok": True}


@router.put("/children/{child_id}/rules")
async def put_rules(child_id: int, data: RulesIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    child = await _child(db, child_id, user, lock=True)
    try:
        child.rules = plan.clean_rules(data.rules, child.rules)
    except ValueError as exc:
        raise _bad(exc) from exc
    await engine.log(db, child, "Regeln geändert", user.username)
    await _finish(db, await engine.sync(db, child))
    _log(user, "rules", f"Regeln für „{child.name}“ geändert")
    return await _detail(db, child)


ACTIONS = {"pause": "Pause", "resume": "Pause, Freigabe und Lernzeit beendet", "free": "Freigegeben", "learning": "Lernzeit",
           "extra": "Extrazeit", "holiday": "Ferien"}


async def _act(db: AsyncSession, child: FamilyChild, data: ActionIn, user: User) -> engine.Effects:
    _, _, minutes = await engine.current(db, child)
    try:
        child.state = plan.act(child.state or {}, data.do, now=engine.now_utc(), tz=child.timezone, rules=engine.rules_of(child),
                               used=sum(minutes.values()), minutes=data.minutes, until=data.until)
    except ValueError as exc:
        raise _bad(exc) from exc
    text = ACTIONS[data.do] + (f": {data.minutes} Minuten" if data.minutes else f" bis {data.until}" if data.until else "")
    await engine.log(db, child, text, user.username)
    _log(user, data.do, f"{child.name} – {text}")
    return await engine.sync(db, child)


@router.post("/children/{child_id}/action")
async def action(child_id: int, data: ActionIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    child = await _child(db, child_id, user, lock=True)
    await _finish(db, await _act(db, child, data, user))
    return await _detail(db, child)


@router.post("/action")
async def action_all(data: ActionIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Für alle Kinder auf einmal - „Essen ist fertig“."""
    effects = engine.Effects()
    for child in sorted(await _mine(db, user), key=lambda c: c.id):
        child = await _child(db, child.id, user, lock=True)
        effects.add(await _act(db, child, data, user))
    await _finish(db, effects)
    return await overview(db, user)


# =============================================================================
# Geräte
# =============================================================================
@router.get("/options")
async def options(db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Was sich verbinden lässt und wer Eltern sein kann."""
    taken = (await db.execute(select(FamilyDevice))).scalars().all()
    phones = {d.mdm_device_id for d in taken if d.kind == "mdm"}
    seats = {(d.agent_id, (d.os_user or "").lower()) for d in taken if d.kind == "pc"}
    macs = {(d.fritz_id, d.mac) for d in taken if d.kind == "fritz"}
    out: Dict[str, Any] = {"mdm": [], "pc": [], "fritz": []}
    for d in (await db.execute(select(MdmDevice).where(MdmDevice.status == "enrolled").order_by(MdmDevice.name))).scalars():
        if d.id not in phones:
            good = d.supervised if commands.is_apple(d) else d.channel == "owner"
            out["mdm"].append({"id": d.id, "name": alerting.device_name(d), "person": d.user_name or "", "full": bool(good)})
    for a in (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)).order_by(Agent.hostname))).scalars():
        users = [u for u in (a.inventory or {}).get("family_users") or [] if (a.id, u.lower()) not in seats]
        out["pc"].append({"id": a.id, "name": a.hostname, "users": users, "ready": "family_users" in (a.inventory or {})})
    for box in (await db.execute(select(FritzDevice).order_by(FritzDevice.name))).scalars():
        for h in (box.state or {}).get("hosts") or []:
            if h.get("mac") and (box.id, h["mac"]) not in macs:
                out["fritz"].append({"id": box.id, "box": box.name, "mac": h["mac"], "name": h.get("name") or h["mac"], "active": h.get("active")})
    out["users"] = [{"id": u.id, "name": u.username} for u in
                    (await db.execute(select(User).where(User.is_active.is_(True)).order_by(User.username))).scalars()]
    return out


@router.post("/children/{child_id}/devices")
async def add_device(child_id: int, data: DeviceIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    child = await _child(db, child_id, admin, lock=True)
    model, what = {"mdm": (MdmDevice, "Gerät"), "pc": (Agent, "Rechner"), "fritz": (FritzDevice, "FRITZ!Box")}[data.kind]
    if (await db.execute(select(model.id).where(model.id == data.id))).first() is None:
        raise HTTPException(status_code=404, detail=f"{what} nicht gefunden")
    link = FamilyDevice(child_id=child.id, kind=data.kind, label=data.label.strip(), state={})
    if data.kind == "mdm":
        link.mdm_device_id = data.id
    elif data.kind == "pc":
        if not data.user.strip():
            raise HTTPException(status_code=400, detail="Bitte angeben, mit welchem Benutzer sich das Kind anmeldet.")
        link.agent_id, link.os_user = data.id, data.user.strip()
    else:
        mac = data.mac.strip().lower().replace("-", ":")
        box = await db.get(FritzDevice, data.id)
        if mac not in [h.get("mac") for h in (box.state or {}).get("hosts") or []]:
            raise HTTPException(status_code=400, detail="Dieses Gerät kennt die FRITZ!Box nicht.")
        link.fritz_id, link.mac = data.id, mac
    db.add(link)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Dieses Gerät gehört schon zu einem Kind.") from exc
    await engine.log(db, child, "Gerät verbunden", admin.username, kind="device")
    await _finish(db, await engine.sync(db, child))
    return await _detail(db, child)


async def _unlink(db: AsyncSession, links: List[FamilyDevice]) -> engine.Effects:
    """Verbindungen lösen und alles freigeben. Ohne commit."""
    effects = engine.Effects()
    for link in links:
        await engine.release_fritz(db, link)
        if link.kind == "fritz" and (link.state or {}).get("blocked") and await db.get(FritzDevice, link.fritz_id):
            raise HTTPException(status_code=409, detail="Die FRITZ!Box antwortet nicht. Das Internet dieses Geräts bliebe gesperrt – bitte "
                                                        f"später noch einmal versuchen. ({(link.state or {}).get('error') or ''})")
        if link.kind == "mdm":
            effects.mdm.add(link.mdm_device_id)
        elif link.kind == "pc":
            effects.pcs.add(link.agent_id)
        await db.delete(link)
    await db.flush()
    return effects


@router.delete("/children/{child_id}/devices/{link_id}")
async def remove_device(child_id: int, link_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    child = await _child(db, child_id, admin, lock=True)
    link = next((d for d in await engine.devices(db, child.id) if d.id == link_id), None)
    if link is None:
        raise HTTPException(status_code=404, detail="Gerät nicht gefunden")
    effects = await _unlink(db, [link])
    await engine.log(db, child, "Gerät entfernt", admin.username, kind="device")
    await _finish(db, effects.add(await engine.sync(db, child)))
    return await _detail(db, child)


# =============================================================================
# Nutzung, Apps, Wünsche
# =============================================================================
@router.get("/children/{child_id}/usage")
async def usage(child_id: int, days: int = 14, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    child = await _child(db, child_id, user)
    today, names = plan.today(child.timezone, engine.now_utc()), {}
    keys = [(today - timedelta(days=n)).isoformat() for n in range(max(1, min(days, 90)))][::-1]
    totals: Dict[str, int] = dict.fromkeys(keys, 0)
    apps: Dict[str, int] = {}
    for row in (await db.execute(select(FamilyUsage).where(FamilyUsage.child_id == child.id, FamilyUsage.day >= keys[0]))).scalars():
        if row.day in totals:
            totals[row.day] += row.minutes or 0
        for name, minutes in (row.apps or {}).items():
            apps[name] = apps.get(name, 0) + minutes
    if apps:
        names = dict((await db.execute(select(MdmDeviceApp.identifier, MdmDeviceApp.name)
                                       .where(MdmDeviceApp.identifier.in_(list(apps))))).all())
    top = sorted(apps.items(), key=lambda e: -e[1])[:15]
    return {"days": [{"day": k, "minutes": v} for k, v in totals.items()],
            "apps": [{"id": k, "name": names.get(k) or k, "minutes": v} for k, v in top]}


@router.get("/children/{child_id}/apps")
async def known_apps(child_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Apps und Programme, die es auf den Geräten des Kindes gibt - zum Auswählen in den Regeln."""
    child = await _child(db, child_id, user)
    ids = [d.mdm_device_id for d in await engine.devices(db, child.id) if d.kind == "mdm"]
    found: Dict[str, str] = {}
    if ids:
        for row in (await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id.in_(ids), MdmDeviceApp.installed.is_(True)))).scalars():
            found[row.identifier] = row.name or row.identifier
    for row in (await db.execute(select(FamilyUsage).where(FamilyUsage.child_id == child.id))).scalars():
        for name in row.apps or {}:
            found.setdefault(name, name)
    return [{"id": k, "name": v} for k, v in sorted(found.items(), key=lambda e: e[1].lower())]


@router.get("/children/{child_id}/events")
async def events(child_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    child = await _child(db, child_id, user)
    rows = (await db.execute(select(FamilyEvent).where(FamilyEvent.child_id == child.id).order_by(FamilyEvent.id.desc()).limit(100))).scalars()
    return [_event(r, child.name) for r in rows]


@router.get("/requests")
async def requests(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    children = {c.id: c.name for c in await _mine(db, user)}
    rows = (await db.execute(select(FamilyEvent).where(FamilyEvent.child_id.in_(list(children) or [0]), FamilyEvent.status == "open")
                             .order_by(FamilyEvent.id))).scalars()
    return [_event(r, children[r.child_id]) for r in rows]


@router.post("/requests/{event_id}")
async def decide(event_id: int, data: DecisionIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    event = (await db.execute(select(FamilyEvent).where(FamilyEvent.id == event_id))).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail="Wunsch nicht gefunden")
    child = await _child(db, event.child_id, user, lock=True)
    await db.refresh(event)                 # vielleicht war der andere Elternteil schneller
    try:
        effects = await engine.decide(db, child, event, data.approve, user.username, data.minutes)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await _finish(db, effects)
    _log(user, "request", f"{child.name}: „{event.text}“ {'erlaubt' if data.approve else 'abgelehnt'}")
    return _event(event, child.name)


# =============================================================================
# Seite des Kindes (ohne Anmeldung, geschützt durch die Adresse)
# =============================================================================
HEADERS = {"Content-Security-Policy": CSP, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}


async def _by_token(db: AsyncSession, token: str) -> Optional[FamilyChild]:
    return (await db.execute(select(FamilyChild).where(FamilyChild.ask_token == token)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none() if token else None


async def _last(db: AsyncSession, child: FamilyChild) -> Optional[FamilyEvent]:
    since = datetime.utcnow() - timedelta(hours=12)
    return (await db.execute(select(FamilyEvent).where(FamilyEvent.child_id == child.id, FamilyEvent.kind == "time",
                                                       FamilyEvent.created_at > since).order_by(FamilyEvent.id.desc()).limit(1)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


async def _page(db: AsyncSession, token: str, note: str = "", minutes: int = 0) -> HTMLResponse:
    child = await _by_token(db, token)
    if child is None:
        return HTMLResponse(message("Diese Seite gibt es nicht", "Der Link ist falsch oder nicht mehr gültig."), status_code=404, headers=HEADERS)
    last = await _last(db, child)
    sent = bool(minutes) and (last is None or last.status != "open")
    if sent:
        text = f"{child.name} möchte {minutes} Minuten mehr."
        last = await engine.ask(db, child, "time", text, {"minutes": minutes, "note": note.strip()[:200]})
        await db.commit()
    now = engine.now_utc()
    _, verdict, _ = await engine.current(db, child, now)
    return HTMLResponse(page.ask(child, verdict, now, last, sent), headers=HEADERS)


@router.get("/ask/{token}", include_in_schema=False)
@limiter.limit("60/minute")
async def ask_page(token: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await _page(db, token)


@router.post("/ask/{token}", include_in_schema=False)
@limiter.limit("10/minute")
async def ask_more(token: str, request: Request, minutes: int = Form(ge=1, le=240), note: str = Form(default="", max_length=200),
                   db: AsyncSession = Depends(get_db)):
    return await _page(db, token, note, minutes)
