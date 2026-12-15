# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API der Hypervisor-Überwachung (Proxmox VE, Hyper-V):
#               Übersicht, Einzelansicht, Verlauf, Abfrage jetzt, Einstellungen
# ==============================================================================
"""
Hypervisor-Überwachung (app/hypervisor.py).

    GET  /api/hypervisors                      alle Hypervisoren (Kurzfassung)
    GET  /api/hypervisors/settings             Takt und Schwellen
    PUT  /api/hypervisors/settings             ändern                          (Admin)
    GET  /api/hypervisors/{key}                vollständiger Bericht + offene Alarme
    GET  /api/hypervisors/{key}/history        Verlauf: ?obj=node:pve1|guest:101|storage:pve1/local&hours=24
    POST /api/hypervisors/{key}/refresh        Proxmox jetzt abfragen          (Admin)

`key` ist ``pve:<host_id>`` (Proxmox, vom Server abgefragt) oder
``agent:<id>`` (Hyper-V, vom Agent gemeldet).
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import hypervisor as hv
from .. import rmm
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent, HvState, PveHost, User

router = APIRouter(prefix="/api/hypervisors", tags=["Hypervisor-Überwachung"])


async def _links(db: AsyncSession, states: List[HvState]) -> Dict[int, dict]:
    """Zu jedem Stand: Proxmox-Host bzw. Rechner (Mandanten-Filter greift)."""
    th = await rmm.get_thresholds(db)
    agent_ids = [s.agent_id for s in states if s.agent_id]
    host_ids = [s.pve_host_id for s in states if s.pve_host_id]
    agents = {a.id: a for a in (await db.execute(select(Agent).where(Agent.id.in_(agent_ids)))).scalars()} \
        if agent_ids else {}
    hosts = {h.id: h for h in (await db.execute(select(PveHost).where(PveHost.id.in_(host_ids)))).scalars()} \
        if host_ids else {}
    out: Dict[int, dict] = {}
    for s in states:
        if s.agent_id and s.agent_id in agents:
            a = agents[s.agent_id]
            out[s.id] = {"agent_uid": a.agent_uid, "hostname": a.hostname, "site": a.site or "Standard",
                         "power_state": rmm.power_state(a, th["offline_after"])}
        elif s.pve_host_id and s.pve_host_id in hosts:
            h = hosts[s.pve_host_id]
            out[s.id] = {"pve_host_id": h.id, "url": h.url, "enabled": bool(h.enabled)}
    return out


async def _state(db: AsyncSession, key: str) -> HvState:
    state = (await db.execute(select(HvState).where(HvState.source == key[:48]))).scalar_one_or_none()
    if state is None:
        raise HTTPException(status_code=404, detail="Unbekannter Hypervisor.")
    links = await _links(db, [state])
    if state.id not in links:                       # Rechner/Host eines anderen Mandanten
        raise HTTPException(status_code=404, detail="Unbekannter Hypervisor.")
    return state


@router.get("")
async def overview(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    states = list((await db.execute(select(HvState))).scalars().all())
    links = await _links(db, states)
    problems = await hv.problem_counts(db)
    out = [hv.summary(s, problems.get(s.source, 0), links[s.id]) for s in states if s.id in links]
    # Proxmox-Hosts, die noch nie abgefragt wurden (gerade angebunden)
    seen = {s.pve_host_id for s in states}
    for h in (await db.execute(select(PveHost).where(PveHost.enabled.is_(True)))).scalars():
        if h.id not in seen:
            out.append({"key": f"pve:{h.id}", "platform": "proxmox", "platform_label": "Proxmox VE",
                        "name": h.name, "collected_at": None, "stale": True, "pending": True, "error": None,
                        "nodes": 0, "nodes_online": 0, "guests": 0, "running": 0, "stopped": 0, "storages": 0,
                        "cpu": None, "mem": 0, "maxmem": 0, "problems": 0, "pve_host_id": h.id, "url": h.url})
    out.sort(key=lambda x: (-int(x.get("problems") or 0), (x.get("name") or "").lower()))
    return out


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return {"settings": await hv.get_settings(db), "defaults": hv.DEFAULTS}


@router.put("/settings")
async def put_settings(data: Dict[str, Any], db: AsyncSession = Depends(get_db),
                       user: User = Depends(get_current_admin)) -> dict:
    values = await hv.set_settings(db, data or {})
    rmm.record("hypervisor.settings", f"{user.username}: Hypervisor-Überwachung eingestellt", actor=user.username,
               **values)
    return {"settings": values, "defaults": hv.DEFAULTS}


@router.get("/{key}")
async def detail(key: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    state = await _state(db, key)
    links = await _links(db, [state])
    problems = await hv.active_alerts(db, state)
    return {"summary": hv.summary(state, len(problems), links.get(state.id)),
            "report": state.report or {}, "alerts": [hv.alert_public(a) for a in problems]}


@router.get("/{key}/history")
async def history(key: str, obj: str = Query(..., min_length=3, max_length=160),
                  hours: int = Query(24, ge=1, le=24 * hv.SAMPLE_RETENTION_DAYS),
                  points: int = Query(288, ge=10, le=1000),
                  db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    state = await _state(db, key)
    return await hv.history(db, state, obj, hours, points)


@router.post("/{key}/refresh")
async def refresh(key: str, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)) -> dict:
    state = await _state(db, key)
    if not state.pve_host_id:
        raise HTTPException(status_code=409, detail="Hyper-V meldet der Agent selbst alle 5 Minuten.")
    host: Optional[PveHost] = await db.get(PveHost, state.pve_host_id)
    if host is None or not host.enabled:
        raise HTTPException(status_code=409, detail="Proxmox-Host ist ausgeschaltet.")
    db.expunge(host)
    state = await hv.poll_pve(db, host)
    links = await _links(db, [state])
    problems = await hv.active_alerts(db, state)
    return {"summary": hv.summary(state, len(problems), links.get(state.id)),
            "report": state.report or {}, "alerts": [hv.alert_public(a) for a in problems]}
