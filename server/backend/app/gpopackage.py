# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - GPO-Paket: RIMPERIO-Agent per Active Directory und
#               Gruppenrichtlinie automatisch auf Windows-Server und -Clients.
# ==============================================================================
"""
RIMPERIO-Agent per Active Directory (GPO)
=========================================

Baut ein ZIP fuer den Domaenencontroller:

* ``rimperio-agent.msi`` - das MSI aus dem GitHub-Release (zwischengespeichert;
  erreicht der Server GitHub nicht, laedt das Einrichtungsskript es selbst).
* ``Install-RimperioAgent.ps1`` - Computer-Startskript: installiert den Agent,
  wenn er fehlt, aktualisiert ihn, wenn das MSI in der Freigabe neuer ist, und
  startet den Dienst, wenn er steht.
* ``Deploy-RimperioGpo.ps1`` - einmal auf dem DC ausfuehren: Ordner in NETLOGON
  (nur Computerkonten duerfen lesen), GPO mit Startskript und "auf das Netzwerk
  warten", Verknuepfung mit OUs, optional Sicherheitsfilter auf eine Gruppe.
* ``rimperio-gpo.json`` - Server-Adresse, Einladung, Standort und Schalter.
* ``LIESMICH.txt`` - die drei Schritte in Kurzform.

Die Skripte liegen unveraendert unter ``app/assets/gpo/`` (die CI prueft sie
mit dem PowerShell-Parser und spielt das Startskript gegen das echte MSI
durch); Eingaben stehen nur in der JSON-Datei.
"""

from __future__ import annotations

import io
import json
import hashlib
import logging
import os
import re
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

import httpx

from . import releasetrust
from .config import settings

logger = logging.getLogger("rimperio.gpopackage")

RELEASE_BASE = "https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download"
MSI_NAME = "rimperio-agent.msi"
MSI_URL = f"{RELEASE_BASE}/{MSI_NAME}"
CACHE = Path(os.getenv("RIMPERIO_AGENT_CACHE", "/tmp/rimperio-agent-cache"))
CACHE_HOURS = 12
ASSETS = Path(__file__).parent / "assets" / "gpo"
SCRIPTS = ("Install-RimperioAgent.ps1", "Deploy-RimperioGpo.ps1")
# Ein MSI ist eine OLE-Verbunddatei (Compound File Binary).
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
# Name der GPO bzw. des Ordners: was in AD und einem Pfad harmlos ist.
SAFE_NAME = re.compile(r"^[A-Za-z0-9 ._()-]{1,64}$")
SAFE_FOLDER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


async def _msi() -> Optional[bytes]:
    """Agent-MSI aus dem Release (zwischengespeichert, alter Stand besser als keiner).

    Nimmt dieser Server nur unterschriebene Releases, dann genau das MSI des
    installierten Standes, geprüft gegen das unterschriebene Manifest.
    """
    version = settings.app_version
    files = await releasetrust.pins(version)                       # TrustError -> Route
    if files is not None:
        return await _signed_msi(version, files[MSI_NAME])
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / MSI_NAME
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_HOURS * 3600 and path.stat().st_size > 1_000_000:
        return path.read_bytes()
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=90) as c:
            r = await c.get(MSI_URL)
        if r.status_code == 200 and len(r.content) > 1_000_000 and r.content[:8] == OLE_MAGIC:
            path.write_bytes(r.content)
            return r.content
        logger.warning("Agent-MSI: HTTP %s", r.status_code)
    except httpx.HTTPError as exc:
        logger.warning("Agent-MSI nicht geladen: %s", exc)
    if path.exists():
        return path.read_bytes()
    return None


async def _signed_msi(version: str, want: str) -> bytes:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{want}.msi"
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == want:
        return path.read_bytes()
    url = MSI_URL.replace("/latest/download/", f"/download/v{version}/")
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=90) as c:
            r = await c.get(url)
            r.raise_for_status()
    except httpx.HTTPError as exc:
        raise releasetrust.TrustError(f"Agent-MSI v{version} nicht geladen: {exc}") from exc
    if hashlib.sha256(r.content).hexdigest() != want:
        raise releasetrust.TrustError(f"Das MSI auf GitHub passt nicht zum unterschriebenen Release v{version}.")
    path.write_bytes(r.content)
    return r.content


def script(name: str) -> bytes:
    return (ASSETS / name).read_bytes()


def config(server: str, secret: str, *, site: str = "Standard", site_from_ad: bool = False,
           insecure: bool = False, upgrade: bool = True, skip_domain_controllers: bool = False,
           gpo_name: str = "RIMPERIO Agent", share_folder: str = "RIMPERIO",
           invite_expires: Optional[datetime] = None) -> dict:
    return {
        "server": server,
        "secret": secret,
        "site": site or "Standard",
        "site_from_ad": bool(site_from_ad),
        "insecure": bool(insecure),
        "upgrade": bool(upgrade),
        "skip_domain_controllers": bool(skip_domain_controllers),
        "gpo_name": gpo_name,
        "share_folder": share_folder,
        "msi": MSI_NAME,
        "msi_url": MSI_URL,
        "invite_expires": invite_expires.strftime("%Y-%m-%d") if invite_expires else "",
        "rimperio_version": settings.app_version,
        "created": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def readme(cfg: dict, with_msi: bool) -> str:
    share = f"\\\\<domain>\\NETLOGON\\{cfg['share_folder']}"
    site = "AD-Standort des Rechners" if cfg["site_from_ad"] else cfg["site"]
    lines = [
        "RIMPERIO-Agent per Active Directory (Gruppenrichtlinie)",
        "=======================================================",
        "",
        f"Server:     {cfg['server']}",
        f"Standort:   {site}",
        f"GPO:        {cfg['gpo_name']}",
        f"Ordner:     {share}",
        f"Einladung:  gültig bis {cfg['invite_expires'] or 'unbegrenzt'}",
        "",
        "1. ZIP auf einen Domänencontroller kopieren und entpacken.",
        "2. PowerShell als Domänen-Administrator öffnen, in den Ordner wechseln:",
        "",
        "     Unblock-File .\\*.ps1",
        "     .\\Deploy-RimperioGpo.ps1 -LinkOU 'OU=Server,DC=firma,DC=local'",
        "",
        "   Ohne -LinkOU fragt das Skript nach den OUs. Nur bestimmte Rechner:",
        "   -ComputerGroup 'RIMPERIO-Rechner'. Alles wieder weg: -Remove.",
        "3. Rechner neu starten (oder warten). Beim Start installiert sich der Agent",
        "   und erscheint in RIMPERIO unter Geräte -> Rechner.",
        "",
        "Protokoll auf dem Rechner: C:\\ProgramData\\RIMPERIO-GPO\\gpo-install.log und",
        "Ereignisanzeige -> Anwendung, Quelle \"RIMPERIO GPO\".",
        "",
        "Sicherheit: rimperio-gpo.json enthält die Einladung. Das Skript legt den Ordner",
        "so an, dass nur Computerkonten und Administratoren ihn lesen. Die Einladung",
        "meldet nur neue Rechner an, zählt mit und läuft ab; in RIMPERIO unter",
        "Zugangsschlüssel lässt sie sich jederzeit sperren.",
    ]
    if not with_msi:
        lines += ["", "Hinweis: Das MSI fehlt im Paket (GitHub nicht erreichbar). Das Skript lädt es",
                  f"beim Einrichten selbst: {cfg['msi_url']}"]
    lines += ["", "Anleitung: https://github.com/Phydran6/RIMPERIO-Server/blob/main/docs/rmm/active-directory.md", ""]
    return "\r\n".join(lines)


async def build_zip(cfg: dict) -> Dict[str, object]:
    """Baut das ZIP. Liefert {"data": bytes, "filename": str, "msi": bool}."""
    msi = await _msi()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        if msi:
            z.writestr(MSI_NAME, msi)
        for name in SCRIPTS:
            z.writestr(name, script(name))
        z.writestr("rimperio-gpo.json", json.dumps(cfg, ensure_ascii=False, indent=2).encode("utf-8"))
        z.writestr("LIESMICH.txt", readme(cfg, bool(msi)).encode("utf-8-sig"))
    folder = re.sub(r"[^A-Za-z0-9._-]+", "-", cfg.get("share_folder") or "RIMPERIO")
    return {"data": buf.getvalue(), "filename": f"{folder}-GPO-{settings.app_version}.zip", "msi": bool(msi)}
