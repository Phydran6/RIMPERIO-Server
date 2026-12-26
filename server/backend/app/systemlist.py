# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Systemliste je Geraet: erkennen, einmal bestaetigen, pruefen
# ==============================================================================
"""
**Systemliste** - was alles auf einem Geraet laeuft und nach einem Update
wieder laufen muss.

1. *Erkennen*: Der Agent liefert ein Gesundheitsbild (``health_snapshot``):
   laufende Dienste, laufende Container. Ist das Geraet ein Proxmox-Knoten,
   kommen die laufenden VMs und LXC-Container auf diesem Knoten dazu (aus der
   Proxmox-Anbindung). Daraus wird die Liste.
   Jeder Eintrag bekommt einen Vorschlag, ob er wichtig ist (svcrating.py:
   feste Regeln, fuer Unbekanntes die KI).
2. *Bestaetigen*: Ein Administrator sieht die Liste, nimmt auf Wunsch einzelne
   Eintraege heraus und bestaetigt sie **einmal**. Erst danach darf das Geraet
   Updates bekommen (Vorauswahl: die wichtigen) - geplante, sofortige und von Hand angestossene
   (patchmgmt.install_now, _window_run, _urgent_run).
3. *Pruefen*: Nach dem Update (Stufe ``verifying``) und noch einmal **bevor
   die Sicherung des Laufs geloescht wird**, muss jedes bestaetigte System
   laufen. Fehlt eines, bleibt die Sicherung, und es kommt eine Meldung.

Ein- und abschaltbar je Richtlinie unter ``systems``
(``require_confirmation``, ``check_before_delete``).
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import agentwake, ai, journal, notify, pve, svcrating
from .models import Agent, Command, Notification, PveHost, SystemList

logger = logging.getLogger("rimperio.systemlist")

KINDS = ("service", "container", "guest")
KIND_LABEL = {"service": "Dienst", "container": "Container", "guest": "Proxmox-Gast"}

# Wie lange auf das Gesundheitsbild warten, bevor die Erkennung als
# fehlgeschlagen gilt (der Agent kann offline sein).
DETECT_TIMEOUT = timedelta(hours=2)
# Ein Bild, das juenger ist, zaehlt fuer das Loeschen von Hand als aktuell.
CHECK_FRESH = timedelta(minutes=30)
NOTIFY_ACTION = "confirm_systems"
LINK = "/rmm/patches?tab=systems"


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _short(name: str) -> str:
    return (name or "").split(".")[0].strip().lower()


def _key(entry: dict) -> Tuple[str, str]:
    return str(entry.get("kind") or ""), str(entry.get("name") or "")


def _id(entry: dict) -> str:
    return "|".join(_key(entry))


def _windows(agent: Agent) -> bool:
    return (agent.platform or "").lower().startswith("win")


# -----------------------------------------------------------------------------
# Einstufen
# -----------------------------------------------------------------------------
def rate(sl: Optional[SystemList], entry: dict, windows: bool) -> dict:
    """Ist der Eintrag wichtig? {important, source, reason, suggested}.

    Was bei einer Bestaetigung entschieden wurde (``seen``), gilt. Listen von vor
    0.73.0 haben kein ``seen``: dort war alles vorausgewaehlt, darum nehmen die
    Regeln nachtraeglich heraus, was nicht wichtig ist."""
    rating = (sl.rating if sl is not None else None) or {}
    tip = svcrating.suggest(entry, windows, rating.get("ai"))
    out = {**tip, "suggested": tip["important"]}
    if sl is None or not sl.confirmed_at and "seen" not in rating:
        return out
    chosen = any(_key(e) == _key(entry) for e in (sl.confirmed or []))
    if "seen" not in rating:
        out["important"] = chosen and tip["important"]
    elif _id(entry) in rating["seen"] and chosen != tip["important"]:
        out.update(important=chosen, source="manual", reason="von Hand eingestellt")
    return out


def confirmed_systems(sl: SystemList, windows: bool) -> List[dict]:
    """Die bestaetigten Eintraege, die geprueft werden."""
    return [e for e in (sl.confirmed or []) if rate(sl, e, windows)["important"]]


async def unimportant(db: AsyncSession, agent: Agent, names: List[str]) -> Tuple[set, set]:
    """Dienste, die nach dem Update stehen duerfen, und davon die, die auch
    fehlschlagen duerfen (Sitzungen und von Hand abgewaehlte)."""
    sl, windows = await get(db, agent), _windows(agent)
    rated = {n: rate(sl, {"kind": "service", "name": n}, windows) for n in names}
    optional = {n for n, r in rated.items() if not r["important"]}
    return optional, {n for n in optional
                      if rated[n]["source"] == "manual" or svcrating.group(n, windows) == "short"}


AI_BATCH = 80
AI_RETRY = timedelta(hours=6)


def _ask_ai_about(sl: SystemList, windows: bool) -> List[str]:
    rating = sl.rating or {}
    done, seen = rating.get("ai") or {}, set(rating.get("seen") or [])
    names = {e["name"] for e in [*(sl.detected or []), *(sl.confirmed or [])]
             if e.get("kind") == "service" and _id(e) not in seen}
    return sorted(n for n in names if n not in done and svcrating.group(n, windows) == "unknown")[:AI_BATCH]


async def rate_unknown(db: AsyncSession) -> bool:
    """Unbekannte Dienste von der KI einstufen lassen - je Takt ein Rechner. Es
    gehen nur Dienstnamen und das Betriebssystem hinaus. Ohne KI bleiben sie wichtig."""
    from .patchmgmt import policy_for
    config = None
    now = datetime.utcnow()
    for sl in (await db.execute(select(SystemList).where(SystemList.detected_at.is_not(None)))).scalars().all():
        rating = dict(sl.rating or {})
        if rating.get("ai_next", "") > _iso(now):
            continue
        agent = await db.get(Agent, sl.agent_id)
        names = _ask_ai_about(sl, _windows(agent)) if agent is not None else []
        if not names:
            continue
        _, settings = await policy_for(db, agent)
        if (settings.get("ai") or {}).get("mode") == "off":
            continue
        config = config or await ai.load_config(db)
        if not ai.available(config, "patch_assess"):
            return False
        try:
            answer = await ai.ask_text(config, svcrating.SYSTEM, f"Betriebssystem: {agent.os or agent.platform}\n"
                                       "Dienste:\n" + "\n".join(names), area="patch_assess")
            found = svcrating.read_answer(ai.parse_json_answer(answer.get("answer", "")), names)
        except Exception as exc:
            logger.warning("KI-Einstufung der Dienste auf %s: %s", agent.hostname, exc)
            sl.rating = {**rating, "ai_error": str(exc)[:300], "ai_next": _iso(now + AI_RETRY)}
            return False
        rating.pop("ai_error", None)
        rating.pop("ai_next", None)
        sl.rating = {**rating, "ai": {**(rating.get("ai") or {}), **found}, "ai_at": _iso(datetime.utcnow())}
        off = [n for n in names if not found[n]["important"]]
        journal.fire(category="rmm", event="systems.rate", actor="KI", target=agent.hostname,
                     message=f"KI: {len(names)} Dienst(e) auf {agent.hostname} eingestuft, {len(off)} nicht wichtig.",
                     detail={"unimportant": off})
        return True
    return False


# -----------------------------------------------------------------------------
# Erkennen
# -----------------------------------------------------------------------------
async def get(db: AsyncSession, agent: Agent) -> Optional[SystemList]:
    return (await db.execute(select(SystemList).where(SystemList.agent_id == agent.id))).scalars().first()


async def _queue_health(db: AsyncSession, agent: Agent, source: str) -> Command:
    cmd = Command(agent_id=agent.id, shell="sh" if (agent.platform or "") != "windows" else "powershell",
                  command="{}", timeout=300, kind="health_snapshot", source=source, created_by="systemlist")
    db.add(cmd)
    await db.flush()
    agentwake.notify(agent.id, delay=1.0)
    return cmd


async def detect(db: AsyncSession, agent: Agent, actor: str = "system") -> SystemList:
    """Systeme (neu) erkennen lassen. Die bestaetigte Liste bleibt dabei stehen."""
    sl = await get(db, agent)
    if sl is None:
        sl = SystemList(agent_id=agent.id, status="detecting", detected=[], confirmed=[])
        db.add(sl)
    cmd = await _queue_health(db, agent, "Systemliste: erkennen")
    sl.detect_command_id, sl.detect_error = cmd.id, None
    if sl.status != "confirmed":
        sl.status = "detecting"
    journal.fire(category="rmm", event="systems.detect", actor=actor, target=agent.hostname,
                 message=f"{actor}: Systeme auf {agent.hostname} werden erkannt.")
    return sl


async def _pve_node_guests(db: AsyncSession, agent: Agent, refresh: bool = False) -> Optional[List[dict]]:
    """Ist das Geraet ein Proxmox-Knoten? Dann seine Gaeste (sonst None)."""
    me = _short(agent.hostname or "")
    if not me:
        return None
    hosts = (await db.execute(select(PveHost).where(PveHost.enabled.is_(True)))).scalars().all()
    for host in hosts:
        if not any(_short(g.get("node", "")) == me for g in (host.guests or [])):
            continue
        guests = host.guests or []
        if refresh:
            try:
                guests = await pve.refresh_guests(db, host)
            except pve.PveError as exc:
                logger.info("Proxmox %s nicht gelesen: %s", host.name, exc)
                return None                 # unbekannt - nicht als „gestoppt“ werten
        return [g for g in guests if _short(g.get("node", "")) == me]
    return None


def _guest_name(g: dict) -> str:
    return f"{g.get('type', 'qemu')}/{g.get('vmid')}"


def systems_from(health: dict, guests: Optional[List[dict]], windows: bool,
                 ignore: Optional[set] = None) -> List[dict]:
    """Aus einem Gesundheitsbild die Liste der Systeme bauen."""
    ignore = {s.lower() for s in (ignore or set())}
    out: List[dict] = []
    for name in sorted(set(health.get("running") or [])):
        if name.lower() in ignore:
            continue
        out.append({"kind": "service", "name": name, "label": name})
    for name in sorted(set(health.get("containers") or [])):
        out.append({"kind": "container", "name": name, "label": name})
    for g in guests or []:
        if g.get("status") == "running":
            out.append({"kind": "guest", "name": _guest_name(g),
                        "label": f"{g.get('name') or '?'} ({'VM' if g.get('type') == 'qemu' else 'LXC'} {g.get('vmid')})"})
    return out


def _parse(cmd: Command) -> Optional[dict]:
    try:
        data = json.loads(cmd.stdout or "")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def _open_notification(db: AsyncSession, agent: Agent) -> bool:
    rows = (await db.execute(select(Notification).where(
        Notification.action == NOTIFY_ACTION, Notification.resolved_at.is_(None)))).scalars().all()
    return any((n.data or {}).get("agent_uid") == agent.agent_uid for n in rows)


async def _ask_confirmation(db: AsyncSession, agent: Agent, sl: SystemList) -> None:
    if await _open_notification(db, agent):
        return
    await notify.push(db, category="patch", level="warning",
                      title=f"{agent.hostname}: {len(sl.detected or [])} System(e) erkannt – bitte bestätigen",
                      body="Erst nach der Bestätigung bekommt der Rechner Updates. Die Liste wird nach jedem "
                           "Update und vor dem Löschen der Sicherung geprüft.",
                      link=LINK, action=NOTIFY_ACTION,
                      data={"agent_uid": agent.agent_uid, "hostname": agent.hostname},
                      event="patch_approval", key=f"systems:confirm:{agent.id}", commit=False)


async def collect(db: AsyncSession, sl: SystemList) -> bool:
    """Ergebnis einer laufenden Erkennung uebernehmen. True = fertig."""
    if not sl.detect_command_id:
        return False
    cmd = await db.get(Command, sl.detect_command_id)
    agent = await db.get(Agent, sl.agent_id)
    if agent is None:
        return False
    if cmd is None or cmd.status in ("pending", "running"):
        started = (cmd.created_at if cmd else None) or sl.created_at or datetime.utcnow()
        if cmd is not None and datetime.utcnow() - started < DETECT_TIMEOUT:
            return False
        sl.detect_command_id = None
        sl.detect_error = "Der Agent hat kein Gesundheitsbild geliefert (offline?)."
        if sl.status == "detecting":
            sl.status = "pending" if sl.detected else "detecting"
        return True
    sl.detect_command_id = None
    health = _parse(cmd) if cmd.status == "done" else None
    if health is None:
        sl.detect_error = f"Erkennung fehlgeschlagen: {(cmd.stderr or cmd.status)[:300]}"
        return True
    from .patchmgmt import IGNORED_SERVICES
    guests = await _pve_node_guests(db, agent, refresh=True)
    windows = (agent.platform or "").lower().startswith("win")
    sl.detected = systems_from(health, guests, windows, IGNORED_SERVICES)
    sl.detected_at, sl.detect_error = datetime.utcnow(), None
    if sl.status != "confirmed":
        sl.status = "pending"
        await _ask_confirmation(db, agent, sl)
    return True


# -----------------------------------------------------------------------------
# Bestaetigen
# -----------------------------------------------------------------------------
async def confirm(db: AsyncSession, agent: Agent, user: str,
                  exclude: Optional[List[dict]] = None, include: Optional[List[dict]] = None) -> SystemList:
    """Die zuletzt erkannte Liste bestaetigen (ohne die herausgenommenen).

    `include`: ausdruecklich angehakte Eintraege. Aeltere Apps schicken sie nicht
    und haken alles an - dann entscheidet beim Rest der Vorschlag."""
    sl = await get(db, agent)
    if sl is None or not sl.detected_at:
        raise ValueError(f"Für {agent.hostname} sind noch keine Systeme erkannt.")
    skip = {_key(e) for e in (exclude or [])}
    want, windows = {_key(e) for e in (include or [])}, _windows(agent)
    now_there = {_id(e) for e in (sl.detected or [])}
    # Verschwundene wichtige vergessen, abgewaehlte merken (die kommen wieder).
    gone = {_id(e) for e in (sl.confirmed or [])} - now_there
    rated = [(e, rate(sl, e, windows)) for e in (sl.detected or []) if _key(e) not in skip]
    keep = [dict(e) for e, r in rated if _key(e) in want or r["important"] or r["suggested"]]
    seen = (set((sl.rating or {}).get("seen") or []) | now_there) - gone
    sl.confirmed, sl.rating = keep, {**(sl.rating or {}), "seen": sorted(seen)}
    sl.status, sl.confirmed_at, sl.confirmed_by = "confirmed", datetime.utcnow(), user
    await notify.resolve(db, action=NOTIFY_ACTION, match={"agent_uid": agent.agent_uid}, commit=False)
    journal.fire(category="rmm", event="systems.confirm", actor=user, target=agent.hostname,
                 message=f"{user}: {len(sl.confirmed)} System(e) auf {agent.hostname} bestätigt"
                         + (f", {len(skip)} herausgenommen." if skip else "."),
                 detail={"systems": [e["name"] for e in sl.confirmed][:300]})
    return sl


async def revoke(db: AsyncSession, agent: Agent, user: str) -> SystemList:
    """Bestaetigung zuruecknehmen - bis zur neuen Bestaetigung keine Updates."""
    sl = await get(db, agent)
    if sl is None:
        raise ValueError(f"Für {agent.hostname} gibt es keine Systemliste.")
    sl.status = "pending" if sl.detected_at else "detecting"
    sl.confirmed_at, sl.confirmed_by = None, ""
    journal.fire(category="rmm", event="systems.revoke", actor=user, target=agent.hostname,
                 message=f"{user}: Bestätigung der Systeme auf {agent.hostname} zurückgenommen.")
    return sl


def required(settings: dict) -> bool:
    return bool((settings.get("systems") or {}).get("require_confirmation", True))


async def gate(db: AsyncSession, agent: Agent, settings: dict) -> Optional[str]:
    """None = Updates erlaubt, sonst der Grund, warum nicht. Startet bei
    Bedarf die Erkennung und fragt nach der Bestaetigung."""
    if not required(settings):
        return None
    sl = await get(db, agent)
    if sl is not None and sl.status == "confirmed":
        return None
    if sl is None:
        await detect(db, agent)
        return (f"Die Systeme auf {agent.hostname} werden gerade erkannt – danach bitte einmal "
                "bestätigen, erst dann sind Updates erlaubt.")
    if sl.status == "detecting":
        if not sl.detect_command_id:
            await detect(db, agent)
        return f"Die Systeme auf {agent.hostname} werden gerade erkannt – danach bitte einmal bestätigen."
    await _ask_confirmation(db, agent, sl)
    return (f"Die Systemliste von {agent.hostname} ist noch nicht bestätigt "
            "(Patchmanagement → Systeme). Erst danach sind Updates erlaubt.")


# -----------------------------------------------------------------------------
# Pruefen
# -----------------------------------------------------------------------------
async def reference(db: AsyncSession, agent: Agent, baseline: Optional[dict]) -> Tuple[List[dict], str]:
    """Was muss laufen? Die bestaetigte Liste - ohne sie das Bild vor dem Update."""
    sl = await get(db, agent)
    windows = _windows(agent)
    if sl is not None and sl.status == "confirmed" and sl.confirmed:
        return confirmed_systems(sl, windows), "bestätigte Systemliste"
    if baseline:
        from .patchmgmt import IGNORED_SERVICES
        return [e for e in systems_from(baseline, None, False, IGNORED_SERVICES)
                if rate(sl, e, windows)["important"]], "Zustand vor dem Update"
    return [], ""


async def check(db: AsyncSession, agent: Agent, health: Optional[dict], systems: List[dict],
                ignore: Optional[set] = None) -> List[str]:
    """Laeuft jedes System aus `systems`? Gibt die Probleme zurueck."""
    if not systems:
        return []
    if health is None:
        return ["Kein Gesundheitsbild vom Rechner – die Systeme konnten nicht geprüft werden."]
    ignore = {s.lower() for s in (ignore or set())}
    windows = (agent.platform or "").lower().startswith("win")
    running = set(health.get("running") or [])
    auto_stopped = set(health.get("auto_stopped") or [])
    containers = set(health.get("containers") or [])
    bad = set(health.get("containers_bad") or [])
    guests = None
    if any(e.get("kind") == "guest" for e in systems):
        guests = await _pve_node_guests(db, agent, refresh=True)
    gstate = {_guest_name(g): g.get("status") for g in (guests or [])}
    down: Dict[str, List[str]] = {}
    for e in systems:
        kind, name = _key(e)
        label = str(e.get("label") or name)
        if kind == "service":
            if name.lower() in ignore or name in running or svcrating.on_socket(name, health):
                continue
            # Windows: Dienste mit manuellem Start kommen und gehen - fehlen
            # zaehlt nur, wenn er automatisch starten soll und steht.
            if windows and name not in auto_stopped:
                continue
            down.setdefault("Dienste laufen nicht", []).append(label)
        elif kind == "container":
            if name not in containers:
                down.setdefault("Container laufen nicht", []).append(label)
            elif name in bad:
                down.setdefault("Container ungesund", []).append(label)
        elif kind == "guest":
            if guests is None:
                down.setdefault("Proxmox-Gäste nicht prüfbar", []).append(label)
            elif gstate.get(name) != "running":
                down.setdefault("Proxmox-Gäste laufen nicht", []).append(label)
    return [f"{title}: " + ", ".join(names[:15]) + (f" und {len(names) - 15} weitere" if len(names) > 15 else "")
            for title, names in down.items()]


async def record_check(db: AsyncSession, agent: Agent, problems: List[str], context: str, total: int) -> None:
    sl = await get(db, agent)
    if sl is None:
        return
    sl.last_check = {"at": _iso(datetime.utcnow()), "ok": not problems, "problems": problems[:20],
                     "context": context, "total": total}


# -----------------------------------------------------------------------------
# Takt (aus patchmgmt.tick)
# -----------------------------------------------------------------------------
async def tick(db: AsyncSession) -> None:
    rows = (await db.execute(select(SystemList).where(SystemList.detect_command_id.is_not(None)))).scalars().all()
    for sl in rows:
        try:
            await collect(db, sl)
        except Exception as exc:                                    # defensiv
            logger.warning("Systemliste für Gerät %s: %s", sl.agent_id, exc)
        await db.commit()
    await rate_unknown(db)
    await db.commit()


# -----------------------------------------------------------------------------
# Ausgabe
# -----------------------------------------------------------------------------
def public(sl: Optional[SystemList], agent: Agent) -> dict:
    base = {"agent_uid": agent.agent_uid, "hostname": agent.hostname, "platform": agent.platform}
    if sl is None:
        return {**base, "status": "none", "detected": [], "confirmed": [], "new": [], "gone": [],
                "detecting": False, "detected_at": None, "confirmed_at": None, "confirmed_by": "",
                "last_check": None, "error": None, "rated_at": None}
    windows, rating = _windows(agent), sl.rating or {}
    active = confirmed_systems(sl, windows)
    confirmed, seen = {_key(e) for e in active}, set(rating.get("seen") or [])
    detected = {_key(e) for e in (sl.detected or [])}
    return {**base, "status": sl.status,
            "detected": [{**e, "kind_label": KIND_LABEL.get(e.get("kind"), e.get("kind")),
                          "confirmed": _key(e) in confirmed, **rate(sl, e, windows)} for e in (sl.detected or [])],
            "confirmed": [{**e, "kind_label": KIND_LABEL.get(e.get("kind"), e.get("kind"))}
                          for e in active],
            # Seit der Bestaetigung neu erkannt bzw. nicht mehr gesehen
            "new": [e for e in (sl.detected or []) if sl.status == "confirmed" and _key(e) not in confirmed
                    and _id(e) not in seen and rate(sl, e, windows)["suggested"]],
            "gone": [e for e in active if sl.detected_at and _key(e) not in detected],
            "detecting": bool(sl.detect_command_id),
            "detected_at": _iso(sl.detected_at), "confirmed_at": _iso(sl.confirmed_at),
            "confirmed_by": sl.confirmed_by or "", "last_check": sl.last_check, "error": sl.detect_error,
            # aendert sich, wenn die KI neue Vorschlaege hat
            "rated_at": rating.get("ai_at")}
