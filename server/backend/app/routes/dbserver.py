# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Datenbankserver (app/dbserver.py)
# ==============================================================================
"""`/api/rmm/db-servers/…` - PostgreSQL-Datenbanken auf Rechnern mit rimperio-db.
Nur fuer Administratoren. Aendernde Aufrufe liefern einen Auftrag; sein Stand
steht unter `/jobs/{id}`."""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import dbserver, journal, rmm
from ..auth import get_current_admin
from ..database import get_db
from ..models import Agent, User

router = APIRouter(prefix="/api/rmm/db-servers", tags=["Datenbankserver"])


class ServerIn(BaseModel):
    agent_uid: str = Field(min_length=1, max_length=64)


class CreateIn(BaseModel):
    name: str = Field(max_length=30)
    allow: str = Field(default="", max_length=2000, description="Netze, mit Komma getrennt; leer = private Netze")
    port: Optional[int] = Field(default=None, ge=1024, le=65535)
    description: str = Field(default="", max_length=200)


class AllowIn(BaseModel):
    allow: str = Field(max_length=2000)


class PowerIn(BaseModel):
    action: str = Field(pattern="^(start|stop|restart)$")


class ConfirmIn(BaseModel):
    confirm: str = Field(description="Muss den Namen der Datenbank wiederholen")


class RestoreIn(ConfirmIn):
    file: str = Field(max_length=200)


async def _agent(db: AsyncSession, uid: str) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    return agent


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(exc))


async def _start(db: AsyncSession, uid: str, user: User, action: str, name: str, *args: str) -> dict:
    agent = await _agent(db, uid)
    hostname = agent.hostname
    try:
        res = await dbserver.start(db, agent, user.username, action, name, *args)
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    journal.fire(category="rmm", event=f"dbserver.{action}", actor=user.username, target=hostname,
                 level="warning" if action in ("restore", "delete") else "info",
                 message=f"Datenbank {name} auf {hostname}: {dbserver.ACTIONS[action][0]} angestoßen")
    return res


def _confirmed(name: str, confirm: str) -> None:
    if confirm != name:
        raise HTTPException(status_code=400, detail="Zur Bestätigung bitte den Namen der Datenbank eingeben.")


@router.get("")
async def servers(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Eingetragene Datenbankserver und die Linux-Rechner, die es werden können."""
    known = set(await dbserver.known(db))
    offline_after = int((await rmm.get_thresholds(db))["offline_after"])
    rows = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None), Agent.platform == "linux")
                             .order_by(Agent.hostname))).scalars().all()
    out: dict = {"servers": [], "candidates": []}
    for a in rows:
        out["servers" if a.agent_uid in known else "candidates"].append(
            {"agent_uid": a.agent_uid, "hostname": a.hostname, "ip": a.ip_address,
             "online": rmm.is_online(a, offline_after)})
    return out


@router.post("")
async def add_server(data: ServerIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    """Rechner eintragen - nur, wenn rimperio-db dort antwortet."""
    agent = await _agent(db, data.agent_uid)
    hostname = agent.hostname
    try:
        res = await dbserver.ask(db, agent, user.username, "Prüfen", "list")
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    await dbserver.remember(db, data.agent_uid)
    journal.fire(category="rmm", event="dbserver.added", actor=user.username, target=hostname,
                 message=f"Datenbankserver {hostname} eingetragen")
    return res


@router.delete("/{uid}")
async def forget_server(uid: str, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    """Nur austragen - auf dem Rechner ändert sich nichts."""
    agent = await _agent(db, uid)
    hostname = agent.hostname
    await dbserver.remember(db, uid, on=False)
    journal.fire(category="rmm", event="dbserver.removed", actor=user.username, target=hostname,
                 message=f"Datenbankserver {hostname} ausgetragen")
    return {"status": "ok"}


@router.get("/{uid}/active")
async def active(uid: str, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Läuft gerade ein Auftrag? (nach dem Neuladen der Seite)"""
    return {"job": await dbserver.active_job(db, await _agent(db, uid))}


@router.get("/{uid}/jobs/{job_id}")
async def job(uid: str, job_id: int, db: AsyncSession = Depends(get_db),
              _: User = Depends(get_current_admin)) -> dict:
    res = await dbserver.job(db, await _agent(db, uid), job_id)
    if res is None:
        raise HTTPException(status_code=404, detail="Unbekannter Auftrag.")
    return res


@router.get("/{uid}/databases")
async def databases(uid: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    try:
        return await dbserver.ask(db, await _agent(db, uid), user.username, "Liste", "list")
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc


@router.post("/{uid}/databases")
async def create(uid: str, data: CreateIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    args: List[str] = []
    try:
        if data.allow.strip():
            args += ["--allow", dbserver.check_nets(data.allow)]
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    if data.port:
        args += ["--port", str(data.port)]
    if data.description.strip():
        args += ["--description", " ".join(data.description.split())]
    return await _start(db, uid, user, "create", data.name, *args)


@router.get("/{uid}/databases/{name}/credentials")
async def credentials(uid: str, name: str, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)) -> dict:
    agent = await _agent(db, uid)
    hostname = agent.hostname
    try:
        res = await dbserver.credentials(db, agent, user.username, name)
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    journal.fire(category="rmm", event="dbserver.credentials", actor=user.username, target=hostname,
                 message=f"Zugang zur Datenbank {name} auf {hostname} angesehen")
    return res


@router.post("/{uid}/databases/{name}/rotate")
async def rotate(uid: str, name: str, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    return await _start(db, uid, user, "rotate", name)


@router.put("/{uid}/databases/{name}/allow")
async def allow(uid: str, name: str, data: AllowIn, db: AsyncSession = Depends(get_db),
                user: User = Depends(get_current_admin)) -> dict:
    try:
        nets = dbserver.check_nets(data.allow)
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    return await _start(db, uid, user, "allow", name, nets)


@router.post("/{uid}/databases/{name}/power")
async def power(uid: str, name: str, data: PowerIn, db: AsyncSession = Depends(get_db),
                user: User = Depends(get_current_admin)) -> dict:
    return await _start(db, uid, user, data.action, name)


@router.get("/{uid}/databases/{name}/backups")
async def backups(uid: str, name: str, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)) -> List[dict]:
    try:
        return await dbserver.ask(db, await _agent(db, uid), user.username, f"Sicherungen {name}", "backups",
                                  dbserver.check_name(name))
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc


@router.post("/{uid}/databases/{name}/backups")
async def backup(uid: str, name: str, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    return await _start(db, uid, user, "backup", name)


@router.post("/{uid}/databases/{name}/restore")
async def restore(uid: str, name: str, data: RestoreIn, db: AsyncSession = Depends(get_db),
                  user: User = Depends(get_current_admin)) -> dict:
    _confirmed(name, data.confirm)
    try:
        file = dbserver.check_file(data.file)
    except dbserver.DbServerError as exc:
        raise _bad(exc) from exc
    return await _start(db, uid, user, "restore", name, file, "--confirm", name)


@router.post("/{uid}/databases/{name}/delete")
async def delete(uid: str, name: str, data: ConfirmIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    _confirmed(name, data.confirm)
    return await _start(db, uid, user, "delete", name, "--confirm", name)
