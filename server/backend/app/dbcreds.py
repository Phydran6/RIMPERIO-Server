# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.07.03.46
# Beschreibung: RIMPERIO - kurzlebige Datenbank-Konten und JWT-Geheimnis aus
#               OpenBao (Sicherheitsumbau Stufe 4b); versiegelt: Entsperr-Seite
#               (app/sealed.py) bis zum Wiederherstellungsschluessel
# ==============================================================================
"""
Steht ``RIMPERIO_DB_SOURCE=openbao`` in der Umgebung (der Host-Helfer setzt es
bei der Umstellung, siehe agent/internal/hostd/bao_db.go), gibt es kein
Datenbank-Passwort mehr in der .env:

* **Backend:** holt sich vor dem ersten Zugriff ein Konto aus OpenBao
  (``database/creds/backend``, 1 h, wird alle 20 min verlaengert) und wechselt
  nach jedem Verbindungsaufbau per ``SET ROLE`` in die Besitzerrolle
  (``DB_USER``) - Rechte und Besitz der Tabellen bleiben wie bisher.
* **Syslog-Empfaenger:** bekommt ein eigenes Konto mit nur den noetigen
  Rechten (``database/creds/syslog``, Gruppe ``rimperio_syslog``). Das Backend
  legt es als ``syslog.json`` in ein Volume im Arbeitsspeicher (tmpfs) - nie
  auf Platte - und verlaengert es.
* **JWT-Geheimnis:** liegt in OpenBao (``rimperio/config/jwt``); beim ersten
  Start kommt es aus der .env dorthin, danach entfernt der Host-Helfer es aus
  der .env.

Ohne diese Einstellung (Docker Desktop, externe Datenbank) bleibt alles beim
Passwort aus der Umgebung. Im Cluster (ab 0.58) gilt dasselbe wie beim
Einzelserver, sobald OpenBao auf beiden Knoten im Verbund steht: die Rollen
wandern per Replikation mit, die URL nennt beide Knoten ohne Passwort.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import bao
from .config import settings

logger = logging.getLogger("rimperio.dbcreds")

SOURCE = os.getenv("RIMPERIO_DB_SOURCE", "").strip().lower()
CREDS_DIR = Path(os.getenv("RIMPERIO_DB_CREDS_DIR", "/run/rimperio-db"))
SYSLOG_FILE = CREDS_DIR / "syslog.json"
# Konto des Backends fuer Nebenprozesse im selben Container (Wartungsskripte,
# "docker compose exec backend python ..."): /tmp ist dort tmpfs, die Datei
# nur fuer das Konto des Backends (und root) lesbar.
BACKEND_FILE = Path(os.getenv("RIMPERIO_DB_BACKEND_FILE", "/tmp/.rimperio-db/backend.json"))
SYSLOG_GROUP = "rimperio_syslog"
JWT_PATH = "config/jwt"
RENEW_EVERY = 20 * 60
BACKEND_TTL = 3600
SYSLOG_TTL = 24 * 3600

_state: Dict[str, Any] = {"user": "", "password": "", "lease": "", "until": 0.0,
                          "syslog_lease": "", "syslog_until": 0.0, "error": ""}


class DBCredsError(RuntimeError):
    pass


def active() -> bool:
    """Kommen die Datenbank-Konten aus OpenBao?"""
    return SOURCE == "openbao" and bao.enabled() and not settings.database_is_external


def owner() -> str:
    return settings.db_user or "rimperio"


def credentials() -> Optional[Tuple[str, str]]:
    """Aktuelles Konto des Backends (synchron - fuer den Verbindungsaufbau)."""
    if _state["user"]:
        return _state["user"], _state["password"]
    # Nebenprozess: das Konto des laufenden Backends mitbenutzen.
    try:
        data = json.loads(BACKEND_FILE.read_text())
    except (OSError, ValueError):
        return None
    if data.get("user") and data.get("password") and float(data.get("until") or 0) > time.time():
        return data["user"], data["password"]
    return None


def _set_backend(creds: Dict[str, Any]) -> None:
    _state.update(user=creds["user"], password=creds["password"], lease=creds["lease"],
                  until=creds["until"], error="")
    try:
        BACKEND_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = BACKEND_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump({"user": creds["user"], "password": creds["password"], "until": creds["until"]}, fh)
        os.replace(tmp, BACKEND_FILE)
    except OSError as exc:
        logger.warning("Datenbank-Konto fuer Nebenprozesse nicht abgelegt: %s", exc)


def status() -> Dict[str, Any]:
    """Fuer die Oberflaeche - ohne Passwort."""
    return {"source": "openbao" if active() else "env",
            "user": _state["user"] if active() else settings.db_user,
            "valid_until": int(_state["until"]) or None,
            "syslog_valid_until": int(_state["syslog_until"]) or None,
            "error": _state["error"]}


# =============================================================================
# OpenBao
# =============================================================================
async def _issue(role: str) -> Dict[str, Any]:
    resp = await bao.request("GET", f"database/creds/{role}")
    if resp.status_code != 200:
        raise DBCredsError(f"Konto {role}: {bao._errors(resp)}")
    body = resp.json()
    data = body.get("data") or {}
    if not data.get("username") or not data.get("password") or not body.get("lease_id"):
        raise DBCredsError(f"Konto {role}: unvollstaendige Antwort")
    return {"user": data["username"], "password": data["password"], "lease": body["lease_id"],
            "until": time.time() + int(body.get("lease_duration") or 0)}


async def _renew(lease: str, increment: int) -> Optional[float]:
    """Verlaengert ein Konto. Gibt das neue Ende zurueck oder None."""
    if not lease:
        return None
    try:
        resp = await bao.request("PUT", "sys/leases/renew", json={"lease_id": lease, "increment": increment})
    except bao.BaoError as exc:
        logger.warning("Verlaengern: %s", exc)
        return None
    if resp.status_code != 200:
        return None
    ttl = int((resp.json() or {}).get("lease_duration") or 0)
    # Kurz vor max_ttl gibt OpenBao weniger als verlangt - dann neu holen.
    if ttl < increment // 2:
        return None
    return time.time() + ttl


async def _load_jwt() -> None:
    """JWT-Geheimnis aus OpenBao; beim ersten Mal aus der .env dorthin."""
    stored = await bao.kv_get(JWT_PATH) or {}
    secret = str(stored.get("secret") or "")
    if len(secret) >= 32:
        settings.jwt_secret = secret
        return
    env = os.getenv("JWT_SECRET", "").strip()
    if len(env) >= 32 and env.lower() not in ("change-me", "changeme"):
        secret, origin = env, "aus der .env übernommen"
    else:
        secret, origin = secrets.token_hex(32), "neu erzeugt (alle Anmeldungen enden)"
    await bao.kv_put(JWT_PATH, {"secret": secret})
    settings.jwt_secret = secret
    logger.warning("JWT-Geheimnis liegt jetzt in OpenBao (%s).", origin)


async def prepare() -> None:
    """Beim Start, vor jedem Datenbankzugriff: Konto und JWT-Geheimnis holen.

    Ohne Konto kann das Backend nicht arbeiten - darum so lange versuchen,
    bis es klappt (OpenBao startet evtl. noch, der Host-Helfer entsperrt es).
    """
    if not active():
        return
    from . import sealed
    sealed.wake = asyncio.Event()           # an diese Schleife gebunden
    delay = 2.0
    while True:
        try:
            await _load_jwt()
            creds = await _issue("backend")
            _set_backend(creds)
            logger.warning("Datenbank: kurzlebiges Konto %s aus OpenBao (gültig bis %s).",
                           creds["user"], time.strftime("%H:%M", time.localtime(creds["until"])))
            await sealed.stop()
            return
        except (bao.BaoError, DBCredsError, Exception) as exc:     # defensiv: weiter versuchen
            _state["error"] = str(exc)
            logger.warning("Datenbank-Konto aus OpenBao noch nicht da (%s) - neuer Versuch in %.0f s",
                           exc, delay)
            # Kann der Host OpenBao nicht allein entsperren: Entsperr-Seite,
            # bis jemand den Wiederherstellungsschluessel eingibt.
            if bao.SEALED_HINT in str(exc) or bao.SEALED_HINT in bao.status_error():
                await sealed.start()
        sealed.wake.clear()
        try:
            await asyncio.wait_for(sealed.wake.wait(), timeout=delay)
            delay = 2.0
        except asyncio.TimeoutError:
            delay = min(delay * 2, 30.0)


async def refresh_backend() -> None:
    """Verlaengern; geht das nicht mehr, ein neues Konto (neue Verbindungen
    nutzen es, alte laufen aus, bis OpenBao das alte Konto widerruft)."""
    until = await _renew(_state["lease"], BACKEND_TTL)
    if until:
        _set_backend({**_state, "until": until})
        return
    creds = await _issue("backend")
    _set_backend(creds)
    logger.warning("Datenbank: neues Konto %s aus OpenBao.", creds["user"])


# =============================================================================
# Syslog-Empfaenger
# =============================================================================
GRANTS = (
    f"GRANT SELECT, INSERT, UPDATE ON agents, logs TO {SYSLOG_GROUP}",
    f"GRANT SELECT ON settings TO {SYSLOG_GROUP}",
)


async def grant_syslog(db) -> None:
    """Rechte der Gruppe rimperio_syslog - nur was der Empfaenger braucht."""
    from sqlalchemy import text
    await db.execute(text(
        f"DO $$BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{SYSLOG_GROUP}') "
        f"THEN CREATE ROLE {SYSLOG_GROUP} NOLOGIN; END IF; END$$"))
    for stmt in GRANTS:
        await db.execute(text(stmt))
    for table, rights in (("log_rules", "SELECT, UPDATE"), ("log_noise", "SELECT, INSERT, UPDATE")):
        if (await db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"})).scalar():
            await db.execute(text(f"GRANT {rights} ON {table} TO {SYSLOG_GROUP}"))
    for table in ("agents", "logs"):
        seq = (await db.execute(text("SELECT pg_get_serial_sequence(:t, 'id')"), {"t": table})).scalar()
        if seq:
            await db.execute(text(f"GRANT USAGE, SELECT ON SEQUENCE {seq} TO {SYSLOG_GROUP}"))
    await db.commit()


def _read_syslog_file() -> Dict[str, Any]:
    try:
        return json.loads(SYSLOG_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _write_syslog_file(creds: Dict[str, Any]) -> None:
    CREDS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SYSLOG_FILE.with_suffix(".tmp")
    payload = {"user": creds["user"], "password": creds["password"], "lease": creds["lease"],
               "until": int(creds["until"]), "written": int(time.time())}
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    os.fchmod(fd, 0o644)                # unabhaengig von der umask: Syslog liest
    with os.fdopen(fd, "w") as fh:
        json.dump(payload, fh)
    os.replace(tmp, SYSLOG_FILE)


async def after_vault_restore() -> None:
    """Der Tresor kam aus einer Sicherung: die Konten dieses Prozesses kennt er
    nicht. Sofort neue ausstellen (die alten laufen in PostgreSQL aus)."""
    if not active():
        return
    _state.update(lease="", syslog_lease="")
    for what, step in (("Backend", refresh_backend), ("Syslog", refresh_syslog)):
        try:
            await step()
        except Exception as exc:                                    # defensiv
            _state["error"] = f"{what}: {exc}"
            logger.warning("Datenbank-Konto (%s) nach dem Zurückspielen des Tresors: %s", what, exc)


async def refresh_syslog() -> None:
    """Konto des Syslog-Empfaengers verlaengern oder neu ausstellen.

    Nach einem Neustart des Backends steht das Konto noch im Volume (tmpfs
    lebt, solange der Syslog-Container laeuft) - dann wird es nur verlaengert,
    der Empfaenger muss sich nicht neu verbinden.
    """
    current = _read_syslog_file()
    lease = _state["syslog_lease"] or current.get("lease", "")
    until = await _renew(lease, SYSLOG_TTL)
    if until and current.get("lease") == lease:
        _state.update(syslog_lease=lease, syslog_until=until)
        return
    creds = await _issue("syslog")
    _write_syslog_file(creds)
    _state.update(syslog_lease=creds["lease"], syslog_until=creds["until"])
    logger.warning("Syslog-Empfänger: neues kurzlebiges Konto %s.", creds["user"])


async def loop() -> None:
    """Hintergrund: Rechte setzen, Syslog-Konto ausstellen, beides verlaengern."""
    from .database import async_session
    if not active():
        return
    delay = 5
    while True:
        try:
            async with async_session() as db:
                await grant_syslog(db)
            await refresh_syslog()
            break
        except Exception as exc:                                    # defensiv
            _state["error"] = str(exc)
            logger.warning("Syslog-Konto: %s - neuer Versuch in %s s", exc, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 300)
    while True:
        await asyncio.sleep(RENEW_EVERY)
        for what, step in (("Backend", refresh_backend), ("Syslog", refresh_syslog)):
            try:
                await step()
            except Exception as exc:                                # defensiv
                _state["error"] = f"{what}: {exc}"
                logger.warning("Datenbank-Konto (%s) nicht verlängert: %s", what, exc)
        try:
            async with async_session() as db:
                await grant_syslog(db)          # log_rules, log_noise kommen evtl. spaeter dazu
        except Exception as exc:                                    # defensiv
            logger.debug("Syslog-Rechte: %s", exc)
