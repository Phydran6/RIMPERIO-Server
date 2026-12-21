# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Terminal im Browser ueber SSH als normaler Benutzer
#               (kurzlebige Zertifikate vom Host-Helfer, kein Schluessel auf Platte)
# ==============================================================================
"""
Das Terminal auf dem RIMPERIO-Server (seit 0.48, Stufe 3 des Sicherheitsumbaus).

Ablauf einer Sitzung:

1. Das Backend erzeugt ein Ed25519-Schluesselpaar - nur im Speicher.
2. Der Host-Helfer (``terminal.cert``) unterschreibt den oeffentlichen
   Schluessel: ein SSH-Zertifikat, drei Minuten gueltig, nur fuer das
   Terminal-Konto, ohne Weiterleitungen, nur aus den Docker-Netzen. Welches
   Konto das ist, steht auf dem Host (``TERMINAL_USER``), nicht hier.
3. Das Backend meldet sich per SSH an (paramiko) und prueft den Schluessel
   des Servers gegen die Liste, die der Host-Helfer mitschickt.

root gibt es danach nur ueber ``sudo`` mit dem Passwort des Kontos (auf
Wunsch zusaetzlich mit einem Code aus einer Authenticator-App). Wer das
Backend uebernimmt, bekommt also hoechstens eine Shell ohne Rechte.

Warum nicht guacd: dessen SSH (libssh2) kann keine OpenSSH-Zertifikate.
Das Ergebnis ist dasselbe - eine SSH-Sitzung als normaler Benutzer ohne
gespeicherten Schluessel.
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import socket
import time
from typing import Any, Dict, List, Optional, Tuple

from . import hostd

logger = logging.getLogger("rimperio.hostterm")

# Der Host aus Sicht des Containers (docker-compose.yml: extra_hosts host-gateway).
HOST_GATEWAY = os.getenv("RIMPERIO_TERMINAL_HOST", "host.docker.internal")
CONNECT_TIMEOUT = float(os.getenv("RIMPERIO_TERMINAL_TIMEOUT", "10"))

_status_cache: Tuple[float, Optional[dict]] = (0.0, None)
STATUS_TTL = 20.0


class TerminalError(RuntimeError):
    """Das Terminal ist nicht moeglich (Grund fuer die Oberflaeche)."""


# =============================================================================
# Stand
# =============================================================================
async def status(force: bool = False) -> dict:
    """Stand von Konto, sshd und zweitem Faktor (vom Host-Helfer)."""
    global _status_cache
    at, cached = _status_cache
    if cached is not None and not force and time.monotonic() - at < STATUS_TTL:
        return cached
    if not hostd.available():
        result = {"available": False, "problem": hostd.UNAVAILABLE}
    else:
        try:
            result = await hostd.call("terminal.status", timeout=20)
        except hostd.HostdError as exc:
            text = str(exc)
            if "unbekannte Aktion" in text:
                text = ("Der Host-Helfer ist älter als dieses Backend und kennt das Terminal "
                        "noch nicht - er wird beim nächsten Update erneuert.")
            result = {"available": False, "problem": text}
    if not isinstance(result, dict):
        result = {"available": False, "problem": "Unerwartete Antwort des Host-Helfers"}
    _status_cache = (time.monotonic(), result)
    return result


def forget_status() -> None:
    global _status_cache
    _status_cache = (0.0, None)


# =============================================================================
# Schluessel und Zertifikat
# =============================================================================
def new_key():
    """(paramiko-Schluessel, oeffentlicher Schluessel im OpenSSH-Format)."""
    import paramiko
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private = Ed25519PrivateKey.generate()
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption()).decode()
    public = private.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                               serialization.PublicFormat.OpenSSH).decode()
    return paramiko.Ed25519Key.from_private_key(io.StringIO(pem)), public


def _pinned_policy(host_keys: List[str]):
    """Nimmt nur die Schluessel an, die der Host-Helfer vom Server gelesen hat."""
    import paramiko

    allowed = set()
    for line in host_keys or []:
        parts = line.split()
        if len(parts) >= 2:
            allowed.add((parts[0], parts[1]))

    class Pinned(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self, client, hostname, key):
            if (key.get_name(), key.get_base64()) not in allowed:
                raise paramiko.SSHException(
                    "Der SSH-Schlüssel des Servers passt nicht zu dem, was der Host-Helfer "
                    "gemeldet hat - Verbindung abgebrochen.")

    return Pinned()


def _target(info: dict) -> Tuple[str, int]:
    host = info.get("host") or "host-gateway"
    if host == "host-gateway":
        host = HOST_GATEWAY
    return host, int(info.get("port") or 22)


async def issue(actor: str) -> Tuple[Any, dict]:
    """Schluessel erzeugen und unterschreiben lassen -> (pkey, Antwort)."""
    pkey, public = new_key()
    try:
        info = await hostd.call("terminal.cert", timeout=20, public_key=public,
                                actor=(actor or "")[:80])
    except hostd.HostdError as exc:
        forget_status()
        raise TerminalError(str(exc)) from exc
    if not isinstance(info, dict) or not info.get("certificate"):
        raise TerminalError("Der Host-Helfer hat kein Zertifikat geliefert.")
    pkey.load_certificate(info["certificate"])
    return pkey, info


def _connect_blocking(pkey, info: dict):
    import paramiko

    host, port = _target(info)
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(_pinned_policy(info.get("host_keys") or []))
    try:
        client.connect(host, port=port, username=info.get("user"), pkey=pkey,
                       look_for_keys=False, allow_agent=False, timeout=CONNECT_TIMEOUT,
                       banner_timeout=CONNECT_TIMEOUT, auth_timeout=CONNECT_TIMEOUT)
    except paramiko.AuthenticationException as exc:
        client.close()
        raise TerminalError(f"Anmeldung als {info.get('user')} abgelehnt ({exc}). Vertraut sshd "
                            "der RIMPERIO-Zertifizierungsstelle? Auf dem Server: sudo "
                            "/usr/local/lib/rimperio/rimperio-hostd ssh-setup") from exc
    except (OSError, socket.timeout, paramiko.SSHException) as exc:
        client.close()
        raise TerminalError(f"Keine SSH-Verbindung zu {host}:{port}: {exc}") from exc
    return client


async def connect(actor: str):
    """Angemeldeter paramiko-Client fuer eine neue Sitzung -> (client, info)."""
    pkey, info = await issue(actor)
    loop = asyncio.get_running_loop()
    client = await loop.run_in_executor(None, _connect_blocking, pkey, info)
    return client, info


async def probe(actor: str) -> Tuple[bool, str]:
    """Kommt ein neues Zertifikat herein? (Vor und nach der Haertung.)"""
    try:
        client, info = await connect(actor)
    except TerminalError as exc:
        return False, str(exc)

    def run() -> Tuple[bool, str]:
        try:
            _, stdout, _ = client.exec_command("id -un", timeout=CONNECT_TIMEOUT)
            name = stdout.read().decode("utf-8", "replace").strip()
            return name == info.get("user"), name
        finally:
            client.close()

    try:
        return await asyncio.get_running_loop().run_in_executor(None, run)
    except Exception as exc:                                        # defensiv
        return False, str(exc)


# =============================================================================
# Sitzung (fuer shell.py)
# =============================================================================
class SshChannel:
    """Eine interaktive Shell ueber SSH - dieselbe Schnittstelle wie das PTY."""

    def __init__(self, client, channel, user: str):
        self.client = client
        self.channel = channel
        self.user = user

    @classmethod
    async def open(cls, actor: str, rows: int, cols: int) -> "SshChannel":
        client, info = await connect(actor)

        def shell():
            chan = client.invoke_shell(term="xterm-256color", width=cols, height=rows)
            chan.settimeout(5.0)   # gelesen wird nur, was schon da ist
            return chan

        try:
            channel = await asyncio.get_running_loop().run_in_executor(None, shell)
        except Exception as exc:
            client.close()
            raise TerminalError(f"Shell nicht geöffnet: {exc}") from exc
        return cls(client, channel, info.get("user") or "")

    def write(self, data: bytes) -> None:
        self.channel.sendall(data)

    def resize(self, rows: int, cols: int) -> None:
        try:
            self.channel.resize_pty(width=cols, height=rows)
        except Exception:                                           # defensiv
            pass

    def read(self, size: int) -> Optional[bytes]:
        """b'' = gerade nichts da, None = Sitzung zu Ende."""
        if self.channel.recv_ready():
            data = self.channel.recv(size)
            return data if data else None
        if self.channel.recv_stderr_ready():
            return self.channel.recv_stderr(size) or b""
        if self.channel.closed or self.channel.exit_status_ready() or self.channel.eof_received:
            return None
        return b""

    def close(self) -> None:
        for thing in (self.channel, self.client):
            try:
                thing.close()
            except Exception:                                       # defensiv
                pass


# =============================================================================
# Einstellungen (Haertung, zweiter Faktor)
# =============================================================================
async def harden(mode: str, actor: str, confirm: bool = False) -> dict:
    """SSH haerten (strict) oder zuruecknehmen (default).

    Wie man es von Hand machen sollte: erst pruefen, dass der Weg ueber
    Zertifikate geht, dann umstellen, dann mit einer *neuen* Verbindung
    pruefen - und klappt die nicht, sofort zuruecknehmen. Offene Sitzungen
    bleiben beim Neuladen von sshd bestehen.
    """
    if mode not in ("strict", "default"):
        raise TerminalError("Modus: strict oder default")
    if mode == "strict":
        ok, detail = await probe(actor)
        if not ok:
            raise TerminalError(f"Vorher-Probe fehlgeschlagen, nichts geändert: {detail}")
    try:
        result = await hostd.call("terminal.harden", timeout=60, mode=mode, confirm=bool(confirm))
    except hostd.HostdError as exc:
        raise TerminalError(str(exc)) from exc
    finally:
        forget_status()
    if mode == "strict":
        ok, detail = await probe(actor)
        if not ok:
            try:
                await hostd.call("terminal.harden", timeout=60, mode="default")
            except hostd.HostdError as exc:
                logger.error("Haertung nicht zurueckgenommen: %s", exc)
            raise TerminalError(f"Nach der Härtung kam keine neue Verbindung zustande - "
                                f"zurückgenommen: {detail}")
    return result if isinstance(result, dict) else {}


async def totp_setup() -> dict:
    try:
        result = await hostd.call("totp.setup", timeout=360)
    except hostd.HostdError as exc:
        raise TerminalError(str(exc)) from exc
    finally:
        forget_status()
    return result if isinstance(result, dict) else {}


async def totp_set(enable: bool, code: str) -> dict:
    try:
        result = await hostd.call("totp.confirm" if enable else "totp.disable", timeout=20, code=code)
    except hostd.HostdError as exc:
        raise TerminalError(str(exc)) from exc
    finally:
        forget_status()
    return result if isinstance(result, dict) else {}


def public_status(info: Dict[str, Any]) -> dict:
    """Was die Oberflaeche ueber Konto, sshd und TOTP zeigt."""
    account = info.get("account") or {}
    sshd = info.get("sshd") or {}
    totp = info.get("totp") or {}
    return {
        "user": account.get("user") or "",
        "sudo": account.get("sudo") or "",
        "password": account.get("password") or "",
        "sshd": {k: sshd.get(k) for k in ("password_authentication", "permit_root_login",
                                          "kbd_interactive", "hardened", "strict", "error")
                 if k in sshd},
        "totp": {"enabled": bool(totp.get("enabled")), "pending": bool(totp.get("pending")),
                 "module": bool(totp.get("module"))},
        "problem": info.get("problem") or "",
    }
