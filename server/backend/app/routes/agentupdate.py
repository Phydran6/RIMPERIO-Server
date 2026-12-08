# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.08.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Agent-Update (app/agentupdate.py) für Web und App
# ==============================================================================
"""
* ``GET  /api/agent-update``               Übersicht: Zielversion, Einstellungen, Zustand je Agent
* ``PUT  /api/agent-update/config``        Automatik an/aus, nur bei Änderungen, Gruppengröße, Zeitfenster
* ``POST /api/agent-update/resume``        angehaltene Automatik fortsetzen
* ``POST /api/agent-update/agents/{uid}``  einen Agent jetzt aktualisieren
* ``POST /api/agent-update/all``           alle veralteten (online) Agents jetzt aktualisieren
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import agentupdate, journal, rmm
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent

router = APIRouter(prefix="/api/agent-update", tags=["Agent-Update"])


class WindowIn(BaseModel):
    enabled: Optional[bool] = None
    start: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    end: Optional[str] = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    tz: Optional[str] = Field(default=None, max_length=64)
    days: Optional[List[int]] = None


class ConfigIn(BaseModel):
    auto: Optional[bool] = None
    only_changed: Optional[bool] = None
    batch: Optional[int] = Field(default=None, ge=1, le=50)
    window: Optional[WindowIn] = None


class AllIn(BaseModel):
    include_unchanged: bool = False


def _who(user, request_from_app: bool = False) -> str:
    return user.username + (" (App)" if request_from_app else "")


@router.get("")
async def overview(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)) -> dict:
    return await agentupdate.overview(db)


@router.put("/config")
async def put_config(data: ConfigIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_admin)) -> dict:
    incoming = data.model_dump(exclude_none=True)
    if "window" in incoming:
        incoming["window"] = {**(await agentupdate.load_config(db))["window"], **incoming["window"]}
    cfg = await agentupdate.save_config(db, incoming)
    journal.fire(category="rmm", event="agent_update.config", actor=user.username, target="Agent-Update",
                 message=f"{user.username}: Agent-Update automatisch {'an' if cfg['auto'] else 'aus'}, "
                         f"Gruppen zu {cfg['batch']}, nur bei Änderungen {'ja' if cfg['only_changed'] else 'nein'}.")
    return cfg


@router.post("/resume")
async def resume(db: AsyncSession = Depends(get_db), user=Depends(get_current_admin)) -> dict:
    await agentupdate.resume(db)
    journal.fire(category="rmm", event="agent_update.resume", actor=user.username, target="Agent-Update",
                 message=f"{user.username}: automatische Agent-Updates fortgesetzt.")
    return {"ok": True}


@router.post("/agents/{uid}", status_code=202)
async def update_one(uid: str, app: bool = False, db: AsyncSession = Depends(get_db),
                     user=Depends(get_current_admin)) -> dict:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    try:
        return await agentupdate.start(db, agent, _who(user, app))
    except agentupdate.UpdateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/all", status_code=202)
async def update_all(data: AllIn, app: bool = False, db: AsyncSession = Depends(get_db),
                     user=Depends(get_current_admin)) -> dict:
    target = agentupdate.target_version()
    th = await rmm.get_thresholds(db)
    started, skipped = [], []
    for agent in (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)))).scalars().all():
        changed = await agentupdate.changed_between(db, agent.agent_version or "", target)
        s = agentupdate.status_of(agent, target, changed)
        wanted = s["status"] in ("outdated", "failed") or (data.include_unchanged and s["status"] == "unchanged")
        if not wanted:
            continue
        if not rmm.is_online(agent, int(th["offline_after"])):
            skipped.append({"hostname": agent.hostname, "reason": "offline"})
            continue
        try:
            await agentupdate.start(db, agent, _who(user, app), target)
            started.append(agent.hostname)
        except agentupdate.UpdateError as exc:
            skipped.append({"hostname": agent.hostname, "reason": str(exc)})
    return {"target": target, "started": started, "skipped": skipped}
