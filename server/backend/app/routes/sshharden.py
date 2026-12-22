# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.02.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API SSH-Härtung fremder Linux-Rechner über den Agent
#               (app/sshharden.py)
# ==============================================================================
"""
* ``GET  /api/rmm/agents/{uid}/ssh-harden``  Stand (letzte Abfrage, laufender Auftrag, CA aus OpenBao)
* ``POST /api/rmm/agents/{uid}/ssh-harden``  ``{"op": "status"|"apply"|"confirm"|"revert",
  "level": "strict"|"keys", "use_ca": bool, "force": bool}`` (nur Admins)
"""

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import sshharden
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent

router = APIRouter(prefix="/api/rmm/agents", tags=["SSH-Härtung"])


class HardenIn(BaseModel):
    op: Literal["status", "apply", "confirm", "revert"]
    level: Optional[Literal["strict", "keys"]] = None
    use_ca: bool = False
    force: bool = False


async def _agent(db: AsyncSession, uid: str) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    return agent


@router.get("/{uid}/ssh-harden")
async def get_state(uid: str, db: AsyncSession = Depends(get_db), _=Depends(get_current_user)) -> dict:
    agent = await _agent(db, uid)
    state = await sshharden.track(db, agent)
    return sshharden.view(agent, state, await sshharden.openbao_ca())


@router.post("/{uid}/ssh-harden", status_code=202)
async def post_action(uid: str, data: HardenIn, db: AsyncSession = Depends(get_db),
                      user=Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    if data.op == "apply" and not data.level:
        raise HTTPException(status_code=422, detail="Stufe fehlt (strict oder keys).")
    try:
        out = await sshharden.start(db, agent, data.op, user.username, level=data.level or "",
                                    use_ca=data.use_ca, force=data.force)
    except sshharden.HardenError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out["openbao_ca"] = await sshharden.openbao_ca() or None
    return out
