# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Analyse-Chat per Telegram, direkt aus RIMPERIO (ohne n8n)
# ==============================================================================
"""
Der Analyse-Chat als Telegram-Bot - ohne Zusatzdienst.

Derselbe Bot wie fuer die Meldungen (Meldungen -> Telegram: Bot-Token). Ist dort
*Analyse-Chat* eingeschaltet, holt RIMPERIO die Nachrichten an den Bot per
Long-Polling (`getUpdates`) ab - kein offener Port, keine oeffentliche Adresse
noetig - und antwortet mit dem Analyse-Chat (`chat.py`).

**Wer darf fragen?** Nur freigeschaltete Chats: die Chat-IDs unter
*Analyse-Chat: erlaubte Chats*, leer = die Chat-ID der Meldungen. Alle anderen
bekommen ihre Chat-ID genannt (zum Eintragen) und sonst nichts. Der Bot sieht
alles, was ein Betreiber sieht - deshalb nur Chats freigeben, deren Mitglieder
das duerfen.

**Nicht zusammen mit n8n am selben Bot:** Telegram liefert Nachrichten entweder
per Webhook (so macht es der Telegram-Trigger in n8n) oder per getUpdates. Hat
der Bot einen Webhook, meldet Telegram 409 - RIMPERIO loescht ihn nicht (das
wuerde den n8n-Workflow still abschalten), sondern zeigt den Konflikt an.

Befehle: /start, /hilfe, /id, /neu (Verlauf vergessen), /stunden N (Zeitraum).
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import httpx

from . import ai, alerts, chat, journal

logger = logging.getLogger("rimperio.telegram")

POLL_TIMEOUT = 25
IDLE_SLEEP = 30
CONFLICT_SLEEP = 300
TELEGRAM_LIMIT = 4000

_state: Dict[str, object] = {"running": False, "status": "aus", "since": None, "bot": "",
                             "last_question_at": None, "error": ""}
_hours: Dict[str, int] = {}
_told_unknown: Dict[str, datetime] = {}

HELP = (
    "🔎 RIMPERIO Analyse-Chat\n\n"
    "Frag einfach, was los ist – z. B.\n"
    "• Was ist los?\n"
    "• Warum ist nas2 offline?\n"
    "• Was ist heute Nacht auf srv-db passiert?\n\n"
    "RIMPERIO prüft dazu selbst Logs, Alarme, Prüfungen, offline Geräte und Meldungen "
    "und sagt dir, was es sein könnte.\n\n"
    "/neu – Verlauf vergessen\n"
    "/stunden 6 – Zeitraum (Standard 24 h)\n"
    "/id – Chat-ID anzeigen"
)


def status() -> dict:
    """Fuer die Oberflaeche: laeuft der Bot, und wenn nicht, warum?"""
    out = dict(_state)
    for key in ("since", "last_question_at"):
        if isinstance(out.get(key), datetime):
            out[key] = out[key].isoformat(timespec="seconds") + "Z"
    return out


def allowed_chats(cfg: dict) -> List[str]:
    raw = str(cfg.get("chat_ids") or "").strip() or str(cfg.get("chat_id") or "").strip()
    return [c for c in re.split(r"[\s,;]+", raw) if c]


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> List[str]:
    """Telegram nimmt hoechstens 4096 Zeichen - an Absaetzen bzw. Zeilen teilen."""
    text = (text or "").strip()
    parts: List[str] = []
    while len(text) > limit:
        cut = text.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts or ["(leere Antwort)"]


async def _api(client: httpx.AsyncClient, token: str, method: str, **payload) -> dict:
    r = await client.post(f"https://api.telegram.org/bot{token}/{method}", json=payload)
    try:
        data = r.json()
    except ValueError:
        data = {"ok": False, "description": r.text[:200]}
    if r.status_code == 409:
        raise ConflictError(data.get("description") or "Konflikt")
    if not data.get("ok"):
        raise RuntimeError(f"Telegram {method}: {r.status_code} {data.get('description', '')}")
    return data


class ConflictError(RuntimeError):
    pass


async def _send(client: httpx.AsyncClient, token: str, chat_id, text: str) -> None:
    for part in split_message(text):
        try:
            await _api(client, token, "sendMessage", chat_id=chat_id, text=part,
                       disable_web_page_preview=True)
        except Exception as exc:                                    # defensiv
            logger.warning("Telegram-Antwort nicht gesendet: %s", exc)


async def _typing(client: httpx.AsyncClient, token: str, chat_id, done: asyncio.Event) -> None:
    """'schreibt …' anzeigen, solange die KI rechnet (Telegram zeigt es 5 s lang)."""
    while not done.is_set():
        try:
            await _api(client, token, "sendChatAction", chat_id=chat_id, action="typing")
        except Exception:
            return
        try:
            await asyncio.wait_for(done.wait(), timeout=4.5)
        except asyncio.TimeoutError:
            pass


async def handle(client: httpx.AsyncClient, token: str, cfg: dict, message: dict) -> None:
    """Eine eingehende Nachricht beantworten."""
    from .database import async_session

    chat_id = str((message.get("chat") or {}).get("id") or "")
    text = (message.get("text") or "").strip()
    if not chat_id or not text:
        return
    # Nach einem Neustart liefert Telegram Liegengebliebenes nach - eine Frage
    # von gestern beantwortet niemand mehr gern.
    sent = message.get("date")
    if isinstance(sent, (int, float)) and datetime.utcnow() - datetime.utcfromtimestamp(sent) > timedelta(minutes=15):
        logger.info("Telegram: alte Nachricht aus Chat %s übersprungen", chat_id)
        return
    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""

    if command == "/id":
        await _send(client, token, chat_id, f"Chat-ID: {chat_id}")
        return
    if chat_id not in allowed_chats(cfg):
        last = _told_unknown.get(chat_id)
        if not last or datetime.utcnow() - last > timedelta(minutes=10):
            _told_unknown[chat_id] = datetime.utcnow()
            await _send(client, token, chat_id,
                        f"Dieser Chat ist für den RIMPERIO Analyse-Chat nicht freigeschaltet.\n\n"
                        f"Chat-ID: {chat_id}\n"
                        f"Freischalten: RIMPERIO → Meldungen → Telegram → Analyse-Chat: erlaubte Chats.")
        logger.info("Telegram: Nachricht aus nicht freigeschaltetem Chat %s ignoriert", chat_id)
        return
    if command in ("/start", "/hilfe", "/help"):
        await _send(client, token, chat_id, HELP)
        return
    if command == "/neu":
        chat.memory.reset(f"tg:{chat_id}")
        await _send(client, token, chat_id, "Verlauf vergessen. Was möchtest du wissen?")
        return
    if command == "/stunden":
        m = re.search(r"\d+", text)
        if not m:
            await _send(client, token, chat_id, f"Zeitraum: {_hours.get(chat_id, chat.DEFAULT_HOURS)} h. "
                                                "Ändern mit z. B. /stunden 6")
            return
        _hours[chat_id] = max(1, min(int(m.group()), 720))
        await _send(client, token, chat_id, f"Zeitraum: letzte {_hours[chat_id]} h.")
        return
    if command:
        await _send(client, token, chat_id, "Den Befehl kenne ich nicht.\n\n" + HELP)
        return

    done = asyncio.Event()
    typing = asyncio.create_task(_typing(client, token, chat_id, done))
    key = f"tg:{chat_id}"
    who = (message.get("from") or {}).get("username") or (message.get("from") or {}).get("first_name") or "?"
    try:
        async with async_session() as db:
            config = await ai.load_config(db)
            if not ai.available(config, "chat"):
                reply = ("Die KI-Anbindung ist in RIMPERIO ausgeschaltet. Einrichten unter "
                         "Automatisierung → KI-Auswertung.")
            else:
                result = await chat.ask(db, text, history=chat.memory.get(key),
                                        hours=_hours.get(chat_id), channel="telegram", config=config)
                chat.memory.add(key, text, result["answer"])
                reply = f"{result['answer']}\n\n— {result['summary']}"
        _state["last_question_at"] = datetime.utcnow()
        await journal.write(category="ai", event="chat.telegram",
                            message=f"Analyse-Chat per Telegram von {who}: {text[:120]}",
                            actor=f"telegram:{chat_id}", detail={"chat_id": chat_id})
    except (ValueError, RuntimeError) as exc:
        reply = f"⚠️ {exc}"
    except Exception as exc:                                        # defensiv
        logger.exception("Telegram-Analyse fehlgeschlagen")
        reply = f"⚠️ Interner Fehler: {exc.__class__.__name__}"
    finally:
        done.set()
        typing.cancel()
    await _send(client, token, chat_id, reply)


async def loop() -> None:
    """Holt Nachrichten an den Bot ab, solange der Analyse-Chat an ist."""
    offset: Optional[int] = None
    offset_token = ""                       # zu welchem Bot gehoert `offset`?
    token_seen = ""                         # bei welchem Bot ist getMe durch?
    _state["running"] = True
    while True:
        try:
            cfg = (alerts.current().get("channels") or {}).get("telegram") or {}
            token = str(cfg.get("bot_token") or "").strip()
            if not cfg.get("chat_enabled") or not token:
                _state.update(status="aus" if not cfg.get("chat_enabled") else "kein Bot-Token", error="")
                await asyncio.sleep(IDLE_SLEEP)
                continue
            async with httpx.AsyncClient(timeout=POLL_TIMEOUT + 15) as client:
                if token != token_seen:
                    me = await _api(client, token, "getMe")
                    _state.update(bot=(me.get("result") or {}).get("username", ""), since=datetime.utcnow())
                    token_seen = token
                if token != offset_token:
                    offset_token, offset = token, None
                data = await _api(client, token, "getUpdates", timeout=POLL_TIMEOUT,
                                  allowed_updates=["message"], **({"offset": offset} if offset else {}))
                _state.update(status="läuft", error="")
                for update in data.get("result") or []:
                    offset = int(update["update_id"]) + 1
                    message = update.get("message")
                    if message:
                        await handle(client, token, cfg, message)
        except ConflictError as exc:
            _state.update(status="Konflikt", error=(
                "Der Bot hat einen Webhook (z. B. Telegram-Trigger in n8n) oder ein zweiter Abholer läuft. "
                f"Entweder dort abschalten oder hier den Analyse-Chat aus. Telegram: {exc}"))
            logger.warning("Telegram-Analyse-Chat: %s", _state["error"])
            await asyncio.sleep(CONFLICT_SLEEP)
        except asyncio.CancelledError:
            _state["running"] = False
            raise
        except Exception as exc:                                    # defensiv - weiterlaufen
            _state.update(status="Fehler", error=str(exc)[:300])
            logger.info("Telegram-Analyse-Chat: %s", exc)
            token_seen = ""                                         # beim naechsten Mal neu anmelden
            await asyncio.sleep(IDLE_SLEEP)
