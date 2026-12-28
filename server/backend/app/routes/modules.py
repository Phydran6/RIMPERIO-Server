# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.21.00.00
# Beschreibung: RIMPERIO - Module ein- und ausschalten (RMM, MDM, LogM)
# ==============================================================================
"""``GET /api/modules`` darf jeder Angemeldete - daraus baut die Oberflaeche ihr
Menue. Aendern darf nur ein Administrator des Betreibers (app/modules.py)."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import background, hostd, journal, modules
from ..auth import get_current_user
from ..database import get_db
from ..limiter import client_ip as real_client_ip
from ..models import User
from .tenants import provider_admin

router = APIRouter(prefix="/api/modules", tags=["Module"])


class ModulesIn(BaseModel):
    enabled: List[str] = Field(..., min_length=1, max_length=10)


@router.get("")
async def get_modules(user: User = Depends(get_current_user)) -> dict:
    out = modules.public()
    if user.role == "admin" and user.tenant_id is None:
        out["containers"] = {**modules.container_state(), "host_access": hostd.available()}
    return out


@router.put("")
async def set_modules(data: ModulesIn, request: Request, db: AsyncSession = Depends(get_db),
                      admin: User = Depends(provider_admin)) -> dict:
    """Module waehlen. Daten bleiben erhalten; Syslog und guacd starten bzw.
    stoppen im Hintergrund (Stand: ``containers`` in GET)."""
    before = modules.enabled()
    try:
        after = await modules.store_state(db, data.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if after != before:
        await journal.record(
            db, category="settings", event="modules.changed", level="warning",
            message="Module geändert: " + ", ".join(modules.LABELS[m] for m in modules.ordered(after)),
            actor=admin.username, source_ip=real_client_ip(request),
            detail={"before": modules.ordered(before), "after": modules.ordered(after)})
        if hostd.available():
            background.spawn(modules.apply_containers())
    return modules.public()
