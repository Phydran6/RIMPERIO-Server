# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Schwachstellen automatisch beheben: Konfigurations-
#               mängel per Agent-Auftrag, Neustarts im Wartungsfenster, Lücken
#               über das Patchmanagement. Gemeldet wird nur, was einen Menschen
#               braucht, was nicht geklappt hat oder wenn ein Rechner danach
#               nicht mehr erreichbar ist.
# ==============================================================================
"""
Automatische Behebung von Schwachstellen (Standard: an).

Je Befund gibt es genau einen von drei Wegen:

* **automatisch** – RIMPERIO behebt selbst und prüft danach nach:
  Windows-Konfiguration (SMBv1, RDP ohne NLA, UAC, Gastkonto, Defender,
  Signaturen, Firewall, Windows-Update-Dienst) per PowerShell-Auftrag,
  ausstehende Neustarts im Wartungsfenster der Patch-Richtlinie, Lücken in
  Paketen über das Patchmanagement (Patch-Suche anstoßen, Sicherheitsupdates
  sind dort Grundpatches).
* **braucht dich** – was ohne Entscheidung nicht geht oder aussperren kann
  (BitLocker, Secure Boot, automatische Anmeldung, SSH, Linux-Firewall,
  weitere UID-0-Konten, Betriebssystem ohne Support).
* **aus** – automatische Behebung abgeschaltet (insgesamt oder je Prüfung).

Ablauf einer automatischen Behebung: Auftrag an den Agent → bei Erfolg frische
Inventur anfordern → stimmt die Prüfung danach, ist der Mangel behoben. Klappt
das nicht, versucht RIMPERIO es nach ``RETRY`` erneut, höchstens
``MAX_ATTEMPTS`` Mal in ``ATTEMPT_WINDOW``. Erst dann (oder wenn der Rechner
nach der Behebung nicht zurückkommt) gibt es einen Alarm.

Zustand je Rechner in ``agent.vulns['fix']``::

    {"checks": {key: {...}}, "cves": {"<paket>|<id>": {...}},
     "escalated": ["<paket>|<id>", ...], "offline": {...} | None,
     "scan_at": iso, "at": iso}
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import agentwake, rmm
from .database import async_session
from .models import Agent, Command, PatchItem, PatchRun

logger = logging.getLogger("rimperio.vulnfix")

LOOP_SECONDS = 120
MAX_ATTEMPTS = 3                       # je Prüfung …
ATTEMPT_WINDOW = timedelta(days=7)     # … in diesem Zeitraum
RETRY = timedelta(hours=2)             # Abstand nach einem Fehlversuch
VERIFY_TIMEOUT = timedelta(hours=2)    # so lange auf die frische Inventur warten
REBOOT_VERIFY_TIMEOUT = timedelta(hours=3)
OFFLINE_AFTER = timedelta(minutes=45)  # nach der Behebung nicht zurück → Alarm
REBOOT_DELAY = 120                     # Sekunden Vorwarnung vor dem Neustart
SCAN_EVERY = timedelta(hours=6)        # Patch-Suche wegen offener Lücken höchstens so oft
KEEP_DONE = timedelta(days=7)          # „automatisch behoben“ so lange anzeigen
ONLINE_SECONDS = 300
ACTIVE_RUN = ("pending", "snapshotting", "installing", "rebooting", "settling", "verifying", "rolling_back")

_WRAP = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
%s
  Write-Output '@@OK'
} catch {
  Write-Output ('@@FAIL=' + $_.Exception.Message)
  exit 1
}
"""

# ------------------------------------------------------------------------------
# Katalog: was automatisch geht (Windows: der Agent läuft als SYSTEM)
# ------------------------------------------------------------------------------
_RDP = r"HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"
_POL = r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"

AUTO: Dict[Tuple[str, str], dict] = {
    ("windows", "smb1"): {"how": "SMBv1 abschalten", "ps": r"""
  Set-SmbServerConfiguration -EnableSMB1Protocol $false -Force -Confirm:$false
  if ((Get-SmbServerConfiguration).EnableSMB1Protocol) { throw 'SMBv1 ist weiterhin an.' }"""},
    ("windows", "rdp_nla"): {"how": "Remotedesktop auf NLA umstellen", "ps": r"""
  Set-ItemProperty -Path '%s' -Name UserAuthentication -Value 1 -Type DWord
  if ([int](Get-ItemProperty -Path '%s').UserAuthentication -ne 1) { throw 'NLA bleibt aus (Gruppenrichtlinie?).' }""" % (_RDP, _RDP)},
    ("windows", "uac"): {"how": "Benutzerkontensteuerung einschalten (wirkt nach dem nächsten Neustart)", "ps": r"""
  Set-ItemProperty -Path '%s' -Name EnableLUA -Value 1 -Type DWord
  if ([int](Get-ItemProperty -Path '%s').EnableLUA -ne 1) { throw 'UAC bleibt aus (Gruppenrichtlinie?).' }""" % (_POL, _POL)},
    ("windows", "guest"): {"how": "Gastkonto deaktivieren", "ps": r"""
  $g = Get-CimInstance Win32_UserAccount -Filter "LocalAccount=True AND SID LIKE '%-501'" | Select-Object -First 1
  if ($g -and -not $g.Disabled) { & net.exe user $g.Name /active:no | Out-Null }
  $g = Get-CimInstance Win32_UserAccount -Filter "LocalAccount=True AND SID LIKE '%-501'" | Select-Object -First 1
  if ($g -and -not $g.Disabled) { throw 'Das Gastkonto ist weiterhin aktiv.' }"""},
    ("windows", "antivirus"): {"how": "Microsoft Defender einschalten", "ps": r"""
  Set-Service -Name WinDefend -StartupType Automatic -ErrorAction SilentlyContinue
  Start-Service -Name WinDefend -ErrorAction SilentlyContinue
  Set-MpPreference -DisableRealtimeMonitoring $false
  Start-Sleep -Seconds 5
  if (-not (Get-MpComputerStatus).AntivirusEnabled) { throw 'Defender lässt sich nicht einschalten (anderer Virenschutz installiert oder per Richtlinie abgeschaltet).' }"""},
    ("windows", "av_realtime"): {"how": "Defender-Echtzeitschutz einschalten", "ps": r"""
  Set-MpPreference -DisableRealtimeMonitoring $false
  Start-Sleep -Seconds 5
  if (-not (Get-MpComputerStatus).RealTimeProtectionEnabled) { throw 'Der Echtzeitschutz bleibt aus (Manipulationsschutz oder Gruppenrichtlinie).' }"""},
    ("windows", "av_signatures"): {"how": "Virensignaturen aktualisieren", "ps": r"""
  try { Update-MpSignature -ErrorAction Stop } catch {
    & "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" -SignatureUpdate | Out-Null }
  $age = [int](Get-MpComputerStatus).AntivirusSignatureAge
  if ($age -gt 7) { throw ('Signaturen weiterhin ' + $age + ' Tage alt (keine Verbindung zu Microsoft Update?).') }"""},
    ("windows", "firewall"): {"how": "Windows-Firewall in allen Profilen einschalten", "ps": r"""
  Set-NetFirewallProfile -Profile Domain,Private,Public -Enabled True
  $off = @(Get-NetFirewallProfile | Where-Object { -not $_.Enabled } | ForEach-Object { [string]$_.Name })
  if ($off.Count) { throw ('Firewall bleibt aus: ' + ($off -join ', ') + ' (Gruppenrichtlinie?).') }"""},
    ("windows", "wu_service"): {"how": "Windows-Update-Dienst wieder zulassen", "ps": r"""
  Set-Service -Name wuauserv -StartupType Manual
  Start-Service -Name wuauserv -ErrorAction SilentlyContinue
  if ([string](Get-Service -Name wuauserv).StartType -eq 'Disabled') { throw 'Der Dienst bleibt abgeschaltet.' }"""},
    ("windows", "reboot"): {"how": "Neustart im Wartungsfenster", "reboot": True},
    ("linux", "reboot"): {"how": "Neustart im Wartungsfenster", "reboot": True},
}

MANUAL: Dict[Tuple[str, str], str] = {
    ("windows", "autologon"): "Automatische Anmeldung ist oft gewollt (Kiosk, Anzeige) – abschalten ändert, "
                              "wer sich anmeldet. Bitte selbst entscheiden.",
    ("windows", "bitlocker"): "Verschlüsseln braucht eine Entscheidung zum Wiederherstellungsschlüssel "
                              "(wo er liegt, wer ihn hat).",
    ("windows", "secure_boot"): "Secure Boot wird in der Firmware (UEFI) eingeschaltet – das geht nur am Gerät.",
    ("linux", "ssh_root"): "Eine Änderung an SSH kann aussperren – erst Schlüssel hinterlegen, dann "
                           "PermitRootLogin auf prohibit-password stellen. Geht auch hier: Rechner → "
                           "Sicherheit → SSH-Härtung (mit Probe und Rückfall).",
    ("linux", "ssh_password"): "Erst wenn alle Konten Schlüssel haben, PasswordAuthentication abschalten – "
                               "sonst sperrt man sich aus. Geht auch hier: Rechner → Sicherheit → "
                               "SSH-Härtung (mit Probe und Rückfall).",
    ("linux", "firewall"): "Eine Firewall ohne passende Regeln sperrt Dienste – Regeln müssen zum System passen.",
    ("linux", "uid0"): "Ein weiteres Konto mit UID 0 kann ein Angriff sein oder gewollt – bitte prüfen.",
}

EOL_REASON = "Das Betriebssystem bekommt keine Sicherheitsupdates mehr – Upgrade oder Neuinstallation planen."


def platform_of(agent: Agent) -> str:
    p = (agent.platform or "").lower()
    return "windows" if p.startswith("win") else ("linux" if p in ("", "linux") else p)


def plan(platform: str, key: str, cfg: Optional[dict] = None) -> Tuple[str, str, Optional[dict]]:
    """(mode, Begründung/Wie, Eintrag): mode = auto | manual | off."""
    cfg = cfg or {}
    entry = AUTO.get((platform, key))
    if entry is not None:
        if not cfg.get("autofix", True):
            return "off", "Automatische Behebung ist abgeschaltet.", entry
        if key in (cfg.get("autofix_skip") or []):
            return "off", "Automatische Behebung ist für diese Prüfung abgeschaltet.", entry
        return "auto", entry["how"], entry
    return "manual", MANUAL.get((platform, key)) or "Dafür gibt es keine automatische Behebung.", None


def catalog() -> List[dict]:
    """Was automatisch behoben wird - je Prüfung einmal (für die Einstellungen)."""
    out: Dict[str, dict] = {}
    for (platform, key), e in AUTO.items():
        row = out.setdefault(key, {"key": key, "how": e["how"], "platforms": []})
        row["platforms"].append(platform)
    return list(out.values())


def script_for(entry: dict) -> str:
    return _WRAP % entry["ps"].strip("\n")


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return rmm.iso(dt) if dt else None


def _dt(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        return None


def _fail_text(cmd: Command) -> str:
    for line in reversed((cmd.stdout or "").splitlines()):
        if line.startswith("@@FAIL="):
            return line[7:].strip()[:400]
    text = (cmd.stderr or cmd.stdout or "").strip()
    if cmd.status == "timeout":
        return "Keine Antwort vom Agent innerhalb der Frist."
    return (text[-400:] if text else f"Auftrag endete mit {cmd.status} (Code {cmd.exit_code}).")


def recent_attempts(st: dict, now: datetime) -> List[str]:
    return [a for a in st.get("attempts") or [] if (_dt(a) or now) >= now - ATTEMPT_WINDOW]


def attempt_failed(st: dict, error: str, now: datetime) -> None:
    """Fehlversuch: erneut nach RETRY – oder aufgeben (dann gibt es den Alarm)."""
    st["error"] = error[:400]
    if len(recent_attempts(st, now)) >= MAX_ATTEMPTS:
        st["status"] = "failed"
        st["next_at"] = None
        regressed = bool(st.get("fixed_at"))
        st["note"] = ("Wird immer wieder zurückgestellt (Gruppenrichtlinie oder andere Software?) – bitte prüfen."
                      if regressed and "weiterhin" in error else
                      f"Automatische Behebung {MAX_ATTEMPTS}× fehlgeschlagen – bitte selbst ansehen.")
    else:
        st["status"] = "retry"
        st["next_at"] = _iso(now + RETRY)
        st["note"] = f"Fehlversuch, nächster Versuch {rmm.iso(now + RETRY)}."


# ------------------------------------------------------------------------------
# Lücken in Paketen: Stand des passenden Updates im Patchmanagement
# ------------------------------------------------------------------------------
_PATCH_STATE = {
    "failed": "failed",
    "rejected": "declined", "ignored": "declined", "monitor": "declined",
    "needs_approval": "approval",
    "installed": "installed", "superseded": "installed",
}
# Kernel: das Update heißt linux-image-generic, linux-generic-hwe-24.04, kernel …,
# installiert ist linux-image-<Version>-generic - über den Namen nicht zu finden.
_KERNEL_UPDATE = re.compile(r"^(linux-(image|generic|virtual|signed|kvm|aws|azure|gcp|oracle|raspi|lowlatency)|kernel)"
                            r"(-|$)")
_RPM_ARCH = re.compile(r"\.(x86_64|aarch64|noarch|i686|ppc64le|s390x)$")
_STATE_RANK = {"failed": 5, "approval": 4, "waiting": 3, "patching": 2, "installed": 1, "declined": 0}


def cve_key(item: dict) -> str:
    return f"{item.get('package')}|{item.get('id')}"


def cve_plan(items: Iterable[dict], patches: Dict[str, dict], first_seen: Dict[str, str], now: datetime,
             cfg: Optional[dict] = None) -> Tuple[Dict[str, dict], List[str], Dict[str, str]]:
    """Je Lücke mit Update: Stand und ob sie gemeldet werden muss.

    ``patches``: Paketname → {status, error} aus dem Patchmanagement.
    Gemeldet (eskaliert) werden nur aktiv ausgenutzte und kritische Lücken – und
    nur, wenn das Update fehlgeschlagen ist oder die Lücke nach der Frist (KEV
    ``kev_grace_hours``, kritisch ``cve_grace_hours``) noch offen ist. Ein vom
    Menschen abgelehntes Update wird nicht erneut gemeldet.
    Beim Kernel zählt das Update des Metapakets; liegt der neue Kernel schon
    bereit, ist der Stand ``reboot``.
    Ergebnis: (Stand je Schlüssel, eskalierte Schlüssel, neue first_seen)."""
    cfg = cfg or {}
    kev_grace = timedelta(hours=int(cfg.get("kev_grace_hours") or 12))
    crit_grace = timedelta(hours=int(cfg.get("cve_grace_hours") or 48))
    states: Dict[str, dict] = {}
    escalated: List[str] = []
    seen: Dict[str, str] = {}
    # Frühere, erledigte Kernel-Updates sagen nichts über das jetzt nötige
    kernel_updates = [n for n, p in patches.items() if _KERNEL_UPDATE.match(n)
                      and _PATCH_STATE.get(p.get("status") or "") != "installed"]
    for it in items or []:
        key = cve_key(it)
        first = _dt(first_seen.get(key)) or now
        seen[key] = _iso(first)
        state, note, error = "waiting", "Update noch nicht gefunden – Patch-Suche ist angestoßen.", None
        names = kernel_updates if it.get("kernel") else [*(it.get("binaries") or []), it.get("package")]
        for name in names:
            p = patches.get(str(name))
            if not p:
                continue
            s = _PATCH_STATE.get(p.get("status") or "", "patching")
            if state == "waiting" or _STATE_RANK[s] > _STATE_RANK[state]:
                state, error = s, p.get("error")
        if it.get("kernel_ready"):
            state, error = "reboot", None
        note = {
            "failed": "Update fehlgeschlagen" + (f": {str(error)[:200]}" if error else "") + ".",
            "declined": "Update im Patch-Center abgelehnt oder ausgenommen – keine automatische Behebung.",
            "approval": "Wartet auf Freigabe im Patch-Center.",
            "patching": "Wird über das Patchmanagement installiert.",
            "installed": "Update installiert – wirkt evtl. erst nach einem Neustart.",
            "reboot": f"Neuer Kernel ({it.get('kernel_ready')}) ist installiert – wirkt nach dem Neustart.",
        }.get(state, note)
        urgent = bool(it.get("kev")) or it.get("severity") == "critical"
        grace = kev_grace if it.get("kev") else crit_grace
        esc = urgent and state != "declined" and (state == "failed" or now - first >= grace)
        if esc and state != "failed":
            note += f" Seit {int((now - first).total_seconds() // 3600)} h offen."
        states[key] = {"state": state, "note": note, "since": _iso(first), "escalated": esc}
        if esc:
            escalated.append(key)
    return states, escalated, seen


# ------------------------------------------------------------------------------
# Ablauf je Rechner
# ------------------------------------------------------------------------------
def _new_state(key: str, check: dict, mode: str, note: str) -> dict:
    return {"key": key, "title": check.get("title") or key, "severity": check.get("severity"),
            "mode": mode, "status": "pending" if mode == "auto" else mode, "note": note,
            "attempts": [], "cmd": None, "at": None, "next_at": None, "error": None, "fixed_at": None}


async def _queue(db: AsyncSession, agent: Agent, kind: str, command: str, timeout: int, source: str) -> Command:
    shell = "powershell" if platform_of(agent) == "windows" else "sh"
    cmd = Command(agent_id=agent.id, shell=shell, command=command, timeout=timeout, kind=kind,
                  source=source[:128], created_by="vulnfix")
    db.add(cmd)
    await db.flush()
    agentwake.notify(agent.id, delay=1.0)
    return cmd


async def _start(db: AsyncSession, agent: Agent, st: dict, entry: dict, now: datetime, actor: str) -> None:
    if entry.get("reboot"):
        cmd = await _queue(db, agent, "reboot", json.dumps({"delay": REBOOT_DELAY}), 120,
                           "Schwachstellen: Neustart")
        # Kein Offline-Alarm während des Neustarts - dafür prüft vulnfix selbst
        agent.maintenance_until = now + OFFLINE_AFTER
    else:
        cmd = await _queue(db, agent, "shell", script_for(entry), 300, f"Schwachstellen: {entry['how']}")
    st.update(status="running", cmd=cmd.id, at=_iso(now), next_at=None, error=None,
              note=entry["how"] + " …", attempts=[*recent_attempts(st, now), _iso(now)])
    rmm.record("vulns.autofix", f"{agent.hostname}: {entry['how']} ({st.get('title')})",
               actor=actor, target=agent.hostname, check=st.get("key"))


async def _inventory_pending(db: AsyncSession, agent: Agent) -> bool:
    return bool((await db.execute(select(Command.id).where(
        Command.agent_id == agent.id, Command.kind == "software_inventory",
        Command.status.in_(("pending", "running"))))).first())


def patch_states(rows: Iterable[Tuple[str, str, Optional[str]]]) -> Dict[str, dict]:
    """(Schlüssel, Stand, Fehler) → je Paketname. dnf/yum führen die Architektur
    im Schlüssel (openssl-libs.x86_64), die Inventur nicht."""
    out: Dict[str, dict] = {}
    for key, status, error in rows:
        name = _RPM_ARCH.sub("", key)
        old = out.get(name)
        if old is None or _STATE_RANK[_PATCH_STATE.get(status or "", "patching")] > \
                _STATE_RANK[_PATCH_STATE.get(old["status"] or "", "patching")]:
            out[name] = {"status": status, "error": error}
    return out


async def _patch_states(db: AsyncSession, agent: Agent) -> Dict[str, dict]:
    """Paketname → Stand des Updates im Patchmanagement."""
    return patch_states((await db.execute(select(PatchItem.key, PatchItem.status, PatchItem.error).where(
        PatchItem.agent_id == agent.id, PatchItem.kind == "os"))).all())


def _reboot_window(settings: dict, now: datetime) -> Tuple[bool, str]:
    """Darf jetzt neu gestartet werden? (Wartungsfenster der Patch-Richtlinie)"""
    from . import patchmgmt
    if settings.get("reboot") == "never":
        return False, "never"
    try:
        open_, begin, _ = patchmgmt.window_state(settings, now)
    except Exception:                                               # defensiv: kaputte Richtlinie
        return False, "Kein gültiges Wartungsfenster in der Patch-Richtlinie."
    if open_:
        return True, ""
    if begin is None:
        return False, "Die Patch-Richtlinie hat kein Wartungsfenster – Neustart bitte von Hand."
    return False, f"Neustart im nächsten Wartungsfenster ({rmm.iso(begin)})."


async def process_agent(db: AsyncSession, agent: Agent, cfg: dict, settings: dict, now: datetime,
                        busy: bool, policy_found: bool) -> dict:
    """Ein Takt für einen Rechner: Zustände fortschreiben, Aufträge einreihen."""
    from . import vulns
    cur = dict(agent.vulns) if isinstance(agent.vulns, dict) else {}
    fix = dict(cur.get("fix") or {})
    states: Dict[str, dict] = {k: dict(v) for k, v in (fix.get("checks") or {}).items() if isinstance(v, dict)}
    conf = cur.get("config") or {}
    conf_at = _dt(conf.get("at"))
    failing = {str(c.get("key")): c for c in conf.get("checks") or [] if c.get("key")}
    platform = platform_of(agent)
    online = rmm.is_online(agent, ONLINE_SECONDS)
    want_inventory = False

    # 1. Laufende Aufträge auswerten
    for key, st in states.items():
        if st.get("status") != "running":
            continue
        entry = AUTO.get((platform, key)) or {}
        cmd = await db.get(Command, st.get("cmd")) if st.get("cmd") else None
        if cmd is None:
            attempt_failed(st, "Auftrag verschwunden.", now)
        elif cmd.status in ("pending", "running"):
            started = cmd.picked_at or cmd.created_at or now
            limit = timedelta(days=1) if cmd.status == "pending" else \
                timedelta(seconds=int(cmd.timeout or 300)) + timedelta(minutes=10)
            if now - started > limit:
                cmd.status, cmd.finished_at = "timeout", now
                attempt_failed(st, "Keine Antwort vom Agent innerhalb der Frist.", now)
        elif cmd.status == "done" and cmd.exit_code in (0, None):
            st.update(status="verify", verify_since=_iso(cmd.finished_at or now),
                      note=("Neustart läuft – danach wird nachgeprüft." if entry.get("reboot")
                            else "Behoben – wird mit einer frischen Inventur nachgeprüft."))
            if not entry.get("reboot"):
                want_inventory = True
        else:
            attempt_failed(st, _fail_text(cmd), now)

    # 2. Erledigt? (Prüfung meldet keinen Mangel mehr)
    for key, st in list(states.items()):
        if key in failing or st.get("status") == "running":
            continue
        if st.get("mode") == "auto" and st.get("status") != "done" and st.get("attempts"):
            since = _dt(st.get("verify_since")) or _dt(st.get("at"))
            if st.get("status") == "verify" and since and conf_at and conf_at < since:
                continue                                        # Stand von vor der Behebung
            st.update(status="done", fixed_at=_iso(now), next_at=None, error=None, note="Automatisch behoben.")
            rmm.record("vulns.autofix.done", f"{agent.hostname}: {st.get('title')} – automatisch behoben",
                       target=agent.hostname, check=key)
        elif st.get("status") == "done":
            if (_dt(st.get("fixed_at")) or now) < now - KEEP_DONE:
                states.pop(key)
        else:
            states.pop(key)                                     # ohne Versuch bzw. manuell und jetzt in Ordnung

    # 3. Offene Mängel
    for key, check in failing.items():
        mode, note, entry = plan(platform, key, cfg)
        st = states.get(key)
        if st is None:
            st = _new_state(key, check, mode, note)
        elif st.get("mode") != mode:
            st = {**st, "mode": mode, "note": note, "status": "pending" if mode == "auto" else mode}
        st["title"], st["severity"] = check.get("title") or key, check.get("severity")
        if mode != "auto":
            st.update(status=mode, note=note)
            states[key] = st
            continue
        status = st.get("status")
        if status == "done":                                    # kam zurück
            st.update(status="pending", note="Mangel ist wieder da – wird erneut behoben.")
        elif status == "verify":
            since = _dt(st.get("verify_since")) or now
            rebooted = not entry.get("reboot") or bool(agent.boot_time and agent.boot_time > since - timedelta(minutes=1))
            if conf_at and conf_at > since and rebooted:
                attempt_failed(st, ("Nach dem Neustart steht weiterhin einer aus." if entry.get("reboot") else
                                    "Nach der Behebung meldet der Rechner den Mangel weiterhin."), now)
            elif now - since > (REBOOT_VERIFY_TIMEOUT if entry.get("reboot") else VERIFY_TIMEOUT):
                if online:
                    attempt_failed(st, "Keine frische Inventur nach der Behebung.", now)
            elif online and not entry.get("reboot") and now - since > timedelta(minutes=20):
                want_inventory = True
        if st.get("status") in ("pending", "retry"):
            due = _dt(st.get("next_at"))
            if due and due > now:
                states[key] = st
                continue
            if len(recent_attempts(st, now)) >= MAX_ATTEMPTS:
                attempt_failed(st, st.get("error") or "Zu viele Versuche.", now)
            elif not online:
                st["note"] = f"{entry['how']} – sobald der Rechner online ist."
            elif busy:
                st["note"] = f"{entry['how']} – nach dem laufenden Patch-Lauf."
            elif entry.get("reboot"):
                ok, why = _reboot_window(settings, now)
                if why == "never" or not policy_found:
                    st.update(mode="manual", status="manual",
                              note="Neustarts sind in der Patch-Richtlinie abgeschaltet – bitte selbst neu starten."
                              if why == "never" else "Für diesen Rechner gilt keine Patch-Richtlinie – "
                                                    "bitte selbst neu starten.")
                elif ok:
                    await _start(db, agent, st, entry, now, "system")
                    busy = True                                 # nichts anderes während des Neustarts
                else:
                    st["note"] = why
            else:
                await _start(db, agent, st, entry, now, "system")
        states[key] = st

    # 4. Nach einer Behebung nicht mehr erreichbar?
    offline = None
    if not online and agent.rmm_last_seen:
        for st in states.values():
            at = _dt(st.get("at"))
            if not at or st.get("mode") != "auto" or st.get("status") not in ("verify", "running", "done", "retry",
                                                                              "failed"):
                continue
            reboot = st.get("key") == "reboot"
            if reboot or not rmm.said_goodbye(agent):
                if agent.rmm_last_seen <= at + timedelta(minutes=10) and now - at >= OFFLINE_AFTER:
                    offline = {"key": st.get("key"), "title": st.get("title"), "since": _iso(at),
                               "reboot": reboot, "last_seen": _iso(agent.rmm_last_seen)}
                    break
    if want_inventory and not await _inventory_pending(db, agent):
        await _queue(db, agent, "software_inventory", "software_inventory", 300, "Schwachstellen: Nachprüfung")

    # 5. Lücken in Paketen
    cve = cur.get("cve") or {}
    items = [i for i in cve.get("items") or [] if isinstance(i, dict)]
    cve_states, escalated, seen = {}, [], {}
    if items and cfg.get("autofix", True):
        patches = await _patch_states(db, agent)
        cve_states, escalated, seen = cve_plan(items, patches, (fix.get("cves_seen") or {}), now, cfg)
        last_scan = _dt(fix.get("scan_at"))
        waiting = any(s["state"] == "waiting" for s in cve_states.values())
        if waiting and online and policy_found and not busy and (last_scan is None or now - last_scan >= SCAN_EVERY):
            from . import patchmgmt
            try:
                await patchmgmt.queue_scan(db, agent, settings, actor="vulnfix")
                fix["scan_at"] = _iso(now)
            except Exception as exc:                                # defensiv
                logger.warning("Patch-Suche für %s nicht angestoßen: %s", agent.hostname, exc)

    fix.update(checks=states, cves=cve_states, cves_seen=seen, escalated=escalated, offline=offline, at=_iso(now))
    cur["fix"] = fix
    cur["summary"] = vulns.summarize(cur.get("cve"), cur.get("config"), fix)
    agent.vulns = cur
    await vulns.apply_all_alerts(db, agent, cur, cfg)
    return fix


async def fix_now(db: AsyncSession, agent: Agent, key: str, user: str) -> dict:
    """„Jetzt beheben“ aus der Oberfläche: Zähler zurück, sofort versuchen
    (auch ein Neustart sofort - ausdrücklich gewollt)."""
    from . import vulns
    cfg = await vulns.load_config(db)
    cur = dict(agent.vulns) if isinstance(agent.vulns, dict) else {}
    fix = dict(cur.get("fix") or {})
    states = {k: dict(v) for k, v in (fix.get("checks") or {}).items()}
    check = next((c for c in (cur.get("config") or {}).get("checks") or [] if c.get("key") == key), None)
    if check is None:
        raise ValueError("Dieser Mangel ist nicht (mehr) offen.")
    mode, note, entry = plan(platform_of(agent), key, {**cfg, "autofix": True, "autofix_skip": []})
    if mode != "auto" or entry is None:
        raise ValueError(note)
    if not rmm.is_online(agent, ONLINE_SECONDS):
        raise ValueError("Der Rechner ist gerade nicht online.")
    st = _new_state(key, check, "auto", note)
    st["fixed_at"] = (states.get(key) or {}).get("fixed_at")
    await _start(db, agent, st, entry, datetime.utcnow(), user)
    states[key] = st
    fix["checks"] = states
    cur["fix"] = fix
    cur["summary"] = vulns.summarize(cur.get("cve"), cur.get("config"), fix)
    agent.vulns = cur
    await vulns.apply_all_alerts(db, agent, cur, cfg)
    return st


_status = {"last_run": None, "last_error": None, "started": 0}


def status() -> dict:
    return dict(_status)


async def tick() -> None:
    from . import patchmgmt, vulns
    async with async_session() as db:
        cfg = await vulns.load_config(db)
        now = datetime.utcnow()
        pols = await patchmgmt.policies(db)
        busy_ids = {r.agent_id for r in (await db.execute(
            select(PatchRun).where(PatchRun.status.in_(ACTIVE_RUN)))).scalars()}
        agents = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)))).scalars().all()
        for agent in agents:
            if not isinstance(agent.vulns, dict) or not agent.vulns.get("config") and not agent.vulns.get("cve"):
                continue
            try:
                policy = patchmgmt.pick_policy(agent, pols)
                settings = patchmgmt.effective_settings(policy)
                await process_agent(db, agent, cfg, settings, now, agent.id in busy_ids, policy is not None)
                await db.commit()
            except Exception as exc:                                # defensiv: nächster Rechner
                await db.rollback()
                _status["last_error"] = f"{agent.hostname}: {exc}"[:300]
                logger.warning("Automatische Behebung %s: %s", agent.hostname, exc)
    _status["last_run"] = rmm.iso(datetime.utcnow())


async def loop() -> None:
    from . import modules
    await asyncio.sleep(180)
    while True:
        await modules.wait_active("rmm")
        try:
            await tick()
        except Exception as exc:                                    # defensiv: Schleife läuft weiter
            _status["last_error"] = str(exc)[:300]
            logger.warning("Automatische Behebung: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)


_KEY_RE = re.compile(r"^[a-z0-9_]{1,40}$")


def valid_skip(keys) -> List[str]:
    return sorted({str(k) for k in keys or [] if _KEY_RE.match(str(k))})[:50]
