# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: aus den Regeln eines Kindes wird ein Plan für die Geräte
# ==============================================================================
"""
Reine Rechnung, ohne Datenbank.

Der Server rechnet die Regeln in einen **Plan** um: für die nächsten Tage die
Zeiten, in denen das Kind seine Geräte benutzen darf, und die Minuten je Tag.
Android und die PCs setzen den Plan selbst durch - auch ohne Netz. Wer weiter
offline ist, als der Plan reicht, nimmt denselben Wochentag aus dem Plan.

``verdict`` beantwortet „darf es jetzt?“. Dieselbe Rechnung steht im Agent für
PCs (agent/internal/family) und in der Verwaltungs-App (Family.kt);
``tests/family_cases.json`` prüft alle drei gegen dieselben Fälle.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PLAN_DAYS = 8
FOREVER = 32503680000                       # „bis auf Weiteres“ (Jahr 3000)
AGES = (0, 4, 9, 12, 17)                  # Altersstufen des App Store; 0 = keine Vorgabe
WEB = ("off", "adult", "strict")
STORE = ("free", "ask", "off")

DEFAULT_RULES: Dict[str, Any] = {
    "days": {**{d: {"from": "07:00", "to": "20:00", "limit": None, "off": False} for d in DAYS[:5]},
             **{d: {"from": "08:00", "to": "21:00", "limit": None, "off": False} for d in DAYS[5:]}},
    "always": [],                           # Apps, die immer gehen (Telefon und Nachrichten sowieso)
    "learning": [],                         # Apps im Lernmodus
    "blocked": [],                          # gesperrte Apps und Programme
    "app_limits": {},                       # {Paketname: Minuten je Tag}
    "web": "adult", "sites_blocked": [], "sites_allowed": [],
    "dns": "",
    "store": "ask", "purchases": False, "age": 0,
}
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$|^24:00$")
_APP = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._+()&-]{0,199}$")
_SITE = re.compile(r"^[a-z0-9*]([a-z0-9.*-]{0,251}[a-z0-9])?(/[^\s]{0,200})?$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")


def _minutes(text: str) -> int:
    return int(text[:2]) * 60 + int(text[3:])


def _names(value: Any, label: str) -> List[str]:
    out: List[str] = []
    for entry in value or []:
        name = str(entry or "").strip()
        if not name:
            continue
        if not _APP.match(name):
            raise ValueError(f"{label}: „{name[:60]}“ ist kein App- oder Programmname.")
        if name not in out:
            out.append(name)
    return out[:300]


def _sites(value: Any, label: str) -> List[str]:
    out: List[str] = []
    for entry in value or []:
        site = re.sub(r"^https?://", "", str(entry or "").strip().lower()).rstrip("/")
        if not site:
            continue
        if not _SITE.match(site):
            raise ValueError(f"{label}: „{site[:60]}“ ist keine Adresse.")
        if site not in out:
            out.append(site)
    return out[:500]


def clean_rules(values: Dict[str, Any], current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Regeln prüfen. Nicht genannte bleiben, wie sie sind. Wirft ValueError mit Klartext."""
    rules = {**DEFAULT_RULES, **(current or {})}
    if "days" in values:
        days = dict(rules["days"])
        for day, entry in (values["days"] or {}).items():
            if day not in DAYS or not isinstance(entry, dict):
                raise ValueError("Unbekannter Wochentag.")
            start, end, limit = str(entry.get("from") or ""), str(entry.get("to") or ""), entry.get("limit")
            if not _TIME.match(start) or not _TIME.match(end):
                raise ValueError("Uhrzeiten bitte als 07:30 angeben.")
            if _minutes(start) >= _minutes(end):
                raise ValueError("„Bis“ muss nach „von“ liegen.")
            if limit in ("", None):
                limit = None
            elif not str(limit).isdigit() or not 0 <= int(limit) <= 1440:
                raise ValueError("Die Zeit am Tag muss zwischen 0 und 1440 Minuten liegen.")
            else:
                limit = int(limit)
            days[day] = {"from": start, "to": end, "limit": limit, "off": bool(entry.get("off"))}
        rules["days"] = days
    for key, label in (("always", "Immer erlaubt"), ("learning", "Lernmodus"), ("blocked", "Gesperrt")):
        if key in values:
            rules[key] = _names(values[key], label)
    if "app_limits" in values:
        limits = {}
        for name, minutes in (values["app_limits"] or {}).items():
            _names([name], "Zeit je App")
            if not str(minutes).isdigit() or not 1 <= int(minutes) <= 1440:
                raise ValueError("Zeit je App: zwischen 1 und 1440 Minuten.")
            limits[name] = int(minutes)
        rules["app_limits"] = limits
    for key, label in (("sites_blocked", "Gesperrte Seiten"), ("sites_allowed", "Erlaubte Seiten")):
        if key in values:
            rules[key] = _sites(values[key], label)
    for key, known in (("web", WEB), ("store", STORE), ("age", AGES)):
        if key in values:
            if values[key] not in known:
                raise ValueError("Unbekannte Auswahl.")
            rules[key] = values[key]
    if "dns" in values:
        dns = str(values["dns"] or "").strip().lower()
        if dns and not _HOST.match(dns):
            raise ValueError("Der DNS-Server ist kein gültiger Name.")
        rules["dns"] = dns
    if "purchases" in values:
        rules["purchases"] = bool(values["purchases"])
    if rules["web"] == "strict" and not rules["sites_allowed"]:
        raise ValueError("„Nur erlaubte Seiten“ braucht mindestens eine erlaubte Seite.")
    return rules


# -----------------------------------------------------------------------------
# Plan
# -----------------------------------------------------------------------------
def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or "Europe/Berlin")
    except Exception:
        return ZoneInfo("Europe/Berlin")


def today(tz: str, now: datetime) -> date:
    return now.astimezone(zone(tz)).date()


def day_rule(rules: Dict[str, Any], state: Dict[str, Any], day: date) -> Dict[str, Any]:
    """Regel des Tages. In den Ferien gilt jeden Tag der Samstag."""
    holiday = str(state.get("holiday_until") or "") >= day.isoformat()
    days = {**DEFAULT_RULES["days"], **(rules.get("days") or {})}
    return days["sat" if holiday else DAYS[day.weekday()]]


def build(rules: Dict[str, Any], state: Dict[str, Any], tz: str, now: datetime) -> Dict[str, Any]:
    """Der Plan ab heute. Zeiten als Unix-Sekunden, damit die Uhr des Geräts egal bleibt."""
    where, first, out = zone(tz), today(tz, now), []

    def stamp(day: date, minutes: int) -> int:
        midnight = datetime(day.year, day.month, day.day)
        return int((midnight + timedelta(minutes=minutes)).replace(tzinfo=where).timestamp())

    for offset in range(PLAN_DAYS):
        day = first + timedelta(days=offset)
        key, rule = day.isoformat(), day_rule(rules, state, day)
        opened = [] if rule["off"] else [[stamp(day, _minutes(rule["from"])), stamp(day, _minutes(rule["to"]))]]
        late = int((state.get("late") or {}).get(key) or 0)
        if opened and late:
            opened[0][1] += late * 60
        limit = rule["limit"]
        if limit is not None:
            limit += int((state.get("extra") or {}).get(key) or 0)
        out.append({"day": key, "start": stamp(day, 0), "end": stamp(day + timedelta(days=1), 0), "open": opened, "limit": limit})
    return {"days": out, "pause": int(state.get("pause") or 0), "free": int(state.get("free") or 0),
            "learning": int(state.get("learning") or 0)}


@dataclass(frozen=True)
class Verdict:
    mode: str                               # open | learning | blocked
    reason: str                             # pause | free | time | limit | learning | ""
    until: int = 0                          # dann ändert sich etwas (0 = unbekannt)
    left: Optional[int] = None              # Minuten, die heute noch bleiben


def _next_open(days: List[dict], now: int, shift: int) -> int:
    return min((a + shift for d in days for a, _ in d["open"] if a + shift > now), default=0)


def verdict(plan: Dict[str, Any], now: int, used: int = 0) -> Verdict:
    """Darf das Kind jetzt? ``used``: Minuten, die heute schon verbraucht sind (alle Geräte)."""
    if now < plan["pause"]:
        return Verdict("blocked", "pause", 0 if plan["pause"] >= FOREVER else plan["pause"])
    if now < plan["free"]:
        return Verdict("open", "free", plan["free"])
    days, shift = plan["days"], 0
    while days and now >= days[-1]["end"] + shift:      # länger offline, als der Plan reicht
        shift += 7 * 86400
    day = next((d for d in days if d["start"] + shift <= now < d["end"] + shift), None)
    # Verlängerte Abende reichen über Mitternacht: Es zählt das Zeitfenster, nicht der Kalendertag.
    window = next(([a + shift, b + shift] for d in days for a, b in d["open"] if a + shift <= now < b + shift), None)
    if day is None or window is None:
        return Verdict("blocked", "time", _next_open(days, now, shift))
    left = None
    if day["limit"] is not None:
        left = max(day["limit"] - used, 0)
        if left == 0:
            return Verdict("blocked", "limit", _next_open(days, day["end"] + shift - 1, shift), 0)
    if now < plan["learning"]:
        return Verdict("learning", "learning", plan["learning"], left)
    return Verdict("open", "", window[1], left)


# -----------------------------------------------------------------------------
# Was Eltern tun können
# -----------------------------------------------------------------------------
def act(state: Dict[str, Any], what: str, *, now: datetime, tz: str, rules: Dict[str, Any], used: int = 0,
        minutes: int = 0, until: str = "") -> Dict[str, Any]:
    """Neuer Zustand nach einer Aktion. Wirft ValueError mit Klartext."""
    state, stamp, key = tidy(state, tz, now), int(now.timestamp()), today(tz, now).isoformat()
    end = stamp + minutes * 60 if minutes else 0
    if minutes and not 1 <= minutes <= 1440:
        raise ValueError("Bitte zwischen 1 und 1440 Minuten wählen.")
    if what == "pause":
        state["pause"], state["free"] = end or FOREVER, 0
    elif what == "resume":
        state["pause"] = state["free"] = state["learning"] = 0
    elif what == "free":                                # freigeben, egal was die Regeln sagen
        if not end:
            raise ValueError("Bitte angeben, wie lange.")
        state["free"], state["pause"] = end, 0
    elif what == "learning":
        state["learning"] = end or stamp + 3600
        state["pause"] = state["free"] = 0
    elif what == "extra":
        if not minutes:
            raise ValueError("Bitte angeben, wie viele Minuten.")
        state["pause"] = 0
        plan = build(rules, state, tz, now)
        limited = plan["days"][0]["limit"] is not None
        if verdict({**plan, "days": [{**d, "limit": None} for d in plan["days"]]}, stamp).mode == "blocked":
            state["free"] = end                         # außerhalb der Zeiten: genau so lange offen
        elif limited:
            missing = max(used - plan["days"][0]["limit"], 0)       # schon überzogen? Dann ab jetzt zählen
            state["extra"] = {**state["extra"], key: state["extra"].get(key, 0) + minutes + missing}
        else:
            state["late"] = {**state["late"], key: state["late"].get(key, 0) + minutes}
    elif what == "holiday":
        if until:
            try:
                date.fromisoformat(until)
            except ValueError:
                raise ValueError("Das Datum stimmt nicht.") from None
        state["holiday_until"] = until
    else:
        raise ValueError("Diese Aktion gibt es nicht.")
    return state


def tidy(state: Optional[Dict[str, Any]], tz: str, now: datetime) -> Dict[str, Any]:
    """Abgelaufenes weglassen - sonst bekäme jedes Gerät einen neuen Plan, in dem nichts Neues steht."""
    state, stamp, first = dict(state or {}), int(now.timestamp()), (today(tz, now) - timedelta(days=1)).isoformat()
    for key in ("pause", "free", "learning"):
        value = int(state.get(key) or 0)
        state[key] = value if value > stamp else 0
    for key in ("extra", "late"):
        state[key] = {d: int(m) for d, m in (state.get(key) or {}).items() if d >= first and m}
    if str(state.get("holiday_until") or "") < today(tz, now).isoformat():
        state["holiday_until"] = ""
    return state


def utc(value: Optional[datetime] = None) -> datetime:
    return value or datetime.now(timezone.utc)
