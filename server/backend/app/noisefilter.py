# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Rauschfilter im Backend: Einstellung, Zaehler,
#               Uebersicht (Regeln: lognoise.json, Pruefung: lognoise.py)
# ==============================================================================
"""
Was der Rauschfilter weglaesst, ist nirgends mehr zu lesen. Damit das niemand
fuer verlorene Logs haelt, wird mitgezaehlt: je Tag, Geraet und Regel eine Zahl
(Tabelle ``log_noise``). Die Oberflaeche zeigt daraus, was die einzelnen Regeln
bringen, und laesst jede fuer sich abschalten.

Gezaehlt wird dort, wo die Zeile wegfaellt: hier beim HTTPS-Empfang, im
Syslog-Empfaenger (schreibt selbst in die Tabelle) und im Agent - der meldet
seine Zahlen beim Check-in.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import lognoise
from .models import Agent, LogNoise, Setting

SETTING = "log_noise_filter"
COUNT_DAYS = 30                     # so lange bleiben die Zahlen

# Wer die Agents ausdruecklich ab "Debug" liefern laesst, will die Debug-Zeilen auch sehen.
DEBUG_RULES = ("debug", "debug.text")

FILTER = lognoise.load()

# (Geraet, Regel) -> [Zeilen, zuletzt]: noch nicht in der Datenbank
_pending: Dict[Tuple[int, str], list] = {}


# =============================================================================
# Einstellung
# =============================================================================
async def load(db: AsyncSession) -> dict:
    """Die gespeicherte Einstellung - und der Filter arbeitet ab jetzt danach."""
    from . import rmm
    saved = (await db.execute(select(Setting.value).where(Setting.key == SETTING))).scalar_one_or_none()
    saved = saved if isinstance(saved, dict) else {}
    keep = [str(k) for k in saved.get("keep") or [] if k in FILTER.ids]
    forced = DEBUG_RULES if (await rmm.get_log_shipping(db))["min_level"] == "debug" else ()
    FILTER.configure(str(saved.get("mode") or ""), [*keep, *forced])
    return {"mode": FILTER.mode, "keep": keep, "forced": list(forced)}


async def save(db: AsyncSession, mode: Optional[str] = None, keep: Optional[List[str]] = None) -> dict:
    current = await load(db)
    if mode is not None:
        if mode not in lognoise.MODES:
            raise ValueError("Stufe: standard, strict oder off.")
        current["mode"] = mode
    if keep is not None:
        unknown = sorted(set(keep) - FILTER.ids)
        if unknown:
            raise ValueError(f"Unbekannte Regel: {', '.join(unknown[:5])}")
        current["keep"] = sorted(set(keep))
    value = {"mode": current["mode"], "keep": current["keep"]}
    row = (await db.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=SETTING, value=value, description="Rauschfilter für Logs: Stufe und Ausnahmen"))
    else:
        row.value = value
    await db.commit()
    return await load(db)


def for_agent() -> dict:
    """Was der Check-in dem Agent mitgibt."""
    return {"mode": FILTER.mode, "keep": sorted(FILTER.keep)}


# =============================================================================
# Zaehler
# =============================================================================
def count(agent_id: int, lines: Dict[str, int]) -> None:
    now = datetime.utcnow()
    for rule, n in lines.items():
        entry = _pending.setdefault((agent_id, rule), [0, now])
        entry[0] += n
        entry[1] = now


def reported(agent_id: int, lines: Any) -> None:
    """Zahlen aus dem Check-in eines Agents. Was hier keine Regel ist, kennt
    nur ein neuerer Agent - zusammengefasst als "other"."""
    if not isinstance(lines, dict):
        return
    known: Dict[str, int] = {}
    for rule, n in list(lines.items())[:300]:
        if type(n) is int and 0 < n < 10**9:
            rule = rule if rule in FILTER.ids or rule == lognoise.STRICT.id else "other"
            known[rule] = known.get(rule, 0) + n
    count(agent_id, known)


async def flush(db: AsyncSession) -> int:
    """Zaehler in die Datenbank. Erst danach gelten sie als gebucht."""
    if not _pending:
        return 0
    due = {key: tuple(entry) for key, entry in _pending.items()}
    await db.execute(text("""
        INSERT INTO log_noise AS n (day, agent_id, rule, lines, last_at)
        SELECT CAST(u.last_at AS date), u.agent_id, u.rule, u.lines, u.last_at
        FROM unnest(CAST(:agents AS int[]), CAST(:rules AS text[]), CAST(:lines AS bigint[]), CAST(:lasts AS timestamp[]))
             AS u(agent_id, rule, lines, last_at)
        JOIN agents a ON a.id = u.agent_id
        ON CONFLICT (day, agent_id, rule) DO UPDATE
        SET lines = n.lines + EXCLUDED.lines, last_at = GREATEST(n.last_at, EXCLUDED.last_at)"""),
        {"agents": [k[0] for k in due], "rules": [k[1] for k in due],
         "lines": [v[0] for v in due.values()], "lasts": [v[1] for v in due.values()]})
    await db.commit()
    for key, (n, _) in due.items():
        _pending[key][0] -= n
        if _pending[key][0] <= 0:
            del _pending[key]
    return len(due)


async def clean_up(db: AsyncSession) -> None:
    await db.execute(delete(LogNoise).where(LogNoise.day < datetime.utcnow().date() - timedelta(days=COUNT_DAYS)))
    await db.commit()


async def last_seen(db: AsyncSession) -> Optional[datetime]:
    """Wann zuletzt eine Zeile weggelassen wurde - auch das ist ein Zeichen,
    dass Logs ankommen."""
    today = datetime.utcnow().date()
    stored = (await db.execute(select(func.max(LogNoise.last_at)).where(LogNoise.day >= today - timedelta(days=2)))).scalar()
    return max((at for at in (stored, *(entry[1] for entry in _pending.values())) if at), default=None)


# =============================================================================
# Uebersicht
# =============================================================================
async def overview(db: AsyncSession, days: int = 7) -> dict:
    cfg = await load(db)
    since = datetime.utcnow().date() - timedelta(days=days - 1)
    lines = func.sum(LogNoise.lines).label("lines")
    per_rule = {rule: (int(n), devices, last) for rule, n, devices, last in (await db.execute(
        select(LogNoise.rule, lines, func.count(LogNoise.agent_id.distinct()), func.max(LogNoise.last_at))
        .where(LogNoise.day >= since).group_by(LogNoise.rule))).all()}
    top = (await db.execute(
        select(Agent.id, Agent.hostname, lines).join(LogNoise, LogNoise.agent_id == Agent.id)
        .where(LogNoise.day >= since).group_by(Agent.id, Agent.hostname).order_by(lines.desc()).limit(5))).all()

    def numbers(rule: str) -> dict:
        n, devices, last = per_rule.get(rule, (0, 0, None))
        return {"lines": n, "devices": devices, "last_at": last.isoformat(timespec="seconds") + "Z" if last else None}

    rules = [{**{k: raw[k] for k in ("id", "group", "label", "hint", "example")},
              "action": raw.get("action", "drop"), "enabled": raw["id"] not in FILTER.keep,
              "forced": raw["id"] in cfg["forced"], **numbers(raw["id"])} for raw in FILTER.doc["rules"]]
    for rule, label in ((lognoise.STRICT.id, "Übrige Info-Zeilen (strenge Stufe)"), ("other", "Regeln neuerer Agents")):
        if rule in per_rule:
            rules.append({"id": rule, "group": "general", "label": label, "hint": "", "example": "", "action": "drop",
                          "enabled": True, "forced": True, **numbers(rule)})
    return {"mode": cfg["mode"], "modes": lognoise.MODES, "keep": cfg["keep"], "days": days,
            "total": sum(n for n, _, _ in per_rule.values()), "groups": FILTER.doc["groups"], "rules": rules,
            "top_devices": [{"agent_id": i, "hostname": host, "lines": int(n)} for i, host, n in top]}
