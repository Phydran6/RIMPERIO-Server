# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.19.10.00.00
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
docker-compose.yml einhaengt, und nur mit dem Token aus
``/run/rimperio/hostd_token`` (vom Entrypoint aus dem Secrets-Ordner
uebernommen). Die Aktionsliste: ``rimperio-hostd actions`` auf dem Host oder
agent/internal/hostd/actions.go.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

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


def available() -> bool:
    """Gibt es den Socket und ein Token? (Billig - ohne Anfrage.)"""
    return os.path.exists(SOCKET) and bool(_token())


async def call(action: str, timeout: float = 60.0, **params: Any) -> Any:
    """Fuehrt eine Aktion aus und liefert ``result``. Fehler -> HostdError."""
    token = _token()
    if not token or not os.path.exists(SOCKET):
        raise HostdError(UNAVAILABLE)
    transport = httpx.AsyncHTTPTransport(uds=SOCKET)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://hostd",
                                     timeout=timeout + 5.0) as client:
            response = await client.post(
                "/v1/call", json={"action": action, "params": params},
                headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise HostdError(f"Host-Helfer nicht erreichbar: {exc}") from exc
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
