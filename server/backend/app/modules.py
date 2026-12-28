# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.21.00.00
# Beschreibung: RIMPERIO - Module: RMM, MDM und LogM einzeln waehlbar
# ==============================================================================
"""Welche Teile von RIMPERIO laufen: RMM, MDM, LogM - eines, zwei oder alle.

* ``rmm``   Rechner und Netz verwalten: Agents, Alarme, Checks, Patches,
            Fernzugriff, SNMP, Proxmox, NAS, FRITZ!Box
* ``mdm``   Mobilgeraete und Kindersicherung (Android, iPhone, iPad)
* ``logs``  Logmanagement (LogM): Syslog-Empfaenger, Logs der Agents,
            Regeln, Aufbewahrung, Webhooks

Gewaehlt wird bei der Installation (``install.sh --modules``, Assistent, ISO)
ueber ``RIMPERIO_MODULES`` in der ``.env`` und spaeter unter *Einstellungen ->
Module*. Leer oder unbekannt = alles; so aendert sich an bestehenden
Installationen nichts.

Was "aus" heisst
----------------
* Die Oberflaeche blendet die Menuepunkte aus, die API weist Aufrufe ab
  (``ModuleGateMiddleware``): Menschen bekommen 403 mit einer klaren Meldung,
  Geraete 503 mit ``Retry-After`` - "spaeter nochmal". Agents und Handys werden
  dadurch weder abgemeldet noch verlieren sie ihre Leseposition.
* Die Hintergrundaufgaben des Moduls pausieren (``wait_active``) und machen
  nach dem Einschalten weiter. Ein laufender Durchgang wird nie abgebrochen.
* Syslog (Port 514) bzw. guacd (Fernzugriff) laufen nicht (``CONTAINERS``).
* Es wird NICHTS geloescht. Fristen (Log-Aufbewahrung) laufen weiter, damit
  alte Daten nicht liegen bleiben, nur weil das Modul aus ist. Auch geplante
  Sicherungen laufen weiter.
* Der Check-in der RIMPERIO-Agents bleibt immer offen: derselbe Agent liefert
  Messwerte (RMM), Logs (LogM) und die Kindersicherung am PC (MDM). Was er tun
  soll, sagt ihm die Antwort (routes/rmm.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Dict, FrozenSet, Iterable, List, Optional, Tuple

logger = logging.getLogger("rimperio.modules")

SETTING_KEY = "modules"
RMM, MDM, LOGS = "rmm", "mdm", "logs"
ALL: Tuple[str, ...] = (RMM, MDM, LOGS)
LABELS = {RMM: "RMM", MDM: "MDM", LOGS: "LogM"}
# Schreibweisen, die Menschen verwenden (install.sh kennt dieselben).
ALIASES = {"rmm": RMM, "mdm": MDM, "logs": LOGS, "log": LOGS, "logm": LOGS, "syslog": LOGS}

# Container, die nur ein Modul braucht: Modul -> (Compose-Dienst, Schluessel in
# der .env fuer die Zahl der Container, siehe docker-compose.yml).
CONTAINERS: Dict[str, Tuple[str, str]] = {
    LOGS: ("syslog", "RIMPERIO_SYSLOG_REPLICAS"),
    RMM: ("guacd", "RIMPERIO_GUACD_REPLICAS"),
}
RETRY_AFTER = 900          # Sekunden, nach denen ein Geraet es erneut versucht
WAIT_SECONDS = 5.0         # Takt, in dem pausierte Aufgaben nachsehen

_active: Optional[FrozenSet[str]] = None


# ------------------------------------------------------------------------------
# Lesen und pruefen
# ------------------------------------------------------------------------------
def parse(value: Optional[str]) -> FrozenSet[str]:
    """Liste aus der .env ("rmm,logs"). Leer, "all" oder nur Unbekanntes = alle."""
    words = [w for w in re.split(r"[,;+\s]+", (value or "").strip().lower()) if w]
    if not words or "all" in words or "alle" in words:
        return frozenset(ALL)
    known = frozenset(ALIASES[w] for w in words if w in ALIASES)
    unknown = [w for w in words if w not in ALIASES]
    if unknown:
        logger.warning("RIMPERIO_MODULES: unbekannt und ignoriert: %s", ", ".join(unknown))
    return known or frozenset(ALL)


def normalize(names: Iterable[str]) -> FrozenSet[str]:
    """Auswahl aus der Oberflaeche - streng: Unbekanntes und Leeres sind Fehler."""
    out = set()
    for name in names:
        key = ALIASES.get(str(name).strip().lower())
        if key is None:
            raise ValueError(f"Unbekanntes Modul: {name}")
        out.add(key)
    if not out:
        raise ValueError("Mindestens ein Modul muss eingeschaltet sein.")
    return frozenset(out)


def ordered(names: Iterable[str]) -> List[str]:
    names = set(names)
    return [m for m in ALL if m in names]


def env_text(names: Iterable[str]) -> str:
    return ",".join(ordered(names))


def env_default() -> FrozenSet[str]:
    return parse(os.environ.get("RIMPERIO_MODULES", ""))


def enabled() -> FrozenSet[str]:
    """Die eingeschalteten Module (zwischengespeichert)."""
    return _active if _active is not None else env_default()


def active(*names: str) -> bool:
    """Ist mindestens eines dieser Module eingeschaltet?"""
    on = enabled()
    return any(n in on for n in names)


def _set_active(names: Iterable[str]) -> None:
    global _active
    _active = frozenset(names)


async def wait_active(*names: str) -> None:
    """Haelt eine Hintergrundaufgabe an, solange keines der Module laeuft."""
    while not active(*names):
        await asyncio.sleep(WAIT_SECONDS)


# ------------------------------------------------------------------------------
# Speichern
# ------------------------------------------------------------------------------
async def load_state(db) -> FrozenSet[str]:
    """Liest die Auswahl aus der Datenbank (beim Start).

    Beim ersten Start gilt ``RIMPERIO_MODULES``. Danach gilt die Auswahl in der
    Oberflaeche - bis sich der Wert in der .env aendert (install.sh --modules
    beim Update): ``env_seen`` merkt sich den zuletzt uebernommenen Wert.
    """
    from sqlalchemy import select
    from .models import Setting
    raw = (os.environ.get("RIMPERIO_MODULES", "") or "").strip()
    env = env_text(parse(raw)) if raw else ""
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    data = row.value if row is not None and isinstance(row.value, dict) else None
    if data is None:
        names = parse(raw)
    else:
        names = frozenset(m for m in (data.get("enabled") or []) if m in ALL) or frozenset(ALL)
        if env and env != (data.get("env_seen") or ""):
            names = parse(raw)
            logger.info("Module aus RIMPERIO_MODULES übernommen: %s", env)
    wanted = {"enabled": ordered(names), "env_seen": env or ((data or {}).get("env_seen") or "")}
    if row is None:
        db.add(Setting(key=SETTING_KEY, value=wanted, description="Module: RMM, MDM, LogM"))
        await db.commit()
    elif row.value != wanted:
        row.value = wanted
        await db.commit()
    _set_active(names)
    return frozenset(names)


async def read_state(db) -> None:
    """Uebernimmt die gespeicherte Auswahl, ohne zu schreiben (Standby: nur lesbar)."""
    from sqlalchemy import select
    from .models import Setting
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    data = row.value if row is not None and isinstance(row.value, dict) else {}
    names = frozenset(m for m in (data.get("enabled") or []) if m in ALL)
    if names and names != enabled():
        logger.info("Module: %s", env_text(names))
        _set_active(names)


async def follow_loop() -> None:
    """Cluster: Auch der Standby beantwortet Anfragen. Umgeschaltet wird aber
    auf einem Knoten - der andere liest die Auswahl nach."""
    from .database import async_session
    while True:
        try:
            async with async_session() as db:
                await read_state(db)
        except Exception as exc:                                    # DB gerade weg: spaeter
            logger.debug("Module nicht gelesen: %s", exc)
        await asyncio.sleep(WAIT_SECONDS)


async def store_state(db, names: Iterable[str]) -> FrozenSet[str]:
    from sqlalchemy import select
    from .models import Setting
    chosen = normalize(names)
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=SETTING_KEY, value={"enabled": ordered(chosen), "env_seen": ""},
                       description="Module: RMM, MDM, LogM"))
    else:
        row.value = {**(row.value if isinstance(row.value, dict) else {}), "enabled": ordered(chosen)}
    await db.commit()
    _set_active(chosen)
    return chosen


# ------------------------------------------------------------------------------
# Container: Syslog und guacd nur, wenn ihr Modul laeuft
# ------------------------------------------------------------------------------
_container_state: Dict[str, object] = {"running": False, "error": ""}
_container_lock = asyncio.Lock()


def env_values(names: Iterable[str]) -> Dict[str, str]:
    """Was dazu in der .env steht (install.sh schreibt dasselbe)."""
    names = set(names)
    out = {"RIMPERIO_MODULES": env_text(names)}
    for module, (_service, key) in CONTAINERS.items():
        out[key] = "1" if module in names else "0"
    return out


def container_state() -> dict:
    return dict(_container_state)


async def apply_containers() -> str:
    """Schreibt die Auswahl in die .env und startet bzw. entfernt die Container.

    Liefert einen Fehlertext oder "". Ohne Host-Helfer bleibt es bei der
    Auswahl in der Datenbank; Menue, API und Aufgaben richten sich trotzdem
    danach, nur die Container laufen weiter.
    """
    from . import containers, hostd
    async with _container_lock:
        _container_state.update(running=True, error="")
        error = ""
        try:
            wanted = env_values(enabled())
            try:
                await hostd.call("env.set", timeout=15.0, values=wanted)
            except hostd.HostdError as exc:
                error = f"Die .env ließ sich nicht ändern: {exc}"
            if not error:
                for service, _key in CONTAINERS.values():
                    ok, output = await containers.compose_run("up", service, no_deps=True, timeout=600.0)
                    if not ok:
                        error = f"{service}: {output.strip()[-300:]}"
                        break
        except Exception as exc:                                    # defensiv
            error = str(exc)[:300]
        finally:
            _container_state.update(running=False, error=error)
        if error:
            logger.warning("Container zu den Modulen nicht angepasst: %s", error)
        return error


# ------------------------------------------------------------------------------
# API: welcher Pfad gehoert zu welchem Modul?
# ------------------------------------------------------------------------------
# (Muster, Module, Geraeteweg). Der erste Treffer gilt; es reicht EINES der
# Module. Leeres Tupel = immer offen. Was hier nicht steht, ist immer offen
# (Anmeldung, Benutzer, Einstellungen, Sicherung, Updates, Meldungen ...).
_RULES: List[Tuple[re.Pattern, Tuple[str, ...], bool]] = [
    (re.compile(p), mods, device) for p, mods, device in (
        # Der eine Agent fuer alles: Check-in offen, nur Logs haengen am LogM.
        (r"/api/rmm/agent/logs", (LOGS,), True),
        (r"/api/rmm/agent/.*", (), True),
        # Alarme kommen auch vom MDM, Schwellen und Log-Versand auch vom LogM.
        (r"/api/rmm/alerts(/.*)?", (RMM, MDM), False),
        (r"/api/rmm/settings(/.*)?", ALL, False),
        (r"/api/rmm/gpo-package", (RMM, LOGS), False),
        (r"/api/agent-update(/.*)?", (RMM, LOGS), False),
        (r"/api/rmm(/.*)?", (RMM,), False),
        (r"/api/dsm/packages(/.*)?", (RMM,), True),
        (r"/api/(patching|snmp|pve|hypervisors|db-updates|nas|fritzbox|linechecks|guest-agent|remote|discovery)(/.*)?",
         (RMM,), False),
        (r"/api/app/(patching|snmp|remote)(/.*)?", (RMM,), False),
        # LogM. Log-Quellen (/api/agents) nutzt auch das RMM.
        (r"/api/agents/ingest", (LOGS,), True),
        (r"/api/agents/decommission", (), True),
        (r"/api/(agents|agent-tokens)(/.*)?", (RMM, LOGS), False),
        (r"/api/(logs|log-handling|archiving|webhooks)(/.*)?", (LOGS,), False),
        (r"/api/webhook/.*", (LOGS,), True),
        (r"/api/app/logs(/.*)?", (LOGS,), False),
        # MDM: was Handys selbst aufrufen, bekommt 503 statt 403.
        (r"/api/mdm/(apple|android|enroll)/.*", (MDM,), True),
        (r"/\.well-known/com\.apple\.remotemanagement", (MDM,), True),
        (r"/api/(mdm|family)(/.*)?", (MDM,), False),
    )
]


def rule_for(path: str) -> Tuple[Tuple[str, ...], bool]:
    path = path.rstrip("/") or "/"
    for pattern, mods, device in _RULES:
        if pattern.fullmatch(path):
            return mods, device
    return (), False


def blocked(path: str) -> Optional[Tuple[int, str]]:
    """(HTTP-Status, Meldung), wenn der Pfad zu einem ausgeschalteten Modul gehoert."""
    mods, device = rule_for(path)
    if not mods or active(*mods):
        return None
    names = " oder ".join(LABELS[m] for m in mods)
    text = (f"Das Modul {names} ist auf diesem RIMPERIO-Server ausgeschaltet. "
            "Einschalten: Einstellungen → Module.")
    return (503 if device else 403), text


class ModuleGateMiddleware:
    """Weist Aufrufe an ausgeschaltete Module ab (HTTP und WebSocket)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        hit = blocked(scope.get("path") or "/")
        if hit is None:
            return await self.app(scope, receive, send)
        status, text = hit
        if scope["type"] == "websocket":
            await receive()                                         # websocket.connect
            await send({"type": "websocket.close", "code": 1008, "reason": "module disabled"})
            return
        body = json.dumps({"detail": text, "code": "module_disabled"}, ensure_ascii=False).encode("utf-8")
        headers = [(b"content-type", b"application/json; charset=utf-8"),
                   (b"content-length", str(len(body)).encode())]
        if status == 503:
            headers.append((b"retry-after", str(RETRY_AFTER).encode()))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})


# ------------------------------------------------------------------------------
# Handy-App: Faehigkeiten ausgeschalteter Module gar nicht erst nennen
# ------------------------------------------------------------------------------
_CAPS: Dict[str, Tuple[str, ...]] = {
    RMM: ("patch-", "snmp-", "docker-updates", "pve-", "remote-console", "live-shell", "rdp", "db-updates",
          "system-list", "system-rating", "rmm-hardware", "rmm-vulns", "hypervisors", "nas", "fritzbox",
          "snapshot-bulk-delete"),
    MDM: ("mdm", "family", "backup-mobile"),
    LOGS: ("parsed-logs", "log-"),
}


def filter_capabilities(caps: Iterable[str]) -> List[str]:
    off = tuple(prefix for m in ALL if not active(m) for prefix in _CAPS[m])
    out = [c for c in caps if not (off and c.startswith(off))]
    if not active(RMM, MDM):
        out = [c for c in out if c != "rmm-alerts"]
    if not active(RMM, LOGS):
        out = [c for c in out if c != "agent-update"]
    return out


def public() -> dict:
    return {"enabled": ordered(enabled()),
            "available": [{"key": m, "label": LABELS[m]} for m in ALL]}
