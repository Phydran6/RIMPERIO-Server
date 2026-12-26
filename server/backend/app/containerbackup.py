# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.26.17.00.00
# Beschreibung: RIMPERIO - Container-Updates: altes Image nur mit den Daten von
#               vorher zurueck
# ==============================================================================
"""
Rueckweg eines Container-Updates
================================

War der neue Container einmal gestartet, kann er seine Datenbank umgebaut haben.
Darum sichert der Agent ab ``MIN_AGENT`` vorher alle beschreibbaren Mounts und
spielt sie zusammen mit dem alten Image zurueck (agent/internal/core/
docker_backup.go). Aeltere Agents kennen nur das Image - sie bekommen nie mehr
``rollback: true``.

Archiv und altes Image bleiben auf dem Rechner, bis der Server sie nach
bestandener Pruefung mit ``docker_release`` freigibt.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, List

from sqlalchemy.ext.asyncio import AsyncSession

from . import agentwake
from .containers import version_tuple
from .models import Agent, Command

MIN_AGENT = "0.75.0"
DEFAULT_MAX_MB = 2048


def capable(agent: Agent) -> bool:
    """Spielt dieser Agent mit dem Image auch die Daten zurueck?"""
    return version_tuple(agent.agent_version or "") >= version_tuple(MIN_AGENT)


def backup_ids(result: Any) -> List[str]:
    """Kennungen der Sicherungen aus der Antwort auf docker_update."""
    results = result.get("results") if isinstance(result, dict) else None
    return [str(o["backup"]) for o in results or [] if isinstance(o, dict) and o.get("backup")]


async def release(db: AsyncSession, agent: Agent, ids: Iterable[str], days: int, source: str) -> None:
    """Pruefung bestanden: Der Agent darf die Sicherungen nach `days` Tagen loeschen."""
    ids = list(ids)
    if not ids:
        return
    db.add(Command(agent_id=agent.id, shell="sh", command=json.dumps({"backups": ids, "days": max(0, int(days))}),
                   timeout=600, kind="docker_release", source=source[:128], created_by="patch"))
    await db.flush()
    agentwake.notify(agent.id, delay=1.0)
