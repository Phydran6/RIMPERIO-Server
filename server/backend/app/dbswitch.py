# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Datenbank in der Oberflaeche umstellen: eingebaut <->
#               externer PostgreSQL-Server (testen, Daten uebernehmen, umschalten)
# ==============================================================================
"""
Eingebaute Datenbank oder eigener Datenbankserver - umstellbar im Betrieb.

Die Installation nimmt immer die eingebaute Datenbank (Container
``postgres``), damit das System sofort laeuft. Spaeter laesst sich auf einen
dedizierten PostgreSQL-Server umziehen - und wieder zurueck.

Ablauf beim Umzug (laeuft auf dem Host, losgeloest vom Container, weil das
Backend dabei neu startet - wie beim Update; Skript
``server/backend/scripts/rimperio-dbswitch.sh``, gestartet von rimperio-hostd):

1. Test vorher (hier im Backend): Erreichbar? Version? Darf der Benutzer
   Tabellen anlegen? Liegt dort schon etwas?
2. Backend und Syslog anhalten, damit waehrend der Kopie nichts dazukommt.
3. Daten uebernehmen: ``pg_dump`` aus dem eingebauten Container direkt per
   ``psql`` in den Zielserver (beides mit den Werkzeugen aus dem
   Postgres-Container - auf dem Host muss nichts installiert sein).
   Ohne Uebernahme wird nur das Grundschema (init.sql) angelegt.
4. ``.env`` sichern, ``DATABASE_URL``/``DB_SSLMODE`` setzen,
   ``server/deploy/external-db.yml`` in ``COMPOSE_FILE`` aufnehmen.
5. ``docker compose up -d`` - das Backend startet gegen den neuen Server.
   Der eingebaute Container wird angehalten; sein Volume bleibt unangetastet,
   der Rueckweg ist also jederzeit moeglich (mit dem Datenstand vom Umzug).

Rueckweg: Eintraege aus der ``.env`` entfernen, ``external-db.yml`` aus
``COMPOSE_FILE`` nehmen, neu starten.
"""

from __future__ import annotations

import json
import logging
import re
import ssl as ssl_mod
import time
from typing import Optional
from urllib.parse import quote

import asyncpg

from . import hostd, hostexec
from .config import settings

logger = logging.getLogger("rimperio.dbswitch")

LOCAL_CONTAINER = settings.container("ext-postgres")
EXTERNAL_COMPOSE = "server/deploy/external-db.yml"
SSL_MODES = ("", "require", "verify-ca", "verify-full")


def build_url(host: str, port: int, database: str, user: str, password: str) -> str:
    return (f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}"
            f"@{host}:{int(port)}/{quote(database, safe='')}")


def _ssl_arg(mode: str):
    mode = (mode or "").strip()
    if not mode:
        return False
    if mode == "require":
        ctx = ssl_mod.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl_mod.CERT_NONE
        return ctx
    ctx = ssl_mod.create_default_context()
    if mode == "verify-ca":
        ctx.check_hostname = False
    return ctx


async def test(host: str, port: int, database: str, user: str, password: str, sslmode: str) -> dict:
    """Erreichbar, passende Rechte, leer oder schon mit RIMPERIO-Daten?"""
    started = time.perf_counter()
    try:
        conn = await asyncpg.connect(host=host, port=int(port), database=database, user=user,
                                     password=password, ssl=_ssl_arg(sslmode), timeout=8)
    except Exception as exc:
        text = str(exc) or exc.__class__.__name__
        hint = ""
        if "password authentication failed" in text:
            hint = " Benutzer oder Passwort falsch."
        elif "does not exist" in text:
            hint = " Die Datenbank gibt es auf dem Server nicht — bitte vorher anlegen (CREATE DATABASE …)."
        elif "pg_hba" in text:
            hint = " Der Server lässt diese Adresse nicht zu — pg_hba.conf um die IP des RIMPERIO-Servers ergänzen."
        elif "SSL" in text or "ssl" in text:
            hint = " TLS-Einstellung prüfen."
        return {"ok": False, "message": f"Keine Verbindung: {text}.{hint}"}
    try:
        latency = round((time.perf_counter() - started) * 1000, 1)
        version = await conn.fetchval("SHOW server_version")
        major = int(str(version).split(".")[0]) if version else 0
        tables = await conn.fetchval(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
        has_rimperio = bool(await conn.fetchval(
            "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' "
            "AND table_name IN ('users','logs','settings')"))
        can_create = True
        try:
            async with conn.transaction():
                await conn.execute("CREATE TABLE rimperio_rights_probe (id int)")
                raise _Rollback()
        except _Rollback:
            pass
        except Exception:
            can_create = False
    finally:
        await conn.close()

    problems = []
    if major and major < 13:
        problems.append(f"PostgreSQL {version} ist zu alt (mindestens 13).")
    if not can_create:
        problems.append("Der Benutzer darf im Schema public keine Tabellen anlegen.")
    ok = not problems
    if ok and tables and not has_rimperio:
        message = (f"Verbindung klappt (PostgreSQL {version}, {latency} ms). Achtung: Die Datenbank ist "
                   f"nicht leer ({tables} fremde Tabellen) — besser eine eigene, leere Datenbank nehmen.")
    elif ok and has_rimperio:
        message = (f"Verbindung klappt (PostgreSQL {version}, {latency} ms). Dort liegen bereits "
                   f"RIMPERIO-Daten — beim Umzug ohne Übernahme werden diese benutzt.")
    elif ok:
        message = f"Verbindung klappt (PostgreSQL {version}, {latency} ms). Die Datenbank ist leer."
    else:
        message = "Verbindung klappt, aber: " + " ".join(problems)
    return {"ok": ok, "message": message, "version": version, "latency_ms": latency,
            "tables": tables, "has_rimperio": has_rimperio, "empty": not tables}


class _Rollback(Exception):
    pass


def current_mode() -> str:
    return "external" if settings.database_is_external else "builtin"


async def start_switch(target: Optional[dict], migrate: bool, actor: str) -> dict:
    """Startet den Umzug auf dem Host. target=None heisst: zurueck zur eingebauten.

    Den Ablauf (server/backend/scripts/rimperio-dbswitch.sh) startet der
    Host-Helfer als eigene systemd-Unit. Die Adresse mit dem Passwort geht
    dort ueber eine Datei (0600), nicht ueber die Kommandozeile.
    """
    if not hostexec.host_available():
        raise RuntimeError(hostd.UNAVAILABLE + " Ohne ihn: Umstellen per Kommandozeile, "
                           "siehe server/deploy/external-db.yml.")
    url = ""
    sslmode = ""
    if target:
        url = build_url(target["host"], target["port"], target["database"], target["user"], target["password"])
        sslmode = target.get("sslmode") or ""
    try:
        await hostd.call("dbswitch.start", timeout=60.0, url=url, sslmode=sslmode,
                         migrate=bool(migrate), actor=_actor(actor))
    except hostd.HostdError as exc:
        raise RuntimeError(f"Umzug konnte nicht gestartet werden: {exc}") from exc
    logger.warning("Datenbank-Umstellung gestartet von %s: %s", actor,
                   f"extern {target['host']}" if target else "zurück zur eingebauten")
    return {"started": True}


def _actor(actor: str) -> str:
    """Name fuer die Protokollzeile - nur harmlose Zeichen."""
    cleaned = re.sub(r"[^A-Za-z0-9@._ -]", "", actor or "")[:60].strip()
    return cleaned or "unbekannt"


async def switch_status() -> dict:
    result: dict = {}
    if hostexec.host_available():
        try:
            result = await hostd.call("dbswitch.state", timeout=15.0) or {}
        except hostd.HostdError as exc:
            logger.debug("dbswitch.state: %s", exc)
    raw = str(result.get("state") or "")
    steps = []
    for line in raw.splitlines():
        try:
            steps.append(json.loads(line))
        except ValueError:
            continue
    log = [str(line) for line in (result.get("log") or [])]
    done = next((s for s in reversed(steps) if s.get("step") == "done"), None)
    return {"steps": steps, "done": bool(done), "ok": bool(done and done.get("status") == "ok"),
            "log": log[-60:], "mode": current_mode()}
