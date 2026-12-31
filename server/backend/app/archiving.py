# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.31.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Archivierung alter Logs auf externe Ziele (FTP/SFTP/SMB)
# ==============================================================================
"""
Schreibt Logs, die älter als N Tage sind, als gepackte NDJSON-Datei weg und
lädt sie auf ein externes Ziel: FTP(S), SFTP, SMB-Freigabe oder einen
eingebundenen Ordner. Auf Wunsch werden die weggeschriebenen Zeilen danach aus
der Datenbank gelöscht — aber wirklich nur dann, wenn die Datei nachweislich
angekommen ist.

Ablauf eines Laufs:
  1. Stichtag berechnen (jetzt - `age_days`).
  2. Logs älter als der Stichtag blockweise lesen und als `.ndjson.gz` schreiben
     (eine JSON-Zeile pro Eintrag, gut für Wiedereinspielung und grep).
  3. Datei auf das Ziel übertragen.
     Ohne Löschen nur, was seit dem letzten Lauf dazukam - sonst ginge jede
     Nacht der ganze Bestand noch einmal auf die Reise (siehe `_already_archived`).
  4. Optional: genau diese Zeilen löschen (über die gemerkten IDs, nicht über
     den Zeitstempel — sonst könnten inzwischen eingetroffene Zeilen mit
     älterem Datum ungesichert verschwinden).

Die Zugangsdaten liegen in der `settings`-Tabelle; nach außen werden sie nie
zurückgegeben (siehe `public_config`).
"""

import asyncio
import gzip
import json
import logging
import os
import posixpath
import tempfile
from array import array
from datetime import datetime, timedelta

from sqlalchemy import and_, not_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import live, loghandling, secretstore, tenancy
from .models import Log, Setting

logger = logging.getLogger("rimperio.archiving")

SETTING_KEY = "archiving"
HISTORY_KEY = "archiving_history"
# Wohin der letzte gelungene Lauf ging und bis wohin er reichte.
STATE_KEY = "archiving_state"
HISTORY_LIMIT = 20

# Wie viele Zeilen auf einmal aus der Datenbank geholt werden.
BATCH_SIZE = 5000

DEFAULT_CONFIG = {
    "enabled": False,
    # ftp | ftps | sftp | smb | local
    "protocol": "sftp",
    "host": "",
    "port": 0,                 # 0 = Standardport des Protokolls
    "username": "",
    "password": "",
    "remote_path": "/rimperio",  # Zielordner (bei SMB: Pfad innerhalb der Freigabe)
    "share": "",               # nur SMB: Name der Freigabe
    "domain": "",              # nur SMB: Windows-Domäne (optional)
    # Logs, die älter sind als das, werden archiviert.
    "age_days": 90,
    # Nach erfolgreicher Übertragung aus der Datenbank löschen.
    "delete_after": False,
    # Zeitplan: täglich zu dieser Stunde (Serverzeit). -1 = nur von Hand.
    "schedule_hour": 3,
    "verify_cert": True,
}

SECRET_FIELDS = ("password",)

DEFAULT_PORTS = {"ftp": 21, "ftps": 21, "sftp": 22, "smb": 445}


# =============================================================================
# Konfiguration
# =============================================================================

async def load_config(db: AsyncSession) -> dict:
    result = await db.execute(select(Setting).where(Setting.key == SETTING_KEY))
    row = result.scalar_one_or_none()
    config = dict(DEFAULT_CONFIG)
    if row and isinstance(row.value, dict):
        config.update(row.value)
    return await secretstore.reveal(SETTING_KEY, config)


async def save_config(db: AsyncSession, config: dict) -> None:
    stored = await secretstore.hide(SETTING_KEY, config)
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row:
        row.value = stored
    else:
        db.add(Setting(key=SETTING_KEY, value=stored, description="Archivierung alter Logs"))
    await db.commit()


def public_config(config: dict) -> dict:
    safe = {k: v for k, v in config.items() if k not in SECRET_FIELDS}
    safe["password_set"] = bool(config.get("password"))
    return safe


async def _load_value(db: AsyncSession, key: str):
    row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
    return row.value if row else None


async def _save_value(db: AsyncSession, key: str, value, description: str) -> None:
    row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
    if row:
        row.value = value
    else:
        db.add(Setting(key=key, value=value, description=description))
    await db.commit()


async def load_history(db: AsyncSession) -> list:
    value = await _load_value(db, HISTORY_KEY)
    return value if isinstance(value, list) else []


async def add_history(db: AsyncSession, entry: dict) -> None:
    """Schreibt einen Lauf in die Historie (neueste zuerst, begrenzt)."""
    # Neue Liste: an Ort und Stelle geaendert, sieht SQLAlchemy beim Zuweisen
    # keinen Unterschied und schreibt nichts.
    history = [entry, *await load_history(db)][:HISTORY_LIMIT]
    await _save_value(db, HISTORY_KEY, history, "Letzte Archivierungsläufe")


# =============================================================================
# Übertragung
# =============================================================================

def _port(config: dict) -> int:
    port = int(config.get("port") or 0)
    return port or DEFAULT_PORTS.get(config.get("protocol", ""), 0)


def _upload_ftp(config: dict, local_path: str, filename: str) -> str:
    """FTP bzw. FTPS. Bei "ftps" wird die Verbindung verschlüsselt."""
    import ftplib
    import ssl

    remote_dir = config.get("remote_path") or "/"
    secure = config.get("protocol") == "ftps"

    if secure:
        context = ssl.create_default_context()
        if not config.get("verify_cert", True):
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        ftp = ftplib.FTP_TLS(context=context)
    else:
        ftp = ftplib.FTP()

    ftp.connect(config["host"], _port(config), timeout=30)
    ftp.login(config.get("username") or "anonymous", config.get("password") or "")
    if secure:
        ftp.prot_p()  # auch die Datenverbindung verschlüsseln, nicht nur den Login

    try:
        _ftp_makedirs(ftp, remote_dir)
        ftp.cwd(remote_dir)
        with open(local_path, "rb") as handle:
            ftp.storbinary(f"STOR {filename}", handle)
        return posixpath.join(remote_dir, filename)
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()


def _ftp_makedirs(ftp, path: str) -> None:
    """Legt den Zielordner an, falls er fehlt (Ebene für Ebene)."""
    current = "/" if path.startswith("/") else ""
    for part in path.strip("/").split("/"):
        if not part:
            continue
        current = posixpath.join(current, part)
        try:
            ftp.mkd(current)
        except Exception:
            pass  # existiert bereits - der Wechsel unten deckt Fehler auf


def _upload_sftp(config: dict, local_path: str, filename: str) -> str:
    import paramiko

    remote_dir = config.get("remote_path") or "."
    transport = paramiko.Transport((config["host"], _port(config)))
    try:
        transport.connect(username=config.get("username"), password=config.get("password"))
        sftp = paramiko.SFTPClient.from_transport(transport)

        # Ordner Ebene für Ebene anlegen
        current = "/" if remote_dir.startswith("/") else ""
        for part in remote_dir.strip("/").split("/"):
            if not part:
                continue
            current = posixpath.join(current, part)
            try:
                sftp.stat(current)
            except IOError:
                sftp.mkdir(current)

        target = posixpath.join(remote_dir, filename)
        sftp.put(local_path, target)
        sftp.close()
        return target
    finally:
        transport.close()


def _upload_smb(config: dict, local_path: str, filename: str) -> str:
    """SMB-Freigabe (Windows-Server, NAS)."""
    import smbclient

    share = (config.get("share") or "").strip("/\\")
    if not share:
        raise ValueError("Für SMB muss eine Freigabe angegeben werden")

    smbclient.ClientConfig(
        username=config.get("username") or None,
        password=config.get("password") or None,
    )

    base = rf"\\{config['host']}\{share}"
    sub = (config.get("remote_path") or "").strip("/\\").replace("/", "\\")
    remote_dir = f"{base}\\{sub}" if sub else base

    # Ordner Ebene für Ebene anlegen
    current = base
    for part in sub.split("\\") if sub else []:
        if not part:
            continue
        current = f"{current}\\{part}"
        try:
            smbclient.stat(current)
        except Exception:
            smbclient.mkdir(current)

    target = f"{remote_dir}\\{filename}"
    with open(local_path, "rb") as source, smbclient.open_file(target, mode="wb") as dest:
        while chunk := source.read(1024 * 1024):
            dest.write(chunk)
    return target


def _upload_local(config: dict, local_path: str, filename: str) -> str:
    """Eingebundener Ordner (z.B. ein per Docker gemountetes Netzlaufwerk)."""
    import shutil

    remote_dir = config.get("remote_path") or "/archive"
    os.makedirs(remote_dir, exist_ok=True)
    target = os.path.join(remote_dir, filename)
    shutil.copyfile(local_path, target)
    return target


UPLOADERS = {
    "ftp": _upload_ftp,
    "ftps": _upload_ftp,
    "sftp": _upload_sftp,
    "smb": _upload_smb,
    "local": _upload_local,
}


def upload_sync(config: dict, local_path: str, filename: str) -> str:
    """Überträgt eine Datei; gibt den Zielpfad zurück. Blockierend."""
    protocol = config.get("protocol", "")
    uploader = UPLOADERS.get(protocol)
    if not uploader:
        raise ValueError(f"Unbekanntes Protokoll: {protocol}")
    if protocol != "local" and not config.get("host"):
        raise ValueError("Kein Zielserver angegeben")
    return uploader(config, local_path, filename)


async def test_target(config: dict) -> dict:
    """Legt eine kleine Testdatei am Ziel ab - beweist Erreichbarkeit und Schreibrecht."""
    filename = f"rimperio-test-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.txt"
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as handle:
        handle.write("RIMPERIO Verbindungstest\n")
        temp_path = handle.name

    try:
        target = await asyncio.to_thread(upload_sync, config, temp_path, filename)
        return {"success": True, "message": f"Testdatei abgelegt: {target}"}
    except ImportError as exc:
        return {"success": False, "message": f"Benötigtes Paket fehlt im Backend: {exc}"}
    except Exception as exc:
        return {"success": False, "message": str(exc)}
    finally:
        os.unlink(temp_path)


# =============================================================================
# Lauf
# =============================================================================

def _target(config: dict) -> list:
    """Woran man das Ziel erkennt: ein neues Ziel bekommt wieder alles."""
    return [config.get(k) for k in ("protocol", "host", "share", "remote_path")]


async def _already_archived(db: AsyncSession, config: dict):
    """Bedingung: Zeilen, die der letzte Lauf schon an dieses Ziel gebracht hat (None = keine).

    Was danach erst ankam, gehoert nicht dazu, auch wenn es ein altes Datum
    traegt: ein Agent, der lange offline war, liefert seine Logs nach.
    """
    state = await _load_value(db, STATE_KEY)
    if tenancy.current() is not None or not isinstance(state, dict) or state.get("target") != _target(config):
        return None
    return and_(Log.timestamp < datetime.fromisoformat(state["until"]),
                Log.created_at < datetime.fromisoformat(state["started"]))


async def deleted_earlier(db: AsyncSession, config: dict) -> dict:
    """Stufen, die geloescht werden, bevor sie alt genug fuer das Archiv sind: {Stufe: Tage}."""
    from .diskguard import _retention_days
    limit = await _retention_days(db)
    tiers = await loghandling.load_tiers(db)
    days = {name: min(tiers.get(name) or limit, limit) for name in loghandling.LEVEL_GROUPS}
    return {name: n for name, n in days.items() if n <= int(config.get("age_days") or 0)}


ARCHIVE_COLUMNS = ("id", "timestamp", "hostname", "ip_address", "facility", "level", "source",
                   "message", "raw_message", "extra_data")


def _pack(out, rows) -> None:
    for row in rows:
        item = dict(zip(ARCHIVE_COLUMNS, row))
        item["timestamp"] = item["timestamp"].isoformat() if item["timestamp"] else None
        out.write(json.dumps(item, ensure_ascii=False) + "\n")


async def _write_archive(db: AsyncSession, cutoff: datetime, temp_path: str, done=None) -> array:
    """Schreibt alle Logs älter als `cutoff` nach `temp_path`, außer `done`. Gibt die IDs zurück."""
    ids = array("q")
    query = select(*(getattr(Log, name) for name in ARCHIVE_COLUMNS)).where(Log.timestamp < cutoff)
    if done is not None:
        query = query.where(not_(done))

    with gzip.open(temp_path, "wt", encoding="utf-8") as out:
        while True:
            rows = (await db.execute(
                query.where(Log.id > (ids[-1] if ids else 0)).order_by(Log.id).limit(BATCH_SIZE))).all()
            if not rows:
                return ids
            await asyncio.to_thread(_pack, out, rows)               # packen kostet Rechenzeit
            ids.extend(row.id for row in rows)


@live.traced("logs", "archiving", "Logs archivieren", link="/settings/archiving")
async def run_archiving(db: AsyncSession, config: dict, triggered_by: str = "manuell") -> dict:
    """Führt einen Archivierungslauf aus und schreibt das Ergebnis in die Historie."""
    started = datetime.utcnow()
    age_days = int(config.get("age_days") or 0)
    if age_days <= 0:
        result = {"success": False, "message": "Ungültiges Alter (age_days muss > 0 sein)"}
        live.close("error", result["message"])
        await add_history(db, {**result, "at": started.isoformat(), "triggered_by": triggered_by})
        return result

    cutoff = started - timedelta(days=age_days)
    filename = (
        f"rimperio-logs-bis-{cutoff.strftime('%Y%m%d')}"
        f"-{started.strftime('%Y%m%d%H%M%S')}.ndjson.gz"
    )

    handle = tempfile.NamedTemporaryFile(suffix=".ndjson.gz", delete=False)
    temp_path = handle.name
    handle.close()

    try:
        done = None if config.get("delete_after") else await _already_archived(db, config)
        live.say(f"Logs bis {cutoff:%d.%m.%Y} werden zusammengestellt …")
        ids = await _write_archive(db, cutoff, temp_path, done)
        written = len(ids)

        if not written:
            result = {
                "success": True,
                "message": f"Nichts zu archivieren (keine {'neuen ' if done is not None else ''}Logs älter als {age_days} Tage)",
                "archived": 0,
                "deleted": 0,
            }
            await add_history(db, {**result, "at": started.isoformat(), "triggered_by": triggered_by})
            return result

        size = os.path.getsize(temp_path)
        live.say(f"{written} Logs ({live.size(size)}) werden übertragen …")
        target = await asyncio.to_thread(upload_sync, config, temp_path, filename)

        deleted = 0
        if config.get("delete_after"):
            # Bewusst über die gemerkten IDs: zwischenzeitlich eingetroffene
            # Zeilen mit altem Zeitstempel wären sonst nicht in der Datei,
            # würden aber gelöscht.
            for start in range(0, len(ids), BATCH_SIZE):
                removed = await db.execute(text("DELETE FROM logs WHERE id = ANY(CAST(:ids AS bigint[]))"),
                                           {"ids": list(ids[start:start + BATCH_SIZE])})
                await db.commit()
                deleted += removed.rowcount or 0
        elif tenancy.current() is None:                             # sonst waere es nur ein Teil der Logs
            await _save_value(db, STATE_KEY, {"target": _target(config), "until": cutoff.isoformat(),
                                              "started": started.isoformat()}, "Stand der Archivierung")

        result = {
            "success": True,
            "message": f"{written:,} Logs archiviert nach {target}".replace(",", "."),
            "archived": written,
            "deleted": deleted,
            "file": filename,
            "target": target,
            "bytes": size,
        }
    except ImportError as exc:
        result = {"success": False, "message": f"Benötigtes Paket fehlt im Backend: {exc}"}
    except Exception as exc:
        logger.error("Archivierung fehlgeschlagen: %s", exc)
        result = {"success": False, "message": str(exc)}
        # Nach einem Datenbankfehler ist die Transaktion verdorben. Ohne
        # Rollback scheitert gleich darauf auch add_history - der
        # Fehlschlag stuende dann nirgends in der Historie.
        try:
            await db.rollback()
        except Exception as rollback_exc:                           # defensiv
            logger.warning("Rollback nach Archivierungsfehler: %s", rollback_exc)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)

    result["duration_seconds"] = round((datetime.utcnow() - started).total_seconds(), 1)
    live.close("done" if result["success"] else "error", result["message"])
    await add_history(db, {**result, "at": started.isoformat(), "triggered_by": triggered_by})
    return result
