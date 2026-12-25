# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Endpunkte fuer die KI-Auswertung
# ==============================================================================
"""
Einrichten darf nur ein Administrator - dort steht der API-Schluessel drin.

*Benutzen* darf, wer freigeschaltet ist: der Schalter `enabled_for_users` gibt
die Auswertung fuer alle angemeldeten Benutzer frei. Steht er aus, koennen nur
Administratoren Logs an die KI geben. Voreinstellung ist "aus" - denn jede
Auswertung schickt Logdaten an einen Dritten.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import ai, claude_code, logquery
from ..auth import get_current_admin, get_current_user
from ..database import get_db
from ..models import Log

logger = logging.getLogger("rimperio.routes.ai")

router = APIRouter(prefix="/api/ai", tags=["KI-Auswertung"])


class ConfigRequest(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    webhook_url: Optional[str] = None
    webhook_header: Optional[str] = None
    system_prompt: Optional[str] = None
    max_logs: Optional[int] = Field(default=None, ge=1, le=ai.MAX_LOGS)
    include_raw: Optional[bool] = None
    enabled_for_users: Optional[bool] = None
    api_key: Optional[str] = Field(default=None,
                                   description="Leer lassen = bestehenden Schlüssel behalten")
    clear_api_key: bool = False
    verify_tls: Optional[bool] = None
    prompts: Optional[Dict[str, str]] = None
    prompt_templates: Optional[Dict[str, str]] = None
    name: Optional[str] = Field(default=None, max_length=60, description="Anzeigename der Haupt-KI")


class ConnectionRequest(BaseModel):
    """Eine weitere KI (neben der Haupt-KI) - z. B. Ollama als Ausweich fuer das Claude-Abo."""
    name: Optional[str] = Field(default=None, max_length=60)
    provider: Optional[str] = None
    model: Optional[str] = None
    webhook_url: Optional[str] = None
    webhook_header: Optional[str] = None
    api_key: Optional[str] = Field(default=None, description="Leer lassen = bestehenden Schlüssel behalten")
    clear_api_key: bool = False
    verify_tls: Optional[bool] = None


class RouteEntry(BaseModel):
    primary: str = Field(default="", description="KI, die zuerst fragt (leer = Haupt-KI)")
    fallback: Optional[List[str]] = Field(default=None,
                                          description="Ausweichen in dieser Reihenfolge; null = allgemeine Reihenfolge")


class RoutingRequest(BaseModel):
    """Welche KI je Bereich fragt, und auf welche ausgewichen wird."""
    routing: Optional[Dict[str, RouteEntry]] = None
    fallback: Optional[List[str]] = Field(default=None, description="Allgemeine Ausweich-Reihenfolge")


class ClaudeLoginFinish(BaseModel):
    login_id: str = Field(min_length=8, max_length=64)
    code: str = Field(min_length=4, max_length=4000,
                      description="Der Code, den claude.ai nach der Anmeldung zeigt")
    model: Optional[str] = Field(default=None, max_length=100,
                                 description="Modell gleich mitspeichern (leer = bisheriges bzw. sonnet)")
    as_extra: bool = Field(default=False, description=(
        "Ist noch kein Claude-Abo eingerichtet: als weitere KI anlegen (und ans Ende der allgemeinen "
        "Ausweich-Reihenfolge setzen) statt die Haupt-KI zu ersetzen"))


class ModelsRequest(BaseModel):
    """Modelle laden, bevor gespeichert ist: die Angaben aus dem Formular."""
    provider: str
    webhook_url: str = ""
    api_key: str = Field(default="", description="Leer = gespeicherten Schlüssel nehmen")
    verify_tls: bool = True
    connection: str = Field(default="main", description="Wessen gespeicherten Schlüssel nehmen")


class AskRequest(BaseModel):
    """Welche Logs, und was soll die KI dazu sagen?"""
    question: str = Field(default="", max_length=2000)
    log_ids: Optional[List[int]] = Field(default=None,
                                         description="Bestimmte Zeilen; sonst greifen die Filter")
    hostname: Optional[str] = None
    level: Optional[str] = None
    min_severity: Optional[str] = None
    search: Optional[str] = None
    hours: int = Field(default=24, ge=1, le=720)
    limit: int = Field(default=ai.DEFAULT_LOGS, ge=1, le=ai.MAX_LOGS)
    connection: Optional[str] = Field(default=None, max_length=32,
                                      description="Ausdrücklich diese KI (id); leer = Zuordnung mit Ausweichen")


async def _collect_logs(db: AsyncSession, data: AskRequest, limit: int) -> List[Log]:
    """Sucht die Logzeilen zusammen, die ausgewertet werden sollen."""
    if data.log_ids:
        rows = (await db.execute(
            select(Log).where(Log.id.in_(data.log_ids[:limit])).order_by(desc(Log.timestamp))
        )).scalars().all()
        return list(rows)

    query = select(Log).where(Log.timestamp >= datetime.utcnow() - timedelta(hours=data.hours))
    if data.hostname:
        query = query.where(await logquery.column_equals(db, "hostname", data.hostname.strip()))
    if data.level:
        query = query.where(await logquery.column_equals(db, "level", *logquery.same_level(data.level)))
    if data.min_severity:
        rank = logquery.SEVERITY.get(data.min_severity.strip().lower())
        if rank is None:
            raise HTTPException(status_code=400,
                                detail=f"Unbekannter Schweregrad '{data.min_severity}'.")
        query = query.where(await logquery.column_equals(db, "level", *logquery.levels_up_to(rank)))
    if data.search:
        query = query.where(logquery.contains(Log.message, data.search.strip()))

    rows = (await db.execute(query.order_by(desc(Log.timestamp)).limit(limit))).scalars().all()
    return list(rows)


async def _require_usage_permission(db: AsyncSession, user, area: str = "log_analysis") -> dict:
    """Darf dieser Benutzer die KI überhaupt fragen?"""
    config = await ai.load_config(db)
    if not ai.available(config, area):
        raise HTTPException(
            status_code=409,
            detail=("Die KI-Auswertung ist nicht eingerichtet. "
                    "Ein Administrator richtet sie unter Automatisierung → KI-Auswertung ein."))
    if user.role != "admin" and not config.get("enabled_for_users"):
        raise HTTPException(
            status_code=403,
            detail="Die KI-Auswertung ist nur für Administratoren freigegeben.")
    return config


# =============================================================================
# Einrichtung (nur Admins)
# =============================================================================
@router.get("/config")
async def get_config(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Aktuelle Einstellung — ohne API-Schlüssel."""
    config = await ai.load_config(db)
    return {
        "config": ai.public_config(config),
        "providers": ai.catalog(),
        "limits": {"max_logs": ai.MAX_LOGS, "default_logs": ai.DEFAULT_LOGS},
        "default_system_prompt": ai.DEFAULT_SYSTEM_PROMPT,
        "areas": [{"id": k, **v} for k, v in ai.AREAS.items()],
        "templates": ai.PROMPT_TEMPLATES,
        "max_connections": ai.MAX_CONNECTIONS,
    }


@router.put("/config")
async def put_config(data: ConfigRequest, db: AsyncSession = Depends(get_db),
                     admin=Depends(get_current_admin)):
    """Speichert die Einstellung."""
    try:
        config = await ai.save_config(db, data.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.warning("KI-Anbindung geändert von %s", admin.username)
    return {"config": config, "providers": ai.catalog()}


@router.post("/test")
async def test(connection: str = ai.MAIN_ID, db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Probelauf mit einer erfundenen Logzeile an eine KI (`connection`, Vorgabe Haupt-KI) —
    es gehen keine echten Daten raus."""
    return await ai.test_connection(await ai.load_config(db), connection)


# =============================================================================
# Mehrere KIs: weitere Verbindungen und Zuordnung je Bereich (nur Admins)
# =============================================================================
@router.post("/connections")
async def connection_add(data: ConnectionRequest, db: AsyncSession = Depends(get_db),
                         admin=Depends(get_current_admin)):
    """Legt eine weitere KI an (z. B. Ollama als Ausweich, wenn das Claude-Limit erreicht ist)."""
    try:
        conn = await ai.save_connection(db, None, data.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.warning("Weitere KI angelegt von %s: %s", admin.username, conn["name"])
    return {"connection": conn, "config": ai.public_config(await ai.load_config(db))}


@router.put("/connections/{conn_id}")
async def connection_put(conn_id: str, data: ConnectionRequest, db: AsyncSession = Depends(get_db),
                         admin=Depends(get_current_admin)):
    """Ändert eine weitere KI. Leerer Schlüssel = behalten."""
    try:
        conn = await ai.save_connection(db, conn_id, data.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.warning("Weitere KI geändert von %s: %s", admin.username, conn["name"])
    return {"connection": conn, "config": ai.public_config(await ai.load_config(db))}


@router.delete("/connections/{conn_id}")
async def connection_delete(conn_id: str, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Entfernt eine weitere KI samt ihren Verweisen in der Zuordnung."""
    try:
        await ai.delete_connection(db, conn_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    logger.warning("Weitere KI entfernt von %s: %s", admin.username, conn_id)
    return {"config": ai.public_config(await ai.load_config(db))}


@router.put("/routing")
async def routing_put(data: RoutingRequest, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Welche KI fragt je Bereich, und worauf wird ausgewichen (z. B. Claude-Limit → Ollama)?"""
    routing = {k: v.model_dump() for k, v in data.routing.items()} if data.routing is not None else None
    try:
        config = await ai.save_routing(db, routing, data.fallback)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    logger.warning("KI-Zuordnung geändert von %s", admin.username)
    return {"config": config}


# =============================================================================
# Claude-Abo: Anmelde-Assistent und Stand (Token, Nutzungslimit)
# =============================================================================
@router.get("/claude")
async def claude_info(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Token-Ablauf und Nutzungslimit des Claude-Abos (auch fuer Nicht-Admins: Limit-Anzeige)."""
    config = await ai.load_config(db)
    await ai.sync_claude_state(db)
    claude = ai.claude_connection(config)
    return {"active": bool(claude), **ai.claude_status(claude or config)}


@router.post("/claude-login/start")
async def claude_login_start(_=Depends(get_current_admin)):
    """Startet `claude setup-token` und liefert den Anmeldelink fuer claude.ai."""
    try:
        return await claude_code.login_start()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/claude-login/finish")
async def claude_login_finish(data: ClaudeLoginFinish, db: AsyncSession = Depends(get_db),
                              admin=Depends(get_current_admin)):
    """Gibt den Code an Claude Code weiter, speichert das Token und testet."""
    try:
        token = await claude_code.login_finish(data.login_id, data.code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    current = await ai.load_config(db)
    known = {m["id"] for m in claude_code.MODELS}
    claude = ai.claude_connection(current)
    model = (data.model or "").strip() or (
        claude.get("model") if claude and claude.get("model") in known
        else ai.PROVIDERS["claude_code"]["default_model"])
    try:
        if claude and claude["connection"] != ai.MAIN_ID:
            # Das Abo ist als weitere KI eingerichtet: dort erneuern, die Haupt-KI bleibt.
            await ai.save_connection(db, claude["connection"], {"api_key": token, "model": model})
            config = ai.public_config(await ai.load_config(db))
        elif not claude and data.as_extra and current.get("provider") != "off":
            conn = await ai.save_connection(db, None, {"provider": "claude_code", "api_key": token, "model": model})
            claude = {"connection": conn["id"]}
            await ai.save_routing(db, None, [*current.get("fallback", []), conn["id"]])
            config = ai.public_config(await ai.load_config(db))
        else:
            config = await ai.save_config(db, {"provider": "claude_code", "api_key": token, "model": model})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    claude_code.restore_state({"auth_error": ""})
    logger.warning("Claude-Abo per Assistent angemeldet von %s", admin.username)
    test = await ai.test_connection(await ai.load_config(db),
                                    claude["connection"] if claude else ai.MAIN_ID)
    return {"config": ai.public_config(await ai.load_config(db)) if test.get("ok") else config,
            "providers": ai.catalog(), "test": test}


@router.post("/claude-login/cancel")
async def claude_login_cancel(data: Dict[str, str], _=Depends(get_current_admin)):
    """Bricht eine angefangene Anmeldung ab."""
    claude_code.login_cancel(str(data.get("login_id") or ""))
    return {"ok": True}


@router.post("/models")
async def models_for(data: ModelsRequest, db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Modellliste fuer die Angaben im Formular (auch ungespeichert) - fuer alle Anbieter."""
    saved = next((c for c in ai.connections(await ai.load_config(db)) if c["id"] == data.connection), {})
    cfg = {"provider": data.provider, "webhook_url": data.webhook_url.strip(), "verify_tls": data.verify_tls,
           # Den gespeicherten Schluessel nur fuer denselben Anbieter nehmen.
           "api_key": data.api_key.strip() or (saved.get("api_key", "") if saved.get("provider") == data.provider else "")}
    if data.provider in ("openwebui", "ollama", "openai_compatible"):
        cfg["webhook_url"] = ai.normalize_base(cfg["webhook_url"])
        if not cfg["webhook_url"]:
            return {"models": [], "error": "Bitte zuerst die Adresse eintragen."}
    return {**(await ai.list_models(cfg)), "provider": data.provider, "base": cfg["webhook_url"]}


@router.get("/models")
async def models(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Welche Modelle bietet die eingerichtete Gegenstelle an?

    Bislang nur für Open WebUI: dort hängt hinter der Adresse das, was der
    Betreiber selbst installiert hat — den Namen kann niemand erraten. Bei
    Anthropic und OpenAI steht der Modellname in deren Dokumentation und
    ändert sich selten; da hilft eine Abfrage wenig.

    Antwortet mit einer leeren Liste, wenn die Gegenstelle nicht erreichbar ist
    oder keine Auskunft gibt. Das ist kein Fehler — es heißt nur, dass der
    Modellname von Hand einzutragen ist.
    """
    config = await ai.load_config(db)
    res = await ai.list_models(config)
    return {"models": res["models"], "provider": config.get("provider"), "note": res.get("error", "")}


# =============================================================================
# Auswerten
# =============================================================================
@router.get("/status")
async def status(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Kann *dieser* Benutzer die KI-Auswertung nutzen? (Für App und UI.)"""
    config = await ai.load_config(db)
    available = ai.available(config, "log_analysis")
    allowed = available and (user.role == "admin" or config.get("enabled_for_users"))
    first = ai.primary(config, "log_analysis")
    return {
        "available": available,
        "allowed": allowed,
        "provider": first["provider"] if available else "off",
        "provider_label": ai.PROVIDERS.get(first["provider"], {}).get("label", ""),
        "connection_name": first.get("connection_name", "") if available else "",
        "max_logs": config.get("max_logs", ai.DEFAULT_LOGS),
        # Claude-Abo: Nutzungslimit, damit App und Oberflaeche es vor dem Fragen zeigen
        # (mit Ausweich-KI: limited=false, claude_limited/fallback_to).
        "limit": ai.limit_view(config, "log_analysis"),
        # Mehrere KIs: Auswahl je Anfrage (`connection`) und die Reihenfolge des Bereichs.
        "connections": ai.connection_list(config),
        "areas": {a: ai.area_view(config, a) for a in ai.AREAS},
    }


@router.post("/preview")
async def preview(data: AskRequest, db: AsyncSession = Depends(get_db),
                  user=Depends(get_current_user)):
    """Was würde gesendet? Zum Nachsehen, bevor Daten den Server verlassen."""
    config = await _require_usage_permission(db, user)
    limit = min(data.limit, int(config.get("max_logs") or ai.DEFAULT_LOGS))
    logs = await _collect_logs(db, data, limit)
    if not logs:
        raise HTTPException(status_code=404, detail="Zu dieser Auswahl gibt es keine Logzeilen.")
    try:
        target = ai.chain(config, "log_analysis", data.connection or "")[0]
    except (ValueError, IndexError) as exc:
        raise HTTPException(status_code=400, detail=str(exc) or "Keine KI eingerichtet.") from exc
    return ai.preview_payload(logs, data.question, target)


@router.post("/analyze")
async def analyze(data: AskRequest, db: AsyncSession = Depends(get_db),
                  user=Depends(get_current_user)):
    """Gibt die ausgewählten Logzeilen an die eingestellte KI und liefert die Antwort."""
    config = await _require_usage_permission(db, user)
    limit = min(data.limit, int(config.get("max_logs") or ai.DEFAULT_LOGS))

    logs = await _collect_logs(db, data, limit)
    if not logs:
        raise HTTPException(status_code=404, detail="Zu dieser Auswahl gibt es keine Logzeilen.")

    try:
        result = await ai.ask(config, logs, data.question, connection=data.connection or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except claude_code.LimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except RuntimeError as exc:
        # Der Anbieter hat geantwortet, aber ablehnend - 502 sagt: der Fehler
        # liegt nicht bei dieser Anfrage, sondern hinter dem Server.
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    logger.info("KI-Auswertung von %s (%s Zeilen)", user.username, result.get("logs_sent"))
    return result
