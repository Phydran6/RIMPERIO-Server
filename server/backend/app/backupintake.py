# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Sicherungen annehmen: ZIP und .rimpbak pruefen, oeffnen
#               und nur versiegelt unter /backups ablegen
# ==============================================================================
"""
Der eine Weg, auf dem eine fertige Sicherung nach ``/backups`` kommt - egal ob im
Browser hochgeladen oder aus dem Verlauf eines Auftrags bereitgelegt (``take``).

* ``.rimpbak`` (Format RIMPBAK1, erkannt am Inhalt, nicht an der Endung): Der Kopf
  sagt ohne Passwort, was drinsteckt - alles ausser RIMPERIO selbst wird abgelehnt.
  Er ist erst nach dem Entschluesseln bestaetigt, darum mit Obergrenzen gelesen.
* ZIP mit offenem ``payload.zip`` (so sieht das Innere einer ``.rimpbak`` aus, und
  so waren sehr alte Sicherungen): Der Inhalt wird mit dem Backup-Schluessel dieses
  Servers verschluesselt (``payload.bin``), bevor die Datei in der Liste steht.
* ZIP mit eigenem Passwort: unveraendert abgelegt.

``/backups/eingang`` fuellt der Assistent des ISO: Sicherungen, die er auf USB, SMB
oder NFS gefunden hat, aber nicht oeffnen kann. Sie warten dort auf den Schluessel
des alten Servers (``waiting``, ``take_waiting``).

Klartext gibt es dabei nur kurz als Zwischendatei (Rechte 0600), die auch im
Fehlerfall verschwindet. Ver- und entschluesselt wird stueckweise - eine grosse
Sicherung liegt also nie als Ganzes im Arbeitsspeicher.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
import shutil
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterator, List

from sqlalchemy.ext.asyncio import AsyncSession

from . import backup

logger = logging.getLogger("rimperio.backup")

BLOCK = 1024 * 1024
# Groesste Sicherung, die angenommen wird - auch fuer den entschluesselten Inhalt.
MAX_BYTES = int(1.5 * 1024 * 1024 * 1024)
MAX_MANIFEST = 16 * 1024 * 1024
TEMP_PREFIX = ".annahme-"
INBOX = "eingang"
ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06")
RIMPERIO = "rimperio-backup"
# Was sonst in einer .rimpbak stecken kann (Feld ``content`` im Kopf).
FOREIGN = {"synology-dss": "NAS-Konfiguration (.dss)", "fritzbox-export": "FRITZ!Box-Konfiguration (.export)",
           "rimperio-mobile": "Mobilgerät", "tar.gz": "Ordner auf einem Rechner"}


class NeedsPassword(ValueError):
    """Kein passender Schluessel: nach dem des Servers fragen, der die Sicherung gemacht hat."""


class TooLarge(ValueError):
    pass


# =============================================================================
# Zwischendateien
# =============================================================================
@contextmanager
def _temp(suffix: str = "") -> Iterator[Path]:
    """Leere Datei neben den Sicherungen, nur fuer das eigene Konto lesbar; am Ende weg."""
    backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = backup.BACKUP_DIR / f"{TEMP_PREFIX}{secrets.token_hex(8)}{suffix}"
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def clean_temp() -> int:
    """Beim Start: Zwischendateien eines abgebrochenen Laufs entfernen (koennen Klartext sein)."""
    left = list(backup.BACKUP_DIR.glob(f"{TEMP_PREFIX}*")) if backup.BACKUP_DIR.is_dir() else []
    for path in left:
        path.unlink(missing_ok=True)
    return len(left)


def _need_space(wanted: int) -> None:
    if shutil.disk_usage(backup.BACKUP_DIR).free < wanted:
        raise ValueError(f"Zu wenig freier Platz für die Sicherung (gebraucht werden etwa {wanted // 2**20 + 1} MB).")


# =============================================================================
# .rimpbak
# =============================================================================
def describe(header: dict) -> str:
    """Was laut Kopf in einer .rimpbak steckt - fuer Meldungen."""
    content = str(header.get("content") or "")[:40]
    job = str(header.get("job") or "").strip()[:80]
    label = FOREIGN.get(content) or (f"Proxmox-VM/-Container ({content})" if "vma" in content or "tar.zst" in content
                                     else f"unbekannt ({content})" if content else "unbekannt")
    return f"„{job}“, {label}" if job else label


def _open_rimpbak(src: BinaryIO, dst: Path, passwords: List[str], limit: int, asked: bool) -> None:
    from . import backupjobs
    header = backupjobs.read_header(src)
    if header.get("content") != RIMPERIO:
        raise ValueError(f"Das ist eine Sicherung von {describe(header)}, kein RIMPERIO-Backup. "
                         "Wie du sie zurückholst, steht im Handbuch unter „Wiederherstellen“.")
    for password in passwords:
        src.seek(0)
        total = 0
        try:
            with open(dst, "wb") as out:
                for plain in backupjobs.decrypt_blocks(src, password):
                    total += len(plain)
                    if total > limit:
                        raise TooLarge(f"Der entschlüsselte Inhalt ist zu groß (max. {limit // 2**20} MB).")
                    out.write(plain)
            return
        except backupjobs.WrongPassword:
            continue
    raise NeedsPassword(
        "Das Passwort passt nicht, oder die Datei ist beschädigt. Gebraucht wird der Backup-Schlüssel des Servers, "
        "der die Sicherung gemacht hat (oder der eigene Schlüssel des Auftrags)." if asked else
        "Diese Sicherung ist mit einem anderen Schlüssel verschlüsselt. Bitte den Backup-Schlüssel des Servers "
        "eingeben, der sie gemacht hat (oder den eigenen Schlüssel des Auftrags).")


# =============================================================================
# ZIP
# =============================================================================
def _manifest(container: zipfile.ZipFile) -> dict:
    try:
        info = container.getinfo("manifest.json")
    except KeyError as exc:
        raise ValueError("Die Datei ist keine gültige RIMPERIO-Sicherung: manifest.json fehlt.") from exc
    if info.file_size > MAX_MANIFEST:
        raise ValueError("Die Datei ist keine gültige RIMPERIO-Sicherung: Manifest zu groß.")
    manifest = json.loads(container.read(info).decode("utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError("Die Datei ist keine gültige RIMPERIO-Sicherung: Manifest hat ein unerwartetes Format.")
    return manifest


def _seal(container: zipfile.ZipFile, manifest: dict, dst: Path, name: str, key: str, limit: int) -> None:
    """Neue ZIP mit verschluesseltem Inhalt - dasselbe Ergebnis wie ``backup.encrypt_bytes``, nur stueckweise."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    if container.getinfo("payload.zip").file_size > limit:
        raise TooLarge(f"Der Inhalt der Sicherung ist zu groß (max. {limit // 2**20} MB).")
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    enc = Cipher(algorithms.AES(backup.derive_key(key, salt)), modes.GCM(nonce)).encryptor()
    digest, total = hashlib.sha256(), 0
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as out:
        with container.open("payload.zip") as plain, out.open("payload.bin", "w", force_zip64=True) as sealed:
            while chunk := plain.read(BLOCK):
                total += len(chunk)
                digest.update(chunk)
                sealed.write(enc.update(chunk))
            enc.finalize()
            sealed.write(enc.tag)
        expected = manifest.get("payload_sha256")
        if expected and digest.hexdigest() != expected:
            raise ValueError("Prüfsumme stimmt nicht — die Sicherungsdatei ist beschädigt.")
        out.writestr("manifest.json", json.dumps({
            **manifest, "name": name, "encrypted": True, "key_hint": "backup_key",
            "payload_sha256": digest.hexdigest(), "payload_bytes": total + len(enc.tag),
            "encryption": backup.encryption_params(salt, nonce)}, indent=2, ensure_ascii=False))


def _free_name(wanted: str) -> str:
    """Name in ``/backups``: der urspruengliche, bei einem Doppel mit neuem Anhang."""
    if backup.NAME_PATTERN.match(wanted or ""):
        if not (backup.BACKUP_DIR / wanted).exists():
            return wanted
        stem = wanted[:len("rimperio-backup-00000000-000000")]
    else:
        stem = f"rimperio-backup-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    return f"{stem}-{secrets.token_hex(3)}.zip"


def _store_zip(src: BinaryIO, key: str, limit: int) -> str:
    try:
        container = zipfile.ZipFile(src)
    except zipfile.BadZipFile as exc:
        raise ValueError("Die Datei ist keine gültige RIMPERIO-Sicherung (ZIP beschädigt oder abgeschnitten).") from exc
    with container, _temp(".zip") as part:
        try:
            manifest = _manifest(container)
            names = container.namelist()
            name = _free_name(str(manifest.get("name") or ""))
            if "payload.zip" in names:
                if not key:
                    raise ValueError(backup.SENSITIVE_NEEDS_PASSPHRASE)
                _seal(container, manifest, part, name, key, limit)
            elif "payload.bin" in names and manifest.get("encrypted") and isinstance(manifest.get("encryption"), dict):
                if container.testzip():
                    raise ValueError("Die Sicherungsdatei ist beschädigt.")
                src.seek(0)
                with open(part, "wb") as out:
                    shutil.copyfileobj(src, out, BLOCK)
            else:
                raise ValueError("Die Datei ist keine gültige RIMPERIO-Sicherung: der Inhalt fehlt.")
        except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, json.JSONDecodeError,
                UnicodeDecodeError) as exc:
            raise ValueError(f"Die Datei ist keine gültige RIMPERIO-Sicherung: {exc}") from exc
        os.replace(part, backup.BACKUP_DIR / name)
    return name


# =============================================================================
# Annehmen und versiegeln
# =============================================================================
async def take(session: AsyncSession, src: BinaryIO, original_name: str = "", passphrase: str = "",
               limit: int = MAX_BYTES) -> dict:
    """Sicherung pruefen und versiegelt ablegen; gibt ihr Manifest zurueck.

    ``passphrase`` gilt fuer ``.rimpbak``; leer = die Schluessel dieses Servers
    probieren. Passt keiner: ``NeedsPassword``. Abgelegt wird erst, wenn alles stimmt.
    """
    size = await asyncio.to_thread(src.seek, 0, os.SEEK_END)
    if size > limit:
        raise TooLarge(f"Datei zu groß (max. {limit // 2**20} MB).")
    backup.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    src.seek(0)
    magic = src.read(8)
    src.seek(0)
    from .backupjobs import MAGIC, BackupError
    rimpbak = magic == MAGIC
    if not rimpbak and magic[:4] not in ZIP_MAGIC:
        raise ValueError("Die Datei ist keine RIMPERIO-Sicherung (erwartet: .zip oder .rimpbak).")
    _need_space(size * (2 if rimpbak else 1) + 16 * 2**20)
    passwords = [passphrase] if passphrase else await backup.own_keys(session) if rimpbak else []
    key = await backup.server_key(session, create=True)

    def work() -> str:
        if not rimpbak:
            return _store_zip(src, key, limit)
        with _temp() as plain:
            _open_rimpbak(src, plain, passwords, limit, asked=bool(passphrase))
            with open(plain, "rb") as fh:
                return _store_zip(fh, key, limit)

    try:
        name = await asyncio.to_thread(work)
    except BackupError as exc:                                      # abgeschnitten, Block beschaedigt …
        raise ValueError(str(exc)) from exc
    manifest = backup.inspect(name)
    manifest["uploaded_from"] = original_name
    logger.warning("Sicherung angenommen: %s (%s)", name, original_name or "aus einem Auftrag")
    return manifest


async def seal(session: AsyncSession, name: str) -> dict:
    """Altbestand: eine Sicherung mit offenem Inhalt an Ort und Stelle verschluesseln."""
    path = backup.backup_path(name)
    if not backup.read_manifest(path).get("open"):
        raise ValueError("Diese Sicherung ist schon verschlüsselt.")
    key = await backup.server_key(session, create=True)
    if not key:
        raise ValueError(backup.SENSITIVE_NEEDS_PASSPHRASE)
    _need_space(path.stat().st_size + 16 * 2**20)

    def work() -> None:
        with _temp(".zip") as part:
            with zipfile.ZipFile(path) as container:
                _seal(container, _manifest(container), part, name, key, limit=2**40)
            os.replace(part, path)

    await asyncio.to_thread(work)
    logger.warning("Sicherung nachträglich verschlüsselt: %s", name)
    return backup.inspect(name)


# =============================================================================
# Eingang: gefunden, noch verschlossen
# =============================================================================
def _waiting_paths() -> List[Path]:
    inbox = backup.BACKUP_DIR / INBOX
    if not inbox.is_dir():
        return []
    return sorted(p for p in inbox.iterdir() if not p.name.startswith(".") and p.is_file() and not p.is_symlink())


def _waiting_path(name: str) -> Path:
    """Nur was wirklich im Eingang liegt - der Name kommt von aussen."""
    path = next((p for p in _waiting_paths() if p.name == name), None)
    if path is None:
        raise FileNotFoundError("Diese Sicherung liegt nicht (mehr) im Eingang.")
    return path


def _look(path: Path) -> dict:
    """Angaben zu einer wartenden Sicherung, soweit ohne Schluessel lesbar."""
    from . import backupjobs
    item = {"name": path.name, "size_bytes": path.stat().st_size, "created_at": None, "job": "", "locked": True, "error": None}
    try:
        with open(path, "rb") as src:
            if src.read(8) == backupjobs.MAGIC:
                src.seek(0)
                header = backupjobs.read_header(src)
                item.update(created_at=str(header.get("created") or "")[:40] or None, job=str(header.get("job") or "")[:200])
            else:
                with zipfile.ZipFile(src) as container:
                    manifest = _manifest(container)
                    item.update(created_at=str(manifest.get("created_at") or "")[:40] or None, locked=False)
    except (backupjobs.BackupError, zipfile.BadZipFile, ValueError, EOFError, OSError) as exc:
        item["error"] = f"Nicht lesbar: {exc}"
    return item


def waiting() -> List[dict]:
    """Was der Assistent gefunden hat und noch auf den Schluessel wartet, neueste zuerst."""
    return sorted((_look(p) for p in _waiting_paths()), key=lambda i: i["created_at"] or "", reverse=True)


def waiting_bytes() -> int:
    return sum(p.stat().st_size for p in _waiting_paths())


async def take_waiting(session: AsyncSession, name: str, passphrase: str = "") -> dict:
    """Aus dem Eingang uebernehmen; die Datei dort geht erst, wenn die Sicherung in der Liste steht."""
    path = _waiting_path(name)
    with open(path, "rb") as src:
        manifest = await take(session, src, original_name=name, passphrase=passphrase)
    path.unlink(missing_ok=True)
    return manifest


def discard_waiting(name: str) -> None:
    _waiting_path(name).unlink()
    logger.warning("Sicherung aus dem Eingang gelöscht: %s", name)


async def seal_waiting(session: AsyncSession) -> int:
    """Einmal am Tag: Was offen im Eingang liegt, braucht keinen Schluessel - versiegeln statt warten."""
    done = 0
    for item in waiting():
        if item["locked"] or item["error"]:
            continue
        try:
            await take_waiting(session, item["name"])
            done += 1
        except (ValueError, OSError) as exc:
            logger.warning("Sicherung %s im Eingang nicht übernommen: %s", item["name"], exc)
    return done
