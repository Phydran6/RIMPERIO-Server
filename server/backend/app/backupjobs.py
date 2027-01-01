# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Backup-Bereich: Orte, Auftraege, Laeufe; verschluesselt
#               (AES-256-GCM, Strom-Format RIMPBAK1), Zeitplan, Aufbewahrung;
#               Orte: SMB, SFTP, FTP(S), S3, WebDAV, STRATO HiDrive, SharePoint,
#               OneDrive (Business und privat), Google Drive und Dropbox; Proxmox-VMs
#               per vzdump und Upload vom Knoten auch an einen Ort; ein Auftrag je System
#               mit mehreren Orten (je Ort ein Lauf, Aufbewahrung je Ort, Zusammenfuehren)
# ==============================================================================
"""
Das Backup-System von RIMPERIO.

Drei Begriffe:

* **Ort** (``BackupTarget``) - WOHIN gesichert wird: ein Ordner am
  RIMPERIO-Server, eine SMB-Freigabe (typisch: das Synology-NAS), SFTP, FTP(S),
  Cloud-Speicher (S3), WebDAV, STRATO HiDrive (WebDAV bzw. SFTP), SharePoint,
  OneDrive for Business, OneDrive (privat), Google Drive oder Dropbox (diese
  fuenf in ``app/backupcloud.py``, eingerichtet per Assistent).
  Zugangsdaten liegen in Vaultwarden bzw. lokal verschluesselt (app/vault.py).
* **Auftrag** (``BackupJob``) - WAS gesichert wird, WANN und WOHIN. Ein Auftrag
  je System, mit beliebig vielen Orten (``target_ids``): die Daten werden einmal
  geholt und verschluesselt und an jedem Ort abgelegt.

  ==========  ===============================================================
  rimperio    RIMPERIO selbst (Datenbank-Bereiche wie unter *Sicherung*)
  files       Ordner auf einem Rechner mit Agent (Linux, Windows, Raspberry Pi)
  nas_config  Konfiguration eines Synology-NAS (.dss)
  nas_task    Hyper-Backup-Aufgabe auf dem NAS anstossen und ueberwachen
  mdm_device  Mobilgeraet komplett: Geraetedaten, Apps, Bilder (app/mdm/export.py)
  fritz_config Konfiguration einer FRITZ!Box (.export, ueber die Sonde)
  pve         Proxmox-VM/-Container per vzdump auf einen Proxmox-Speicher,
              auf Wunsch weiter an einen Ort (HiDrive, S3, NAS …)
  ==========  ===============================================================

* **Lauf** (``BackupRun``) - ein Ergebnis mit Ort, Groesse, Pruefsumme, Protokoll.
  Je Ort ein Lauf; die Laeufe einer Ausfuehrung teilen sich ``batch_id`` (Id des
  ersten Laufs, der die Daten holt).

Verschluesselung
----------------
Alles, was RIMPERIO selbst ablegt, ist verschluesselt (abschaltbar je
Auftrag). Format ``RIMPBAK1`` - ein Strom, damit auch grosse Rechner-
Sicherungen nicht in den Speicher muessen::

    "RIMPBAK1" | u32 Laenge | Kopf (JSON: kdf, salt, Iterationen, Inhalt …)
    je Block:  u32 Laenge | AES-256-GCM(Block)    (Nonce = Basis | Blocknummer,
                                                  AAD = Kopf-Hash | Nr | letzter?)

Der Schluessel kommt aus einem Passwort (PBKDF2-SHA256, 600 000 Runden), das in
Vaultwarden liegt ("RIMPERIO · Backup-Schlüssel"). Wer RIMPERIO verliert, kann mit
diesem Passwort und ``docs/backup/rimperio-decrypt.py`` jede Datei selbst
entschluesseln. Abschneiden oder Vertauschen von Bloecken faellt beim
Entschluesseln auf.

Rechner-Sicherungen laufen so: RIMPERIO legt einen Lauf mit Einmal-Schluessel
an und schickt dem Agent ein kurzes Skript. Das packt die Ordner (Linux: ueber
das Hilfsskript mit root-Rechten, Windows: tar.exe) und schickt den Strom per
HTTPS an ``PUT /api/backup-upload/{lauf}``. Der Server verschluesselt beim
Empfang und legt die Datei am Ort ab. Der Rechner bekommt nie Zugang zum Ort.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import posixpath
import secrets
import shlex
import shutil
import struct
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO, Callable, Dict, Iterator, List, Optional, Tuple

from sqlalchemy import desc, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from . import backupcloud, journal, live, retention, vault
from .models import (Agent, BackupJob, BackupRun, BackupTarget, Command, FritzDevice, MdmDevice, NasDevice, PveHost,
                     PveLink, Setting, StoredSecret)

logger = logging.getLogger("rimperio.backupjobs")

MAGIC = b"RIMPBAK1"
CHUNK = 1024 * 1024
LOG_LINES = 400                          # je Lauf - ein vzdump mit Fortschritt je Prozent passt hinein
MAX_HEADER, MAX_BLOCK, MAX_KDF_ITER = 64 * 1024, 64 * 2**20, 10_000_000   # Grenzen beim Lesen fremder Dateien
KDF_ITER = 600_000          # OWASP 2023; alte Dateien tragen ihre Rundenzahl im Kopf
LOCAL_ROOT = Path(os.getenv("RIMPERIO_BACKUP_DIR", "/backups")) / "jobs"
WORK_DIR = Path(os.getenv("RIMPERIO_BACKUP_WORK", tempfile.gettempdir())) / "rimperio-backup"
DEFAULT_KEY_SETTING = "backup_default_key"
UPLOAD_WAIT = timedelta(hours=12)

KINDS = {
    "rimperio": "RIMPERIO-Server",
    "files": "Ordner auf einem Rechner",
    "nas_config": "NAS-Konfiguration",
    "nas_task": "Hyper Backup auf dem NAS",
    "fritz_config": "FRITZ!Box-Konfiguration",
    "mdm_device": "Mobilgerät",
    "pve": "Proxmox-VM/-Container (vzdump)",
}
TARGET_KINDS = {"smb": "SMB-Freigabe (NAS, Windows)", "s3": "Cloud-Speicher (S3)",
                "hidrive": "STRATO HiDrive", "webdav": "WebDAV",
                "sftp": "SFTP", "ftp": "FTP", "ftps": "FTPS",
                "sharepoint": "SharePoint", "onedrive_biz": "OneDrive for Business", "onedrive": "OneDrive (privat)",
                "gdrive": "Google Drive", "dropbox": "Dropbox",
                "local": "Ordner am RIMPERIO-Server (veraltet)"}
# Neue Orte: RIMPERIO selbst speichert keine Sicherungen - sie gehoeren an einen
# Ort ausserhalb des Servers (NAS, SFTP, Cloud). "local" bleibt nur lesbar fuer
# Altbestand (Wiederherstellen, Herunterladen), neue Laeufe lehnt run_job ab.
NEW_TARGET_KINDS = ("smb", "s3", "hidrive", "webdav", "sftp", "ftps", "ftp", *backupcloud.CLOUD_KINDS)
DEFAULT_PORTS = {"sftp": 22, "ftp": 21, "ftps": 21, "smb": 445}

# STRATO HiDrive: zwei Wege. WebDAV gibt es in jedem Tarif, nimmt aber je Datei
# hoechstens 4 GB an - groessere Sicherungen legt RIMPERIO darum in Teilen ab
# (<name>.part001, .part002 …) und setzt sie beim Holen wieder zusammen. SFTP
# braucht das Protokoll-Paket (bzw. einen Tarif, der es enthaelt) und kennt keine
# Grenze. Das Heimatverzeichnis liegt auf beiden Wegen unter /users/<benutzer>.
# Fuer den Objektspeicher "HiDrive S3" gibt es eine S3-Vorlage (S3_PRESETS).
HIDRIVE_HOSTS = {"webdav": "webdav.hidrive.strato.com", "sftp": "sftp.hidrive.strato.com"}


def hidrive_rights_path(user: str) -> str:
    """Wo ein HiDrive-Administrator die Protokolle eines Nutzers freigibt (Weboberflaeche, Stand 12/2026)."""
    return (f"my.hidrive.com als Administrator → Verwaltung → Nutzer → Stift beim Nutzer „{user}“ → "
            "„Zugriffsrechte und Protokolle“ → Stift → WebDAV und FTPS/SFTP anhaken")
HIDRIVE_PART_BYTES = 3 * 2**30          # sicher unter der WebDAV-Grenze von 4 GB je Datei

# Uebertragung in Teilen (HiDrive immer, WebDAV/SFTP auf Wunsch): Die Datei wird
# zuerst unter STAGE_DIR bereitgelegt und dann Teil fuer Teil ueber mehrere
# Verbindungen gleichzeitig hochgeladen - eine einzelne Verbindung zu HiDrive ist
# wegen der Latenz langsam, mehrere gleichen das aus (wie rclone --transfers).
# Mit Uebertragungsfenster (z. B. 22:00-06:00) startet nach Fensterende kein neuer
# Teil mehr; der Lauf wartet ("paused") und macht im naechsten Fenster weiter.
STAGE_DIR = Path(os.getenv("RIMPERIO_BACKUP_DIR", "/backups")) / "staging"
DEFAULT_PART_MB = 256
PART_RETRIES = (15, 60)                 # Wartezeit vor dem 2. und 3. Versuch eines Teils (Sekunden)
MAX_FAILED_WINDOWS = 3                  # so viele Fenster nacheinander ohne Fortschritt -> Fehler
CONNECT_TIMEOUT = 20      # Sekunden - ein falscher Host darf den Test nicht minutenlang haengen lassen

# Bekannte S3-Anbieter: Endpunkt-Vorlage ({region}); leer = AWS.
S3_PRESETS = {
    "aws": {"label": "Amazon S3", "endpoint": "", "region": "eu-central-1", "path_style": False},
    "hetzner": {"label": "Hetzner Object Storage", "endpoint": "https://{region}.your-objectstorage.com",
                "region": "fsn1", "path_style": False},
    "wasabi": {"label": "Wasabi", "endpoint": "https://s3.{region}.wasabisys.com", "region": "eu-central-1",
               "path_style": False},
    "backblaze": {"label": "Backblaze B2", "endpoint": "https://s3.{region}.backblazeb2.com", "region": "eu-central-003",
                  "path_style": False},
    "ionos": {"label": "IONOS S3", "endpoint": "https://s3.{region}.ionoscloud.com", "region": "eu-central-1",
              "path_style": False},
    "cloudflare": {"label": "Cloudflare R2", "endpoint": "https://<konto-id>.r2.cloudflarestorage.com",
                   "region": "auto", "path_style": True},
    "hidrive": {"label": "STRATO HiDrive S3 (Objektspeicher, nicht das normale HiDrive)", "endpoint": "https://s3.hidrive.strato.com", "region": "eu-central-1",
                "path_style": True},
    "minio": {"label": "MinIO / eigener S3", "endpoint": "https://minio.example.local:9000", "region": "us-east-1",
              "path_style": True},
}


class BackupError(Exception):
    pass


class WrongPassword(BackupError):
    """Schon der erste Block laesst sich nicht oeffnen."""


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


# =============================================================================
# Verschluesselung (Strom)
# =============================================================================
def _derive(passphrase: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=32)


class Encryptor:
    """Schreibt das RIMPBAK1-Format in eine Datei, Block fuer Block. ``iterations``: Weniger genuegen nur, wenn
    ``passphrase`` kein ausgedachtes Kennwort ist, sondern ein zufaelliger Schluessel."""

    def __init__(self, out: BinaryIO, passphrase: str, meta: dict, iterations: int = KDF_ITER) -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        salt = secrets.token_bytes(16)
        self.base_nonce = secrets.token_bytes(8)
        header = {"v": 1, "alg": "AES-256-GCM", "kdf": "PBKDF2-HMAC-SHA256", "iter": iterations,
                  "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(self.base_nonce).decode(),
                  "chunk": CHUNK, **meta}
        self.header = json.dumps(header, sort_keys=True).encode("utf-8")
        self.hh = hashlib.sha256(self.header).digest()[:16]
        self.aes = AESGCM(_derive(passphrase, salt, iterations))
        self.out = out
        self.buf = b""
        self.n = 0
        self.plain = 0
        out.write(MAGIC + struct.pack(">I", len(self.header)) + self.header)

    def _emit(self, data: bytes, final: bool) -> None:
        nonce = self.base_nonce + struct.pack(">I", self.n)
        aad = self.hh + struct.pack(">I", self.n) + (b"\x01" if final else b"\x00")
        ct = self.aes.encrypt(nonce, data, aad)
        self.out.write(struct.pack(">I", len(ct)) + ct)
        self.n += 1

    def write(self, data: bytes) -> None:
        self.plain += len(data)
        self.buf += data
        while len(self.buf) > CHUNK:
            block, self.buf = self.buf[:CHUNK], self.buf[CHUNK:]
            self._emit(block, False)

    def close(self) -> None:
        self._emit(self.buf, True)
        self.buf = b""


def _header(src: BinaryIO) -> bytes:
    if src.read(8) != MAGIC:
        raise BackupError("Keine RIMPERIO-Sicherungsdatei (RIMPBAK1).")
    length = src.read(4)
    hlen = struct.unpack(">I", length)[0] if len(length) == 4 else 0
    raw = src.read(hlen) if 0 < hlen <= MAX_HEADER else b""
    if not raw or len(raw) < hlen:
        raise BackupError("Kopf der Sicherungsdatei beschädigt.")
    return raw


def _parse_header(raw: bytes) -> dict:
    """Der Kopf ist bis zum ersten entschluesselten Block unbestaetigt - also nichts glauben."""
    try:
        header = json.loads(raw)
        iterations = int(header["iter"])
        base64.b64decode(header["salt"]), base64.b64decode(header["nonce"])
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupError("Kopf der Sicherungsdatei beschädigt.") from exc
    if not 1 <= iterations <= MAX_KDF_ITER:
        raise BackupError("Kopf der Sicherungsdatei beschädigt (Rundenzahl).")
    return header


def read_header(src: BinaryIO) -> dict:
    """Kopf einer .rimpbak - geht ohne Passwort."""
    return _parse_header(_header(src))


def decrypt_stream(src: BinaryIO, dst: BinaryIO, passphrase: str) -> dict:
    """Entschluesselt RIMPBAK1. Wirft BackupError bei falschem Passwort/Beschaedigung."""
    raw = _header(src)
    for plain in _blocks(src, raw, passphrase):
        dst.write(plain)
    return json.loads(raw)


def decrypt_blocks(src: BinaryIO, passphrase: str) -> Iterator[bytes]:
    """Wie ``decrypt_stream``, aber Stueck fuer Stueck - zum Ausliefern ohne Zwischendatei."""
    yield from _blocks(src, _header(src), passphrase)


def _blocks(src: BinaryIO, raw: bytes, passphrase: str) -> Iterator[bytes]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    header = _parse_header(raw)
    aes = AESGCM(_derive(passphrase, base64.b64decode(header["salt"]), int(header["iter"])))
    base_nonce = base64.b64decode(header["nonce"])
    hh = hashlib.sha256(raw).digest()[:16]
    n = 0
    while True:
        lb = src.read(4)
        if len(lb) < 4:
            raise BackupError("Datei abgeschnitten – letzter Block fehlt.")
        (clen,) = struct.unpack(">I", lb)
        if clen > MAX_BLOCK:
            raise BackupError(f"Block {n} beschädigt.")
        ct = src.read(clen)
        nonce = base_nonce + struct.pack(">I", n)
        for final in (b"\x00", b"\x01"):
            try:
                plain = aes.decrypt(nonce, ct, hh + struct.pack(">I", n) + final)
                break
            except InvalidTag:
                plain = None
        if plain is None:
            if n == 0:
                raise WrongPassword("Falsches Passwort oder beschädigte Datei.")
            raise BackupError(f"Block {n} beschädigt.")
        yield plain
        n += 1
        if final == b"\x01":
            if src.read(1):
                raise BackupError("Daten hinter dem letzten Block – Datei manipuliert?")
            return


# =============================================================================
# Orte
# =============================================================================
def _safe_part(text: str) -> str:
    out = "".join(c if (c.isascii() and c.isalnum()) or c in "-_." else "-" for c in (text or ""))
    return out.strip("-.")[:80] or "auftrag"


class _Counted:
    """Datei, die beim Lesen mitzaehlt - fuer den Fortschritt einer Uebertragung."""

    def __init__(self, fh: BinaryIO, tell: Callable[[int], None]) -> None:
        self._fh, self._tell, self._done = fh, tell, 0
        tell(0)                                  # ein neuer Versuch faengt von vorn an

    def read(self, size: int = -1) -> bytes:
        block = self._fh.read(size)
        self._done += len(block)
        self._tell(self._done)
        return block


class Store:
    """Ablage an einem Ort. Blockierend - mit asyncio.to_thread benutzen."""

    def __init__(self, target: BackupTarget, cred: Optional[dict]) -> None:
        self.t = target
        self.user = (cred or {}).get("username") or ""
        self.password = (cred or {}).get("password") or ""
        opts = target.options or {}
        part_mb = int(opts["part_mb"]) if str(opts.get("part_mb") or "").isdigit() else 0
        self.part_bytes = 0          # > 0: in Teilen uebertragen (fortsetzbar, parallel)
        self.ipv4 = bool(opts.get("ipv4"))
        # Cloud-Orte (SharePoint, OneDrive, Google Drive, Dropbox): eigene Klasse, am Stueck
        # (die Anbieter haben eigene fortsetzbare Uploads in Stuecken).
        self.cloud = backupcloud.make(target, cred) if target.kind in backupcloud.CLOUD_KINDS else None
        if self.cloud is not None:
            self.proto, self.host, self.port = target.kind, "", None
        elif target.kind == "hidrive":
            # Weg zu HiDrive: WebDAV (jeder Tarif) oder SFTP (Protokoll-Paket).
            self.proto = "sftp" if opts.get("protocol") == "sftp" else "webdav"
            self.host = HIDRIVE_HOSTS[self.proto]
            self.port = 22 if self.proto == "sftp" else 443
            self.part_bytes = (part_mb or DEFAULT_PART_MB) * 2**20
            if self.proto == "webdav":
                self.part_bytes = min(self.part_bytes, HIDRIVE_PART_BYTES)
            # IPv6 zu HiDrive laeuft in vielen Netzen in Zeitueberschreitungen.
            self.ipv4 = opts.get("ipv4", True) is not False
        else:
            self.proto = target.kind
            self.host = (target.host or "").strip()
            self.port = target.port or DEFAULT_PORTS.get(target.kind)
            if target.kind in ("webdav", "sftp"):
                self.part_bytes = (part_mb or (DEFAULT_PART_MB if opts.get("window") else 0)) * 2**20
        default_streams = 4 if target.kind == "hidrive" else 2
        self.streams = max(1, min(8, int(opts.get("streams") or default_streams))) if self.part_bytes else 1
        self.on_sent: Optional[Callable[[int], None]] = None    # bekommt laufend, wie viele Bytes schon weg sind
        self._sent: Dict[int, int] = {}                         # Teil -> Bytes (0 = Datei am Stueck)

    def _tell(self, done: int, part: int = 0) -> None:
        self._sent[part] = done
        if self.on_sent is not None:
            self.on_sent(sum(list(self._sent.values())))

    def _counted(self, fh: BinaryIO, part: int = 0) -> "_Counted":
        return _Counted(fh, lambda done: self._tell(done, part))

    # --- Pfade -----------------------------------------------------------
    def _local_dir(self, sub: str) -> Path:
        d = self._local_base() / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _base_path(self) -> str:
        """Grundordner am Ort. HiDrive: relativ zum Heimatverzeichnis /users/<benutzer>,
        ein Pfad mit fuehrendem / gilt ab der Wurzel (etwa /public/…)."""
        raw = (self.t.path or "").strip()
        if self.t.kind == "hidrive" and not raw.startswith("/"):
            home = f"/users/{self.user}" if self.user else "~"
            return posixpath.join(home, raw.strip("/")) if raw.strip("/") else home
        return "/" + raw.strip("/") if raw.strip("/") else ""

    def _remote(self, sub: str) -> str:
        base = self._base_path()
        return posixpath.join(base, sub) if base else sub

    def _local_base(self) -> Path:
        if self.t.path and self.t.path.startswith("/"):
            return Path(self.t.path)
        return LOCAL_ROOT / _safe_part(self.t.name)

    def describe(self, sub: str, name: str) -> str:
        k = self.t.kind
        if self.cloud is not None:
            return self.cloud.describe(sub, name)
        if k == "local":
            return str(self._local_base() / sub / name).rstrip("/")
        if k == "s3":
            key = self._s3_key(sub, name)
            host = (self.t.host or "").split("://")[-1].rstrip("/") or "aws"
            return f"s3://{self.t.share}/{key}".rstrip("/") + f" ({host})"
        if k == "hidrive":
            way = "SFTP" if self.proto == "sftp" else "WebDAV"
            return f"HiDrive ({way}): " + posixpath.join(self._remote(sub), name).rstrip("/")
        if k == "webdav":
            return (self._dav_base() + "/" + posixpath.join(self._remote(sub), name).lstrip("/")).rstrip("/")
        if k == "smb":
            bs = "\\"
            share = (self.t.share or "").strip("/" + bs)
            rest = bs.join(p for p in ((self.t.path or "").strip("/" + bs).replace("/", bs), sub, name) if p)
            return bs * 2 + self.t.host + bs + share + (bs + rest if rest else "")
        return f"{k}://{self.t.host}{':' + str(self.port) if self.port else ''}/{self._remote(sub).lstrip('/')}/{name}"

    # --- SMB -------------------------------------------------------------
    def _smb_kw(self) -> dict:
        return {"username": self.user or None, "password": self.password or None, "port": int(self.port or 445),
                "connection_timeout": CONNECT_TIMEOUT}

    # --- S3 --------------------------------------------------------------
    def _s3(self):
        """boto3-Client. host = Endpunkt (leer = AWS), share = Bucket,
        path = Praefix, Benutzer/Passwort = Access Key / Secret Key."""
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:  # pragma: no cover - im Image enthalten
            raise BackupError("Für S3 fehlt das Paket boto3 im Backend.") from exc
        opts = self.t.options or {}
        endpoint = (self.t.host or "").strip() or None
        if endpoint and "://" not in endpoint:
            endpoint = "https://" + endpoint
        if endpoint and self.t.port:
            from urllib.parse import urlsplit
            parts = urlsplit(endpoint)
            if not parts.port:
                endpoint = f"{parts.scheme}://{parts.hostname}:{self.t.port}{parts.path}"
        cfg = Config(connect_timeout=CONNECT_TIMEOUT, read_timeout=120, retries={"max_attempts": 3, "mode": "standard"},
                     s3={"addressing_style": "path" if opts.get("path_style") else "auto"},
                     signature_version="s3v4")
        return boto3.client("s3", endpoint_url=endpoint, region_name=(opts.get("region") or None),
                            aws_access_key_id=self.user or None, aws_secret_access_key=self.password or None,
                            verify=not opts.get("insecure"), config=cfg)

    def _s3_key(self, sub: str, name: str) -> str:
        return "/".join(p.strip("/") for p in ((self.t.path or ""), sub, name) if p and p.strip("/"))

    @staticmethod
    def _s3_error(exc: Exception) -> BackupError:
        code = ""
        resp = getattr(exc, "response", None) or {}
        if isinstance(resp, dict):
            code = (resp.get("Error") or {}).get("Code", "")
        hints = {"NoSuchBucket": "Bucket gibt es nicht – Name und Region prüfen.",
                 "InvalidAccessKeyId": "Access Key unbekannt.",
                 "SignatureDoesNotMatch": "Secret Key falsch (oder falsche Region).",
                 "AccessDenied": "Zugriff verweigert – der Schlüssel braucht Lesen, Schreiben und Löschen im Bucket.",
                 "AuthorizationHeaderMalformed": "Region passt nicht zum Bucket.",
                 "PermanentRedirect": "Bucket liegt in einer anderen Region bzw. braucht einen anderen Endpunkt."}
        if not code:   # upload_file verpackt den ClientError - Code steht dann nur im Text
            code = next((c for c in hints if c in str(exc)), "")
        if isinstance(exc, BackupError):
            return exc
        return BackupError(f"S3: {hints[code] + ' – ' if code in hints else ''}{exc}")

    def _smb_dir(self, sub: str) -> str:
        import smbclient
        kw = self._smb_kw()
        share = (self.t.share or "").strip("/\\")
        if not share:
            raise BackupError("Für SMB fehlt die Freigabe.")
        cur = rf"\\{self.t.host}\{share}"
        parts = [p for p in ((self.t.path or "").replace("/", "\\").split("\\") + sub.split("/")) if p]
        for p in parts:
            cur = f"{cur}\\{p}"
            try:
                smbclient.stat(cur, **kw)
            except Exception:
                smbclient.mkdir(cur, **kw)
        return cur

    # --- WebDAV (auch STRATO HiDrive) -------------------------------------
    @property
    def _dav_label(self) -> str:
        return "HiDrive" if self.t.kind == "hidrive" else "WebDAV"

    def _dav_base(self) -> str:
        if self.t.kind == "hidrive":
            return "https://" + self.host
        url = self.host
        if url and "://" not in url:
            url = "https://" + url
        if url and self.t.port:
            from urllib.parse import urlsplit
            parts = urlsplit(url)
            if not parts.port:
                url = f"{parts.scheme}://{parts.hostname}:{self.t.port}{parts.path}"
        return url.rstrip("/")

    def _dav_url(self, path: str) -> str:
        from urllib.parse import quote
        return self._dav_base() + quote("/" + path.lstrip("/"))

    def _dav(self):
        import httpx
        transport = httpx.HTTPTransport(verify=not (self.t.options or {}).get("insecure"), retries=2,
                                        local_address="0.0.0.0" if self.ipv4 else None)
        return httpx.Client(transport=transport, auth=(self.user, self.password) if self.user else None,
                            timeout=httpx.Timeout(300, connect=CONNECT_TIMEOUT), follow_redirects=True)

    def _dav_call(self, client, method: str, path: str, **kw):
        import httpx
        try:
            return client.request(method, self._dav_url(path), **kw)
        except httpx.HTTPError as exc:
            raise BackupError(f"{self._dav_label}: keine Verbindung zu {self._dav_base()} ({exc}).") from exc

    def _dav_check(self, r, what: str) -> None:
        if r.status_code < 300:
            return
        self._dav_raise(r.status_code, what)

    def _dav_raise(self, code: int, what: str, extra: str = ""):
        hints = {401: "Anmeldung abgelehnt – Benutzer oder Passwort falsch.",
                 403: "Zugriff verweigert – darf der Benutzer in diesen Ordner schreiben?",
                 404: "Pfad nicht gefunden.",
                 409: "Übergeordneter Ordner fehlt.",
                 413: "Datei zu groß für den Server – „Teilen ab“ kleiner einstellen.",
                 423: "Datei ist gesperrt.",
                 507: "Kein Platz mehr am Ort."}
        raise BackupError(f"{self._dav_label}: {what} fehlgeschlagen (HTTP {code})"
                          + (extra or (f" – {hints[code]}" if code in hints else ".")))

    _PROPFIND_BODY = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop>'
                      '<d:resourcetype/></d:prop></d:propfind>')

    def _dav_propfind(self, client, path: str, depth: str = "0"):
        return self._dav_call(client, "PROPFIND", path, content=self._PROPFIND_BODY,
                              headers={"Depth": depth, "Content-Type": "application/xml"})

    def _dav_list(self, client, path: str) -> Optional[list]:
        """Namen direkt unter path (PROPFIND Depth 1) - None, wenn nicht lesbar."""
        import re
        from urllib.parse import unquote, urlsplit
        try:
            r = self._dav_propfind(client, path, "1")
        except BackupError:
            return None
        if r.status_code != 207:
            return None
        base = "/" + path.strip("/")
        names = []
        for href in re.findall(r"<(?:[\w-]+:)?href>\s*([^<]+?)\s*</(?:[\w-]+:)?href>", r.text):
            p = unquote(urlsplit(href).path).rstrip("/")
            if p and p != base.rstrip("/") and posixpath.dirname(p) == (base.rstrip("/") or "/"):
                names.append(posixpath.basename(p))
        return sorted(set(names))

    def _dav_dir_status(self, client, path: str) -> int:
        """Status eines Ordners (PROPFIND Depth 0). Manche Server wollen Ordner mit "/" am Ende."""
        code = self._dav_propfind(client, path).status_code
        if code in (403, 404) and path not in ("", "/"):
            alt = self._dav_propfind(client, path.rstrip("/") + "/").status_code
            if alt < 300:
                return alt
        return code

    def _dav_diagnose(self, client, path: str) -> str:
        """Hinweis, warum path nicht anzulegen ist (HiDrive: eigener Bereich erreichbar? Name richtig?)."""
        if self.t.kind != "hidrive" or not self.user:
            return ""
        home = f"/users/{self.user}"
        if not path.startswith(home + "/") and path != home:
            return ""
        code = self._dav_dir_status(client, home)
        if code < 300:
            return (f" Der eigene Bereich {home} ist erreichbar, aber darin darf „{self.user}“ nichts anlegen –"
                    " Schreibrechte des Benutzers in HiDrive prüfen.")
        users = self._dav_list(client, "/users")
        if users and self.user not in users:
            return (f" Einen Bereich {home} gibt es für diese Anmeldung nicht; sichtbar unter /users: "
                    f"{', '.join(users[:10])}. Benutzername prüfen.")
        return (f" Der eigene Bereich {home} ist für diese Anmeldung nicht erreichbar (HTTP {code}). Entweder ist"
                f" WebDAV für „{self.user}“ nicht freigegeben ({hidrive_rights_path(self.user)}) oder der"
                " Benutzername ist ein anderer (steht dort unter „Nutzerdaten → Benutzername“).")

    def _dav_mkdirs(self, client, path: str) -> None:
        path = "/" + path.strip("/")
        if path == "/":
            return
        parts = path.strip("/").split("/")
        # Tiefsten vorhandenen Ordner von unten suchen: HiDrive zeigt /users anderen Benutzern nicht und
        # meldet fehlende Ordner teils mit 403 statt 404.
        have = 0
        for i in range(len(parts), 0, -1):
            code = self._dav_dir_status(client, "/" + "/".join(parts[:i]))
            if code < 300:
                have = i
                break
            if code not in (403, 404, 409):
                self._dav_raise(code, "Ordner prüfen")
        for i in range(have + 1, len(parts) + 1):
            cur = "/" + "/".join(parts[:i])
            m = self._dav_call(client, "MKCOL", cur)
            if m.status_code < 300 or m.status_code == 405:       # 405 = gibt es schon
                continue
            if m.status_code == 401:
                self._dav_raise(401, "Anmelden")
            hint = self._dav_diagnose(client, path)
            self._dav_raise(m.status_code, f"Ordner {cur} anlegen", (" –" + hint) if hint else "")

    def _dav_upload(self, client, path: str, fh: BinaryIO, length: int) -> None:
        def body():
            left = length
            while left > 0:
                block = fh.read(min(CHUNK, left))
                if not block:
                    raise BackupError("Datei kürzer als erwartet.")
                left -= len(block)
                yield block
        r = self._dav_call(client, "PUT", path, content=body(),
                           headers={"Content-Length": str(length), "Content-Type": "application/octet-stream"})
        self._dav_check(r, "Hochladen")

    @staticmethod
    def _part(name: str, n: int) -> str:
        return f"{name}.part{n:03d}"

    def _dav_put(self, local: Path, sub: str, name: str) -> str:
        d = self._remote(sub)
        size = local.stat().st_size
        with self._dav() as c, open(local, "rb") as raw:
            fh = self._counted(raw)
            self._dav_mkdirs(c, d)
            if self.part_bytes and size > self.part_bytes:
                n, off = 0, 0
                while off < size:
                    n += 1
                    length = min(self.part_bytes, size - off)
                    self._dav_upload(c, posixpath.join(d, self._part(name, n)), fh, length)
                    off += length
                # Reste eines frueheren, laengeren Laufs gleichen Namens entfernen
                while self._dav_call(c, "DELETE", posixpath.join(d, self._part(name, n + 1))).status_code < 300:
                    n += 1
            else:
                self._dav_upload(c, posixpath.join(d, name), fh, size)
        return self.describe(sub, name)

    def _dav_fetch(self, client, path: str, out: BinaryIO) -> bool:
        import httpx
        try:
            with client.stream("GET", self._dav_url(path)) as r:
                if r.status_code == 404:
                    return False
                self._dav_check(r, "Herunterladen")
                for block in r.iter_bytes(CHUNK):
                    out.write(block)
        except httpx.HTTPError as exc:
            raise BackupError(f"{self._dav_label}: Herunterladen abgebrochen ({exc}).") from exc
        return True

    def _dav_get(self, sub: str, name: str, local: Path) -> None:
        d = self._remote(sub)
        with self._dav() as c, open(local, "wb") as out:
            if self._dav_fetch(c, posixpath.join(d, name), out):
                return
            n = 1
            while self._dav_fetch(c, posixpath.join(d, self._part(name, n)), out):
                n += 1
            if n == 1:
                raise BackupError(f"{self._dav_label}: {name} liegt nicht (mehr) am Ort.")

    def _dav_delete(self, sub: str, name: str) -> None:
        d = self._remote(sub)
        with self._dav() as c:
            r = self._dav_call(c, "DELETE", posixpath.join(d, name))
            if r.status_code != 404:
                self._dav_check(r, "Löschen")
                return
            n = 1
            while True:
                r = self._dav_call(c, "DELETE", posixpath.join(d, self._part(name, n)))
                if r.status_code == 404:
                    return
                self._dav_check(r, "Löschen")
                n += 1

    def _dav_free(self) -> Optional[int]:
        """Freier Platz laut RFC 4331 (quota-available-bytes), sofern der Server ihn nennt."""
        import re
        body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop>'
                '<d:quota-available-bytes/></d:prop></d:propfind>')
        try:
            with self._dav() as c:
                r = self._dav_call(c, "PROPFIND", self._remote("") or "/", content=body,
                                   headers={"Depth": "0", "Content-Type": "application/xml"})
            m = re.search(r"quota-available-bytes[^>]*>\s*(\d+)\s*<", r.text) if r.status_code == 207 else None
            return int(m.group(1)) if m else None
        except Exception:                                           # nur Anzeige
            return None

    # --- SFTP / FTP ------------------------------------------------------
    def _sftp_socket(self):
        import socket
        try:
            if self.ipv4:
                addr = socket.getaddrinfo(self.host, int(self.port or 22), socket.AF_INET, socket.SOCK_STREAM)[0][4]
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(CONNECT_TIMEOUT)
                try:
                    sock.connect(addr)
                except OSError:
                    sock.close()
                    raise
                return sock
            return socket.create_connection((self.host, int(self.port or 22)), timeout=CONNECT_TIMEOUT)
        except OSError as exc:
            raise BackupError(f"SFTP: keine Verbindung zu {self.host}:{self.port or 22} ({exc}).") from exc

    def _sftp_open(self, big_window: bool):
        import paramiko
        sock = self._sftp_socket()
        # Grosses Fenster: bei hoher Latenz (Cloud-Speicher) bremst sonst das Warten auf Bestaetigungen.
        tr = (paramiko.Transport(sock, default_window_size=32 * 2**20) if big_window
              else paramiko.Transport(sock))
        tr.banner_timeout = tr.auth_timeout = CONNECT_TIMEOUT
        try:
            tr.connect(username=self.user, password=self.password)
        except paramiko.AuthenticationException as exc:
            tr.close()
            hint = (" Bei HiDrive: Benutzername so wie unter „Verwaltung → Nutzer → Nutzerdaten → Benutzername“,"
                    " nicht die E-Mail-Adresse." if self.t.kind == "hidrive" else "")
            raise BackupError("SFTP: Anmeldung abgelehnt – Benutzer oder Passwort falsch." + hint) from exc
        except Exception:
            tr.close()
            raise
        sock.settimeout(300)
        try:
            return tr, paramiko.SFTPClient.from_transport(tr)
        except Exception:
            tr.close()
            raise

    def _sftp(self):
        """SFTP-Verbindung. Schliesst der Server den SFTP-Kanal gleich nach der Anmeldung
        ("EOF during negotiation"), einmal mit den Standardwerten von paramiko nachfassen."""
        import paramiko
        try:
            return self._sftp_open(big_window=True)
        except (paramiko.SSHException, EOFError) as exc:
            if isinstance(exc, paramiko.AuthenticationException):
                raise
            first = exc
        try:
            return self._sftp_open(big_window=False)
        except (paramiko.SSHException, EOFError) as exc:
            if isinstance(exc, paramiko.AuthenticationException):
                raise
            if "negotiation" in str(exc) or "negotiation" in str(first) or isinstance(exc, EOFError):
                hint = (f" Bei HiDrive: SFTP ist für „{self.user}“ nicht freigegeben ({hidrive_rights_path(self.user)})"
                        " oder der Benutzername stimmt nicht."
                        if self.t.kind == "hidrive" else " SFTP ist für diesen Benutzer wohl nicht erlaubt.")
                raise BackupError("SFTP: Anmeldung klappt, aber der Server beendet SFTP sofort." + hint) from exc
            raise BackupError(f"SFTP: Verbindung fehlgeschlagen ({exc}).") from exc

    def _ftp(self):
        import ftplib
        import ssl
        if self.t.kind == "ftps":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            ftp = ftplib.FTP_TLS(context=ctx)
        else:
            ftp = ftplib.FTP()
        ftp.connect(self.t.host, int(self.port or 21), timeout=CONNECT_TIMEOUT)
        ftp.login(self.user or "anonymous", self.password)
        if self.t.kind == "ftps":
            ftp.prot_p()
        return ftp

    def _mkdirs(self, mk, stat, path: str) -> None:
        cur = "/" if path.startswith("/") else ""
        for part in path.strip("/").split("/"):
            if not part:
                continue
            cur = posixpath.join(cur, part)
            try:
                stat(cur)
            except Exception:
                try:
                    mk(cur)
                except Exception:
                    pass

    # --- Cloud -------------------------------------------------------------
    @staticmethod
    def _cloud_call(fn, *args):
        try:
            return fn(*args)
        except backupcloud.CloudError as exc:
            raise BackupError(str(exc)) from exc

    # --- Teile (fortsetzbar, parallel) -----------------------------------
    def remote_name(self, name: str, n: int, total: int) -> str:
        """Name am Ort: ein einziger Teil heisst wie die Datei, sonst <name>.part001 …"""
        return name if total <= 1 else self._part(name, n)

    def prepare(self, sub: str) -> None:
        """Zielordner anlegen (einmal vor den Teilen)."""
        d = self._remote(sub)
        if self.proto == "webdav":
            with self._dav() as c:
                self._dav_mkdirs(c, d)
        elif self.proto == "sftp":
            tr, s = self._sftp()
            try:
                self._mkdirs(s.mkdir, s.stat, d)
            finally:
                tr.close()
        else:
            raise BackupError(f"Teil-Übertragung gibt es für {self.t.kind} nicht.")

    def put_part(self, local: Path, sub: str, name: str, n: int, total: int, part_bytes: int) -> int:
        """Teil n (ab 1) hochladen. Gibt die Bytezahl zurueck."""
        size = local.stat().st_size
        off = (n - 1) * part_bytes
        length = max(0, min(part_bytes, size - off))
        path = posixpath.join(self._remote(sub), self.remote_name(name, n, total))
        with open(local, "rb") as raw:
            raw.seek(off)
            fh = self._counted(raw, n)
            if self.proto == "webdav":
                with self._dav() as c:
                    self._dav_upload(c, path, fh, length)
                return length
            tr, s = self._sftp()
            try:
                with s.open(path, "wb") as f:
                    f.set_pipelined(True)
                    left = length
                    while left > 0:
                        block = fh.read(min(CHUNK, left))
                        if not block:
                            raise BackupError("Datei kürzer als erwartet.")
                        f.write(block)
                        left -= len(block)
                if s.stat(path).st_size != length:
                    raise BackupError(f"Teil {n} kam unvollständig an.")
            finally:
                tr.close()
        return length

    def put_part_retry(self, local: Path, sub: str, name: str, n: int, total: int, part_bytes: int) -> int:
        """put_part mit Wiederholung - kurze Aussetzer der Leitung kosten so keinen ganzen Lauf."""
        import time
        for wait in (*PART_RETRIES, None):
            try:
                return self.put_part(local, sub, name, n, total, part_bytes)
            except Exception:
                if wait is None:
                    raise
                time.sleep(wait)
        return 0                                                    # nicht erreichbar

    # --- Schnittstelle ---------------------------------------------------
    def put(self, local: Path, sub: str, name: str) -> str:
        k = self.t.kind
        if self.cloud is not None:
            self.cloud.tell = self._tell
            return self._cloud_call(self.cloud.put, local, sub, name)
        if k == "s3":
            from boto3.s3.transfer import TransferConfig
            key = self._s3_key(sub, name)
            extra, sent, lock = {}, [0], threading.Lock()

            def more(count: int) -> None:                   # kommt aus mehreren Threads
                with lock:
                    sent[0] += count
                    self._tell(sent[0])
            if (self.t.options or {}).get("storage_class"):
                extra["StorageClass"] = self.t.options["storage_class"]
            try:
                self._s3().upload_file(str(local), self.t.share, key, ExtraArgs=extra or None, Callback=more,
                                       Config=TransferConfig(multipart_threshold=64 * 2**20, multipart_chunksize=64 * 2**20))
            except Exception as exc:
                raise self._s3_error(exc) from exc
            return self.describe(sub, name)
        if self.proto == "webdav":
            return self._dav_put(local, sub, name)
        if k == "local":
            dest = self._local_dir(sub) / name
            with open(local, "rb") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(self._counted(src), dst, CHUNK)
            return str(dest)
        if k == "smb":
            import smbclient
            d = self._smb_dir(sub)
            with open(local, "rb") as src, smbclient.open_file(f"{d}\\{name}", mode="wb", **self._smb_kw()) as dst:
                shutil.copyfileobj(self._counted(src), dst, CHUNK)
            return f"{d}\\{name}"
        if self.proto == "sftp":
            tr, s = self._sftp()
            try:
                d = self._remote(sub)
                self._mkdirs(s.mkdir, s.stat, d)
                s.put(str(local), posixpath.join(d, name), callback=lambda done, _total: self._tell(done))
                return self.describe(sub, name)
            finally:
                tr.close()
        if k in ("ftp", "ftps"):
            ftp = self._ftp()
            try:
                d = self._remote(sub)
                self._mkdirs(ftp.mkd, ftp.cwd, d)
                ftp.cwd(d or "/")
                with open(local, "rb") as fh:
                    ftp.storbinary(f"STOR {name}", self._counted(fh))
                return self.describe(sub, name)
            finally:
                try:
                    ftp.quit()
                except Exception:
                    ftp.close()
        raise BackupError(f"Unbekannte Art von Ort: {k}")

    def get(self, sub: str, name: str, local: Path) -> None:
        k = self.t.kind
        if self.cloud is not None:
            self._cloud_call(self.cloud.get, sub, name, local)
            return
        if k == "s3":
            try:
                self._s3().download_file(self.t.share, self._s3_key(sub, name), str(local))
            except Exception as exc:
                raise self._s3_error(exc) from exc
            return
        if self.proto == "webdav":
            self._dav_get(sub, name, local)
            return
        if k == "local":
            shutil.copyfile(self._local_dir(sub) / name, local)
        elif k == "smb":
            import smbclient
            d = self._smb_dir(sub)
            with smbclient.open_file(f"{d}\\{name}", mode="rb", **self._smb_kw()) as src, open(local, "wb") as dst:
                shutil.copyfileobj(src, dst, CHUNK)
        elif self.proto == "sftp":
            tr, s = self._sftp()
            try:
                d = self._remote(sub)
                try:
                    s.get(posixpath.join(d, name), str(local))
                    return
                except FileNotFoundError:
                    pass
                n = 1
                with open(local, "wb") as out:                     # in Teilen abgelegt
                    while True:
                        try:
                            s.getfo(posixpath.join(d, self._part(name, n)), out)
                        except FileNotFoundError:
                            break
                        n += 1
                if n == 1:
                    raise BackupError(f"SFTP: {name} liegt nicht (mehr) am Ort.")
            finally:
                tr.close()
        elif k in ("ftp", "ftps"):
            ftp = self._ftp()
            try:
                ftp.cwd(self._remote(sub) or "/")
                with open(local, "wb") as fh:
                    ftp.retrbinary(f"RETR {name}", fh.write)
            finally:
                ftp.close()

    def delete(self, sub: str, name: str) -> None:
        k = self.t.kind
        if self.cloud is not None:
            self._cloud_call(self.cloud.delete, sub, name)
            return
        if k == "s3":
            try:
                self._s3().delete_object(Bucket=self.t.share, Key=self._s3_key(sub, name))
            except Exception as exc:
                raise self._s3_error(exc) from exc
            return
        if self.proto == "webdav":
            self._dav_delete(sub, name)
            return
        if k == "local":
            (self._local_dir(sub) / name).unlink(missing_ok=True)
        elif k == "smb":
            import smbclient
            smbclient.remove(f"{self._smb_dir(sub)}\\{name}", **self._smb_kw())
        elif self.proto == "sftp":
            tr, s = self._sftp()
            try:
                d = self._remote(sub)
                try:
                    s.remove(posixpath.join(d, name))
                    return
                except FileNotFoundError:
                    pass
                n = 1
                while True:                                         # in Teilen abgelegt
                    try:
                        s.remove(posixpath.join(d, self._part(name, n)))
                    except FileNotFoundError:
                        break
                    n += 1
            finally:
                tr.close()
        elif k in ("ftp", "ftps"):
            ftp = self._ftp()
            try:
                ftp.cwd(self._remote(sub) or "/")
                ftp.delete(name)
            finally:
                ftp.close()

    def test(self) -> dict:
        """Testdatei schreiben, lesen, loeschen; freien Platz ermitteln (wo moeglich)."""
        name = f".rimperio-test-{secrets.token_hex(4)}"
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        tmp = WORK_DIR / name
        tmp.write_bytes(b"RIMPERIO Verbindungstest\n")
        back = WORK_DIR / (name + ".back")
        try:
            where = self.put(tmp, "", name)
            self.get("", name, back)
            ok = back.read_bytes() == tmp.read_bytes()
            self.delete("", name)
        finally:
            tmp.unlink(missing_ok=True)
            back.unlink(missing_ok=True)
        free = None
        if self.t.kind == "local":
            try:
                free = shutil.disk_usage(self._local_dir("")).free
            except OSError:
                pass
        if self.proto == "webdav":
            free = self._dav_free()
        if self.cloud is not None:
            free = self._cloud_call(self.cloud.free)
            where = self.describe("", "")
        elif self.t.kind == "s3":
            where = self.describe("", "")
        else:
            where = where.rsplit(name, 1)[0]
        return {"ok": ok, "where": where, "free_bytes": free}


# =============================================================================
# HiDrive-Assistent: Weg, Bereich und Ordner selbst herausfinden
# =============================================================================
HIDRIVE_PROTO_LABEL = {"webdav": "WebDAV", "sftp": "SFTP"}


def hidrive_setup(username: str, password: str, folder: str = "rimperio", prefer: str = "webdav",
                  ipv4: bool = True) -> dict:
    """Probiert WebDAV und SFTP mit Benutzer und Passwort, legt den Ordner an und testet
    Schreiben, Lesen, Loeschen. Ergebnis: der erste Weg, der geht, und alle Schritte."""
    from types import SimpleNamespace
    raw = (username or "").strip()
    user = raw.lower()
    folder = (folder or "").strip() or "rimperio"
    steps: List[dict] = []
    if raw != user:
        steps.append({"ok": True, "text": f"Benutzername klein geschrieben: „{user}“ (verlangt STRATO)."})
    order = [prefer if prefer in HIDRIVE_HOSTS else "webdav"]
    order += [p for p in ("webdav", "sftp") if p not in order]
    denied = 0
    for proto in order:
        label = HIDRIVE_PROTO_LABEL[proto]
        t = SimpleNamespace(id=0, name="HiDrive", kind="hidrive", host="", port=None, share="", path=folder,
                            options={"protocol": proto, "ipv4": ipv4}, enabled=True, secret_id=None, nas_id=None,
                            last_ok_at=None, last_error=None, free_bytes=None)
        try:
            res = Store(t, {"username": user, "password": password}).test()
        except Exception as exc:                                    # jeder Fehler = dieser Weg geht nicht
            msg = str(exc) or exc.__class__.__name__
            denied += "Anmeldung abgelehnt" in msg
            steps.append({"ok": False, "text": f"{label}: {msg}"})
            continue
        if not res.get("ok"):
            steps.append({"ok": False, "text": f"{label}: Testdatei kam verändert zurück."})
            continue
        steps.append({"ok": True, "text": f"{label}: Ordner angelegt, Schreiben, Lesen und Löschen ok – {res['where']}"})
        return {"ok": True, "protocol": proto, "username": user, "path": folder, "steps": steps,
                "where": res["where"], "free_bytes": res.get("free_bytes")}
    if denied == len(order):
        todo = ("HiDrive lehnt Benutzer oder Passwort ab. Den Benutzernamen genau so eintragen, wie er unter "
                "my.hidrive.com → Verwaltung → Nutzer → Stift → „Nutzerdaten → Benutzername“ steht (nicht die "
                "E-Mail-Adresse), und das Passwort prüfen.")
    else:
        todo = (f"Die Anmeldung als „{user}“ klappt, aber HiDrive lässt weder WebDAV noch SFTP in den eigenen "
                f"Bereich. Einmalig: {hidrive_rights_path(user)}, speichern. Danach hier noch "
                "einmal „Automatisch einrichten“.")
    return {"ok": False, "username": user, "path": folder, "steps": steps, "todo": todo}


async def store_for(db: AsyncSession, target: BackupTarget) -> Store:
    cred = None
    if target.secret_id:
        cred = await vault.get(db, target.secret_id)
    store = Store(target, cred)
    if store.cloud is not None and target.kind in backupcloud.REFRESH_KINDS:
        # Anmeldung gleich hier erneuern: Microsoft gibt dabei einen neuen Refresh-Token aus,
        # der gespeichert werden muss (der alte laeuft sonst irgendwann ab).
        await asyncio.to_thread(store._cloud_call, store.cloud.token)
        if store.cloud.rotated:
            try:
                await vault.put(db, secret_id=target.secret_id, kind="backup_target", name=f"Backup-Ort {target.name}",
                                username=None, password=json.dumps(store.cloud.rotated), uri=backupcloud.URIS[target.kind], notes=backupcloud.NOTES)
                await db.commit()
                store.cloud.rotated = None
            except vault.VaultError as exc:                         # der alte Token gilt weiter
                logger.warning("Neuen Refresh-Token fuer Ort %s nicht gespeichert: %s", target.id, exc)
    return store


def public_target(t: BackupTarget, secret: Optional[StoredSecret] = None) -> dict:
    return {"id": t.id, "name": t.name, "kind": t.kind, "kind_label": TARGET_KINDS.get(t.kind, t.kind),
            "host": t.host, "port": t.port, "share": t.share, "path": t.path, "nas_id": t.nas_id,
            "options": t.options or {}, "deprecated": t.kind == "local",
            "secret_id": t.secret_id, "username": secret.username if secret else "",
            "secret_backend": secret.backend if secret else None, "enabled": t.enabled,
            "last_ok_at": _iso(t.last_ok_at), "last_error": t.last_error, "free_bytes": t.free_bytes,
            "where": _where(t, secret), "transfer": _transfer_info(t)}


def _where(t: BackupTarget, secret: Optional[StoredSecret]) -> str:
    if t.kind == "smb" and not t.share:
        return ""
    cred = {"username": secret.username} if secret is not None and secret.username else None
    return Store(t, cred).describe("", "").rstrip("/\\")


def _transfer_info(t: BackupTarget) -> Optional[dict]:
    """Teil-Uebertragung des Orts fuer die Anzeige (None = am Stueck)."""
    st = Store(t, None)
    if not st.part_bytes:
        return None
    return {"part_bytes": st.part_bytes, "streams": st.streams, "window": transfer_window(t),
            "protocol": st.proto if t.kind == "hidrive" else None}


# =============================================================================
# Schluessel
# =============================================================================
def initial_key() -> str:
    """Backup-Schluessel aus der Installation (dort einmal angezeigt), sonst leer."""
    value = os.getenv("RIMPERIO_BACKUP_KEY_INITIAL", "").strip()
    return value if len(value) >= 20 else ""


async def default_key(db: AsyncSession, create: bool = True) -> Optional[int]:
    """Id des Backup-Schluessels des Servers; legt ihn bei Bedarf an.

    Neu angelegt gilt der Schluessel aus der Installation - den hat sich jemand
    notiert. Zufaellig ist er nur, wenn es keinen gibt.
    """
    row = (await db.execute(select(Setting).where(Setting.key == DEFAULT_KEY_SETTING))).scalar_one_or_none()
    sid = (row.value or {}).get("secret_id") if row and isinstance(row.value, dict) else None
    if sid and await db.get(StoredSecret, sid):
        return sid
    if not create:
        return None
    pw = initial_key() or secrets.token_urlsafe(32)
    secret = await vault.put(db, secret_id=None, kind="backup_key", name="Backup-Schlüssel", username="rimperio-backup",
                             password=pw, notes="Passwort für alle verschlüsselten RIMPERIO-Sicherungen (Format RIMPBAK1). "
                                                "Ohne dieses Passwort lassen sich die Sicherungen nicht zurückholen – "
                                                "nicht löschen! Entschlüsseln ohne RIMPERIO: docs/backup/rimperio-decrypt.py")
    if row:
        row.value = {"secret_id": secret.id}
    else:
        db.add(Setting(key=DEFAULT_KEY_SETTING, value={"secret_id": secret.id}, description="Backup-Schlüssel"))
    await db.commit()
    return secret.id


async def passphrase_for(db: AsyncSession, job: BackupJob) -> str:
    sid = job.key_secret_id or await default_key(db)
    data = await vault.get(db, sid)
    if not data.get("password"):
        raise BackupError("Der Backup-Schlüssel ist leer.")
    return data["password"]


# =============================================================================
# Zeitplan
# =============================================================================
def next_run(schedule: dict, after: datetime) -> Optional[datetime]:
    """Naechster Termin in UTC. None = nur von Hand."""
    from zoneinfo import ZoneInfo
    typ = (schedule or {}).get("type") or "daily"
    if typ == "manual":
        return None
    if typ == "hourly":
        hours = max(1, int(schedule.get("every_hours") or 6))
        return after + timedelta(hours=hours)
    try:
        tz = ZoneInfo(schedule.get("tz") or "Europe/Berlin")
    except Exception:                                               # defensiv
        tz = ZoneInfo("UTC")
    try:
        hh, mm = (int(x) for x in str(schedule.get("time") or "02:30").split(":")[:2])
    except ValueError:
        hh, mm = 2, 30
    # Wochentage gelten nur bei "weekly". Die Weboberflaeche speicherte sie bis
    # 0.21.3 auch bei "daily" mit ([6]) - "taeglich" lief dann nur sonntags.
    days = (schedule.get("days") or [6]) if typ == "weekly" else [0, 1, 2, 3, 4, 5, 6]
    local = after.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    for add in range(0, 8):
        cand = (local + timedelta(days=add)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand > local and cand.weekday() in days:
            return cand.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return None


def expected_hours(job: BackupJob) -> Optional[float]:
    if job.max_age_hours:
        return float(job.max_age_hours)
    typ = (job.schedule or {}).get("type") or "daily"
    if typ == "manual":
        return None
    if typ == "hourly":
        return max(1, int(job.schedule.get("every_hours") or 6)) * 2.5
    if typ == "weekly":
        return 8 * 24
    return 30.0


def job_target_ids(job: Any) -> List[int]:
    """Die Orte eines Auftrags in ihrer Reihenfolge (aeltere Auftraege: nur ``target_id``)."""
    ids = [int(i) for i in (getattr(job, "target_ids", None) or []) if i]
    if not ids and getattr(job, "target_id", None):
        ids = [int(job.target_id)]
    return list(dict.fromkeys(ids))


def set_targets(job: BackupJob, ids: List[int]) -> None:
    ids = list(dict.fromkeys(int(i) for i in ids if i))
    job.target_ids = ids
    job.target_id = ids[0] if ids else None


def run_target_id(run: Any) -> Optional[int]:
    """Ort eines Laufs (aeltere Laeufe: aus ``detail``)."""
    tid = getattr(run, "target_id", None) or (getattr(run, "detail", None) or {}).get("target_id")
    return int(tid) if tid else None


def public_job(job: BackupJob, targets: Any = None, last: Optional[BackupRun] = None,
               source_label: str = "", target_runs: Optional[Dict[int, BackupRun]] = None) -> dict:
    """``targets``: die Orte des Auftrags (Liste; ein einzelner Ort geht auch),
    ``target_runs``: je Ort der letzte Lauf."""
    now = datetime.utcnow()
    exp = expected_hours(job)
    overdue = bool(job.enabled and exp and (not job.last_ok_at or (now - job.last_ok_at).total_seconds() > exp * 3600)
                   and job.created_at and (now - job.created_at).total_seconds() > exp * 3600)
    if targets is not None and not isinstance(targets, (list, tuple)):
        targets = [targets]
    by_id = {t.id: t for t in (targets or []) if t is not None}
    runs = target_runs or {}
    tlist = []
    for tid in job_target_ids(job):
        t = by_id.get(tid)
        r = runs.get(tid)
        tlist.append({"id": tid, "name": t.name if t else f"Ort {tid} (entfernt)", "kind": t.kind if t else "",
                      "enabled": bool(t.enabled) if t else False,
                      "last_run": {"id": r.id, "status": r.status, "started_at": _iso(r.started_at),
                                   "size_bytes": r.size_bytes, "error": r.error,
                                   "detail": {k: v for k, v in (r.detail or {}).items()
                                              if k in ("parts_done", "parts_total", "confirm")}} if r else None})
    first = tlist[0] if tlist else None
    return {"id": job.id, "name": job.name, "kind": job.kind, "kind_label": KINDS.get(job.kind, job.kind),
            "source": job.source or {}, "source_label": source_label, "target_id": job.target_id,
            "target_ids": job_target_ids(job), "targets": tlist, "system_key": system_key(job),
            "target": {"id": first["id"], "name": first["name"], "kind": first["kind"]} if first else None,
            "encrypt": job.encrypt, "key_secret_id": job.key_secret_id, "schedule": job.schedule or {},
            "keep_last": job.keep_last, "keep_days": job.keep_days, "max_age_hours": job.max_age_hours,
            "retention": policy_for(job), "retention_summary": retention.describe(policy_for(job)),
            "retention_managed": not own_retention(job),
            "enabled": job.enabled, "note": job.note, "last_run_at": _iso(job.last_run_at),
            "last_ok_at": _iso(job.last_ok_at), "last_status": job.last_status, "next_run_at": _iso(job.next_run_at),
            "overdue": overdue, "last_run": public_run(last) if last else None,
            "created_by": job.created_by, "created_at": _iso(job.created_at)}


def public_run(r: BackupRun) -> dict:
    return {"id": r.id, "job_id": r.job_id, "target_id": run_target_id(r), "batch_id": r.batch_id or r.id,
            "status": r.status, "trigger": r.trigger,
            "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at), "file_name": r.file_name,
            "location": r.location, "size_bytes": r.size_bytes, "plain_bytes": r.plain_bytes, "sha256": r.sha256,
            "encrypted": r.encrypted, "detail": r.detail or {}, "log": r.log or [], "error": r.error,
            "created_by": r.created_by,
            "duration_s": round((r.finished_at - r.started_at).total_seconds()) if r.finished_at and r.started_at else None}


async def describe_source(db: AsyncSession, job: BackupJob) -> str:
    src = job.source or {}
    if job.kind == "rimperio":
        return "Bereiche: " + (", ".join(src.get("scopes") or []) or "Standard")
    if job.kind == "files":
        a = (await db.execute(select(Agent).where(Agent.agent_uid == src.get("agent_uid")))).scalars().first()
        return f"{a.hostname if a else src.get('agent_uid')}: " + ", ".join(src.get("paths") or [])
    if job.kind in ("nas_config", "nas_task"):
        n = await db.get(NasDevice, src.get("nas_id")) if src.get("nas_id") else None
        name = n.name if n else f"NAS {src.get('nas_id')}"
        return name + (f" · Aufgabe {src.get('task_name') or src.get('task_id')}" if job.kind == "nas_task" else "")
    if job.kind == "fritz_config":
        f = await db.get(FritzDevice, src.get("fritz_id")) if src.get("fritz_id") else None
        return f.name if f else f"FRITZ!Box {src.get('fritz_id')}"
    if job.kind == "mdm_device":
        d = await db.get(MdmDevice, src.get("device_id")) if src.get("device_id") else None
        return (d.name or d.model or d.serial or f"Gerät {d.id}") if d else f"Gerät {src.get('device_id')} (gelöscht)"
    if job.kind == "pve":
        h = await db.get(PveHost, src.get("host_id")) if src.get("host_id") else None
        return f"{h.name if h else 'Proxmox'} · {src.get('guest_type', 'qemu')} {src.get('vmid')} ({src.get('node')})" + \
            (f" → {src.get('storage')}" if src.get("storage") else "")
    return ""


# =============================================================================
# Laeufe
# =============================================================================
_active: Dict[int, asyncio.Task] = {}
_resuming: Dict[int, asyncio.Task] = {}          # Lauf-Id -> Fortsetzung einer Teil-Uebertragung
TERMINAL = ("done", "error", "deleted")


def running(job_id: int) -> bool:
    t = _active.get(job_id)
    return bool(t and not t.done())


def _log(run: BackupRun, text: str, level: str = "info") -> None:
    entries = list(run.log or [])
    entries.append({"at": _iso(datetime.utcnow()), "level": level, "text": str(text)[:2000]})
    run.log = entries[-LOG_LINES:]
    live.note("backup", run.id, run.log)


def _fail(runs: List[BackupRun], lead: BackupRun, text: str, states: Tuple[str, ...] = ("running",)) -> None:
    """Die Daten kamen nicht zustande: alle offenen Orte scheitern, jeder mit dem Protokoll bis dahin."""
    before = list(lead.log or [])
    for r in runs:
        if r.status not in states:
            continue
        r.status, r.error = "error", text
        if r is not lead and not r.log:
            r.log = list(before)
        _log(r, f"Fehler: {text}", "error")


def _file_name(job: BackupJob, ext: str, encrypted: bool) -> str:
    stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    return f"{_safe_part(job.name)}-{stamp}.{ext}" + (".rimpbak" if encrypted else "")


def _sub(job: BackupJob) -> str:
    return f"{job.id:04d}-{_safe_part(job.name)}"


async def _batch(db: AsyncSession, run: BackupRun) -> List[BackupRun]:
    """Alle Laeufe derselben Ausfuehrung (je Ort einer), der erste holt die Daten."""
    if not getattr(run, "batch_id", None):
        return [run]
    rows = (await db.execute(select(BackupRun).where(BackupRun.batch_id == run.batch_id).order_by(BackupRun.id)
                             .execution_options(populate_existing=True))).scalars().all()
    return list(rows) or [run]


def batch_status(runs: List[BackupRun]) -> str:
    """Gesamtstand einer Ausfuehrung: laeuft, solange ein Ort noch arbeitet; Fehler, wenn einer scheiterte."""
    st = [r.status for r in runs]
    if any(s in ("running", "waiting") for s in st):
        return "running"
    if "paused" in st:
        return "paused"
    if "error" in st:
        return "error"
    return "done" if "done" in st else (st[0] if st else "")


async def _busy_targets(db: AsyncSession, job: BackupJob) -> set:
    """Orte, an die ein frueherer Lauf noch uebertraegt (pausiert bzw. gerade fortgesetzt)."""
    rows = (await db.execute(select(BackupRun).where(BackupRun.job_id == job.id,
                                                     BackupRun.status.in_(("paused", "running"))))).scalars().all()
    return {run_target_id(r) for r in rows if r.status == "paused" or (r.detail or {}).get("staged")}


async def start(job_id: int, actor: str, trigger: str = "manual") -> int:
    """Startet einen Lauf im Hintergrund: je Ort ein Lauf, die Daten holt der erste.
    Gibt die Id des ersten Laufs zurueck."""
    from .database import async_session
    if running(job_id):
        raise BackupError("Dieser Auftrag läuft gerade.")
    async with async_session() as db:
        job = await db.get(BackupJob, job_id)
        if job is None:
            raise BackupError("Unbekannter Auftrag.")
        waiting = (await db.execute(select(BackupRun).where(BackupRun.job_id == job_id,
                                                            BackupRun.status == "waiting"))).scalars().first()
        if waiting:
            raise BackupError("Ein Lauf wartet noch auf die Daten vom Rechner.")
        tids = job_target_ids(job)
        busy = await _busy_targets(db, job) if tids else set()
        free = [t for t in tids if t not in busy]
        if tids and not free:
            raise BackupError("Der letzte Lauf wird noch zum Ort übertragen (wartet auf das nächste Fenster)."
                              if len(tids) == 1 else
                              "Der letzte Lauf wird noch zu allen Orten übertragen (wartet auf das nächste Fenster).")
        runs = [BackupRun(job_id=job.id, status="running", trigger=trigger, created_by=actor, log=[], detail={},
                          target_id=tid) for tid in (free or [None])]
        db.add_all(runs)
        await db.flush()
        for r in runs:
            r.batch_id = runs[0].id
        skipped = [t for t in tids if t in busy]
        if skipped:
            names = []
            for tid in skipped:
                t = await db.get(BackupTarget, tid)
                names.append(t.name if t else str(tid))
            _log(runs[0], f"Ausgelassen: {', '.join(names)} – der vorige Lauf wird dorthin noch übertragen.")
        job.last_run_at = datetime.utcnow()
        job.last_status = "running"
        job.next_run_at = next_run(job.schedule or {}, datetime.utcnow())
        await db.commit()
        run_id = runs[0].id
    task = asyncio.create_task(_execute(job_id, run_id))
    _active[job_id] = task
    return run_id


async def _execute(job_id: int, run_id: int) -> None:
    from .database import async_session
    async with async_session() as db:
        job = await db.get(BackupJob, job_id)
        run = await db.get(BackupRun, run_id)
        failure = None
        try:
            handler = {"rimperio": _run_rimperio, "files": _run_files, "nas_config": _run_nas_config,
                       "nas_task": _run_nas_task, "pve": _run_pve, "fritz_config": _run_fritz_config,
                       "mdm_device": _run_mdm_device}.get(job.kind)
            if handler is None:
                raise BackupError(f"Unbekannte Art: {job.kind}")
            await handler(db, job, run)
        except (BackupError, vault.VaultError, OSError, ValueError) as exc:
            failure = str(exc)
        except Exception as exc:                                    # defensiv
            logger.exception("Backup-Lauf %s fehlgeschlagen", run_id)
            failure = str(exc) or exc.__class__.__name__
        runs = await _batch(db, run)
        if failure is not None:
            _fail(runs, run, failure)
        for r in runs:
            if r.status == "running":
                r.status = "done"
        for r in runs:
            if r.status not in ("paused", "waiting"):
                await _finish(db, job, r)
        await _job_status(db, job, run)
        await db.commit()


async def _job_status(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    """Stand des Auftrags aus seiner juengsten Ausfuehrung (ein spaeter fertiger alter Lauf aendert ihn nicht)."""
    if not getattr(run, "batch_id", None):
        job.last_status = batch_status([run])
        return
    latest = (await db.execute(select(BackupRun.batch_id).where(BackupRun.job_id == job.id)
                               .order_by(desc(BackupRun.id)).limit(1))).scalar()
    if latest and run.batch_id and run.batch_id != latest:
        return
    job.last_status = batch_status(await _batch(db, run))


async def _target_name(db: AsyncSession, tid: Optional[int]) -> str:
    t = await db.get(BackupTarget, tid) if tid else None
    return t.name if t else ""


async def _finish(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import alerts
    if run.status != "done":
        _drop_staged(run)                    # gescheiterte Teil-Uebertragung: Zwischendatei weg
    run.finished_at = run.finished_at or datetime.utcnow()
    if run.status == "done":
        job.last_ok_at = max(filter(None, [job.last_ok_at, run.finished_at]))
    await _job_status(db, job, run)
    if pve_offsite(job):
        await _pve_cleanup(db, job, run)
    await db.commit()
    tid = run_target_id(run)
    where = await _target_name(db, tid) if len(job_target_ids(job)) > 1 else ""
    label = f"„{job.name}“" + (f" → {where}" if where else "")
    if run.status == "done":
        try:
            removed = await prune(db, job, target_id=tid)
            if removed:
                _log(run, f"Aufbewahrung: {removed} alte Sicherung(en) entfernt")
                await db.commit()
        except Exception as exc:                                    # defensiv
            _log(run, f"Aufbewahrung: {exc}")
            await db.commit()
        alerts.forget(f"backup-over:{job.id}")
        await alerts.dispatch("backup_done", f"RIMPERIO: Sicherung {label} erledigt",
                              f"{run.location or ''} · {_fmt_size(run.size_bytes)}", level="info",
                              key=f"backup-run:{run.id}", detail={"link": "/backups/runs", "job_id": job.id})
    else:
        await alerts.dispatch("backup_failed", f"RIMPERIO: Sicherung {label} fehlgeschlagen",
                              run.error or "", level="warning", key=f"backup-fail:{job.id}" + (f":{tid}" if where else ""),
                              detail={"link": "/backups/runs", "job_id": job.id})
    journal.fire(category="backup", event=f"backupjob.{run.status}", actor=run.created_by or "system",
                 level="info" if run.status == "done" else "warning", ok=run.status == "done",
                 message=f"Sicherung {label}: {'erledigt' if run.status == 'done' else run.error} "
                         f"{run.location or ''}".strip(), detail={"job_id": job.id, "run_id": run.id})


def _fmt_size(n: Optional[float]) -> str:
    if not n:
        return "–"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _usable(t: Optional[BackupTarget]) -> BackupTarget:
    if t is None:
        raise BackupError("Den Ort gibt es nicht mehr.")
    if not t.enabled:
        raise BackupError(f"Der Ort „{t.name}“ ist abgeschaltet.")
    if t.kind == "local":
        raise BackupError(f"Der Ort „{t.name}“ ist ein Ordner auf dem RIMPERIO-Server – dort werden keine Sicherungen "
                          "mehr abgelegt. Bitte unter Backup → Orte einen Ort außerhalb (NAS, SFTP, S3) anlegen und "
                          "den Auftrag darauf umstellen.")
    return t


async def _target(db: AsyncSession, job: BackupJob) -> BackupTarget:
    """Der erste brauchbare Ort des Auftrags (Fehler, wenn keiner geht)."""
    tids = job_target_ids(job)
    if not tids:
        raise BackupError("Für diesen Auftrag ist kein Ort gewählt.")
    first_error = None
    for tid in tids:
        try:
            return _usable(await db.get(BackupTarget, tid))
        except BackupError as exc:
            first_error = first_error or exc
    raise first_error


async def _run_target(db: AsyncSession, job: BackupJob, run: BackupRun) -> BackupTarget:
    tid = run_target_id(run)
    if tid is None:
        return await _target(db, job)
    return _usable(await db.get(BackupTarget, tid))


# Was ein Ort-Lauf vom ersten Lauf uebernimmt (Quelle, Protokoll) - nicht dessen Uebertragung.
_OWN_DETAIL = ("staged", "part_bytes", "parts_total", "parts_done", "failed_windows", "target_id", "sub",
               "confirm", "confirm_why", "confirm_until", "verified")


def _share(lead: BackupRun, runs: List[BackupRun]) -> None:
    for r in runs:
        if r is lead:
            continue
        r.log = list(lead.log or []) + list(r.log or [])
        r.detail = {**{k: v for k, v in (lead.detail or {}).items() if k not in _OWN_DETAIL},
                    **{k: v for k, v in (r.detail or {}).items() if k in _OWN_DETAIL}}
        r.command_id = r.command_id or lead.command_id


async def _deliver_all(db: AsyncSession, job: BackupJob, lead: BackupRun, runs: List[BackupRun], tmp: Path,
                       name: str, plain: float, content: str, now: bool) -> None:
    """Fertige Datei an alle Orte der Ausfuehrung bringen - je Ort unabhaengig.

    Ein Ort: wie bisher (``now`` entscheidet, ob eine Teil-Uebertragung gleich laeuft).
    Mehrere Orte: Orte am Stueck zuerst; Teil-Uebertragungen (HiDrive …) uebernimmt
    der Takt, damit ein langsamer Ort die anderen nicht aufhaelt. Fehler an einem Ort
    landen in dessen Lauf; nur wenn kein Ort klappt, geht der Fehler weiter.
    """
    todo = [r for r in runs if r.status == "running"]
    if len(runs) == 1:
        target = await _run_target(db, job, lead)
        try:
            await _deliver(db, job, lead, target, tmp, name, plain, content, now=now)
        except Exception as exc:
            target.last_error = str(exc)[:500]
            raise
        return
    _share(lead, runs)
    order = []
    for r in todo:
        try:
            t = await _run_target(db, job, r)
            order.append((bool(Store(t, None).part_bytes), r, t, None))
        except BackupError as exc:
            order.append((False, r, None, exc))
    order.sort(key=lambda x: x[0])                   # am Stueck zuerst
    errors = []
    for i, (part, r, t, err) in enumerate(order):
        copy = tmp if i == len(order) - 1 else WORK_DIR / f"{r.id}-{name}"
        try:
            if err is not None:
                raise err
            if copy != tmp:
                await asyncio.to_thread(shutil.copyfile, tmp, copy)
            await _deliver(db, job, r, t, copy, name, plain, content, now=now and not part)
        except Exception as exc:
            msg = str(exc) or exc.__class__.__name__
            r.status, r.error = "error", msg
            _log(r, f"Fehler: {msg}", "error")
            if t is not None:
                t.last_error = msg[:500]
            errors.append(msg)
        finally:
            if copy != tmp:
                copy.unlink(missing_ok=True)
        await db.commit()
    if order and len(errors) == len(order):
        raise BackupError(errors[0] if len(set(errors)) == 1 else "; ".join(errors))


async def _store_bytes_or_file(db: AsyncSession, job: BackupJob, run: BackupRun, *, src: Optional[Path] = None,
                               data: Optional[bytes] = None, ext: str, content: str) -> None:
    """Verschluesseln (falls gewuenscht) - einmal -, an allen Orten ablegen, Laeufe ausfuellen."""
    runs = await _batch(db, run)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    name = _file_name(job, ext, job.encrypt)
    tmp = WORK_DIR / f"{run.id}-{name}"
    try:
        if job.encrypt:
            pw = await passphrase_for(db, job)

            def enc() -> int:
                with open(tmp, "wb") as out:
                    e = Encryptor(out, pw, {"content": content, "name": name, "job": job.name,
                                            "created": _iso(datetime.utcnow()), "ext": ext})
                    if data is not None:
                        e.write(data)
                    else:
                        with open(src, "rb") as fh:
                            while block := fh.read(CHUNK):
                                e.write(block)
                    e.close()
                    return e.plain
            plain = await asyncio.to_thread(enc)
        else:
            # Kann viele GB gross sein - nicht in der Ereignisschleife kopieren.
            if data is not None:
                await asyncio.to_thread(tmp.write_bytes, data)
            else:
                await asyncio.to_thread(shutil.copyfile, src, tmp)
            plain = tmp.stat().st_size
        await _deliver_all(db, job, run, runs, tmp, name, plain, content, now=True)
    finally:
        tmp.unlink(missing_ok=True)
        await db.commit()


# =============================================================================
# Ablegen am Ort - am Stueck oder in Teilen (fortsetzbar, Uebertragungsfenster)
# =============================================================================
def _hm(text: str, default: Tuple[int, int]) -> Tuple[int, int]:
    try:
        hh, mm = (int(x) for x in str(text).split(":")[:2])
        if 0 <= hh < 24 and 0 <= mm < 60:
            return hh, mm
    except (TypeError, ValueError):
        pass
    return default


def transfer_window(target: BackupTarget) -> Optional[dict]:
    """Uebertragungsfenster des Orts (nur Orte mit Teil-Uebertragung) oder None = jederzeit."""
    o = target.options or {}
    if not o.get("window"):
        return None
    s, e = _hm(o.get("window_start"), (22, 0)), _hm(o.get("window_end"), (6, 0))
    return {"start": f"{s[0]:02d}:{s[1]:02d}", "end": f"{e[0]:02d}:{e[1]:02d}",
            "tz": o.get("window_tz") or "Europe/Berlin"}


def _local(win: dict, now: datetime) -> datetime:
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(win.get("tz") or "Europe/Berlin")
    except Exception:                                               # defensiv
        tz = ZoneInfo("UTC")
    return now.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)


def window_open(win: Optional[dict], now: datetime) -> bool:
    """Liegt ``now`` (UTC, naiv) im Fenster? Fenster duerfen ueber Mitternacht gehen."""
    if not win:
        return True
    loc = _local(win, now)
    t = loc.hour * 60 + loc.minute
    sh, sm = _hm(win["start"], (22, 0))
    eh, em = _hm(win["end"], (6, 0))
    s, e = sh * 60 + sm, eh * 60 + em
    if s == e:
        return True
    return s <= t < e if s < e else (t >= s or t < e)


def window_end(win: Optional[dict], now: datetime) -> Optional[datetime]:
    """Naechstes Fensterende nach ``now`` in UTC (naiv); None = kein Fenster."""
    if not win:
        return None
    from zoneinfo import ZoneInfo
    loc = _local(win, now)
    eh, em = _hm(win["end"], (6, 0))
    end = loc.replace(hour=eh, minute=em, second=0, microsecond=0)
    if end <= loc:
        end = (loc + timedelta(days=1)).replace(hour=eh, minute=em, second=0, microsecond=0)
    return end.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)


_target_locks: Dict[int, asyncio.Lock] = {}


async def _deliver(db: AsyncSession, job: BackupJob, run: BackupRun, target: BackupTarget, tmp: Path, name: str,
                   plain: float, content: str, now: bool) -> None:
    """Fertige (verschluesselte) Datei an den Ort bringen und den Lauf ausfuellen.

    Orte mit Teil-Uebertragung: Datei nach STAGE_DIR verschieben und Teil fuer
    Teil hochladen. ``now=False`` ueberlaesst das dem Takt (Lauf "paused").
    Danach ist run.status "running" (fertig abgelegt) oder "paused".
    """
    digest = await asyncio.to_thread(_sha256, tmp)
    store = await store_for(db, target)
    size, run_id = tmp.stat().st_size, run.id
    run.file_name = name
    run.size_bytes, run.plain_bytes = float(size), float(plain)
    run.sha256, run.encrypted = digest, bool(job.encrypt)
    run.target_id = target.id
    run.detail = {**(run.detail or {}), "target_id": target.id, "sub": _sub(job), "content": content}
    if not store.part_bytes:
        _log(run, f"Übertrage nach „{target.name}“ …")
        store.on_sent = lambda sent: live.flow("backup", run_id, sent, size, "übertragen")
        try:
            where = await asyncio.to_thread(store.put, tmp, _sub(job), name)
        finally:
            live.still("backup", run_id)
        run.location = where
        target.last_ok_at, target.last_error = datetime.utcnow(), None
        _log(run, f"Abgelegt: {where} ({_fmt_size(run.size_bytes)}{', verschlüsselt' if job.encrypt else ''})")
        return
    STAGE_DIR.mkdir(parents=True, exist_ok=True)
    staged = STAGE_DIR / f"{run.id}-{name}"
    await asyncio.to_thread(shutil.move, str(tmp), str(staged))
    total = max(1, -(-size // store.part_bytes))
    run.detail = {**run.detail, "staged": str(staged), "part_bytes": store.part_bytes, "parts_total": total,
                  "parts_done": [], "failed_windows": 0}
    _log(run, f"Bereitgelegt: {_fmt_size(size)} in {total} Teil(en) à {_fmt_size(store.part_bytes)}.")
    if now:
        await db.commit()
        await _transfer(db, job, run, target, store)
    else:
        run.status = "paused"
        _log(run, "Übertragung zum Ort läuft gleich im Hintergrund an.")
        await db.commit()


def _pause(run: BackupRun, text: str) -> None:
    run.status = "paused"
    _log(run, text)


def _drop_staged(run: BackupRun) -> None:
    staged = (run.detail or {}).get("staged")
    if staged:
        Path(staged).unlink(missing_ok=True)
        run.detail = {k: v for k, v in (run.detail or {}).items() if k != "staged"}


async def _transfer(db: AsyncSession, job: BackupJob, run: BackupRun, target: BackupTarget, store: "Store") -> None:
    """Fehlende Teile hochladen, solange das Fenster offen ist."""
    import time
    det = dict(run.detail or {})
    staged = Path(det.get("staged") or "")
    if not det.get("staged") or not staged.exists():
        raise BackupError("Die bereitgelegte Datei fehlt – dieser Lauf lässt sich nicht fortsetzen.")
    part_bytes, total = int(det["part_bytes"]), int(det["parts_total"])
    sub, name = det.get("sub") or _sub(job), run.file_name
    done = set(int(n) for n in det.get("parts_done") or [])
    win = transfer_window(target)
    small = total == 1 and (target.options or {}).get("small_now", True) is not False
    lock = _target_locks.setdefault(target.id, asyncio.Lock())
    async with lock:                       # je Ort eine Uebertragung - sie teilen sich die Leitung
        if win and not small and not window_open(win, datetime.utcnow()):
            _pause(run, f"Übertragungsfenster {win['start']}–{win['end']} ist zu – {len(done)}/{total} Teile am Ort, "
                        "es geht im nächsten Fenster weiter.")
            await db.commit()
            return
        deadline = None if small else window_end(win, datetime.utcnow())
        todo = [n for n in range(1, total + 1) if n not in done]
        await asyncio.to_thread(store.prepare, sub)
        _log(run, f"Übertrage nach „{target.name}“: {len(todo)} von {total} Teil(en), {store.streams} Verbindung(en)"
                  + (f", bis {win['end']} Uhr" if deadline else "") + " …")
        await db.commit()
        t0, sent, errors, step = time.monotonic(), 0, [], max(1, total // 10)
        progress_before = len(done)
        size, run_id = staged.stat().st_size, run.id
        before = sum(max(0, min(part_bytes, size - (n - 1) * part_bytes)) for n in done)
        store.on_sent = lambda count: live.flow("backup", run_id, before + count, size, "übertragen")
        while todo:
            if deadline and datetime.utcnow() >= deadline:
                break
            wave, todo = todo[:store.streams], todo[store.streams:]
            results = await asyncio.gather(*(asyncio.to_thread(store.put_part_retry, staged, sub, name, n, total,
                                                               part_bytes) for n in wave), return_exceptions=True)
            for n, res in zip(wave, results):
                if isinstance(res, BaseException):
                    errors.append((n, res))
                else:
                    done.add(n)
                    sent += int(res or 0)
            run.detail = {**(run.detail or {}), "parts_done": sorted(done)}
            if len(done) // step != (len(done) - len(wave)) // step or len(done) == total:
                rate = sent / max(1.0, time.monotonic() - t0)
                _log(run, f"{len(done)}/{total} Teile am Ort · {_fmt_size(rate)}/s")
            await db.commit()
            if errors:
                break
        live.still("backup", run_id)
        if len(done) == total:
            run.location = store.describe(sub, name)
            _drop_staged(run)
            run.detail = {k: v for k, v in (run.detail or {}).items() if k not in ("failed_windows",)}
            target.last_ok_at, target.last_error = datetime.utcnow(), None
            took = time.monotonic() - t0
            _log(run, f"Abgelegt: {run.location} ({_fmt_size(run.size_bytes)}{', verschlüsselt' if run.encrypted else ''}"
                      f", {int(took // 3600)} h {int(took % 3600 // 60)} min)")
            run.status = "running"           # der Aufrufer setzt "done"
            await db.commit()
            return
        if errors:
            n, exc = errors[0]
            msg = f"Teil {n}: {exc or exc.__class__.__name__}"
            target.last_error = msg[:500]
            if not win:
                raise BackupError(msg)
            fails = 0 if len(done) > progress_before else int(det.get("failed_windows") or 0) + 1
            if fails >= MAX_FAILED_WINDOWS:
                raise BackupError(f"{msg} – {MAX_FAILED_WINDOWS} Fenster nacheinander ohne Fortschritt, Lauf abgebrochen.")
            run.detail = {**(run.detail or {}), "failed_windows": fails}
            _pause(run, f"Übertragung unterbrochen ({msg}). {len(done)}/{total} Teile am Ort – "
                        "nächster Versuch im nächsten Fenster.")
            await db.commit()
            return
        run.detail = {**(run.detail or {}), "failed_windows": 0}
        _pause(run, f"Fenster zu Ende ({win['end']} Uhr) – {len(done)}/{total} Teile am Ort, "
                    "der Rest folgt im nächsten Fenster.")
        await db.commit()


async def _resume(job_id: int, run_id: int) -> None:
    """Pausierten Lauf fortsetzen (aus dem Takt)."""
    from .database import async_session
    async with async_session() as db:
        job = await db.get(BackupJob, job_id)
        run = await db.get(BackupRun, run_id)
        if job is None or run is None or run.status != "paused":
            return
        run.status = "running"
        await _job_status(db, job, run)
        await db.commit()
        try:
            target = await db.get(BackupTarget, run_target_id(run))
            if target is None:
                raise BackupError("Den Ort gibt es nicht mehr.")
            await _transfer(db, job, run, target, await store_for(db, target))
            if run.status == "running":
                run.status = "done"
        except (BackupError, vault.VaultError, OSError, ValueError) as exc:
            run.status, run.error = "error", str(exc)
            _log(run, f"Fehler: {exc}", "error")
        except Exception as exc:                                    # defensiv
            logger.exception("Backup-Lauf %s: Fortsetzen fehlgeschlagen", run_id)
            run.status, run.error = "error", str(exc) or exc.__class__.__name__
            _log(run, f"Fehler: {run.error}", "error")
        if run.status == "paused":
            await _job_status(db, job, run)
            await db.commit()
        else:
            await _finish(db, job, run)


def resuming(run_id: int) -> bool:
    t = _resuming.get(run_id)
    return bool(t and not t.done())


async def resume_paused(db: AsyncSession) -> None:
    """Takt: pausierte Laeufe starten, sobald ihr Fenster offen ist (je Lauf - die Orte
    eines Auftrags laufen unabhaengig, je Ort eine Uebertragung zur Zeit)."""
    now = datetime.utcnow()
    for k in [k for k, t in _resuming.items() if t.done()]:
        _resuming.pop(k, None)
    rows = (await db.execute(select(BackupRun).where(BackupRun.status == "paused"))).scalars().all()
    for run in rows:
        if resuming(run.id):
            continue
        # Ein Lauf mit einem einzigen Ort, dessen Ausfuehrung gerade selbst uebertraegt: nicht doppelt.
        if running(run.job_id) and not run.batch_id:
            continue
        target = await db.get(BackupTarget, run_target_id(run))
        if target is None or not target.enabled:
            continue
        det = run.detail or {}
        small = int(det.get("parts_total") or 0) == 1 and (target.options or {}).get("small_now", True) is not False
        if not small and not window_open(transfer_window(target), now):
            continue
        _resuming[run.id] = asyncio.create_task(_resume(run.job_id, run.id))


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while block := fh.read(CHUNK):
            h.update(block)
    return h.hexdigest()


# --- RIMPERIO ---------------------------------------------------------------
async def _run_rimperio(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import backup as backup_module
    scopes = (job.source or {}).get("scopes") or None
    # Ohne "Verschluesseln" am Auftrag verschluesselt create_backup die Sicherung
    # selbst mit dem Backup-Schluessel des Servers - unverschluesselt gibt es nicht.
    _log(run, "Sicherung von RIMPERIO wird erstellt …")
    # Die Zwischendatei verschluesselt gleich danach _store_bytes_or_file (RIMPBAK1)
    # und sie wird im finally geloescht.
    with live.into(lambda text: _log(run, text)):
        manifest = await backup_module.create_backup(db, scopes=scopes, note=f"Auftrag {job.name}",
                                                     trigger="backupjob", created_by=run.created_by or "Zeitplan",
                                                     outer_encrypted=bool(job.encrypt))
    path = backup_module.backup_path(manifest["name"])
    try:
        run.detail = {"scopes": manifest.get("scopes"), "counts": manifest.get("counts"),
                      "server_version": manifest.get("server_version")}
        await _store_bytes_or_file(db, job, run, src=path, ext="zip", content="rimperio-backup")
    finally:
        # Die lokale Kopie unter /backups bleibt nur, wenn der Ort selbst lokal ist.
        try:
            path.unlink()
        except OSError:
            pass


# --- NAS-Konfiguration ------------------------------------------------------
# =============================================================================
# Ein Geraet, mehrere Auftraege (z. B. FRITZ!Box auf NAS, HiDrive und S3)
# =============================================================================
# Je Geraet holt immer nur ein Auftrag zur Zeit die Daten - die Box bzw. das NAS
# wird nicht von mehreren Laeufen gleichzeitig angesprochen. Laeufe nach Zeitplan
# (und vor Updates) uebernehmen eine Abfrage, die hoechstens SOURCE_REUSE_SECONDS
# alt ist: drei Ziele zur selben Uhrzeit = eine Abfrage (bei der FRITZ!Box
# hoechstens eine Bestaetigung an der Box), drei Ablagen. "Jetzt sichern" holt
# immer frisch.
SOURCE_REUSE_SECONDS = 900
_source_locks: Dict[str, asyncio.Lock] = {}
_source_cache: Dict[str, Tuple[datetime, Any]] = {}


def source_key(job: BackupJob) -> Optional[str]:
    """Welches Geraet ein Auftrag abfragt (None = keine gemeinsame Abfrage)."""
    src = job.source or {}
    if job.kind == "fritz_config" and src.get("fritz_id"):
        return f"fritz:{src['fritz_id']}"
    if job.kind == "nas_config" and src.get("nas_id"):
        return f"nas:{src['nas_id']}"
    return None


async def _from_source(job: BackupJob, run: BackupRun, fetch) -> Any:
    """fetch() einmal je Geraet zur Zeit; frische Ergebnisse anderer Auftraege uebernehmen."""
    key = source_key(job)
    if key is None:
        return await fetch()
    async with _source_locks.setdefault(key, asyncio.Lock()):
        now = datetime.utcnow()
        for k in [k for k, (at, _) in _source_cache.items() if (now - at).total_seconds() > SOURCE_REUSE_SECONDS]:
            _source_cache.pop(k, None)
        hit = _source_cache.get(key)
        if hit is not None and run.trigger != "manual":
            age = max(1, int((now - hit[0]).total_seconds() // 60))
            _log(run, f"Dieselbe Abfrage wie ein anderer Auftrag für dieses Gerät vor {age} min – übernommen "
                      "(das Gerät wird nur einmal abgefragt).")
            return hit[1]
        data = await fetch()
        _source_cache[key] = (datetime.utcnow(), data)
        return data


async def _run_before_update(db: AsyncSession, kind: str, field: str, dev_id: int, why: str) -> Optional[str]:
    """Vor einem Update: alle aktiven Auftraege des Geraets nacheinander laufen lassen.
    Ergebnis: die Orte der erfolgreichen Laeufe; Fehler nur, wenn keiner geklappt hat."""
    jobs = (await db.execute(select(BackupJob).where(BackupJob.kind == kind, BackupJob.enabled.is_(True))
                             .order_by(BackupJob.id))).scalars().all()
    jobs = [j for j in jobs if (j.source or {}).get(field) == dev_id and job_target_ids(j)]
    if not jobs:
        return None
    done: List[str] = []
    errors: List[str] = []
    for job in jobs:
        try:
            run_id = await start(job.id, why, trigger="schedule")
        except BackupError as exc:                                  # laeuft gerade / pausiert
            errors.append(f"{job.name}: {exc}")
            continue
        task = _active.get(job.id)
        if task:
            await asyncio.wait_for(task, timeout=600)
        lead = await db.get(BackupRun, run_id)
        for run in await _batch(db, lead):
            await db.refresh(run)
            where = await _target_name(db, run_target_id(run)) or job.name
            if run.status == "done":
                done.append(run.location or where)
            elif run.status == "paused":
                errors.append(f"{where}: liegt bereit, Übertragung im nächsten Fenster")
            else:
                errors.append(f"{where}: {run.error or 'fehlgeschlagen'}")
    if not done:
        raise BackupError("; ".join(errors) or "Konfigurationssicherung fehlgeschlagen")
    return " · ".join(done) + (f" (nicht überall: {'; '.join(errors)})" if errors else "")


async def _run_nas_config(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import nas as nas_module
    nas = await db.get(NasDevice, (job.source or {}).get("nas_id"))
    if nas is None:
        raise BackupError("Das NAS gibt es nicht mehr.")
    _log(run, f"Konfiguration von „{nas.name}“ wird geholt …")
    try:
        data = await _from_source(job, run, lambda: nas_module.config_backup(db, nas))
    except nas_module.NasError as exc:
        raise BackupError(str(exc)) from exc
    run.detail = {"nas_id": nas.id, "firmware": nas.firmware, "model": nas.model}
    await _store_bytes_or_file(db, job, run, data=data, ext="dss", content="synology-dss")


async def run_nas_config_before_update(db: AsyncSession, nas: NasDevice) -> Optional[str]:
    """Vor einem NAS-Update: alle Konfigurations-Auftraege des NAS laufen lassen (und abwarten)."""
    return await _run_before_update(db, "nas_config", "nas_id", nas.id, "vor NAS-Update")


# --- FRITZ!Box-Konfiguration -------------------------------------------------
async def _run_fritz_config(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import fritzprobe
    dev = await db.get(FritzDevice, (job.source or {}).get("fritz_id"))
    if dev is None:
        raise BackupError("Die FRITZ!Box gibt es nicht mehr.")
    _log(run, f"Konfiguration von „{dev.name}“ wird geholt …")

    async def confirm(how: str, why: str = "") -> None:
        # Sichtbar machen, solange der Lauf wartet (App und Oberflaeche zeigen detail.confirm).
        # ``why``: warum RIMPERIO nicht selbst per Einmalkennwort bestaetigt hat.
        until = datetime.utcnow() + timedelta(seconds=fritzprobe.CONFIRM_WAIT)
        text = f"Bitte an der FRITZ!Box bestätigen: {how}." + (f" {why}" if why else "")
        run.detail = {**(run.detail or {}), "confirm": text, "confirm_why": why, "confirm_until": _iso(until)}
        _log(run, f"Die Box verlangt eine Bestätigung: {how} – wartet bis "
                  f"{int(fritzprobe.CONFIRM_WAIT // 60)} Minuten.")
        if why:
            _log(run, why)
        await db.commit()

    try:
        data = await _from_source(job, run, lambda: fritzprobe.export_config(
            db, dev, actor=run.created_by or "Zeitplan", on_confirm=confirm))
    except fritzprobe.FritzError as exc:
        raise BackupError(str(exc)) from exc
    finally:
        if (run.detail or {}).get("confirm"):
            run.detail = {k: v for k, v in run.detail.items() if k not in ("confirm", "confirm_why", "confirm_until")}
    run.detail = {"fritz_id": dev.id, "firmware": dev.firmware, "model": dev.model,
                  "export_secret_id": dev.export_secret_id}
    _log(run, "Das Kennwort der .export-Datei liegt im Tresor („FRITZ!Box … · Sicherung“).")
    await _store_bytes_or_file(db, job, run, data=data, ext="export", content="fritzbox-export")


async def run_fritz_config_before_update(db: AsyncSession, dev: FritzDevice) -> Optional[str]:
    """Vor einem FRITZ!OS-Update: alle Konfigurations-Auftraege der Box laufen lassen (und abwarten)."""
    return await _run_before_update(db, "fritz_config", "fritz_id", dev.id, "vor FRITZ!OS-Update")


# --- Mobilgeraet ---------------------------------------------------------------
async def _run_mdm_device(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from .mdm import export
    src = job.source or {}
    device = await db.get(MdmDevice, src.get("device_id"))
    if device is None:
        raise BackupError("Das Mobilgerät gibt es nicht mehr.")
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    path = WORK_DIR / f"{run.id}-geraet.zip"
    try:
        run.detail = await export.create(db, device, path, media=src.get("media", True) is not False,
                                         log=lambda text: _log(run, text),
                                         tick=lambda done, total: live.flow("backup", run.id, done, total, "gepackt"))
        await _store_bytes_or_file(db, job, run, src=path, ext="zip", content="rimperio-mobile")
    finally:
        path.unlink(missing_ok=True)


# --- Hyper Backup -----------------------------------------------------------
async def _run_nas_task(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import nas as nas_module
    src = job.source or {}
    nas = await db.get(NasDevice, src.get("nas_id"))
    if nas is None:
        raise BackupError("Das NAS gibt es nicht mehr.")
    try:
        before = await nas_module.hyperbackup_status(db, nas, src.get("task_id"))
        _log(run, f"Hyper Backup „{before.get('name') or src.get('task_name')}“ wird gestartet "
                  f"(letzter Lauf: {before.get('last_time') or '–'}, {before.get('last_result') or '–'})")
        await nas_module.hyperbackup_run(db, nas, src.get("task_id"))
        deadline = datetime.utcnow() + timedelta(hours=int(src.get("timeout_hours") or 12))
        await asyncio.sleep(30)
        while datetime.utcnow() < deadline:
            st = await nas_module.hyperbackup_status(db, nas, src.get("task_id"))
            state = str(st.get("raw_state") or st.get("state") or "").lower()
            if state not in ("backingup", "preparing", "waiting", "running", "resuming", "detecting") and \
                    st.get("last_time") != before.get("last_time"):
                res = str(st.get("last_result") or "").lower()
                run.location = f"Hyper Backup auf {nas.name}: {st.get('target') or st.get('name')}"
                run.detail = {"nas_id": nas.id, "task": st}
                _log(run, f"Fertig: {st.get('last_result')} ({st.get('last_time')})")
                if res not in ("done", "success", "partial", "partially_done"):
                    raise BackupError(f"Hyper Backup meldet: {st.get('last_result')}")
                return
            await asyncio.sleep(60)
        raise BackupError("Hyper Backup ist nach der Wartezeit nicht fertig.")
    except nas_module.NasError as exc:
        raise BackupError(str(exc)) from exc


# --- Proxmox ----------------------------------------------------------------
# Ohne Ort bleibt die vzdump-Datei auf dem Proxmox-Speicher (wie bisher). Mit Ort
# (z. B. STRATO HiDrive, S3, NAS) geht es weiter: Der Knoten schickt die fertige
# Datei per HTTPS mit Einmal-Schluessel an RIMPERIO (curl ueber die Knoten-Shell,
# losgeloest, damit eine lange Uebertragung keine offene Konsole braucht).
# RIMPERIO prueft die Groesse, verschluesselt beim Empfang und legt sie am Ort ab
# - wie bei Rechner-Sicherungen. Die Zugangsdaten des Orts sieht Proxmox nie.
# Ist die Sicherung am Ort, wird die Kopie in Proxmox geloescht (ausser
# "keep_on_pve"); scheitert der Lauf, bleibt sie dort.
PVE_UPLOAD_CHECK = timedelta(minutes=5)
_pve_checked: Dict[int, datetime] = {}


def pve_offsite(job: BackupJob) -> bool:
    """Proxmox-Auftrag, der an einen Ort uebertraegt (statt nur auf dem Proxmox-Speicher zu bleiben)."""
    return job.kind == "pve" and bool(job_target_ids(job))


def _upload_files(run_id: int) -> str:
    return f"/tmp/rimperio-upload-{int(run_id)}"


def pve_upload_command(run_id: int, path: str, url: str, token: str, insecure: bool) -> str:
    """Startet den Upload auf dem Knoten im Hintergrund (eigene Sitzung) und kehrt sofort zurueck."""
    base = _upload_files(run_id)
    curl = " ".join(["curl", "-fsS", "--connect-timeout", "30", *(["-k"] if insecure else []),
                     "-T", shlex.quote(path), "-H", shlex.quote(f"X-Upload-Token: {token}"),
                     "-H", shlex.quote("Content-Type: application/octet-stream"),
                     shlex.quote(f"{url.rstrip('/')}/api/backup-upload/{int(run_id)}")])
    inner = (f"{curl} >{base}.log 2>&1; rc=$?; echo $rc >{base}.rc; "
             f"[ $rc -eq 0 ] && rm -f {base}.log {base}.rc")
    return (f"rm -f {base}.log {base}.rc; command -v curl >/dev/null || {{ echo 'curl fehlt auf dem Knoten'; exit 4; }}; "
            f"setsid nohup sh -c {shlex.quote(inner)} </dev/null >/dev/null 2>&1 & echo gestartet")


def curl_hint(rc: str) -> str:
    return {"6": "Name des RIMPERIO-Servers auf dem Knoten nicht auflösbar.",
            "7": "Der Knoten erreicht RIMPERIO nicht (Firewall, Adresse unter Einstellungen → HTTPS prüfen).",
            "28": "Zeitüberschreitung zwischen Knoten und RIMPERIO.",
            "22": "RIMPERIO hat den Upload abgelehnt (Schlüssel verbraucht oder Fehler beim Ablegen – siehe Lauf).",
            "35": "TLS-Verbindung zu RIMPERIO gescheitert.",
            "60": "Der Knoten vertraut dem Zertifikat von RIMPERIO nicht – im Auftrag „Zertifikat von RIMPERIO "
                  "nicht prüfen“ einschalten oder ein gültiges Zertifikat einrichten.",
            }.get(rc, "")


async def _pve_server(host: PveHost) -> Tuple[str, bool]:
    """(Adresse, Zertifikat-nicht-pruefen) unter der der Proxmox-Knoten RIMPERIO erreicht."""
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    from . import discovery, public_url
    url = public_url.site_url()
    if url:
        return url, False
    name = urlsplit(host.url if "://" in (host.url or "") else f"https://{host.url}").hostname or ""
    try:
        ip = str(ipaddress.IPv4Address(name))
    except ValueError:
        try:
            ip = await asyncio.to_thread(socket.gethostbyname, name)
        except OSError:
            ip = ""
    local = None
    if ip:
        try:
            local = (await discovery.host_networks()).local_address_for(ip)
        except Exception:                                           # defensiv
            local = None
    if not local:
        raise BackupError("RIMPERIO weiß nicht, unter welcher Adresse Proxmox es erreicht – bitte unter "
                          "Einstellungen → HTTPS die öffentliche Adresse eintragen.")
    return f"https://{local}", True                                 # IP: selbstsigniertes Zertifikat


async def _run_pve(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import pve, pvetask
    src = job.source or {}
    host = await db.get(PveHost, src.get("host_id"))
    if host is None:
        raise BackupError("Der Proxmox-Host gibt es nicht mehr.")
    link = PveLink(node=src.get("node"), vmid=int(src.get("vmid")), guest_type=src.get("guest_type") or "qemu",
                   host_id=host.id, agent_id=0)
    offsite = pve_offsite(job)
    if offsite:
        await _target(db, job)                                       # Ort pruefen, bevor vzdump Minuten laeuft
    storage = src.get("storage") or host.default_storage or ""
    started = datetime.utcnow()
    try:
        if offsite:
            usable = await pve.file_storages(host, link.node)
            names = [i["storage"] for i in usable]
            if storage and storage not in names:
                raise BackupError(f"Der Speicher „{storage}“ legt auf {link.node} keine Sicherungs-Dateien ab "
                                  "(Proxmox Backup Server oder abgeschaltet) – für die Übertragung an einen Ort "
                                  "einen Datei-Speicher wählen, z. B. „local“, oder das Feld leer lassen."
                                  + (f" Möglich: {', '.join(names)}." if names else ""))
            if not storage:
                if not names:
                    raise BackupError(f"Auf {link.node} gibt es keinen Speicher für Sicherungs-Dateien "
                                      "(Inhalt „VZDump backup file“).")
            need = await pvetask.guest_size(host, link.node, link.guest_type, link.vmid)
            chosen = next((i for i in usable if i["storage"] == storage), None) or pvetask.choose(usable, need)
            automatic, storage = not storage, chosen["storage"]
            free = int(float(chosen["avail"])) if chosen.get("avail") is not None else None
            facts = [f"{_fmt_size(free)} frei"] if free is not None else []
            facts += [f"Platten des Gasts bis {_fmt_size(need)}"] if need else []
            _log(run, f"Zwischenablage in Proxmox: Speicher „{storage}“" + (f" ({', '.join(facts)})" if facts else ""))
            if automatic and storage != "local" and "local" in names:
                _log(run, "Auf „local“ ist für diesen Gast womöglich zu wenig Platz, darum dieser Speicher.")
            if need and free is not None and free < need:
                _log(run, f"Auf „{storage}“ könnte der Platz knapp werden. Meist reicht weniger, weil leere Bereiche nicht "
                          "zählen und gepackt wird.", "warning")
        upid = await pve.vzdump(host, link, storage, f"RIMPERIO {job.name}")
        _log(run, f"vzdump gestartet ({upid})")
        node = pve.node_of_upid(upid, link.node)
        try:
            st = await pvetask.follow(host, node, upid, lambda text, level: _log(run, text, level),
                                      lambda done, total: live.flow("backup", run.id, done, total, "gelesen"),
                                      timeout=int(src.get("timeout_hours") or 6) * 3600)
        finally:
            live.still("backup", run.id)
        if not st["done"]:
            raise BackupError("vzdump ist nach der Wartezeit nicht fertig.")
        if not st["ok"]:
            raise BackupError(f"vzdump: {st['reason']}")
        item = await pve.find_backup_item(host, {"node": node, "vmid": link.vmid}, storage, started) if storage else None
        volid = item["volid"] if item else None
        run.location = f"{host.name}: {volid or storage or 'Standard-Speicher'}"
        run.file_name = volid or ""
        run.detail = {"host_id": host.id, "node": node, "vmid": link.vmid, "storage": storage, "volid": volid}
        _log(run, f"Fertig: {run.location}")
        if offsite:
            if not item:
                raise BackupError(f"Die neue Sicherung ist auf „{storage}“ nicht zu finden.")
            await _pve_send(db, job, run, host, node, storage, item)
    except pve.PveError as exc:
        raise BackupError(str(exc)) from exc


async def _pve_send(db: AsyncSession, job: BackupJob, run: BackupRun, host: PveHost, node: str, storage: str,
                    item: dict) -> None:
    """Upload vom Knoten zu RIMPERIO anstossen; der Lauf wartet dann auf die Daten (wie bei Rechnern)."""
    from . import pveterm
    src = job.source or {}
    volid = item["volid"]
    res = await pveterm.run_on_node(host, node, f"pvesm path {shlex.quote(volid)}", timeout=60)
    path = (res.get("output") or "").strip().splitlines()[-1:] or [""]
    path = path[0].strip()
    if not res.get("ok") or not path.startswith("/"):
        raise BackupError(f"Pfad der Sicherung auf {node} nicht ermittelt: {(res.get('output') or '')[-300:]}")
    url, insecure = await _pve_server(host)
    insecure = insecure or bool(src.get("insecure"))
    token = secrets.token_urlsafe(32)
    base = posixpath.basename(path)
    ext = base.split(".", 1)[1] if "." in base else "vzdump"
    run.file_name = ""
    run.upload_token_hash = hashlib.sha256(token.encode()).hexdigest()
    await _wait_batch(db, run)
    run.detail = {**(run.detail or {}),
                  "pve": {"host_id": host.id, "node": node, "storage": storage, "volid": volid, "path": path,
                          "size": int(float(item.get("size") or 0)), "keep": bool(src.get("keep_on_pve"))},
                  "upload_name": base, "upload_ext": ext}
    _log(run, f"Übertrage {base} ({_fmt_size(float(item.get('size') or 0))}) von {node} zu RIMPERIO "
              f"({url}{', Zertifikat ungeprüft' if insecure else ''}) …")
    await db.commit()                         # Schluessel muss stehen, bevor der Knoten sendet
    try:
        res = await pveterm.run_on_node(host, node, pve_upload_command(run.id, path, url, token, insecure), timeout=60)
    except Exception as exc:
        run.upload_token_hash = ""
        raise BackupError(f"Upload auf {node} nicht gestartet: {exc}") from exc
    if not res.get("ok"):
        run.upload_token_hash = ""
        raise BackupError(f"Upload auf {node} nicht gestartet: {(res.get('output') or '')[-300:]}")
    # Ab hier gehoert der Lauf receive_upload / check_waiting - nichts mehr daran aendern.


async def _pve_upload_failed(db: AsyncSession, run: BackupRun) -> Optional[str]:
    """Wartender Proxmox-Lauf: ist curl auf dem Knoten gescheitert? Hoechstens alle 5 min nachsehen."""
    from . import pveterm
    pv = (run.detail or {}).get("pve") or {}
    if not pv:
        return None
    now = datetime.utcnow()
    last = _pve_checked.get(run.id)
    if last and now - last < PVE_UPLOAD_CHECK:
        return None
    _pve_checked[run.id] = now
    host = await db.get(PveHost, pv.get("host_id"))
    if host is None:
        return "Den Proxmox-Host gibt es nicht mehr."
    base = _upload_files(run.id)
    try:
        res = await pveterm.run_on_node(host, pv.get("node"), f"cat {base}.rc 2>/dev/null; echo ---; "
                                        f"tail -c 600 {base}.log 2>/dev/null", timeout=60)
    except Exception as exc:                                        # Knoten gerade nicht erreichbar: weiter warten
        logger.info("Upload-Stand von Lauf %s nicht lesbar: %s", run.id, exc)
        return None
    rc, _, log = (res.get("output") or "").partition("---")
    rc = rc.strip().splitlines()[-1].strip() if rc.strip() else ""
    if not rc or rc == "0":
        return None
    hint = curl_hint(rc)
    return f"Übertragung vom Proxmox-Knoten gescheitert (curl {rc}){': ' + hint if hint else ''} {log.strip()[-400:]}".strip()


async def _pve_cleanup(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    """Nach dem letzten Ort einer Ausfuehrung: Kopie in Proxmox loeschen (an allen Orten
    angekommen) oder behalten (ein Ort gescheitert)."""
    from . import pve
    runs = await _batch(db, run)
    if any(r.status not in TERMINAL for r in runs):
        return                                     # ein Ort uebertraegt noch (z. B. HiDrive im Nachtfenster)
    lead = runs[0]
    pv = (lead.detail or {}).get("pve") or (run.detail or {}).get("pve") or {}
    _pve_checked.pop(lead.id, None)
    if not pv.get("volid") or (lead.detail or {}).get("pve_cleanup"):
        return
    lead.detail = {**(lead.detail or {}), "pve_cleanup": True}

    def note(text: str) -> None:
        for r in runs:
            _log(r, text)
    if any(r.status != "done" for r in runs):
        note(f"Die Sicherung bleibt in Proxmox: {pv['volid']}")
        return
    if pv.get("keep"):
        note(f"Kopie bleibt zusätzlich in Proxmox: {pv['volid']}")
        return
    host = await db.get(PveHost, pv.get("host_id"))
    try:
        if host is None:
            raise BackupError("Host fehlt")
        await pve.delete_volume(host, pv["node"], pv["storage"], pv["volid"])
        note(f"Zwischenablage in Proxmox gelöscht: {pv['volid']}")
    except Exception as exc:                                        # defensiv - die Sicherung ist am Ort
        note(f"Zwischenablage in Proxmox nicht gelöscht ({pv['volid']}): {exc}")


# --- Ordner auf einem Rechner ------------------------------------------------
def _agent_script(platform: str, run_id: int, token: str, paths: List[str], excludes: List[str],
                  server_hint: str) -> Tuple[str, str]:
    """(shell, Skript) fuer den Agent."""
    if platform == "windows":
        quoted = " ".join("'" + p.replace("'", "''") + "'" for p in paths)
        excl = " ".join("'--exclude=" + e.replace("'", "''") + "'" for e in excludes)
        script = f"""$ErrorActionPreference = 'Stop'
$cfg = Get-Content -Raw 'C:\\ProgramData\\RIMPERIO\\agent.json' | ConvertFrom-Json
$server = if ($cfg.server_url) {{ $cfg.server_url.TrimEnd('/') }} else {{ '{server_hint}' }}
$tmp = Join-Path $env:TEMP 'rimperio-backup-{run_id}.tar.gz'
$paths = @({quoted})
$targs = @('-czf', $tmp) + @({excl}) + $paths
& tar.exe @targs
if ($LASTEXITCODE -gt 1) {{ throw "tar.exe beendet mit $LASTEXITCODE" }}
$k = @(); if ($cfg.insecure) {{ $k = @('-k') }}
& curl.exe -fsS @k -T $tmp -H 'X-Upload-Token: {token}' -H 'Content-Type: application/octet-stream' "$server/api/backup-upload/{run_id}"
$code = $LASTEXITCODE
Remove-Item $tmp -Force -ErrorAction SilentlyContinue
if ($code -ne 0) {{ throw "Upload fehlgeschlagen (curl $code)" }}
Write-Output 'Sicherung übertragen.'
"""
        return "powershell", script
    q = " ".join("'" + p.replace("'", "'\\''") + "'" for p in paths)
    ex = " ".join("--exclude='" + e.replace("'", "'\\''") + "'" for e in excludes)
    script = f"""set -o pipefail
CFG=/opt/RMM/rimperio/etc/agent.json
SERVER=$(sed -n 's/.*"server_url"[[:space:]]*:[[:space:]]*"\\([^"]*\\)".*/\\1/p' "$CFG" 2>/dev/null | head -n1)
SERVER=${{SERVER%/}}; [ -n "$SERVER" ] || SERVER='{server_hint}'
K=""; grep -q '"insecure"[[:space:]]*:[[:space:]]*true' "$CFG" 2>/dev/null && K="-k"
H=/opt/RMM/rimperio/lib/rimperio-helper
if [ "$(id -u)" -eq 0 ]; then
  PACK() {{ tar -czf - --ignore-failed-read --warning=no-file-changed {ex} -- {q}; }}
elif sudo -n "$H" backup-tar --check >/dev/null 2>&1; then
  PACK() {{ sudo -n "$H" backup-tar {" ".join("'--exclude=" + e.replace("'", "'\\''") + "'" for e in excludes)} {q}; }}
else
  echo "Hinweis: ohne root-Rechte – gesichert wird, was das Dienstkonto lesen darf (Agent neu installieren für das Hilfsskript mit backup-tar)." >&2
  PACK() {{ tar -czf - --ignore-failed-read --warning=no-file-changed {ex} -- {q}; }}
fi
PACK | curl -fsS $K -T - -H 'X-Upload-Token: {token}' -H 'Content-Type: application/octet-stream' "$SERVER/api/backup-upload/{run_id}"
rc=("${{PIPESTATUS[@]}}")
[ "${{rc[1]}}" -eq 0 ] || {{ echo "Upload fehlgeschlagen (curl ${{rc[1]}})" >&2; exit 3; }}
[ "${{rc[0]}}" -le 1 ] || {{ echo "tar beendet mit ${{rc[0]}}" >&2; exit 2; }}
echo "Sicherung übertragen."
"""
    return "bash", script


async def _run_files(db: AsyncSession, job: BackupJob, run: BackupRun) -> None:
    from . import public_url
    src = job.source or {}
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == src.get("agent_uid")))).scalars().first()
    if agent is None:
        raise BackupError("Der Rechner ist nicht (mehr) als Agent eingebunden.")
    paths = [p.strip() for p in src.get("paths") or [] if p and p.strip()]
    if not paths:
        raise BackupError("Keine Ordner angegeben.")
    for p in paths:
        if "\n" in p or "\x00" in p:
            raise BackupError(f"Ungültiger Pfad: {p!r}")
    token = secrets.token_urlsafe(32)
    run.upload_token_hash = hashlib.sha256(token.encode()).hexdigest()
    platform = (agent.platform or "linux").lower()
    shell, script = _agent_script(platform, run.id, token, paths, [e for e in src.get("excludes") or [] if e],
                                  public_url.configured() or "")
    cmd = Command(agent_id=agent.id, shell=shell, command=script, timeout=int(src.get("timeout_min") or 240) * 60,
                  kind="shell", source=f"Backup: {job.name}", status="pending", created_by=run.created_by or "Zeitplan")
    db.add(cmd)
    await db.flush()
    run.command_id = cmd.id
    await _wait_batch(db, run)
    run.detail = {"agent_uid": agent.agent_uid, "hostname": agent.hostname, "paths": paths}
    _log(run, f"Auftrag an {agent.hostname} geschickt – wartet auf die Daten.")
    await db.commit()
    try:
        from . import agentwake
        agentwake.notify(agent.id)
    except Exception:                                               # defensiv - der Agent holt sonst beim naechsten Check-in ab
        pass


async def _wait_batch(db: AsyncSession, run: BackupRun) -> None:
    """Der erste Lauf wartet auf die Daten (Rechner, Proxmox-Knoten) - die Orte mit ihm."""
    for r in await _batch(db, run):
        if r.status == "running":
            r.status = "waiting"
    run.status = "waiting"


async def receive_upload(db: AsyncSession, run: BackupRun, chunks: AsyncIterator[bytes]) -> None:
    """Strom vom Agent bzw. Proxmox-Knoten: einmal verschluesseln, an allen Orten ablegen, Laeufe abschliessen."""
    job = await db.get(BackupJob, run.job_id)
    runs = await _batch(db, run)
    if len(runs) == 1:
        await _run_target(db, job, run)                   # Ort pruefen, bevor Daten fliessen
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    det = run.detail or {}
    ext = det.get("upload_ext") or "tar.gz"
    name = (det["upload_name"] + (".rimpbak" if job.encrypt else "")) if det.get("upload_name") \
        else _file_name(job, ext, job.encrypt)
    expected = int((det.get("pve") or {}).get("size") or 0)
    tmp = WORK_DIR / f"{run.id}-{name}"
    run.upload_token_hash = ""          # Einmal-Schluessel: verbraucht
    for r in runs:
        if r.status == "waiting":
            r.status = "running"
    run.status = "running"
    _log(run, "Daten kommen an …")
    await db.commit()
    try:
        pw = await passphrase_for(db, job) if job.encrypt else ""
        with open(tmp, "wb") as out:
            enc = Encryptor(out, pw, {"content": ext, "name": name, "job": job.name,
                                      "created": _iso(datetime.utcnow()), "ext": ext}) if job.encrypt else None
            plain = 0
            async for chunk in chunks:
                if enc:
                    await asyncio.to_thread(enc.write, chunk)
                else:
                    out.write(chunk)
                plain += len(chunk)
                live.flow("backup", run.id, plain, expected or None)
            if enc:
                enc.close()
        if plain < 20:
            raise BackupError("Vom Rechner kamen keine Daten an.")
        if expected and plain != expected:
            raise BackupError(f"Unvollständig übertragen: {plain} von {expected} Bytes.")
        # Der Rechner wartet auf die Antwort - eine lange Uebertragung (HiDrive)
        # uebernimmt darum der Takt im Hintergrund (now=False).
        await _deliver_all(db, job, run, runs, tmp, name, plain, ext, now=False)
        for r in runs:
            if r.status == "running":
                r.status = "done"
    except Exception as exc:
        msg = str(exc) or exc.__class__.__name__
        _fail(runs, run, msg)
        raise
    finally:
        tmp.unlink(missing_ok=True)
        for r in runs:
            if r.status not in ("paused", "waiting"):
                await _finish(db, job, r)
        await _job_status(db, job, run)
        await db.commit()


async def check_waiting(db: AsyncSession) -> None:
    """Rechner-Laeufe: Befehl gescheitert oder zu lange ohne Daten -> Fehler."""
    rows = (await db.execute(select(BackupRun).where(BackupRun.status == "waiting"))).scalars().all()
    for run in rows:
        if run.batch_id and run.batch_id != run.id:
            continue                                 # Ort-Lauf: wartet mit dem ersten Lauf
        cmd = await db.get(Command, run.command_id) if run.command_id else None
        reason = None
        if cmd and cmd.status in ("error", "timeout"):
            reason = f"Rechner meldet: {(cmd.stderr or cmd.stdout or cmd.status)[-600:]}"
        elif cmd and cmd.status == "done" and cmd.finished_at and datetime.utcnow() - cmd.finished_at > timedelta(minutes=5):
            reason = "Befehl beendet, aber keine Daten angekommen: " + (cmd.stderr or cmd.stdout or "")[-600:]
        elif datetime.utcnow() - (run.started_at or datetime.utcnow()) > UPLOAD_WAIT:
            reason = ("Vom Proxmox-Knoten kam nichts an." if (run.detail or {}).get("pve")
                      else "Rechner hat sich nicht gemeldet (offline?).")
        elif not cmd and (run.detail or {}).get("pve"):
            reason = await _pve_upload_failed(db, run)
            if reason:
                await db.refresh(run)                # inzwischen angekommen? Dann nicht anfassen
                if run.status != "waiting":
                    continue
        if reason:
            run.upload_token_hash = ""
            job = await db.get(BackupJob, run.job_id)
            failed = [r for r in await _batch(db, run) if r.status == "waiting"]
            _fail(failed, run, reason, ("waiting",))
            for r in failed:
                await _finish(db, job, r)


# =============================================================================
# Aufbewahrung, Wiederherstellen
# =============================================================================
async def delete_run_file(db: AsyncSession, run: BackupRun) -> None:
    _drop_staged(run)
    det = run.detail or {}
    if not run.file_name or not run_target_id(run):
        run.status = "deleted"
        return
    target = await db.get(BackupTarget, run_target_id(run))
    if target is None:
        run.status = "deleted"
        return
    store = await store_for(db, target)
    await asyncio.to_thread(store.delete, det.get("sub") or "", run.file_name)
    run.status = "deleted"


def policy_for(job: BackupJob) -> dict:
    """Aufbewahrung des Auftrags: keep_last/keep_days aus den Spalten, der Rest aus ``retention``."""
    return retention.clean({**(job.retention or {}), "keep_last": job.keep_last or 0,
                            "keep_days": job.keep_days or 0, "min_free_pct": 0})


def own_retention(job: BackupJob) -> bool:
    """Regelt das Zielsystem die Aufbewahrung selbst (Hyper Backup, vzdump ohne Ort)?"""
    return job.kind == "nas_task" or (job.kind == "pve" and not job_target_ids(job))


async def retention_plan(db: AsyncSession, job: BackupJob, policy: Optional[dict] = None,
                         target_id: Optional[int] = None) -> dict:
    """Was die Aufbewahrung jetzt behalten bzw. loeschen wuerde - ohne zu loeschen.

    Die Regel gilt je Ort: an jedem Ort bleiben z. B. die letzten 14, und die
    neueste Sicherung je Ort wird nie geloescht. ``target_id``: nur dieser Ort."""
    runs = (await db.execute(select(BackupRun).where(BackupRun.job_id == job.id, BackupRun.status == "done")
                             .order_by(desc(BackupRun.started_at)))).scalars().all()
    groups: Dict[Optional[int], list] = {}
    for r in runs:
        tid = run_target_id(r)
        if target_id is not None and tid != target_id:
            continue
        groups.setdefault(tid, []).append({"id": r.id, "at": r.started_at, "size": r.size_bytes or 0,
                                           "file_name": r.file_name, "location": r.location, "target_id": tid})
    pol = retention.clean(policy, base=policy_for(job)) if policy is not None else policy_for(job)
    pol["min_free_pct"] = 0
    tz = (job.schedule or {}).get("tz") or "Europe/Berlin"
    plans = [retention.plan(items, pol, tz=tz) for items in groups.values()] or [retention.plan([], pol, tz=tz)]
    out = dict(plans[0])
    for key in ("keep", "delete"):
        out[key] = sorted((row for p in plans for row in p[key]), key=lambda x: x.get("at") or datetime.min,
                          reverse=True)
    for key in ("keep_bytes", "delete_bytes"):
        out[key] = sum(p[key] for p in plans)
    return out


async def prune(db: AsyncSession, job: BackupJob, target_id: Optional[int] = None) -> int:
    if own_retention(job):
        return 0                                    # Aufbewahrung regelt das Zielsystem
    result = await retention_plan(db, job, target_id=target_id)
    removed = 0
    for item in result["delete"]:
        r = await db.get(BackupRun, item["id"])
        if r is None or r.status != "done":
            continue
        try:
            await delete_run_file(db, r)
            removed += 1
            _log(r, f"Aufbewahrung: gelöscht ({'; '.join(item['reasons'])})")
        except Exception as exc:                                    # defensiv
            r.error = f"Löschen am Ort: {exc}"
    await db.commit()
    return removed


async def prune_all(db: AsyncSession) -> int:
    """Taeglich: Aufbewahrung aller Auftraege anwenden - auch ohne neuen Lauf (Hoechstalter, Grenze)."""
    removed = 0
    jobs = (await db.execute(select(BackupJob))).scalars().all()
    for job in jobs:
        if own_retention(job) or running(job.id):
            continue
        try:
            n = await prune(db, job)
        except Exception as exc:                                    # defensiv: Ort nicht erreichbar
            logger.warning("Aufbewahrung „%s“: %s", job.name, exc)
            await db.rollback()
            continue
        if n:
            removed += n
            logger.info("Aufbewahrung „%s“: %s alte Sicherung(en) entfernt", job.name, n)
    return removed


async def fetch(db: AsyncSession, run: BackupRun, decrypt: bool = True) -> Tuple[Path, str]:
    """Datei vom Ort holen (und entschluesseln). Gibt (Pfad, Dateiname) zurueck; Aufrufer loescht."""
    det = run.detail or {}
    target = await db.get(BackupTarget, run_target_id(run)) if run_target_id(run) else None
    if target is None or not run.file_name:
        raise BackupError("Zu diesem Lauf liegt keine Datei bei RIMPERIO vor.")
    if run.status != "done":
        raise BackupError("Diese Sicherung ist noch nicht vollständig am Ort.")
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    raw = WORK_DIR / f"dl-{run.id}-{secrets.token_hex(4)}"
    store = await store_for(db, target)
    await asyncio.to_thread(store.get, det.get("sub") or "", run.file_name, raw)
    if run.sha256 and await asyncio.to_thread(_sha256, raw) != run.sha256:
        raw.unlink(missing_ok=True)
        raise BackupError("Prüfsumme stimmt nicht – die Datei am Ort wurde verändert oder ist beschädigt.")
    if not (decrypt and run.encrypted):
        return raw, run.file_name
    job = await db.get(BackupJob, run.job_id)
    pw = await passphrase_for(db, job)
    plain = WORK_DIR / f"plain-{run.id}-{secrets.token_hex(4)}"

    def dec() -> None:
        with open(raw, "rb") as src, open(plain, "wb") as dst:
            decrypt_stream(src, dst, pw)
    try:
        await asyncio.to_thread(dec)
    finally:
        raw.unlink(missing_ok=True)
    name = run.file_name[:-len(".rimpbak")] if run.file_name.endswith(".rimpbak") else run.file_name
    return plain, name


async def verify(db: AsyncSession, run: BackupRun) -> dict:
    """Probe-Wiederherstellung: holen, Pruefsumme, entschluesseln - ohne etwas zu ersetzen."""
    path, name = await fetch(db, run, decrypt=True)
    try:
        size = path.stat().st_size
        detail = {"name": name, "plain_bytes": size, "checked_at": _iso(datetime.utcnow())}
        if name.endswith(".tar.gz"):
            import tarfile
            def count() -> int:
                with tarfile.open(path, "r:gz") as tf:
                    return sum(1 for _ in tf)
            detail["entries"] = await asyncio.to_thread(count)
        elif name.endswith(".zip"):
            import zipfile
            with zipfile.ZipFile(path) as zf:
                detail["entries"] = len(zf.namelist())
                bad = zf.testzip()
                if bad:
                    raise BackupError(f"ZIP beschädigt bei {bad}")
        run.detail = {**(run.detail or {}), "verified": detail}
        await db.commit()
        return detail
    finally:
        path.unlink(missing_ok=True)


async def to_restore(db: AsyncSession, run: BackupRun) -> str:
    """RIMPERIO-Sicherung unter *Sicherung* bereitlegen - versiegelt, nie im Klartext (backupintake)."""
    from . import backupintake
    job = await db.get(BackupJob, run.job_id)
    if job.kind != "rimperio":
        raise BackupError("Nur Sicherungen von RIMPERIO selbst lassen sich hier zurückspielen.")
    path, _ = await fetch(db, run, decrypt=False)
    try:
        with open(path, "rb") as src:
            info = await backupintake.take(db, src, passphrase=await passphrase_for(db, job) if run.encrypted else "")
    finally:
        path.unlink(missing_ok=True)
    return info["name"]


# =============================================================================
# Ein Auftrag je System: Auftraege derselben Quelle zusammenfuehren
# =============================================================================
# Bis 0.47 entstand je Ort ein eigener Auftrag ("FRITZ!Box → NAS", "FRITZ!Box →
# HiDrive" …). Ab 0.48 hat ein Auftrag beliebig viele Orte. Gleiche Auftraege
# (gleiche Quelle, gleicher Zeitplan, gleiche Aufbewahrung und Verschluesselung)
# fuehrt RIMPERIO selbst zusammen; die uebrigen auf Knopfdruck.
def system_key(job: Any) -> Optional[str]:
    """Welches System ein Auftrag sichert (gleich = dasselbe System); None = nicht zusammenfuehrbar."""
    src = getattr(job, "source", None) or {}
    kind = getattr(job, "kind", "")
    tenant = getattr(job, "tenant_id", None) or 0
    if kind == "fritz_config" and src.get("fritz_id"):
        key = f"fritz:{src['fritz_id']}"
    elif kind == "nas_config" and src.get("nas_id"):
        key = f"nas:{src['nas_id']}"
    elif kind == "mdm_device" and src.get("device_id"):
        key = f"mdm:{src['device_id']}"
    elif kind == "files" and src.get("agent_uid"):
        key = "files:" + str(src["agent_uid"]) + ":" + "|".join(sorted(str(p) for p in src.get("paths") or []))
    elif kind == "pve" and src.get("host_id") and src.get("vmid"):
        key = f"pve:{src['host_id']}:{int(src['vmid'])}"
    elif kind == "rimperio":
        key = "rimperio:" + ",".join(sorted(src.get("scopes") or []))
    else:
        return None                                 # Hyper Backup: Ziel regelt das NAS
    return f"{tenant}/{key}"


def _norm_schedule(s: dict) -> dict:
    s = dict(s or {})
    typ = s.get("type") or "daily"
    out = {"type": typ, "tz": s.get("tz") or "Europe/Berlin"}
    if typ in ("daily", "weekly"):
        out["time"] = s.get("time") or "02:30"
    if typ == "weekly":
        out["days"] = sorted(s.get("days") or [6])
    if typ == "hourly":
        out["every_hours"] = int(s.get("every_hours") or 6)
    return out


def settings_key(job: Any) -> str:
    """Alles ausser Name, Notiz und Orten - gleich = verlustfrei zusammenfuehrbar."""
    src = dict(job.source or {})
    if job.kind == "files":
        src["paths"] = sorted(src.get("paths") or [])
        src["excludes"] = sorted(src.get("excludes") or [])
    if job.kind == "rimperio":
        src["scopes"] = sorted(src.get("scopes") or [])
    src.pop("task_name", None)
    return json.dumps({"kind": job.kind, "source": src, "encrypt": bool(job.encrypt), "key": job.key_secret_id,
                       "schedule": _norm_schedule(job.schedule), "retention": policy_for(job),
                       "max_age": int(job.max_age_hours or 0), "enabled": bool(job.enabled)},
                      sort_keys=True, default=str)


def base_name(name: str) -> str:
    """„FRITZ!Box – Konfiguration → HiDrive“ -> „FRITZ!Box – Konfiguration“."""
    import re
    return re.sub(r"\s+→\s+[^→]+$", "", name or "").strip() or (name or "")


async def merge_jobs(db: AsyncSession, keep: BackupJob, others: List[BackupJob], actor: str = "system") -> BackupJob:
    """``others`` in ``keep`` aufgehen lassen: Orte vereinen, Verlauf uebernehmen, ``others`` entfernen.
    Einstellungen (Zeitplan, Aufbewahrung, Schluessel) bleiben die von ``keep``. Die Dateien am Ort
    bleiben, wo sie sind - jeder Lauf kennt seinen Ordner."""
    others = [o for o in others if o.id != keep.id]
    if not others:
        return keep
    for o in [keep, *others]:
        if running(o.id):
            raise BackupError(f"„{o.name}“ läuft gerade – bitte danach zusammenführen.")
        if o.kind != keep.kind or system_key(o) != system_key(keep):
            raise BackupError(f"„{o.name}“ sichert ein anderes System.")
    ids = job_target_ids(keep)
    for o in others:
        ids += [t for t in job_target_ids(o) if t not in ids]
    names = [keep.name] + [o.name for o in others]
    for o in others:
        runs = (await db.execute(select(BackupRun).where(BackupRun.job_id == o.id))).scalars().all()
        for r in runs:
            if r.status not in ("deleted",) and r.file_name and not (r.detail or {}).get("sub"):
                r.detail = {**(r.detail or {}), "sub": _sub(o)}       # Ordner am Ort merken
            r.target_id = run_target_id(r) or (o.target_id if r.file_name else None)
            r.job_id = keep.id
            _log(r, f"Aus Auftrag „{o.name}“ übernommen (zusammengeführt).")
        for col in ("last_ok_at", "last_run_at"):
            mine, theirs = getattr(keep, col), getattr(o, col)
            if theirs and (not mine or theirs > mine):
                setattr(keep, col, theirs)
        notes = [n for n in (keep.note, o.note) if n]
        keep.note = " · ".join(dict.fromkeys(notes))[:2000]
    await db.flush()
    for o in others:
        await db.delete(o)
    set_targets(keep, ids)
    keep.name = base_name(keep.name)[:128]
    await db.commit()
    journal.fire(category="backup", event="backup.job.merged", actor=actor,
                 message=f"Backup-Aufträge zusammengeführt: {', '.join(f'„{n}“' for n in names)} → „{keep.name}“ "
                         f"mit {len(ids)} Ort(en).", detail={"job_id": keep.id, "merged": [o.id for o in others]})
    return keep


async def merge_duplicates(db: AsyncSession, only: Optional[List[int]] = None) -> List[int]:
    """Gleiche Auftraege desselben Systems zusammenfuehren (nur verlustfrei: gleiche Einstellungen).
    ``only``: nur Gruppen, in denen einer dieser Auftraege steckt. Ergebnis: Ids der verbliebenen."""
    jobs = (await db.execute(select(BackupJob).order_by(BackupJob.id))).scalars().all()
    groups: Dict[Tuple[str, str], List[BackupJob]] = {}
    for j in jobs:
        key = system_key(j)
        if key is None or not job_target_ids(j):
            continue
        groups.setdefault((key, settings_key(j)), []).append(j)
    kept = []
    for group in groups.values():
        if len(group) < 2 or (only and not any(j.id in only for j in group)):
            continue
        if any(running(j.id) for j in group):
            continue
        try:
            await merge_jobs(db, group[0], group[1:])
            kept.append(group[0].id)
        except BackupError as exc:                                  # defensiv
            logger.info("Aufträge nicht zusammengeführt: %s", exc)
            await db.rollback()
    return kept


# =============================================================================
# Takt
# =============================================================================
_overdue_sent: set = set()


async def tick() -> None:
    from . import alerts
    from .database import async_session
    async with async_session() as db:
        await check_waiting(db)
        if not await vault.paused(db):
            await resume_paused(db)
        now = datetime.utcnow()
        jobs = (await db.execute(select(BackupJob).where(BackupJob.enabled.is_(True)))).scalars().all()
        # Tresor gesperrt (unlock_on_boot nach Neustart): geplante Laeufe warten.
        # next_run_at bleibt stehen - nach dem Entsperren laufen sie sofort nach.
        hold = await vault.paused(db)
        for job in jobs:
            typ = (job.schedule or {}).get("type") or "daily"
            # "taeglich" liegt nie mehr als einen Tag voraus. Weiter weg = Termin
            # aus der Zeit vor 0.21.4 (Wochentage galten auch bei "daily").
            stale = typ == "daily" and job.next_run_at is not None and job.next_run_at - now > timedelta(hours=25)
            if (job.next_run_at is None or stale) and typ != "manual":
                job.next_run_at = next_run(job.schedule or {}, now)
                await db.commit()
            if not hold and job.next_run_at and job.next_run_at <= now and not running(job.id):
                try:
                    await start(job.id, "Zeitplan", trigger="schedule")
                except BackupError as exc:
                    logger.info("Auftrag %s nicht gestartet: %s", job.name, exc)
                    job.next_run_at = next_run(job.schedule or {}, now)
                    await db.commit()
            exp = expected_hours(job)
            overdue = bool(exp and job.created_at and (now - job.created_at).total_seconds() > exp * 3600
                           and (not job.last_ok_at or (now - job.last_ok_at).total_seconds() > exp * 3600))
            if overdue and job.id not in _overdue_sent:
                # Einmal melden, bis wieder eine Sicherung klappt - nicht stuendlich.
                _overdue_sent.add(job.id)
                await alerts.dispatch(
                    "backup_overdue", f"RIMPERIO: Sicherung „{job.name}“ überfällig",
                    f"Letzte erfolgreiche Sicherung: {_iso(job.last_ok_at) or 'noch nie'}",
                    level="warning", key=f"backup-over:{job.id}", detail={"link": "/backups/jobs"})
            elif not overdue:
                _overdue_sent.discard(job.id)


async def ensure_schema() -> None:
    from . import schema
    from .database import Base, engine
    from .models import BACKUP_TABLES, VAULT_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=VAULT_TABLES + BACKUP_TABLES))
            await vault.upgrade_schema(conn)
            await schema.add_columns(conn, "backup_targets", ("options JSON",))
            # 0.48.0: ein Auftrag je System mit mehreren Orten; je Ort ein Lauf
            await schema.add_columns(conn, "backup_jobs", ("retention JSON", "target_ids JSON"))
            await schema.add_columns(conn, "backup_runs", ("target_id INTEGER", "batch_id INTEGER"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_backup_runs_target_id ON backup_runs (target_id)"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_backup_runs_batch_id ON backup_runs (batch_id)"))
        logger.info("Backup-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("Backup-Schema nicht angelegt: %s", exc)
    # Laeufe, die beim letzten Herunterfahren mitten drin waren, sind verloren.
    try:
        from .database import async_session
        async with async_session() as db:
            rows = (await db.execute(select(BackupRun).where(BackupRun.status == "running"))).scalars().all()
            for r in rows:
                staged = (r.detail or {}).get("staged")
                if staged and Path(staged).exists():
                    # Teil-Uebertragung: die Datei liegt bereit, es geht beim naechsten Takt weiter.
                    r.status = "paused"
                    _log(r, "RIMPERIO wurde neu gestartet – die Übertragung geht an der Stelle weiter.")
                    continue
                r.status, r.error, r.finished_at = "error", "Abgebrochen (RIMPERIO wurde neu gestartet).", datetime.utcnow()
            await db.commit()
    except Exception:                                               # defensiv
        pass
    # 0.48.0: gleiche Auftraege je Ort zu einem Auftrag mit mehreren Orten
    try:
        from .database import async_session
        async with async_session() as db:
            merged = await merge_duplicates(db)
            if merged:
                logger.info("Backup: %s Auftrag/Aufträge mit mehreren Orten zusammengeführt", len(merged))
    except Exception as exc:                                        # defensiv
        logger.warning("Backup-Aufträge nicht zusammengeführt: %s", exc)


_pruned_day: Optional[str] = None


async def daily_prune(now: Optional[datetime] = None) -> Optional[int]:
    """Einmal am Tag (ab 5 Uhr Europe/Berlin) die Aufbewahrung aller Auftraege und der
    Sicherungen von RIMPERIO selbst anwenden. Sonst griffen Hoechstalter und Speichergrenze
    nur, wenn ein Auftrag gerade erfolgreich lief."""
    global _pruned_day
    from zoneinfo import ZoneInfo
    from . import backup as backup_module
    from .database import async_session
    local = (now or datetime.utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("Europe/Berlin"))
    day = local.date().isoformat()
    if _pruned_day == day or local.hour < 5:
        return None
    _pruned_day = day
    removed = 0
    async with async_session() as db:
        if not await vault.paused(db):              # gesperrter Tresor: keine Zugaenge zu den Orten
            removed += await prune_all(db)
        try:
            removed += await backup_module.prune_auto(db)
        except Exception as exc:                                    # defensiv
            logger.warning("Aufbewahrung der Server-Sicherungen: %s", exc)
        try:
            from . import backupintake
            await backupintake.seal_waiting(db)
        except Exception as exc:                                    # defensiv
            logger.warning("Eingang der Server-Sicherungen: %s", exc)
    return removed


async def loop() -> None:
    await asyncio.sleep(60)
    while True:
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.error("Backup-Takt: %s", exc)
        try:
            await daily_prune()
        except Exception as exc:                                    # defensiv
            logger.error("Aufbewahrung: %s", exc)
        await asyncio.sleep(60)
