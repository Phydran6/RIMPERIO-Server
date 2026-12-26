# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.26.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API QEMU-Gastagent auf Proxmox-VMs (app/guestagent.py)
# ==============================================================================
"""
* ``GET  /api/guest-agent/config``        Automatik (auto) und VM-Option in Proxmox (vm_option)
* ``PUT  /api/guest-agent/config``        beides umschalten
* ``POST /api/guest-agent/agents/{uid}``  auf einem Rechner jetzt installieren
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import guestagent, journal
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent

router = APIRouter(prefix="/api/guest-agent", tags=["QEMU-Gastagent"])


class ConfigIn(BaseModel):
    auto: Optional[bool] = None
    vm_option: Optional[bool] = None


@router.get("/config")
async def get_config(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)) -> dict:
    return await guestagent.load_config(db)


@router.put("/config")
async def put_config(data: ConfigIn, db: AsyncSession = Depends(get_db), user=Depends(get_current_admin)) -> dict:
    cfg = await guestagent.save_config(db, data.model_dump(exclude_none=True))
    journal.fire(category="rmm", event="guest_agent.config", actor=user.username, target="QEMU-Gastagent",
                 message=f"{user.username}: QEMU-Gastagent automatisch installieren {'an' if cfg['auto'] else 'aus'}, "
                         f"VM-Option in Proxmox einschalten {'an' if cfg['vm_option'] else 'aus'}.")
    return cfg


@router.post("/agents/{uid}", status_code=202)
async def install(uid: str, db: AsyncSession = Depends(get_db), user=Depends(get_current_admin)) -> dict:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    await guestagent.track(db, agent)
    guest = await guestagent.guest_of(db, agent)
    try:
        await guestagent.start(db, agent, user.username, guest.link)
    except guestagent.GuestAgentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return guestagent.view(agent, guest)
