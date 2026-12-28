# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.21.00.00
# Beschreibung: RIMPERIO - Familie: Plan an die Geräte geben, Minuten zählen, Wünsche des Kindes
# ==============================================================================
"""
``sync`` ist der eine Ort, an dem sich etwas ändert: Es rechnet den Plan eines
Kindes neu, vergleicht ihn mit dem zuletzt verteilten und stößt nur die Geräte
an, für die etwas anders ist. Es darf beliebig oft laufen.

Reihenfolge der Sperren: erst das Kind, nie danach noch ein Gerät. Was andere
Geräte betrifft, sammelt ``Effects`` - ausgelöst wird es nach dem commit.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import agentwake, background, fritzprobe, notify, tenancy
from ..database import async_session
from ..models import (Agent, FamilyChild, FamilyDevice, FamilyEvent, FamilyUsage, FritzDevice, MdmDevice, MdmDeviceApp,
                      MdmProfile)
from . import plan as plans
from . import policies

logger = logging.getLogger("rimperio.family.engine")

ALL = tenancy.ALL_TENANTS
TICK = 20                                   # Sekunden zwischen zwei Blicken auf die Uhr
KEEP_DAYS = 90
ASK_TODAY = timedelta(hours=12)             # so lange gilt ein Wunsch nach mehr Zeit
FRITZ_SERVICE = "urn:dslforum-org:service:X_AVM-DE_HostFilter:1"
FRITZ_RETRY, FRITZ_CHECK = timedelta(minutes=2), timedelta(minutes=15)
_pc_news: Set[int] = set()                  # PC-Agents, deren Plan neu ist
_fritz_running: Set[int] = set()
_fritz_again: Set[int] = set()              # kam dazu, während die Box schon angesprochen wurde


@dataclass
class Effects:
    """Was nach dem commit zu tun ist."""
    mdm: Set[int] = field(default_factory=set)
    pcs: Set[int] = field(default_factory=set)
    fritz: Set[int] = field(default_factory=set)

    def add(self, other: "Effects") -> "Effects":
        self.mdm |= other.mdm
        self.pcs |= other.pcs
        self.fritz |= other.fritz
        return self

    def fire(self) -> None:
        from ..mdm import engine as mdm_engine
        if self.mdm:
            mdm_engine.touch(self.mdm)
        for agent_id in self.pcs:
            _pc_news.add(agent_id)
            agentwake.notify(agent_id)
        _fritz_again.update(self.fritz & _fritz_running)
        for child_id in self.fritz - _fritz_running:
            _fritz_running.add(child_id)
            background.spawn(_fritz_work(child_id))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def rules_of(child: FamilyChild) -> Dict[str, Any]:
    return {**plans.DEFAULT_RULES, **(child.rules or {})}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:24]


# =============================================================================
# Lesen
# =============================================================================
async def lock(db: AsyncSession, child_id: int) -> Optional[FamilyChild]:
    return (await db.execute(select(FamilyChild).where(FamilyChild.id == child_id).with_for_update()
                             .execution_options(populate_existing=True, **ALL))).scalar_one_or_none()


async def devices(db: AsyncSession, child_id: int) -> List[FamilyDevice]:
    return list((await db.execute(select(FamilyDevice).where(FamilyDevice.child_id == child_id).order_by(FamilyDevice.id)
                                  .execution_options(**ALL))).scalars())


async def used(db: AsyncSession, child_id: int, day: str) -> Dict[int, int]:
    rows = await db.execute(select(FamilyUsage.device_id, FamilyUsage.minutes).where(
        FamilyUsage.child_id == child_id, FamilyUsage.day == day).execution_options(**ALL))
    return {device_id: minutes or 0 for device_id, minutes in rows}


async def current(db: AsyncSession, child: FamilyChild, now: Optional[datetime] = None):
    """(Plan, Urteil, Minuten je Gerät) - so, wie es gerade gilt."""
    now = now or now_utc()
    built = plans.build(rules_of(child), plans.tidy(child.state, child.timezone, now), child.timezone, now)
    minutes = await used(db, child.id, built["days"][0]["day"])
    return built, plans.verdict(built, int(now.timestamp()), sum(minutes.values())), minutes


async def ask_url(db: AsyncSession, child: FamilyChild) -> str:
    from ..mdm import org as orgs
    base = orgs.server_url(await orgs.find(db, child.tenant_id))
    return f"{base}/api/family/ask/{child.ask_token}" if base else ""


# =============================================================================
# Abgleich
# =============================================================================
async def sync(db: AsyncSession, child: FamilyChild, *, force: bool = False) -> Effects:
    """Ohne commit. Das Kind muss gesperrt sein (``lock``)."""
    now, effects, rules = now_utc(), Effects(), rules_of(child)
    state = plans.tidy(child.state, child.timezone, now)
    if state != child.state:
        child.state = state
    built, verdict, minutes = await current(db, child, now)
    linked, total, before = await devices(db, child.id), sum(minutes.values()), child.applied or {}
    url = await ask_url(db, child)
    flipped = before.get("mode") != verdict.mode or before.get("reason") != verdict.reason
    fresh = {"plan": _digest([built, child.name, url]), "rules": _digest([rules, url]), "mode": verdict.mode, "reason": verdict.reason,
             "devices": sorted(d.id for d in linked)}
    changed = force or any(fresh[k] != before.get(k) for k in ("plan", "rules", "devices"))
    for link in linked:
        # Minuten der ANDEREN Geräte: genau, wenn sich etwas entscheidet, sonst in groben Schritten.
        other = total - minutes.get(link.id, 0)
        known = int((link.state or {}).get("other") or 0)
        moved = link.kind != "fritz" and other != known and (flipped or abs(other - known) >= 5 or other < known)
        if moved:
            link.state = {**(link.state or {}), "other": other}
        if link.kind == "pc" and (changed or moved):
            effects.pcs.add(link.agent_id)
        elif link.kind == "mdm" and (changed or moved or flipped):
            effects.mdm.add(link.mdm_device_id)
        elif link.kind == "fritz" and (changed or flipped):
            effects.fritz.add(child.id)
    if changed or flipped:
        await _write_policies(db, child, linked, rules, verdict.mode, url)
    if fresh != before:
        child.applied = fresh
    await db.flush()
    return effects


async def _write_policies(db: AsyncSession, child: FamilyChild, linked: List[FamilyDevice], rules: Dict[str, Any], mode: str,
                          url: str) -> None:
    """Je System eine Richtlinie, die nur die Geräte dieses Kindes bekommen."""
    from ..mdm import commands, groups
    ids = [d.mdm_device_id for d in linked if d.kind == "mdm"]
    phones = list((await db.execute(select(MdmDevice).where(MdmDevice.id.in_(ids)).execution_options(**ALL))).scalars()) if ids else []
    known = dict(child.profiles or {})
    for world, content in (("apple", policies.apple(rules, mode, url)), ("android", policies.android(rules))):
        mine = [p.id for p in phones if commands.is_apple(p) == (world == "apple")]
        row = await db.get(MdmProfile, known[world]) if known.get(world) else None
        if row is None:
            if not mine:
                continue
            row = MdmProfile(tenant_id=child.tenant_id, uuid=str(uuid.uuid4()), platform=world, name=f"Familie: {child.name}"[:128],
                             version=1, priority=10, options={"family": child.id, "quarantine_keep": True}, content=content,
                             created_by="familie")
            db.add(row)
            await db.flush()
            known[world] = row.id
            child.profiles = known
        elif row.content != content or row.name != f"Familie: {child.name}"[:128]:
            row.content, row.version, row.name = content, (row.version or 1) + 1, f"Familie: {child.name}"[:128]
        await groups.set_assignments(db, child.tenant_id, "profile", row.id,
                                     [{"target": "device", "target_id": device_id} for device_id in mine])


async def drop_policies(db: AsyncSession, child: FamilyChild) -> None:
    from ..mdm import groups
    for profile_id in (child.profiles or {}).values():
        row = await db.get(MdmProfile, profile_id)
        if row is not None:
            await groups.set_assignments(db, child.tenant_id, "profile", row.id, [])
            await db.delete(row)
    child.profiles = {}


async def run(child_id: int, *, force: bool = False) -> None:
    async with async_session() as db:
        child = await lock(db, child_id)
        if child is None:
            return
        effects = await sync(db, child, force=force)
        await db.commit()
    effects.fire()


# =============================================================================
# Was die Geräte bekommen und melden
# =============================================================================
async def _payload(db: AsyncSession, child: FamilyChild, link: FamilyDevice) -> Dict[str, Any]:
    now, rules = now_utc(), rules_of(child)
    return {"name": child.name, "other": int((link.state or {}).get("other") or 0), "ask": await ask_url(db, child),
            "plan": plans.build(rules, plans.tidy(child.state, child.timezone, now), child.timezone, now),
            "always": rules["always"], "learning": rules["learning"], "limits": rules["app_limits"]}


async def link_of(db: AsyncSession, device_id: int) -> Optional[FamilyDevice]:
    return (await db.execute(select(FamilyDevice).where(FamilyDevice.mdm_device_id == device_id)
                             .execution_options(**ALL))).scalar_one_or_none()


async def join(db: AsyncSession, device: MdmDevice, child_id: Any) -> Effects:
    """Frisch registriertes Gerät gleich mit dem Kind aus der Einladung verbinden (ohne commit)."""
    child = await lock(db, int(child_id)) if child_id else None
    if child is None or child.tenant_id != device.tenant_id or await link_of(db, device.id) is not None:
        return Effects()
    db.add(FamilyDevice(child_id=child.id, kind="mdm", label="", mdm_device_id=device.id, state={}))
    await db.flush()
    await log(db, child, "Gerät verbunden", "Einladung", kind="device")
    return await sync(db, child)


async def for_android(db: AsyncSession, device: MdmDevice) -> Optional[Dict[str, Any]]:
    """Teil „family“ im Soll-Zustand - None, wenn das Gerät keinem Kind gehört."""
    link = await link_of(db, device.id)
    child = await db.get(FamilyChild, link.child_id) if link else None
    if child is None:
        return None
    out = await _payload(db, child, link)
    out["always"], out["learning"] = policies.ids(out["always"], android=True), policies.ids(out["learning"], android=True)
    if rules_of(child)["store"] == "ask":
        out["known"] = sorted((link.state or {}).get("known") or [])
    return out


async def _count(db: AsyncSession, child: FamilyChild, link: FamilyDevice, items: Any) -> None:
    """Gemeldete Minuten übernehmen. Ein Gerät zählt nur vorwärts und nur für die letzten Tage."""
    first = plans.today(child.timezone, now_utc())
    allowed = {(first - timedelta(days=n)).isoformat() for n in range(-1, 8)}
    for item in items[:10] if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("day") not in allowed:
            continue
        try:
            minutes = max(0, min(1440, int(item.get("minutes") or 0)))
            apps = {str(k)[:200]: max(0, min(1440, int(v))) for k, v in list((item.get("apps") or {}).items())[:200]}
        except (TypeError, ValueError, AttributeError):
            continue
        row = (await db.execute(select(FamilyUsage).where(FamilyUsage.device_id == link.id, FamilyUsage.day == item["day"])
                                .execution_options(**ALL))).scalar_one_or_none()
        if row is None:
            row = FamilyUsage(child_id=child.id, device_id=link.id, day=item["day"], minutes=0, apps={})
            db.add(row)
        row.minutes = max(row.minutes or 0, minutes)
        if apps:
            row.apps = {k: v for k, v in sorted(apps.items(), key=lambda e: -e[1])[:50] if v}
    await db.flush()


async def from_android(db: AsyncSession, device: MdmDevice, data: Any) -> Effects:
    """Meldung der Verwaltungs-App: {usage: [...], usage_access, error}. Ohne commit."""
    link = await link_of(db, device.id)
    child = await lock(db, link.child_id) if link else None
    if child is None:
        return Effects()
    if isinstance(data, dict):
        link.seen_at = datetime.utcnow()
        await _count(db, child, link, data.get("usage") or [])
        told = {"usage_access": bool(data.get("usage_access")), "error": str(data.get("error") or "")[:300]}
        if any((link.state or {}).get(k) != v for k, v in told.items()):
            link.state = {**(link.state or {}), **told}
    await _new_apps(db, child, link, device)
    return await sync(db, child)


async def _new_apps(db: AsyncSession, child: FamilyChild, link: FamilyDevice, device: MdmDevice) -> None:
    """Neue Apps: beim Verbinden gilt der Bestand, danach fragt jede neue nach."""
    if device.inventory_at is None:
        return
    rows = (await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id, MdmDeviceApp.installed.is_(True))
                             .execution_options(**ALL))).scalars().all()
    known, state = set((link.state or {}).get("known") or []), link.state or {}
    first = "known" not in state
    new = [r for r in rows if r.identifier not in known and not r.system]
    accept = {r.identifier for r in new if first or r.managed or rules_of(child)["store"] != "ask"}
    if accept or first:
        link.state = {**state, "known": sorted(known | accept)}
    waiting = [r for r in new if r.identifier not in accept]
    if not waiting:
        return
    asked = {(e.data or {}).get("app") for e in (await db.execute(select(FamilyEvent).where(
        FamilyEvent.child_id == child.id, FamilyEvent.kind == "app", FamilyEvent.status.in_(("open", "denied")))
        .execution_options(**ALL))).scalars()}
    for row in waiting:
        if row.identifier not in asked:
            await ask(db, child, "app", f"{child.name} möchte „{row.name}“ benutzen.",
                      {"app": row.identifier, "name": row.name, "device": link.id})


async def pc_links(db: AsyncSession, agent_id: int) -> List[FamilyDevice]:
    return list((await db.execute(select(FamilyDevice).where(FamilyDevice.agent_id == agent_id).order_by(FamilyDevice.id)
                                  .execution_options(**ALL))).scalars())


async def for_pc(db: AsyncSession, agent_id: int) -> Dict[str, Any]:
    out = []
    for link in await pc_links(db, agent_id):
        child = await db.get(FamilyChild, link.child_id)
        if child is not None:
            out.append({"user": link.os_user, **await _payload(db, child, link), "blocked": rules_of(child)["blocked"]})
    return {"users": out}


async def from_pc(db: AsyncSession, agent: Agent, data: Dict[str, Any]) -> Effects:
    """Meldung des RIMPERIO-Agents: {users: [Namen], usage: [{user, day, minutes, apps}], errors: {user: Text}}. Ohne commit."""
    effects = Effects()
    errors = data.get("errors") if isinstance(data.get("errors"), dict) else {}
    data = {k: v if isinstance(v, list) else [] for k, v in data.items()}
    names = sorted({str(u).strip()[:200] for u in (data.get("users") or [])[:100] if str(u).strip()})
    if names and names != ((agent.inventory or {}).get("family_users") or []):
        agent.inventory = {**(agent.inventory or {}), "family_users": names}
    usage = [u for u in (data.get("usage") or [])[:200] if isinstance(u, dict)]
    for link in await pc_links(db, agent.id):
        mine = [u for u in usage if str(u.get("user") or "").lower() == (link.os_user or "").lower()]
        child = await lock(db, link.child_id)
        if child is None:
            continue
        link.seen_at = datetime.utcnow()
        await _count(db, child, link, mine)
        error = next((str(v)[:300] for k, v in errors.items() if str(k).lower() == (link.os_user or "").lower()), "")
        if (link.state or {}).get("error", "") != error:
            link.state = {**(link.state or {}), "error": error}
        effects.add(await sync(db, child))
    return effects


def take_pc_news(agent_id: int) -> bool:
    """Hat sich für diesen PC etwas geändert? (Warte-Anfrage in app/routes/rmm.py)"""
    if agent_id in _pc_news:
        _pc_news.discard(agent_id)
        return True
    return False


# =============================================================================
# FRITZ!Box: Internet sperren
# =============================================================================
async def _fritz_work(child_id: int) -> None:
    tenancy.set_scope(None)
    try:
        async with async_session() as db:
            child = await db.get(FamilyChild, child_id)
            if child is None:
                return
            _, verdict, _ = await current(db, child)
            want = verdict.mode != "open"
            for link in await devices(db, child_id):
                if link.kind == "fritz":
                    await _fritz_set(db, link, want)
                    await db.commit()
    except Exception:
        logger.exception("FRITZ!Box-Sperre für Kind %s fehlgeschlagen", child_id)
    finally:
        _fritz_running.discard(child_id)
        if child_id in _fritz_again:
            _fritz_again.discard(child_id)
            Effects(fritz={child_id}).fire()


async def _fritz_set(db: AsyncSession, link: FamilyDevice, block: bool) -> None:
    """Sperrt oder öffnet das Internet. Die Box kennt Geräte hier nur nach ihrer Adresse - die kann wechseln."""
    box, state, now = await db.get(FritzDevice, link.fritz_id), dict(link.state or {}), datetime.utcnow()
    try:
        if box is None or not box.enabled:
            raise fritzprobe.FritzError("Die FRITZ!Box ist in RIMPERIO nicht mehr eingerichtet.")
        host = next((h for h in (box.state or {}).get("hosts") or [] if h.get("mac") == link.mac), None)
        if host is None or not host.get("ip"):
            raise fritzprobe.FritzError("Das Gerät steht nicht in der Liste der FRITZ!Box.")
        async with fritzprobe.opened(db, box) as session:
            old = state.get("ip")
            if old and old != host["ip"] and state.get("blocked"):      # unter der alten Adresse wieder freigeben
                await session.soap(FRITZ_SERVICE, "DisallowWANAccessByIP", {"NewIPv4Address": old, "NewDisallow": 0})
            await session.soap(FRITZ_SERVICE, "DisallowWANAccessByIP",
                               {"NewIPv4Address": host["ip"], "NewDisallow": int(block)})
        state.update(blocked=block, ip=host["ip"], error="")
        link.seen_at = now
    except fritzprobe.FritzError as exc:
        state["error"] = str(exc)[:300]
    state["tried"] = now.isoformat(timespec="seconds")
    link.state = state


async def _fritz_due(db: AsyncSession) -> Set[int]:
    """Kinder, bei denen die Box noch nicht tut, was sie soll - oder das Gerät eine neue Adresse hat."""
    due: Set[int] = set()
    rows = (await db.execute(select(FamilyDevice, FamilyChild, FritzDevice).join(FamilyChild, FamilyChild.id == FamilyDevice.child_id)
                             .join(FritzDevice, FritzDevice.id == FamilyDevice.fritz_id).where(FamilyDevice.kind == "fritz")
                             .execution_options(**ALL))).all()
    for link, child, box in rows:
        state = link.state or {}
        tried = datetime.fromisoformat(state["tried"]) if state.get("tried") else datetime.min
        want = (child.applied or {}).get("mode", "open") != "open"
        host = next((h for h in (box.state or {}).get("hosts") or [] if h.get("mac") == link.mac), {})
        wrong = bool(state.get("error")) or bool(state.get("blocked")) != want or (host.get("ip") and host["ip"] != state.get("ip"))
        if datetime.utcnow() - tried > (FRITZ_RETRY if wrong else FRITZ_CHECK):
            due.add(child.id)
    return due


async def release_fritz(db: AsyncSession, link: FamilyDevice) -> None:
    """Vor dem Entfernen: Internet wieder freigeben (sonst bliebe die Sperre in der Box stehen)."""
    if link.kind == "fritz" and (link.state or {}).get("blocked") and await db.get(FritzDevice, link.fritz_id):
        await _fritz_set(db, link, False)


# =============================================================================
# Wünsche und Verlauf
# =============================================================================
async def log(db: AsyncSession, child: FamilyChild, text: str, actor: str = "", kind: str = "action") -> None:
    db.add(FamilyEvent(child_id=child.id, kind=kind, status="info", text=text[:500], data={}, actor=actor))


async def ask(db: AsyncSession, child: FamilyChild, kind: str, text: str, data: Dict[str, Any]) -> FamilyEvent:
    """Wunsch des Kindes eintragen und die Eltern benachrichtigen. Ohne commit."""
    row = FamilyEvent(child_id=child.id, kind=kind, status="open", text=text[:500], data=data, actor=child.name)
    db.add(row)
    await db.flush()
    await notify.push(db, category="family", title=text[:200], body=str(data.get("note") or ""), link=f"/family/{child.id}",
                      action="family_request", data={"child_id": child.id, "event_id": row.id}, commit=False, tenant_id=child.tenant_id)
    return row


async def last_time(db: AsyncSession, child_id: int) -> Optional[FamilyEvent]:
    """Der letzte Wunsch nach mehr Zeit von heute."""
    return (await db.execute(select(FamilyEvent).where(FamilyEvent.child_id == child_id, FamilyEvent.kind == "time",
                                                       FamilyEvent.created_at > datetime.utcnow() - ASK_TODAY)
                             .order_by(FamilyEvent.id.desc()).limit(1).execution_options(**ALL))).scalar_one_or_none()


async def ask_time(db: AsyncSession, child: FamilyChild, minutes: int, note: str = "") -> FamilyEvent:
    """Mehr Zeit erbitten. Eine offene Frage genügt. Ohne commit; das Kind muss gesperrt sein."""
    last = await last_time(db, child.id)
    if last is not None and last.status == "open":
        return last
    return await ask(db, child, "time", f"{child.name} möchte {minutes} Minuten mehr.", {"minutes": minutes, "note": note.strip()[:200]})


async def decide(db: AsyncSession, child: FamilyChild, event: FamilyEvent, approve: bool, actor: str, minutes: int = 0) -> Effects:
    """Wunsch beantworten. Ohne commit; das Kind muss gesperrt sein. Wirft ValueError mit Klartext."""
    if event.status not in ("open", "denied") or event.status == "denied" and event.kind != "app":
        raise ValueError("Dieser Wunsch ist schon beantwortet.")
    data = dict(event.data or {})
    if approve and event.kind == "time":
        minutes = minutes or int(data.get("minutes") or 30)
        _, _, spent = await current(db, child)
        child.state = plans.act(child.state or {}, "extra", now=now_utc(), tz=child.timezone, rules=rules_of(child),
                                used=sum(spent.values()), minutes=minutes)
        data["given"] = minutes
    elif approve and event.kind == "app":
        for link in await devices(db, child.id):
            if link.kind == "mdm":
                link.state = {**(link.state or {}), "known": sorted({*((link.state or {}).get("known") or []), data.get("app")})}
    event.status, event.data, event.actor, event.decided_at = "approved" if approve else "denied", data, actor, datetime.utcnow()
    await notify.resolve(db, action="family_request", match={"event_id": event.id}, commit=False)
    return await sync(db, child, force=event.kind == "app")


# =============================================================================
# Im Hintergrund
# =============================================================================
async def _expire(db: AsyncSession) -> None:
    """Wünsche nach mehr Zeit gelten nur am selben Tag; alte Einträge löschen."""
    now = datetime.utcnow()
    rows = (await db.execute(select(FamilyEvent).where(FamilyEvent.kind == "time", FamilyEvent.status == "open",
                                                       FamilyEvent.created_at < now - ASK_TODAY)
                             .execution_options(**ALL))).scalars().all()
    for row in rows:
        row.status, row.decided_at = "expired", now
        await notify.resolve(db, action="family_request", match={"event_id": row.id}, commit=False)
    await db.execute(delete(FamilyEvent).where(FamilyEvent.created_at < now - timedelta(days=KEEP_DAYS), FamilyEvent.status != "denied")
                     .execution_options(**ALL))
    await db.execute(delete(FamilyUsage).where(FamilyUsage.day < (now - timedelta(days=KEEP_DAYS)).date().isoformat())
                     .execution_options(**ALL))
    await db.commit()


async def tick() -> None:
    async with async_session() as db:
        ids = list((await db.execute(select(FamilyChild.id).execution_options(**ALL))).scalars())
        due = await _fritz_due(db) if ids else set()
    for child_id in ids:
        try:
            await run(child_id)
        except Exception:
            logger.exception("Abgleich für Kind %s fehlgeschlagen", child_id)
    Effects(fritz=due).fire()


async def loop() -> None:
    from .. import modules
    tenancy.set_scope(None)
    rounds = 0
    while True:
        await modules.wait_active("mdm")
        await asyncio.sleep(TICK)
        try:
            await tick()
            if rounds % 90 == 0:
                async with async_session() as db:
                    await _expire(db)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Familien-Abgleich fehlgeschlagen")
        rounds += 1


def new_token() -> str:
    return secrets.token_urlsafe(24)


async def open_requests(db: AsyncSession, child_ids: List[int]) -> Dict[int, int]:
    rows = await db.execute(select(FamilyEvent.child_id, func.count()).where(
        FamilyEvent.child_id.in_(child_ids or [0]), FamilyEvent.status == "open").group_by(FamilyEvent.child_id))
    return dict(rows.all())
