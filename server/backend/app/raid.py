# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - RAID-Überwachung: Bericht des Agents auswerten, Alarme
# ==============================================================================
"""
RAID-Überwachung.

Der Agent schickt alle 5 Minuten mit dem Check-in einen RAID-Bericht
(agent/internal/core/raid.go): Software-RAID (mdadm, ZFS, Btrfs, Storage
Spaces, Windows-Spiegel) und Hardware-Controller (storcli/perccli, MegaCli,
ssacli, arcconf, Dell omreport). Hier wird daraus:

* **kritisch** – Verbund ausgefallen oder läuft eingeschränkt (Platte weg),
  oder ein bekannter Verbund ist verschwunden,
* **Warnung**  – Verbund wird neu aufgebaut (noch ohne volle Redundanz),
  Zustand unbekannt, oder ein RAID-Controller steckt im System, dessen
  Werkzeug fehlt (dann bliebe ein Ausfall unbemerkt),
* **Entwarnung** – wieder in Ordnung.

Alarme laufen über `rmm.raise_alert` (Art `raid:<quelle>:<name>`), sind also
quittierbar und gehen über Mail, Telegram, n8n und die App (Ereignis
`rmm_raid`). Ein kritischer RAID-Alarm, der sich von selbst erledigt, bleibt
offen, bis ihn jemand quittiert.

`agents.raid` hält den letzten Bericht und die bekannten Verbünde. Was einmal
da war und fehlt, obwohl die Quelle gelesen wurde, meldet sich als
„nicht mehr gefunden“ — bis es wieder auftaucht oder jemand den Alarm schließt
(dann wird der Verbund vergessen).
"""

from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import rmm
from .models import Agent, RmmAlert

STATES = ("ok", "checking", "rebuilding", "degraded", "failed", "unknown")

SOURCE_LABEL = {
    "mdadm": "Linux-Software-RAID (mdadm)", "zfs": "ZFS", "btrfs": "Btrfs",
    "storcli": "MegaRAID (storcli)", "perccli": "Dell PERC (perccli)", "megacli": "MegaRAID (MegaCli)",
    "omreport": "Dell OpenManage", "ssacli": "HPE Smart Array (ssacli)", "arcconf": "Adaptec/Microchip (arcconf)",
    "storage_spaces": "Windows-Speicherplätze", "dynamic_disk": "Windows-Spiegel (dynamische Datenträger)",
}

STATE_LABEL = {"ok": "in Ordnung", "checking": "Prüflauf", "rebuilding": "wird neu aufgebaut",
               "degraded": "eingeschränkt – ohne volle Redundanz", "failed": "AUSGEFALLEN",
               "unknown": "Zustand unbekannt"}

MAX_ARRAYS = 200


def array_key(a: dict) -> str:
    return f"raid:{a.get('source') or '?'}:{a.get('name') or '?'}"[:128]


def gap_key(g: dict) -> str:
    return f"raid-gap:{g.get('controller') or '?'}"[:128]


def _label(a: dict) -> str:
    name = a.get("name") or "?"
    level = a.get("level") or ""
    ctrl = a.get("controller") or SOURCE_LABEL.get(a.get("source") or "", a.get("source") or "")
    return f"RAID {name}" + (f" ({level})" if level else "") + (f" – {ctrl}" if ctrl else "")


def _member_summary(a: dict) -> str:
    bad = [m for m in (a.get("members") or [])
           if isinstance(m, dict) and m.get("state") in ("failed", "missing", "rebuilding")]
    if not bad:
        return ""
    parts = []
    for m in bad[:6]:
        what = {"failed": "defekt", "missing": "fehlt", "rebuilding": "wird aufgebaut"}[m["state"]]
        parts.append(f"{m.get('name') or '?'} {what}")
    return "Platten: " + ", ".join(parts)


def finding_for(hostname: str, a: dict) -> Optional[Tuple[str, str]]:
    """(Schwere, Text) für einen Verbund - None, wenn alles gut ist."""
    state = a.get("state") if a.get("state") in STATES else "unknown"
    if state in ("ok", "checking"):
        return None
    text = f"{hostname}: {_label(a)} {STATE_LABEL[state]}"
    if state == "rebuilding" and isinstance(a.get("progress"), (int, float)):
        text += f" ({a['progress']:.0f} %)"
    extra = [x for x in (a.get("raw") and f"Status: {a['raw']}", _member_summary(a), a.get("note")) if x]
    if extra:
        text += ". " + ". ".join(extra)
    severity = "critical" if state in ("failed", "degraded") else "warning"
    return severity, text[:512]


def evaluate(hostname: str, report: dict, previous: Optional[dict]) -> Tuple[Dict[str, tuple], Dict[str, dict], set]:
    """Was gemeldet werden muss.

    Liefert (findings, known, covered):
      findings: Art → (Schwere, Text, Zusatz) für alles, was nicht in Ordnung ist
      known:    alle bekannten Verbünde (für den nächsten Vergleich)
      covered:  Arten, über die dieser Bericht etwas aussagt - nur die dürfen
                entwarnt werden (eine Quelle, die diesmal nicht lesbar war,
                sagt nichts)
    """
    arrays = [a for a in (report.get("arrays") or []) if isinstance(a, dict)][:MAX_ARRAYS]
    sources = {s for s in (report.get("sources") or []) if isinstance(s, str)}
    known: Dict[str, dict] = dict(((previous or {}).get("known") or {}))
    findings: Dict[str, tuple] = {}
    covered: set = set()
    current = set()
    for a in arrays:
        key = array_key(a)
        current.add(key)
        covered.add(key)
        known[key] = {"source": a.get("source"), "name": a.get("name"), "level": a.get("level"),
                      "controller": a.get("controller")}
        f = finding_for(hostname, a)
        if f:
            findings[key] = (f[0], f[1], {"array": a})
    for key, info in list(known.items()):
        if key in current or info.get("source") not in sources:
            continue
        covered.add(key)
        findings[key] = ("critical", f"{hostname}: {_label(info)} nicht mehr gefunden – Verbund "
                                     f"zerfallen, abgezogen oder Controller weg?",
                         {"array": {**info, "state": "missing"}})
    for g in report.get("unmonitored") or []:
        if not isinstance(g, dict):
            continue
        key = gap_key(g)
        covered.add(key)
        findings[key] = ("warning", f"{hostname}: RAID-Controller {g.get('controller') or '?'} wird nicht "
                                    f"überwacht. {g.get('hint') or ''}".strip()[:512], {"gap": g})
    return findings, known, covered


def summary(report: Optional[dict]) -> dict:
    """Kurzfassung für Listen: schlechtester Zustand und Anzahl."""
    if not isinstance(report, dict):
        return {"state": None, "arrays": 0, "unmonitored": 0}
    order = {"ok": 0, "checking": 1, "unknown": 2, "rebuilding": 3, "degraded": 4, "failed": 5}
    worst = None
    arrays = [a for a in report.get("arrays") or [] if isinstance(a, dict)]
    for a in arrays:
        st = a.get("state") if a.get("state") in order else "unknown"
        if worst is None or order[st] > order[worst]:
            worst = st
    gaps = len(report.get("unmonitored") or [])
    return {"state": worst, "arrays": len(arrays), "unmonitored": gaps}


async def ingest(db: AsyncSession, agent: Agent, report: dict) -> None:
    """Bericht speichern und Alarme setzen bzw. entwarnen."""
    previous = agent.raid if isinstance(agent.raid, dict) else None
    findings, known, covered = evaluate(agent.hostname, report, previous)
    for key, (severity, text, extra) in findings.items():
        await rmm.raise_alert(db, agent, key, severity, text, detail=extra)
    active = (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id == agent.id, RmmAlert.active.is_(True),
        RmmAlert.kind.like("raid%")))).scalars().all()
    for a in active:
        # Lücken (Controller ohne Werkzeug) stehen in jedem Bericht vollständig.
        if a.kind not in findings and (a.kind in covered or a.kind.startswith("raid-gap:")):
            await rmm.resolve_alert(db, agent, a.kind)
    agent.raid = {"report": report, "known": known, "summary": summary(report)}
    agent.raid_at = datetime.utcnow()


def forget(agent: Agent, kind: str) -> bool:
    """Verbund vergessen (Alarm „nicht mehr gefunden“ von Hand geschlossen)."""
    if not isinstance(agent.raid, dict) or not kind.startswith("raid:"):
        return False
    known = dict(agent.raid.get("known") or {})
    current = {array_key(a) for a in ((agent.raid.get("report") or {}).get("arrays") or [])
               if isinstance(a, dict)}
    if kind in known and kind not in current:
        known.pop(kind)
        agent.raid = {**agent.raid, "known": known}
        return True
    return False


def public(agent: Agent) -> Optional[dict]:
    """Für die Oberfläche: letzter Bericht, Zeitpunkt, Kurzfassung."""
    if not isinstance(agent.raid, dict):
        return None
    report = agent.raid.get("report") or {}
    return {"collected_at": rmm.iso(agent.raid_at), "arrays": report.get("arrays") or [],
            "sources": report.get("sources") or [], "unmonitored": report.get("unmonitored") or [],
            "errors": report.get("errors") or [], "summary": summary(report),
            "source_labels": {k: v for k, v in SOURCE_LABEL.items()},
            "missing": [{**v, "key": k} for k, v in (agent.raid.get("known") or {}).items()
                        if k not in {array_key(a) for a in report.get("arrays") or [] if isinstance(a, dict)}
                        and v.get("source") in (report.get("sources") or [])]}

