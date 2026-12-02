# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.01.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API FRITZ!Box ueber einen Agent als Sonde
#               (Geraete -> FRITZ!Box)
# ==============================================================================
"""
`/api/fritzbox/…` - lesen darf jeder angemeldete Benutzer, einrichten, aendern,
Neustart, Update und Wake-on-LAN nur Administratoren. Das Kennwort der Box wird
nie ausgeliefert.

Einrichten:

1. ``GET /api/fritzbox/probes`` - Agents (Windows/Linux), die als Sonde in
   Frage kommen; verbundene zuerst.
2. ``POST /api/fritzbox/search`` mit ``via_agent_id`` - der Agent fragt in
   seinem Netz nach (fritz.box, Gateway, 192.168.178.1). Oder ``host`` angeben.
3. ``POST /api/fritzbox/connect`` - anmelden, Zustand lesen, speichern.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import fritzprobe, journal, relay, vault
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Agent, FritzDevice, User

router = APIRouter(prefix="/api/fritzbox", tags=["FRITZ!Box"])


class SearchIn(BaseModel):
    via_agent_id: Optional[int] = Field(default=None, description="Sonde: von diesem Agent aus suchen")
    host: str = Field(default="", max_length=255, description="Leer = fritz.box, Gateway, 192.168.178.1")


class ConnectIn(BaseModel):
    host: str = Field(default=fritzprobe.DEFAULT_HOST, min_length=1, max_length=255)
    name: str = Field(default="", max_length=128)
    username: str = Field(default="", max_length=128, description="Leer bei Boxen ohne Benutzernamen")
    password: str = Field(default="", max_length=512)
    site: str = Field(default="Standard", max_length=128)
    via_agent_id: Optional[int] = Field(default=None, description="Sonde im Netz der Box")
    web_port: Optional[int] = Field(default=None, ge=1, le=65535)
    tr064_port: Optional[int] = Field(default=None, ge=1, le=65535)
    collect_logs: bool = True
    fritz_id: Optional[int] = None


class FritzIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    site: str = Field(default="Standard", max_length=128)
    enabled: bool = True
    collect_logs: bool = True
    poll_interval_sec: int = Field(default=300, ge=60, le=86400)
    # Nur wenn angegeben: Sonde wechseln (null = direkt vom Server)
    via_agent_id: Optional[int] = None


class ActionIn(BaseModel):
    action: str = Field(pattern="^(reboot|update|wake)$")
    confirm: str = Field(default="", description="reboot: 'NEUSTART', update: 'UPDATE'")
    mac: str = Field(default="", max_length=17, description="wake: MAC-Adresse des Geräts")


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


async def _get(db: AsyncSession, fritz_id: int) -> FritzDevice:
    d = await db.get(FritzDevice, fritz_id)
    if d is None:
        raise HTTPException(status_code=404, detail="Unbekannte FRITZ!Box.")
    return d


def _probe_brief(a: Optional[Agent]) -> Optional[dict]:
    if a is None:
        return None
    return {"id": a.id, "agent_uid": a.agent_uid, "hostname": a.hostname, "site": a.site or "Standard",
            "platform": a.platform, "os": a.os, "version": a.agent_version, "ip": a.ip_address,
            **relay.status(a.id)}


async def _check_agent(db: AsyncSession, agent_id: Optional[int]) -> Optional[Agent]:
    """Sonde - nur ein Agent, den dieser Benutzer sieht (Mandant)."""
    if not agent_id:
        return None
    a = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalars().first()
    if a is None or not a.agent_uid:
        raise HTTPException(status_code=422, detail="Unbekannter Agent für die Sonde.")
    return a


async def _with_agents(db: AsyncSession, items: List[dict]) -> List[dict]:
    ids = {i["via_agent_id"] for i in items if i.get("via_agent_id")}
    agents = {a.id: a for a in (await db.execute(select(Agent).where(Agent.id.in_(ids)))).scalars().all()} \
        if ids else {}
    for i in items:
        i["via_agent"] = _probe_brief(agents.get(i.get("via_agent_id")))
    return items


@router.get("")
async def list_boxes(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    rows = (await db.execute(select(FritzDevice).order_by(FritzDevice.name))).scalars().all()
    return await _with_agents(db, [fritzprobe.public(d) for d in rows])


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    rows = (await db.execute(select(FritzDevice))).scalars().all()
    by: dict = {}
    for d in rows:
        by[d.status] = by.get(d.status, 0) + 1
    return {"total": len(rows), "by_status": by,
            "updates": sum(1 for d in rows if ((d.state or {}).get("update") or {}).get("available"))}


@router.get("/probes")
async def probes(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> List[dict]:
    """Agents, die als Sonde dienen können (Windows/Linux mit RIMPERIO-Agent).
    Verbundene, weiterleitungsfähige zuerst."""
    rows = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)))).scalars().all()
    out = [_probe_brief(a) for a in rows]
    out.sort(key=lambda x: (not x["ready"], (x["site"] or "").lower(), (x["hostname"] or "").lower()))
    return out


@router.post("/search")
async def search(data: SearchIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    via = await _check_agent(db, data.via_agent_id)
    if via is not None and not relay.ready(via.id):
        return {"found": [], "message": f"Der Agent {via.hostname} ist gerade nicht verbunden oder kann noch "
                                        "nicht weiterleiten (ab Version 0.5.0).",
                "via_agent": _probe_brief(via)}
    try:
        if data.host.strip():
            hit = await fritzprobe.probe(data.host.strip(), via.id if via else None)
            found = [hit] if hit else []
            tried = [data.host.strip()]
        else:
            found = await fritzprobe.search(via, via.id if via else None)
            tried = fritzprobe.candidate_hosts(via)
    except fritzprobe.FritzError as exc:
        return {"found": [], "message": str(exc), "via_agent": _probe_brief(via)}
    msg = "" if found else (f"Keine FRITZ!Box gefunden (gefragt: {', '.join(tried)}"
                            + (f", vom Agent {via.hostname} aus" if via else ", vom Server aus") + ").")
    return {"found": found, "tried": tried, "message": msg, "via_agent": _probe_brief(via)}


@router.post("/connect")
async def connect(data: ConnectIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    username, password = data.username, data.password
    if data.fritz_id and not password:
        existing = await _get(db, data.fritz_id)
        try:
            cred = await vault.get(db, existing.secret_id)
        except vault.VaultError as exc:
            raise _bad(exc) from exc
        username, password = username or cred.get("username", ""), cred.get("password", "")
    if not password:
        raise HTTPException(status_code=422, detail="Kennwort der FRITZ!Box angeben.")
    via = await _check_agent(db, data.via_agent_id)
    try:
        out = await fritzprobe.connect(db, actor=user.username, host=data.host, username=username,
                                       password=password, name=data.name, site=data.site,
                                       via_agent_id=via.id if via else None, web_port=data.web_port,
                                       tr064_port=data.tr064_port, collect=data.collect_logs,
                                       fritz_id=data.fritz_id)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return (await _with_agents(db, [out]))[0]


@router.get("/{fritz_id}")
async def detail(fritz_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    d = await _get(db, fritz_id)
    secret = None
    if d.secret_id:
        from ..models import StoredSecret
        secret = vault.public_secret(await db.get(StoredSecret, d.secret_id))
    out = {**fritzprobe.public(d, detail=True), "secret": secret}
    return (await _with_agents(db, [out]))[0]


@router.put("/{fritz_id}")
async def update(fritz_id: int, data: FritzIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    d.name, d.site, d.enabled = data.name.strip(), data.site or "Standard", data.enabled
    d.collect_logs, d.poll_interval_sec = data.collect_logs, data.poll_interval_sec
    if "via_agent_id" in data.model_fields_set and data.via_agent_id != d.via_agent_id:
        via = await _check_agent(db, data.via_agent_id)
        d.via_agent_id = via.id if via else None
        journal.fire(category="rmm", event="fritzbox.route", actor=user.username,
                     message=f"FRITZ!Box „{d.name}“: Sonde jetzt "
                             f"{'der Agent ' + via.hostname if via else 'keine (direkt vom Server)'}.")
    await db.commit()
    journal.fire(category="rmm", event="fritzbox.updated", actor=user.username,
                 message=f"FRITZ!Box „{d.name}“ geändert.")
    return (await _with_agents(db, [fritzprobe.public(d, detail=True)]))[0]


@router.delete("/{fritz_id}")
async def delete(fritz_id: int, keep_secret: bool = Query(False), db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    sid, name = d.secret_id, d.name
    await db.delete(d)
    await db.commit()
    if sid and not keep_secret:
        await vault.remove(db, sid)
    journal.fire(category="rmm", event="fritzbox.deleted", actor=user.username,
                 message=f"FRITZ!Box „{name}“ entfernt (ihre Logs bleiben unter der Geräteliste).")
    return {"status": "ok"}


@router.post("/{fritz_id}/refresh")
async def refresh(fritz_id: int, logs: Optional[bool] = Query(None), db: AsyncSession = Depends(get_db),
                  _: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    out = await fritzprobe.refresh(db, d, with_logs=logs)
    return (await _with_agents(db, [out]))[0]


@router.post("/{fritz_id}/action")
async def run_action(fritz_id: int, data: ActionIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    if data.action == "reboot" and data.confirm != "NEUSTART":
        raise HTTPException(status_code=422, detail="Neustart trennt das Netz kurz – bitte mit 'NEUSTART' bestätigen.")
    if data.action == "update" and data.confirm != "UPDATE":
        raise HTTPException(status_code=422, detail="Das Update startet die Box neu – bitte mit 'UPDATE' bestätigen.")
    try:
        return await fritzprobe.action(db, d, data.action, user.username, mac=data.mac)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
