# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.07.03.46
# Beschreibung: RIMPERIO - Schema beim Start nachziehen, ohne unnoetige Sperren
# ==============================================================================
"""Spalten nachziehen, die mit einer neueren Fassung dazukamen.

`ALTER TABLE ... ADD COLUMN IF NOT EXISTS` nimmt die ACCESS-EXCLUSIVE-Sperre
auch dann, wenn die Spalte laengst da ist. Laeuft beim Start gerade eine
Sicherung (pg_dump haelt ACCESS SHARE auf jeder Tabelle), wartet der Start auf
ihr Ende - und hinter ihm jede weitere Abfrage auf die Tabelle, bei `logs`
also auch der gesamte Log-Eingang. Darum hier zuerst ein Blick in den Katalog:
gibt es nichts zu tun, wird die Tabelle nicht angefasst.

Tabellen- und Spaltennamen sind immer feste Konstanten aus dem Quelltext, nie
eine Eingabe.
"""

from __future__ import annotations

import logging
from typing import Iterable

logger = logging.getLogger("rimperio.schema")

# Spalten, die `users` nach der ersten Fassung bekommen hat. Sie muessen stehen,
# BEVOR irgendetwas den Benutzer laedt: SQLAlchemy fragt immer alle Spalten des
# Modells ab. (Fehlten die mfa_-Spalten noch, scheiterte beim allerersten Start
# der Tausch des Standardpassworts - admin/admin blieb gueltig.)
USER_COLUMNS = (
    "auth_source VARCHAR(20) NOT NULL DEFAULT 'local'",
    "must_change_password BOOLEAN NOT NULL DEFAULT FALSE",
    "mfa_enabled BOOLEAN NOT NULL DEFAULT FALSE",
    "mfa_secret VARCHAR(64)",
    "mfa_failed_count INTEGER NOT NULL DEFAULT 0",
    "mfa_locked_until TIMESTAMP",
)


async def existing_columns(conn, table: str) -> dict:
    """Spalten einer Tabelle als {name: typ}; leer, wenn es sie nicht gibt."""
    rows = await conn.exec_driver_sql(
        "SELECT attname, format_type(atttypid, atttypmod) FROM pg_attribute "
        f"WHERE attrelid = to_regclass('{table}') AND attnum > 0 AND NOT attisdropped")
    return {name: kind for name, kind in rows}


async def add_columns(conn, table: str, columns: Iterable[str]) -> list:
    """Ergaenzt fehlende Spalten ("name TYP ..."); liefert, was dazukam.

    Fehlt die Tabelle ganz, passiert nichts - ihr eigener Start-Schritt legt sie
    samt Spalten an.
    """
    have = await existing_columns(conn, table)
    if not have:
        return []
    added = []
    for definition in columns:
        name = definition.split(None, 1)[0]
        if name in have:
            continue
        await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {definition}")
        added.append(name)
    if added:
        logger.info("%s: Spalten ergänzt: %s", table, ", ".join(added))
    return added


async def set_type(conn, table: str, column: str, kind: str) -> bool:
    """Aendert den Typ einer Spalte - aber nur, wenn er noch ein anderer ist.
    `kind` in der Schreibweise von format_type, z. B. "character varying(128)"."""
    have = await existing_columns(conn, table)
    if column not in have or have[column] == kind:
        return False
    await conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE {kind}")
    logger.info("%s.%s: Typ %s -> %s", table, column, have[column], kind)
    return True


async def drop_not_null(conn, table: str, column: str) -> bool:
    """Erlaubt NULL in einer Spalte - wieder nur, wenn es noch noetig ist."""
    strict = (await conn.exec_driver_sql(
        "SELECT 1 FROM pg_attribute "
        f"WHERE attrelid = to_regclass('{table}') AND attname = '{column}' "
        "AND NOT attisdropped AND attnotnull")).first()
    if not strict:
        return False
    await conn.exec_driver_sql(f"ALTER TABLE {table} ALTER COLUMN {column} DROP NOT NULL")
    return True
