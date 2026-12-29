# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.29.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Agent-Update: Agents von Hand (Web/App) oder
#               automatisch auf die Version des Servers bringen.
# ==============================================================================
"""
Agent-Update
============

Der Agent trägt die Version des Servers (beide entstehen aus demselben
Release). Meldet sich ein Agent mit einer älteren Version, ist er **veraltet**.

* **Von Hand**: je Rechner oder „alle veralteten“ - in der Weboberfläche und
  in der App.
* **Automatisch** (Standard: an, in Web und App umschaltbar): erst ein
  Rechner als Vorreiter (lieber ein Arbeitsplatz als ein Server), danach in
  Gruppen (``batch``). Schlägt einer fehl, hält die Automatik für diese
  Version an und meldet sich - weiter geht es mit „Fortsetzen“ oder von Hand.
  Optional nur in einem Zeitfenster.
* **Nur bei Änderungen** (Standard: an): Hat sich zwischen der Version des
  Agents und der des Servers am Agent nichts geändert (nur Server, Oberfläche,
  Doku), bleibt er stehen - „unverändert“. Woher das kommt: GitHub-Vergleich
  der beiden Tags, nur Dateien unter ``agent/`` (ohne ``*.md``). Ist das nicht
  zu klären, gilt der Agent als geändert.

Wie ein Agent aktualisiert wird
-------------------------------
Ein gewöhnlicher Auftrag (Command, ``kind=shell``) mit einem kleinen Skript:

* **Linux**: ``sudo rimperio-helper agent-update VERSION`` (Hilfsskript aus
  install-agent.sh): Programm aus dem Release laden, Prüfsumme ist Pflicht,
  die Datei muss sich mit genau dieser Version melden, austauschen, Dienst
  neu starten. Ältere Hilfsskripte kennen das noch nicht: Mit vollem sudo
  läuft dann der Installer der neuen Version im Hintergrund (er schreibt
  auch das Hilfsskript neu), sonst einmal den Installer von Hand.
* **Windows** (der Dienst läuft als SYSTEM): MSI bzw. ``rimperio-agent.exe``
  aus dem Release laden, Prüfsumme ist Pflicht; war die bisherige Datei
  gültig signiert, muss es die neue auch sein (gleicher Herausgeber). Ein-
  gespielt wird über eine einmalige geplante Aufgabe (SYSTEM) - der Dienst
  wird dabei beendet, der Auftrag selbst würde das nicht überleben.
* **Synology-Paket**: wird über das DSM-Paket aktualisiert, nicht hier.

Fertig ist ein Update erst, wenn sich der Agent mit der neuen Version
zurückmeldet (``CONFIRM_MINUTES``). Zustand je Rechner in
``Agent.extra_data["agent_update"]``.
"""

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from . import agentwake
from .config import settings
from .models import Agent, Command, Setting
from .versioning import is_newer, version_key

logger = logging.getLogger("rimperio.agentupdate")

CONFIG_KEY = "agent_update"
STATE_KEY = "agent_update_state"
CHANGES_KEY = "agent_update_changes"
REPO_SLUG = os.getenv("RIMPERIO_REPO_SLUG", "Phydran6/RIMPERIO-Server")
RELEASE_BASE = os.getenv("RIMPERIO_AGENT_RELEASE_BASE", f"https://github.com/{REPO_SLUG}/releases/download")
LOOP_SECONDS = 60
COMMAND_TIMEOUT = 600
CONFIRM_MINUTES = 20
CREATED_BY = "agent-update"

DEFAULT_CONFIG: Dict[str, Any] = {
    "auto": True,               # veraltete Agents von selbst aktualisieren
    "only_changed": True,       # nur, wenn sich am Agent etwas geändert hat
    "batch": 5,                 # so viele gleichzeitig (nach dem Vorreiter)
    "window": {"enabled": False, "start": "22:00", "end": "05:00", "tz": "Europe/Berlin",
               "days": [0, 1, 2, 3, 4, 5, 6]},
}

_VERSION_RX = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")
RUNNING = ("queued", "running", "restarting")

STATUS_LABEL = {
    "current": "aktuell",
    "unchanged": "aktuell (Agent unverändert)",
    "outdated": "Update verfügbar",
    "queued": "Update eingereiht",
    "running": "wird aktualisiert",
    "restarting": "startet neu",
    "done": "aktualisiert",
    "failed": "Update fehlgeschlagen",
    "unsupported": "nicht hier (Paket des NAS)",
    "unknown": "Version unbekannt",
}


# -----------------------------------------------------------------------------
# Einstellungen
# -----------------------------------------------------------------------------
def target_version() -> str:
    return (settings.app_version or "").strip().lstrip("vV")


def merge_config(raw: Optional[dict]) -> dict:
    out = {**DEFAULT_CONFIG, "window": dict(DEFAULT_CONFIG["window"])}
    if isinstance(raw, dict):
        for k in ("auto", "only_changed"):
            if isinstance(raw.get(k), bool):
                out[k] = raw[k]
        try:
            out["batch"] = max(1, min(50, int(raw.get("batch", out["batch"]))))
        except (TypeError, ValueError):
            pass
        w = raw.get("window")
        if isinstance(w, dict):
            win = out["window"]
            if isinstance(w.get("enabled"), bool):
                win["enabled"] = w["enabled"]
            for k in ("start", "end"):
                if isinstance(w.get(k), str) and re.match(r"^([01]\d|2[0-3]):[0-5]\d$", w[k]):
                    win[k] = w[k]
            if isinstance(w.get("tz"), str) and w["tz"].strip():
                win["tz"] = w["tz"].strip()[:64]
            if isinstance(w.get("days"), list):
                days = sorted({int(d) for d in w["days"] if isinstance(d, int) and 0 <= d <= 6})
                win["days"] = days or win["days"]
    return out


async def _setting(db: AsyncSession, key: str) -> Optional[Setting]:
    return (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()


async def _put(db: AsyncSession, key: str, value: dict, description: str) -> None:
    row = await _setting(db, key)
    if row is None:
        db.add(Setting(key=key, value=value, description=description))
    else:
        row.value = value
        flag_modified(row, "value")


async def load_config(db: AsyncSession) -> dict:
    row = await _setting(db, CONFIG_KEY)
    return merge_config(row.value if row else None)


async def save_config(db: AsyncSession, incoming: dict) -> dict:
    cfg = merge_config({**(await load_config(db)), **(incoming or {})})
    await _put(db, CONFIG_KEY, cfg, "Agent-Update: Automatik, Gruppengröße, Zeitfenster")
    await db.commit()
    return cfg


async def load_state(db: AsyncSession) -> dict:
    row = await _setting(db, STATE_KEY)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


async def resume(db: AsyncSession) -> None:
    """Angehaltene Automatik wieder freigeben."""
    st = await load_state(db)
    st.pop("paused", None)
    st.pop("paused_reason", None)
    await _put(db, STATE_KEY, st, "Agent-Update: Zustand der Automatik")
    await db.commit()


def in_window(cfg: dict, now_utc: Optional[datetime] = None) -> bool:
    win = cfg.get("window") or {}
    if not win.get("enabled"):
        return True
    from .selfupdate import in_window as _in
    return _in(win, now_utc)


# -----------------------------------------------------------------------------
# Hat sich am Agent etwas geändert?
# -----------------------------------------------------------------------------
def agent_files_changed(files: List[dict]) -> bool:
    """Aus der Dateiliste eines GitHub-Vergleichs: Betrifft etwas den Agent?"""
    for f in files or []:
        name = str(f.get("filename") or "")
        if name.startswith("agent/") and not name.lower().endswith(".md"):
            return True
    return False


_changes_mem: Dict[str, bool] = {}
_compare_failed: Dict[str, datetime] = {}


async def changed_between(db: AsyncSession, old: str, new: str) -> Optional[bool]:
    """True/False aus dem Zwischenspeicher oder von GitHub; None = unbekannt."""
    old, new = (old or "").lstrip("vV"), (new or "").lstrip("vV")
    if not (_VERSION_RX.match(old) and _VERSION_RX.match(new)):
        return None
    if not is_newer(new, old):
        return False                                                # nichts nachzuholen
    key = f"{old}..{new}"
    if key in _changes_mem:
        return _changes_mem[key]
    miss = _compare_failed.get(key)
    if miss and datetime.utcnow() - miss < timedelta(minutes=30):
        return None
    row = await _setting(db, CHANGES_KEY)
    cache = dict(row.value) if row and isinstance(row.value, dict) else {}
    if key in cache and isinstance(cache[key], bool):
        _changes_mem[key] = cache[key]
        return cache[key]
    try:
        import httpx
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "RIMPERIO-AgentUpdate"}
        token = os.getenv("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=15, headers=headers, follow_redirects=True) as client:
            r = await client.get(f"https://api.github.com/repos/{REPO_SLUG}/compare/v{old}...v{new}")
        if r.status_code != 200:
            _compare_failed[key] = datetime.utcnow()
            return None
        body = r.json()
        files = body.get("files") or []
        # GitHub liefert höchstens 300 Dateien - ist die Liste voll, lieber "geändert".
        result = True if len(files) >= 300 else agent_files_changed(files)
    except Exception as exc:                                        # Netz, JSON
        logger.info("Agent-Update: Vergleich %s nicht möglich: %s", key, exc)
        _compare_failed[key] = datetime.utcnow()
        return None
    cache[key] = result
    _changes_mem[key] = result
    if len(cache) > 200:
        cache = dict(list(cache.items())[-200:])
    await _put(db, CHANGES_KEY, cache, "Agent-Update: hat sich der Agent zwischen zwei Versionen geändert?")
    await db.commit()
    return result


_release_cache: Dict[str, tuple] = {}


async def release_ready(version: str) -> bool:
    """Liegen die Agent-Dateien der Version schon im Release? (1 h gemerkt)"""
    now = datetime.utcnow()
    hit = _release_cache.get(version)
    if hit and now - hit[1] < timedelta(hours=1 if hit[0] else 0, minutes=10):
        return hit[0]
    ok = False
    try:
        import httpx
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers={"User-Agent": "RIMPERIO-AgentUpdate"}) as client:
            r = await client.head(f"{RELEASE_BASE}/v{version}/rimperio-agent-linux-amd64.sha256")
            ok = r.status_code == 200
    except Exception as exc:                                        # Netz
        logger.info("Agent-Update: Release v%s nicht prüfbar: %s", version, exc)
    _release_cache[version] = (ok, now)
    return ok


# -----------------------------------------------------------------------------
# Zustand je Rechner
# -----------------------------------------------------------------------------
def job_of(agent: Agent) -> dict:
    job = (agent.extra_data or {}).get("agent_update")
    return dict(job) if isinstance(job, dict) else {}


def _set_job(agent: Agent, job: Optional[dict]) -> None:
    extra = dict(agent.extra_data or {})
    if job is None:
        extra.pop("agent_update", None)
    else:
        extra["agent_update"] = job
    agent.extra_data = extra
    flag_modified(agent, "extra_data")


def supported(agent: Agent) -> Optional[str]:
    """None = kann hier aktualisiert werden, sonst der Grund."""
    platform = (agent.platform or "").lower()
    if platform not in ("linux", "windows"):
        return f"Agent-Update für {agent.platform or 'diese Plattform'} gibt es nicht."
    appliance = (agent.inventory or {}).get("appliance") if isinstance(agent.inventory, dict) else None
    if isinstance(appliance, dict) and appliance.get("packaged"):
        return "Läuft als Paket auf dem NAS – Update über das DSM-Paket."
    return None


def status_of(agent: Agent, target: str, changed: Optional[bool] = None) -> dict:
    """Zustand für Oberfläche und App."""
    have = (agent.agent_version or "").strip().lstrip("vV")
    job = job_of(agent)
    reason = supported(agent)
    if job.get("target") == target and job.get("status") in RUNNING + ("failed",):
        status = job["status"]
    elif reason:
        status = "unsupported"
    elif not have or version_key(have) is None:
        status = "unknown"
    elif not is_newer(target, have):
        status = "current"
    elif changed is False:
        status = "unchanged"
    else:
        status = "outdated"
    return {
        "version": have or None, "target": target, "status": status,
        "label": STATUS_LABEL.get(status, status),
        "can_update": status in ("outdated", "unchanged", "failed", "unknown") and not reason,
        "reason": reason, "error": job.get("error") if job.get("target") == target else None,
        "started_at": job.get("started_at"), "finished_at": job.get("finished_at"),
        "by": job.get("by"),
    }


# -----------------------------------------------------------------------------
# Skripte
# -----------------------------------------------------------------------------
def _sq(value: str) -> str:
    """Für einfache Anführungszeichen in sh."""
    return "'" + value.replace("'", "'\"'\"'") + "'"


def _ps(value: str) -> str:
    """Für einfache Anführungszeichen in PowerShell."""
    return "'" + value.replace("'", "''") + "'"


def linux_script(version: str, pins: Optional[Dict[str, str]] = None) -> str:
    """Mit `pins` (unterschriebenes Release) zählt nur deren Prüfsumme, nicht die Datei auf GitHub."""
    base = f"{RELEASE_BASE}/v{version}"
    installer = f"https://raw.githubusercontent.com/{REPO_SLUG}/v{version}/agent/installer/linux/install-agent.sh"
    if pins is None:
        pick, run = "S=", f"curl -fsSL {_sq(installer)} | "
        allowed, shell = "", "bash -s --"
    else:
        cases = " ".join(f"{pat}) S={pins['rimperio-agent-linux-' + arch]} ;;" for pat, arch in (
            ("x86_64|amd64", "amd64"), ("aarch64|arm64", "arm64"), ("armv7*|armv8l", "armv7"), ("armv6*", "armv6")))
        pick = (f'S=; case "$(uname -m)" in {cases} esac\n'
                '[ -n "$S" ] || { echo "@@FAIL=Architektur $(uname -m) steht nicht im unterschriebenen Release." >&2; exit 3; }')
        # In /bin/bash -c "…" (doppelte Anführungszeichen): \\$ löst erst die innere Shell auf.
        run = (f"D=\\$(mktemp -d); curl -fsSL -o \\$D/i.sh {_sq(installer)} && "
               f"echo '{pins['install-agent.sh']}  '\\$D/i.sh | sha256sum -c - && ")
        allowed, shell = "RIMPERIO_SHA256=$S ", "bash \\$D/i.sh"
    return f"""#!/bin/sh
# RIMPERIO: Agent auf {version} bringen (Agent-Update).
V={_sq(version)}
{pick}
H=/opt/RMM/rimperio/lib/rimperio-helper
if [ -x "$H" ] && grep -q 'agent-update' "$H" 2>/dev/null; then
    if [ -n "$S" ] && grep -q 'agent-update VERSION \\[SHA256\\]' "$H" 2>/dev/null; then
        exec sudo -n "$H" agent-update "$V" "$S"
    fi
    if [ -n "$S" ]; then
        # Älteres Hilfsskript kennt die Prüfsumme noch nicht: vorher selbst vergleichen.
        T="$(mktemp)"; A="$(uname -m)"
        case "$A" in x86_64|amd64) A=amd64 ;; aarch64|arm64) A=arm64 ;; armv6*) A=armv6 ;; *) A=armv7 ;; esac
        curl -fsSL -o "$T" {_sq(base)}"/rimperio-agent-linux-$A" 2>/dev/null || wget -qO "$T" {_sq(base)}"/rimperio-agent-linux-$A" || true
        G="$(sha256sum "$T" | cut -c1-64)"; rm -f "$T"
        [ "$G" = "$S" ] || {{ echo "@@FAIL=Der Agent auf GitHub passt nicht zum unterschriebenen Release - Update abgebrochen." >&2; exit 3; }}
    fi
    exec sudo -n "$H" agent-update "$V"
fi
# Älteres Hilfsskript: mit vollem sudo den Installer der neuen Version im
# Hintergrund laufen lassen (er ersetzt Programm, Hilfsskript und Dienst).
if sudo -n true 2>/dev/null && command -v systemd-run >/dev/null 2>&1; then
    U="$(id -un)"
    [ "$U" = root ] && U=rimperio
    sudo -n systemd-run --unit="rimperio-agent-update-$$" --collect --description="RIMPERIO-Agent-Update" \\
        /bin/bash -c "sleep 3; {run}{allowed}RIMPERIO_SUDO=full RIMPERIO_USER=$U RIMPERIO_BASE_URL={_sq(base)} {shell}" \\
        >/dev/null && {{ echo "@@RESTART=Installer $V läuft im Hintergrund, der Dienst startet danach neu."; exit 0; }}
fi
echo "@@FAIL=Das Hilfsskript auf diesem Rechner kennt das Agent-Update noch nicht. Einmal den Installer von Hand laufen lassen (curl … install-agent.sh | sudo bash), danach geht es automatisch." >&2
exit 3
"""


def windows_script(version: str, pins: Optional[Dict[str, str]] = None) -> str:
    base = f"{RELEASE_BASE}/v{version}"
    names = ("rimperio-agent.msi", "rimperio-agent.exe", "rimperio-tray.exe")
    table = "$null" if pins is None else "@{ " + "; ".join(f"{_ps(n)} = {_ps(pins[n])}" for n in names) + " }"
    return f"""$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
# RIMPERIO: Agent auf {version} bringen (Agent-Update, läuft als SYSTEM).
$V = {_ps(version)}
$Base = {_ps(base)}
# Prüfsummen aus dem unterschriebenen Release - gibt es sie, zählen nur sie.
$Pins = {table}
$work = Join-Path $env:ProgramData 'RIMPERIO\\update'
New-Item -ItemType Directory -Force -Path $work | Out-Null

$svc = Get-CimInstance Win32_Service -Filter "Name='rimperio-agent'"
if (-not $svc) {{ throw 'Dienst rimperio-agent nicht gefunden.' }}
$exe = ($svc.PathName -replace '^"([^"]+)".*$', '$1')
if ($exe -eq $svc.PathName) {{ $exe = ($svc.PathName -split ' ')[0] }}
$dir = Split-Path $exe -Parent
$reg = Get-ItemProperty 'HKLM:\\SOFTWARE\\RIMPERIO\\Agent' -ErrorAction SilentlyContinue
$pc = if ($reg) {{ $reg.ProductCode }} else {{ $null }}
$msi = $pc -and (Test-Path "HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\$pc")

function Get-Verified([string]$name) {{
    $dst = Join-Path $work $name
    Remove-Item $dst -Force -ErrorAction SilentlyContinue
    Invoke-WebRequest -UseBasicParsing -Uri "$Base/$name" -OutFile $dst
    if ($Pins) {{ $sum = [string]$Pins[$name] }}
    else {{ try {{ $sum = (Invoke-WebRequest -UseBasicParsing -Uri "$Base/$name.sha256").Content }}
    catch {{ Remove-Item $dst -Force; throw "Keine Prüfsumme zu $name - Update abgebrochen." }} }}
    if ($sum -is [byte[]]) {{ $sum = [Text.Encoding]::ASCII.GetString($sum) }}
    $expected = ($sum.Trim() -split '\\s+')[0].ToLower()
    $actual = (Get-FileHash -Algorithm SHA256 $dst).Hash.ToLower()
    if ($expected -notmatch '^[0-9a-f]{{64}}$' -or $expected -ne $actual) {{
        Remove-Item $dst -Force
        throw "Prüfsumme von $name stimmt nicht (erwartet $expected, erhalten $actual) - Update abgebrochen."
    }}
    # War der bisherige Agent gültig signiert, muss es der neue auch sein - vom selben Herausgeber.
    $old = Get-AuthenticodeSignature $exe
    $new = Get-AuthenticodeSignature $dst
    if ($old.Status -eq 'Valid') {{
        if ($new.Status -ne 'Valid' -or $new.SignerCertificate.Subject -ne $old.SignerCertificate.Subject) {{
            Remove-Item $dst -Force
            throw "Signatur von $name passt nicht ($($new.Status)) - Update abgebrochen."
        }}
    }}
    return $dst
}}

$task = 'RIMPERIO Agent-Update'
$log = Join-Path $work "update-$V.log"
if ($msi) {{
    $file = Get-Verified 'rimperio-agent.msi'
    $server = $reg.Server
    if (-not $server) {{
        $cfg = Join-Path $env:ProgramData 'RIMPERIO\\agent.json'
        if (Test-Path $cfg) {{ $server = (Get-Content $cfg -Raw | ConvertFrom-Json).server_url }}
    }}
    if (-not $server) {{ throw 'Serveradresse für das MSI nicht gefunden.' }}
    $secret = if ($reg.Secret) {{ $reg.Secret }} else {{ 'update' }}
    $site = if ($reg.Site) {{ $reg.Site }} else {{ 'Standard' }}
    $insecure = if ($reg.Insecure) {{ $reg.Insecure }} else {{ '0' }}
    $apply = @"
`$p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList '/i "$file" SERVER="$server" SECRET="$secret" SITE="$site" INSECURE=$insecure /qn /norestart /l*v "$log"'
"msiexec `$(`$p.ExitCode)" | Out-File -Append '$log.result'
Start-Service rimperio-agent -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName '$task' -Confirm:`$false -ErrorAction SilentlyContinue
Remove-Item '$file' -Force -ErrorAction SilentlyContinue
"@
}} else {{
    $file = Get-Verified 'rimperio-agent.exe'
    $tray = $null
    if (Test-Path (Join-Path $dir 'rimperio-tray.exe')) {{
        try {{ $tray = Get-Verified 'rimperio-tray.exe' }} catch {{ $tray = $null }}
    }}
    $apply = @"
Stop-Service rimperio-agent -Force -ErrorAction SilentlyContinue
for (`$i = 0; `$i -lt 30 -and (Get-Service rimperio-agent).Status -ne 'Stopped'; `$i++) {{ Start-Sleep 1 }}
Copy-Item -Force '$file' '$exe'
if ('$tray') {{
    Get-Process -Name rimperio-tray -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Copy-Item -Force '$tray' (Join-Path '$dir' 'rimperio-tray.exe') -ErrorAction SilentlyContinue
}}
Start-Service rimperio-agent
"exe ok" | Out-File -Append '$log.result'
Unregister-ScheduledTask -TaskName '$task' -Confirm:`$false -ErrorAction SilentlyContinue
"@
}}
$script = Join-Path $work 'apply.ps1'
Set-Content -Path $script -Value $apply -Encoding UTF8
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Force | Out-Null
Start-ScheduledTask -TaskName $task
$how = if ($msi) {{ 'MSI' }} else {{ 'Programmdatei' }}
Write-Output "@@RESTART=Agent $V ($how, Prüfsumme ok) wird eingespielt, der Dienst startet neu."
"""


# -----------------------------------------------------------------------------
# Anstoßen und verfolgen
# -----------------------------------------------------------------------------
class UpdateError(Exception):
    pass


async def start(db: AsyncSession, agent: Agent, by: str, target: Optional[str] = None) -> dict:
    """Auftrag einreihen. Der Aufrufer committet nicht - das passiert hier."""
    target = (target or target_version()).lstrip("vV")
    if not _VERSION_RX.match(target):
        raise UpdateError(f"Server-Version {target!r} ist keine Release-Version.")
    reason = supported(agent)
    if reason:
        raise UpdateError(reason)
    job = job_of(agent)
    if job.get("target") == target and job.get("status") in RUNNING:
        return status_of(agent, target)
    windows = (agent.platform or "").lower() == "windows"
    from . import releasetrust
    try:
        pins = await releasetrust.pins(target)
    except releasetrust.TrustError as exc:
        raise UpdateError(str(exc)) from exc
    cmd = Command(agent_id=agent.id, shell="powershell" if windows else "sh",
                  command=windows_script(target, pins) if windows else linux_script(target, pins),
                  timeout=COMMAND_TIMEOUT, kind="shell", source=f"Agent-Update {target}", created_by=CREATED_BY)
    db.add(cmd)
    await db.flush()
    _set_job(agent, {"target": target, "from": agent.agent_version, "status": "queued", "command_id": cmd.id,
                     "by": by, "started_at": _iso(datetime.utcnow()), "finished_at": None, "error": None})
    await db.commit()
    agentwake.notify(agent.id, delay=0.5)
    from . import journal
    journal.fire(category="rmm", event="agent.update", actor=by, target=agent.hostname,
                 message=f"Agent-Update auf {target} für {agent.hostname} angestoßen ({by}).")
    return status_of(agent, target)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _parse(value: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).rstrip("Z")) if value else None
    except ValueError:
        return None


def _tail(text: Optional[str], limit: int = 400) -> str:
    text = (text or "").strip()
    m = re.search(r"@@FAIL=(.+)", text)
    if m:
        return m.group(1).strip()[:limit]
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return ("\n".join(lines[-4:]))[-limit:]


def advance(job: dict, cmd: Optional[Command], reported: Optional[str], now: datetime) -> dict:
    """Ein Schritt der Verfolgung (rein, für Tests). Gibt den neuen Job zurück."""
    job = dict(job)
    target = job.get("target")
    if reported and target and not is_newer(target, reported.lstrip("vV")):
        job.update(status="done", finished_at=_iso(now), error=None)
        return job
    status = job.get("status")
    if status in ("queued", "running"):
        if cmd is None:
            job.update(status="failed", finished_at=_iso(now), error="Auftrag ist verschwunden.")
        elif cmd.status in ("pending",):
            pass
        elif cmd.status == "running":
            job["status"] = "running"
        elif cmd.status == "done" and (cmd.exit_code or 0) == 0:
            job.update(status="restarting", restart_at=_iso(now))
        else:
            err = _tail(cmd.stderr) or _tail(cmd.stdout) or f"Auftrag endete mit {cmd.status} (Code {cmd.exit_code})."
            job.update(status="failed", finished_at=_iso(now), error=err)
        started = _parse(job.get("started_at"))
        if job["status"] in ("queued", "running") and started and \
                now - started > timedelta(seconds=COMMAND_TIMEOUT + CONFIRM_MINUTES * 60):
            job.update(status="failed", finished_at=_iso(now),
                       error="Keine Rückmeldung des Agents – Rechner aus oder Auftrag hängt.")
    elif status == "restarting":
        since = _parse(job.get("restart_at")) or _parse(job.get("started_at")) or now
        if now - since > timedelta(minutes=CONFIRM_MINUTES):
            job.update(status="failed", finished_at=_iso(now),
                       error=f"Der Agent hat sich nach {CONFIRM_MINUTES} Minuten nicht mit {target} gemeldet "
                             f"(noch {reported or 'unbekannt'}).")
    return job


async def _notify_failed(db: AsyncSession, agent: Agent, job: dict) -> None:
    from . import notify
    await notify.push(db, category="rmm", level="warning",
                      title=f"Agent-Update auf {agent.hostname} fehlgeschlagen",
                      body=f"{agent.agent_version or '?'} → {job.get('target')}: {job.get('error') or 'unbekannt'}",
                      link=f"/rmm/agents/{agent.agent_uid}",
                      data={"agent_uid": agent.agent_uid, "hostname": agent.hostname, "target": job.get("target")},
                      event="agent_update_failed", key=f"agent_update:{agent.agent_uid}:{job.get('target')}",
                      commit=False)


async def track(db: AsyncSession, agents: List[Agent]) -> List[Agent]:
    """Laufende Updates weiterverfolgen. Gibt die neu fehlgeschlagenen zurück."""
    failed = []
    now = datetime.utcnow()
    for agent in agents:
        job = job_of(agent)
        if job.get("status") not in RUNNING:
            continue
        cmd = await db.get(Command, job.get("command_id")) if job.get("command_id") else None
        new = advance(job, cmd, agent.agent_version, now)
        if new != job:
            _set_job(agent, new)
            if new["status"] == "failed":
                failed.append(agent)
                await _notify_failed(db, agent, new)
            elif new["status"] == "done":
                from . import journal
                journal.fire(category="rmm", event="agent.updated", actor=new.get("by") or CREATED_BY,
                             target=agent.hostname, message=f"{agent.hostname}: Agent jetzt auf {new['target']}.")
    return failed


def pick(candidates: List[Agent], inflight: int, done: int, batch: int) -> List[Agent]:
    """Wer kommt als Nächstes dran? Erst ein Vorreiter (Arbeitsplatz vor Server),
    erst wenn der durch ist, die Gruppen."""
    from .rmm import device_role
    if not candidates:
        return []
    if done == 0:
        if inflight:
            return []
        ordered = sorted(candidates, key=lambda a: (device_role(a) == "server", a.hostname or ""))
        return ordered[:1]
    room = max(0, batch - inflight)
    return sorted(candidates, key=lambda a: a.hostname or "")[:room]


async def overview(db: AsyncSession) -> dict:
    """Alle Agents mit Zustand, dazu Einstellungen und Zustand der Automatik."""
    from . import rmm
    target = target_version()
    cfg = await load_config(db)
    st = await load_state(db)
    th = await rmm.get_thresholds(db)
    agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None))
                               .order_by(Agent.hostname))).scalars().all()
    rows, counts = [], {}
    for a in agents:
        changed = await changed_between(db, a.agent_version or "", target) if cfg["only_changed"] else True
        s = status_of(a, target, changed)
        counts[s["status"]] = counts.get(s["status"], 0) + 1
        rows.append({"agent_uid": a.agent_uid, "hostname": a.hostname, "platform": a.platform,
                     "online": rmm.is_online(a, int(th["offline_after"])), **s})
    return {"target": target, "config": cfg, "paused": st.get("paused"), "paused_reason": st.get("paused_reason"),
            "release_ready": await release_ready(target) if _VERSION_RX.match(target) else False,
            "counts": counts, "outdated": counts.get("outdated", 0) + counts.get("failed", 0),
            "agents": rows}


async def tick() -> dict:
    from . import notify, rmm
    from .database import async_session
    target = target_version()
    out = {"started": 0, "failed": 0}
    async with async_session() as db:
        agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)))).scalars().all()
        failed = await track(db, agents)
        out["failed"] = len(failed)
        cfg = await load_config(db)
        st = await load_state(db)
        # Nur ein Fehlschlag der Automatik hält sie an - von Hand Angestoßenes nicht.
        failed = [a for a in failed if "automatisch" in str(job_of(a).get("by") or "")]
        if failed and cfg["auto"] and st.get("paused") != target:
            st.update(paused=target, paused_reason=f"Update auf {failed[0].hostname} fehlgeschlagen: "
                                                   f"{job_of(failed[0]).get('error') or 'unbekannt'}")
            await _put(db, STATE_KEY, st, "Agent-Update: Zustand der Automatik")
            await notify.push(db, category="rmm", level="warning", title="Automatische Agent-Updates angehalten",
                              body=f"{st['paused_reason']}\nDie übrigen Rechner warten. Weiter mit „Fortsetzen“ "
                                   f"(RMM → Agents) oder einzeln von Hand.",
                              link="/rmm/agents", event="agent_update_failed",
                              key=f"agent_update:paused:{target}", commit=False)
        await db.commit()
        if not (cfg["auto"] and _VERSION_RX.match(target)) or st.get("paused") == target or not in_window(cfg):
            return out
        th = await rmm.get_thresholds(db)
        inflight = done = 0
        candidates = []
        for a in agents:
            job = job_of(a)
            if job.get("target") == target:
                if job.get("status") in RUNNING:
                    inflight += 1
                    continue
                if job.get("status") == "done":
                    done += 1
                if job.get("status") == "failed":
                    continue                                        # nicht von selbst wiederholen
            if supported(a) or not rmm.is_online(a, int(th["offline_after"])):
                continue
            have = (a.agent_version or "").lstrip("vV")
            if not have or version_key(have) is None or not is_newer(target, have):
                continue
            if cfg["only_changed"] and await changed_between(db, have, target) is False:
                continue
            candidates.append(a)
        if not candidates or not await release_ready(target):
            return out
        for a in pick(candidates, inflight, done, cfg["batch"]):
            try:
                await start(db, a, CREATED_BY + " (automatisch)", target)
                out["started"] += 1
            except UpdateError as exc:
                logger.info("Agent-Update %s: %s", a.hostname, exc)
    return out


async def loop() -> None:
    from . import modules
    await asyncio.sleep(90)
    while True:
        await modules.wait_active("rmm", "logs")
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.warning("Agent-Update-Takt: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
