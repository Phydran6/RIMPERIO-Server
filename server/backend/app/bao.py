# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.22.18.00.00
# Beschreibung: RIMPERIO - OpenBao: Anmeldung ueber den Host-Helfer (AppRole,
#               verpackte secret_id), Token nur im Speicher, KV v2 unter
#               rimperio/; meldet, wenn der Host OpenBao nicht allein
#               entsperren kann (Wiederherstellungsschluessel noetig)
# ==============================================================================
"""
OpenBao ist der Tresor des Stacks (Container ``openbao``, eigenes Netz
``vault``). Hier liegen die Zugangsdaten, die RIMPERIO braucht - in der
Datenbank steht davon nur noch ein Verweis.

Anmeldung
---------
Das Backend hat **keinen** gespeicherten Zugang zu OpenBao. Es fragt den
Host-Helfer (``bao.login``); der entsperrt OpenBao bei Bedarf und gibt eine
*verpackte* secret_id zurueck (einmal auspackbar, 120 s). Das Backend packt
sie aus, meldet sich per AppRole an und behaelt das Token nur im Speicher.
Das Token gilt eine Stunde und wird alle 20 Minuten verlaengert. Nach einem
Neustart (des Backends oder von OpenBao) beginnt es von vorn.

Ohne ``RIMPERIO_OPENBAO_ADDR`` (Tests, Cluster bis Stufe 4d) ist alles hier
aus; ``secretstore`` nimmt dann secretbox.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from . import hostd

logger = logging.getLogger("rimperio.bao")

ADDR = os.getenv("RIMPERIO_OPENBAO_ADDR", "").strip().rstrip("/")
MOUNT = "rimperio"
RENEW_EVERY = 20 * 60
RETRY_AFTER = 10          # nach einem Fehlschlag so lange nicht neu versuchen (usable)


class BaoError(RuntimeError):
    """OpenBao hat abgelehnt oder ist nicht erreichbar."""


_state: Dict[str, Any] = {"token": "", "login_at": None, "renewed_at": None, "error": "", "failed_at": 0.0,
                          "logins": 0}
_lock = asyncio.Lock()


def enabled() -> bool:
    return bool(ADDR)


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=ADDR + "/v1/", timeout=15.0)


def _errors(resp: httpx.Response) -> str:
    try:
        errs = resp.json().get("errors") or []
    except ValueError:
        errs = []
    return "; ".join(str(e) for e in errs) or f"HTTP {resp.status_code}"


async def _raw(method: str, path: str, token: str = "", json: Any = None) -> httpx.Response:
    headers = {"X-Vault-Token": token} if token else {}
    try:
        async with _client() as client:
            return await client.request(method, path, json=json, headers=headers)
    except httpx.HTTPError as exc:
        raise BaoError(f"OpenBao nicht erreichbar ({ADDR}): {exc}") from exc


async def login(stale: str = "") -> str:
    """Neu anmelden (ueber den Host-Helfer). Liefert das Token.

    ``stale``: das Token, das gerade abgelehnt wurde. Hat ein anderer Aufruf
    inzwischen ein neues geholt, gilt das - nicht zweimal anmelden.
    """
    if not enabled():
        raise BaoError("OpenBao ist nicht eingeschaltet (RIMPERIO_OPENBAO_ADDR).")
    async with _lock:
        if _state["token"] and _state["token"] != stale:
            return _state["token"]
        try:
            res = await hostd.call("bao.login", timeout=90.0)
        except hostd.HostdError as exc:
            _fail(f"Host-Helfer: {exc}")
            if SEALED_HINT in str(exc):
                _alert_sealed(str(exc))
            raise BaoError(_state["error"]) from exc
        role_id = (res or {}).get("role_id") or ""
        wrapped = (res or {}).get("wrapped_secret_id") or ""
        if not role_id or not wrapped:
            _fail("Host-Helfer hat keinen Zugang geliefert.")
            raise BaoError(_state["error"])
        resp = await _raw("POST", "sys/wrapping/unwrap", token=wrapped)
        if resp.status_code != 200:
            # Schon ausgepackt? Dann hat jemand anderes die secret_id gesehen.
            _fail(f"secret_id nicht auspackbar: {_errors(resp)}")
            logger.error("OpenBao: verpackte secret_id nicht auspackbar (%s) - schon benutzt?", _errors(resp))
            raise BaoError(_state["error"])
        secret_id = (resp.json().get("data") or {}).get("secret_id") or ""
        resp = await _raw("POST", "auth/approle/login", json={"role_id": role_id, "secret_id": secret_id})
        if resp.status_code != 200:
            _fail(f"Anmeldung abgelehnt: {_errors(resp)}")
            raise BaoError(_state["error"])
        token = (resp.json().get("auth") or {}).get("client_token") or ""
        _state.update(token=token, login_at=time.time(), renewed_at=time.time(), error="", failed_at=0.0,
                      logins=_state["logins"] + 1)
        logger.info("OpenBao: angemeldet (AppRole backend)")
        return token


# So beginnt der Hinweis des Host-Helfers, wenn er OpenBao nicht allein
# entsperren kann (bao_seal.go): dann hilft nur der Wiederherstellungsschluessel.
SEALED_HINT = "Wiederherstellungsschlüssel"


def _alert_sealed(msg: str) -> None:
    """Melden ueber alle Wege (Mail, Telegram, Webhook, App) - ohne Datenbank
    (alerts.json); die Sperrfrist verhindert Dauerfeuer."""
    from . import alerts, background
    text = ("OpenBao ist versiegelt und der Host konnte es nicht allein entsperren: " + msg +
            "\n\nEntsperren mit dem Wiederherstellungsschlüssel: in der Oberfläche unter Einstellungen → "
            "Zugangsdaten → OpenBao, oder an der Konsole des Servers: sudo rimperio-hostd bao-unseal")
    try:
        background.spawn(alerts.dispatch("openbao_sealed", "OpenBao versiegelt – Wiederherstellungsschlüssel nötig",
                                         text, level="critical", key="openbao_sealed"))
    except RuntimeError:
        pass


def _fail(msg: str) -> None:
    _state.update(token="", error=msg, failed_at=time.time())
    logger.warning("OpenBao: %s", msg)


def status_error() -> str:
    return _state["error"]


def forget() -> None:
    """Token vergessen (Tests, Abmeldung)."""
    _state.update(token="", login_at=None, renewed_at=None, error="", failed_at=0.0)


async def request(method: str, path: str, json: Any = None) -> httpx.Response:
    """Anfrage mit Token. Abgelaufen, widerrufen, versiegelt: einmal neu anmelden."""
    token = _state["token"] or await login()
    resp = await _raw(method, path, token=token, json=json)
    if resp.status_code in (403, 503):
        # 403: Token abgelaufen/widerrufen. 503: versiegelt (Neustart von
        # OpenBao) - der Host-Helfer entsperrt beim Anmelden.
        if resp.status_code == 503 or "permission denied" in _errors(resp) or "invalid token" in _errors(resp):
            token = await login(stale=token)
            resp = await _raw(method, path, token=token, json=json)
    return resp


async def usable() -> bool:
    """Kann jetzt geschrieben werden? Nach einem Fehlschlag erst wieder nach RETRY_AFTER."""
    if not enabled():
        return False
    if _state["token"]:
        return True
    if _state["failed_at"] and time.time() - _state["failed_at"] < RETRY_AFTER:
        return False
    try:
        await login()
        return True
    except BaoError:
        return False


# =============================================================================
# KV v2
# =============================================================================
def _check(resp: httpx.Response, what: str) -> None:
    if resp.status_code >= 300:
        raise BaoError(f"OpenBao: {what}: {_errors(resp)}")


async def kv_get(path: str) -> Optional[Dict[str, Any]]:
    """Inhalt unter rimperio/<path> - None, wenn es ihn nicht gibt."""
    resp = await request("GET", f"{MOUNT}/data/{path}")
    if resp.status_code == 404:
        return None
    _check(resp, f"{path} lesen")
    return ((resp.json().get("data") or {}).get("data")) or {}


async def kv_put(path: str, data: Dict[str, Any]) -> None:
    _check(await request("POST", f"{MOUNT}/data/{path}", json={"data": data}), f"{path} schreiben")


async def kv_delete(path: str) -> None:
    """Alle Fassungen loeschen (nicht nur die letzte)."""
    resp = await request("DELETE", f"{MOUNT}/metadata/{path}")
    if resp.status_code not in (204, 404):
        _check(resp, f"{path} löschen")


async def kv_list(prefix: str) -> List[str]:
    resp = await request("LIST", f"{MOUNT}/metadata/{prefix.rstrip('/')}")
    if resp.status_code == 404:
        return []
    _check(resp, f"{prefix} auflisten")
    return list(((resp.json().get("data") or {}).get("keys")) or [])


# =============================================================================
# Hintergrund und Anzeige
# =============================================================================
async def renew_once() -> bool:
    if not _state["token"]:
        return False
    resp = await _raw("POST", "auth/token/renew-self", token=_state["token"])
    if resp.status_code == 200:
        _state["renewed_at"] = time.time()
        return True
    logger.info("OpenBao: Token nicht verlängert (%s) - beim nächsten Zugriff neu anmelden", _errors(resp))
    _state["token"] = ""
    return False


async def renew_loop() -> None:
    while True:
        await asyncio.sleep(RENEW_EVERY)
        try:
            await renew_once()
        except BaoError as exc:
            logger.info("OpenBao: %s", exc)
            _state["token"] = ""


async def status() -> Dict[str, Any]:
    """Fuer die Oberflaeche: ohne Token, ohne Inhalt."""
    out: Dict[str, Any] = {"enabled": enabled(), "addr": ADDR, "logged_in": bool(_state["token"]),
                           "error": _state["error"], "login_at": _state["login_at"],
                           "renewed_at": _state["renewed_at"]}
    if not enabled():
        return out
    try:
        resp = await _raw("GET", "sys/seal-status")
        data = resp.json()
        out.update(reachable=True, initialized=data.get("initialized"), sealed=data.get("sealed"),
                   version=data.get("version"))
    except (BaoError, ValueError) as exc:
        out.update(reachable=False, error=out["error"] or str(exc))
    return out
