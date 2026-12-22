# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.10.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Wiederherstellungsschluessel ablegen (Assistent,
#               Stufe 5b): je Teil ein Ort - ein Backup-Ort (SharePoint,
#               OneDrive, Google Drive, Dropbox, S3, SMB, SFTP, WebDAV,
#               HiDrive, FTP), ein privates GitHub-Repository (immer
#               verschluesselt) oder ein rclone-Ziel. Danach zuruecklesen und
#               vergleichen; der Host-Helfer merkt sich nur den Ort.
# ==============================================================================
"""
Ein Teil des Wiederherstellungsschluessels entsperrt OpenBao. Darum:

- RIMPERIO speichert keinen Teil und keinen Zugang, der nur dafuer
  eingegeben wurde (GitHub-Token, rclone-Konfiguration): alles nur fuer diesen
  einen Aufruf. Backup-Orte nutzen ihren gespeicherten Zugang.
- Jede Ablage wird zurueckgelesen und Byte fuer Byte verglichen - erst dann
  gilt der Teil als abgelegt.
- Verschluesselt (Pflicht bei GitHub, sonst wahlweise) im Format von
  ``openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a``: entschluesseln
  geht so ueberall, auch ohne RIMPERIO::

      openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a -in teil.txt.enc
"""

import asyncio
import base64
import binascii
import hashlib
import os
import re
import secrets
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

SUB = "rimperio-recovery"
KDF_ITER = 600_000
GITHUB_API = os.getenv("RIMPERIO_GITHUB_API", "https://api.github.com")
RCLONE_BIN = os.getenv("RIMPERIO_RCLONE_BIN", "rclone")
RE_REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
RE_RCLONE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_. -]{0,62}:[^\n\r\x00]{0,300}$")


# Optionen, mit denen rclone fremde Programme startet, und Ziele auf dem
# Server selbst - beides ist kein Ort fuer einen Teil.
RCLONE_DENY_KEYS = {"ssh", "command", "password_command", "config_password_command", "key_file_pass_command"}
RCLONE_DENY_TYPES = {"local", "alias", "combine", "union", "memory", "chunker", "hasher", "compress", "crypt"}


class ShareError(Exception):
    pass


def check_rclone_config(config: str) -> None:
    for raw in (config or "").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";", "[")):
            continue
        key, _, value = line.partition("=")
        key, value = key.strip().lower(), value.strip().lower()
        if key in RCLONE_DENY_KEYS or key.endswith("_command"):
            raise ShareError(f"rclone: Option {key} ist nicht erlaubt (startet ein Programm).")
        if key == "type" and value in RCLONE_DENY_TYPES:
            raise ShareError(f"rclone: Art {value} geht nicht – der Teil muss an einen anderen Ort.")


# =============================================================================
# Teil, Kennung, Text
# =============================================================================
def normalize(share: str) -> str:
    return re.sub(r"[\s-]", "", share or "")


def share_id(share: str) -> str:
    """Wie hostd.ShareID: sha256 der Bytes, erste 8 Hex-Zeichen."""
    try:
        raw = base64.b64decode(normalize(share), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ShareError("Das ist kein Teil eines Wiederherstellungsschlüssels.") from exc
    if len(raw) not in (32, 33):
        raise ShareError("Das ist kein Teil eines Wiederherstellungsschlüssels.")
    return hashlib.sha256(raw).hexdigest()[:8]


def _group(s: str) -> str:
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def file_name(server: str, sid: str, encrypted: bool) -> str:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", server or "rimperio").strip("-")[:60] or "rimperio"
    return f"{safe}-openbao-teil-{sid}.txt" + (".enc" if encrypted else "")


def share_text(share: str, sid: str, *, server: str, scheme: str, threshold: int, index: str = "") -> str:
    when = datetime.now().strftime("%Y-%m-%d")
    return (
        "RIMPERIO – Wiederherstellungsschlüssel für OpenBao\n"
        f"Server: {server}\n"
        f"Modell: {scheme} (je {threshold} Teile entsperren)\n"
        f"Teil{(' ' + index) if index else ''}, Kennung {sid}, abgelegt {when}\n\n"
        f"{_group(normalize(share))}\n\n"
        "Entsperren: Oberfläche (Einstellungen → Zugangsdaten → OpenBao, oder die Entsperr-Seite,\n"
        "solange RIMPERIO nicht startet) oder an der Konsole: sudo rimperio-hostd bao-unseal\n"
        "Entsperrt nur OpenBao – kein SSH, kein root.\n"
    )


# =============================================================================
# Verschluesseln wie openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a
# =============================================================================
def _kdf(passphrase: str, salt: bytes) -> tuple:
    km = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, KDF_ITER, 48)
    return km[:32], km[32:]


def encrypt(text: str, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    if len(passphrase or "") < 12:
        raise ShareError("Passphrase: mindestens 12 Zeichen.")
    salt = secrets.token_bytes(8)
    key, iv = _kdf(passphrase, salt)
    pad = padding.PKCS7(128).padder()
    data = pad.update(text.encode("utf-8")) + pad.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    blob = b"Salted__" + salt + enc.update(data) + enc.finalize()
    b64 = base64.b64encode(blob).decode()
    return ("\n".join(b64[i:i + 64] for i in range(0, len(b64), 64)) + "\n").encode()


def decrypt(blob: bytes, passphrase: str) -> str:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    raw = base64.b64decode(b"".join(blob.split()))
    if not raw.startswith(b"Salted__"):
        raise ShareError("kein openssl-Format")
    key, iv = _kdf(passphrase, raw[8:16])
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    data = dec.update(raw[16:]) + dec.finalize()
    unpad = padding.PKCS7(128).unpadder()
    try:
        return (unpad.update(data) + unpad.finalize()).decode("utf-8")
    except ValueError as exc:
        raise ShareError("Passphrase falsch") from exc


def payload(share: str, sid: str, meta: dict, passphrase: str = "") -> tuple:
    """(Dateiname, Inhalt) - verschluesselt, wenn eine Passphrase da ist."""
    text = share_text(share, sid, **meta)
    if passphrase:
        return file_name(meta["server"], sid, True), encrypt(text, passphrase)
    return file_name(meta["server"], sid, False), text.encode("utf-8")


# =============================================================================
# Orte
# =============================================================================
async def to_target(db, target_id: int, share: str, sid: str, meta: dict, passphrase: str = "") -> str:
    """Auf einen Backup-Ort (Unterordner rimperio-recovery), zuruecklesen."""
    from . import backupjobs as bj
    from .models import BackupTarget
    t = await db.get(BackupTarget, target_id)
    if t is None:
        raise ShareError("Backup-Ort nicht gefunden.")
    if t.kind == "local":
        raise ShareError("Dieser Ort liegt auf dem Server selbst – fällt der Server aus, ist der Teil mit weg.")
    if not t.enabled:
        raise ShareError("Der Backup-Ort ist abgeschaltet.")
    name, data = payload(share, sid, meta, passphrase)
    store = await bj.store_for(db, t)
    with tempfile.TemporaryDirectory(prefix="rimperio-rk-") as tmp:
        src, back = Path(tmp) / name, Path(tmp) / (name + ".zurück")
        src.write_bytes(data)
        os.chmod(src, 0o600)
        try:
            await asyncio.to_thread(store.put, src, SUB, name)
            await asyncio.to_thread(store.get, SUB, name, back)
        except Exception as exc:                                    # BackupError, CloudError, OSError
            raise ShareError(f"{t.name}: {exc}") from exc
        if not back.exists() or back.read_bytes() != data:
            raise ShareError(f"{t.name}: zurückgelesen weicht ab – bitte einen anderen Ort nehmen.")
    return f"{store.describe(SUB, name)}{' (verschlüsselt)' if passphrase else ''}"


async def to_github(repo: str, token: str, share: str, sid: str, meta: dict, passphrase: str,
                    transport: Optional[httpx.AsyncBaseTransport] = None) -> str:
    """In ein PRIVATES Repository, immer verschluesselt. Das Token gilt nur
    fuer diesen Aufruf und wird nicht gespeichert."""
    repo = (repo or "").strip()
    if not RE_REPO.match(repo):
        raise ShareError("Repository als besitzer/name angeben.")
    if not passphrase:
        raise ShareError("Für GitHub ist eine Passphrase Pflicht – der Teil liegt dort nur verschlüsselt.")
    name, data = payload(share, sid, meta, passphrase)
    path = f"{SUB}/{name}"
    h = {"Authorization": f"Bearer {token.strip()}", "Accept": "application/vnd.github+json",
         "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "rimperio"}
    async with httpx.AsyncClient(base_url=GITHUB_API, headers=h, timeout=30.0, transport=transport) as c:
        try:
            r = await c.get(f"/repos/{repo}")
            if r.status_code in (401, 403):
                raise ShareError("GitHub: Token ungültig oder ohne Zugriff auf das Repository.")
            if r.status_code == 404:
                raise ShareError("GitHub: Repository nicht gefunden (oder das Token sieht es nicht).")
            r.raise_for_status()
            info = r.json()
            if not info.get("private"):
                raise ShareError("GitHub: Das Repository ist öffentlich – nur private Repositories.")
            if not (info.get("permissions") or {}).get("push", True):
                raise ShareError("GitHub: Das Token darf nicht schreiben (Contents: write nötig).")
            old = await c.get(f"/repos/{repo}/contents/{path}")
            body = {"message": f"RIMPERIO: Wiederherstellungsschlüssel, Teil {sid} (verschlüsselt)",
                    "content": base64.b64encode(data).decode()}
            if old.status_code == 200:
                body["sha"] = old.json().get("sha")
            r = await c.put(f"/repos/{repo}/contents/{path}", json=body)
            if r.status_code not in (200, 201):
                raise ShareError(f"GitHub: Ablegen ging nicht ({r.status_code}: {r.text[:200]})")
            r = await c.get(f"/repos/{repo}/contents/{path}", headers={"Accept": "application/vnd.github.raw"})
        except httpx.HTTPError as exc:
            raise ShareError(f"GitHub: keine Verbindung ({exc})") from exc
        if r.status_code != 200 or r.content != data:
            raise ShareError("GitHub: zurückgelesen weicht ab.")
    return f"GitHub › {repo}/{path} (verschlüsselt)"


async def to_rclone(config: str, dest: str, share: str, sid: str, meta: dict, passphrase: str = "") -> str:
    """Rueckfall fuer alles andere: ein rclone-Ziel ``remote:ordner``. Die
    Konfiguration gilt nur fuer diesen Aufruf (Datei 0600, danach weg)."""
    dest = (dest or "").strip()
    if not RE_RCLONE.match(dest):
        raise ShareError("Ziel als remote:ordner angeben (Name aus der rclone-Konfiguration).")
    if not (config or "").strip() or len(config) > 20000:
        raise ShareError("rclone-Konfiguration fehlt (Abschnitt aus rclone.conf).")
    check_rclone_config(config)
    name, data = payload(share, sid, meta, passphrase)
    remote = dest.rstrip("/") + "/" + name if not dest.endswith(":") else dest + name
    with tempfile.TemporaryDirectory(prefix="rimperio-rk-") as tmp:
        conf, src = Path(tmp) / "rclone.conf", Path(tmp) / name
        conf.write_text(config)
        src.write_bytes(data)
        os.chmod(conf, 0o600)
        os.chmod(src, 0o600)
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": tmp, "RCLONE_CONFIG": str(conf)}

        async def run(*args: str) -> bytes:
            try:
                p = await asyncio.create_subprocess_exec(RCLONE_BIN, "--config", str(conf), *args, env=env,
                                                         stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.PIPE)
            except FileNotFoundError as exc:
                raise ShareError("rclone ist im Backend nicht vorhanden.") from exc
            try:
                out, err = await asyncio.wait_for(p.communicate(), timeout=120)
            except asyncio.TimeoutError as exc:
                p.kill()
                raise ShareError("rclone: Zeitüberschreitung") from exc
            if p.returncode != 0:
                raise ShareError("rclone: " + (err.decode(errors="replace").strip().splitlines() or ["Fehler"])[-1][:300])
            return out

        await run("copyto", str(src), remote)
        back = await run("cat", remote)
    if back != data:
        raise ShareError("rclone: zurückgelesen weicht ab.")
    return f"rclone › {remote}{' (verschlüsselt)' if passphrase else ''}"
