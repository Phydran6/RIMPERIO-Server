# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.13.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Client fuer den Host-Helfer rimperio-hostd
# ==============================================================================
"""
Der einzige Weg des Backends auf den Host (seit 0.46).

Frueher lief das Backend mit privileged + pid:host und fuehrte per nsenter
beliebige Befehle als root auf dem Host aus. Jetzt gibt es dafuer den
Host-Helfer ``rimperio-hostd`` (Go, systemd-Dienst unter dem Konto
``rimperio-ops``). Er kennt nur eine feste Liste benannter Aktionen -
``update.start``, ``compose.run``, ``env.set`` ... - und prueft jeden Wert.
Ein freies "fuehre das hier aus" gibt es nicht.

Erreichbar ist er nur ueber den Unix-Socket in ``/run/rimperio-hostd``, den
docker-compose.yml einhaengt. Die Aktionsliste: ``rimperio-hostd actions`` auf
dem Host oder agent/internal/hostd/actions.go.

Ausweis (seit 0.54): ein kurzlebiges Client-Zertifikat (CN rimperio-backend,
24 h) aus der PKI in OpenBao - mTLS ueber denselben Socket. Hat sich das
Backend einmal so gemeldet, nimmt der Helfer das alte Token nicht mehr an und
loescht dessen Kopie. Ohne Zertifikat gehen dann nur noch ``ping``,
``bao.status`` und ``bao.login`` - damit kommt das Backend an OpenBao und
damit an sein Zertifikat. Ohne OpenBao (oder mit einem aelteren Helfer)
bleibt es beim Token aus ``/run/rimperio/hostd_token``.

Das Zertifikat liegt im Speicher; fuer Nebenprozesse (Skripte im Container)
zusaetzlich in ``/tmp/.rimperio-hostd/client.json`` (tmpfs, 0600). Der
Schluessel ist nur fuer den Moment des Ladens eine eigene Datei.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import ssl
import tempfile
import time
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger("rimperio.hostd")

SOCKET = os.getenv("RIMPERIO_HOSTD_SOCKET", "/run/rimperio-hostd/hostd.sock")
TOKEN_FILE = os.getenv("RIMPERIO_HOSTD_TOKEN_FILE", "/run/rimperio/hostd_token")
# Rueckfall: direkt aus <install>/secrets (0640 root:10020) - so findet ein
# laufendes Backend ein Token, das erst nach seinem Start angelegt wurde.
TOKEN_FALLBACK = os.getenv("RIMPERIO_HOSTD_TOKEN_FALLBACK", "/run/rimperio-secrets/hostd_token")

UNAVAILABLE = ("Der Host-Helfer (rimperio-hostd) ist nicht erreichbar. Er richtet sich bei "
               "Installation und Update von selbst ein; von Hand: "
               "sudo sh <install>/agent/hostd/install-hostd.sh (siehe docs/security/hostd.md). "
               "Ohne ihn läuft RIMPERIO weiter, nur ohne Update, Neustart und Zusatzdienste "
               "aus der Oberfläche.")


# mTLS: Name im Zertifikat des Helfers und des Backends (PKI-Rollen in OpenBao).
SERVER_NAME = "rimperio-hostd"
CLIENT_NAME = "rimperio-backend"
CERT_TTL = "24h"
RENEW_BEFORE = 8 * 3600
RETRY_AFTER = 30          # nach einem Fehlschlag so lange kein neues Zertifikat versuchen
TLS_FILE = os.getenv("RIMPERIO_HOSTD_TLS_FILE", "/tmp/.rimperio-hostd/client.json")
# Gehen ohne Zertifikat (der Weg zum Zertifikat).
BOOTSTRAP = frozenset({"ping", "bao.status", "bao.login", "bao.unseal"})

_tls: Dict[str, Any] = {"ctx": None, "until": 0.0, "serial": "", "server": None, "checked": 0.0,
                        "error": "", "issued": 0, "failed_at": 0.0}
_tls_lock = asyncio.Lock()


class HostdError(RuntimeError):
    """Der Host-Helfer hat abgelehnt oder ist nicht erreichbar."""


def _token() -> str:
    for path in (TOKEN_FILE, TOKEN_FALLBACK):
        try:
            with open(path, encoding="utf-8") as handle:
                value = handle.read().strip()
        except OSError:
            continue
        if value:
            return value
    return ""


def _bao_enabled() -> bool:
    from . import bao  # bao nutzt hostd (bao.login) - erst hier laden
    return bao.enabled()


def available() -> bool:
    """Gibt es den Socket und einen Ausweis (Token oder mTLS ueber OpenBao)?
    Billig - ohne Anfrage."""
    return os.path.exists(SOCKET) and (bool(_token()) or _bao_enabled())


# =============================================================================
# mTLS
# =============================================================================
def _context(cert_pem: str, key_pem: str, ca_pem: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=ca_pem)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    # load_cert_chain braucht eine Datei: nur fuer den Moment des Ladens.
    folder = os.path.dirname(TLS_FILE)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=folder, prefix=".pair-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(cert_pem.strip() + "\n" + key_pem.strip() + "\n")
        ctx.load_cert_chain(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return ctx


def _adopt(data: Dict[str, Any]) -> bool:
    """Zertifikat uebernehmen (aus OpenBao oder der Datei eines anderen Prozesses)."""
    try:
        until = float(data.get("until") or 0)
        if until - time.time() < 60:
            return False
        ctx = _context(data["certificate"], data["private_key"], data["ca"])
    except (KeyError, TypeError, ValueError, ssl.SSLError, OSError) as exc:
        logger.debug("hostd mTLS: Zertifikat nicht nutzbar: %s", exc)
        return False
    _tls.update(ctx=ctx, until=until, serial=str(data.get("serial") or ""), error="")
    return True


def _from_file() -> bool:
    try:
        with open(TLS_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and float(data.get("until") or 0) - time.time() > RENEW_BEFORE and _adopt(data)


def drop_tls() -> None:
    """Ausweis verwerfen - etwa nach dem Zurückspielen des Tresors (andere CA).

    Die Datei nur löschen, wenn sie noch den verworfenen Ausweis trägt (ein
    anderer Prozess kann schon einen neuen abgelegt haben)."""
    serial = _tls["serial"]
    _tls.update(ctx=None, until=0.0, serial="", failed_at=0.0)
    try:
        with open(TLS_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
        if not serial or str(data.get("serial") or "") == serial:
            os.unlink(TLS_FILE)
    except (OSError, ValueError, AttributeError):
        pass


def _to_file(data: Dict[str, Any]) -> None:
    folder = os.path.dirname(TLS_FILE)
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".client-")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(data, handle)
        os.replace(tmp, TLS_FILE)
    except OSError as exc:
        logger.debug("hostd mTLS: %s nicht geschrieben: %s", TLS_FILE, exc)


async def _server_mtls() -> bool:
    """Bietet der Helfer mTLS an? (Aeltere Staende kennen es nicht.)"""
    if _tls["server"]:
        return True
    if time.time() - _tls["checked"] < 60:
        return False
    _tls["checked"] = time.time()
    try:
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=SOCKET),
                                     base_url="http://hostd", timeout=5.0) as client:
            res = (await client.get("/v1/health")).json().get("result") or {}
    except (httpx.HTTPError, ValueError, AttributeError):
        return False
    _tls["server"] = bool(res.get("mtls"))
    return _tls["server"]


async def _issue() -> bool:
    """Neues Client-Zertifikat aus OpenBao (pki/issue/rimperio-backend)."""
    from . import bao
    if not bao.enabled():
        return False
    try:
        resp = await bao.request("POST", f"pki/issue/{CLIENT_NAME}",
                                 json={"common_name": CLIENT_NAME, "ttl": CERT_TTL})
    except bao.BaoError as exc:
        _tls["error"] = str(exc)
        return False
    if resp.status_code != 200:
        _tls["error"] = f"OpenBao stellt kein Zertifikat aus: {bao._errors(resp)}"
        logger.warning("hostd mTLS: %s", _tls["error"])
        return False
    d = resp.json().get("data") or {}
    data = {"certificate": d.get("certificate") or "", "private_key": d.get("private_key") or "",
            "ca": d.get("issuing_ca") or "", "until": float(d.get("expiration") or 0),
            "serial": d.get("serial_number") or ""}
    if not _adopt(data):
        _tls["error"] = "Zertifikat aus OpenBao nicht nutzbar"
        return False
    _tls["issued"] += 1
    _to_file(data)
    logger.info("hostd mTLS: Zertifikat %s bis %s", data["serial"],
                time.strftime("%Y-%m-%d %H:%M", time.localtime(data["until"])))
    return True


async def tls_context(force: bool = False) -> Optional[ssl.SSLContext]:
    """Gueltiger mTLS-Ausweis - oder None (dann Token)."""
    if not force and _tls["ctx"] is not None and _tls["until"] - time.time() > RENEW_BEFORE:
        return _tls["ctx"]
    async with _tls_lock:
        now = time.time()
        if not force and _tls["ctx"] is not None and _tls["until"] - now > RENEW_BEFORE:
            return _tls["ctx"]
        if not force and _from_file():
            return _tls["ctx"]
        if (force or now - _tls["failed_at"] > RETRY_AFTER) and _bao_enabled() and await _server_mtls():
            if await _issue():
                _tls["failed_at"] = 0.0
                return _tls["ctx"]
            _tls["failed_at"] = now
        # Erneuern ging nicht - das alte gilt, solange es gilt.
        if _tls["ctx"] is not None and _tls["until"] - now > 60:
            return _tls["ctx"]
        _tls["ctx"] = None
        return None


def tls_status() -> Dict[str, Any]:
    """Fuer die Oberflaeche (ohne Schluessel)."""
    active = _tls["ctx"] is not None and _tls["until"] > time.time()
    return {"mtls": active, "until": int(_tls["until"]) if active else None, "serial": _tls["serial"] or None,
            "server": _tls["server"], "token": bool(_token()), "error": _tls["error"] or None}


async def _post(action: str, params: Dict[str, Any], timeout: float, ctx: Optional[ssl.SSLContext],
                token: str) -> httpx.Response:
    if ctx is not None:
        transport = httpx.AsyncHTTPTransport(uds=SOCKET, verify=ctx)
        base = f"https://{SERVER_NAME}"
    else:
        transport = httpx.AsyncHTTPTransport(uds=SOCKET)
        base = "http://hostd"
    headers = {"Authorization": f"Bearer {token}"} if token and ctx is None else {}
    try:
        async with httpx.AsyncClient(transport=transport, base_url=base, timeout=timeout + 5.0) as client:
            return await client.post("/v1/call", json={"action": action, "params": params}, headers=headers)
    except httpx.HTTPError as exc:
        raise HostdError(f"Host-Helfer nicht erreichbar: {exc}") from exc


async def call(action: str, timeout: float = 60.0, **params: Any) -> Any:
    """Fuehrt eine Aktion aus und liefert ``result``. Fehler -> HostdError."""
    if not os.path.exists(SOCKET):
        raise HostdError(UNAVAILABLE)
    token = _token()
    ctx: Optional[ssl.SSLContext] = None
    if action in BOOTSTRAP:
        # Kein neues Zertifikat holen (das ginge selbst ueber bao.login).
        if _tls["ctx"] is not None and _tls["until"] - time.time() > 60:
            ctx = _tls["ctx"]
    elif _bao_enabled():
        ctx = await tls_context()
    if ctx is None and not token and action not in BOOTSTRAP:
        raise HostdError(UNAVAILABLE if not _bao_enabled() else
                         f"Host-Helfer: kein Zertifikat aus OpenBao ({_tls['error'] or 'nicht erreichbar'}).")
    try:
        response = await _post(action, params, timeout, ctx, token)
    except HostdError as exc:
        if ctx is None or not isinstance(exc.__cause__, (httpx.ConnectError, ssl.SSLError)):
            raise
        # Der Helfer zeigt ein Zertifikat einer anderen CA (Tresor aus der
        # Sicherung zurückgespielt): Ausweis verwerfen und einmal neu holen.
        logger.warning("hostd mTLS: %s - neuer Ausweis", exc)
        drop_tls()
        ctx = None if action in BOOTSTRAP else await tls_context(force=True)
        if ctx is None and not token and action not in BOOTSTRAP:
            raise
        response = await _post(action, params, timeout, ctx, token)
    if response.status_code == 401 and action not in BOOTSTRAP and "mTLS" in response.text:
        # Der Helfer verlangt mTLS (Token zurueckgezogen) - Zertifikat holen.
        _tls["server"] = True
        ctx = await tls_context(force=ctx is not None)
        if ctx is not None:
            response = await _post(action, params, timeout, ctx, "")
    try:
        data = response.json()
    except ValueError as exc:
        raise HostdError(f"Host-Helfer antwortet unlesbar (HTTP {response.status_code}).") from exc
    if not data.get("ok"):
        raise HostdError(data.get("error") or f"Host-Helfer: HTTP {response.status_code}")
    return data.get("result")


async def ping() -> Optional[dict]:
    """Version und Aktionsliste - None, wenn der Helfer nicht antwortet."""
    if not available():
        return None
    try:
        return await call("ping", timeout=5.0)
    except HostdError as exc:
        logger.debug("hostd ping: %s", exc)
        return None


def cmd_output(result: Any) -> str:
    """Ausgabe eines Programmaufrufs (CmdResult des Helfers), stdout zuerst."""
    if not isinstance(result, dict):
        return ""
    return ((result.get("stdout") or "") + (result.get("stderr") or "")).strip()


def cmd_ok(result: Any) -> bool:
    return isinstance(result, dict) and bool(result.get("ok"))
