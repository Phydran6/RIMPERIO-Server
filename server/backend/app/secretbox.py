# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Geheimnisse lokal verschluesselt ablegen (AES-256-GCM)
# ==============================================================================
"""
Ein kleiner Tresor fuer Geheimnisse, die RIMPERIO selbst behalten muss.

Wofuer: Der Zugang zu Vaultwarden (Master-Passwort, API-Schluessel) kann nicht
in Vaultwarden selbst liegen - irgendwo muss der erste Schluessel wohnen. Und
solange kein Vaultwarden angebunden ist, liegen NAS-Anmeldungen, Backup-
Passwoerter und Zugaenge zu Sicherungszielen hier. Nie im Klartext in der
Datenbank.

Schluessel (in dieser Reihenfolge, der erste vorhandene gilt):

1. Datei aus ``RIMPERIO_SECRET_KEY_FILE`` - Standard im Compose-Stack:
   ``/run/rimperio-secrets/secret_key``, auf dem Host ``<install>/secrets/
   secret_key`` (Rechte 0600). Liegt AUSSERHALB des Volumes ``app_data`` und
   damit auch ausserhalb jeder RIMPERIO-Sicherung.
2. Umgebungsvariable ``RIMPERIO_SECRET_KEY`` (beliebiger Text, mindestens 32
   Zeichen).
3. Altbestand: Datei ``<DATA_DIR>/secret.key`` im Volume ``app_data``. Wird nur
   noch benutzt (und nur dann neu angelegt), wenn weder 1. noch 2. vorhanden
   ist - mit Warnung im Protokoll. Wer das Volume hat, hat damit auch den
   Schluessel.

Ist ein externer Schluessel (1./2.) gesetzt und liegt daneben noch die alte
``secret.key``, bleibt diese als *Altschluessel* lesbar: ``reencrypt_all()``
schreibt beim Start alles auf den neuen Schluessel um. Danach kann die alte
Datei ueber System -> Vaultwarden ("Altschluessel entfernen") weg.

Es gibt KEINEN stillen Rueckfall mehr auf ein aus ``JWT_SECRET`` abgeleitetes
Geheimnis: ist kein Schluessel da und keiner anlegbar, bricht ``encrypt`` /
``decrypt`` mit ``SecretBoxError`` ab.

Ein Chiffrat sieht so aus: ``sb1:<base64(nonce|ciphertext|tag)>``. Werte ohne
dieses Praefix sind Altbestand im Klartext: ``reencrypt_all()`` verschluesselt
sie beim Start. Bis dahin liefert ``decrypt`` sie mit Warnung aus; mit
``RIMPERIO_SECRETBOX_STRICT=true`` werden sie abgelehnt.

Wichtig: Der externe Schluessel gehoert NICHT in die RIMPERIO-Sicherung und muss
separat aufbewahrt werden (Passwortmanager, Tresor-Ausdruck). Ohne ihn sind die
lokal abgelegten Geheimnisse einer Sicherung nicht mehr lesbar.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import secrets
from pathlib import Path
from typing import List, Optional, Tuple

logger = logging.getLogger("rimperio.secretbox")

PREFIX = "sb1:"
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data"))
KEY_FILE = DATA_DIR / "secret.key"          # Altbestand im Volume
_KDF_LABEL = b"rimperio-secretbox|"

_key: Optional[bytes] = None
_legacy: List[bytes] = []
_source: str = ""
_plain_warned = False


class SecretBoxError(Exception):
    """Entschluesseln ging nicht (falscher Schluessel, beschaedigt, kein Schluessel)."""


def _derive(raw: bytes) -> bytes:
    return hashlib.sha256(_KDF_LABEL + raw).digest()


def _external_file() -> Tuple[Optional[bytes], str]:
    path = os.getenv("RIMPERIO_SECRET_KEY_FILE", "").strip()
    if not path:
        return None, ""
    try:
        raw = Path(path).read_bytes().strip()
    except FileNotFoundError:
        logger.warning("RIMPERIO_SECRET_KEY_FILE=%s gibt es nicht - Schlüssel fehlt außerhalb des Volumes.", path)
        return None, path
    except OSError as exc:
        raise SecretBoxError(f"Schlüsseldatei {path} nicht lesbar: {exc}") from exc
    if not raw:
        logger.warning("Schlüsseldatei %s ist leer - wird ignoriert.", path)
        return None, path
    if len(raw) < 32:
        logger.warning("Schlüsseldatei %s enthält weniger als 32 Zeichen - bitte verlängern.", path)
    return _derive(raw), path


def _external_env() -> Optional[bytes]:
    env = os.getenv("RIMPERIO_SECRET_KEY", "").strip()
    if not env:
        return None
    if len(env) < 32:
        logger.warning("RIMPERIO_SECRET_KEY ist kürzer als 32 Zeichen - bitte verlängern.")
    return _derive(env.encode("utf-8"))


def _volume_key(create: bool) -> Optional[bytes]:
    """Alter Schluessel im Datenverzeichnis. Legt ihn nur an, wenn create=True."""
    try:
        raw = KEY_FILE.read_bytes()
        if len(raw) >= 32:
            return raw[:32]
        logger.error("Schlüsseldatei %s ist zu kurz - wird ignoriert.", KEY_FILE)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.error("Schlüsseldatei %s nicht lesbar: %s", KEY_FILE, exc)
    if not create:
        return None
    raw = secrets.token_bytes(32)
    try:
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(KEY_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        logger.warning("Neuer Schlüssel für lokale Geheimnisse im Datenverzeichnis angelegt (%s). "
                       "Besser: RIMPERIO_SECRET_KEY_FILE außerhalb des Volumes setzen.", KEY_FILE)
        return raw
    except FileExistsError:
        # Ein anderer Prozess war schneller - dessen Schluessel gilt.
        return KEY_FILE.read_bytes()[:32]
    except OSError as exc:
        # Frueher: stiller Rueckfall auf sha256(JWT_SECRET). Das hiess: wer das
        # JWT-Geheimnis kennt, liest alle Zugaenge - unbemerkt. Jetzt: Abbruch.
        raise SecretBoxError(f"Kein Schlüssel für lokale Geheimnisse verfügbar ({exc}) – "
                             "RIMPERIO_SECRET_KEY_FILE oder RIMPERIO_SECRET_KEY setzen.") from exc


def _jwt_legacy() -> Optional[bytes]:
    try:
        from .config import settings
        secret = (settings.jwt_secret or "").encode("utf-8")
    except Exception:                                               # defensiv
        return None
    return hashlib.sha256(b"rimperio-secretbox|jwt|" + secret).digest() if secret else None


def _load_key() -> bytes:
    global _key, _legacy, _source
    if _key is not None:
        return _key
    legacy: List[bytes] = []
    key, path = _external_file()
    source = f"file:{path}" if key else ""
    env_key = _external_env()
    if key is None and env_key is not None:
        key, source = env_key, "env"
    elif key is not None and env_key is not None and env_key != key:
        legacy.append(env_key)          # Wechsel Umgebungsvariable -> Datei
    if key is None:
        key = _volume_key(create=True)
        source = "volume"
        logger.warning("Lokale Geheimnisse nutzen den Schlüssel im Volume (%s). Wer das Volume oder eine alte "
                       "Sicherung hat, kann sie lesen - RIMPERIO_SECRET_KEY_FILE setzen.", KEY_FILE)
    else:
        old = _volume_key(create=False)
        if old is not None and old != key:
            legacy.append(old)
    # Frueherer stiller Rueckfall (sha256 aus JWT_SECRET): nur noch LESEN, damit
    # solche Werte einmal umgeschluesselt werden koennen. Verschluesselt wird
    # damit nie wieder.
    jwt = _jwt_legacy()
    if jwt is not None and jwt != key:
        legacy.append(jwt)
    _key, _legacy, _source = key, legacy, source
    return _key


def reset_cache() -> None:
    """Schluessel neu einlesen (nach Zurueckspielen, Schluesselwechsel, in Tests)."""
    global _key, _legacy, _source
    _key, _legacy, _source = None, [], ""


def status() -> dict:
    """Woher kommt der Schluessel? Fuer Oberflaeche und Protokoll."""
    try:
        _load_key()
    except SecretBoxError as exc:
        return {"source": "none", "external": False, "legacy_keys": 0, "legacy_file": KEY_FILE.is_file(),
                "error": str(exc)}
    return {"source": _source, "external": _source != "volume", "legacy_keys": len(_legacy),
            "legacy_file": KEY_FILE.is_file() and _source != "volume"}


def is_encrypted(value: Optional[str]) -> bool:
    return bool(value) and str(value).startswith(PREFIX)


def encrypt(plain: Optional[str]) -> str:
    """Leerer Wert bleibt leer (\"nicht gesetzt\" soll erkennbar bleiben)."""
    if not plain:
        return ""
    if is_encrypted(plain):
        return plain
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = secrets.token_bytes(12)
    ct = AESGCM(_load_key()).encrypt(nonce, plain.encode("utf-8"), b"rimperio")
    return PREFIX + base64.b64encode(nonce + ct).decode("ascii")


def _strict() -> bool:
    return os.getenv("RIMPERIO_SECRETBOX_STRICT", "").strip().lower() in ("1", "true", "yes", "ja")


def _open(value: str) -> Tuple[str, bool]:
    """(Klartext, mit_aktuellem_Schluessel). Wirft SecretBoxError."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        raw = base64.b64decode(value[len(PREFIX):])
    except ValueError as exc:
        raise SecretBoxError("Lokales Geheimnis beschädigt.") from exc
    for i, key in enumerate([_load_key(), *_legacy]):
        try:
            return AESGCM(key).decrypt(raw[:12], raw[12:], b"rimperio").decode("utf-8"), i == 0
        except (InvalidTag, ValueError):
            continue
    raise SecretBoxError("Lokales Geheimnis nicht lesbar – Schlüssel fehlt oder wurde ausgetauscht "
                         "(RIMPERIO_SECRET_KEY_FILE / secret.key prüfen und hinterlegen).")


def decrypt(value: Optional[str]) -> str:
    global _plain_warned
    if not value:
        return ""
    if not is_encrypted(value):
        if _strict():
            raise SecretBoxError("Unverschlüsselter Altbestand wird abgelehnt (RIMPERIO_SECRETBOX_STRICT).")
        if not _plain_warned:
            _plain_warned = True
            logger.warning("Unverschlüsselter Altbestand gelesen - wird beim nächsten Start verschlüsselt.")
        return value
    return _open(value)[0]


def needs_rewrap(value: Optional[str]) -> bool:
    """Klartext oder nur mit Altschluessel lesbar? Wirft SecretBoxError, wenn unlesbar."""
    if not value:
        return False
    if not is_encrypted(value):
        return True
    return not _open(value)[1]


def rewrap(value: Optional[str]) -> str:
    """Mit dem aktuellen Schluessel neu verschluesseln (Klartext/Altschluessel -> aktuell)."""
    if not value:
        return ""
    plain = value if not is_encrypted(value) else _open(value)[0]
    return encrypt(plain)


def retire_legacy_file() -> bool:
    """Alte secret.key aus dem Volume entfernen - nur wenn ein externer Schluessel gilt."""
    _load_key()
    if _source == "volume":
        raise SecretBoxError("Es gilt noch der Schlüssel im Volume – erst RIMPERIO_SECRET_KEY_FILE einrichten.")
    if not KEY_FILE.is_file():
        return False
    KEY_FILE.unlink()
    reset_cache()
    logger.warning("Alter Schlüssel %s entfernt.", KEY_FILE)
    return True
