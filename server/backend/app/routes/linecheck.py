# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.27.18.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Provider-Check: Leistung der Internetleitung je
#               Modem (FRITZ!Box, Digitalisierungsbox), Verlauf, Einstellungen
# ==============================================================================
"""
`/api/linechecks/…` - lesen darf jeder angemeldete Benutzer, einstellen,
anlegen, sofort messen und entfernen nur Administratoren.

Jedes Modem bekommt seinen Check von selbst (app/linecheck.py); hier lassen
sich Vertragswerte, Schwelle, Dauer und der messende Agent einstellen - oder
ein Check ohne Modem anlegen (nur Agent und Vertragswerte).
"""

from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, linecheck, relay
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import AGENT_SLIM, Agent, FritzDevice, LineCheck, LineSample, SnmpDevice, User

router = APIRouter(prefix="/api/linechecks", tags=["Provider-Check"])


class CheckIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    enabled: Optional[bool] = None
    interval_min: Optional[int] = Field(default=None, ge=10, le=1440)
    window_hours: Optional[float] = Field(default=None, ge=0.5, le=72)
    threshold_pct: Optional[int] = Field(default=None, ge=5, le=100)
    booked_down_mbps: Optional[float] = Field(default=None, ge=0, le=100000)
    booked_up_mbps: Optional[float] = Field(default=None, ge=0, le=100000)
    test_seconds: Optional[int] = Field(default=None, ge=3, le=30)
    test_url: Optional[str] = Field(default=None, max_length=255, pattern=r"^(|https://[^\s]+)$")
    # 0 = Agent der Sonde/des SNMP-Pollers
    agent_id: Optional[int] = None


class NewCheckIn(CheckIn):
    name: str = Field(min_length=1, max_length=128)
    agent_id: int
    fritz_id: Optional[int] = None
    snmp_device_id: Optional[int] = None


async def _get(db: AsyncSession, check_id: int, removed: bool = False) -> LineCheck:
    c = await db.get(LineCheck, check_id)
    if c is None or bool(c.removed) != removed:
        raise HTTPException(status_code=404, detail="Unbekannter Provider-Check.")
    return c


async def _agent(db: AsyncSession, agent_id: Optional[int]) -> Optional[Agent]:
    if not agent_id:
        return None
    a = (await db.execute(select(Agent).where(Agent.id == agent_id))).scalars().first()
    if a is None or not a.agent_uid:
        raise HTTPException(status_code=422, detail="Unbekannter Agent.")
    return a


async def _public(db: AsyncSession, c: LineCheck) -> dict:
    out = linecheck.public(c, await linecheck.agent_for(db, c))
    if c.fritz_id:
        d = await db.get(FritzDevice, c.fritz_id)
        out["device"] = {"kind": "fritzbox", "id": c.fritz_id, "name": d.name if d else "",
                         "model": d.model if d else "", "link": f"/devices/fritzbox/{c.fritz_id}"}
    elif c.snmp_device_id:
        d = await db.get(SnmpDevice, c.snmp_device_id)
        out["device"] = {"kind": "snmp", "id": c.snmp_device_id, "name": d.name if d else "",
                         "model": ((d.system or {}).get("sys_descr") or "")[:80] if d else "",
                         "link": f"/rmm/snmp/{c.snmp_device_id}"}
    else:
        out["device"] = None
    return out


def _apply(c: LineCheck, body: CheckIn) -> None:
    for field in ("name", "enabled", "interval_min", "window_hours", "threshold_pct", "test_seconds"):
        v = getattr(body, field)
        if v is not None:
            setattr(c, field, v)
    fields = body.model_fields_set
    if "booked_down_mbps" in fields:
        c.booked_down_mbps = body.booked_down_mbps or None
    if "booked_up_mbps" in fields:
        c.booked_up_mbps = body.booked_up_mbps or None
    if "test_url" in fields:
        c.test_url = (body.test_url or "").rstrip("/")


@router.get("")
async def list_checks(fritz_id: Optional[int] = None, snmp_device_id: Optional[int] = None,
                      removed: bool = False, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> List[dict]:
    q = select(LineCheck).where(LineCheck.removed.is_(removed)).order_by(LineCheck.name)
    if fritz_id:
        q = q.where(LineCheck.fritz_id == fritz_id)
    if snmp_device_id:
        q = q.where(LineCheck.snmp_device_id == snmp_device_id)
    return [await _public(db, c) for c in (await db.execute(q)).scalars().all()]


@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    rows = (await db.execute(select(LineCheck).where(LineCheck.removed.is_(False)))).scalars().all()
    by: dict = {}
    for c in rows:
        by[c.status] = by.get(c.status, 0) + 1
    return {"total": len(rows), "by_status": by, "faults": by.get("fault", 0)}


@router.get("/agents")
async def agents(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> List[dict]:
    """Agents, die messen können - bereite zuerst."""
    rows = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)).options(*AGENT_SLIM))).scalars().all()
    out = [{"id": a.id, "hostname": a.hostname, "site": a.site or "Standard", "ip": a.ip_address,
            "version": a.agent_version, "platform": a.platform, "live": linecheck._live(a.id),
            "capable": relay.speedtest_capable(a.id)} for a in rows]
    out.sort(key=lambda x: (not (x["live"] and x["capable"]), (x["site"] or "").lower(),
                            (x["hostname"] or "").lower()))
    return out


@router.get("/{check_id}")
async def detail(check_id: int, hours: int = Query(default=168, ge=1, le=24 * 90),
                 db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    c = await _get(db, check_id)
    out = await _public(db, c)
    since = datetime.utcnow() - timedelta(hours=hours)
    rows = (await db.execute(select(LineSample).where(
        LineSample.check_id == c.id, LineSample.ts >= since).order_by(LineSample.ts))).scalars().all()
    out["samples"] = [linecheck.public_sample(s) for s in rows]
    out["rules"] = {"bad_share": linecheck.BAD_SHARE, "min_samples": linecheck.MIN_SAMPLES,
                    "recover_ok": linecheck.RECOVER_OK, "default_url": linecheck.DEFAULT_TEST_URL
                    or "https://speed.cloudflare.com"}
    return out


@router.post("")
async def create(body: NewCheckIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    """Check von Hand: Agent plus Vertragswerte (oder an ein Modem gebunden)."""
    agent = await _agent(db, body.agent_id)
    source, tenant = "none", agent.tenant_id if agent else None
    if body.fritz_id:
        d = await db.get(FritzDevice, body.fritz_id)
        if d is None:
            raise HTTPException(status_code=422, detail="Unbekannte FRITZ!Box.")
        source, tenant = "fritzbox", d.tenant_id
    elif body.snmp_device_id:
        d = await db.get(SnmpDevice, body.snmp_device_id)
        if d is None:
            raise HTTPException(status_code=422, detail="Unbekanntes SNMP-Gerät.")
        source, tenant = "snmp", d.tenant_id
    c = LineCheck(name=body.name, source=source, fritz_id=body.fritz_id, snmp_device_id=body.snmp_device_id,
                  agent_id=agent.id if agent else None, auto=False, enabled=True, tenant_id=tenant)
    _apply(c, body)
    if source == "none" and not (c.booked_down_mbps or c.booked_up_mbps):
        raise HTTPException(status_code=422, detail="Ohne Modem braucht der Check die Vertragswerte "
                                                    "(Download und/oder Upload).")
    db.add(c)
    await db.commit()
    await db.refresh(c)
    journal.fire(category="agent", event="linecheck.create", level="info", actor=user.username, target=c.name,
                 message=f"Provider-Check „{c.name}“ angelegt")
    return await _public(db, c)


@router.put("/{check_id}")
async def update(check_id: int, body: CheckIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    c = await _get(db, check_id)
    _apply(c, body)
    if "agent_id" in body.model_fields_set:
        agent = await _agent(db, body.agent_id)
        c.agent_id = agent.id if agent else None
    await db.commit()
    journal.fire(category="agent", event="linecheck.update", level="info", actor=user.username, target=c.name,
                 message=f"Provider-Check „{c.name}“ geändert")
    return await _public(db, c)


@router.post("/{check_id}/run")
async def run_now(check_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Jetzt messen (dauert etwa eine halbe Minute)."""
    c = await _get(db, check_id)
    if linecheck._busy.get(c.id):
        raise HTTPException(status_code=409, detail="Die Messung läuft gerade.")
    agent = await linecheck.agent_for(db, c)
    if agent is not None and linecheck._agents_busy.get(agent.id):
        raise HTTPException(status_code=409, detail="Dieser Agent misst gerade eine Leitung.")
    linecheck._busy[c.id] = True
    if agent is not None:
        linecheck._agents_busy[agent.id] = True
    try:
        res = await linecheck.run(db, c, manual=True)
    finally:
        linecheck._busy.pop(c.id, None)
        if agent is not None:
            linecheck._agents_busy.pop(agent.id, None)
    return {**res, "check": await _public(db, c)}


@router.post("/{check_id}/restore")
async def restore(check_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Entfernten Check eines Modems mit seinen Einstellungen wieder anlegen."""
    c = await _get(db, check_id, removed=True)
    c.removed, c.enabled = False, True
    await db.commit()
    journal.fire(category="agent", event="linecheck.restore", level="info", actor=user.username, target=c.name,
                 message=f"Provider-Check „{c.name}“ wieder angelegt")
    return await _public(db, c)


@router.delete("/{check_id}")
async def remove(check_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    c = await _get(db, check_id)
    name = c.name
    await linecheck.remove(db, c)
    await db.commit()
    journal.fire(category="agent", event="linecheck.delete", level="info", actor=user.username, target=name,
                 message=f"Provider-Check „{name}“ entfernt")
    return {"status": "ok"}
