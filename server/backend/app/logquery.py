# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - gemeinsame Bausteine fuer Abfragen auf die Logs
#               (Weboberflaeche, App, Webhooks, KI): Stufen, Teilstring-Suche,
#               schnelle Filter auf Geraet und Quelle
# ==============================================================================
"""
Filter auf der groessten Tabelle.

``hostname``, ``source`` und ``level`` haben wenige verschiedene Werte (Geraete,
Dienste, Stufen), aber Millionen Zeilen. "Quelle enthaelt ssh" oder "Stufe ist
error, egal wie geschrieben" direkt auf der Tabelle zu suchen, heisst: jede
Zeile pruefen. Schneller ist der Umweg ueber die vorkommenden Werte: welche gibt
es (`values`, wenige Millisekunden), welche davon passen, und dann ein exakter
Vergleich. Den kann die Datenbank gut abschaetzen und mit dem Index beantworten.
"""

from __future__ import annotations

from typing import Callable, List

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Agent, Log

# Syslog-Severity: kleiner = dringender. Der erste Name je Zeile ist der, unter
# dem neue Zeilen gespeichert werden (`canonical`), dahinter andere Schreibweisen.
LEVELS = (
    ("emergency", "emerg", "panic"),
    ("alert",),
    ("critical", "crit", "fatal"),
    ("error", "err"),
    ("warning", "warn"),
    ("notice",),
    ("info", "information", "informational"),
    ("debug", "trace", "verbose"),
)
SEVERITY = {name: rank for rank, names in enumerate(LEVELS) for name in names}

# Mehr verschiedene Werte als das: dann lohnt der Umweg nicht mehr.
MAX_VALUES = 3000

_ESCAPE = "\\"
_ESCAPE_TABLE = str.maketrans({_ESCAPE: _ESCAPE * 2, "%": f"{_ESCAPE}%", "_": f"{_ESCAPE}_", "\0": ""})

# "Loose index scan": springt im Index von Wert zu Wert, statt alle Zeilen zu
# lesen. Kostet je vorkommendem Wert einen Zugriff - egal, wie gross die Tabelle ist.
_VALUES = """
    WITH RECURSIVE found AS (
        (SELECT {column} AS v FROM logs WHERE {column} IS NOT NULL ORDER BY {column} LIMIT 1)
        UNION ALL
        SELECT (SELECT {column} FROM logs WHERE {column} > found.v ORDER BY {column} LIMIT 1)
        FROM found WHERE found.v IS NOT NULL
    )
    SELECT v FROM found WHERE v IS NOT NULL LIMIT :limit
"""
COLUMNS = ("hostname", "source", "level")


def levels_up_to(rank: int) -> List[str]:
    """Alle Schreibweisen, die mindestens so dringend sind wie `rank`."""
    return [name for name, order in SEVERITY.items() if order <= rank]


def same_level(name: str) -> List[str]:
    """Alle Schreibweisen derselben Stufe ("warn" -> warning, warn). Unbekanntes bleibt, wie es ist."""
    name = name.strip().lower()
    return list(LEVELS[SEVERITY[name]]) if name in SEVERITY else [name]


def canonical(name: str) -> str:
    """Einheitlicher Name einer Stufe ("WARN" -> "warning"). Unbekanntes bleibt, wie es ist."""
    return same_level(name)[0]


def escape_like(value: str) -> str:
    """Escapt LIKE-Sonderzeichen (%, _, \\), damit Eingaben nicht als Platzhalter wirken.
    NUL faellt weg: das nimmt PostgreSQL in Texten nicht an."""
    return value.translate(_ESCAPE_TABLE)


def contains(column, value: str):
    """Spalte enthaelt `value` (woertlich, Gross-/Kleinschreibung egal)."""
    return column.ilike(f"%{escape_like(value)}%", escape=_ESCAPE)


async def values(db: AsyncSession, column: str, limit: int = MAX_VALUES) -> List[str]:
    """Die vorkommenden Werte von hostname, source oder level - so geschrieben wie in der Tabelle.

    Ueber ALLE Mandanten - nur zum Bilden von Bedingungen, nicht zum Anzeigen,
    solange ein Mandant aktiv ist.
    """
    if column not in COLUMNS:                                       # kommt in den SQL-Text
        raise ValueError(column)
    return list((await db.execute(text(_VALUES.format(column=column)), {"limit": limit})).scalars())


async def column_where(db: AsyncSession, column: str, matches: Callable[[str], bool], otherwise):
    """Bedingung: hostname, source bzw. level ist ein Wert, auf den `matches` zutrifft.
    `otherwise` gilt, wenn es zu viele verschiedene Werte gibt."""
    known = await values(db, column, MAX_VALUES + 1)
    if len(known) > MAX_VALUES:
        return otherwise
    return getattr(Log, column).in_([v for v in known if matches(v)])


async def column_contains(db: AsyncSession, column: str, value: str):
    """Bedingung: die Spalte enthaelt `value` (Gross-/Kleinschreibung egal)."""
    needle = value.lower()
    return await column_where(db, column, lambda v: needle in v.lower(), contains(getattr(Log, column), value))


async def column_equals(db: AsyncSession, column: str, *names: str):
    """Bedingung: die Spalte ist einer dieser Namen (Gross-/Kleinschreibung egal)."""
    wanted = {n.lower() for n in names}
    return await column_where(db, column, lambda v: v.lower() in wanted,
                              func.lower(getattr(Log, column)).in_(sorted(wanted)))


async def device_type_is(db: AsyncSession, name: str):
    """Bedingung: Zeilen von Geraeten dieser Art (ueber die kleine Geraeteliste statt eines Joins)."""
    ids = (await db.execute(select(Agent.id).where(Agent.device_type == name))).scalars().all()
    return Log.agent_id.in_(ids)
