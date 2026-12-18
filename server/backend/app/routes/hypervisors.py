# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.17.20.00.00
# Beschreibung: RIMPERIO - API der Hypervisor-Überwachung (Proxmox VE, VMware,
#               Hyper-V): Übersicht, Einzelansicht, Verlauf, Abfrage jetzt,
#               Einstellungen, VMware vCenter/ESXi anbinden
# ==============================================================================
"""
Hypervisor-Überwachung (app/hypervisor.py).

    GET  /api/hypervisors                      alle Hypervisoren (Kurzfassung)
    GET  /api/hypervisors/settings             Takt und Schwellen
    PUT  /api/hypervisors/settings             ändern                          (Admin)
    GET  /api/hypervisors/{key}                vollständiger Bericht + offene Alarme
    GET  /api/hypervisors/{key}/history        Verlauf: ?obj=node:pve1|guest:101|storage:pve1/local&hours=24
    POST /api/hypervisors/{key}/refresh        Proxmox/VMware jetzt abfragen   (Admin)

    GET    /api/hypervisors/vmware             angebundene vCenter/ESXi        (Admin)
    POST   /api/hypervisors/vmware/test        Adresse und Anmeldung prüfen    (Admin)
    POST   /api/hypervisors/vmware             anbinden                        (Admin)
    PUT    /api/hypervisors/vmware/{id}        ändern                          (Admin)
    DELETE /api/hypervisors/vmware/{id}        entfernen                       (Admin)

`key` ist ``pve:<host_id>`` (Proxmox, vom Server abgefragt), ``vmw:<id>``
(VMware, vom Server abgefragt) oder ``agent:<id>`` (Hyper-V, vom Agent
gemeldet).
"""

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import hvvmw, journal, relay, vault
from .. import hypervisor as hv
from .. import rmm
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent, HvState, PveHost, StoredSecret, User, VmwHost

router = APIRouter(prefix="/api/hypervisors", tags=["Hypervisor-Überwachung"])


async def _links(db: AsyncSession, states: List[HvState]) -> Dict[int, dict]:
    """Zu jedem Stand: Proxmox-Host bzw. Rechner (Mandanten-Filter greift)."""
    th = await rmm.get_thresholds(db)
    agent_ids = [s.agent_id for s in states if s.agent_id]
    host_ids = [s.pve_host_id for s in states if s.pve_host_id]
    vmw_ids = [i for i in (hv.vmw_id(s) for s in states) if i is not None]
    agents = {a.id: a for a in (await db.execute(select(Agent).where(Agent.id.in_(agent_ids)))).scalars()} \
        if agent_ids else {}
    hosts = {h.id: h for h in (await db.execute(select(PveHost).where(PveHost.id.in_(host_ids)))).scalars()} \
        if host_ids else {}
    vmws = {h.id: h for h in (await db.execute(select(VmwHost).where(VmwHost.id.in_(vmw_ids)))).scalars()} \
        if vmw_ids else {}
    out: Dict[int, dict] = {}
    for s in states:
        vid = hv.vmw_id(s)
        if vid is not None:
            if vid in vmws:
                out[s.id] = _vmw_link(vmws[vid])
        elif s.agent_id and s.agent_id in agents:
            a = agents[s.agent_id]
            out[s.id] = {"agent_uid": a.agent_uid, "hostname": a.hostname, "site": a.site or "Standard",
                         "power_state": rmm.power_state(a, th["offline_after"])}
        elif s.pve_host_id and s.pve_host_id in hosts:
            h = hosts[s.pve_host_id]
            out[s.id] = {"pve_host_id": h.id, "url": h.url, "enabled": bool(h.enabled)}
    return out


def _vmw_link(h: VmwHost) -> dict:
    return {"vmw_host_id": h.id, "url": h.url, "enabled": bool(h.enabled), "via_agent_id": h.via_agent_id}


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
    seen_vmw = {hv.vmw_id(s) for s in states}
    for h in (await db.execute(select(VmwHost).where(VmwHost.enabled.is_(True)))).scalars():
        if h.id not in seen_vmw:
            out.append({"key": f"vmw:{h.id}", "platform": "vmware",
                        "platform_label": hv.KIND_LABEL.get(h.kind or "") or "VMware vSphere", "kind": h.kind or None,
                        "name": h.name, "collected_at": None, "stale": True, "pending": True, "error": h.last_error,
                        "nodes": 0, "nodes_online": 0, "guests": 0, "running": 0, "stopped": 0, "storages": 0,
                        "cpu": None, "mem": 0, "maxmem": 0, "problems": 0, **_vmw_link(h)})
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


# =============================================================================
# VMware vCenter / ESXi anbinden
# =============================================================================
class VmwTestIn(BaseModel):
    url: str = Field(min_length=1, max_length=255)
    username: str = Field(default="", max_length=255)
    password: str = Field(default="", max_length=512)
    verify_tls: bool = False
    via_agent_id: Optional[int] = None
    host_id: Optional[int] = Field(default=None, description="vorhandene Anbindung: gespeicherte Anmeldung nehmen")


class VmwIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    url: str = Field(min_length=1, max_length=255)
    username: Optional[str] = Field(default=None, max_length=255)
    password: Optional[str] = Field(default=None, max_length=512, description="None = unverändert")
    verify_tls: bool = False
    enabled: bool = True
    via_agent_id: Optional[int] = None


async def _agent(db: AsyncSession, agent_id: Optional[int]) -> Optional[Agent]:
    """Agent für den Weg - nur einer, den dieser Benutzer sieht (Mandant)."""
    if not agent_id:
        return None
    a = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalars().first()
    if a is None or not a.agent_uid:
        raise HTTPException(status_code=422, detail="Unbekannter Agent für die Weiterleitung.")
    return a


async def _vmw_get(db: AsyncSession, host_id: int) -> VmwHost:
    h = await db.get(VmwHost, host_id)
    if h is None:
        raise HTTPException(status_code=404, detail="Unbekannte VMware-Anbindung.")
    return h


async def _vmw_public(db: AsyncSession, h: VmwHost) -> dict:
    secret = await db.get(StoredSecret, h.secret_id) if h.secret_id else None
    agent = await db.get(Agent, h.via_agent_id) if h.via_agent_id else None
    return {"id": h.id, "key": f"vmw:{h.id}", "name": h.name, "url": h.url, "verify_tls": bool(h.verify_tls),
            "enabled": bool(h.enabled), "kind": h.kind or None, "version": h.version or "",
            "via_agent_id": h.via_agent_id,
            "via_agent": {"id": agent.id, "hostname": agent.hostname, "site": agent.site or "Standard",
                          **relay.status(agent.id)} if agent is not None else None,
            "secret": vault.public_secret(secret), "last_ok_at": rmm.iso(h.last_ok_at), "last_error": h.last_error,
            "created_at": rmm.iso(h.created_at)}


def _url(raw: str) -> str:
    try:
        return hvvmw.base_url(raw)
    except hvvmw.VmwError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/vmware")
async def vmw_list(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> List[dict]:
    rows = (await db.execute(select(VmwHost).order_by(VmwHost.name))).scalars().all()
    return [await _vmw_public(db, h) for h in rows]


@router.post("/vmware/test")
async def vmw_test(data: VmwTestIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    url = _url(data.url)
    username, password = data.username.strip(), data.password
    if data.host_id and not password:
        h = await _vmw_get(db, data.host_id)
        try:
            cred = await vault.get(db, h.secret_id)
        except vault.VaultError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        username, password = username or cred.get("username") or "", cred.get("password") or ""
    via = await _agent(db, data.via_agent_id)
    try:
        info = await hvvmw.probe(url, verify=data.verify_tls, via_agent=via.id if via else None,
                                 username=username, password=password)
    except hvvmw.VmwError as exc:
        return {"ok": False, "message": str(exc)}
    from urllib.parse import urlsplit
    from .. import nas
    parts = urlsplit(url)
    cert = await nas.certificate(parts.hostname or "", parts.port or 443, via.id if via else None) \
        if parts.scheme == "https" else None
    return {"ok": True, **info, "certificate": cert,
            "message": f"{info['product']} antwortet" + (", Anmeldung in Ordnung." if info.get("login") else ".")}


async def _store_secret(db: AsyncSession, h: VmwHost, username: Optional[str], password: Optional[str]) -> None:
    if username is None and password is None and h.secret_id:
        return
    row = await vault.put(db, secret_id=h.secret_id, kind="vmware", name=f"VMware {h.name}",
                          username=(username or "").strip() if username is not None else None,
                          password=password, uri=h.url)
    h.secret_id = row.id


@router.post("/vmware")
async def vmw_create(data: VmwIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    url = _url(data.url)
    if not (data.username or "").strip() or not data.password:
        raise HTTPException(status_code=422, detail="Benutzer und Passwort angeben (ein Konto mit Leserechten genügt).")
    via = await _agent(db, data.via_agent_id)
    try:
        info = await hvvmw.probe(url, verify=data.verify_tls, via_agent=via.id if via else None,
                                 username=data.username.strip(), password=data.password)
    except hvvmw.VmwError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    h = VmwHost(name=data.name.strip(), url=url, verify_tls=data.verify_tls, enabled=data.enabled,
                via_agent_id=via.id if via else None, kind=info["kind"], version=info["product"][:128])
    db.add(h)
    await db.flush()
    try:
        await _store_secret(db, h, data.username, data.password)
    except vault.VaultError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    journal.fire(category="rmm", event="vmware.added", actor=user.username,
                 message=f"VMware „{h.name}“ ({info['product']}) angebunden.")
    _poll_soon(h.id)
    return await _vmw_public(db, h)


_tasks: set = set()


def _poll_soon(host_id: int) -> None:
    """Erste Abfrage gleich im Hintergrund (sonst beim nächsten Takt)."""
    async def run() -> None:
        try:
            await hv._poll_one(f"vmw:{host_id}", None)
        except Exception:                                           # der Takt versucht es wieder
            pass
    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@router.put("/vmware/{host_id}")
async def vmw_update(host_id: int, data: VmwIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    h = await _vmw_get(db, host_id)
    url = _url(data.url)
    via = await _agent(db, data.via_agent_id)
    h.name, h.url, h.verify_tls, h.enabled = data.name.strip(), url, data.verify_tls, data.enabled
    h.via_agent_id = via.id if via else None
    try:
        await _store_secret(db, h, data.username, data.password or None)
    except vault.VaultError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    journal.fire(category="rmm", event="vmware.updated", actor=user.username, message=f"VMware „{h.name}“ geändert.")
    if h.enabled:
        _poll_soon(h.id)
    return await _vmw_public(db, h)


@router.delete("/vmware/{host_id}")
async def vmw_delete(host_id: int, keep_secret: bool = Query(False), db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    h = await _vmw_get(db, host_id)
    name, sid = h.name, h.secret_id
    state = (await db.execute(select(HvState).where(HvState.source == f"vmw:{h.id}"))).scalar_one_or_none()
    if state is not None:
        await hv.close_all(db, state)
        await db.delete(state)
    await db.delete(h)
    await db.commit()
    if sid and not keep_secret:
        await vault.remove(db, sid)
    journal.fire(category="rmm", event="vmware.deleted", actor=user.username, message=f"VMware „{name}“ entfernt.")
    return {"status": "ok"}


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
    vid = hv.vmw_id(state)
    if vid is not None:
        vhost: Optional[VmwHost] = await db.get(VmwHost, vid)
        if vhost is None or not vhost.enabled:
            raise HTTPException(status_code=409, detail="VMware-Anbindung ist ausgeschaltet.")
        db.expunge(vhost)
        state = await hv.poll_vmw(db, vhost)
    else:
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
