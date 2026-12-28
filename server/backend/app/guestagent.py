# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.21.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - QEMU-Gastagent (qemu-guest-agent) auf Linux-VMs unter
#               Proxmox VE über den RIMPERIO-Agent installieren, automatisch
#               oder von Hand.
# ==============================================================================
"""
QEMU-Gastagent für Proxmox-VMs
==============================

Mit dem Gastagenten zeigt Proxmox die IP-Adressen einer VM, fährt sie sauber
herunter und hält bei Snapshots und Sicherungen kurz die Dateisysteme an.

**Wo er hingehört** (:func:`target`): Linux-Rechner mit RIMPERIO-Agent, die

* einer VM eines angebundenen Proxmox-Hosts zugeordnet sind (``PveLink``), oder
* sich als QEMU-VM ausweisen (Hersteller „QEMU“, so meldet sich Proxmox). Dann
  nur, wenn der Kanal ``org.qemu.guest_agent.0`` in der VM da ist.

Nicht: Container (LXC), echte Hardware, andere Hypervisoren, NAS-Pakete. Das
Hilfsskript (``rimperio-helper guest-agent``) prüft auf dem Rechner noch einmal
selbst und installiert genau dieses eine Paket aus den Paketquellen des Systems.

**Automatik** (Standard: an, unter *Rechner* umschaltbar): höchstens
``BATCH`` Rechner gleichzeitig. Ist er einmal eingerichtet, fasst RIMPERIO den
Rechner nicht mehr an - wer ihn danach entfernt, bekommt ihn nicht wieder. Nach
einem Fehlschlag ein neuer Versuch am nächsten Tag, höchstens ``MAX_ATTEMPTS``.

**VM-Option** „QEMU Guest Agent“ in Proxmox (``vm_option``, Standard: an): Ist der
Gastagent da, schaltet RIMPERIO sie ein - erst dann, sonst wartet Proxmox beim
Herunterfahren vergeblich auf ihn. Nur bei Zuordnung über die MAC-Adresse oder
von Hand (ein gleicher Name könnte die falsche VM treffen) und nur einmal: Wer
sie danach ausschaltet, behält recht. Sie wirkt erst nach einmal ganz aus und
wieder ein; das bleibt dem Menschen überlassen, ein Hinweis steht am Rechner.

Zustand je Rechner in ``Agent.extra_data["guest_agent"]``.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, NamedTuple, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from . import agentwake, pve
from .models import Agent, Command, PveHost, PveLink, Setting
from .versioning import is_newer, version_key

logger = logging.getLogger("rimperio.guestagent")

KEY = "guest_agent"
CONFIG_KEY = "guest_agent"
CREATED_BY = "guest-agent"
HELPER = "/opt/RMM/rimperio/lib/rimperio-helper"
MIN_AGENT = "0.74.0"                        # ab hier kennt das Hilfsskript die Aufgabe
LOOP_SECONDS = 120
COMMAND_TIMEOUT = 1200
GIVE_UP = timedelta(minutes=50)             # keine Rückmeldung
RETRY = timedelta(hours=24)
MAX_ATTEMPTS = 3
BATCH = 5
RUNNING = ("queued", "running")

LABEL = {
    "queued": "wird installiert",
    "running": "wird installiert",
    "done": "installiert",
    "waiting": "wartet auf die VM-Option",
    "failed": "Installation fehlgeschlagen",
    "open": "fehlt noch",
    "agent_old": "wartet auf das Agent-Update",
}
RESTART_HINT = ("Die VM-Option „QEMU Guest Agent“ ist an, wirkt aber erst, wenn die VM einmal ganz aus- und wieder "
                "eingeschaltet wurde (ein Neustart im System reicht nicht).")
OPTION_HINT = ("In Proxmox ist die VM-Option „QEMU Guest Agent“ aus. Einschalten und die VM einmal "
               "ganz aus- und wieder einschalten (ein Neustart im System reicht nicht).")


class GuestAgentError(Exception):
    pass


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat(timespec="seconds") + "Z" if dt else None


def _parse(value: Optional[str]) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).rstrip("Z")) if value else None
    except ValueError:
        return None


# -----------------------------------------------------------------------------
# Einstellung
# -----------------------------------------------------------------------------
async def load_config(db: AsyncSession) -> Dict[str, Any]:
    row = (await db.execute(select(Setting).where(Setting.key == CONFIG_KEY))).scalar_one_or_none()
    raw = row.value if row and isinstance(row.value, dict) else {}
    return {k: raw[k] if isinstance(raw.get(k), bool) else True for k in ("auto", "vm_option")}


async def save_config(db: AsyncSession, incoming: Dict[str, bool]) -> Dict[str, Any]:
    cfg = {**(await load_config(db)), **incoming}
    row = (await db.execute(select(Setting).where(Setting.key == CONFIG_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=CONFIG_KEY, value=cfg,
                       description="QEMU-Gastagent auf Proxmox-VMs automatisch installieren"))
    else:
        row.value = cfg
    await db.commit()
    return cfg


# -----------------------------------------------------------------------------
# Wo gehört er hin?
# -----------------------------------------------------------------------------
def target(agent: Agent, guest_type: Optional[str]) -> bool:
    """Gehört der Gastagent auf diesen Rechner? guest_type: qemu | lxc aus der
    Proxmox-Zuordnung, None ohne Zuordnung."""
    if (agent.platform or "").lower() != "linux":
        return False
    inv = agent.inventory if isinstance(agent.inventory, dict) else {}
    appliance = inv.get("appliance")
    if isinstance(appliance, dict) and appliance.get("packaged"):
        return False
    if guest_type:
        return guest_type == "qemu"
    specs = inv.get("specs")
    specs = specs if isinstance(specs, dict) else {}
    if str(specs.get("virtual") or "").lower() in ("lxc", "docker", "podman", "openvz"):
        return False
    return str(specs.get("manufacturer") or "").strip().upper() == "QEMU"


def agent_ready(agent: Agent) -> bool:
    """Ist der Agent neu genug für die Aufgabe im Hilfsskript?"""
    have = (agent.agent_version or "").strip().lstrip("vV")
    return bool(have) and version_key(have) is not None and not is_newer(MIN_AGENT, have)


def job_of(agent: Agent) -> Dict[str, Any]:
    job = (agent.extra_data or {}).get(KEY)
    return dict(job) if isinstance(job, dict) else {}


def _set_job(agent: Agent, job: Dict[str, Any]) -> None:
    agent.extra_data = {**(agent.extra_data or {}), KEY: job}
    flag_modified(agent, "extra_data")


def due(job: Dict[str, Any], linked: bool, now: datetime) -> bool:
    """Soll die Automatik (wieder) ran? Rein, für Tests."""
    status = job.get("status")
    if not status:
        return True
    if status not in ("waiting", "failed"):
        return False                                    # läuft, fertig oder nicht nötig
    if status == "waiting" and linked and not job.get("linked"):
        return True                                     # inzwischen einer Proxmox-VM zugeordnet
    if status == "failed" and int(job.get("attempts") or 0) >= MAX_ATTEMPTS:
        return False
    last = _parse(job.get("finished_at"))
    return last is None or now - last >= RETRY


# -----------------------------------------------------------------------------
# Auftrag und Auswertung
# -----------------------------------------------------------------------------
def script(linked: bool) -> str:
    return f"""#!/bin/sh
# RIMPERIO: QEMU-Gastagent für Proxmox VE über das Hilfsskript des Agents.
H={HELPER}
if ! grep -q 'cmd_guest_agent' "$H" 2>/dev/null; then
    echo "@@FAIL=Das Hilfsskript fehlt oder ist älter als {MIN_AGENT}. Den Installer (install-agent.sh) einmal erneut laufen lassen." >&2; exit 4
fi
exec sudo -n "$H" guest-agent{' --linked' if linked else ''}
"""


def _error(cmd: Command) -> str:
    text = "\n".join(x.strip() for x in (cmd.stdout, cmd.stderr) if x and x.strip())
    for rx in (r"@@FAIL=(.+)", r"rimperio-helper: (.+)"):
        m = re.search(rx, text)
        if m:
            return m.group(1).strip()[:400]
    if re.search(r"^sudo:", text, re.M):
        return "Das Konto des Agents darf das Hilfsskript nicht per sudo rufen (Rechte „none“)."
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.startswith("@@")]
    return "\n".join(lines[-3:])[-400:] or f"Auftrag endete mit {cmd.status} (Code {cmd.exit_code})."


def advance(job: Dict[str, Any], cmd: Optional[Command], now: datetime) -> Dict[str, Any]:
    """Ein Schritt der Verfolgung (rein, für Tests)."""
    job = dict(job)
    if job.get("status") not in RUNNING:
        return job
    if cmd is None:
        job.update(status="failed", finished_at=_iso(now), error="Auftrag ist verschwunden.")
    elif cmd.status in ("pending", "running"):
        job["status"] = "running" if cmd.status == "running" else "queued"
        if now - (_parse(job.get("started_at")) or now) > GIVE_UP:
            job.update(status="failed", finished_at=_iso(now),
                       error="Keine Rückmeldung des Agents – Rechner aus oder Auftrag hängt.")
    else:
        values = dict(re.findall(r"^@@([a-z_]+)=(.*)$", cmd.stdout or "", re.M))
        result = values.get("result", "").strip()
        status = {"installed": "done", "present": "done", "no_channel": "waiting",
                  "not_vm": "skipped"}.get(result)
        if cmd.status != "done" or (cmd.exit_code or 0) != 0 or status is None:
            job.update(status="failed", finished_at=_iso(now), error=_error(cmd))
        else:
            job.update(status=status, result=result, finished_at=_iso(now), error=None,
                       channel=values.get("channel", "").strip() == "yes",
                       active=values.get("active", "").strip() == "yes")
    return job


class Guest(NamedTuple):
    """Die VM in Proxmox, soweit bekannt (Stand der letzten Abfrage)."""
    link: Optional[PveLink] = None
    host: Optional[PveHost] = None
    option: Optional[bool] = None                       # VM-Option an?
    answers: bool = False                               # der Gastagent antwortet Proxmox


def view(agent: Agent, guest: Guest = Guest()) -> Optional[dict]:
    """Für die Oberfläche; None, wenn der Gastagent hier nichts zu suchen hat."""
    if not target(agent, guest.link.guest_type if guest.link else None):
        return None
    job = job_of(agent)
    if job.get("status") == "skipped":
        return None                                     # der Rechner sagt selbst: keine QEMU/KVM-VM
    status = job.get("status") or ("open" if agent_ready(agent) else "agent_old")
    active = bool(job.get("active") or guest.answers)
    option = True if job.get("option_set_at") and guest.option is None else guest.option
    hint = None
    if status == "waiting":
        hint = OPTION_HINT
    elif status == "done" and not active:
        if job.get("option_error"):
            hint = f"Die VM-Option in Proxmox ließ sich nicht einschalten: {job['option_error']}"
        elif job.get("channel"):
            hint = "Der Dienst läuft nicht."
        elif option or _recent(job.get("option_set_at"), guest.host):
            hint = RESTART_HINT
        else:
            hint = OPTION_HINT
    return {"status": status, "label": LABEL.get(status, status), "error": job.get("error"), "hint": hint,
            "option": option, "active": active, "finished_at": job.get("finished_at"),
            "by": job.get("by"), "can_install": agent_ready(agent) and status not in RUNNING + ("done",)}


def _recent(set_at: Optional[str], host: Optional[PveHost]) -> bool:
    """Eben erst eingeschaltet - die Gästeliste (stündlich) weiß es noch nicht."""
    at = _parse(set_at)
    return bool(at and (host is None or host.guests_at is None or host.guests_at < at))


def _guest(link: Optional[PveLink], host: Optional[PveHost]) -> Guest:
    for g in (host.guests if link and host else None) or []:
        if str(g.get("vmid")) == str(link.vmid):
            return Guest(link, host, g["qga"] if isinstance(g.get("qga"), bool) else None, bool(g.get("qga_ok")))
    return Guest(link, host)


async def guest_of(db: AsyncSession, agent: Agent) -> Guest:
    """Proxmox-Zuordnung des Rechners."""
    link = (await db.execute(select(PveLink).where(PveLink.agent_id == agent.id))).scalars().first()
    return _guest(link, await db.get(PveHost, link.host_id) if link else None)


def option_due(job: Dict[str, Any], guest: Guest, now: datetime) -> bool:
    """VM-Option jetzt einschalten? Rein, für Tests."""
    link, host = guest.link, guest.host
    if job.get("status") != "done" or job.get("option_set_at") or guest.option is not False:
        return False                                    # nicht so weit, schon getan, schon an oder unbekannt
    if not (link and host and host.enabled and link.guest_type == "qemu" and link.matched_by in ("mac", "manual")):
        return False
    if int(job.get("option_attempts") or 0) >= MAX_ATTEMPTS:
        return False
    last = _parse(job.get("option_tried_at"))
    return last is None or now - last >= RETRY


async def set_option(agent: Agent, guest: Guest) -> None:
    """VM-Option in Proxmox einschalten. Der Aufrufer committet."""
    from . import journal
    job, now = job_of(agent), datetime.utcnow()
    where = f"VM {guest.link.vmid} auf {guest.host.name}"
    try:
        changed = await pve.enable_guest_agent(guest.host, guest.link)
    except pve.PveError as exc:
        attempts = int(job.get("option_attempts") or 0) + 1
        _set_job(agent, {**job, "option_tried_at": _iso(now), "option_attempts": attempts,
                         "option_error": str(exc)[:400]})
        journal.fire(category="rmm", event="guest_agent.option_failed", actor=CREATED_BY, target=agent.hostname,
                     message=f"{agent.hostname}: VM-Option „QEMU Guest Agent“ nicht eingeschaltet ({where}): {exc}")
        return
    _set_job(agent, {**job, "option_set_at": _iso(now), "option_error": None})
    if changed:
        journal.fire(category="rmm", event="guest_agent.option", actor=CREATED_BY, target=agent.hostname,
                     message=f"{agent.hostname}: VM-Option „QEMU Guest Agent“ in Proxmox eingeschaltet ({where}).")


async def track(db: AsyncSession, agent: Agent) -> None:
    """Laufenden Auftrag weiterverfolgen. Der Aufrufer committet."""
    job = job_of(agent)
    if job.get("status") not in RUNNING:
        return
    cmd = await db.get(Command, job["command_id"]) if job.get("command_id") else None
    new = advance(job, cmd, datetime.utcnow())
    if new == job:
        return
    _set_job(agent, new)
    text = {"failed": f"QEMU-Gastagent nicht installiert: {new.get('error')}",
            "done": "QEMU-Gastagent installiert." if new.get("result") == "installed" else None}.get(new["status"])
    if text:
        from . import journal
        journal.fire(category="rmm", event=f"guest_agent.{new['status']}", actor=new.get("by") or CREATED_BY,
                     target=agent.hostname, message=f"{agent.hostname}: {text}")


async def start(db: AsyncSession, agent: Agent, by: str, link: Optional[PveLink]) -> None:
    """Auftrag einreihen (committet)."""
    if not target(agent, link.guest_type if link else None):
        raise GuestAgentError("Der QEMU-Gastagent gehört nur auf Linux-VMs unter Proxmox VE (QEMU/KVM).")
    if not agent_ready(agent):
        raise GuestAgentError(f"Dafür braucht der Rechner den Agent ab {MIN_AGENT} – bitte zuerst aktualisieren.")
    job = job_of(agent)
    if job.get("status") in RUNNING:
        raise GuestAgentError("Die Installation läuft schon.")
    linked = link is not None
    cmd = Command(agent_id=agent.id, shell="sh", command=script(linked), timeout=COMMAND_TIMEOUT, kind="shell",
                  source="QEMU-Gastagent", created_by=CREATED_BY)
    db.add(cmd)
    await db.flush()
    attempts = int(job.get("attempts") or 0) if job.get("status") == "failed" else 0
    _set_job(agent, {"status": "queued", "command_id": cmd.id, "by": by, "linked": linked,
                     "attempts": attempts + 1, "started_at": _iso(datetime.utcnow()),
                     "finished_at": None, "error": None})
    await db.commit()
    agentwake.notify(agent.id, delay=0.5)


async def tick() -> int:
    from . import agentupdate, rmm
    from .database import async_session
    started = 0
    async with async_session() as db:
        agents = (await db.execute(select(Agent).where(
            Agent.agent_uid.is_not(None), func.lower(Agent.platform) == "linux")
            .order_by(Agent.hostname))).scalars().all()
        for a in agents:
            await track(db, a)
        await db.commit()
        cfg = await load_config(db)
        links = {x.agent_id: x for x in (await db.execute(select(PveLink))).scalars()}
        if cfg["vm_option"]:
            hosts = {h.id: h for h in (await db.execute(select(PveHost))).scalars()}
            todo = [(a, g) for a in agents if (link := links.get(a.id))
                    and option_due(job_of(a), g := _guest(link, hosts.get(link.host_id)), datetime.utcnow())]
            for a, g in todo[:BATCH]:
                await set_option(a, g)
                await db.commit()
        if not cfg["auto"]:
            return 0
        offline_after = int((await rmm.get_thresholds(db))["offline_after"])
        room = BATCH - sum(job_of(a).get("status") in RUNNING for a in agents)
        now = datetime.utcnow()
        for a in agents:
            if room <= 0:
                break
            link = links.get(a.id)
            if not (target(a, link.guest_type if link else None) and agent_ready(a)
                    and due(job_of(a), link is not None, now) and rmm.is_online(a, offline_after)):
                continue
            if agentupdate.job_of(a).get("status") in agentupdate.RUNNING:
                continue                                # der Agent startet gleich neu
            await start(db, a, CREATED_BY + " (automatisch)", link)
            started += 1
            room -= 1
    return started


async def loop() -> None:
    from . import modules
    await asyncio.sleep(150)
    while True:
        await modules.wait_active("rmm")
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.warning("QEMU-Gastagent-Takt: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
