# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.12.40.57
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API FRITZ!Box ueber einen Agent als Sonde
#               (Geraete -> FRITZ!Box): Zustand, Protokolle, Anrufliste, WLAN,
#               Portfreigaben, alle TR-064-Aktionen, Konfigurationssicherung und
#               die Weboberflaeche der Box im Browser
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

Danach (Detailseite): Ereignisprotokoll und Anrufliste, WLAN und
Portfreigaben, jede TR-064-Aktion der Box (``/tr064``), Konfiguration als
.export-Datei (``/export``, Backup-Auftrag "FRITZ!Box-Konfiguration") und die
komplette Weboberflaeche der Box (``/web``, siehe app/fritzweb.py).
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import fritzprobe, fritzweb, fritzweb_site, journal, logquery, relay, vault
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import AGENT_SLIM, Agent, BackupJob, BackupRun, FritzDevice, Log, User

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


class Tr064In(BaseModel):
    service: str = Field(min_length=1, max_length=200)
    action: str = Field(min_length=1, max_length=120)
    args: Dict[str, Any] = Field(default_factory=dict)
    confirm: bool = Field(default=False, description="Pflicht bei Aktionen, die etwas ändern")


class WlanIn(BaseModel):
    enabled: Optional[bool] = None
    ssid: Optional[str] = Field(default=None, min_length=1, max_length=32)
    passphrase: Optional[str] = Field(default=None, min_length=8, max_length=63)
    channel: Optional[int] = Field(default=None, ge=0, le=233)
    visible: Optional[bool] = None


class PortIn(BaseModel):
    external_port: int = Field(ge=1, le=65535)
    protocol: str = Field(pattern="^(TCP|UDP)$")
    internal_client: str = Field(pattern=r"^\d{1,3}(\.\d{1,3}){3}$")
    internal_port: int = Field(ge=1, le=65535)
    description: str = Field(default="", max_length=64)
    enabled: bool = True
    remote_host: str = Field(default="", max_length=64)


class PortDel(BaseModel):
    external_port: int = Field(ge=1, le=65535)
    protocol: str = Field(pattern="^(TCP|UDP)$")
    remote_host: str = Field(default="", max_length=64)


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
    agents = {a.id: a for a in (await db.execute(select(Agent).where(Agent.id.in_(ids)).options(*AGENT_SLIM))).scalars().all()} \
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
    rows = (await db.execute(select(Agent).where(Agent.agent_uid.is_not(None)).options(*AGENT_SLIM))).scalars().all()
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


# =============================================================================
# Weboberflaeche der Box im Browser (app/fritzweb.py)
# =============================================================================
def _on_own_port(request: Request) -> bool:
    """Kam die Anfrage ueber den eigenen Port der Box-Oberflaeche?

    Den Kopf setzt Caddy (app/fritzweb_site.py) und ueberschreibt ihn auf den
    normalen Ports - ein Browser kann ihn bei einem Seitenaufruf nicht setzen.
    """
    return (request.headers.get(fritzweb_site.HEADER, "") or "").strip().lower() == "fritzweb"


def _wrong_port() -> HTMLResponse:
    return HTMLResponse("<!DOCTYPE html><meta charset=utf-8><p>Die Oberfläche der FRITZ!Box läuft aus "
                        "Sicherheitsgründen unter einer eigenen Adresse (eigener Port). Bitte in RIMPERIO "
                        "erneut „Oberfläche der Box öffnen“ wählen.</p>", status_code=404,
                        headers={"Content-Security-Policy": "default-src 'none'"})


def _web_session(request: Request, key: str) -> "fritzweb.WebSession":
    if not _on_own_port(request):
        raise HTTPException(status_code=404, detail="Die Oberfläche der Box läuft unter eigener Adresse.")
    try:
        return fritzweb.get(key, request.cookies.get(fritzweb.COOKIE, ""))
    except fritzweb.WebError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


_JS_HEADERS = {"Cache-Control": "no-store", "Content-Security-Policy": "default-src 'none'"}


@router.get("/web/{key}/__rimperio/start", include_in_schema=False)
async def web_start(key: str, request: Request, code: str = Query("", max_length=100)) -> Response:
    if not _on_own_port(request):
        return _wrong_port()
    try:
        s = fritzweb.redeem(key, code)
    except fritzweb.WebError as exc:
        return HTMLResponse(f"<!DOCTYPE html><meta charset=utf-8><p>{exc}</p>", status_code=403,
                            headers={"Content-Security-Policy": "default-src 'none'"})
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    resp = HTMLResponse(fritzweb.start_page(s), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                                   "frame-ancestors 'self'"})
    resp.set_cookie(fritzweb.COOKIE, s.bind, path=s.prefix, httponly=True, samesite="strict",
                    secure=(proto == "https"), max_age=fritzweb.MAX_SECONDS)
    return resp


@router.get("/web/{key}/__rimperio/{name}", include_in_schema=False)
async def web_asset(key: str, name: str, request: Request) -> Response:
    s = _web_session(request, key)
    if name == "boot.js":
        return Response(fritzweb.BOOT_JS, media_type="application/javascript", headers=_JS_HEADERS)
    if name == "shim.js":
        return Response(fritzweb.SHIM_JS, media_type="application/javascript", headers=_JS_HEADERS)
    if name == "sw.js":
        # Der Service Worker reicht Anfragen weiter - dafuer braucht er connect-src.
        return Response(fritzweb.SW_JS, media_type="application/javascript",
                        headers={**_JS_HEADERS, "Content-Security-Policy": "default-src 'none'; connect-src 'self'",
                                 "Service-Worker-Allowed": s.prefix})
    raise HTTPException(status_code=404, detail="Unbekannt.")


@router.post("/web/{key}/__rimperio/close", include_in_schema=False)
async def web_close(key: str, request: Request) -> dict:
    _web_session(request, key)
    await fritzweb.close(key)
    return {"status": "ok"}


@router.api_route("/web/{key}/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
                  include_in_schema=False)
async def web_proxy(key: str, path: str, request: Request) -> Response:
    if not _on_own_port(request):
        return _wrong_port()
    s = _web_session(request, key)
    body = await request.body()
    try:
        status, headers, content = await fritzweb.forward(s, request.method, path, request.url.query,
                                                          dict(request.headers), body)
    except fritzweb.WebError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except fritzprobe.FritzError as exc:
        return HTMLResponse(f"<!DOCTYPE html><meta charset=utf-8><p>{str(exc).replace('<', '&lt;')}</p>",
                            status_code=502, headers={"Content-Security-Policy": "default-src 'none'"})
    resp = Response(content=b"" if request.method == "HEAD" else content, status_code=status)
    for k, v in headers:
        resp.headers.append(k, v)
    return resp


@router.post("/{fritz_id}/web")
async def web_open(fritz_id: int, request: Request, db: AsyncSession = Depends(get_db),
                   user: User = Depends(get_current_admin)) -> dict:
    """Weboberflaeche der Box oeffnen: anmelden, Sitzung anlegen, Startadresse.

    Die Startadresse liegt auf dem eigenen Port der Box-Oberflaeche
    (app/fritzweb_site.py), nie unter der Adresse von RIMPERIO.
    """
    d = await _get(db, fritz_id)
    from .caddy import DEFAULT_CADDYFILE, _get_saved_caddyfile
    base = fritzweb_site.origin(
        request.headers.get("host", ""), (await _get_saved_caddyfile(db)) or DEFAULT_CADDYFILE,
        request.headers.get("x-rimperio-outer-proto") or request.headers.get("x-forwarded-proto") or "")
    if not base:
        raise HTTPException(status_code=409, detail=("Die Oberfläche der Box ist abgeschaltet "
                                                     "(FRITZWEB_PORT=0 in der .env)."))
    try:
        u, pw = await fritzprobe._credentials(db, d)
        s = await fritzweb.open_session(fritz_id=d.id, fritz_name=d.name, firmware=d.firmware or "", host=d.host,
                                        web_port=d.web_port, tr064_port=d.tr064_port,
                                        via_agent_id=d.via_agent_id, username=u, password=pw,
                                        actor=user.username)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    journal.fire(category="rmm", event="fritzbox.web", actor=user.username,
                 message=f"Weboberfläche der FRITZ!Box „{d.name}“ geöffnet.")
    return {"url": f"{base}{s.prefix}__rimperio/start?code={s.code}", "expires_in_seconds": fritzweb.CODE_SECONDS,
            "idle_seconds": fritzweb.IDLE_SECONDS}


@router.get("/{fritz_id}/web")
async def web_sessions(fritz_id: int, db: AsyncSession = Depends(get_db),
                       _: User = Depends(get_current_admin)) -> List[dict]:
    d = await _get(db, fritz_id)
    return fritzweb.active(d.id)


@router.delete("/{fritz_id}/web")
async def web_close_all(fritz_id: int, db: AsyncSession = Depends(get_db),
                        user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    n = await fritzweb.close_for(d.id)
    if n:
        journal.fire(category="rmm", event="fritzbox.web", actor=user.username,
                     message=f"Weboberfläche der FRITZ!Box „{d.name}“: {n} Sitzung(en) beendet.")
    return {"closed": n}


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
    await fritzweb.close_for(d.id)
    fritzweb.clear_cache(d.id)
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


# =============================================================================
# Protokolle: Ereignisprotokoll (gespeichert) und Anrufliste (live)
# =============================================================================
@router.get("/{fritz_id}/logs")
async def logs(fritz_id: int, limit: int = Query(200, ge=1, le=1000), level: str = Query("", max_length=100),
               source: str = Query("", max_length=100), q: str = Query("", max_length=200),
               before_id: Optional[int] = Query(None), db: AsyncSession = Depends(get_db),
               _: User = Depends(get_current_user)) -> dict:
    """Ereignisprotokoll der Box, wie RIMPERIO es gespeichert hat (neueste zuerst)."""
    d = await _get(db, fritz_id)
    if not d.log_agent_id:
        return {"items": [], "device_id": None, "more": False}
    stmt = select(Log).where(Log.agent_id == d.log_agent_id)
    if level:
        stmt = stmt.where(await logquery.column_equals(db, "level", *(x.strip() for x in level.split(","))))
    if source:
        stmt = stmt.where(Log.source == source)
    if q.strip():
        stmt = stmt.where(logquery.contains(Log.message, q.strip()))
    if before_id:
        stmt = stmt.where(Log.id < before_id)
    rows = (await db.execute(stmt.order_by(desc(Log.timestamp), desc(Log.id)).limit(limit + 1))).scalars().all()
    items = [{"id": r.id, "timestamp": fritzprobe._iso(r.timestamp), "level": r.level, "source": r.source,
              "message": r.message, "event_id": (r.extra_data or {}).get("event_id"),
              "group": (r.extra_data or {}).get("group")} for r in rows[:limit]]
    return {"items": items, "device_id": d.log_agent_id, "more": len(rows) > limit}


@router.get("/{fritz_id}/calls")
async def calls(fritz_id: int, limit: int = Query(200, ge=1, le=999), db: AsyncSession = Depends(get_db),
                _: User = Depends(get_current_admin)) -> List[dict]:
    d = await _get(db, fritz_id)
    try:
        return await fritzprobe.calls(db, d, limit)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc


# =============================================================================
# Einstellungen: WLAN, Portfreigaben
# =============================================================================
@router.get("/{fritz_id}/wlan")
async def wlan(fritz_id: int, keys: bool = Query(False), db: AsyncSession = Depends(get_db),
               user: User = Depends(get_current_admin)) -> List[dict]:
    d = await _get(db, fritz_id)
    try:
        out = await fritzprobe.wlan(db, d, with_keys=keys)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    if keys:
        journal.fire(category="rmm", event="fritzbox.wlan_keys", actor=user.username,
                     message=f"FRITZ!Box „{d.name}“: WLAN-Schlüssel angezeigt.")
    return out


@router.put("/{fritz_id}/wlan/{n}")
async def set_wlan(fritz_id: int, n: int, data: WlanIn, db: AsyncSession = Depends(get_db),
                   user: User = Depends(get_current_admin)) -> dict:
    if not 1 <= n <= 4:
        raise HTTPException(status_code=422, detail="WLAN 1 bis 4.")
    d = await _get(db, fritz_id)
    changes = {k: v for k, v in data.model_dump().items() if k in data.model_fields_set and v is not None}
    if not changes:
        raise HTTPException(status_code=422, detail="Nichts zu ändern.")
    try:
        msg = await fritzprobe.set_wlan(db, d, n, user.username, **changes)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return {"status": "ok", "message": msg}


@router.get("/{fritz_id}/ports")
async def ports(fritz_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    try:
        return await fritzprobe.ports(db, d)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc


@router.post("/{fritz_id}/ports")
async def set_port(fritz_id: int, data: PortIn, db: AsyncSession = Depends(get_db),
                   user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    try:
        msg = await fritzprobe.set_port(db, d, data.model_dump(), user.username)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return {"status": "ok", "message": msg}


@router.post("/{fritz_id}/ports/delete")
async def delete_port(fritz_id: int, data: PortDel, db: AsyncSession = Depends(get_db),
                      user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    try:
        msg = await fritzprobe.delete_port(db, d, data.remote_host, data.external_port, data.protocol, user.username)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return {"status": "ok", "message": msg}


# =============================================================================
# Alles, was TR-064 kann
# =============================================================================
@router.get("/{fritz_id}/tr064")
async def tr064_catalog(fritz_id: int, fresh: bool = Query(False), db: AsyncSession = Depends(get_db),
                        _: User = Depends(get_current_admin)) -> List[dict]:
    d = await _get(db, fritz_id)
    try:
        return await fritzprobe.readable_catalog(db, d, fresh=fresh)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc


@router.post("/{fritz_id}/tr064")
async def tr064_call(fritz_id: int, data: Tr064In, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    d = await _get(db, fritz_id)
    if not fritzprobe.is_readonly(data.action) and not data.confirm:
        raise HTTPException(status_code=422, detail=f"{data.action} ändert etwas an der Box – bitte bestätigen.")
    try:
        res = await fritzprobe.call(db, d, data.service, data.action, data.args, user.username)
        rows = await fritzprobe.readable_result(db, d, data.service, data.action, res)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return {"status": "ok", "result": res, "rows": rows}


# =============================================================================
# Konfigurationssicherung
# =============================================================================
@router.post("/{fritz_id}/export")
async def export(fritz_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> Response:
    """Konfiguration jetzt sichern und als .export-Datei herunterladen."""
    d = await _get(db, fritz_id)
    try:
        data = await fritzprobe.export_config(db, d, actor=user.username)
    except (fritzprobe.FritzError, vault.VaultError) as exc:
        raise _bad(exc) from exc
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{fritzprobe.export_name(d)}"',
                             "Cache-Control": "no-store"})


@router.get("/{fritz_id}/export-password")
async def export_password(fritz_id: int, db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_admin)) -> dict:
    """Kennwort der .export-Dateien (zum Wiederherstellen an der Box)."""
    d = await _get(db, fritz_id)
    try:
        pw = await fritzprobe.export_password(db, d)
    except vault.VaultError as exc:
        raise _bad(exc) from exc
    journal.fire(category="backup", event="fritzbox.export_password", actor=user.username,
                 message=f"FRITZ!Box „{d.name}“: Kennwort der Sicherungen angezeigt.")
    return {"password": pw, "secret_id": d.export_secret_id}


@router.get("/{fritz_id}/backups")
async def backups(fritz_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    """Backup-Auftraege dieser Box und ihre letzten Laeufe."""
    from .. import backupjobs as bj
    d = await _get(db, fritz_id)
    jobs = [j for j in (await db.execute(select(BackupJob).where(BackupJob.kind == "fritz_config"))).scalars().all()
            if (j.source or {}).get("fritz_id") == d.id]
    runs = []
    if jobs:
        runs = (await db.execute(select(BackupRun).where(BackupRun.job_id.in_([j.id for j in jobs]))
                                 .order_by(desc(BackupRun.started_at)).limit(20))).scalars().all()
    out = []
    from .backupjobs import job_targets, last_runs
    for j in jobs:
        last, per = await last_runs(db, j)
        out.append({**bj.public_job(j, await job_targets(db, j), last, target_runs=per), "running": bj.running(j.id)})
    return {"jobs": out,
            "runs": [bj.public_run(r) for r in runs], "export_secret_id": d.export_secret_id}
