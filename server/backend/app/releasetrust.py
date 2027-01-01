# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2027.01.01.20.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Unterschriebene Releases: gilt die Pflicht, und
#               welche Pruefsummen gehoeren zum installierten Stand?
# ==============================================================================
"""
Die Entscheidung faellt auf dem Host, nicht hier: ``rimperio-update.sh`` prueft
die Unterschrift, bevor es etwas einspielt, und legt das gepruefte Manifest ab.
Der Host-Helfer (``install.info``) reicht es weiter. Dieses Modul gibt daraus
die Pruefsummen an alles, was RIMPERIO auf andere Rechner bringt - Agent-Update,
Installationsbefehle, GPO- und DSM-Paket. So zaehlt nicht mehr, was gerade auf
GitHub liegt, sondern was der Besitzer unterschrieben hat.

Hinterlegen oder abschalten laesst sich die Pflicht von hier aus nicht
(server/backend/scripts/rimperio-trust.sh auf dem Host). Einzelheiten:
docs/security/release-signing.md.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Optional

from . import hostd
from .config import settings

REPO_SLUG = os.getenv("RIMPERIO_REPO_SLUG", "Phydran6/RIMPERIO-Server")
MANIFEST = "release-manifest.txt"
SIGNATURE = MANIFEST + ".sig"
TTL = 60.0
DBSERVER = "rimperio-db.sh"
LINUX = ("amd64", "arm64", "armv7", "armv6")
_FILE = re.compile(r"^file ([0-9a-f]{64}) ([A-Za-z0-9._-]{1,100})$")
_cache: Dict[str, Any] = {"at": 0.0, "value": None}


class TrustError(Exception):
    """Klartext fuer die Oberflaeche: hier wird bewusst nichts verteilt."""


def parse(text: str) -> Dict[str, Any]:
    """Manifest -> {product, version, commit, files}. Doppelte Angaben: leer."""
    out: Dict[str, Any] = {"files": {}}
    for line in (text or "").splitlines():
        m = _FILE.match(line)
        if m:
            if m.group(2) in out["files"]:
                return {"files": {}}
            out["files"][m.group(2)] = m.group(1)
            continue
        key, _, value = line.partition(" ")
        if key in ("rimperio-release", "product", "version", "commit"):
            if key in out:
                return {"files": {}}
            out[key] = value.strip()
    return out if out.get("rimperio-release") == "1" else {"files": {}}


async def state() -> Dict[str, Any]:
    """{enforced, keys, version, files}. Wirft TrustError, wenn der Host nicht antwortet."""
    if _cache["value"] is not None and time.monotonic() - _cache["at"] < TTL:
        return _cache["value"]
    if not os.path.exists(hostd.SOCKET):                 # ohne Host-Helfer gibt es auch keine Pflicht
        return {"enforced": False, "keys": [], "version": None, "files": {}, "passkeys": [], "approved": {}}
    try:
        info = await hostd.call("install.info", timeout=20.0) or {}
    except hostd.HostdError as exc:
        raise TrustError(f"Unklar, ob dieser Server nur unterschriebene Releases annimmt: {exc}") from exc
    signing = info.get("signing") or {}
    manifest = parse(str(signing.get("manifest") or ""))
    ok = manifest.get("product") == "rimperio-server"
    approved = {(a.get("product"), a.get("version")): parse(str(a.get("manifest") or "")) for a in signing.get("approvals") or []}
    value = {"enforced": bool(signing.get("enforced")), "keys": list(signing.get("keys") or []),
             "passkeys": list(signing.get("passkeys") or []), "approved": approved,
             "version": manifest.get("version") if ok else None, "files": manifest["files"] if ok else {}}
    _cache.update(at=time.monotonic(), value=value)
    return value


def forget() -> None:
    """Nach einer Freigabe: den Host neu fragen."""
    _cache.update(at=0.0, value=None)


def accepted(st: Dict[str, Any], product: str, version: str, assets: Optional[List[dict]] = None,
             signed: Optional[bool] = None) -> bool:
    """Freigegeben (Passkey) oder unterschrieben? Eine angehaengte Unterschrift zaehlt nur, wenn dieser Server
    ueberhaupt Schluessel dafuer hat - sonst koennte ein fremder Anhang die Freigabe verstecken."""
    if (product, version) in st["approved"]:
        return True
    return bool(st["keys"]) and (is_signed(assets) if signed is None else signed)


async def enforced() -> bool:
    return bool((await state())["enforced"])


async def pins(version: str) -> Optional[Dict[str, str]]:
    """Pruefsummen der Agent-Dateien. None = keine Pflicht. TrustError = Pflicht, aber nichts bestaetigt."""
    st = await state()
    if not st["enforced"]:
        return None
    if st["version"] != version or not st["files"]:
        raise TrustError(f"Release v{version} ist auf diesem Server nicht als unterschrieben oder freigegeben bestätigt – es "
                         "wird nichts verteilt. In RIMPERIO unter Updates mit dem Passkey freigeben oder auf dem Server prüfen: sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh verify")
    return st["files"]


async def verify(manifest: str, signature: str) -> Dict[str, Any]:
    """Prueft ein fremdes Manifest (RIMPERIO-MDM) mit den Schluesseln des Hosts."""
    try:
        res = await hostd.call("release.verify", timeout=20.0, manifest=manifest, signature=signature) or {}
    except hostd.HostdError as exc:
        raise TrustError(f"Unterschrift nicht prüfbar: {exc}") from exc
    if not res.get("valid"):
        raise TrustError("Die Unterschrift passt zu keinem Schlüssel dieses Servers.")
    return parse(manifest)


def is_signed(assets: Optional[List[dict]]) -> bool:
    """Haengt am Release eine Unterschrift? Nur ein Hinweis - geprueft wird auf dem Host."""
    names = {str(a.get("name") or "") for a in assets or []}
    return MANIFEST in names and SIGNATURE in names


def linux_env(version: str, files: Dict[str, str]) -> Dict[str, str]:
    """Umgebung fuer install-agent.sh: festes Release, feste Pruefsummen."""
    return {"RIMPERIO_BASE_URL": f"https://github.com/{REPO_SLUG}/releases/download/v{version}",
            "RIMPERIO_SHA256": " ".join(files[f"rimperio-agent-linux-{a}"] for a in LINUX)}


def windows_args(version: str, files: Dict[str, str]) -> Dict[str, str]:
    """Dasselbe fuer install-agent.ps1."""
    return {"-ExeUrl": f"https://github.com/{REPO_SLUG}/releases/download/v{version}/rimperio-agent.exe",
            "-ExeSha256": files["rimperio-agent.exe"], "-TraySha256": files["rimperio-tray.exe"]}


async def current_commands() -> Dict[str, str]:
    """Befehle fuer den installierten Stand. TrustError = Pflicht, aber nichts bestaetigt."""
    return install_commands(settings.app_version, await pins(settings.app_version))


def install_commands(version: str, files: Optional[Dict[str, str]]) -> Dict[str, str]:
    """Anfang der Installationsbefehle (die Angaben haengt die Oberflaeche an).

    Ohne Pflicht wie bisher vom Zweig. Mit Pflicht vom Tag, und jede geladene
    Datei gegen die unterschriebene Pruefsumme.
    """
    if files is None:
        raw = f"https://raw.githubusercontent.com/{REPO_SLUG}/main/agent/installer"
        return {"linux": f"curl -sSL {raw}/linux/install-agent.sh | sudo bash -s --",
                "linux_root": f"(curl -fsSL {raw}/linux/install-agent.sh || wget -qO- {raw}/linux/install-agent.sh) | bash -s --",
                "windows": f"& ([scriptblock]::Create((irm {raw}/windows/install-agent.ps1)))",
                "dbserver": f"curl -fsSLO https://raw.githubusercontent.com/{REPO_SLUG}/main/server/dbserver/{DBSERVER}"}
    raw = f"https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/agent/installer"
    env = " ".join(f"{k}='{v}'" for k, v in linux_env(version, files).items())

    def linux(sudo: str) -> str:
        # Kein " und kein $ - der Befehl steht bei Proxmox noch einmal in "…".
        path = f"/root/rimperio-agent-{version}.sh" if not sudo else f"./rimperio-agent-{version}.sh"
        url = f"{raw}/linux/install-agent.sh"
        return (f"(curl -fsSL -o {path} {url} || wget -qO {path} {url}) && "
                f"echo '{files['install-agent.sh']}  {path}' | sha256sum -c - && "
                f"{sudo}env {env} bash {path}")

    windows = (f"$f = \"$env:TEMP\\rimperio-agent-{version}.ps1\"; "
               f"iwr -UseBasicParsing {raw}/windows/install-agent.ps1 -OutFile $f; "
               f"if ((Get-FileHash $f).Hash -ne '{files['install-agent.ps1']}') {{ throw 'Pruefsumme stimmt nicht' }}; "
               f"powershell -ExecutionPolicy Bypass -File $f "
               + " ".join(f"{k} {v}" for k, v in windows_args(version, files).items()))
    dbserver = (f"curl -fsSLO https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/server/dbserver/{DBSERVER} && "
                f"echo '{files[DBSERVER]}  {DBSERVER}' | sha256sum -c -")
    return {"linux": linux("sudo "), "linux_root": linux(""), "windows": windows, "dbserver": dbserver}
