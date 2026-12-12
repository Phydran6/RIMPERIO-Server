# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.12.15.30.00
# Beschreibung: RIMPERIO - Cluster-API: Leader-Pruefung, Zustand, Abgleich
# ==============================================================================
"""
GET  /api/cluster/leader   ohne Anmeldung, fuer Caddy und HAProxy: 200 nur auf
                           dem Leader, sonst 503. Verraet nichts ausser "ja/nein".
GET  /api/cluster/status   Zustand beider Knoten (Admins)
POST /api/cluster/sync     Abgleich jetzt anstossen (Admins)
PUT  /api/cluster/sync-mode  automatisch | manuell (Admins)

Alles Wirksame erledigt der Hostdienst rimperio-cluster; das Backend legt nur
Bitten mit festen Namen in dessen Verzeichnis (app/cluster.py: write_request).
"""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import cluster, journal
from ..auth import get_current_admin
from ..limiter import client_ip

router = APIRouter(prefix="/api/cluster", tags=["Cluster"])


def _require_cluster() -> None:
    if not cluster.ENABLED:
        raise HTTPException(status_code=404, detail="Dieser Server läuft nicht im Cluster.")


@router.get("/leader", include_in_schema=False)
async def leader():
    """Lebenszeichen fuer die Lastverteilung - bewusst ohne Einzelheiten."""
    if await cluster.is_leader():
        return JSONResponse({"leader": True}, headers={"Cache-Control": "no-store"})
    return JSONResponse({"leader": False}, status_code=503, headers={"Cache-Control": "no-store"})


@router.get("/status")
async def status(_=Depends(get_current_admin)):
    if not cluster.ENABLED:
        return {"enabled": False}
    await cluster.is_leader()
    return cluster.status_snapshot()


@router.post("/sync")
async def sync_now(request: Request, admin=Depends(get_current_admin)):
    _require_cluster()
    try:
        cluster.write_request("sync-now")
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Hostdienst nicht erreichbar: {exc}") from exc
    await journal.write(category="system", event="cluster.sync_requested",
                        message="Abgleich der Cluster-Knoten angestoßen.",
                        actor=getattr(admin, "username", "admin"), source_ip=client_ip(request))
    return {"ok": True}


class SyncModeIn(BaseModel):
    mode: Literal["auto", "manual"]


@router.put("/sync-mode")
async def sync_mode(data: SyncModeIn, request: Request, admin=Depends(get_current_admin)):
    _require_cluster()
    try:
        cluster.write_request("sync-mode", data.mode)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Hostdienst nicht erreichbar: {exc}") from exc
    label = "automatisch" if data.mode == "auto" else "manuell"
    await journal.write(category="system", event="cluster.sync_mode",
                        message=f"Abgleich der Cluster-Knoten auf {label} gestellt.",
                        actor=getattr(admin, "username", "admin"), source_ip=client_ip(request))
    return {"ok": True, "mode": data.mode}


class FailbackIn(BaseModel):
    mode: Literal["on", "off", "now"]


@router.put("/failback")
async def failback(data: FailbackIn, request: Request, admin=Depends(get_current_admin)):
    """Rueckkehr zu Knoten 1: automatisch (on), aus (off) oder jetzt (now)."""
    _require_cluster()
    try:
        cluster.write_request("failback", data.mode)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f"Hostdienst nicht erreichbar: {exc}") from exc
    label = {"on": "automatisch", "off": "ausgeschaltet", "now": "jetzt angestoßen"}[data.mode]
    await journal.write(category="system", event="cluster.failback",
                        message=f"Rückkehr zu Knoten 1: {label}.",
                        actor=getattr(admin, "username", "admin"), source_ip=client_ip(request))
    return {"ok": True, "mode": data.mode}
