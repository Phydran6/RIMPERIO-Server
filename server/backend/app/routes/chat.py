# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Analyse-Chat: App (/api/app/chat) und n8n (/api/webhook/{id}/chat)
# ==============================================================================
"""
Endpunkte des Analyse-Chats (`app/chat.py`).

* **App / Oberflaeche:** `POST /api/app/chat` - angemeldet wie ueberall. Die App
  schickt den bisherigen Verlauf mit; der Server merkt sich nichts.
  Besser (ab 0.43.0): `POST /api/app/chat/jobs` nimmt die Frage sofort an,
  `GET /api/app/chat/jobs/{job}` liefert die Antwort, sobald die KI fertig ist.
  So bricht kein Proxy vor dem Server eine lange Antwort mit 504 ab. Unter
  `/api/app` liegt er, damit auch Kunden-Konten (Mandanten) fragen koennen -
  sie bekommen ohnehin nur ihren eigenen Lagebericht.
* **n8n & Co.:** `POST /api/webhook/{id}/chat?token=…` - mit dem Token eines
  Webhooks (Automatisierung -> Webhooks), ohne Anmeldung. Gedacht fuer einen
  Telegram-, Teams- oder Slack-Bot in n8n: Frage rein, Antwort raus. Der Verlauf
  wird je `conversation` (z. B. Telegram-Chat-ID) eine Stunde lang gemerkt. Ein
  Hostnamen-Filter des Webhooks grenzt die Logzeilen ein.

Wer darf? Dieselbe Regel wie bei der KI-Auswertung: Administratoren immer,
alle anderen, wenn *fuer alle Benutzer* eingeschaltet ist.
"""

import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import ai, chat, claude_code
from ..auth import get_current_user
from ..database import get_db
from ..limiter import limiter
from ..models import Webhook
from .ai import _require_usage_permission

logger = logging.getLogger("rimperio.routes.chat")

router = APIRouter(tags=["Analyse-Chat"])

SUGGESTIONS = [
    "Was ist los?",
    "Gibt es gerade ein Problem?",
    "Was ist heute Nacht passiert?",
    "Welche Geräte machen Ärger?",
    "Gibt es Anzeichen für einen Angriff?",
]


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=20000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=chat.MAX_QUESTION)
    history: List[Turn] = Field(default_factory=list, max_length=40)
    hours: Optional[int] = Field(default=None, ge=1, le=720,
                                 description="Zeitraum; leer = aus der Frage, sonst 24 h")
    host: Optional[str] = Field(default=None, max_length=255,
                                description="Auf ein Gerät zuspitzen (Hostname)")
    connection: Optional[str] = Field(default=None, max_length=32,
                                      description="Ausdrücklich diese KI (id); leer = Zuordnung mit Ausweichen")


class HookChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=chat.MAX_QUESTION)
    conversation: Optional[str] = Field(default=None, max_length=128,
                                        description="Gesprächskennung, z. B. Telegram-Chat-ID")
    history: Optional[List[Turn]] = Field(default=None, max_length=40,
                                          description="Eigener Verlauf statt des gemerkten")
    hours: Optional[int] = Field(default=None, ge=1, le=720)
    host: Optional[str] = Field(default=None, max_length=255)
    reset: bool = False


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, claude_code.LimitReached):
        # Claude-Abo: Nutzungslimit erreicht - wie in der Claude-App mit Zeitpunkt.
        return HTTPException(status_code=429, detail=str(exc))
    # Die KI hat abgelehnt oder ist nicht erreichbar - der Fehler liegt hinter dem Server.
    return HTTPException(status_code=502, detail=str(exc))


# =============================================================================
# App
# =============================================================================
@router.get("/api/app/chat/status")
async def chat_status(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Kann *dieser* Benutzer den Analyse-Chat nutzen? Plus Vorschläge für den Start."""
    config = await ai.load_config(db)
    available = ai.available(config, "chat")
    allowed = available and (user.role == "admin" or bool(config.get("enabled_for_users")))
    first = ai.primary(config, "chat")
    reason = ""
    if not available:
        reason = ("Die KI-Anbindung ist nicht eingerichtet. Ein Administrator richtet sie in der "
                  "Weboberfläche unter Automatisierung → KI-Auswertung ein.")
    elif not allowed:
        reason = "Der Analyse-Chat ist nur für Administratoren freigegeben."
    return {
        "available": available,
        "allowed": allowed,
        "reason": reason,
        "provider": first["provider"] if available else "off",
        "provider_label": ai.PROVIDERS.get(first["provider"], {}).get("label", ""),
        "connection_name": first.get("connection_name", "") if available else "",
        "local": bool(ai.PROVIDERS.get(first["provider"], {}).get("local")),
        "max_logs": config.get("max_logs", ai.DEFAULT_LOGS),
        "default_hours": chat.DEFAULT_HOURS,
        "suggestions": SUGGESTIONS,
        # Claude-Abo: Stand des Nutzungslimits (limited, resets_text, utilization ...); mit
        # Ausweich-KI ist limited=false und claude_limited/fallback_to gesetzt.
        "limit": ai.limit_view(config, "chat"),
        # Mehrere KIs: Auswahl je Frage (`connection`) und die Reihenfolge des Chats.
        "connections": ai.connection_list(config),
        "chain": ai.area_view(config, "chat")["chain"],
    }


@router.post("/api/app/chat")
async def chat_ask(data: ChatRequest, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Eine Frage im Analyse-Chat: Lagebericht sammeln, KI fragen, Antwort mit Belegen."""
    config = await _require_usage_permission(db, user, "chat")
    try:
        result = await chat.ask(db, data.question, history=[t.model_dump() for t in data.history],
                                hours=data.hours, host=data.host, channel="app", config=config,
                                connection=data.connection or "")
    except (ValueError, RuntimeError) as exc:
        raise _http_error(exc) from exc
    logger.info("Analyse-Chat von %s: %s", user.username, data.question[:80])
    return result


@router.post("/api/app/chat/jobs", status_code=202)
async def chat_start(data: ChatRequest, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Frage annehmen und die KI im Hintergrund fragen; die Antwort holt
    `GET /api/app/chat/jobs/{job}` ab. Kein Proxy vor dem Server muss dafuer
    minutenlang eine Verbindung offen halten."""
    config = await _require_usage_permission(db, user, "chat")
    try:
        prepared = await chat.prepare(db, data.question, history=[t.model_dump() for t in data.history],
                                      hours=data.hours, host=data.host, channel="app", config=config,
                                      connection=data.connection or "")
        job = chat.start_job(prepared, owner=str(user.id))
    except (ValueError, RuntimeError) as exc:
        raise _http_error(exc) from exc
    logger.info("Analyse-Chat von %s: %s", user.username, data.question[:80])
    return job


@router.get("/api/app/chat/jobs/{job_id}")
async def chat_job(job_id: str, user=Depends(get_current_user)):
    """Stand einer Frage: `running`, `done` (mit `result`) oder `error` (mit `error`)."""
    job = chat.get_job(job_id, owner=str(user.id))
    if not job:
        raise HTTPException(status_code=404, detail="Diese Frage ist nicht (mehr) bekannt – bitte neu stellen.")
    return job


# =============================================================================
# n8n & Co. (Webhook-Token)
# =============================================================================
@router.post("/api/webhook/{webhook_id}/chat", tags=["Webhooks"])
@limiter.limit("20/minute")
async def hook_chat(request: Request, webhook_id: int, data: HookChatRequest,
                    token: str = Query(...), db: AsyncSession = Depends(get_db)):
    """Analyse-Chat für n8n: Frage rein, Antwort (`answer`, gleichlautend `text`) raus.

    Authentifiziert mit dem Token eines aktiven Webhooks. Ohne `history` merkt sich
    der Server den Verlauf je `conversation` eine Stunde lang; `reset` vergisst ihn.
    """
    webhook = (await db.execute(select(Webhook).where(
        Webhook.id == webhook_id, Webhook.token == token, Webhook.is_active == True))  # noqa: E712
    ).scalar_one_or_none()
    if not webhook:
        raise HTTPException(status_code=401, detail="Ungültiger Webhook oder Token")
    config = await ai.load_config(db)
    if not ai.available(config, "chat"):
        raise HTTPException(status_code=409, detail=(
            "Die KI-Anbindung ist nicht eingerichtet (Automatisierung → KI-Auswertung)."))

    key = f"hook:{webhook_id}:{data.conversation or 'default'}"
    if data.reset:
        chat.memory.reset(key)
    history = [t.model_dump() for t in data.history] if data.history is not None else chat.memory.get(key)
    host_like = ((webhook.filters or {}).get("hostname") or "").strip() or None
    try:
        result = await chat.ask(db, data.question, history=history, hours=data.hours, host=data.host,
                                host_like=host_like, channel="n8n", config=config)
    except (ValueError, RuntimeError) as exc:
        raise _http_error(exc) from exc
    if data.history is None:
        chat.memory.add(key, data.question, result["answer"])

    # Per UPDATE statt am Objekt: nach einem Teilfehler im Lagebericht (rollback)
    # ist das geladene Objekt abgelaufen.
    await db.execute(update(Webhook).where(Webhook.id == webhook_id).values(
        call_count=Webhook.call_count + 1, last_called_at=datetime.utcnow()))
    await db.commit()
    result["text"] = result["answer"]
    result["conversation"] = data.conversation
    return result
