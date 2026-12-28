# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.21.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Dienste-Status: sind alle Teile des Servers online?
# ==============================================================================
"""
Der Dienste-Status (Seite "Dienste & Endpunkte" in der Oberflaeche).

Der Unterschied zum Systemcheck (app/diagnostics.py):

* Der **Systemcheck** laeuft auf Knopfdruck, dauert Sekunden, rechnet ueber die
  Datenbank, fragt GitHub und den Host und bewertet auch Sicherheit und
  Einstellungen.
* Der **Dienste-Status** beantwortet nur: *antwortet jeder Teil des Servers?*
  Jede Probe ist ein einziger kurzer Griff (TCP-Verbindung, ein HTTP-Aufruf,
  ``SELECT 1``) mit hartem Zeitlimit, alle laufen gleichzeitig. Das Ergebnis
  wird ein paar Sekunden zwischengespeichert, damit eine Seite, die sich alle
  30 Sekunden selbst aktualisiert, den Server nicht beschaeftigt.

Jede Probe liefert ein ``Probe``-Ergebnis:

  status    ok | warn | fail | skip
  summary   ein kurzer Befund ("antwortet in 3 ms")
  detail    woran gemessen wurde (Adresse, Fehlertext)
  latency   Antwortzeit der Probe in Millisekunden (falls gemessen)
  values    Zahlen fuer die Oberflaeche (Version, Geraete online, ...)

Welche Endpunkte zu einem Dienst gehoeren und wie man ihn selbst prueft, steht
in der Oberflaeche (views/ServiceStatus.vue) - das ist Dokumentation, keine
Messung.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Awaitable, Callable, List, Optional

import httpx
import psutil
from sqlalchemy import func, select, text

from . import diskguard, modules, watchdog
from .config import settings

logger = logging.getLogger("rimperio.status")

PROBE_TIMEOUT = float(os.getenv("STATUS_PROBE_TIMEOUT", "3"))
CACHE_SECONDS = float(os.getenv("STATUS_CACHE_SECONDS", "10"))
DB_LATENCY_WARN_MS = float(os.getenv("CHECK_DB_LATENCY_WARN_MS", "250"))
ONLINE_MINUTES = 5

# Adressen der Dienste im Docker-Netz (docker-compose.yml, Aliasse).
FRONTEND_URL = os.getenv("STATUS_FRONTEND_URL", "http://frontend:80/")
SYSLOG_HOST = os.getenv("STATUS_SYSLOG_HOST", "syslog")
SYSLOG_PORT = int(os.getenv("STATUS_SYSLOG_PORT", "514"))
GUACD_HOST = os.getenv("GUACD_HOST", "guacd")
GUACD_PORT = int(os.getenv("GUACD_PORT", "4822"))

_STARTED = time.time()


@dataclass
class Probe:
    id: str
    name: str
    group: str
    status: str = "ok"
    summary: str = ""
    detail: str = ""
    latency_ms: Optional[float] = None
    critical: bool = True
    values: dict = field(default_factory=dict)


# =============================================================================
# Helfer
# =============================================================================
def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


async def _tcp(host: str, port: int) -> tuple[Optional[str], float]:
    """(Fehlertext oder None, Antwortzeit in ms)."""
    started = time.perf_counter()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port),
                                           timeout=PROBE_TIMEOUT)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return None, _ms(started)
    except asyncio.TimeoutError:
        return f"keine Antwort nach {PROBE_TIMEOUT:.0f} s", _ms(started)
    except Exception as exc:
        return (str(exc) or exc.__class__.__name__), _ms(started)


def _ago(moment: Optional[datetime]) -> str:
    if not moment:
        return "nie"
    seconds = max(0, int((datetime.utcnow() - moment).total_seconds()))
    if seconds < 90:
        return f"vor {seconds} s"
    if seconds < 5400:
        return f"vor {seconds // 60} min"
    if seconds < 172800:
        return f"vor {seconds // 3600} h"
    return f"vor {seconds // 86400} Tagen"


def _db_address() -> str:
    from urllib.parse import urlsplit
    try:
        split = urlsplit(settings.database_url)
        return f"{split.hostname or settings.db_host}:{split.port or settings.db_port}"
    except Exception:
        return f"{settings.db_host}:{settings.db_port}"


def _parse_iso(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", ""))
    except ValueError:
        return None


# =============================================================================
# Proben
# =============================================================================
def _off(probe_id: str, title: str, group: str, module: str) -> Probe:
    """Gehoert zu einem ausgeschalteten Modul (app/modules.py) - kein Fehler."""
    return Probe(probe_id, title, group, "skip", "Modul ausgeschaltet",
                 f"{module} ist aus (Einstellungen → Module).", critical=False)


async def probe_api() -> Probe:
    uptime = int(time.time() - _STARTED)
    return Probe("api", "Backend-API", "Kern", "ok",
                 f"Version {settings.app_version}",
                 f"FastAPI antwortet, läuft seit {timedelta(seconds=uptime)}.",
                 values={"version": settings.app_version, "uptime_seconds": uptime,
                         "pid": os.getpid()})


async def probe_database() -> Probe:
    from .database import async_session

    started = time.perf_counter()
    try:
        async with async_session() as session:
            await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=PROBE_TIMEOUT)
    except asyncio.TimeoutError:
        return Probe("database", "Datenbank (PostgreSQL)", "Kern", "fail",
                     "Keine Antwort", f"SELECT 1 nach {PROBE_TIMEOUT:.0f} s abgebrochen.",
                     _ms(started))
    except Exception as exc:
        return Probe("database", "Datenbank (PostgreSQL)", "Kern", "fail",
                     "Nicht erreichbar", str(exc)[:300], _ms(started))
    latency = _ms(started)
    status = "warn" if latency > DB_LATENCY_WARN_MS else "ok"
    return Probe("database", "Datenbank (PostgreSQL)", "Kern", status,
                 f"Antwortet in {latency:.0f} ms",
                 f"SELECT 1 auf {_db_address()}"
                 + (f" - langsamer als {DB_LATENCY_WARN_MS:.0f} ms." if status == "warn" else "."),
                 latency)


async def probe_ingest() -> Probe:
    """Sammelt RIMPERIO? Das weiss der Wachhund (app/watchdog.py)."""
    if not modules.active("logs"):
        return _off("ingest", "Log-Eingang", "Kern", "LogM")
    state = watchdog.snapshot()
    problems = watchdog.problems()
    last = _parse_iso(state.get("last_log_at"))
    checked = _parse_iso(state.get("checked_at"))
    disk = diskguard.usage()["percent"]
    values = {"last_log_at": state.get("last_log_at"), "problems": problems,
              "disk_percent": disk, "floods": state.get("floods") or {}}

    if checked is None:
        return Probe("ingest", "Log-Eingang", "Kern", "warn", "Noch nicht geprüft",
                     "Der Wachhund hat seit dem Start noch keine Runde gedreht.", values=values)
    if "ingest_blocked" in problems:
        return Probe("ingest", "Log-Eingang", "Kern", "fail", "Annahme gestoppt",
                     f"Platte zu {disk} % belegt - es werden keine Logs angenommen.", values=values)
    if "database" in problems:
        return Probe("ingest", "Log-Eingang", "Kern", "fail", "Es wird nichts gespeichert",
                     "Die Datenbank antwortet dem Wachhund nicht.", values=values)
    if "silence" in problems:
        return Probe("ingest", "Log-Eingang", "Kern", "warn", "Funkstille",
                     f"Letzter Log {_ago(last)} - länger als eingestellt.", values=values)
    if "flood" in problems:
        hosts = ", ".join(sorted((state.get("floods") or {}).keys())[:5])
        return Probe("ingest", "Log-Eingang", "Kern", "warn", "Ein Gerät flutet",
                     f"Ungewöhnlich viele Logs von: {hosts}.", values=values)
    return Probe("ingest", "Log-Eingang", "Kern", "ok", f"Letzter Log {_ago(last)}",
                 f"Wachhund zuletzt {_ago(checked)}, Platte {disk} % belegt.", values=values)


async def probe_workers() -> Probe:
    """Laufen die Hintergrundaufgaben? Merkmal: der Wachhund dreht seine Runden."""
    state = watchdog.snapshot()
    checked = _parse_iso(state.get("checked_at"))
    limit = watchdog.CHECK_INTERVAL * 3
    tasks = len([t for t in asyncio.all_tasks() if not t.done()])
    values = {"tasks": tasks, "watchdog_interval": watchdog.CHECK_INTERVAL,
              "checked_at": state.get("checked_at")}
    if checked is None:
        uptime = time.time() - _STARTED
        status = "warn" if uptime > limit else "ok"
        return Probe("workers", "Hintergrundaufgaben", "Kern", status,
                     "Starten noch" if status == "ok" else "Wachhund lief nie",
                     f"{tasks} Aufgaben aktiv.", values=values)
    age = (datetime.utcnow() - checked).total_seconds()
    if age > limit:
        return Probe("workers", "Hintergrundaufgaben", "Kern", "fail", "Hängen",
                     f"Letzte Runde des Wachhunds {_ago(checked)} (erwartet alle "
                     f"{watchdog.CHECK_INTERVAL} s). Backend neu starten.", values=values)
    return Probe("workers", "Hintergrundaufgaben", "Kern", "ok", f"{tasks} Aufgaben aktiv",
                 f"Wachhund zuletzt {_ago(checked)}.", values=values)


async def probe_frontend() -> Probe:
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT) as client:
            response = await client.get(FRONTEND_URL)
    except Exception as exc:
        return Probe("frontend", "Weboberfläche (nginx)", "Dienste", "fail",
                     "Nicht erreichbar", f"{FRONTEND_URL} - {str(exc)[:200] or exc.__class__.__name__}",
                     _ms(started))
    latency = _ms(started)
    if response.status_code >= 400:
        return Probe("frontend", "Weboberfläche (nginx)", "Dienste", "fail",
                     f"HTTP {response.status_code}", FRONTEND_URL, latency)
    return Probe("frontend", "Weboberfläche (nginx)", "Dienste", "ok",
                 f"Antwortet in {latency:.0f} ms", f"{FRONTEND_URL} - HTTP {response.status_code}",
                 latency)


async def probe_caddy() -> Probe:
    from . import caddy_admin

    started = time.perf_counter()
    try:
        async with caddy_admin.client(timeout=PROBE_TIMEOUT) as client:
            response = await client.get("/config/")
            response.raise_for_status()
            config = response.json() or {}
    except Exception as exc:
        return Probe("caddy", "Reverse Proxy (Caddy)", "Dienste", "fail", "Nicht erreichbar",
                     f"{caddy_admin.describe()} - {str(exc)[:200] or exc.__class__.__name__}",
                     _ms(started))
    servers = ((config.get("apps") or {}).get("http") or {}).get("servers") or {}
    listen = sorted({addr for server in servers.values() for addr in (server.get("listen") or [])})
    tls = bool(((config.get("apps") or {}).get("tls")))
    return Probe("caddy", "Reverse Proxy (Caddy)", "Dienste", "ok",
                 "Läuft" + (", mit TLS" if tls or any(a.endswith(":443") for a in listen) else ""),
                 f"Lauscht auf {', '.join(listen) or 'unbekannt'}.", _ms(started),
                 values={"listen": listen})


async def probe_syslog() -> Probe:
    if not modules.active("logs"):
        return _off("syslog", "Syslog-Empfänger", "Dienste", "LogM")
    error, latency = await _tcp(SYSLOG_HOST, SYSLOG_PORT)
    if error:
        return Probe("syslog", "Syslog-Empfänger", "Dienste", "fail", "Nicht erreichbar",
                     f"{SYSLOG_HOST}:{SYSLOG_PORT}/tcp - {error}", latency)
    return Probe("syslog", "Syslog-Empfänger", "Dienste", "ok", "Nimmt Verbindungen an",
                 f"{SYSLOG_HOST}:{SYSLOG_PORT}/tcp offen (UDP läuft im selben Dienst).", latency)


async def probe_guacd() -> Probe:
    if not modules.active("rmm"):
        return _off("guacd", "Fernzugriff (guacd)", "Dienste", "RMM")
    error, latency = await _tcp(GUACD_HOST, GUACD_PORT)
    if error:
        # Ohne guacd gehen nur RDP und Live-Sitzung nicht - kein Grund fuer Rot
        # auf der ganzen Seite.
        return Probe("guacd", "Fernzugriff (guacd)", "Dienste", "warn", "Nicht erreichbar",
                     f"{GUACD_HOST}:{GUACD_PORT} - {error}. RDP und Live-Sitzung im Browser "
                     "gehen nicht; Shell und alles andere schon.", latency, critical=False)
    return Probe("guacd", "Fernzugriff (guacd)", "Dienste", "ok", "Bereit",
                 f"{GUACD_HOST}:{GUACD_PORT} offen.", latency, critical=False)


async def probe_agents() -> Probe:
    """Wie viele Rechner melden sich? Reine Auskunft, kein Alarm."""
    from .database import async_session
    from .models import Agent

    from . import rmm

    log_since = datetime.utcnow() - timedelta(minutes=ONLINE_MINUTES)
    started = time.perf_counter()
    try:
        async with async_session() as session:
            # Dieselbe Schwelle wie die Rechner-Liste (Einstellung "offline nach").
            offline_after = int((await asyncio.wait_for(rmm.get_thresholds(session),
                                                        timeout=PROBE_TIMEOUT)).get("offline_after") or 300)
            since = datetime.utcnow() - timedelta(seconds=offline_after)

            async def count(*where):
                stmt = select(func.count(Agent.id))
                for clause in where:
                    stmt = stmt.where(clause)
                return (await asyncio.wait_for(session.execute(stmt), timeout=PROBE_TIMEOUT)).scalar() or 0
            rmm_total = await count(Agent.agent_uid.isnot(None))
            rmm_online = await count(Agent.agent_uid.isnot(None), Agent.rmm_last_seen >= since)
            logs_total = await count()
            logs_online = await count(Agent.last_seen >= log_since)
    except Exception as exc:
        return Probe("agents", "Agents & Geräte", "Anbindung", "skip", "Nicht abfragbar",
                     str(exc)[:200], _ms(started), critical=False)
    values = {"rmm_total": rmm_total, "rmm_online": rmm_online,
              "log_sources_total": logs_total, "log_sources_online": logs_online}
    if rmm_total and not rmm_online:
        return Probe("agents", "Agents & Geräte", "Anbindung", "warn",
                     f"Kein Agent online (0 von {rmm_total})",
                     f"Kein RIMPERIO-Agent hat sich in den letzten {offline_after // 60} min gemeldet. "
                     "Erreichen die Rechner den Server (Adresse, Zertifikat, Firewall)?",
                     _ms(started), critical=False, values=values)
    return Probe("agents", "Agents & Geräte", "Anbindung", "ok",
                 f"{rmm_online} von {rmm_total} Agents online",
                 f"Log-Quellen: {logs_online} von {logs_total} haben sich in den letzten "
                 f"{ONLINE_MINUTES} min gemeldet.", _ms(started), critical=False, values=values)


async def probe_host() -> Probe:
    disk = diskguard.usage()
    memory = psutil.virtual_memory().percent
    cpu = psutil.cpu_percent(interval=None)
    worst = max(disk["percent"], memory)
    status = "fail" if disk["percent"] >= diskguard.INGEST_STOP else ("warn" if worst >= 85 else "ok")
    return Probe("host", "Server-Ressourcen", "Kern", status,
                 f"Platte {disk['percent']} % · RAM {memory:.0f} %",
                 f"CPU {cpu:.0f} %, Platte {disk['percent']} % belegt "
                 f"({diskguard._human(disk['free_bytes'])} frei), Arbeitsspeicher {memory:.0f} %.",
                 values={"disk_percent": disk["percent"], "memory_percent": memory,
                         "cpu_percent": cpu})


PROBES: List[Callable[[], Awaitable[Probe]]] = [
    probe_api,
    probe_database,
    probe_ingest,
    probe_workers,
    probe_host,
    probe_caddy,
    probe_frontend,
    probe_syslog,
    probe_guacd,
    probe_agents,
]

GROUPS = ["Kern", "Dienste", "Anbindung"]


async def _run(func: Callable[[], Awaitable[Probe]]) -> Probe:
    name = func.__name__.replace("probe_", "")
    started = time.perf_counter()
    try:
        # Etwas Luft ueber dem Zeitlimit der einzelnen Griffe: probe_agents
        # macht vier kleine Abfragen hintereinander.
        return await asyncio.wait_for(func(), timeout=PROBE_TIMEOUT * 2 + 1)
    except asyncio.TimeoutError:
        return Probe(name, name, "Kern", "fail", "Probe hängt",
                     "Die Prüfung selbst lief in das Zeitlimit.", _ms(started))
    except Exception as exc:
        logger.exception("Probe %s fehlgeschlagen", name)
        return Probe(name, name, "Kern", "fail", "Probe fehlgeschlagen",
                     f"{type(exc).__name__}: {exc}"[:300], _ms(started))


_cache: Optional[dict] = None
_cache_until = 0.0
_lock = asyncio.Lock()


async def collect(force: bool = False) -> dict:
    """Alle Proben gleichzeitig; Ergebnis CACHE_SECONDS lang zwischengespeichert."""
    global _cache, _cache_until
    if not force and _cache and time.time() < _cache_until:
        return _cache
    async with _lock:
        if not force and _cache and time.time() < _cache_until:
            return _cache
        started = time.perf_counter()
        probes = await asyncio.gather(*(_run(func) for func in PROBES))

        counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
        for probe in probes:
            counts[probe.status] = counts.get(probe.status, 0) + 1
        critical_fail = any(p.status == "fail" and p.critical for p in probes)
        if critical_fail:
            overall = "fail"
        elif counts["fail"] or counts["warn"]:
            overall = "warn"
        else:
            overall = "ok"

        _cache = {
            "overall": overall,
            "counts": counts,
            "groups": GROUPS,
            "version": settings.app_version,
            "checked_at": datetime.utcnow().isoformat() + "Z",
            "duration_ms": _ms(started),
            "cache_seconds": CACHE_SECONDS,
            "services": [asdict(p) for p in probes],
        }
        _cache_until = time.time() + CACHE_SECONDS
        return _cache
