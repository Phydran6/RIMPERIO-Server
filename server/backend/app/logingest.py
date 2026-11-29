# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Logzeilen von Agents speichern (gemeinsam fuer den
#               Log-Agent-Empfang /api/agents/ingest und den RIMPERIO-Agent
#               /api/rmm/agent/logs)
# ==============================================================================
"""
Ein Weg in die Tabelle ``logs`` fuer alles, was per HTTPS kommt.

Frueher stand diese Schleife direkt im Empfang des Log-Agents (main.py). Seit
der RIMPERIO-Agent (Go) die Logs selbst mitschickt, nutzen beide Wege dieselbe
Verarbeitung: Sperrregeln, Dubletten, Wiederholungen zusammenfassen,
Duplikatschluessel, Einfuegen in Stuecken. So sieht eine Zeile in der
Oberflaeche gleich aus - egal, welcher Agent sie geliefert hat.
"""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from . import fritzbox, loghandling
from .models import Agent, Log

# So viele Zeilen gehen hoechstens in EINE INSERT-Anweisung. asyncpg erlaubt
# pro Anweisung maximal 32767 Parameter, eine Logzeile braucht 12. Ohne
# Stueckelung scheiterte jede Lieferung ab etwa 2700 Eintraegen (erlaubt sind
# 5000) mit einem 500 - und ein Sammler, der bei Fehler wiederholt, schickte
# dieselbe Lieferung endlos erneut.
INGEST_INSERT_CHUNK = 1000

# Gleiche Meldungen innerhalb dieses Zeitfensters (Sekunden) werden zu einer
# Zeile mit Anzahl zusammengefasst. 0 = aus.
REPEAT_WINDOW = max(0, int(os.getenv("LOG_REPEAT_WINDOW", "60")))

# Breite der Spalte logs.source. Laengere Angaben werden gekuerzt statt die
# ganze Lieferung abzulehnen (siehe LogIngestEntry.source).
SOURCE_MAX_LENGTH = 100


def to_naive_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Zeitstempel mit Zeitzone auf UTC ohne tzinfo bringen (die DB speichert naiv/UTC)."""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def strip_nul(value: Optional[str]) -> Optional[str]:
    """NUL-Zeichen entfernen.

    PostgreSQL nimmt in Text- und JSONB-Spalten kein NUL an. Ein einziges
    solches Zeichen (kommt in Windows-Ereignistexten und binaeren
    journald-Meldungen vor) liess sonst die ganze Lieferung mit 500 scheitern,
    und der Agent schickte sie immer wieder.
    """
    if value is None:
        return None
    return value.replace("\x00", "")


def dedup_key(hostname: str, timestamp: datetime, event_id: Optional[int], message: str) -> str:
    """Fingerabdruck eines Ereignisses. Gleiche Box + Zeit + Ereignis + Text = gleicher Eintrag."""
    raw = f"{hostname}|{timestamp.isoformat()}|{'' if event_id is None else event_id}|{message}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def store_events(db: AsyncSession, agent: Agent, hostname: str, device_ip: Optional[str],
                       device_type: Optional[str], events: Iterable, via: str = "https") -> int:
    """Speichert die Eintraege einer Lieferung und liefert, wie viele neu sind.

    ``events`` sind Objekte mit den Feldern von ``schemas.LogIngestEntry``
    (level, source, message, timestamp, event_id, group, facility). Der
    Aufrufer committet.
    """
    is_fritzbox = (device_type or "").lower() == "fritzbox"
    now = datetime.utcnow()
    unique_rows = {}   # dedup_key -> Zeile, entfernt Doppelte schon innerhalb einer Lieferung
    plain_rows = []    # ohne Zeitstempel: keine Duplikatpruefung moeglich
    repeats = {}       # (Stufe, Quelle, Text) -> erste Zeile dieser Wiederholung

    await loghandling.refresh_rules()
    for event in events:
        message = strip_nul(event.message)
        level = strip_nul(event.level or "").strip().lower() or None
        source = strip_nul(event.source or "").strip()[:SOURCE_MAX_LENGTH] or None
        if is_fritzbox and (level is None or source is None):
            mapped_level, mapped_source = fritzbox.classify(event.event_id, event.group, event.message)
            level = level or mapped_level
            source = source or mapped_source

        # Sperrregeln (app/loghandling.py): als unnoetig markierte Zeilen gar
        # nicht erst speichern bzw. nur noch als Debug (kuerzeste Frist).
        verdict = loghandling.check(hostname, source or "", level or "info", message or "")
        if verdict == "drop":
            continue
        if verdict == "downgrade":
            level = "debug"
        # Dieselbe Info/Hinweis-Meldung (bis auf Zahlen/IPs) wie vor kurzem
        # schon einmal: hochzaehlen statt neu speichern. Nicht bei der
        # FRITZ!Box - die hat ihren eigenen Duplikat-Schluessel.
        if not is_fritzbox and loghandling.ingest_deduper.seen(agent.id, level or "info", source or "",
                                                               message or ""):
            continue

        # Wiederholungen zusammenfassen statt verwerfen: dieselbe Meldung
        # mehrfach innerhalb von REPEAT_WINDOW wird EINE Zeile mit Anzahl und
        # letztem Zeitpunkt ("5.000x zwischen 19:27 und 19:28"). Die
        # Information bleibt vollstaendig, der Platz nicht. Die FRITZ!Box ist
        # ausgenommen: sie liefert ihren Puffer immer wieder komplett, und
        # dort muss jede Zeile ihren eigenen Duplikat-Schluessel behalten.
        ts = to_naive_utc(event.timestamp)
        collapse = REPEAT_WINDOW > 0 and not is_fritzbox
        if collapse:
            group_key = (level, source, message)
            first = repeats.get(group_key)
            moment = ts or now
            if first is not None and abs((moment - first["timestamp"]).total_seconds()) <= REPEAT_WINDOW:
                extra_first = first["extra_data"]
                extra_first["repeat"] = extra_first.get("repeat", 1) + 1
                extra_first["repeat_last"] = moment.isoformat()
                continue

        extra = {"ingested_via": via}
        if event.event_id is not None:
            extra["event_id"] = event.event_id
        if event.group:
            extra["group"] = strip_nul(event.group)

        row = {
            "agent_id": agent.id,
            "hostname": hostname,
            "ip_address": device_ip,
            "timestamp": ts or now,
            "facility": 1 if event.facility is None else event.facility,
            "level": level or "info",
            "source": source or "unknown",
            "message": message,
            "raw_message": message,
            "extra_data": extra,
            "created_at": now,
            "dedup_key": None,
        }
        if ts is None:
            plain_rows.append(row)
        else:
            key = dedup_key(hostname, ts, event.event_id, message)
            row["dedup_key"] = key
            unique_rows[key] = row
        if collapse:
            repeats[(level, source, message)] = row

    rows = plain_rows + list(unique_rows.values())
    inserted = 0
    for start in range(0, len(rows), INGEST_INSERT_CHUNK):
        stmt = (
            pg_insert(Log).values(rows[start:start + INGEST_INSERT_CHUNK])
            .on_conflict_do_nothing(
                index_elements=[Log.dedup_key],
                index_where=Log.dedup_key.is_not(None),
            )
            .returning(Log.id)
        )
        inserted += len((await db.execute(stmt)).scalars().all())
    return inserted
