# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2027.01.01.20.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Patchmanagement: Versionsvergleich, Update, Rueckfall
# ==============================================================================
"""
Vergleicht den installierten Stand mit dem Stand auf GitHub und stoesst Update
bzw. Rueckfall an.

Aufgabenteilung:

* Dieses Modul redet mit GitHub, liest den Zustand vom Host und startet das
  Wartungsskript. Es fuehrt selbst *keine* Docker-Befehle aus.
* Das eigentliche Update macht `scripts/rimperio-update.sh` auf dem Host. Den
  Start uebernimmt der Host-Helfer rimperio-hostd (Aktion update.start); das
  Backend selbst hat seit 0.46 keinen Zugriff mehr auf den Host.

Zustandsfuehrung: Das Skript schreibt fortlaufend nach
`<install>/data/update-state.json`. Die Oberflaeche fragt diesen Zustand ab.
Das ist bewusst eine Datei auf dem Host und keine Tabelle in der Datenbank -
waehrend eines Updates ist die Datenbank zeitweise nicht erreichbar.
"""

import asyncio
import hashlib
import hmac
import logging
import os
import re
import time
from pathlib import Path
from typing import Optional

import httpx
from sqlalchemy import select

from .config import settings
from . import hostd, hostexec, releasetrust
from .versioning import compare_versions, is_newer, is_prerelease, version_key
from .events import UPDATE_AVAILABLE, bus

logger = logging.getLogger("rimperio.updater")

# Repository, gegen das geprueft wird. Ueberschreibbar fuer Forks/Testzweige.
REPO_SLUG = os.getenv("RIMPERIO_REPO_SLUG", "Phydran6/RIMPERIO-Server")
REPO_BRANCH = os.getenv("RIMPERIO_BRANCH", "main")
REPO_URL = os.getenv("RIMPERIO_REPO", f"https://github.com/{REPO_SLUG}.git")

_API = "https://api.github.com"

# GitHub erlaubt ohne Anmeldung 60 Anfragen pro Stunde - deshalb zwischenspeichern.
_REMOTE_CACHE_TTL = int(os.getenv("UPDATE_CHECK_CACHE_SECONDS", "900"))
_remote_cache: Optional[dict] = None
_remote_cache_expires: float = 0.0

# Das Wartungsskript liegt in der Installation (server/backend/scripts/); der
# Host-Helfer legt es vor jedem Lauf frisch unter /var/lib/rimperio-hostd ab.
SCRIPT_SOURCE = Path(__file__).resolve().parent.parent / "scripts" / "rimperio-update.sh"


# =============================================================================
# Installierter Stand (Host)
# =============================================================================
async def local_state() -> dict:
    """Was ist gerade installiert? Version, Git-Stand, Verzeichnis."""
    paths = hostexec.host_paths()
    state = {
        "version": settings.app_version,
        "install_dir": paths["install_dir"],
        "branch": REPO_BRANCH,
        "commit": None,
        "commit_short": None,
        "commit_date": None,
        "is_git": False,
        "host_access": hostexec.host_available(),
        "note": "",
        # Nimmt der Host nur unterschriebene Releases? (rimperio-trust.sh)
        "signing": {"enforced": False, "keys": [], "passkeys": [], "verified": False},
    }

    if not state["host_access"]:
        state["note"] = ("Der Host-Helfer (rimperio-hostd) ist nicht erreichbar - Version stammt "
                         "aus dem laufenden Container. Update über die Oberfläche ist nicht möglich.")
        return state

    # Ein Aufruf: Version, Commit und Datum liest der Host-Helfer ohne root.
    try:
        info = await hostd.call("install.info", timeout=20.0) or {}
    except hostd.HostdError as exc:
        state["note"] = f"Der Zustand der Installation auf dem Host war nicht lesbar: {exc}"
        return state

    signing = info.get("signing") or {}
    state["signing"] = {"enforced": bool(signing.get("enforced")), "keys": list(signing.get("keys") or []),
                        "passkeys": [{k: p.get(k) for k in ("name", "rp", "origin", "fingerprint")}
                                     for p in signing.get("passkeys") or []],
                        "verified": bool(signing.get("manifest"))
                        and releasetrust.parse(str(signing["manifest"])).get("commit") == str(info.get("commit") or "").strip()}
    version = str(info.get("version") or "").strip()
    commit = str(info.get("commit") or "").strip()
    if version:
        state["version"] = version
    if commit:
        state["is_git"] = True
        state["commit"] = commit
        state["commit_short"] = commit[:7]
        state["commit_date"] = str(info.get("commit_date") or "").strip() or None
    else:
        state["note"] = ("Die Installation ist kein Git-Repository. Das Update holt die "
                         "Dateien dann per frischem Clone von GitHub.")

    return state


# =============================================================================
# Stand auf GitHub
# =============================================================================
async def remote_state(force: bool = False, ref: str = "") -> dict:
    """Neuester Stand im Repository. Ergebnis wird zwischengespeichert.

    `ref` ist der Zweig, das Tag oder der Commit, gegen den geprueft wird. Leer
    bedeutet: der eingestellte Kanal entscheidet (siehe `resolve_target_ref`).
    """
    global _remote_cache, _remote_cache_expires

    target = (ref or REPO_BRANCH).strip() or REPO_BRANCH

    # Der Zwischenspeicher gilt nur fuer denselben Bezugspunkt - sonst
    # antwortet eine Abfrage fuer ein Tag mit dem Stand des Zweiges.
    if (not force and _remote_cache and time.time() < _remote_cache_expires
            and _remote_cache.get("ref") == target):
        return _remote_cache

    info = {
        "repo": REPO_SLUG,
        "branch": REPO_BRANCH,
        "ref": target,
        "reachable": False,
        "commit": None,
        "commit_short": None,
        "commit_date": None,
        "commit_message": None,
        "version": None,
        "error": None,
        "checked_at": time.time(),
    }

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "RIMPERIO-Updater"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with httpx.AsyncClient(timeout=12.0, headers=headers) as client:
            response = await client.get(f"{_API}/repos/{REPO_SLUG}/commits/{target}")
            if response.status_code == 404:
                info["error"] = f"Repository, Zweig oder Release nicht gefunden ({REPO_SLUG}@{target})."
                return _cache_remote(info)
            if response.status_code in (403, 429):
                # Anonym erlaubt GitHub 60 API-Abfragen pro Stunde und
                # oeffentlicher IP - geteilt mit allem anderen hinter derselben
                # Leitung. Die VERSION-Datei kommt ueber raw.githubusercontent.com,
                # das nicht unter dieses Limit faellt. Damit bleibt der Vergleich
                # moeglich, nur der Commit fehlt.
                return _cache_remote(await _version_only(client, info, target, (
                    "GitHub-API-Limit erreicht (60 anonyme Abfragen pro Stunde je IP) - "
                    "verglichen wird nur die VERSION-Datei. Mit GITHUB_TOKEN entfällt das.")))
            response.raise_for_status()
            data = response.json()

            info["reachable"] = True
            info["commit"] = data.get("sha")
            info["commit_short"] = (data.get("sha") or "")[:7] or None
            commit = data.get("commit") or {}
            info["commit_message"] = (commit.get("message") or "").strip().splitlines()[0] if commit.get("message") else None
            info["commit_date"] = ((commit.get("committer") or {}).get("date")
                                   or (commit.get("author") or {}).get("date"))

            # VERSION-Datei ist optional - fehlt sie, bleibt der Commit der Massstab.
            try:
                raw = await client.get(
                    f"https://raw.githubusercontent.com/{REPO_SLUG}/{target}/VERSION"
                )
                if raw.status_code == 200 and raw.text.strip():
                    info["version"] = raw.text.strip().splitlines()[0].strip()
            except httpx.HTTPError:
                pass

    except httpx.HTTPError as exc:
        info["error"] = f"GitHub nicht erreichbar: {exc}"
    except Exception as exc:                                   # defensiv
        info["error"] = f"Update-Pruefung fehlgeschlagen: {exc}"

    return _cache_remote(info)


async def _version_only(client: "httpx.AsyncClient", info: dict, target: str, note: str) -> dict:
    """Rueckfall ohne GitHub-API: nur die VERSION-Datei des Bezugspunkts lesen."""
    try:
        raw = await client.get(f"https://raw.githubusercontent.com/{REPO_SLUG}/{target}/VERSION")
        if raw.status_code == 200 and raw.text.strip():
            info["reachable"] = True
            info["version"] = raw.text.strip().splitlines()[0].strip()
            info["note"] = note
            return info
    except httpx.HTTPError:
        pass
    info["error"] = ("GitHub hat die Anfrage abgelehnt (Limit fuer anonyme Abfragen), und die "
                     "VERSION-Datei war auch nicht lesbar. Spaeter erneut versuchen oder GITHUB_TOKEN setzen.")
    return info


_branch_version_cache: Optional[str] = None
_branch_version_expires: float = 0.0


async def branch_version(force: bool = False) -> Optional[str]:
    """VERSION auf dem Zweig - eigener kleiner Zwischenspeicher.

    Gebraucht, wenn der Kanal auf ein Release zeigt: dann soll die Seite
    trotzdem sagen koennen, dass auf dem Zweig schon etwas Neueres liegt, fuer
    das nur noch kein Release angelegt wurde. Sonst steht dort "entspricht
    GitHub", obwohl GitHub laengst weiter ist.
    """
    global _branch_version_cache, _branch_version_expires
    if not force and time.time() < _branch_version_expires:
        return _branch_version_cache
    version = None
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            raw = await client.get(
                f"https://raw.githubusercontent.com/{REPO_SLUG}/{REPO_BRANCH}/VERSION")
            if raw.status_code == 200 and raw.text.strip():
                version = raw.text.strip().splitlines()[0].strip()
    except Exception:                                               # defensiv
        version = None
    _branch_version_cache = version
    _branch_version_expires = time.time() + (_REMOTE_CACHE_TTL if version else 60)
    return version


def _cache_remote(info: dict) -> dict:
    global _remote_cache, _remote_cache_expires
    _remote_cache = info
    # Fehlschlaege nur kurz merken, damit ein Klick auf "Erneut pruefen" hilft.
    _remote_cache_expires = time.time() + (_REMOTE_CACHE_TTL if info.get("reachable") else 60)
    return info


# =============================================================================
# Gesamtbild
# =============================================================================
def parse_version(value: str) -> Optional[tuple]:
    """Sortierschluessel einer Version (SemVer oder altes Zeitstempel-Schema).

    Unlesbares -> None. Die Regeln stehen in `versioning.py`: jede SemVer-
    Version (ab 0.0.1) gilt als neuer als jeder alte Zeitstempel.
    """
    return version_key(value)


def compare(local: dict, remote: dict) -> tuple:
    """Ist ein Update da? Gibt (verfuegbar, Begruendung, Verhaeltnis) zurueck.

    Das Verhaeltnis ist eines von: 'behind' (der Server hinkt hinterher, es gibt
    also wirklich ein Update), 'same', 'ahead' (der Server ist NEUER als das,
    worauf der Kanal zeigt) oder 'unknown'.

    Warum die Reihenfolge zaehlt und nicht blosse Ungleichheit: Der Kanal
    'stabil' zeigt auf das neueste veroeffentlichte Release. Bleibt das
    Release-Anlegen mal aus, ist dieses Release aelter als der installierte
    Stand. Ein reiner Ungleichheitsvergleich meldet dann 'Update verfuegbar'
    und das Einspielen faehrt den Server in Wahrheit zurueck - ein Downgrade,
    als Update getarnt. Genau das darf nicht passieren.
    """
    if not remote.get("reachable"):
        return False, (remote.get("error") or "Stand auf GitHub unbekannt."), "unknown"

    local_version = parse_version(local.get("version"))
    remote_version = parse_version(remote.get("version"))

    # 1. Versionsstaende, sofern beide lesbar: die tragen die Reihenfolge.
    order = compare_versions(remote.get("version"), local.get("version"))
    if order is not None:
        if order > 0:
            return True, "Auf GitHub liegt ein neuerer Stand.", "behind"
        if order < 0:
            return False, (
                f"Der installierte Stand ({local.get('version')}) ist NEUER als das, "
                f"worauf der eingestellte Kanal zeigt ({remote.get('version')}). "
                f"Einspielen waere ein Rueckschritt. Fehlt ein Release fuer den "
                f"aktuellen Stand?"
            ), "ahead"
        # Gleiche Version: der Commit entscheidet (Zweig weitergelaufen,
        # ohne dass die VERSION-Datei angehoben wurde).

    # 2. Gleiche oder unlesbare Version: Commits vergleichen.
    if local.get("commit") and remote.get("commit"):
        if local["commit"] == remote["commit"]:
            return False, "Der installierte Stand entspricht GitHub.", "same"
        # Ohne Versionsangabe laesst sich die Richtung nicht bestimmen - dann
        # gilt "es gibt etwas anderes", so wie bisher.
        if local_version and remote_version and local_version == remote_version:
            return True, ("Gleiche Version, aber ein anderer Commit - auf dem Zweig "
                          "liegt Neues."), "behind"
        return True, "Auf GitHub liegt ein anderer Stand.", "behind"

    # 3. Nur die Versionsdatei ist lesbar.
    if remote_version and not local_version:
        return True, "Auf GitHub steht eine Version, hier ist keine lesbar.", "unknown"
    if remote.get("version"):
        available = remote["version"] != local.get("version")
        return available, ("Auf GitHub steht eine andere Version." if available
                           else "Die Version entspricht dem Stand auf GitHub."), \
            ("behind" if available else "same")

    return False, "Kein Vergleich moeglich (weder Commit noch VERSION-Datei lesbar).", "unknown"


async def version_check(force: bool = False) -> dict:
    """Nur der Versionsvergleich - ohne Sicherungen und Laufzustand.

    Der Systemcheck nutzt diesen schlanken Weg; die Update-Seite das volle Bild.
    """
    channel = await load_channel()
    ref = await resolve_target_ref(channel)
    local = await local_state()
    remote = await remote_state(force=force, ref=ref)
    available, reason, relation = compare(local, remote)
    return {"local": local, "remote": remote, "channel": channel,
            "update_available": available, "reason": reason, "relation": relation}


async def update_status(force: bool = False) -> dict:
    """Installierter Stand + GitHub-Stand + Bewertung + laufender Vorgang.

    `force` kommt nur vom Knopf "Auf Updates pruefen" - dann auch die
    Release-Liste frisch. Der Beobachter (alle 120 s) nutzt version_check und
    laesst sie im Zwischenspeicher: sonst waere das GitHub-Limit fuer anonyme
    Abfragen (60 pro Stunde) allein durch ihn erschoepft.
    """
    channel = await load_channel()
    ref = await resolve_target_ref(channel, force=force)
    local = await local_state()
    remote = await remote_state(force=force, ref=ref)
    run = await read_run_state()
    backups = await list_backups()
    available, reason, relation = compare(local, remote)

    # Zeigt der Kanal auf ein Release, kann der Zweig schon weiter sein.
    unreleased = None
    if ref != REPO_BRANCH:
        newest = await branch_version(force=force)
        reference = remote.get("version") or ""
        if newest and is_newer(newest, reference):
            unreleased = {"version": newest, "branch": REPO_BRANCH}

    signing = local.get("signing") or {}
    unsigned = await unsigned_release() if signing.get("enforced") else None
    oneliner = (f"curl -sSL https://raw.githubusercontent.com/{REPO_SLUG}/{REPO_BRANCH}/install.sh "
                f"| sudo bash -s -- update -y")
    if ref != REPO_BRANCH:
        oneliner += f" --ref {ref}"
    if signing.get("enforced"):
        # Kein frisch geladenes Skript als root - das installierte prueft die Unterschrift.
        paths = hostexec.host_paths()
        oneliner = f"sudo bash {paths['install_dir']}/server/backend/scripts/rimperio-update.sh apply --dir {paths['install_dir']}"

    return {
        "local": local,
        "remote": remote,
        "channel": channel,
        "target_ref": ref,
        "update_available": available,
        "reason": reason,
        # 'behind' | 'same' | 'ahead' | 'unknown' - die Oberflaeche zeigt bei
        # 'ahead' keinen Update-Knopf, sondern den Hinweis auf das fehlende Release.
        "relation": relation,
        "is_downgrade": relation == "ahead",
        "repo_url": REPO_URL,
        "run": run,
        "backups": backups,
        "can_update": bool(local.get("host_access")),
        "webhook": webhook_info(),
        "watcher": {"interval_seconds": WATCH_INTERVAL, "enabled": WATCH_ENABLED},
        "oneliner": oneliner,
        # Neuerer Stand auf dem Zweig, fuer den es noch kein Release gibt.
        "unreleased": unreleased,
        # Neueres Release, das der Besitzer noch nicht unterschrieben hat.
        "unsigned": unsigned,
        # Fuer das Terminal auf der Update-Seite: genau die Zeile, die nach dem
        # Enter auf dem Host laeuft (Sicherungs-Schalter wird dort umgesetzt).
        "command": build_command("apply", database_backup=True, ref=ref),
        "install_dir": hostexec.host_paths()["install_dir"],
    }


# =============================================================================
# Laufender Vorgang
# =============================================================================
async def _update_state(**params) -> Optional[dict]:
    """Zustand und Protokoll des Wartungslaufs vom Host-Helfer (None = nicht erreichbar)."""
    if not hostexec.host_available():
        return None
    try:
        return await hostd.call("update.state", timeout=20.0, **params) or {}
    except hostd.HostdError as exc:
        logger.debug("update.state: %s", exc)
        return None


async def read_run_state() -> dict:
    """Liest den Zustand des letzten/laufenden Wartungslaufs vom Host."""
    result = await _update_state()
    if result is None:
        return {"status": "unknown", "message": "Kein Zugriff auf den Host (rimperio-hostd)."}
    state = result.get("state")
    if not state:
        return {"status": "idle", "message": "Bisher kein Update ueber die Oberflaeche gelaufen."}
    if not isinstance(state, dict):
        return {"status": "unknown", "message": "Zustandsdatei hat ein unerwartetes Format."}
    return state


async def read_run_log(lines: int = 200) -> list:
    """Die letzten Zeilen des Wartungsprotokolls."""
    result = await _update_state(lines=max(1, min(int(lines), 2000)))
    if not result:
        return []
    return [str(line) for line in (result.get("tail") or [])][-lines:]


async def log_size() -> int:
    """Wie gross ist das Wartungsprotokoll gerade? (Bytes, 0 wenn es fehlt.)"""
    result = await _update_state()
    try:
        return int((result or {}).get("log_size") or 0)
    except (TypeError, ValueError):
        return 0


async def read_log_from(offset: int, limit_bytes: int = 65536) -> tuple:
    """Alles, was seit `offset` dazugekommen ist. Gibt (Text, neuer Offset).

    Damit laesst sich das Protokoll wie ein `tail -f` mitlesen, ohne die ganze
    Datei bei jedem Takt erneut durch den Host zu schleusen - waehrend eines
    Updates schreibt das Skript zuegig, und die Datei wird schnell gross.

    Wird die Datei kleiner als der Offset (ein neuer Lauf faengt von vorne an),
    beginnt das Mitlesen wieder bei Null - das erledigt der Host-Helfer.
    """
    result = await _update_state(offset=max(0, int(offset)), limit=int(limit_bytes))
    if not result or "next_offset" not in result:
        try:
            size = int((result or {}).get("log_size") or 0)
        except (TypeError, ValueError):
            size = 0
        return "", (0 if size < offset else offset)
    return str(result.get("chunk") or ""), int(result["next_offset"])


async def stream_run_log(poll_seconds: float = 1.0, idle_stop_seconds: float = 900.0):
    """Server-Sent Events mit der laufenden Ausgabe des Wartungslaufs.

    Wozu: Ein Fortschrittsbalken sagt "43 %". Er sagt nicht, *woran* es gerade
    haengt - und wenn etwas schiefgeht, sagt er gar nichts. Wer zusehen kann,
    wie `docker compose build` durchlaeuft, weiss im Fehlerfall sofort, wo es
    klemmte, statt hinterher zu raten.

    Der Strom endet von selbst, wenn der Lauf fertig ist und danach eine Weile
    nichts mehr kommt - ein offener Kanal, an dem niemand mehr haengt, soll
    nicht ewig weiterlaufen.
    """
    import json as _json

    offset = 0
    quiet_for = 0.0
    finished_at: Optional[float] = None

    # Erst den bisherigen Stand nachreichen, damit wer spaeter dazukommt den
    # Anfang nicht verpasst.
    history = await read_run_log(lines=400)
    if history:
        payload = _json.dumps({"lines": history, "initial": True}, ensure_ascii=False)
        yield f"event: update.output\ndata: {payload}\n\n"
        offset = await log_size()

    while True:
        chunk, offset = await read_log_from(offset)
        if chunk:
            quiet_for = 0.0
            lines = [line.rstrip() for line in chunk.splitlines() if line.strip()]
            if lines:
                payload = _json.dumps({"lines": lines, "initial": False}, ensure_ascii=False)
                yield f"event: update.output\ndata: {payload}\n\n"
        else:
            quiet_for += poll_seconds
            if quiet_for >= 15.0:
                quiet_for = 0.0
                yield ": heartbeat\n\n"

        state = await read_run_state()
        payload = _json.dumps(state, ensure_ascii=False, default=str)
        yield f"event: update.state\ndata: {payload}\n\n"

        if state.get("status") not in ("running", "unknown"):
            # Fertig - aber noch kurz dranbleiben, damit die letzten Zeilen
            # sicher ankommen.
            finished_at = finished_at or time.time()
            if time.time() - finished_at > 10:
                yield "event: update.done\ndata: {}\n\n"
                return
        else:
            finished_at = None

        await asyncio.sleep(poll_seconds)


async def list_backups() -> list:
    """Vorhandene Sicherungen (fuer den Rueckfall), neueste zuerst, hoechstens 20."""
    if not hostexec.host_available():
        return []
    try:
        result = await hostd.call("update.backups", timeout=30.0) or {}
    except hostd.HostdError as exc:
        logger.debug("update.backups: %s", exc)
        return []

    backups = []
    for item in result.get("backups") or []:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        backups.append({
            "name": name,
            "size": item.get("size"),
            "created_at": meta.get("created_at"),
            "version": meta.get("version"),
            "commit": meta.get("commit"),
            "database_dump": bool(meta.get("database_dump")),
        })
    return backups


# =============================================================================
# Wartungslauf starten
# =============================================================================
def build_command(action: str, database_backup: bool = True,
                  backup_name: str = "", ref: str = "") -> list:
    """Die Befehlszeile, die auf dem Host laeuft - zur Anzeige.

    Gestartet wird ueber den Host-Helfer (update.start), der dieselbe Zeile
    selbst zusammensetzt (Repository und Zweig aus /etc/rimperio-hostd).
    """
    paths = hostexec.host_paths()
    command = [
        "/bin/bash", paths["script"], action,
        "--dir", paths["install_dir"],
        "--repo", REPO_URL,
        "--branch", REPO_BRANCH,
    ]
    if action == "apply":
        command.append("--db-backup" if database_backup else "--no-db-backup")
        if ref and ref != REPO_BRANCH:
            if not _GIT_REF_RE.match(ref) or ".." in ref:
                raise ValueError("Ungültige Versionsangabe.")
            command.extend(["--ref", ref])
    if action == "rollback" and backup_name:
        command.extend(["--backup", backup_name])
    return command


async def start_run(action: str, database_backup: bool = True,
                    backup_name: str = "", ref: str = "") -> dict:
    """Startet `apply`, `rollback` oder `refresh` (Basis-Images) auf dem Host.

    Kehrt sofort zurueck - der Lauf ersetzt waehrenddessen diesen Container.
    """
    if action not in ("apply", "rollback", "refresh"):
        raise ValueError(f"Unbekannte Aktion: {action}")

    # Cluster: kein Update nur auf diesem Knoten - der Hostdienst fuehrt ein
    # rollierendes Update aus (erst der Standby, dann Wechsel, dann zieht der
    # andere nach). Ein Rueckfall nur hier wuerde die Knoten auseinanderbringen.
    from . import cluster
    if cluster.ENABLED and action in ("apply", "rollback"):
        if action == "rollback":
            return {"started": False,
                    "error": ("Im Cluster gibt es keinen Rückfall nur auf einem Knoten. "
                              "Auf einen älteren Stand: rimperio-cluster update <Version> "
                              "auf einem Knoten (rollierend).")}
        target = (ref or await resolve_target_ref(await load_channel())).strip()
        try:
            cluster.write_request("rolling-update", target)
        except ValueError:
            return {"started": False,
                    "error": (f"Im Cluster wird nur auf ein Release oder einen festen Commit "
                              f"aktualisiert ('{target}' ist keins) - Kanal 'stable' oder "
                              f"'pinned' wählen.")}
        except OSError as exc:
            return {"started": False, "error": f"Cluster-Dienst nicht erreichbar: {exc}"}
        logger.warning("Rollierendes Cluster-Update auf %s angefordert", target)
        return {"started": True, "action": action, "unit": "rimperio-cluster",
                "message": (f"Rollierendes Update auf {target}: zuerst der Standby, dann der "
                            f"Wechsel, danach zieht der andere Knoten nach. Die Oberfläche "
                            f"bleibt erreichbar - Verlauf unter RIMPERIO-Server → Cluster.")}

    if not hostexec.host_available():
        return {"started": False, "error": hostd.UNAVAILABLE}

    running = await read_run_state()
    if running.get("status") == "running":
        return {"started": False,
                "error": "Es laeuft bereits ein Wartungsvorgang.",
                "run": running}

    if action == "apply":
        # Welchen Stand holen? Ohne Angabe der Zweig, sonst das gewaehlte Release.
        ref = (ref or await resolve_target_ref(await load_channel())).strip()
        if ref and ref != REPO_BRANCH and (not _GIT_REF_RE.match(ref) or ".." in ref):
            raise ValueError("Ungültige Versionsangabe.")

    # Der Host-Helfer legt das Wartungsskript aus der Installation ab, haengt
    # das vorige Protokoll als .1 weg und startet den Lauf als eigene
    # systemd-Unit (ueberlebt das Neu-Erzeugen dieses Containers).
    try:
        result = await hostd.call(
            "update.start", timeout=60.0, mode=action,
            ref=ref if action == "apply" and ref != REPO_BRANCH else "",
            db_backup=bool(database_backup),
            backup=backup_name if action == "rollback" else "")
    except hostd.HostdError as exc:
        return {"started": False, "error": str(exc)}
    unit = str((result or {}).get("unit") or "")

    logger.warning("Wartungslauf '%s' gestartet (Unit %s)", action, unit)
    return {"started": True, "action": action, "unit": unit,
            "message": ("Update laeuft. Die Oberflaeche ist waehrenddessen kurz nicht "
                        "erreichbar - diese Seite meldet sich von selbst zurueck."
                        if action == "apply" else
                        "Basis-Images werden aufgefrischt." if action == "refresh" else
                        "Rueckfall laeuft. Die Oberflaeche ist waehrenddessen kurz nicht erreichbar.")}


# =============================================================================
# Kanal: welchen Stand soll dieser Server ueberhaupt fahren?
# =============================================================================
"""
Nicht jeder will immer den letzten Commit. Drei Moeglichkeiten:

* `stable`  - das zuletzt veroeffentlichte Release (GitHub Release, kein Prerelease).
  Das ist die Voreinstellung fuer alle, die einfach nur einen Server betreiben.
* `edge`    - der Kopf des Zweiges. Alles, was gepusht wird, steht sofort bereit.
* `pinned`  - genau ein Release/Tag/Commit, festgenagelt. Der Server bleibt dort
  stehen, bis jemand ihn bewusst weiterzieht.

Die Wahl liegt in der settings-Tabelle, damit sie ein Update ueberlebt.
"""

CHANNEL_SETTING_KEY = "update_channel"
_GIT_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,199}$")

CHANNELS = {
    "stable": {
        "label": "Stabil (letztes Release)",
        "label_en": "Stable (latest release)",
        "hint": "Nur veröffentlichte Releases. Empfohlen für den Regelbetrieb.",
    },
    "edge": {
        "label": f"Aktuell ({REPO_BRANCH})",
        "label_en": f"Latest ({REPO_BRANCH})",
        "hint": "Jeder Push landet sofort als Angebot hier. Für Test- und Entwicklungsserver.",
    },
    "pinned": {
        "label": "Festgelegte Version",
        "label_en": "Pinned version",
        "hint": "Ein bestimmtes Release oder Tag. Der Server bleibt darauf stehen.",
    },
}

DEFAULT_CHANNEL = {"channel": "stable", "ref": "", "auto_offer": True}


async def load_channel() -> dict:
    """Liest die Kanal-Einstellung. Faellt auf 'stable' zurueck."""
    from .database import async_session
    from .models import Setting

    try:
        async with async_session() as session:
            row = (await session.execute(
                select(Setting).where(Setting.key == CHANNEL_SETTING_KEY)
            )).scalar_one_or_none()
    except Exception as exc:                                        # DB noch nicht da
        logger.debug("Kanal-Einstellung nicht lesbar (%s) - nehme Standard", exc)
        return dict(DEFAULT_CHANNEL)

    config = dict(DEFAULT_CHANNEL)
    if row and isinstance(row.value, dict):
        config.update({k: v for k, v in row.value.items() if k in DEFAULT_CHANNEL})
    if config["channel"] not in CHANNELS:
        config["channel"] = "stable"
    return config


async def save_channel(channel: str, ref: str = "", auto_offer: bool = True) -> dict:
    """Speichert die Kanal-Einstellung."""
    from .database import async_session
    from .models import Setting

    if channel not in CHANNELS:
        raise ValueError(f"Unbekannter Kanal '{channel}' (erlaubt: {', '.join(CHANNELS)}).")
    ref = (ref or "").strip()
    if channel == "edge" and await _signing_enforced():
        raise ValueError("Dieser Server nimmt nur unterschriebene Releases an. Dem Zweig zu folgen ist damit nicht möglich – "
                         "dafür einen eigenen Testserver nehmen.")
    if channel == "pinned" and not ref:
        raise ValueError("Für eine festgelegte Version fehlt die Angabe, welche.")
    # Der Bezugspunkt geht als Argument an git und in GitHub-Adressen. Ein Wert
    # wie "--upload-pack=..." waere fuer git eine Option statt eines Namens.
    if ref and (not _GIT_REF_RE.match(ref) or ".." in ref or ref.endswith((".lock", "/", "."))):
        raise ValueError("Ungültige Versionsangabe (erlaubt: Zweig, Tag oder Commit).")

    config = {"channel": channel, "ref": ref, "auto_offer": bool(auto_offer)}
    async with async_session() as session:
        row = (await session.execute(
            select(Setting).where(Setting.key == CHANNEL_SETTING_KEY)
        )).scalar_one_or_none()
        if row:
            row.value = config
        else:
            session.add(Setting(key=CHANNEL_SETTING_KEY, value=config,
                                description="Welchen Stand dieser Server fahren soll"))
        await session.commit()

    # Der Zwischenspeicher gilt fuer den alten Bezugspunkt - verwerfen.
    global _remote_cache, _remote_cache_expires
    _remote_cache, _remote_cache_expires = None, 0.0
    bus.clear(UPDATE_AVAILABLE)
    logger.warning("Update-Kanal gesetzt: %s%s", channel, f" ({ref})" if ref else "")
    return config


async def resolve_target_ref(config: Optional[dict] = None, force: bool = False) -> str:
    """Welcher Git-Bezugspunkt gehoert zum eingestellten Kanal?

    `force`: die Release-Liste neu von GitHub holen. Sonst sieht "Auf Updates
    pruefen" ein gerade veroeffentlichtes Release bis zu 15 min lang nicht -
    die Liste lag im Zwischenspeicher, nur der Commit wurde neu abgefragt.
    """
    config = config or await load_channel()
    channel = config.get("channel", "stable")

    if channel == "edge":
        return REPO_BRANCH
    if channel == "pinned":
        return (config.get("ref") or "").strip() or REPO_BRANCH

    latest = await latest_release(force=force)
    if not latest and await _signing_enforced():
        return f"v{settings.app_version}"                # nichts Unterschriebenes da: beim Installierten bleiben
    return (latest or {}).get("tag") or REPO_BRANCH


# =============================================================================
# Releases
# =============================================================================
_releases_cache: Optional[list] = None
_releases_cache_expires: float = 0.0


def _github_headers() -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "RIMPERIO-Updater"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def list_releases(force: bool = False, limit: int = 30) -> dict:
    """Alle Releases des Repositories - fuer die Auswahl in der Oberflaeche.

    Hat das Repository (noch) keine Releases, werden ersatzweise die Tags
    gelistet. Ganz ohne beides bleibt der Zweig die einzige Wahl.
    """
    global _releases_cache, _releases_cache_expires

    channels = [{"id": key, **value} for key, value in CHANNELS.items()]

    if not force and _releases_cache is not None and time.time() < _releases_cache_expires:
        # Die Kanaele gehoeren IMMER dazu. Frueher fehlten sie in der Antwort
        # aus dem Zwischenspeicher - wer die Update-Seite ein zweites Mal
        # oeffnete, sah keine Kanalauswahl mehr, nur noch "Uebernehmen".
        return {"releases": _releases_cache, "cached": True, "repo": REPO_SLUG,
                "branch": REPO_BRANCH, "source": "cache", "error": None,
                "channels": channels}

    releases: list = []
    error = None
    source = "releases"

    try:
        async with httpx.AsyncClient(timeout=15.0, headers=_github_headers()) as client:
            response = await client.get(f"{_API}/repos/{REPO_SLUG}/releases",
                                        params={"per_page": min(limit, 100)})
            if response.status_code == 403:
                error = ("GitHub hat die Anfrage abgelehnt (Limit für anonyme Abfragen). "
                         "GITHUB_TOKEN setzen oder später erneut versuchen.")
            elif response.status_code == 404:
                error = f"Repository nicht gefunden ({REPO_SLUG})."
            else:
                response.raise_for_status()
                for entry in response.json():
                    releases.append({
                        "tag": entry.get("tag_name"),
                        "name": entry.get("name") or entry.get("tag_name"),
                        "published_at": entry.get("published_at") or entry.get("created_at"),
                        "prerelease": bool(entry.get("prerelease")),
                        "draft": bool(entry.get("draft")),
                        "signed": releasetrust.is_signed(entry.get("assets")),
                        "url": entry.get("html_url"),
                        "notes": (entry.get("body") or "").strip()[:4000],
                    })

            # Kein Release veroeffentlicht? Dann sind Tags der naechstbeste Massstab.
            if not releases and not error:
                source = "tags"
                tags = await client.get(f"{_API}/repos/{REPO_SLUG}/tags",
                                        params={"per_page": min(limit, 100)})
                if tags.status_code == 200:
                    for entry in tags.json():
                        releases.append({
                            "tag": entry.get("name"),
                            "name": entry.get("name"),
                            "published_at": None,
                            "prerelease": False,
                            "draft": False,
                            "url": f"https://github.com/{REPO_SLUG}/releases/tag/{entry.get('name')}",
                            "notes": "",
                        })
    except httpx.HTTPError as exc:
        error = f"GitHub nicht erreichbar: {exc}"
    except Exception as exc:                                        # defensiv
        error = f"Release-Abfrage fehlgeschlagen: {exc}"

    releases = [r for r in releases if r.get("tag") and not r.get("draft")]
    if not error:
        _releases_cache = releases
        _releases_cache_expires = time.time() + _REMOTE_CACHE_TTL

    return {
        "releases": releases,
        "source": source,
        "error": error,
        "cached": False,
        "repo": REPO_SLUG,
        "branch": REPO_BRANCH,
        "channels": channels,
    }


def pick_latest(releases: list) -> Optional[dict]:
    """Das hoechste stabile Release - nach Version, nicht nach Datum.

    Frueher galt "das zuletzt angelegte". Mit SemVer kann aber ein Wartungs-
    Release (1.2.4) nach einem neueren (1.3.0) erscheinen; das darf den Kanal
    "Stabil" nicht zurueckziehen. Prereleases (GitHub-Haken oder SemVer-Vorab-
    Kennung wie 1.3.0-rc.1) zaehlen nicht. Ist kein Tag als Version lesbar,
    bleibt es bei der Reihenfolge von GitHub (neuestes zuerst).
    """
    stable = [r for r in releases
              if not r.get("prerelease") and not is_prerelease(r.get("tag"))]
    ranked = [r for r in stable if version_key(r.get("tag")) is not None]
    if ranked:
        return max(ranked, key=lambda r: version_key(r.get("tag")))
    if stable:
        return stable[0]
    return releases[0] if releases else None


async def latest_release(force: bool = False) -> Optional[dict]:
    """Das hoechste veroeffentlichte Release (ohne Prerelease).

    Mit Unterschriftspflicht nur die unterschriebenen oder mit Passkey
    freigegebenen. Ob das gilt, prueft der Host beim Einspielen noch einmal.
    """
    releases = (await list_releases(force=force)).get("releases") or []
    if await _signing_enforced():
        releases = await _accepted(releases)
    return pick_latest(releases)


async def _accepted(releases: list) -> list:
    try:
        st = await releasetrust.state()
    except releasetrust.TrustError:
        return []
    return [r for r in releases
            if releasetrust.accepted(st, "rimperio-server", str(r.get("tag") or "").removeprefix("v"), signed=bool(r.get("signed")))]


async def _signing_enforced() -> bool:
    try:
        return await releasetrust.enforced()
    except releasetrust.TrustError:
        return True                                      # unklar: lieber nichts anbieten


async def unsigned_release() -> Optional[str]:
    """Tag eines Releases, das neuer ist als der installierte Stand, aber noch nicht unterschrieben oder freigegeben ist."""
    releases = (await list_releases()).get("releases") or []
    accepted = await _accepted(releases)
    top = pick_latest([r for r in releases if r not in accepted])
    tag = (top or {}).get("tag")
    if not tag or not is_newer(tag, settings.app_version):
        return None
    signed = pick_latest(accepted)
    return tag if not signed or is_newer(tag, signed.get("tag")) else None


# =============================================================================
# Beobachter: neuer Stand auf GitHub -> sofort an alle offenen Oberflaechen
# =============================================================================
"""
Der Wunsch: "sobald ich auf GitHub etwas pushe, sollen alle laufenden Server
das sofort mitbekommen".

Zwei Wege fuehren dahin, und beide enden im selben Ereignisverteiler:

1. GitHub-Webhook. Wirklich sofort - aber nur, wenn der Server aus dem Internet
   erreichbar ist. Einrichtung: die URL aus `webhook_info()` in den Repository-
   Einstellungen als Webhook eintragen, Ereignis "push", Secret aus der .env.
2. Eigener Beobachter. Fragt GitHub im kurzen Takt (Standard 120 s) und nutzt
   dabei ETags: unveraenderte Antworten kosten kein Abfragekontingent. Das ist
   der Weg fuer alle Server hinter einer Firewall.

Erst wenn wirklich etwas Neues da ist, gibt es ein Ereignis - kein Ereignis
pro Abfrage.
"""

WATCH_ENABLED = os.getenv("RIMPERIO_UPDATE_WATCH", "true").strip().lower() not in ("0", "false", "no")
WATCH_INTERVAL = max(30, int(os.getenv("RIMPERIO_UPDATE_WATCH_INTERVAL", "120")))

# Woran wir merken, dass sich etwas geaendert hat.
_last_announced_commit: Optional[str] = None


def webhook_info() -> dict:
    """Wie der GitHub-Webhook einzurichten ist (das Secret selbst bleibt geheim)."""
    secret = os.getenv("RIMPERIO_WEBHOOK_SECRET", "").strip()
    from . import public_url
    base = public_url.site_url().rstrip("/")
    return {
        "configured": bool(secret),
        "path": "/api/updates/webhook",
        "url": f"{base}/api/updates/webhook" if base else "",
        "content_type": "application/json",
        "events": ["push"],
        "hint": ("RIMPERIO_WEBHOOK_SECRET in der .env setzen und denselben Wert im "
                 "Repository unter Settings → Webhooks eintragen. Ohne Secret nimmt "
                 "der Server keine Webhook-Meldungen an."),
    }


async def announce_if_new(reason: str = "watcher", force_check: bool = True) -> dict:
    """Prueft den Stand und meldet ihn, falls er sich geaendert hat."""
    global _last_announced_commit

    status = await version_check(force=force_check)
    remote = status.get("remote") or {}
    commit = remote.get("commit")

    if not status.get("update_available"):
        # Wieder gleichauf (z.B. nach einem Update): den Hinweis zurueckziehen,
        # sonst haengt in jedem offenen Fenster ein Banner, das nicht mehr stimmt.
        if _last_announced_commit is not None:
            _last_announced_commit = None
            bus.clear(UPDATE_AVAILABLE)
            bus.publish("update.cleared", {"reason": status.get("reason")}, sticky=False)
        return {"announced": False, "reason": status.get("reason")}

    if commit and commit == _last_announced_commit:
        return {"announced": False, "reason": "Bereits gemeldet."}

    _last_announced_commit = commit
    payload = {
        "source": reason,
        "reason": status.get("reason"),
        "channel": status.get("channel", {}).get("channel"),
        "installed_version": (status.get("local") or {}).get("version"),
        "available_version": remote.get("version"),
        "commit": remote.get("commit_short"),
        "commit_message": remote.get("commit_message"),
        "commit_date": remote.get("commit_date"),
        "repo": REPO_SLUG,
    }
    bus.publish(UPDATE_AVAILABLE, payload)
    logger.warning("Neuer Stand auf GitHub gemeldet (%s): %s",
                   reason, remote.get("commit_short") or remote.get("version"))
    # Auch nach aussen (Mail/Telegram/Webhook), falls so eingestellt.
    from . import alerts
    await alerts.dispatch(
        "update_available", "Neuer Stand auf GitHub",
        (f"Installiert: {payload['installed_version'] or '?'}\n"
         f"Verfügbar:   {payload['available_version'] or payload['commit'] or '?'}\n"
         f"{payload['commit_message'] or ''}\n\n"
         f"Einspielen unter RIMPERIO-Server → Updates."),
        level="info", key=f"update:{commit}", detail=payload)
    return {"announced": True, **payload}


async def watch_task() -> None:
    """Hintergrundaufgabe: haelt Ausschau nach einem neuen Stand."""
    if not WATCH_ENABLED:
        logger.info("Update-Beobachter ist abgeschaltet (RIMPERIO_UPDATE_WATCH=false).")
        return

    # Kurz warten, damit Datenbank und Migrationen zuerst durchlaufen.
    await asyncio.sleep(20)
    logger.info("Update-Beobachter läuft (alle %ss)", WATCH_INTERVAL)

    while True:
        try:
            await announce_if_new(reason="watcher")
        except Exception as exc:                                    # defensiv
            logger.warning("Update-Beobachter: %s", exc)
        await asyncio.sleep(WATCH_INTERVAL)


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    """Prueft die GitHub-Signatur (`X-Hub-Signature-256`).

    Ohne gesetztes Secret nimmt der Server gar keine Meldung an: ein offener
    Endpunkt waere sonst eine Einladung, den Server im Takt Anfragen an GitHub
    schicken zu lassen.
    """
    secret = os.getenv("RIMPERIO_WEBHOOK_SECRET", "").strip()
    if not secret or not signature:
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip())
