# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Paket fuer Synology DSM 7 (.spk): der RIMPERIO-Agent
#               als Paket, sichtbar und steuerbar im DSM-Paketzentrum.
# ==============================================================================
"""
RIMPERIO-Agent als DSM-Paket
============================

Bisher sprach RIMPERIO mit dem NAS nur von aussen (DSM-API per HTTPS) - auf dem
NAS selbst war nichts zu sehen. Dieses Modul baut ein Paket fuer das
Paketzentrum (DSM 7.0 und neuer):

* **Sichtbar** im Paketzentrum unter "Installiert" als "RIMPERIO Agent" -
  starten, anhalten, deinstallieren wie jedes andere Paket - und als App
  "RIMPERIO Agent" im DSM-Hauptmenue (nur Administratoren): Zustand, Server-
  Adresse, Einladung und Standort aendern, Agent neu starten, Protokoll.
* **Vorbelegt**: Server-Adresse und Einladung stehen schon im Paket (der
  Assistent beim Installieren zeigt sie und laesst sie aendern). Der Agent
  meldet sich beim ersten Start selbst an und erscheint unter Geraete -> Rechner.
* **Laeuft als Paketbenutzer** (DSM 7 erlaubt Drittanbietern kein root) -
  Live-Werte, Inventur, Befehle, Checks und Logs gehen; DSM-Updates und
  Paket-Updates laufen weiter ueber die DSM-API (Geraete -> NAS).
* **Architektur**: x86_64 (Intel/AMD), armv8 (aarch64), armv7 - das Paket ist
  "noarch" und waehlt das passende Programm beim Start. Die Programme kommen
  aus dem GitHub-Release; erreicht der Server GitHub nicht, laedt das NAS sie
  beim ersten Start selbst.

Installieren: DSM -> Paketzentrum -> "Manuelle Installation" -> .spk waehlen.
Dafuer muss unter Paketzentrum -> Einstellungen -> "Vertrauensebene" der Punkt
"Synology Inc. und vertrauenswuerdige Herausgeber" bzw. "Alle Herausgeber"
gewaehlt sein (das Paket ist nicht von Synology signiert).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import os
import tarfile
import time
from pathlib import Path
from typing import Dict, Optional

import httpx

from . import releasetrust
from .config import settings

logger = logging.getLogger("rimperio.dsmpackage")

PACKAGE = "RIMPERIOAgent"
RELEASE_BASE = "https://github.com/Phydran6/RIMPERIO-Server/releases/latest/download"
ARCHES = ("amd64", "arm64", "armv7")
CACHE = Path(os.getenv("RIMPERIO_AGENT_CACHE", "/tmp/rimperio-agent-cache"))
CACHE_HOURS = 12
ASSETS = Path(__file__).parent / "assets"
MTIME = 1764547200                       # 2025-12-01, fuer reproduzierbare Pakete


def _spk_version() -> str:
    """DSM will Ziffern und Punkte, dazu -<build>: 0.4.0 -> 0.4.0-0001.
    DSM vergleicht zuerst die Version selbst, die Build-Nummer bleibt fest."""
    v = (settings.app_version or "0.0.0").split("-")[0].split("+")[0]
    parts = ([p for p in v.split(".") if p.isdigit()] + ["0", "0", "0"])[:3]
    return ".".join(parts) + "-0001"


async def _binary(arch: str) -> Optional[bytes]:
    """Agent-Programm aus dem Release (zwischengespeichert)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    files = await releasetrust.pins(settings.app_version)          # TrustError -> main.py (409)
    if files is not None:
        return await _signed_binary(arch, files[f"rimperio-agent-linux-{arch}"])
    path = CACHE / f"rimperio-agent-linux-{arch}"
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_HOURS * 3600 and path.stat().st_size > 1_000_000:
        return path.read_bytes()
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as c:
            r = await c.get(f"{RELEASE_BASE}/rimperio-agent-linux-{arch}")
        if r.status_code == 200 and len(r.content) > 1_000_000 and r.content[:4] == b"\x7fELF":
            path.write_bytes(r.content)
            return r.content
        logger.warning("Agent-Programm %s: HTTP %s", arch, r.status_code)
    except httpx.HTTPError as exc:
        logger.warning("Agent-Programm %s nicht geladen: %s", arch, exc)
    if path.exists():
        return path.read_bytes()            # alter Stand ist besser als keiner
    return None


async def _signed_binary(arch: str, want: str) -> bytes:
    """Genau das Programm des installierten, unterschriebenen Releases - oder gar keins."""
    path = CACHE / want
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == want:
        return path.read_bytes()
    base = RELEASE_BASE.replace("/latest/download", f"/download/v{settings.app_version}")
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as c:
            r = await c.get(f"{base}/rimperio-agent-linux-{arch}")
            r.raise_for_status()
    except httpx.HTTPError as exc:
        raise releasetrust.TrustError(f"Agent-Programm {arch} nicht geladen: {exc}") from exc
    if hashlib.sha256(r.content).hexdigest() != want:
        raise releasetrust.TrustError(f"Das Agent-Programm {arch} auf GitHub passt nicht zum unterschriebenen Release.")
    path.write_bytes(r.content)
    return r.content


def _add(tar: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.mtime = MTIME                  # fester Zeitstempel: gleiche Eingaben -> gleiches Paket (Paketquelle, md5)
    info.uname = info.gname = "root"
    tar.addfile(info, io.BytesIO(data))


START_STOP = r"""#!/bin/sh
# RIMPERIO Agent - Start/Stopp fuer das DSM-Paketzentrum.
PKGVAR="${SYNOPKG_PKGVAR:-/var/packages/RIMPERIOAgent/var}"
PKGDEST="${SYNOPKG_PKGDEST:-/var/packages/RIMPERIOAgent/target}"
PID="$PKGVAR/agent.pid"
LOG="$PKGVAR/agent.log"
BASE_URL="__BASE_URL__"
export RIMPERIO_HOME="$PKGVAR"
# Paketform: Inventur kennzeichnet das NAS, Deinstallation aus RIMPERIO loescht nur die Anmeldung.
export RIMPERIO_PACKAGE=synology

arch() {
  case "$(uname -m)" in
    x86_64|amd64) echo amd64 ;;
    aarch64|arm64|armv8*) echo arm64 ;;
    armv7*|armv8l) echo armv7 ;;
    *) echo "" ;;
  esac
}

binary() {
  A="$(arch)"
  [ -n "$A" ] || { echo "Architektur $(uname -m) wird nicht unterstützt" >> "$LOG"; return 1; }
  B="$PKGVAR/bin/rimperio-agent"
  if [ ! -x "$B" ]; then
    mkdir -p "$PKGVAR/bin"
    if [ -f "$PKGDEST/bin/rimperio-agent-linux-$A" ]; then
      cp "$PKGDEST/bin/rimperio-agent-linux-$A" "$B"
    else
      echo "Lade rimperio-agent-linux-$A ..." >> "$LOG"
      (curl -fsSL -o "$B" "$BASE_URL/rimperio-agent-linux-$A" || wget -qO "$B" "$BASE_URL/rimperio-agent-linux-$A") >> "$LOG" 2>&1 || { rm -f "$B"; return 1; }
      # Ohne passende Pruefsumme aus dem Release startet das Programm nicht.
      (curl -fsSL -o "$B.sha256" "$BASE_URL/rimperio-agent-linux-$A.sha256" || wget -qO "$B.sha256" "$BASE_URL/rimperio-agent-linux-$A.sha256") >> "$LOG" 2>&1
      WANT="$(cut -c1-64 "$B.sha256" 2>/dev/null | head -n 1)"; HAVE="$(sha256sum "$B" | cut -c1-64)"; rm -f "$B.sha256"
      [ -n "$WANT" ] && [ "$WANT" = "$HAVE" ] || { echo "Prüfsumme von rimperio-agent-linux-$A stimmt nicht - Abbruch" >> "$LOG"; rm -f "$B"; return 1; }
    fi
    chmod 0755 "$B"
  fi
  echo "$B"
}

running() { [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; }

case "$1" in
  start)
    running && exit 0
    B="$(binary)" || exit 1
    mkdir -p "$PKGVAR/etc" "$PKGVAR/var"
    [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 5000000 ] && mv -f "$LOG" "$LOG.1"
    # "foreground": ohne Dienstmanager, endet bei SIGTERM ("run" waere der Weg ueber systemd).
    nohup "$B" foreground < /dev/null >> "$LOG" 2>&1 &
    echo $! > "$PID"
    exit 0 ;;
  stop)
    if running; then
      kill "$(cat "$PID")"
      for _ in 1 2 3 4 5 6 7 8 9 10; do running || break; sleep 1; done
      running && kill -9 "$(cat "$PID")"
    fi
    rm -f "$PID"; exit 0 ;;
  restart)
    "$0" stop; "$0" start; exit $? ;;
  status)
    running && exit 0 || exit 3 ;;
  log)
    echo "$LOG"; exit 0 ;;
  *) exit 1 ;;
esac
"""

POSTINST = r"""#!/bin/sh
# Nach dem Installieren: Konfiguration mit Server und Einladung anlegen (nur beim
# ersten Mal - ein Upgrade behaelt die Anmeldung des Geraets).
PKGVAR="${SYNOPKG_PKGVAR:-/var/packages/RIMPERIOAgent/var}"
CONF="$PKGVAR/etc/agent.json"
mkdir -p "$PKGVAR/etc" "$PKGVAR/var" "$PKGVAR/bin"
rm -f "$PKGVAR/bin/rimperio-agent"     # neues Programm aus dem Paket uebernehmen
if [ ! -f "$CONF" ]; then
  SERVER="${wizard_server:-__SERVER__}"
  SECRET="${wizard_secret:-__SECRET__}"
  SITE="${wizard_site:-__SITE__}"
  INSECURE="__INSECURE__"
  [ "${wizard_insecure:-}" = "true" ] && INSECURE=true
  esc() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
  cat > "$CONF" <<EOF
{"server_url": "$(esc "$SERVER")", "enroll_secret": "$(esc "$SECRET")", "site": "$(esc "$SITE")",
 "description": "Synology DSM (Paket RIMPERIO Agent)", "interval": 60, "insecure": $INSECURE}
EOF
  chmod 600 "$CONF"
fi
exit 0
"""

NOOP = "#!/bin/sh\nexit 0\n"

# Seite "RIMPERIO Agent" im DSM-Hauptmenue (nur Administratoren): DSM ruft
# /webman/3rdparty/RIMPERIOAgent/index.cgi, das startet "rimperio-agent dsm-ui"
# (agent/internal/core/dsmui.go: Zustand, Server/Einladung aendern, Neustart).
APP_ID = "com.rimperio.agent"
UI_CONFIG = {".url": {APP_ID: {
    "type": "url", "title": "RIMPERIO Agent", "desc": "Zustand und Verbindung des RIMPERIO-Agents",
    "icon": "images/icon_{0}.png", "url": "/webman/3rdparty/RIMPERIOAgent/index.cgi",
    "allUsers": False, "grantPrivilege": "local", "advanceGrantPrivilege": True,
}}}
ICON_SIZES = (16, 24, 32, 48, 64, 72, 256)
# Entwickler und Herausgeber wie beim Windows-Agent (MSI "Manufacturer", versioninfo "CompanyName").
AUTHOR = "Phydran6"
AUTHOR_URL = "https://github.com/Phydran6"
PROJECT_URL = AUTHOR_URL + "/RIMPERIO-Server"
DESC_GER = ("Verbindet dieses NAS mit RIMPERIO: Live-Werte, Inventur, Befehle, Checks und Logs. Zustand, "
            "Server-Adresse und Einladung: App „RIMPERIO Agent“ im Hauptmenü. Updates: neues Paket aus RIMPERIO "
            "(Geräte → NAS → „RIMPERIO auf dem NAS“).")

INDEX_CGI = r"""#!/bin/sh
# RIMPERIO Agent - Seite im DSM-Hauptmenue (CGI). Die Arbeit macht das Agent-Programm.
PKGVAR="/var/packages/RIMPERIOAgent/var"
export RIMPERIO_HOME="$PKGVAR" RIMPERIO_PACKAGE=synology
B="$PKGVAR/bin/rimperio-agent"
if [ -x "$B" ] && "$B" help 2>&1 | grep -q "dsm-ui"; then
  exec "$B" dsm-ui
fi
printf 'Status: 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\n\r\n'
printf '<!doctype html><meta charset="utf-8"><title>RIMPERIO Agent</title><body style="font:14px system-ui;padding:20px">'
if [ -x "$B" ]; then
  printf '<h1>RIMPERIO Agent</h1><p>Das Agent-Programm ist zu alt f&uuml;r diese Seite. Bitte ein neues Paket aus RIMPERIO '
  printf 'herunterladen und hier im Paket-Zentrum unter &bdquo;Manuelle Installation&ldquo; einspielen.</p>'
else
  printf '<h1>RIMPERIO Agent</h1><p>Das Agent-Programm fehlt noch. Im Paket-Zentrum &bdquo;RIMPERIO Agent&ldquo; starten '
  printf '(beim ersten Start l&auml;dt das NAS das Programm, falls es nicht im Paket war).</p>'
fi
printf '<p>Protokoll: %s/agent.log</p></body>' "$PKGVAR"
"""

PREUNINST = r"""#!/bin/sh
# Beim Deinstallieren: beim Server abmelden (Eintrag bleibt, Agent verschwindet).
PKGVAR="${SYNOPKG_PKGVAR:-/var/packages/RIMPERIOAgent/var}"
if [ "${pkgwizard_keep:-}" != "true" ] && [ "$SYNOPKG_PKG_STATUS" = "UNINSTALL" ] && [ -x "$PKGVAR/bin/rimperio-agent" ]; then
  RIMPERIO_HOME="$PKGVAR" "$PKGVAR/bin/rimperio-agent" cleanup >/dev/null 2>&1 || true
fi
exit 0
"""


def _wizard(server: str, secret: str, site: str) -> bytes:
    return json.dumps([{
        "step_title": "Verbindung zu RIMPERIO",
        "items": [{
            "type": "textfield", "desc": "Diese Angaben kommen aus RIMPERIO und passen schon. Ändern nur, wenn "
                                         "das NAS den Server unter einer anderen Adresse erreicht.",
            "subitems": [
                {"key": "wizard_server", "desc": "Server-Adresse", "defaultValue": server,
                 "validator": {"allowBlank": False}},
                {"key": "wizard_secret", "desc": "Einladung (Zugangsschlüssel)", "defaultValue": secret,
                 "validator": {"allowBlank": False}},
                {"key": "wizard_site", "desc": "Standort", "defaultValue": site or "Standard"},
            ]}, {
            "type": "singleselect", "desc": "Zertifikat des Servers",
            "subitems": [
                {"key": "wizard_secure", "desc": "prüfen (empfohlen)", "defaultValue": True},
                {"key": "wizard_insecure", "desc": "nicht prüfen (selbst signiertes Zertifikat)", "defaultValue": False},
            ]}],
    }], ensure_ascii=False, indent=1).encode()


async def build_spk(server: str, secret: str, site: str = "Standard", insecure: bool = False) -> Dict[str, object]:
    """Baut das .spk. Liefert {"data": bytes, "filename": str, "binaries": [...], "version": str}."""
    version = _spk_version()
    binaries = {}
    for arch in ARCHES:
        data = await _binary(arch)
        if data:
            binaries[arch] = data

    # package.tgz: Programme (falls vorhanden)
    pkg = io.BytesIO()
    with gzip.GzipFile(fileobj=pkg, mode="wb", mtime=MTIME) as gz, tarfile.open(fileobj=gz, mode="w") as t:
        for arch, data in binaries.items():
            _add(t, f"bin/rimperio-agent-linux-{arch}", data, 0o755)
        _add(t, "README.txt", ("RIMPERIO Agent für Synology DSM\nKonfiguration und Protokoll: "
                               "/var/packages/RIMPERIOAgent/var\n").encode())
        # DSM-App (Hauptmenue): ui/ wird nach /webman/3rdparty/RIMPERIOAgent verlinkt.
        _add(t, "ui/config", json.dumps(UI_CONFIG, ensure_ascii=False, indent=1).encode())
        _add(t, "ui/index.cgi", INDEX_CGI.encode(), 0o755)
        for size in ICON_SIZES:
            icon = ASSETS / f"spk-icon-{256 if size > 72 else 72}.png"
            if icon.exists():
                _add(t, f"ui/images/icon_{size}.png", icon.read_bytes())
    info = {
        "package": PACKAGE, "version": version, "os_min_ver": "7.0-40000", "arch": "noarch",
        "displayname": "RIMPERIO Agent", "maintainer": AUTHOR, "distributor": AUTHOR,
        "description": DESC_GER, "description_ger": DESC_GER,
        "description_enu": "Connects this NAS to RIMPERIO: live metrics, inventory, commands, checks and logs. "
                           "Status, server address and invitation: app “RIMPERIO Agent” in the main menu.",
        "maintainer_url": AUTHOR_URL, "distributor_url": PROJECT_URL,
        "support_url": PROJECT_URL + "/blob/main/docs/rmm/nas.md", "thirdparty": "yes",
        "startable": "yes", "ctl_stop": "yes", "silent_upgrade": "yes", "install_dep_services": "",
        "dsmuidir": "ui", "dsmappname": APP_ID,
        "checksum": "",
    }
    # INFO ist key="value" je Zeile - ein " im Wert wuerde die Zeile fuer DSM zerbrechen.
    info_txt = "".join(f'{k}="{str(v).replace(chr(34), chr(39))}"\n' for k, v in info.items() if v != "")

    def fill(text: str) -> bytes:
        return (text.replace("__SERVER__", server).replace("__SECRET__", secret).replace("__SITE__", site or "Standard")
                .replace("__INSECURE__", "true" if insecure else "false").replace("__BASE_URL__", RELEASE_BASE)).encode()

    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as spk:
        _add(spk, "INFO", info_txt.encode())
        _add(spk, "package.tgz", pkg.getvalue())
        _add(spk, "conf/privilege", json.dumps({"defaults": {"run-as": "package"}}).encode())
        _add(spk, "conf/resource", b"{}")
        for name in ("preinst", "preuninst", "postuninst", "preupgrade", "postupgrade"):
            _add(spk, f"scripts/{name}", (PREUNINST.encode() if name == "preuninst" else NOOP.encode()), 0o755)
        _add(spk, "scripts/postinst", fill(POSTINST), 0o755)
        _add(spk, "scripts/start-stop-status", fill(START_STOP), 0o755)
        _add(spk, "WIZARD_UIFILES/install_uifile", _wizard(server, secret, site))
        _add(spk, "WIZARD_UIFILES/install_uifile_ger", _wizard(server, secret, site))
        for size, name in ((72, "PACKAGE_ICON.PNG"), (256, "PACKAGE_ICON_256.PNG")):
            icon = ASSETS / f"spk-icon-{size}.png"
            if icon.exists():
                _add(spk, name, icon.read_bytes())
    data = out.getvalue()
    return {"data": data, "filename": f"RIMPERIO-Agent-{version}-noarch.spk", "md5": hashlib.md5(data).hexdigest(),
            "binaries": sorted(binaries), "version": version}


# -----------------------------------------------------------------------------
# Paketquelle fuer das DSM-Paketzentrum (app/routes/dsmsource.py)
# -----------------------------------------------------------------------------
# DSM fragt die Quelle regelmaessig ab ("Automatisch aktualisieren"). Das Paket
# dort traegt KEINE Einladung: Ein Update behaelt die Anmeldung des NAS (postinst
# schreibt die Konfiguration nur beim ersten Mal), eine Neuinstallation aus der
# Quelle fragt die Einladung im Assistenten ab.
SOURCE_CACHE_SECONDS = 3600
# Hoechstens so viele Server-Adressen im Speicher. Die Paketquelle ist ohne
# Anmeldung erreichbar, und die Adresse kommt (ohne SITE_URL) aus dem Host-Kopf
# der Anfrage: ohne Obergrenze haette jeder mit wechselnden Host-Koepfen ein
# Paket von mehreren MB nach dem anderen in den Speicher legen lassen.
SOURCE_CACHE_MAX = 4
_source_cache: Dict[str, tuple] = {}


async def source_spk(server: str) -> Dict[str, object]:
    """Paket ohne Einladung fuer die Paketquelle (je Server-Adresse eine Stunde zwischengespeichert)."""
    hit = _source_cache.get(server)
    if hit and time.time() - hit[0] < SOURCE_CACHE_SECONDS and hit[1]["version"] == _spk_version():
        return hit[1]
    spk = await build_spk(server, "", "Standard", False)
    _source_cache.pop(server, None)
    while len(_source_cache) >= SOURCE_CACHE_MAX:
        _source_cache.pop(min(_source_cache, key=lambda k: _source_cache[k][0]), None)
    _source_cache[server] = (time.time(), spk)
    return spk


def source_catalog(spk: Dict[str, object], base: str) -> dict:
    """Antwort im Format der Synology-Paketquellen (wie spkrepo/SynoCommunity)."""
    files = f"{base}/api/dsm/packages"
    return {"keyrings": [], "packages": [{
        "package": PACKAGE, "version": spk["version"], "dname": "RIMPERIO Agent", "desc": DESC_GER,
        "price": 0, "download_count": 0, "recent_download_count": 0,
        "link": f"{files}/{spk['filename']}", "size": len(spk["data"]), "md5": spk["md5"],
        "thumbnail": [f"{files}/icon_72.png", f"{files}/icon_256.png"], "thumbnail_retina": [], "snapshot": [],
        "qinst": False, "qstart": True, "qupgrade": True, "depsers": None, "deppkgs": None, "conflictpkgs": None,
        "start": True, "maintainer": AUTHOR, "maintainer_url": AUTHOR_URL, "distributor": AUTHOR,
        "distributor_url": PROJECT_URL, "support_url": PROJECT_URL + "/blob/main/docs/rmm/nas.md",
        "changelog": f"Version {spk['version']}: {PROJECT_URL}/blob/main/docs/changelog/releases.md",
        "thirdparty": True, "category": 0, "subcategory": 0, "type": 0, "beta": False,
        "silent_install": False, "silent_uninstall": False, "silent_upgrade": True,
    }]}


def icon(size: int) -> Optional[bytes]:
    path = ASSETS / f"spk-icon-{256 if size > 72 else 72}.png"
    return path.read_bytes() if path.exists() else None
