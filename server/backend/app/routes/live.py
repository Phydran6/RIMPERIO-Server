# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Live zusehen: Liste der Vorgänge und ihr Protokoll, für Web und App
# ==============================================================================
"""
Web und App fragen im Sekundentakt nach. Das Protokoll kommt dabei nur in Teilen: ``after`` ist die letzte Zeile, die
schon da ist, ``mark`` der letzte Stand. Hat sich nichts getan, ist die Antwort klein.

Nur für Admins: Im Protokoll steht, welche Apps und Dateien auf einem Handy liegen und was Befehle ausgeben.
"""
from __future__ import annotations

import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from .. import livesources
from ..auth import get_current_admin
from ..database import get_db
from ..models import User

router = APIRouter(prefix="/api/live", tags=["Live"])


@router.get("")
async def overview(about: str = Query(default="", max_length=80), area: str = Query(default="", max_length=200),
                   db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Was gerade läuft, dazu was in der letzten Stunde fertig wurde. ``about``: nur zu „mdm:12“, „nas:3“ ..."""
    rows = await livesources.listing(db, about, tuple(a for a in area.split(",") if a))
    return {"running": sum(1 for r in rows if r["open"]), "runs": rows,
            "areas": [{"key": k, "label": v[0]} for k, v in livesources.AREAS.items() if livesources.allowed(k)]}


@router.get("/{run_id}")
async def one(run_id: str, after: int = Query(default=0, ge=0), mark: str = Query(default="", max_length=40),
              db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Ein Vorgang mit Protokoll. ``reset``: ``lines`` ersetzt alles bisher Geladene, sonst kommt es unten dazu."""
    found = await livesources.detail(db, run_id, after)
    if found is None:
        raise HTTPException(status_code=404, detail="Dieser Vorgang ist nicht mehr da.")
    run, lines, partial = found
    if partial:
        return {"run": run, "lines": lines, "reset": after == 0, "after": lines[-1]["n"] if lines else after, "mark": ""}
    now = hashlib.sha256(json.dumps(lines).encode()).hexdigest()[:16]
    return {"run": run, "lines": [] if now == mark else lines, "reset": now != mark, "after": 0, "mark": now}
