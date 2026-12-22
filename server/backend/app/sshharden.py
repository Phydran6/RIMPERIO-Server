# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.02.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - SSH-Härtung fremder Linux-Rechner über den Agent
#               (ab 0.55): Passwort-Anmeldung aus, root aus bzw. nur mit
#               Schlüssel, optional die SSH-CA aus OpenBao. Mit Probe auf dem
#               Rechner und Rückfall, bis ein Mensch bestätigt.
# ==============================================================================
"""
SSH-Härtung über den Agent
==========================

Auf dem RIMPERIO-Server selbst härtet der Host-Helfer (Einstellungen →
Terminal). Auf allen anderen Linux-Rechnern mit Agent erledigt das das
Hilfsskript des Agents (``rimperio-helper ssh-harden``, aus install-agent.sh):

* ``status`` – wirksame sshd-Einstellungen (``sshd -T``), Konten mit
  Schlüssel, ob die RIMPERIO-Datei liegt und die CA vertraut ist.
* ``apply strict|keys [--ca …] [--confirm]`` – schreibt
  ``/etc/ssh/sshd_config.d/09-rimperio-agent.conf``: ``PasswordAuthentication
  no``, ``KbdInteractiveAuthentication no`` und ``PermitRootLogin no``
  (strict) bzw. ``prohibit-password`` (keys); mit CA dazu
  ``TrustedUserCAKeys`` auf den öffentlichen Schlüssel der SSH-CA aus
  OpenBao (der private bleibt in OpenBao). Vorher ``sshd -t`` und die Prüfung,
  ob die Datei überhaupt wirkt; danach fragt das Skript sshd, welche
  Anmeldungen er anbietet (nur noch publickey). Klappt etwas nicht, ist der
  alte Stand sofort zurück.
* Danach läuft auf dem Rechner ein **Rückfall in 10 Minuten**. Erst wenn ein
  Mensch in einer zweiten Sitzung geprüft hat, dass er noch hineinkommt, und
  in RIMPERIO bestätigt (``confirm``), bleibt die Härtung. Sonst nimmt der
  Rechner sie selbst zurück – auch wenn RIMPERIO ihn nicht mehr erreicht.
* ``revert`` nimmt die RIMPERIO-Datei (und die CA) wieder weg.

Ohne Schlüssel in irgendeinem Konto lehnt ``apply`` ab (``need_confirm``),
außer es kommt ausdrücklich ``confirm=true``.

Zustand je Rechner in ``Agent.extra_data["ssh_harden"]``::

    {"job": {op, level, ca, status, command_id, by, started_at, finished_at,
             error, rollback_at},
     "report": {...letzter Stand von status...}, "report_at": iso}

Ältere Hilfsskripte kennen ``ssh-harden`` nicht: Das Agent-Update ab 0.55
erneuert das Hilfsskript selbst, sonst einmal den Installer laufen lassen.
"""
from __future__ import annotations

import base64
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from . import agentwake
from .models import Agent, Command

logger = logging.getLogger("rimperio.sshharden")

KEY = "ssh_harden"
CREATED_BY = "ssh-harden"
HELPER = "/opt/RMM/rimperio/lib/rimperio-helper"
COMMAND_TIMEOUT = 120
PENDING_LIMIT = timedelta(minutes=30)       # so lange darf ein Auftrag auf den Agent warten
ROLLBACK = timedelta(minutes=10)            # Rückfall auf dem Rechner (install-agent.sh)
LEVELS = ("strict", "keys")
OPS = ("status", "apply", "confirm", "revert")
RUNNING = ("queued", "running")
CA_RX = re.compile(r"^ssh-ed25519 AAAA[A-Za-z0-9+/=]{20,200}$")

STATUS_LABEL = {
    "queued": "wartet auf den Agent",
    "running": "läuft",
    "done": "fertig",
    "testing": "bitte prüfen und bestätigen",
    "hardened": "gehärtet",
    "need_confirm": "Bestätigung nötig",
    "rolled_back": "zurückgenommen (keine Bestätigung)",
    "reverted": "zurückgenommen",
    "failed": "fehlgeschlagen",
}

LEVEL_LABEL = {
    "strict": "nur Schlüssel, root gesperrt",
    "keys": "nur Schlüssel, root nur mit Schlüssel",
}


class HardenError(Exception):
    pass


# -----------------------------------------------------------------------------
# Zustand
# -----------------------------------------------------------------------------
def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _parse(value: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).rstrip("Z")) if value else None
    except ValueError:
        return None


def state_of(agent: Agent) -> Dict[str, Any]:
    raw = (agent.extra_data or {}).get(KEY)
    return dict(raw) if isinstance(raw, dict) else {}


def _set_state(agent: Agent, state: Dict[str, Any]) -> None:
    extra = dict(agent.extra_data or {})
    extra[KEY] = state
    agent.extra_data = extra
    flag_modified(agent, "extra_data")


def supported(agent: Agent) -> Optional[str]:
    """None = geht hier, sonst der Grund."""
    if (agent.platform or "").lower() != "linux":
        return "SSH-Härtung über den Agent gibt es nur für Linux."
    inv = agent.inventory if isinstance(agent.inventory, dict) else {}
    appliance = inv.get("appliance")
    if isinstance(appliance, dict) and appliance.get("packaged"):
        return "Läuft als Paket auf dem NAS – SSH dort in DSM einstellen."
    return None


# -----------------------------------------------------------------------------
# Skript und Auswertung
# -----------------------------------------------------------------------------
def _sq(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def helper_args(op: str, level: str = "", ca: str = "", force: bool = False) -> List[str]:
    """Angaben für ``rimperio-helper ssh-harden`` (streng geprüft)."""
    if op not in OPS:
        raise HardenError(f"Unbekannte Aktion {op!r}.")
    if op != "apply":
        return ["ssh-harden", op]
    if level not in LEVELS:
        raise HardenError("Stufe muss strict oder keys sein.")
    args = ["ssh-harden", "apply", level]
    if ca:
        if not CA_RX.match(ca):
            raise HardenError("Der Schlüssel der SSH-CA ist kein ssh-ed25519-Schlüssel.")
        args += ["--ca", base64.b64encode(ca.encode()).decode()]
    if force:
        args.append("--confirm")
    return args


def script(args: List[str]) -> str:
    quoted = " ".join(_sq(a) for a in args)
    return f"""#!/bin/sh
# RIMPERIO: SSH-Härtung ({args[1]}) über das Hilfsskript des Agents.
H={HELPER}
if [ ! -x "$H" ]; then
    echo "@@FAIL=Kein Hilfsskript auf diesem Rechner (Agent mit install-agent.sh einrichten)." >&2; exit 4
fi
if ! grep -q 'cmd_ssh_harden' "$H" 2>/dev/null; then
    echo "@@FAIL=Das Hilfsskript ist älter als 0.55 und kennt ssh-harden nicht. Agent aktualisieren (Agent-Update) oder den Installer erneut laufen lassen." >&2; exit 4
fi
exec sudo -n "$H" {quoted}
"""


def parse(stdout: Optional[str]) -> Dict[str, str]:
    """``@@key=value``-Zeilen des Hilfsskripts."""
    out: Dict[str, str] = {}
    for line in (stdout or "").splitlines():
        m = re.match(r"^@@([a-z_]{1,40})=(.*)$", line.strip())
        if m:
            out[m.group(1)] = m.group(2).strip()[:500]
    return out


def _error(cmd: Command) -> str:
    text = "\n".join(x for x in ((cmd.stderr or "").strip(), (cmd.stdout or "").strip()) if x)
    m = re.search(r"@@FAIL=(.+)", text)
    if m:
        return m.group(1).strip()[:400]
    if "a password is required" in text or "sudo:" in text and "not allowed" in text:
        return "Das Konto des Agents darf das Hilfsskript nicht per sudo rufen (Rechte „none“)."
    m = re.search(r"rimperio-helper: (.+)", text)
    if m:
        return m.group(1).strip()[:400]
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("@@")]
    return ("\n".join(lines[-3:]))[-400:] or f"Auftrag endete mit {cmd.status} (Code {cmd.exit_code})."


REPORT_KEYS = ("sshd", "rimperio_server", "include", "hardened", "ca", "password_authentication",
               "kbd_interactive", "permit_root_login", "trusted_user_ca_keys", "key_accounts",
               "root_keys", "rollback_pending")


def advance(state: Dict[str, Any], cmd: Optional[Command], now: datetime) -> Dict[str, Any]:
    """Ein Schritt (rein, für Tests): Auftragsergebnis bzw. Fristen einarbeiten."""
    state = dict(state)
    job = dict(state.get("job") or {})
    if not job:
        return state
    status = job.get("status")
    if status in RUNNING:
        started = _parse(job.get("started_at")) or now
        if cmd is None:
            job.update(status="failed", finished_at=_iso(now), error="Auftrag ist verschwunden.")
        elif cmd.status == "pending":
            if now - started > PENDING_LIMIT:
                job.update(status="failed", finished_at=_iso(now),
                           error="Keine Rückmeldung des Agents – Rechner aus oder offline.")
        elif cmd.status == "running":
            job["status"] = "running"
        else:
            values = parse(cmd.stdout)
            report = {k: values[k] for k in REPORT_KEYS if k in values}
            if report:
                state["report"] = report
                state["report_at"] = _iso(now)
            result = values.get("result")
            if cmd.status == "done" and cmd.exit_code == 3 and values.get("need_confirm"):
                job.update(status="need_confirm", finished_at=_iso(now), error=values["need_confirm"])
            elif cmd.status != "done" or (cmd.exit_code or 0) != 0:
                job.update(status="failed", finished_at=_iso(now), error=_error(cmd))
            elif job.get("op") == "apply" and result == "applied":
                if report.get("rollback_pending") == "yes":
                    job.update(status="testing", finished_at=_iso(now), rollback_at=_iso(now + ROLLBACK),
                               offered=values.get("offered"))
                else:
                    job.update(status="hardened", finished_at=_iso(now), offered=values.get("offered"))
            elif job.get("op") == "confirm":
                job.update(status="hardened" if result == "confirmed" else "rolled_back", finished_at=_iso(now))
            elif job.get("op") == "revert":
                job.update(status="reverted", finished_at=_iso(now))
            else:
                job.update(status="done", finished_at=_iso(now), error=None)
    elif status == "testing":
        deadline = _parse(job.get("rollback_at"))
        if deadline and now > deadline:
            job.update(status="rolled_back")
    state["job"] = job
    return state


async def track(db: AsyncSession, agent: Agent) -> Dict[str, Any]:
    """Laufenden Auftrag weiterverfolgen (beim Lesen und bei Ergebnissen)."""
    state = state_of(agent)
    job = state.get("job") or {}
    if job.get("status") not in RUNNING + ("testing",):
        return state
    cmd = await db.get(Command, job["command_id"]) if job.get("command_id") else None
    new = advance(state, cmd, datetime.utcnow())
    if new != state:
        _set_state(agent, new)
        await db.commit()
        _journal(agent, new["job"])
    return new


def _journal(agent: Agent, job: Dict[str, Any]) -> None:
    status = job.get("status")
    msg = {
        "testing": f"{agent.hostname}: SSH gehärtet ({LEVEL_LABEL.get(job.get('level'), '')}) – "
                   f"wartet auf Bestätigung, sonst Rückfall in {int(ROLLBACK.total_seconds() // 60)} Minuten.",
        "hardened": f"{agent.hostname}: SSH-Härtung bestätigt.",
        "rolled_back": f"{agent.hostname}: SSH-Härtung ohne Bestätigung zurückgenommen.",
        "reverted": f"{agent.hostname}: SSH-Härtung zurückgenommen.",
        "need_confirm": f"{agent.hostname}: SSH-Härtung braucht eine Bestätigung ({job.get('error')}).",
        "failed": f"{agent.hostname}: SSH-Härtung ({job.get('op')}) fehlgeschlagen: {job.get('error')}",
    }.get(status)
    if not msg:
        return
    from . import journal
    journal.fire(category="security", event=f"ssh_harden.{status}", actor=job.get("by") or CREATED_BY,
                 target=agent.hostname, message=msg)


# -----------------------------------------------------------------------------
# SSH-CA aus OpenBao (nur der öffentliche Schlüssel)
# -----------------------------------------------------------------------------
_ca_cache: Dict[str, Any] = {"at": 0.0, "key": ""}


async def openbao_ca() -> str:
    """Öffentlicher Schlüssel der SSH-CA in OpenBao ("" ohne OpenBao/CA)."""
    from . import bao
    if not bao.enabled():
        return ""
    if time.monotonic() - _ca_cache["at"] < 300:
        return _ca_cache["key"]
    key = ""
    try:
        resp = await bao._raw("GET", "ssh/public_key")
        text = resp.text.strip() if resp.status_code == 200 else ""
        key = " ".join(text.split()[:2])
        if not CA_RX.match(key):
            key = ""
    except Exception as exc:                                     # defensiv: nur Anzeige
        logger.info("SSH-CA aus OpenBao nicht lesbar: %s", exc)
    _ca_cache.update(at=time.monotonic(), key=key)
    return key


# -----------------------------------------------------------------------------
# Aufträge
# -----------------------------------------------------------------------------
async def start(db: AsyncSession, agent: Agent, op: str, by: str, level: str = "",
                use_ca: bool = False, force: bool = False) -> Dict[str, Any]:
    reason = supported(agent)
    if reason:
        raise HardenError(reason)
    state = await track(db, agent)
    job = state.get("job") or {}
    if job.get("status") in RUNNING:
        raise HardenError("Es läuft schon ein SSH-Auftrag für diesen Rechner.")
    if op == "confirm" and job.get("status") != "testing":
        raise HardenError("Es wartet keine Härtung auf Bestätigung.")
    ca = ""
    if op == "apply" and use_ca:
        ca = await openbao_ca()
        if not ca:
            raise HardenError("Keine SSH-CA in OpenBao (OpenBao aus, gesperrt oder nicht eingerichtet).")
    args = helper_args(op, level, ca, force)
    cmd = Command(agent_id=agent.id, shell="sh", command=script(args), timeout=COMMAND_TIMEOUT,
                  kind="shell", source=f"SSH-Härtung: {op}" + (f" {level}" if level else ""),
                  created_by=CREATED_BY)
    db.add(cmd)
    await db.flush()
    state["job"] = {"op": op, "level": level or job.get("level"), "ca": bool(ca) if op == "apply" else job.get("ca"),
                    "status": "queued", "command_id": cmd.id, "by": by, "started_at": _iso(datetime.utcnow()),
                    "finished_at": None, "error": None, "rollback_at": None}
    _set_state(agent, state)
    await db.commit()
    agentwake.notify(agent.id, delay=0.3)
    if op != "status":
        from . import journal
        journal.fire(category="security", event=f"ssh_harden.{op}", actor=by, target=agent.hostname,
                     message=f"{agent.hostname}: SSH-Härtung – {op}"
                             + (f" ({LEVEL_LABEL[level]}{', mit SSH-CA' if ca else ''})" if op == "apply" else "")
                             + f" angestoßen ({by}).")
    return view(agent, state)


def view(agent: Agent, state: Optional[Dict[str, Any]] = None, ca: str = "") -> Dict[str, Any]:
    """Für Oberfläche und App."""
    state = state if state is not None else state_of(agent)
    job = dict(state.get("job") or {})
    if job:
        job["label"] = STATUS_LABEL.get(job.get("status"), job.get("status"))
    report = state.get("report") or {}
    return {
        "supported": supported(agent) is None, "reason": supported(agent),
        "job": job or None, "report": report or None, "report_at": state.get("report_at"),
        "openbao_ca": ca or None,
        "ca_trusted": bool(ca) and report.get("ca") == ca,
        "levels": [{"value": k, "label": v} for k, v in LEVEL_LABEL.items()],
        "rollback_minutes": int(ROLLBACK.total_seconds() // 60),
    }


async def on_results(db: AsyncSession, agent: Agent, cmds: List[Command]) -> None:
    """Aus /api/rmm/agent/results: Ergebnisse sofort einarbeiten."""
    if any(c.created_by == CREATED_BY for c in cmds):
        await track(db, agent)
