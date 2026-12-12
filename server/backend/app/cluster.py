# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Cluster (2 Knoten): Leader, Caddy-Umbau, Meldung bei Uebernahme
# ==============================================================================
"""
Cluster aus zwei Knoten (siehe docs/cluster/README.md).

Das Hostwerkzeug ``rimperio-cluster`` (server/cluster/rimperio-cluster.sh)
entscheidet, wer Primary der Datenbank ist, verschiebt die Cluster-IP und
gleicht Dateien ab. Es legt seinen Zustand als ``state.json`` in ein
Verzeichnis, das hier nur lesbar eingehaengt ist. Das Backend tut drei Dinge:

* **Leader**: Der Knoten, dessen eigene Datenbank Primary ist, ist Leader.
  Nur dort laufen die Hintergrundaufgaben (Zeitplaene, Waechter, Updates) -
  sonst liefe alles doppelt. Wird ein Leader zum Standby, beendet sich der
  Prozess; Docker startet ihn neu, er wartet dann sauber als Standby.
* **Caddy**: API-Aufrufe gehen immer zum Leader (Sitzungen, Tunnel, Warte-
  schlangen leben im Speicher genau eines Backends). Nur Log-Annahme und
  Lebenszeichen bleiben lokal. Dazu kommt ein Pruefport fuer HAProxy und das
  PROXY-Protokoll, damit hinter der Cluster-IP die echte Client-IP ankommt.
* **Meldung**: Uebernimmt der Backup-Knoten, geht EINE Meldung raus - nicht
  bei jedem Neustart, nicht bei jedem Blick auf den Zustand.

Ohne ``RIMPERIO_CLUSTER=true`` ist alles hier abgeschaltet und aendert nichts.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import re
import signal
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("rimperio.cluster")

ENABLED = os.getenv("RIMPERIO_CLUSTER", "").strip().lower() in ("1", "true", "yes")
STATE_DIR = os.getenv("RIMPERIO_CLUSTER_STATE_DIR", "/run/rimperio-cluster")
LOCAL_DB = os.getenv("RIMPERIO_CLUSTER_LOCAL_DB", "")
PEER_API = os.getenv("RIMPERIO_CLUSTER_PEER_API", "cluster-peer:18000")

# Diese Pfade bleiben auf dem Knoten, der die Anfrage bekommt. Alles andere
# unter /api/ geht zum Leader.
LOCAL_PATHS = ("/api/agents/ingest", "/api/health", "/api/health/*", "/api/cluster/leader")
CHECK_PORT = int(os.getenv("RIMPERIO_CLUSTER_CHECK_PORT", "8099") or 8099)

LEADER_CACHE_SECONDS = 1.5
WATCH_INTERVAL = 3.0
DEMOTE_AFTER_CHECKS = 3          # ~9 s kein Leader mehr -> Prozess beenden
NOTIFY_COOLDOWN = 30 * 60        # hoechstens eine Uebernahme-Meldung je 30 min
SETTING_NOTIFIED = "cluster_takeover_notified"

_REQUEST_NAMES = {"sync-now", "sync-mode"}
_SAFE_VALUE = re.compile(r"^[a-z]{1,16}$")


# ==============================================================================
# Zustand vom Host
# ==============================================================================

_state_cache: Dict[str, Any] = {"mtime": None, "data": {}}


def read_state() -> Dict[str, Any]:
    """state.json des Hostwerkzeugs (leer, wenn nicht da oder kaputt)."""
    path = os.path.join(STATE_DIR, "state.json")
    try:
        mtime = os.stat(path).st_mtime
    except OSError:
        return {}
    if _state_cache["mtime"] == mtime:
        return _state_cache["data"]
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        return _state_cache["data"] or {}
    _state_cache.update(mtime=mtime, data=data)
    return data


def state_age(state: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Sekunden seit dem letzten Schreiben durch den Hostdienst."""
    state = state if state is not None else read_state()
    try:
        return max(0.0, time.time() - float(state.get("updated")))
    except (TypeError, ValueError):
        return None


# ==============================================================================
# Leader
# ==============================================================================

_leader_cache: Dict[str, Any] = {"at": 0.0, "value": False, "error": ""}
_leader_lock = asyncio.Lock()


def _local_dsn() -> str:
    dsn = LOCAL_DB
    if dsn.startswith("postgresql+asyncpg://"):
        dsn = "postgresql://" + dsn[len("postgresql+asyncpg://"):]
    return dsn


async def _query_local_primary() -> bool:
    import asyncpg
    conn = await asyncpg.connect(dsn=_local_dsn(), timeout=3, command_timeout=3)
    try:
        return (await conn.fetchval("SELECT pg_is_in_recovery()")) is False
    finally:
        await conn.close()


async def is_leader() -> bool:
    """Ist die EIGENE Datenbank Primary? Ohne Cluster immer True."""
    if not ENABLED:
        return True
    now = time.monotonic()
    if now - _leader_cache["at"] < LEADER_CACHE_SECONDS:
        return _leader_cache["value"]
    async with _leader_lock:
        if time.monotonic() - _leader_cache["at"] < LEADER_CACHE_SECONDS:
            return _leader_cache["value"]
        try:
            value, error = await _query_local_primary(), ""
        except Exception as exc:                                    # DB weg, abgeschottet
            value, error = False, str(exc)[:200]
        _leader_cache.update(at=time.monotonic(), value=value, error=error)
        return value


# ==============================================================================
# Bitten an den Hostdienst (Abgleich jetzt, Abgleich-Modus)
# ==============================================================================

def write_request(name: str, value: str = "") -> None:
    """Legt eine Bitte fuer rimperio-cluster ab (requests/<name>.req).

    Der Hostdienst liest nur diese festen Namen und Werte - eine Datei kann
    also nichts anderes ausloesen als die Knoepfe der Oberflaeche.
    """
    if name not in _REQUEST_NAMES:
        raise ValueError("unbekannte Bitte")
    if value and not _SAFE_VALUE.match(value):
        raise ValueError("ungueltiger Wert")
    folder = os.path.join(STATE_DIR, "requests")
    if not os.path.isdir(folder):
        raise FileNotFoundError(folder)
    target = os.path.join(folder, f"{name}.req")
    tmp = os.path.join(folder, f".{name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="ascii") as handle:
        handle.write(f"{name} {value}".strip() + "\n")
    os.replace(tmp, target)


# ==============================================================================
# Caddy: Leader-Routing, Pruefport, PROXY-Protokoll
# ==============================================================================

_API_PROXY = re.compile(r"reverse_proxy[ \t]+backend:8000(?=[ \t]*(?:\{|\n|$))")
CLUSTER_MARK = "# rimperio-cluster:"


def _default_gateways() -> List[str]:
    """Gateway(s) des Docker-Netzes - Verbindungen vom eigenen Host kommen von dort."""
    found: List[str] = []
    try:
        with open("/proc/net/route", "r", encoding="ascii") as handle:
            next(handle, None)
            for line in handle:
                parts = line.split()
                if len(parts) < 3 or parts[1] != "00000000":
                    continue
                raw = int(parts[2], 16)
                address = ".".join(str((raw >> shift) & 0xFF) for shift in (0, 8, 16, 24))
                if address != "0.0.0.0" and address not in found:
                    found.append(address)
    except (OSError, ValueError):
        pass
    return found


def trusted_sources(state: Optional[Dict[str, Any]] = None) -> List[str]:
    """Wer darf uns die echte Client-IP per PROXY-Protokoll mitteilen?

    Nur HAProxy auf den beiden Knoten (deren LAN-Adressen und die Cluster-IP)
    und Verbindungen vom eigenen Host (Docker-Gateway). Alle anderen koennen
    keinen PROXY-Kopf einschmuggeln - Caddy verwirft ihn dann.
    """
    state = state if state is not None else read_state()
    candidates = [
        (state.get("node") or {}).get("lan_ip"),
        (state.get("peer") or {}).get("lan_ip"),
        state.get("vip"),
    ] + _default_gateways()
    result: List[str] = []
    for value in candidates:
        try:
            address = ipaddress.ip_address(str(value or "").strip())
        except ValueError:
            continue
        cidr = f"{address}/{32 if address.version == 4 else 128}"
        if cidr not in result:
            result.append(cidr)
    return result


def _replace_api_proxies(text: str) -> str:
    """Jedes "reverse_proxy backend:8000 [{...}]" -> Leader-Routing.

    Mit Klammerzaehlung statt Regex: im Block stehen Platzhalter wie
    {client_ip}, die selbst geschweifte Klammern haben.
    """
    out, pos = [], 0
    while True:
        match = _API_PROXY.search(text, pos)
        if not match:
            out.append(text[pos:])
            return "".join(out)
        end, inner = match.end(), ""
        rest = text[end:]
        stripped = rest.lstrip(" \t")
        if stripped.startswith("{"):
            open_at = end + (len(rest) - len(stripped))
            close_at = _block_end(text, open_at)
            if close_at is None:
                out.append(text[pos:])
                return "".join(out)
            inner, end = text[open_at + 1:close_at], close_at + 1
        out.append(text[pos:match.start()])
        out.append(_leader_proxy(inner))
        pos = end


def _leader_proxy(inner: str) -> str:
    inner_lines = [line.strip() for line in (inner or "").splitlines() if line.strip()]
    body = "".join(f"            {line}\n" for line in inner_lines)
    local_block = ("{\n" + body + "        }") if inner_lines else ""
    return (
        f"{CLUSTER_MARK} API zum Leader, Annahme und Lebenszeichen lokal\n"
        f"        @rimperio_cluster_local path {' '.join(LOCAL_PATHS)}\n"
        f"        reverse_proxy @rimperio_cluster_local backend:8000 {local_block}".rstrip() + "\n"
        f"        reverse_proxy backend:8000 {PEER_API} {{\n"
        + body +
        "            lb_policy first\n"
        "            lb_try_duration 20s\n"
        "            lb_try_interval 250ms\n"
        "            fail_duration 5s\n"
        "            health_uri /api/cluster/leader\n"
        "            health_interval 2s\n"
        "            health_timeout 2s\n"
        "            health_status 200\n"
        "        }"
    )


def _check_site() -> str:
    return (
        f"\n{CLUSTER_MARK} Pruefport fuer HAProxy und keepalived (nur Lebenszeichen)\n"
        f"http://:{CHECK_PORT} {{\n"
        "    @rimperio_cluster_check path /api/health /api/cluster/leader\n"
        "    handle @rimperio_cluster_check {\n"
        "        reverse_proxy backend:8000\n"
        "    }\n"
        "    handle {\n"
        "        respond 404\n"
        "    }\n"
        "}\n"
    )


def _proxy_protocol(trusted: List[str], indent: str) -> str:
    return (
        f"{indent}listener_wrappers {{\n"
        f"{indent}    proxy_protocol {{\n"
        f"{indent}        timeout 5s\n"
        f"{indent}        allow {' '.join(trusted)}\n"
        f"{indent}    }}\n"
        f"{indent}    tls\n"
        f"{indent}}}\n"
    )


def _block_end(text: str, start: int) -> Optional[int]:
    """Index der schliessenden Klammer zum "{" an Position start."""
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _with_proxy_protocol(text: str, trusted: List[str]) -> str:
    """PROXY-Protokoll in den globalen Block (erwartet: Text beginnt mit "{")."""
    if not trusted or "proxy_protocol" in text:
        return text
    start = text.index("{")
    end = _block_end(text, start)
    if end is None:
        return text
    block = text[start:end + 1]
    servers = re.search(r"(?m)^(?P<indent>[ \t]*)servers[ \t]*\{[ \t]*$", block)
    if servers:
        open_at = servers.end() - 1
        close_at = _block_end(block, open_at)
        if close_at is None:
            return text
        inner_indent = servers.group("indent") + "    "
        wrappers = re.search(r"(?m)^[ \t]*listener_wrappers[ \t]*\{[ \t]*$", block[open_at:close_at])
        if wrappers:
            at = open_at + wrappers.end() + 1
            snippet = (f"{inner_indent}    proxy_protocol {{\n"
                       f"{inner_indent}        timeout 5s\n"
                       f"{inner_indent}        allow {' '.join(trusted)}\n"
                       f"{inner_indent}    }}\n")
            block = block[:at] + snippet + block[at:]
        else:
            line_start = block.rfind("\n", 0, close_at) + 1
            block = block[:line_start] + _proxy_protocol(trusted, inner_indent) + block[line_start:]
    else:
        block = block[:-1].rstrip("\n") + "\n    servers {\n" + _proxy_protocol(trusted, "        ") + "    }\n}"
    return text[:start] + block + text[end + 1:]


def transform_caddyfile(caddyfile: str, trusted: Optional[List[str]] = None) -> str:
    """Baut eine (bereits mit globalem Block versehene) Caddyfile fuer den Cluster um.

    Rein textuell und idempotent: ein zweiter Durchlauf aendert nichts.
    """
    text = caddyfile or ""
    if CLUSTER_MARK not in text:
        text = _replace_api_proxies(text)
        text = text.rstrip("\n") + "\n" + _check_site()
    if text.lstrip().startswith("{"):
        text = _with_proxy_protocol(text, trusted if trusted is not None else trusted_sources())
    return text


# ==============================================================================
# Waechter: Hintergrundaufgaben nur auf dem Leader, Meldung bei Uebernahme
# ==============================================================================

_watch_state: Dict[str, Any] = {"started": False, "since": None, "not_leader": 0}


def status_snapshot() -> Dict[str, Any]:
    state = read_state()
    return {
        "enabled": ENABLED,
        "leader": bool(_leader_cache["value"]),
        "leader_error": _leader_cache["error"] or None,
        "tasks_running": bool(_watch_state["started"]),
        "state_age": state_age(state),
        "state": state,
    }


async def _notify_takeover(state: Dict[str, Any]) -> None:
    """Genau eine Meldung je Uebernahme - und hoechstens eine je 30 Minuten.

    Gemerkt wird in der Datenbank (repliziert): auch nach einem Neustart oder
    einer Uebernahme zurueck kommt dieselbe Uebernahme nicht noch einmal.
    """
    takeover = state.get("takeover") or {}
    takeover_id = str(takeover.get("id") or "")
    node = (state.get("node") or {}).get("name")
    if not takeover_id or takeover.get("node") != node:
        return
    from sqlalchemy import select
    from .database import async_session
    from .models import Setting
    async with async_session() as db:
        row = (await db.execute(select(Setting).where(Setting.key == SETTING_NOTIFIED))).scalar_one_or_none()
        known = dict(row.value) if row and isinstance(row.value, dict) else {}
        if known.get("id") == takeover_id:
            return
        now = time.time()
        quiet = now - float(known.get("sent_at") or 0) < NOTIFY_COOLDOWN
        record = {"id": takeover_id, "sent_at": known.get("sent_at") if quiet else now,
                  "suppressed": int(known.get("suppressed") or 0) + 1 if quiet else 0}
        if row:
            row.value = record
        else:
            db.add(Setting(key=SETTING_NOTIFIED, value=record,
                           description="Cluster: zuletzt gemeldete Uebernahme"))
        await db.commit()

    from . import alerts, journal
    reason = str(takeover.get("reason") or "unbekannt")
    previous = str(takeover.get("from") or "dem Partner")
    message = (f"Der Backup-Knoten {node} hat übernommen und ist jetzt aktiv "
               f"(vorher {previous}). Grund: {reason}.")
    await journal.write(category="system", event="cluster.takeover", level="warning",
                        message=message, actor="cluster",
                        detail={"takeover": takeover, "notified": not quiet})
    if quiet:
        logger.warning("Weitere Übernahme innerhalb von 30 min - nur im Tagebuch: %s", message)
        return
    await alerts.dispatch("cluster_failover", "RIMPERIO-Cluster: Backup ist aktiv", message,
                          level="warning", key=f"cluster_failover:{takeover_id}",
                          detail={"takeover": takeover})


async def leader_watch(start_tasks: Callable[[], Awaitable[None]]) -> None:
    """Startet die Hintergrundaufgaben, sobald dieser Knoten Leader ist."""
    logger.info("Cluster aktiv - Hintergrundaufgaben starten nur auf dem Leader.")
    waiting_logged = False
    while True:
        try:
            leader = await is_leader()
            if leader:
                _watch_state["not_leader"] = 0
                if not _watch_state["started"]:
                    _watch_state.update(started=True, since=time.time())
                    logger.warning("Dieser Knoten ist Leader - starte Hintergrundaufgaben.")
                    await start_tasks()
                try:
                    await _notify_takeover(read_state())
                except Exception as exc:                            # defensiv
                    logger.warning("Übernahme-Meldung nicht verschickt: %s", exc)
            else:
                if _watch_state["started"]:
                    _watch_state["not_leader"] += 1
                    if _watch_state["not_leader"] >= DEMOTE_AFTER_CHECKS:
                        logger.critical("Dieser Knoten ist nicht mehr Leader - Backend startet neu, "
                                        "damit keine Aufgabe doppelt läuft.")
                        os.kill(os.getpid(), signal.SIGTERM)
                        return
                elif not waiting_logged:
                    logger.warning("Dieser Knoten ist Standby - Hintergrundaufgaben laufen beim Leader.")
                    waiting_logged = True
        except asyncio.CancelledError:
            raise
        except Exception as exc:                                    # defensiv
            logger.warning("Cluster-Wächter: %s", exc)
        await asyncio.sleep(WATCH_INTERVAL)
