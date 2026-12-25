# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.11.29.05
# Beschreibung: RIMPERIO - Logs API Endpoints
# ==============================================================================

import csv
import io
import json
import logging
import os
import asyncio
import time
from datetime import datetime, timedelta
from collections import Counter, OrderedDict
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select, func, desc, or_
from sqlalchemy.ext.asyncio import AsyncSession
from ..database import get_db, async_session
from ..logingest import strip_nul, to_naive_utc
from ..models import Log, Agent
from ..schemas import LogResponse, LogDetailResponse, LogListResponse, LogStatsResponse
from ..auth import get_current_user
from .. import logparse, logquery, tenancy

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/logs", tags=["Logs"])

# Neueste zuerst; bei gleichem Zeitstempel entscheidet die ID. Ohne sie ist die
# Reihenfolge offen, und beim Blaettern fehlen Zeilen oder kommen doppelt.
NEWEST_FIRST = (desc(Log.timestamp), desc(Log.id))

# Columns die die Logliste wirklich braucht (reduziert I/O)
LIST_COLUMNS = (
    Log.id,
    Log.hostname,
    Log.ip_address,
    Log.timestamp,
    Log.level,
    Log.source,
    Log.message,
    # Zusammengefasste Wiederholungen ("5.000x"): steht in extra_data, wird
    # hier als eigene kleine Spalte mitgegeben statt das ganze JSON.
    Log.extra_data["repeat"].as_integer().label("repeat"),
)

# Dieselbe Liste, aber mit allem, was der Anzeige-Parser braucht.
# Bewusst getrennt: `raw_message` ist die mit Abstand groesste Spalte, und wer
# nur ueberfliegen will, soll sie nicht bei jeder Seite mitschleppen.
READABLE_COLUMNS = LIST_COLUMNS + (Log.raw_message, Log.facility, Log.extra_data)

# Wie viele Zeilen hoechstens durch den Parser gehen. Das Zerlegen ist reine
# Textarbeit im Arbeitsspeicher (ein paar Mikrosekunden je Zeile), aber bei
# 1000 Zeilen pro Seite summiert sich auch das - und niemand liest 1000 Zeilen
# am Stueck.
MAX_READABLE_ROWS = 300


def _readable_items(rows: list) -> list:
    """Haengt jeder Zeile ihre lesbare Fassung an.

    Die Rohzeile wandert mit in die Antwort: wenn die Erkennung danebenliegt,
    muss man sehen koennen, was wirklich ankam. Genau deshalb aendert der
    Parser auch nie etwas in der Datenbank - er stellt nur anders dar.
    """
    items = []
    for row in rows:
        item = dict(row)
        parsed = logparse.parse_log_row(item)
        item["parsed"] = {
            "summary": parsed["summary"],
            "format": parsed["format"],
            "readable": parsed["readable"],
            "highlights": parsed["highlights"],
            "fields": parsed["fields"],
            "meta": parsed["meta"],
            # Klartext (logexplain): Kategorie, Hinweis, Rauschen, Originaltext
            "category": parsed.get("category"),
            "category_label": parsed.get("category_label"),
            "explain": parsed.get("explain"),
            "original": parsed.get("original"),
        }
        # facility und extra_data haben ihren Dienst getan - sie stecken jetzt
        # in `parsed` und muessen nicht doppelt ueber die Leitung.
        item.pop("facility", None)
        item.pop("extra_data", None)
        items.append(item)
    return items

# Kleiner In-Memory-Cache für Dashboard-Stats, um wiederholte Aufrufe zu entlasten
# Je Mandanten-Ansicht ein eigener Eintrag (Schluessel: tenancy.current()) -
# sonst saehe ein Kunde 30 Sekunden lang die Zahlen der ganzen Instanz.
_stats_cache: dict = {}
_stats_cache_lock = asyncio.Lock()
_stats_cache_ttl = int(os.getenv("LOG_STATS_CACHE_SECONDS", "30"))


# ==============================================================================
# Logtypen: Schweregrad-Gruppen, Kategorien, Facilities
# ==============================================================================

# Auswahl fuer das UI: "ab diesem Schweregrad und dringender".
# Die keys muessen in logquery.SEVERITY stehen - daraus wird die Levelliste gebildet.
SEVERITY_GROUPS = [
    {"key": "critical", "label": "Nur kritisch"},
    {"key": "error", "label": "Fehler und dringender"},
    {"key": "warning", "label": "Warnungen und dringender"},
    {"key": "notice", "label": "Notice und dringender"},
    {"key": "info", "label": "Info und dringender"},
]

# Facility-Nummern nach RFC 5424.
FACILITY_NAMES = {
    0: "kern", 1: "user", 2: "mail", 3: "daemon", 4: "auth", 5: "syslog",
    6: "lpr", 7: "news", 8: "uucp", 9: "cron", 10: "authpriv", 11: "ftp",
    12: "ntp", 13: "audit", 14: "alert", 15: "clock",
    16: "local0", 17: "local1", 18: "local2", 19: "local3",
    20: "local4", 21: "local5", 22: "local6", 23: "local7",
}

# Fachliche Kategorien: Treffer ueber Facility ODER Dienstname (source).
LOG_CATEGORIES = {
    "auth": {
        "label": "Anmeldung & Rechte",
        "facilities": [4, 10],
        "sources": ["sshd", "sshd-session", "sudo", "su", "login", "polkit", "polkitd",
                    "systemd-logind", "pam_unix", "gdm-password", "security",
                    "fritzbox-auth"],
    },
    "kernel": {
        "label": "Kernel",
        "facilities": [0],
        "sources": ["kernel"],
    },
    "network": {
        "label": "Netzwerk",
        "facilities": [12],
        "sources": ["networkmanager", "dhclient", "dhcpcd", "dhcpd", "systemd-networkd",
                    "systemd-resolved", "wpa_supplicant", "netplan", "named", "chronyd", "ntpd",
                    "fritzbox-net", "fritzbox-wlan"],
    },
    "firewall": {
        "label": "Firewall & Abwehr",
        "facilities": [],
        "sources": ["ufw", "iptables", "nftables", "firewalld", "fail2ban", "fail2ban-server"],
    },
    "container": {
        "label": "Container",
        "facilities": [],
        "sources": ["docker", "dockerd", "containerd", "podman", "kubelet"],
    },
    "cron": {
        "label": "Zeitpläne (Cron)",
        "facilities": [9],
        "sources": ["cron", "crond", "anacron", "systemd-cron"],
    },
    "mail": {
        "label": "Mail",
        "facilities": [2],
        "sources": ["postfix", "dovecot", "sendmail", "exim", "opendkim"],
    },
    "system": {
        "label": "System & Dienste",
        "facilities": [3, 5],
        "sources": ["systemd", "init", "rsyslogd", "syslog-ng", "systemd-journald", "journald",
                    "fritzbox-sys"],
    },
    "audit": {
        "label": "Audit",
        "facilities": [13],
        "sources": ["auditd", "audit", "fritzbox-audit"],
    },
}


async def _category_condition(db: AsyncSession, category: str):
    """Bedingung für eine Logtyp-Kategorie (Facility ODER bekannter Dienstname)."""
    entry = LOG_CATEGORIES.get(category.strip().lower())
    if not entry:
        raise HTTPException(status_code=400, detail=f"Unbekannte Kategorie: {category}")
    by_source = await logquery.column_equals(db, "source", *entry["sources"])
    if not entry["facilities"]:
        return by_source
    return or_(Log.facility.in_(entry["facilities"]), by_source)


class LogFilter:
    """Die Filter der Log-Ansicht - dieselben fuer Liste, Anzahl und Export."""

    def __init__(
        self,
        hostname: Optional[str] = Query(None),
        level: Optional[str] = Query(None),
        source: Optional[str] = Query(None),
        search: Optional[str] = Query(None),
        start_date: Optional[datetime] = Query(None, description="Ohne Zeitzone gilt UTC"),
        end_date: Optional[datetime] = Query(None, description="Ohne Zeitzone gilt UTC"),
        hostname_exact: bool = Query(False, description="Hostname exakt statt als Teilstring vergleichen"),
        min_severity: Optional[str] = Query(None, description="Schweregrad-Gruppe: dieses Level und alles Dringendere"),
        category: Optional[str] = Query(None, description="Logtyp-Kategorie, siehe /api/logs/filter-options"),
        facility: Optional[int] = Query(None, ge=0, le=23, description="Syslog-Facility (0-23)"),
        device_type: Optional[str] = Query(None, description="Geräteart, z.B. linux_agent, windows_agent, syslog"),
    ):
        def clean(value: Optional[str]) -> Optional[str]:
            return (strip_nul(value) or "").strip() or None

        self.hostname = clean(hostname)
        self.level = clean(level)
        self.source = clean(source)
        self.search = clean(search)
        # Die Oberflaeche schickt "...Z". Die Datenbank speichert UTC ohne Zone,
        # und beides miteinander zu vergleichen lehnt der Treiber ab.
        self.start_date = to_naive_utc(start_date)
        self.end_date = to_naive_utc(end_date)
        self.hostname_exact = hostname_exact
        self.min_severity = clean(min_severity)
        self.category = clean(category)
        self.facility = facility
        self.device_type = clean(device_type)

    def key(self) -> tuple:
        """Gleiche Filter, gleicher Schluessel (fuer den Zwischenspeicher)."""
        return tuple(vars(self).values())

    def active(self) -> bool:
        return any(v is not None for k, v in vars(self).items() if k != "hostname_exact")

    async def conditions(self, db: AsyncSession) -> list:
        where = []
        if self.hostname:
            # Exakt fuer die Geraete-Ansicht: "srv1" soll nicht auch "srv10" ziehen.
            match = logquery.column_equals if self.hostname_exact else logquery.column_contains
            where.append(await match(db, "hostname", self.hostname))
        if self.level:
            where.append(await logquery.column_equals(db, "level", *logquery.same_level(self.level)))
        if self.source:
            where.append(await logquery.column_contains(db, "source", self.source))
        if self.search:
            where.append(logquery.contains(Log.message, self.search))
        if self.start_date:
            where.append(Log.timestamp >= self.start_date)
        if self.end_date:
            where.append(Log.timestamp <= self.end_date)
        if self.min_severity:
            rank = logquery.SEVERITY.get(self.min_severity.lower())
            if rank is None:
                raise HTTPException(status_code=400, detail=f"Unbekannter Schweregrad: {self.min_severity}")
            where.append(await logquery.column_equals(db, "level", *logquery.levels_up_to(rank)))
        if self.category:
            where.append(await _category_condition(db, self.category))
        if self.facility is not None:
            where.append(Log.facility == self.facility)
        if self.device_type:
            where.append(await logquery.device_type_is(db, self.device_type))
        return where


# Wie viele Treffer? Zaehlen kostet auf Millionen Zeilen weit mehr als die
# Seite selbst - und beim Blaettern bleibt die Frage dieselbe.
_COUNT_SECONDS = 30
_COUNT_ENTRIES = 256
_counts: "OrderedDict[tuple, tuple]" = OrderedDict()                # Schluessel -> (gilt bis, Anzahl)


async def _count(db: AsyncSession, filters: LogFilter, where: Optional[list] = None) -> int:
    """Anzahl der Treffer; ohne Filter die Schaetzung der Datenbank."""
    if not filters.active():
        return await tenancy.log_total(db)
    key = (tenancy.current(), filters.key())
    hit = _counts.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    if where is None:
        where = await filters.conditions(db)
    total = (await db.execute(select(func.count()).select_from(Log).where(*where))).scalar() or 0
    _counts[key] = (time.monotonic() + _COUNT_SECONDS, total)
    _counts.move_to_end(key)
    while len(_counts) > _COUNT_ENTRIES:
        _counts.popitem(last=False)
    return total


@router.get("", response_model=LogListResponse)
async def list_logs(
    filters: LogFilter = Depends(),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=1000),
    readable: bool = Query(False, description="Zeilen zusätzlich lesbar aufbereitet zurückgeben"),
    total: bool = Query(True, description="false: ohne Gesamtzahl (null) - viel schneller, siehe /api/logs/count"),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user)
):
    # Nur wenn wirklich lesbar gewuenscht ist, kommen die dicken Spalten mit.
    use_readable = readable and page_size <= MAX_READABLE_ROWS
    columns = READABLE_COLUMNS if use_readable else LIST_COLUMNS

    where = await filters.conditions(db)
    offset = (page - 1) * page_size
    rows = (await db.execute(
        select(*columns).where(*where).order_by(*NEWEST_FIRST).offset(offset).limit(page_size)
    )).mappings().all()

    if len(rows) < page_size and (rows or page == 1):
        count = offset + len(rows)                                  # letzte Seite: die Anzahl steht damit fest
    else:
        count = await _count(db, filters, where) if total else None

    items = _readable_items(rows) if use_readable else [dict(row) for row in rows]
    return LogListResponse(items=items, total=count, page=page, page_size=page_size)


@router.get("/count")
async def count_logs(filters: LogFilter = Depends(), db: AsyncSession = Depends(get_db),
                     _=Depends(get_current_user)) -> dict:
    """Wie viele Zeilen treffen die Filter? Getrennt von der Liste, damit die sofort da ist."""
    return {"total": await _count(db, filters)}


@router.get("/filter-options")
async def get_filter_options(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Gibt die eindeutigen Werte für Hostname, Source und Level zurück (für Dropdown-Filter)."""
    # Hostnames aus der agents-Tabelle: wenige Zeilen statt Millionen Logs
    hostnames = (await db.execute(
        select(Agent.hostname).where(Agent.hostname.isnot(None)).distinct().order_by(Agent.hostname)
    )).scalars().all()
    if tenancy.current() is None:
        sources = await logquery.values(db, "source")
        levels = await logquery.values(db, "level")
    else:
        # `values` sieht alle Mandanten - hier darf nur stehen, was dieser hat.
        sources = (await db.execute(
            select(Log.source).where(Log.source.isnot(None)).distinct().order_by(Log.source)
        )).scalars().all()
        levels = (await db.execute(select(Log.level).where(Log.level.isnot(None)).distinct())).scalars().all()
    # Geraetearten aus der agents-Tabelle (wenige Zeilen)
    device_types = (await db.execute(
        select(Agent.device_type).where(Agent.device_type.isnot(None)).distinct().order_by(Agent.device_type)
    )).scalars().all()

    return {
        "hostnames": hostnames,
        "sources": sources,
        # Jede Stufe einmal, dringendste zuerst - der Filter findet alle Schreibweisen.
        "levels": sorted({logquery.canonical(v) for v in levels if v},
                         key=lambda v: (logquery.SEVERITY.get(v, 99), v)),
        "device_types": device_types,
        # Logtypen: feste Listen, damit kein DISTINCT ueber die grosse logs-Tabelle noetig ist
        "severities": [{"key": g["key"], "label": g["label"]} for g in SEVERITY_GROUPS],
        "categories": [{"key": key, "label": entry["label"]} for key, entry in LOG_CATEGORIES.items()],
        "facilities": [{"value": number, "label": f"{name} ({number})"} for number, name in sorted(FACILITY_NAMES.items())],
    }


@router.get("/recent", response_model=List[LogResponse])
async def get_recent_logs(limit: int = Query(10, ge=1, le=100),
                          readable: bool = Query(False, description="Lesbar aufbereitet"),
                          db: AsyncSession = Depends(get_db),
                          _=Depends(get_current_user), response: Response = None):
    columns = READABLE_COLUMNS if readable else LIST_COLUMNS
    rows = (await db.execute(select(*columns).order_by(*NEWEST_FIRST).limit(limit))).mappings().all()
    items = _readable_items(rows) if readable else [dict(row) for row in rows]
    if response is not None:
        response.headers["Cache-Control"] = "private, max-age=15"
    return items


@router.get("/stats", response_model=LogStatsResponse)
async def get_log_stats(db: AsyncSession = Depends(get_db), _=Depends(get_current_user), response: Response = None):
    """Schnelle Dashboard-Stats mit kurzem Cache, um DB-Last zu senken."""
    key = tenancy.current()
    now = datetime.utcnow()
    hit = _stats_cache.get(key)
    if hit and now < hit[0]:
        return hit[1]

    async with _stats_cache_lock:
        now = datetime.utcnow()
        hit = _stats_cache.get(key)
        if hit and now < hit[0]:
            return hit[1]

        today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

        # Ein Durchgang ueber die Zeilen von heute; Summen je Stufe und Dienst daraus.
        level = func.lower(func.coalesce(Log.level, "unknown"))
        groups = (await db.execute(
            select(level, Log.source, func.count()).where(Log.timestamp >= today).group_by(level, Log.source)
        )).all()
        by_level, sources = Counter(), Counter()
        for name, source, n in groups:
            by_level[name] += n
            sources[source or "–"] += n

        # Gesamtzahl aus der Schaetzung der Datenbank (sofort)
        total = await tenancy.log_total(db)

        unique = (await db.execute(select(func.count(Agent.id)))).scalar() or 0

        stats = LogStatsResponse(
            total_logs=total,
            logs_today=sum(by_level.values()),
            logs_by_level=dict(by_level),
            logs_by_source=dict(sources.most_common(10)),
            unique_hosts=unique
        )

        _stats_cache[key] = (datetime.utcnow() + timedelta(seconds=_stats_cache_ttl), stats)
        if response is not None:
            response.headers["Cache-Control"] = f"private, max-age={_stats_cache_ttl}"
        return stats


# ==============================================================================
# Export (CSV / JSON)
# ==============================================================================

EXPORT_COLUMNS = ("id", "timestamp", "hostname", "ip_address", "level", "source", "message")

# So viel Text sammeln, bevor ein Stueck auf die Leitung geht.
_EXPORT_CHUNK = 32768

# Werte, die mit diesen Zeichen beginnen, interpretiert Excel/Calc als Formel.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_value(value):
    """Datum lesbar machen und Formel-Injection in Tabellenkalkulationen verhindern."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    text_value = str(value)
    if text_value.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text_value
    return text_value


async def _stream_export_rows(query):
    """Treffer zeilenweise liefern.

    Bewusst eine EIGENE Session: die per Depends injizierte Session ist beim
    Abarbeiten einer StreamingResponse bereits geschlossen (FastAPI >= 0.106).
    """
    async with async_session() as session:
        result = await session.stream(query.execution_options(yield_per=1000))
        async for row in result.mappings():
            yield row


async def _csv_generator(query):
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    # BOM (U+FEFF), damit Excel UTF-8 (Umlaute) korrekt erkennt
    yield "﻿" + buffer.getvalue()
    buffer.seek(0)
    buffer.truncate(0)

    async for row in _stream_export_rows(query):
        writer.writerow([_csv_value(row[column]) for column in EXPORT_COLUMNS])
        if buffer.tell() > _EXPORT_CHUNK:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)

    if buffer.tell():
        yield buffer.getvalue()


async def _json_generator(query):
    chunk, size, separator = ["["], 1, ""
    async for row in _stream_export_rows(query):
        item = {}
        for column in EXPORT_COLUMNS:
            value = row[column]
            item[column] = value.isoformat() if isinstance(value, datetime) else value
        chunk.append(separator + json.dumps(item, ensure_ascii=False))
        size += len(chunk[-1])
        separator = ","
        if size > _EXPORT_CHUNK:
            yield "".join(chunk)
            chunk, size = [], 0
    chunk.append("]")
    yield "".join(chunk)


@router.get("/export")
async def export_logs(
    filters: LogFilter = Depends(),
    format: str = Query("csv", pattern="^(csv|json)$"),
    limit: int = Query(50000, ge=1, le=500000, description="Maximale Zeilenzahl im Export"),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    """Exportiert die aktuell gefilterten Logs als CSV oder JSON (gestreamt)."""
    query = (select(*(getattr(Log, column) for column in EXPORT_COLUMNS))
             .where(*await filters.conditions(db)).order_by(*NEWEST_FIRST).limit(limit))

    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")

    if format == "json":
        return StreamingResponse(
            _json_generator(query),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="rimperio-logs-{stamp}.json"'},
        )

    return StreamingResponse(
        _csv_generator(query),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="rimperio-logs-{stamp}.csv"'},
    )


@router.get("/{log_id}/parsed")
async def get_log_parsed(log_id: int, db: AsyncSession = Depends(get_db),
                         _=Depends(get_current_user)):
    """Dieselbe Zeile, aber zerlegt: Zusammenfassung, Felder, Abzeichen.

    Die Rohzeile kommt unveraendert mit - wenn die Erkennung danebenliegt, muss
    man nachsehen koennen, was wirklich ankam. Der Parser fasst die Datenbank
    nicht an, er stellt nur anders dar.
    """
    result = await db.execute(select(Log).where(Log.id == log_id))
    log = result.scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Log nicht gefunden")

    return {
        "id": log.id,
        "timestamp": log.timestamp,
        "hostname": log.hostname,
        "ip_address": log.ip_address,
        "level": log.level,
        "source": log.source,
        "message": log.message,
        "raw_message": log.raw_message,
        "extra_data": log.extra_data or {},
        "parsed": logparse.parse_log_row(log),
    }


@router.get("/{log_id}", response_model=LogDetailResponse)
async def get_log(log_id: int, db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    result = await db.execute(select(Log).where(Log.id == log_id))
    log = result.scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Log nicht gefunden")
    return log
