# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Aufbewahrung von Sicherungen: Generationen (taeglich,
#               woechentlich, monatlich, jaehrlich), Hoechstalter, Speichergrenze
#               und freier Platz. Reine Rechnung ohne Datenbank und ohne Netz.
# ==============================================================================
"""
Welche Sicherungen bleiben, welche duerfen weg?

Eine Regel (``policy``) gilt fuer einen Backup-Auftrag (``backupjobs.prune``)
oder fuer die Sicherungen von RIMPERIO selbst (``backup.prune``). Felder, alle
ganzzahlig, 0 = aus:

=================  ==============================================================
``keep_last``      die neuesten n Sicherungen bleiben immer
``keep_days``      alles, was juenger als n Tage ist, bleibt
``daily``          je Tag die neueste Sicherung - fuer die letzten n Tage mit Sicherung
``weekly``         je Kalenderwoche die neueste - fuer n Wochen
``monthly``        je Monat die neueste - fuer n Monate
``yearly``         je Jahr die neueste - fuer n Jahre
``max_days``       harte Grenze: aelter als n Tage geht weg, auch wenn oben "bleibt" steht
``max_gb``         harte Grenze: zusammen hoechstens so viele GB, die aeltesten gehen zuerst
``min_free_pct``   nur lokal: faellt der freie Platz unter n %, gehen die aeltesten
=================  ==============================================================

Das Prinzip ist das bewaehrte Grossvater-Vater-Sohn-Schema: Aus der juengsten
Zeit liegt jede Sicherung, je weiter zurueck, desto duenner. Mit 7/4/12 liegen
fuer ein ganzes Jahr etwa 23 Sicherungen am Ort statt 365 - und man kommt
trotzdem an den Stand von vor drei Monaten.

Eines gilt immer, auch bei den harten Grenzen: **Die neueste erfolgreiche
Sicherung wird nie geloescht.** Laeuft ein Auftrag wochenlang nicht, raeumt das
Hoechstalter sonst irgendwann alles weg - genau dann, wenn man sie braucht.
"""

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:                                                 # pragma: no cover
    ZoneInfo = None  # type: ignore

# Feld -> (kleinster, groesster Wert, ganzzahlig?)
LIMITS: Dict[str, tuple] = {
    "keep_last": (0, 1000, True),
    "keep_days": (0, 3650, True),
    "daily": (0, 3650, True),
    "weekly": (0, 520, True),
    "monthly": (0, 240, True),
    "yearly": (0, 100, True),
    "max_days": (0, 36500, True),
    "max_gb": (0, 1_000_000, False),
    "min_free_pct": (0, 90, True),
}
GENERATIONS = ("daily", "weekly", "monthly", "yearly")

# Empfehlung fuer neue Auftraege: rund ein Jahr Rueckblick mit wenig Platz.
SMART_DEFAULT: Dict[str, Any] = {"keep_last": 3, "keep_days": 0, "daily": 7, "weekly": 4, "monthly": 12,
                                 "yearly": 0, "max_days": 0, "max_gb": 0}

# Vorlagen fuer die Oberflaeche (und die App) - "Eigene" ist alles andere.
PRESETS: List[Dict[str, Any]] = [
    {"id": "smart", "label": "Smart (Empfehlung)",
     "hint": "Eine Woche täglich, ein Monat wöchentlich, ein Jahr monatlich",
     "policy": dict(SMART_DEFAULT)},
    {"id": "compact", "label": "Sparsam",
     "hint": "Drei Tage täglich, vier Wochen wöchentlich, drei Monate monatlich",
     "policy": {"keep_last": 2, "keep_days": 0, "daily": 3, "weekly": 4, "monthly": 3, "yearly": 0,
                "max_days": 0, "max_gb": 0}},
    {"id": "long", "label": "Langes Archiv",
     "hint": "Zwei Wochen täglich, zwei Monate wöchentlich, zwei Jahre monatlich, fünf Jahre jährlich",
     "policy": {"keep_last": 3, "keep_days": 0, "daily": 14, "weekly": 8, "monthly": 24, "yearly": 5,
                "max_days": 0, "max_gb": 0}},
    {"id": "simple", "label": "Einfach: die letzten 14",
     "hint": "Nur die neuesten 14, ohne Generationen",
     "policy": {"keep_last": 14, "keep_days": 0, "daily": 0, "weekly": 0, "monthly": 0, "yearly": 0,
                "max_days": 0, "max_gb": 0}},
]

REASONS = {
    "newest": "neueste",
    "last": "letzte {n}",
    "days": "jünger als {n} Tage",
    "daily": "Tag",
    "weekly": "Woche",
    "monthly": "Monat",
    "yearly": "Jahr",
}


def clean(policy: Optional[dict], base: Optional[dict] = None) -> Dict[str, Any]:
    """Regel auf gueltige Werte bringen. Unbekanntes faellt weg, Fehlendes kommt aus ``base``."""
    out: Dict[str, Any] = {}
    src = {**(base or {}), **(policy or {})}
    for key, (lo, hi, integer) in LIMITS.items():
        try:
            num = float(src.get(key) or 0)
        except (TypeError, ValueError):
            num = 0.0
        num = max(lo, min(hi, num))
        out[key] = int(num) if integer else round(num, 3)
    return out


def is_smart(policy: dict) -> bool:
    return any(int(policy.get(g) or 0) > 0 for g in GENERATIONS)


def has_rule(policy: dict) -> bool:
    """Steht ueberhaupt etwas drin, das Sicherungen behaelt? Sonst bliebe nur die neueste."""
    return bool(policy.get("keep_last") or policy.get("keep_days") or is_smart(policy))


def upper_bound(policy: dict) -> Optional[int]:
    """Hoechstens so viele Sicherungen bleiben (ohne keep_days, das haengt vom Takt ab)."""
    if policy.get("keep_days"):
        return None
    total = int(policy.get("keep_last") or 0) + sum(int(policy.get(g) or 0) for g in GENERATIONS)
    return max(1, total)


def _gb(value: Any) -> str:
    num = float(value or 0)
    return str(int(num)) if num.is_integer() else f"{num:g}".replace(".", ",")


def describe(policy: dict) -> str:
    """Kurz und lesbar, z. B. "letzte 3 · 7 Tage · 4 Wochen · 12 Monate · max. 50 GB"."""
    parts = []
    if policy.get("keep_last"):
        parts.append(f"letzte {policy['keep_last']}")
    if policy.get("keep_days"):
        parts.append(f"alles aus {policy['keep_days']} Tagen")
    for key, one, many in (("daily", "Tag", "Tage"), ("weekly", "Woche", "Wochen"),
                           ("monthly", "Monat", "Monate"), ("yearly", "Jahr", "Jahre")):
        n = int(policy.get(key) or 0)
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    if policy.get("max_days"):
        parts.append(f"höchstens {policy['max_days']} Tage alt")
    if policy.get("max_gb"):
        parts.append(f"max. {_gb(policy['max_gb'])} GB")
    if policy.get("min_free_pct"):
        parts.append(f"mind. {policy['min_free_pct']} % frei")
    return " · ".join(parts) or "nur die neueste"


def _local(at: datetime, tz: str) -> datetime:
    aware = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
    if ZoneInfo is not None:
        try:
            return aware.astimezone(ZoneInfo(tz or "Europe/Berlin"))
        except Exception:                                           # defensiv: unbekannte Zone
            pass
    return aware


def _period(key: str) -> Callable[[datetime], tuple]:
    if key == "daily":
        return lambda d: (d.year, d.month, d.day)
    if key == "weekly":
        return lambda d: tuple(d.isocalendar()[:2])
    if key == "monthly":
        return lambda d: (d.year, d.month)
    return lambda d: (d.year,)


def plan(items: Iterable[dict], policy: dict, now: Optional[datetime] = None, tz: str = "Europe/Berlin",
         free_bytes: Optional[float] = None, total_bytes: Optional[float] = None) -> Dict[str, Any]:
    """Was bleibt, was geht.

    ``items``: ``{"id", "at" (datetime, UTC ohne tzinfo), "size" (Bytes)}`` in
    beliebiger Reihenfolge. Rueckgabe: ``keep`` und ``delete`` (neueste zuerst),
    jeweils mit ``reasons``, dazu Summen. Geloescht wird hier nichts.
    """
    pol = clean(policy)
    now = now or datetime.utcnow()
    rows = [dict(it) for it in items]
    # Ohne Zeitpunkt (sollte nicht vorkommen) ganz nach hinten - aber nie wegen des Alters loeschen.
    rows.sort(key=lambda r: r.get("at") or datetime.min, reverse=True)
    reasons: Dict[int, List[str]] = {i: [] for i in range(len(rows))}

    if rows:
        reasons[0].append(REASONS["newest"])
    for i in range(min(len(rows), pol["keep_last"])):
        reasons[i].append(REASONS["last"].format(n=pol["keep_last"]))
    if pol["keep_days"]:
        cutoff = now - timedelta(days=pol["keep_days"])
        for i, r in enumerate(rows):
            if r.get("at") and r["at"] > cutoff:
                reasons[i].append(REASONS["days"].format(n=pol["keep_days"]))
    for key in GENERATIONS:
        n = pol[key]
        if not n:
            continue
        fn = _period(key)
        seen = set()
        for i, r in enumerate(rows):
            if not r.get("at"):
                continue
            p = fn(_local(r["at"], tz))
            if p in seen:
                continue
            if len(seen) >= n:
                break
            seen.add(p)
            reasons[i].append(REASONS[key])

    keep = {i for i, rs in reasons.items() if rs}
    dropped: Dict[int, str] = {}

    # Harte Grenzen - die neueste (Index 0) bleibt immer.
    if pol["max_days"]:
        cutoff = now - timedelta(days=pol["max_days"])
        for i in sorted(keep):
            if i and rows[i].get("at") and rows[i]["at"] < cutoff:
                keep.discard(i)
                dropped[i] = f"älter als {pol['max_days']} Tage"
    if pol["max_gb"]:
        cap = pol["max_gb"] * 1024 ** 3
        used = 0.0
        for i in sorted(keep):
            used += float(rows[i].get("size") or 0)
            if i and used > cap:
                keep.discard(i)
                dropped[i] = f"über der Grenze von {_gb(pol['max_gb'])} GB"
    if pol["min_free_pct"] and free_bytes is not None and total_bytes:
        need = total_bytes * pol["min_free_pct"] / 100.0 - free_bytes
        # Was ohnehin geht, macht schon Platz.
        need -= sum(float(rows[i].get("size") or 0) for i in range(len(rows)) if i not in keep)
        for i in sorted(keep, reverse=True):
            if need <= 0:
                break
            if i == 0:
                continue
            keep.discard(i)
            dropped[i] = f"zu wenig freier Platz (unter {pol['min_free_pct']} %)"
            need -= float(rows[i].get("size") or 0)

    out_keep, out_del = [], []
    for i, r in enumerate(rows):
        entry = {**r, "reasons": reasons[i]}
        if i in keep:
            out_keep.append(entry)
        else:
            entry["reasons"] = [dropped.get(i) or "keine Regel behält sie"]
            out_del.append(entry)
    return {
        "policy": pol,
        "summary": describe(pol),
        "keep": out_keep,
        "delete": out_del,
        "keep_bytes": sum(float(r.get("size") or 0) for r in out_keep),
        "delete_bytes": sum(float(r.get("size") or 0) for r in out_del),
    }


def public_plan(result: Dict[str, Any], limit: int = 500) -> Dict[str, Any]:
    """Fuer die API: Zeitpunkte als ISO-Text, Listen begrenzt."""
    def row(r: dict) -> dict:
        at = r.get("at")
        return {**r, "at": at.isoformat() + "Z" if isinstance(at, datetime) and not at.tzinfo
                else (at.isoformat() if isinstance(at, datetime) else at)}
    return {**result,
            "keep_count": len(result["keep"]), "delete_count": len(result["delete"]),
            "keep": [row(r) for r in result["keep"][:limit]],
            "delete": [row(r) for r in result["delete"][:limit]]}
