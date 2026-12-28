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
Verarbeitung: Rauschfilter, Sperrregeln, Dubletten, Wiederholungen
zusammenfassen, Duplikatschluessel, Einfuegen in einem Rutsch. So sieht eine Zeile in der
Oberflaeche gleich aus - egal, welcher Agent sie geliefert hat.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from datetime import datetime, timezone
from typing import Iterable, Optional

from sqlalchemy import DateTime, Integer, String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import fritzbox, loghandling, logquery, modules, noisefilter
from .models import Agent

# Eine Lieferung ist EINE immer gleiche Anweisung: je Spalte ein Array statt je
# Wert ein Parameter. Die Datenbank bereitet sie einmal vor, und die Zahl der
# Zeilen ist egal (vorher: Anweisung je Lieferung neu gebaut, hoechstens 32767
# Parameter und darum gestueckelt). Zurueck kommt zu jeder neu gespeicherten
# Zeile ihre Nummer in der Lieferung und ihre ID - Letztere braucht die
# Dubletten-Erkennung, um spaeter genau diese Zeile hochzuzaehlen.
_INSERT = text("""
    WITH incoming AS (
        SELECT nextval(CAST(pg_get_serial_sequence('logs', 'id') AS regclass)) AS id, u.*
        FROM unnest(CAST(:timestamps AS timestamp[]), CAST(:facilities AS int[]), CAST(:levels AS text[]),
                    CAST(:sources AS text[]), CAST(:messages AS text[]), CAST(:extras AS text[]),
                    CAST(:dedup_keys AS text[]))
             WITH ORDINALITY AS u(timestamp, facility, level, source, message, extra, dedup_key, nr)
    ), stored AS (
        INSERT INTO logs (id, agent_id, hostname, ip_address, timestamp, facility, level, source,
                          message, extra_data, created_at, dedup_key)
        SELECT id, :agent_id, :hostname, :ip_address, timestamp, facility, level, source,
               message, CAST(extra AS jsonb), :created_at, dedup_key
        FROM incoming
        ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL DO NOTHING
        RETURNING id
    )
    SELECT incoming.nr, stored.id FROM stored JOIN incoming ON incoming.id = stored.id
""").bindparams(bindparam("agent_id", type_=Integer), bindparam("hostname", type_=String),
                bindparam("ip_address", type_=String), bindparam("created_at", type_=DateTime))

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
    (level, source, message, timestamp, event_id, group, facility).
    Gespeichert heisst: committet - samt allem, was der Aufrufer in dieser
    Sitzung schon geaendert hat (Geraet, Schluessel).
    """
    if not modules.active("logs"):          # LogM ausgeschaltet: nichts speichern
        await db.commit()
        return 0
    is_fritzbox = (device_type or "").lower() == "fritzbox"
    now = datetime.utcnow()
    unique_rows = {}   # dedup_key -> Zeile, entfernt Doppelte schon innerhalb einer Lieferung
    plain_rows = []    # ohne Zeitstempel: keine Duplikatpruefung moeglich
    repeats = {}       # (Stufe, Quelle, Text) -> erste Zeile dieser Wiederholung
    noise = Counter()  # Regel -> weggelassene Zeilen

    await loghandling.refresh_rules()
    delivery = loghandling.Delivery(loghandling.ingest_deduper)
    for event in events:
        message = strip_nul(event.message)
        level = logquery.canonical(strip_nul(event.level or "")) or None
        source = strip_nul(event.source or "").strip()[:SOURCE_MAX_LENGTH] or None
        if is_fritzbox and (level is None or source is None):
            mapped_level, mapped_source = fritzbox.classify(event.event_id, event.group, event.message)
            level = level or mapped_level
            source = source or mapped_source

        # Rauschfilter: bekannte Routine (app/lognoise.json). Der Agent wendet
        # ihn schon selbst an - hier greift er fuer aeltere Agents und Sammler.
        # Die FRITZ!Box liefert nur, was man dort eingestellt hat.
        rule = None if is_fritzbox else noisefilter.FILTER.check(
            source or "", level or "info", message or "", event.event_id)
        if rule is not None:
            if rule.drop:
                noise[rule.id] += 1
                continue
            level = "info"

        # Sperrregeln (app/loghandling.py): als unnoetig markierte Zeilen gar
        # nicht erst speichern bzw. nur noch als Debug (kuerzeste Frist).
        verdict = loghandling.check(hostname, source or "", level or "info", message or "")
        if verdict == "drop":
            continue
        if verdict == "downgrade":
            level = "debug"
        ts = to_naive_utc(event.timestamp)
        # Dieselbe Info/Hinweis-Meldung (bis auf Zahlen/IPs) wie vor kurzem
        # schon einmal: hochzaehlen statt neu speichern. Nicht bei der
        # FRITZ!Box - die hat ihren eigenen Duplikat-Schluessel.
        similar = None if is_fritzbox else delivery.key(agent.id, level or "info", source or "", message or "")
        if delivery.seen(similar, ts or now):
            continue

        # Wiederholungen zusammenfassen statt verwerfen: dieselbe Meldung
        # mehrfach innerhalb von REPEAT_WINDOW wird EINE Zeile mit Anzahl und
        # letztem Zeitpunkt ("5.000x zwischen 19:27 und 19:28"). Die
        # Information bleibt vollstaendig, der Platz nicht. Die FRITZ!Box ist
        # ausgenommen: sie liefert ihren Puffer immer wieder komplett, und
        # dort muss jede Zeile ihren eigenen Duplikat-Schluessel behalten.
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

        # raw_message bleibt leer: die Zeile kam genau so an, wie sie in
        # `message` steht. Sie ein zweites Mal zu speichern, kostete nur Platz
        # (gelesen wird ueber Log.raw_message, das den Text dann einsetzt).
        row = {
            "timestamp": ts or now,
            "facility": 1 if event.facility is None else event.facility,
            "level": level or "info",
            "source": source or "unknown",
            "message": message,
            "extra_data": extra,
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
        if similar is not None:
            delivery.first[similar] = row

    rows = plain_rows + list(unique_rows.values())
    inserted = await _insert(db, agent.id, hostname, device_ip, now, rows) if rows else 0
    await db.commit()
    delivery.stored()
    noisefilter.count(agent.id, noise)
    return inserted


async def _insert(db: AsyncSession, agent_id: int, hostname: str, device_ip: Optional[str],
                  now: datetime, rows: list) -> int:
    """Speichert die Zeilen und traegt in jede neu gespeicherte ihre `id` ein."""
    result = await db.execute(_INSERT, {
        "agent_id": agent_id, "hostname": hostname, "ip_address": device_ip, "created_at": now,
        "timestamps": [r["timestamp"] for r in rows],
        "facilities": [r["facility"] for r in rows],
        "levels": [r["level"] for r in rows],
        "sources": [r["source"] for r in rows],
        "messages": [r["message"] for r in rows],
        "extras": [json.dumps(r["extra_data"], ensure_ascii=False) for r in rows],
        "dedup_keys": [r["dedup_key"] for r in rows],
    })
    stored = result.all()
    for nr, log_id in stored:
        rows[nr - 1]["id"] = log_id
    return len(stored)
