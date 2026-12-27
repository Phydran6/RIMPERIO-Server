# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Hardware-Zustand (SMART, RAM, Treiber, Abstürze) und Specs
# ==============================================================================
"""
Hardware-Zustand und Specs.

Der Agent schickt alle 15 Minuten mit dem Check-in einen Zustandsbericht
(agent/internal/core/specs.go, Feld ``hwhealth``):

* ``disks``   – jede physische Platte mit SMART (Ausfall vorhergesagt,
  umgelagerte/schwebende Sektoren, Verschleiß, Temperatur),
* ``events``  – erkannte Probleme: Speicherfehler (ECC/EDAC, WHEA,
  Speicherdiagnose), CPU-/PCIe-Fehler (Machine Check), Treiberprobleme
  (Geräte mit Fehlercode, fehlende Firmware), Bluescreens und unerwartete
  Neustarts, Plattenfehler aus Kernel-Log bzw. Ereignisprotokoll,
* ``sources`` – was gelesen werden konnte; ``gaps`` – was nicht und warum.

Jedes Ereignis wird ein quittierbarer Alarm (Art ``hw:<art>:<schlüssel>``,
Ereignis ``rmm_hardware``). Der Bericht ist vollständig: Was fehlt, ist
behoben – aber nur, wenn die Quelle diesmal gelesen wurde.

Die Specs (BIOS, Seriennummer, RAM-Riegel …) kommen mit der Inventur
(``agent.inventory["specs"]``); ``fleet_row`` macht daraus eine Zeile für die
Asset-Liste.
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import rmm
from .models import Agent, RmmAlert

MAX_EVENTS = 200
MAX_DISKS = 64

KIND_LABEL = {
    "disk": "Platte", "memory": "Arbeitsspeicher", "cpu": "Prozessor", "pci": "PCIe",
    "driver": "Treiber", "crash": "Absturz",
}

# Welche Quelle sagt über welche Ereignis-Schlüssel etwas aus (Präfix → Quellen).
# Nur dann darf ein fehlendes Ereignis als behoben gelten.
_SOURCE_FOR_PREFIX = (
    ("disk:", ("smart", "physical-disk")),
    ("klog:", ("kernel-log",)),
    ("edac:", ("edac",)),
    ("pnp:", ("pnp",)),
    ("whea:", ("eventlog",)),
    ("memdiag", ("eventlog",)),
    ("bugcheck", ("eventlog",)),
    ("kernel-power", ("eventlog",)),
    ("evt:", ("eventlog",)),
)


def alert_kind(event: dict) -> str:
    """Stabile Alarm-Art für ein Ereignis (höchstens 128 Zeichen)."""
    kind = str(event.get("kind") or "other")[:16]
    key = str(event.get("key") or "")
    full = f"hw:{kind}:{key}"
    if len(full) <= 128:
        return full
    digest = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:12]
    return f"hw:{kind}:{key[:128 - len(kind) - 18]}~{digest}"


def _event_key(alert_kind_: str) -> str:
    """Schlüssel des Agents aus der Alarm-Art (hw:<art>:<schlüssel>)."""
    parts = alert_kind_.split(":", 2)
    return parts[2] if len(parts) == 3 else ""


def covered_by(alert_kind_: str, sources: set) -> bool:
    key = _event_key(alert_kind_)
    for prefix, srcs in _SOURCE_FOR_PREFIX:
        if key.startswith(prefix):
            return any(s in sources for s in srcs)
    return False


def evaluate(report: dict) -> Dict[str, tuple]:
    """Art → (Schwere, Text, Zusatz) für jedes gemeldete Problem."""
    findings: Dict[str, tuple] = {}
    for ev in (report.get("events") or [])[:MAX_EVENTS]:
        if not isinstance(ev, dict) or not ev.get("key") or not ev.get("title"):
            continue
        sev = "critical" if ev.get("severity") == "critical" else "warning"
        text = str(ev["title"])
        if ev.get("detail"):
            text += f" – {ev['detail']}"
        kind = alert_kind(ev)
        prev = findings.get(kind)
        if prev and rmm.SEVERITY_RANK.get(prev[0], 1) >= rmm.SEVERITY_RANK.get(sev, 1):
            continue
        findings[kind] = (sev, text[:512], {"event": {k: ev.get(k) for k in
                                                      ("kind", "key", "severity", "title", "detail", "count", "last")}})
    return findings


def summary(report: Optional[dict]) -> dict:
    """Kurzfassung für Listen."""
    if not isinstance(report, dict):
        return {"state": None, "events": 0, "critical": 0, "disks": 0, "disks_bad": 0, "gaps": 0}
    events = [e for e in report.get("events") or [] if isinstance(e, dict)]
    disks = [d for d in report.get("disks") or [] if isinstance(d, dict)]
    crit = sum(1 for e in events if e.get("severity") == "critical")
    bad = sum(1 for d in disks if d.get("health") in ("warning", "failed"))
    state = "critical" if crit else ("warning" if events else "ok")
    return {"state": state, "events": len(events), "critical": crit, "disks": len(disks),
            "disks_bad": bad, "gaps": len(report.get("gaps") or [])}


def _clean(report: dict) -> dict:
    return {"collected_at": report.get("collected_at"),
            "events": [e for e in report.get("events") or [] if isinstance(e, dict)][:MAX_EVENTS],
            "disks": [d for d in report.get("disks") or [] if isinstance(d, dict)][:MAX_DISKS],
            "sources": [s for s in report.get("sources") or [] if isinstance(s, str)][:20],
            "gaps": [str(g)[:400] for g in report.get("gaps") or []][:20]}


async def ingest(db: AsyncSession, agent: Agent, report: dict) -> None:
    """Bericht speichern, Alarme setzen bzw. entwarnen."""
    report = _clean(report)
    findings = evaluate(report)
    sources = set(report["sources"])
    for kind, (sev, text, extra) in findings.items():
        await rmm.raise_alert(db, agent, kind, sev, text, detail=extra)
    active = (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id == agent.id, RmmAlert.active.is_(True),
        RmmAlert.kind.like("hw:%")))).scalars().all()
    # Platten ohne gelesenes SMART (USB): Der Bericht sagt über sie nichts.
    unread = {f"disk:{d['serial']}" for d in report["disks"] if d.get("serial") and d.get("health") == "unknown"}
    for a in active:
        if a.kind not in findings and covered_by(a.kind, sources) and _event_key(a.kind) not in unread:
            await rmm.resolve_alert(db, agent, a.kind)
    agent.hwhealth = {"report": report, "summary": summary(report)}
    agent.hwhealth_at = datetime.utcnow()


def public(agent: Agent) -> dict:
    """Für die Oberfläche: Specs aus der Inventur und der letzte Zustand."""
    inv = agent.inventory if isinstance(agent.inventory, dict) else {}
    hw = agent.hwhealth if isinstance(agent.hwhealth, dict) else {}
    report = hw.get("report") or {}
    return {"specs": inv.get("specs") if isinstance(inv.get("specs"), dict) else None,
            "specs_at": inv.get("collected_at"),
            "health_at": rmm.iso(agent.hwhealth_at),
            "events": report.get("events") or [], "disks": report.get("disks") or [],
            "sources": report.get("sources") or [], "gaps": report.get("gaps") or [],
            "summary": summary(report if hw else None), "kind_labels": KIND_LABEL}


def _mem_gb(mb) -> Optional[float]:
    try:
        return round(float(mb) / 1024, 1) if mb else None
    except (TypeError, ValueError):
        return None


def fleet_row(agent: Agent) -> dict:
    """Eine Zeile der Asset-Liste (alle Rechner, für Tabelle und CSV)."""
    inv = agent.inventory if isinstance(agent.inventory, dict) else {}
    s = inv.get("specs") if isinstance(inv.get("specs"), dict) else {}
    osinfo = s.get("os") or {}
    bios = s.get("bios") or {}
    cpus: List[dict] = [c for c in s.get("cpus") or [] if isinstance(c, dict)]
    disks: List[dict] = [d for d in s.get("disks") or [] if isinstance(d, dict)]
    mem = [m for m in s.get("memory") or [] if isinstance(m, dict)]
    hw = agent.hwhealth if isinstance(agent.hwhealth, dict) else {}
    sec = s.get("security") or {}
    cpu = cpus[0].get("name") if cpus else inv.get("cpu_model")
    if len(cpus) > 1 and cpu:
        cpu = f"{len(cpus)}× {cpu}"
    return {
        "agent_uid": agent.agent_uid, "hostname": agent.hostname, "site": agent.site or "Standard",
        "platform": agent.platform or "", "manufacturer": s.get("manufacturer") or "",
        "model": s.get("model") or "", "serial": s.get("serial") or "", "chassis": s.get("chassis") or "",
        "virtual": s.get("virtual") or "", "cpu": cpu or "",
        "cores": sum(int(c.get("cores") or 0) for c in cpus) or inv.get("cpu_cores"),
        "memory_gb": _mem_gb(s.get("memory_mb") or inv.get("mem_total_mb")),
        "memory_modules": len(mem), "memory_slots": s.get("memory_slots"),
        "disks": "; ".join(f"{d.get('model') or d.get('name')} {round(float(d.get('size_gb') or 0))} GB"
                           for d in disks)[:300],
        "os": osinfo.get("name") or agent.os or "", "os_build": osinfo.get("build") or osinfo.get("version") or "",
        "bios": " ".join(x for x in (bios.get("vendor"), bios.get("version"), bios.get("date")) if x),
        "domain": s.get("domain") or "", "users": ", ".join(s.get("users") or []),
        "tpm": sec.get("tpm") or "", "secure_boot": sec.get("secure_boot"),
        "encryption": ", ".join(sec.get("encryption") or []), "antivirus": ", ".join(sec.get("antivirus") or []),
        "health": (hw.get("summary") or {}).get("state"),
        "specs_at": inv.get("collected_at"), "has_specs": bool(s),
    }

