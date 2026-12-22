# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Logs von einer KI auswerten lassen (nativ, ueber OpenRouter oder n8n);
#               mehrere KIs zugleich, Auswahl je Bereich und Ausweichen (z. B. Claude-Limit -> Ollama)
# ==============================================================================
"""
Logs an eine KI geben - auf dem Weg, den man selbst waehlt.

Vier Wege, und keiner davon ist Pflicht:

* `off`          - nichts verlaesst den Server. Voreinstellung.
* `n8n_external` - die Auswahl geht per Webhook an ein n8n, das woanders laeuft.
                   Was dort passiert, bestimmt der Workflow. Der fertige
                   Workflow liegt unter `n8n/` im Repository.
* `n8n_local`    - dasselbe, nur laeuft n8n als Container neben RIMPERIO
                   (`server/deploy/optional.yml`, Profil `n8n`). Die Adresse ist dann
                   intern und verlaesst den Server gar nicht.
* `anthropic` / `openai` / `gemini` - direkt an die KI, ohne Zwischenstation.
                   Ein API-Schluessel genuegt (braucht Guthaben beim Anbieter;
                   Gemini auch kostenlos). Gemini spricht ueber Googles
                   OpenAI-kompatible Schnittstelle (`/v1beta/openai/`).
* `claude_code`  - Claude ueber das eigene Abo (Pro/Max) statt API-Guthaben:
                   das offizielle Claude Code laeuft kopflos im Backend,
                   angemeldet mit dem Token aus `claude setup-token`
                   (siehe `claude_code.py`).
* `openrouter`   - ein Schluessel fuer viele Modelle (Claude, GPT, Gemini,
                   Llama, Mistral ...) ueber openrouter.ai. OpenAI-Schnittstelle,
                   Modell als `anbieter/modell`. Vorgabe `openrouter/free`: nur
                   kostenlose Modelle, geht ohne Guthaben. Websuche ueber das
                   Plugin `web` (kostet - nur bei bezahlten Modellen).

Warum alle vier: n8n kann mehr (Telegram, Ticketsystem, Datenbanken), ist aber
ein weiteres System, das laufen und gepflegt werden muss. Wer nur "erklaer mir
diese 200 Zeilen" will, braucht das nicht.

**Was den Server verlaesst:** bei jedem Weg ausser `off` gehen die ausgewaehlten
Logzeilen an den eingestellten Empfaenger. Das steht auch so in der Oberflaeche,
und `preview_payload()` zeigt vorher genau, was gesendet wuerde.

Der API-Schluessel wird nie zurueckgegeben - weder in der Konfiguration noch in
einer Fehlermeldung. Herausgegeben wird nur, ob einer hinterlegt ist.

**Mehrere KIs zugleich:** Die bisherige Einstellung ist die *Haupt-KI*
(Verbindung `main`, Felder wie gehabt oben in `ai_config`). Dazu kommen beliebig
viele weitere Verbindungen (`connections`, je mit eigenem Weg, Modell und
Schluessel). Je Bereich (`AREAS`) legt `routing` fest, welche KI fragt und auf
welche ausgewichen wird; ohne eigene Angabe gilt die Haupt-KI und danach die
allgemeine Ausweich-Reihenfolge `fallback`. Scheitert eine KI (Claude-Abo-Limit
erreicht, Gegenstelle nicht erreichbar, Fehler des Anbieters), fragt RIMPERIO
die naechste (`run_chain`). Ein Claude-Abo mit erreichtem Limit wird gleich
uebersprungen. Die Antwort sagt, welche KI geantwortet hat (`connection_name`)
und welche vorher gescheitert sind (`fallback_from`). Wer bei einer Anfrage
ausdruecklich eine KI waehlt (`connection`), bekommt genau diese.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import secretstore
from . import claude_code, logparse
from .models import Setting

logger = logging.getLogger("rimperio.ai")

SETTING_KEY = "ai_config"

# Wie viele Zeilen hoechstens an die KI gehen. Ohne Grenze schickt ein
# unbedachter Klick den halben Logbestand ins Internet - und die Rechnung kommt
# spaeter.
MAX_LOGS = 500
DEFAULT_LOGS = 100
REQUEST_TIMEOUT = 120.0

PROVIDERS: Dict[str, dict] = {
    "off": {
        "label": "Aus",
        "label_en": "Off",
        "hint": "Keine Logdaten verlassen den Server.",
        "needs_key": False,
        "needs_url": False,
    },
    "anthropic": {
        "label": "Claude (Anthropic) — direkt",
        "label_en": "Claude (Anthropic) — direct",
        "hint": "Direkt an die Anthropic-API. Nur ein API-Schlüssel nötig.",
        "needs_key": True,
        "needs_url": False,
        "default_model": "claude-opus-5-5",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "key_url": "https://console.anthropic.com/settings/keys",
    },
    "claude_code": {
        "label": "Claude-Abo (Pro/Max) — ohne API-Guthaben",
        "label_en": "Claude subscription (Pro/Max) — no API credits",
        "hint": ("Nutzt dein Claude-Abo wie die Claude-App – kein Guthaben in der Anthropic Console nötig. "
                 "RIMPERIO startet dafür das offizielle Claude Code im Backend (ohne Werkzeuge, nur Text). "
                 "Jede Anfrage zählt gegen die Nutzungslimits deines Abos. Nur für dein eigenes Abo und "
                 "deine eigene Nutzung – ein Abo für andere (z. B. Kunden) bereitzustellen, erlaubt "
                 "Anthropic nicht; dafür einen API-Schlüssel nehmen."),
        "needs_key": True,
        "needs_url": False,
        "default_model": "sonnet",
        "endpoint": "Claude Code (Abo)",
        "key_url": "https://code.claude.com/docs/en/authentication#generate-a-long-lived-token",
        "key_hint": ("Auf einem Rechner mit Claude Code (Terminal) „claude setup-token“ ausführen, im Browser "
                     "mit dem Claude-Konto anmelden, das das Abo hat, und das angezeigte Token (sk-ant-oat…) "
                     "hier einfügen. Es gilt ein Jahr."),
    },
    "openai": {
        "label": "ChatGPT (OpenAI) — direkt",
        "label_en": "ChatGPT (OpenAI) — direct",
        "hint": "Direkt an die OpenAI-API. Nur ein API-Schlüssel nötig.",
        "needs_key": True,
        "needs_url": False,
        "default_model": "gpt-4o-mini",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "key_url": "https://platform.openai.com/api-keys",
    },
    "gemini": {
        "label": "Gemini (Google) — direkt",
        "label_en": "Gemini (Google) — direct",
        "hint": ("Direkt an die Gemini-API von Google, nur ein API-Schlüssel aus Google AI Studio nötig. "
                 "Achtung: In der kostenlosen Stufe darf Google die Eingaben – hier also Logzeilen – zur "
                 "Verbesserung seiner Produkte nutzen. Erst mit aktivierter Abrechnung (bezahlte Stufe) nicht mehr."),
        "needs_key": True,
        "needs_url": False,
        "default_model": "gemini-helium",
        "endpoint": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "models_endpoint": "https://generativelanguage.googleapis.com/v1beta/openai/models",
        "key_url": "https://aistudio.google.com/api-keys",
        "key_hint": "Schlüssel aus Google AI Studio (beginnt meist mit AIza…).",
    },
    "openrouter": {
        "label": "OpenRouter — viele Modelle, ein Schlüssel",
        "label_en": "OpenRouter — many models, one key",
        "hint": ("Über openrouter.ai an Claude, GPT, Gemini, Llama, Mistral, DeepSeek … Vorgabe „openrouter/free“: "
                 "nur kostenlose Modelle, geht ohne Guthaben (mit Tageslimit; die Anbieter dürfen die Eingaben "
                 "teils zum Training nutzen). Alle anderen Modelle kosten OpenRouter-Guthaben."),
        "needs_key": True,
        "needs_url": False,
        "default_model": "openrouter/free",
        "endpoint": "https://openrouter.ai/api/v1/chat/completions",
        "models_endpoint": "https://openrouter.ai/api/v1/models",
        "key_url": "https://openrouter.ai/settings/keys",
        "key_hint": "Schlüssel beginnt mit sk-or-… – für kostenlose Modelle ist kein Guthaben nötig.",
    },
    "n8n_external": {
        "label": "n8n — extern per Webhook",
        "label_en": "n8n — external webhook",
        "hint": ("Die Auswahl geht an einen n8n-Webhook außerhalb dieses Servers. "
                 "Was dort passiert, bestimmt der Workflow."),
        "needs_key": False,
        "needs_url": True,
    },
    "n8n_local": {
        "label": "n8n — Container auf diesem Server",
        "label_en": "n8n — container on this server",
        "hint": ("n8n läuft als Zusatz-Container neben RIMPERIO. Die Daten bleiben "
                 "im Docker-Netz, solange der Workflow sie nicht weitergibt."),
        "needs_key": False,
        "needs_url": True,
        "default_url": "http://rimperio-n8n:5678/webhook/rimperio",
    },
    "openwebui": {
        "label": "Open WebUI — eigene KI (z. B. mit Ollama dahinter)",
        "label_en": "Open WebUI — self-hosted (e.g. Ollama behind it)",
        "hint": ("Die Adresse, unter der du Open WebUI im Browser öffnest – z. B. "
                 "https://ki.firma.de. RIMPERIO spricht dessen OpenAI-kompatible API "
                 "(/api/chat/completions). Das Modell wählst du nach dem Laden aus der Liste."),
        "needs_key": True,
        "needs_url": True,
        "default_model": "",
        "default_url": "",
        "url_placeholder": "https://ki.firma.de",
        "key_url": "",
        "key_hint": ("In Open WebUI: oben rechts Profil → Einstellungen → Konto → API-Schlüssel → "
                     "„Neuen Schlüssel erzeugen“ (sk-…). Fehlt der Punkt: Admin-Bereich → Einstellungen → "
                     "Allgemein → „API-Schlüssel aktivieren“."),
        "local": True,
    },
    "ollama": {
        "label": "Ollama — direkt",
        "label_en": "Ollama — direct",
        "hint": ("Direkt an Ollama, ohne Open WebUI dazwischen – z. B. http://192.168.1.50:11434 "
                 "oder eine HTTPS-Adresse über einen Reverse Proxy. Ollama muss von RIMPERIO aus "
                 "erreichbar sein (OLLAMA_HOST=0.0.0.0). Ein Schlüssel ist nur nötig, wenn der Proxy einen verlangt."),
        "needs_key": False,
        "key_optional": True,
        "needs_url": True,
        "default_model": "",
        "default_url": "",
        "url_placeholder": "http://192.168.1.50:11434",
        "key_hint": "Nur falls ein Reverse Proxy davor einen Bearer-Token verlangt.",
        "local": True,
    },
    "openai_compatible": {
        "label": "OpenAI-kompatibel (LM Studio, vLLM, LiteLLM, LocalAI …)",
        "label_en": "OpenAI-compatible (LM Studio, vLLM, LiteLLM, LocalAI …)",
        "hint": ("Jeder Dienst mit OpenAI-Schnittstelle (/v1/chat/completions). Adresse ohne /v1 "
                 "oder mit – beides geht."),
        "needs_key": False,
        "key_optional": True,
        "needs_url": True,
        "default_model": "",
        "default_url": "",
        "url_placeholder": "http://192.168.1.50:1234",
        "local": True,
    },
}

# Bereiche, in denen RIMPERIO die KI fragt - jeder mit eigener Anweisung
# (Prompt). "structured": die Antwort wird maschinell gelesen (JSON) - dort wird
# die eigene Anweisung an die feste angehaengt statt sie zu ersetzen.
AREAS: Dict[str, dict] = {
    "log_analysis": {"label": "Logs auswerten", "structured": False,
                     "hint": "Logs → markierte Zeilen „Mit KI auswerten“ und die App."},
    "log_explain": {"label": "Logzeile erklären", "structured": True,
                    "hint": "Klartext zu einer einzelnen Logzeile (Log-Handling)."},
    "patch_assess": {"label": "Updates einschätzen", "structured": True,
                     "hint": "Patchmanagement: Risiko und Freigabe je Update."},
    "db_review": {"label": "DB-Update prüfen", "structured": True,
                  "hint": "Bewertung des Probelaufs bei Datenbank-Updates."},
    "chat": {"label": "Analyse-Chat", "structured": False,
             "hint": "„Was ist los?“ in der App, per Telegram oder n8n – prüft Logs, Alarme und Checks selbst."},
}

# Fertige Vorlagen je Bereich - waehlbar in der Oberflaeche, danach frei aenderbar.
PROMPT_TEMPLATES: Dict[str, List[dict]] = {
    "log_analysis": [
        {"id": "standard", "label": "Knapp für Admins", "text": ""},
        {"id": "einsteiger", "label": "Ausführlich für Einsteiger",
         "text": ("Du bist ein geduldiger IT-Ausbilder. Erkläre auf Deutsch, was in diesen Logs passiert, "
                  "ohne Fachchinesisch. Gliedere: 1. Was ist passiert? 2. Ist das schlimm? (ja/nein mit Grund) "
                  "3. Was genau soll ich jetzt tun – Schritt für Schritt. Erfinde nichts.")},
        {"id": "security", "label": "Sicherheit / Angriffe",
         "text": ("Du bist Security-Analyst (SOC). Prüfe die Logs auf Angriffe, Brute-Force, ungewöhnliche "
                  "Anmeldungen, Rechteausweitung und Datenabfluss. Nenne je Fund: Schwere (kritisch/hoch/mittel/"
                  "niedrig), betroffenes System, Beleg (Zeile), Sofortmaßnahme. Auf Deutsch, keine Spekulation.")},
        {"id": "ursache", "label": "Ursachenanalyse (Root Cause)",
         "text": ("Finde die eigentliche Ursache hinter den Fehlern. Ordne die Ereignisse zeitlich, trenne "
                  "Ursache von Folgefehlern und nenne die eine Stelle, an der man ansetzen muss. Deutsch, knapp.")},
    ],
    "log_explain": [
        {"id": "standard", "label": "Standard", "text": ""},
        {"id": "einsteiger", "label": "Für Einsteiger",
         "text": "Schreibe so, dass es auch jemand ohne Admin-Erfahrung versteht. Keine Abkürzungen ohne Erklärung."},
        {"id": "windows", "label": "Schwerpunkt Windows/AD",
         "text": "Beziehe dich wo passend auf Windows-Ereignis-IDs, Active Directory und Gruppenrichtlinien."},
    ],
    "patch_assess": [
        {"id": "standard", "label": "Standard", "text": ""},
        {"id": "vorsichtig", "label": "Vorsichtig (Produktion)",
         "text": ("Wir betreiben Produktivsysteme mit wenig Wartungsfenstern. Bewerte im Zweifel konservativ: "
                  "Kernel, Datenbanken, Treiber und Major-Updates nie ohne Freigabe.")},
        {"id": "sicherheit", "label": "Sicherheit zuerst",
         "text": ("Sicherheitsupdates mit bekannten, ausgenutzten Lücken (CISA KEV, aktive Exploits) haben "
                  "Vorrang und sollen sofort eingespielt werden, auch wenn ein kleines Störungsrisiko besteht.")},
    ],
    "chat": [
        {"id": "standard", "label": "Ursache zuerst (Standard)", "text": ""},
        {"id": "einsteiger", "label": "Für Einsteiger",
         "text": ("Du bist der Analyse-Assistent von RIMPERIO und erklärst geduldig ohne Fachchinesisch. Beginne mit "
                  "„Das hier könnte es sein: …“, belege es mit den Einträgen aus dem Lagebericht ([#ID] für Logzeilen) "
                  "und sag Schritt für Schritt, was zu tun ist. Kein Markdown. Erfinde nichts.")},
        {"id": "security", "label": "Sicherheit zuerst",
         "text": ("Du bist Security-Analyst. Prüfe den Lagebericht zuerst auf Angriffe, Brute-Force, ungewöhnliche "
                  "Anmeldungen und Rechteausweitung, dann auf Betriebsstörungen. Beginne mit „Das hier könnte es sein: …“, "
                  "belege mit [#ID], nenne die Sofortmaßnahme. Kein Markdown. Erfinde nichts.")},
    ],
    "db_review": [
        {"id": "standard", "label": "Standard", "text": ""},
        {"id": "streng", "label": "Streng",
         "text": "Empfiehl 'go' nur, wenn Tabellen und Zeilen exakt übereinstimmen und kein Fehler auftrat."},
    ],
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "provider": "off",
    "model": "",
    "webhook_url": "",
    "webhook_header": "",          # z.B. "X-Auth: geheim" fuer den n8n-Webhook
    "system_prompt": "",
    "max_logs": DEFAULT_LOGS,
    "include_raw": False,           # Rohzeilen mitschicken (mehr Kontext, mehr Daten)
    "enabled_for_users": False,     # nur Admins, oder alle Angemeldeten?
    "verify_tls": True,             # Zertifikat der Gegenstelle pruefen (aus = selbst signiert)
    "prompts": {},                  # {bereich: eigene Anweisung} - leer = Vorgabe
    "prompt_templates": {},         # {bereich: gewaehlte Vorlage} - nur fuer die Oberflaeche
    "api_key": "",                  # wird nie ausgeliefert
    # Claude-Abo: wann das Token erzeugt wurde (es gilt ein Jahr). "estimated":
    # das Datum ist geschaetzt (Token war schon vor dieser Version gespeichert).
    "token_created_at": "",
    "token_created_estimated": False,
    "token_reminded": "",           # letzte Erinnerung (30/7/1/abgelaufen) - nicht doppelt melden
    # Mehrere KIs: die Felder oben sind die Haupt-KI ("main").
    "name": "",                     # Anzeigename der Haupt-KI (leer = Name des Wegs)
    "connections": [],              # weitere KIs: [{id, name, provider, model, ...}]
    "routing": {},                  # {bereich: {"primary": id|"", "fallback": [ids]|None}}
    "fallback": [],                 # allgemeine Ausweich-Reihenfolge (ids) nach der ersten KI
}

MAIN_ID = "main"
MAX_CONNECTIONS = 10
# Was eine Verbindung ausmacht - der Rest der Einstellung (Prompts, Zeilen,
# Freigabe) gilt fuer alle KIs gemeinsam.
CONN_FIELDS = ("provider", "model", "webhook_url", "webhook_header", "verify_tls", "api_key",
               "token_created_at", "token_created_estimated")
_URL_PROVIDERS = ("openwebui", "ollama", "openai_compatible")

DEFAULT_SYSTEM_PROMPT = (
    "Du bist ein Assistent für Log-Analyse. Du bekommst Logzeilen eines "
    "zentralen Log-Servers. Antworte knapp und auf Deutsch. Nenne zuerst, was "
    "auffällt, dann die wahrscheinliche Ursache, dann was zu prüfen ist. "
    "Erfinde nichts: was nicht in den Logs steht, sagst du nicht."
)


# =============================================================================
# Konfiguration
# =============================================================================
async def load_config(db: AsyncSession) -> dict:
    """Liest die Einstellung. Fehlende Werte kommen aus der Vorgabe."""
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    config = dict(DEFAULT_CONFIG)
    if row and isinstance(row.value, dict):
        config.update({k: v for k, v in row.value.items() if k in DEFAULT_CONFIG})
    if config["provider"] not in PROVIDERS:
        config["provider"] = "off"
    config["connections"] = [
        {**{k: c.get(k, DEFAULT_CONFIG.get(k)) for k in CONN_FIELDS}, "id": str(c["id"]),
         "name": str(c.get("name") or "")}
        for c in (config.get("connections") or [])
        if isinstance(c, dict) and c.get("id") and c.get("provider") in PROVIDERS]
    if not isinstance(config.get("routing"), dict):
        config["routing"] = {}
    if not isinstance(config.get("fallback"), list):
        config["fallback"] = []
    return await secretstore.reveal(SETTING_KEY, config)


async def save_config(db: AsyncSession, incoming: dict) -> dict:
    """Schreibt die Einstellung. Ein leerer Schluessel loescht nicht den alten."""
    current = await load_config(db)
    provider = (incoming.get("provider") or current["provider"]).strip()
    if provider not in PROVIDERS:
        raise ValueError(f"Unbekannter Weg '{provider}'. Erlaubt: {', '.join(PROVIDERS)}.")

    config = dict(current)
    for key in ("model", "webhook_url", "webhook_header", "system_prompt"):
        if key in incoming and incoming[key] is not None:
            config[key] = str(incoming[key]).strip()
    for key in ("include_raw", "enabled_for_users", "verify_tls"):
        if key in incoming and incoming[key] is not None:
            config[key] = bool(incoming[key])
    if isinstance(incoming.get("prompts"), dict):
        config["prompts"] = {k: str(v)[:8000] for k, v in incoming["prompts"].items() if k in AREAS and str(v).strip()}
    if isinstance(incoming.get("prompt_templates"), dict):
        config["prompt_templates"] = {k: str(v)[:64] for k, v in incoming["prompt_templates"].items() if k in AREAS}
    if provider in _URL_PROVIDERS and config.get("webhook_url"):
        config["webhook_url"] = normalize_base(config["webhook_url"])
    if incoming.get("max_logs") is not None:
        config["max_logs"] = max(1, min(int(incoming["max_logs"]), MAX_LOGS))

    config["provider"] = provider

    # Ein leeres Feld heisst "unveraendert lassen" - sonst waere der Schluessel
    # nach jedem Speichern weg, weil die Oberflaeche ihn nie zurueckbekommt.
    incoming_key = (incoming.get("api_key") or "").strip()
    if provider != current["provider"] and not incoming_key:
        # Anderer Anbieter: den alten Schluessel nicht an eine fremde Gegenstelle schicken.
        config["api_key"] = ""
    if incoming_key:
        config["api_key"] = incoming_key
    if incoming.get("clear_api_key"):
        config["api_key"] = ""
    if provider == "claude_code" and incoming_key and incoming_key != current.get("api_key"):
        # Neues Abo-Token: es gilt ab heute ein Jahr.
        config["token_created_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        config["token_created_estimated"] = False
        config["token_reminded"] = ""
    elif provider != "claude_code" or not config["api_key"]:
        config["token_created_at"], config["token_created_estimated"], config["token_reminded"] = "", False, ""

    if "name" in incoming and incoming["name"] is not None:
        config["name"] = str(incoming["name"]).strip()[:60]
    _check_connection(config)
    if provider == "claude_code" and any(c["provider"] == "claude_code" for c in config["connections"]):
        raise ValueError(_CLAUDE_ONCE)

    stored = await secretstore.hide(SETTING_KEY, config)
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row:
        row.value = stored
    else:
        db.add(Setting(key=SETTING_KEY, value=stored,
                       description="Anbindung an eine KI zur Log-Auswertung"))
    await db.commit()
    logger.warning("KI-Anbindung gespeichert: %s", provider)
    return public_config(config)

_CLAUDE_ONCE = ("Das Claude-Abo ist schon als andere KI eingerichtet – es gibt nur ein Abo-Limit, "
                "darum nur eine Verbindung „Claude-Abo“.")


def _check_connection(conn: dict) -> None:
    """Prueft eine Verbindung (Haupt-KI oder weitere) und setzt das Vorgabe-Modell."""
    provider = conn["provider"]
    spec = PROVIDERS[provider]
    if conn.get("webhook_url") == "http://rimperio-openwebui:8080" and provider == "openwebui":
        # Alte Vorgabe, unter der fast nie etwas antwortete.
        raise ValueError("Bitte die Adresse eintragen, unter der Open WebUI erreichbar ist (z. B. https://ki.firma.de).")
    if spec.get("needs_key") and not conn.get("api_key"):
        raise ValueError(f"Für '{spec['label']}' fehlt der API-Schlüssel."
                         if provider != "claude_code" else
                         "Für „Claude-Abo“ fehlt das Token aus „claude setup-token“.")
    if provider == "claude_code":
        problem = claude_code.check_token(conn["api_key"])
        if problem:
            raise ValueError(problem)
    if spec.get("needs_url") and not conn.get("webhook_url"):
        raise ValueError(f"Für '{spec['label']}' fehlt die Webhook-Adresse.")
    if conn.get("webhook_url") and not conn["webhook_url"].startswith(("http://", "https://")):
        raise ValueError("Die Webhook-Adresse muss mit http:// oder https:// beginnen.")
    if not conn.get("model") and spec.get("default_model"):
        conn["model"] = spec["default_model"]
    if provider in _URL_PROVIDERS and not conn.get("model"):
        raise ValueError("Bitte ein Modell wählen – „Modelle laden“ zeigt, was die Gegenstelle anbietet.")


async def _write(db: AsyncSession, config: dict) -> None:
    stored = await secretstore.hide(SETTING_KEY, config)     # Schluessel nach OpenBao
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row:
        row.value = stored
    else:
        db.add(Setting(key=SETTING_KEY, value=stored,
                       description="Anbindung an eine KI zur Log-Auswertung"))
    await db.commit()


async def save_connection(db: AsyncSession, conn_id: Optional[str], incoming: dict) -> dict:
    """Legt eine weitere KI an (conn_id leer) oder aendert sie. Leerer Schluessel = behalten."""
    config = await load_config(db)
    conns = list(config["connections"])
    current = next((c for c in conns if c["id"] == conn_id), None) if conn_id else None
    if conn_id and not current:
        raise ValueError("Diese KI gibt es nicht (mehr).")
    if not current and len(conns) >= MAX_CONNECTIONS:
        raise ValueError(f"Höchstens {MAX_CONNECTIONS} weitere KIs.")
    base = current or {**{k: DEFAULT_CONFIG[k] for k in CONN_FIELDS}, "id": "", "name": ""}
    provider = str(incoming.get("provider") or base["provider"] or "").strip()
    if provider not in PROVIDERS or provider == "off":
        raise ValueError(f"Unbekannter Weg '{provider}'.")
    conn = dict(base)
    for key in ("model", "webhook_url", "webhook_header"):
        if incoming.get(key) is not None:
            conn[key] = str(incoming[key]).strip()
    if incoming.get("verify_tls") is not None:
        conn["verify_tls"] = bool(incoming["verify_tls"])
    if incoming.get("name") is not None:
        conn["name"] = str(incoming["name"]).strip()[:60]
    if provider in _URL_PROVIDERS and conn.get("webhook_url"):
        conn["webhook_url"] = normalize_base(conn["webhook_url"])
    key = (incoming.get("api_key") or "").strip()
    if provider != base["provider"] and not key:
        conn["api_key"] = ""            # anderer Anbieter: alten Schluessel nicht weitergeben
    if key:
        conn["api_key"] = key
    if incoming.get("clear_api_key"):
        conn["api_key"] = ""
    if provider == "claude_code" and key and key != base.get("api_key"):
        conn["token_created_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        conn["token_created_estimated"] = False
    elif provider != "claude_code" or not conn["api_key"]:
        conn["token_created_at"], conn["token_created_estimated"] = "", False
    conn["provider"] = provider
    _check_connection(conn)
    if provider == "claude_code" and (config["provider"] == "claude_code" or any(
            c["provider"] == "claude_code" and c["id"] != conn["id"] for c in conns)):
        raise ValueError(_CLAUDE_ONCE)
    if current:
        conns = [conn if c["id"] == conn["id"] else c for c in conns]
    else:
        conn["id"] = "k" + secrets.token_hex(4)
        conns.append(conn)
    config["connections"] = conns
    await _write(db, config)
    logger.warning("Weitere KI gespeichert: %s (%s)", conn["name"] or conn["id"], provider)
    return public_connection(config, conn)


async def delete_connection(db: AsyncSession, conn_id: str) -> None:
    """Entfernt eine weitere KI - und alle Verweise darauf in Zuordnung und Ausweich-Reihenfolge."""
    config = await load_config(db)
    if not any(c["id"] == conn_id for c in config["connections"]):
        raise ValueError("Diese KI gibt es nicht (mehr).")
    config["connections"] = [c for c in config["connections"] if c["id"] != conn_id]
    config["fallback"] = [i for i in config["fallback"] if i != conn_id]
    routing = {}
    for area, route in config["routing"].items():
        route = dict(route or {})
        if route.get("primary") == conn_id:
            route["primary"] = ""
        if isinstance(route.get("fallback"), list):
            route["fallback"] = [i for i in route["fallback"] if i != conn_id]
        routing[area] = route
    config["routing"] = routing
    await _write(db, config)


async def save_routing(db: AsyncSession, routing: Optional[dict], fallback: Optional[list]) -> dict:
    """Welche KI fragt je Bereich, und auf welche wird ausgewichen?"""
    config = await load_config(db)
    known = {MAIN_ID, *(c["id"] for c in config["connections"])}

    def ids(values: Any) -> List[str]:
        out: List[str] = []
        for value in values or []:
            value = str(value)
            if value not in known:
                raise ValueError("Unbekannte KI in der Zuordnung – Seite neu laden.")
            if value not in out:
                out.append(value)
        return out

    if fallback is not None:
        config["fallback"] = ids(fallback)
    if routing is not None:
        clean: Dict[str, dict] = {}
        for area, route in routing.items():
            if area not in AREAS or not isinstance(route, dict):
                continue
            primary = str(route.get("primary") or "")
            if primary and primary not in known:
                raise ValueError("Unbekannte KI in der Zuordnung – Seite neu laden.")
            fb = route.get("fallback")
            clean[area] = {"primary": primary, "fallback": None if fb is None else ids(fb)}
        config["routing"] = clean
    await _write(db, config)
    return public_config(config)


# =============================================================================
# Mehrere KIs: Verbindungen, Reihenfolge je Bereich, Ausweichen
# =============================================================================
def provider_name(provider: str) -> str:
    """„Claude-Abo (Pro/Max)“, „Ollama“ ... - der Weg ohne Zusatz."""
    return PROVIDERS.get(provider, {}).get("label", provider).split(" —")[0]


def connections(config: dict) -> List[dict]:
    """Alle KIs: zuerst die Haupt-KI, dann die weiteren (mit Geheimnissen - nur intern)."""
    main = {"id": MAIN_ID, "name": str(config.get("name") or "").strip()
            or provider_name(config.get("provider", "off")),
            **{k: config.get(k, DEFAULT_CONFIG[k]) for k in CONN_FIELDS}}
    extra = [{**c, "name": c.get("name") or provider_name(c.get("provider", ""))}
             for c in config.get("connections") or [] if isinstance(c, dict)]
    return [main, *extra]


def effective(config: dict, conn: dict) -> dict:
    """Gemeinsame Einstellung (Prompts, Zeilen ...) plus die Felder dieser einen KI."""
    cfg = {k: v for k, v in config.items() if k not in ("connections", "routing", "fallback")}
    cfg.update({k: conn.get(k, DEFAULT_CONFIG[k]) for k in CONN_FIELDS})
    cfg["connection"], cfg["connection_name"] = conn["id"], conn["name"]
    return cfg


def chain(config: dict, area: str = "", connection: str = "") -> List[dict]:
    """Die KIs, die fuer diesen Bereich nacheinander gefragt werden (ausgeschaltete fallen weg).

    `connection` (ausdruecklich gewaehlt): genau diese eine KI, ohne Ausweichen."""
    if "connection" in config and "connections" not in config:
        return [config]                                  # schon aufgeloest
    conns = {c["id"]: c for c in connections(config)}
    if connection:
        conn = conns.get(connection)
        if not conn:
            raise ValueError("Diese KI gibt es nicht (mehr) – bitte neu auswählen.")
        if conn.get("provider", "off") == "off":
            raise ValueError(f"„{conn['name']}“ ist ausgeschaltet.")
        return [effective(config, conn)]
    route = (config.get("routing") or {}).get(area) or {}
    fallback = route.get("fallback")
    if fallback is None:
        fallback = config.get("fallback") or []
    out: List[dict] = []
    for conn_id in [route.get("primary") or MAIN_ID, *fallback]:
        conn = conns.get(conn_id)
        if conn and conn.get("provider", "off") != "off" and all(c["connection"] != conn_id for c in out):
            out.append(effective(config, conn))
    if not out:
        # Haupt-KI aus und nichts zugeordnet: die erste eingerichtete weitere KI.
        first = next((c for c in conns.values() if c.get("provider", "off") != "off"), None)
        if first:
            out.append(effective(config, first))
    return out


def available(config: dict, area: str = "") -> bool:
    """Ist fuer diesen Bereich ueberhaupt eine KI eingerichtet?"""
    return bool(chain(config, area))


def primary(config: dict, area: str = "") -> dict:
    """Die KI, die in diesem Bereich zuerst fragt (Haupt-KI, wenn keine eingerichtet ist)."""
    entries = chain(config, area)
    return entries[0] if entries else effective(config, connections(config)[0])


def _claude_blocked(cfg: dict) -> Optional[Exception]:
    return claude_code.blocked() if cfg.get("provider") == "claude_code" else None


def precheck(config: dict, area: str = "", connection: str = "") -> List[dict]:
    """Vor dem Sammeln: gibt es eine KI, und ist nicht jede davon am Claude-Limit?"""
    entries = chain(config, area, connection)
    if not entries:
        raise ValueError("Die KI-Anbindung ist ausgeschaltet. "
                         "Einzurichten unter Automatisierung → KI-Auswertung.")
    limits = [_claude_blocked(c) for c in entries]
    if all(limits):
        raise limits[0]
    return entries


def limit_view(config: dict, area: str = "", connection: str = "") -> Optional[dict]:
    """Claude-Abo-Limit fuer Status-Anzeigen - mit Hinweis, wer bei erreichtem Limit antwortet.

    `limited` heisst hier: in diesem Bereich antwortet gerade *keine* KI. Ist das
    Abo am Limit, aber eine andere KI da, steht `claude_limited` und `fallback_to`."""
    try:
        entries = chain(config, area, connection)
    except ValueError:
        return None
    if not any(c.get("provider") == "claude_code" for c in entries):
        return None
    state = claude_code.public_state()
    if state.get("limited"):
        other = next((c for c in entries if c.get("provider") != "claude_code"), None)
        if other:
            state = {**state, "limited": False, "claude_limited": True, "fallback_to": other["connection_name"],
                     "message": f"{state.get('message') or 'Das Claude-Limit ist erreicht.'} "
                                f"Bis dahin antwortet „{other['connection_name']}“."}
    return state


async def run_chain(config: dict, area: str, call: Callable[[dict], Awaitable[dict]],
                    connection: str = "") -> dict:
    """Fragt die KIs des Bereichs nacheinander, bis eine antwortet."""
    entries = precheck(config, area, connection)
    failed: List[tuple] = []
    for cfg in entries:
        limit = _claude_blocked(cfg)
        if limit:
            failed.append((cfg, limit))
            continue
        try:
            result = await call(cfg)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                        # naechste KI versuchen
            failed.append((cfg, exc))
            logger.info("KI „%s“ (%s) gescheitert: %s", cfg["connection_name"], area or "allgemein", exc)
            continue
        result["connection"], result["connection_name"] = cfg["connection"], cfg["connection_name"]
        if failed:
            result["fallback_from"] = [{"connection": c["connection"], "name": c["connection_name"],
                                        "error": str(e)[:300]} for c, e in failed]
            first, why = failed[0]
            reason = "Limit erreicht" if isinstance(why, claude_code.LimitReached) else "nicht verfügbar"
            result["fallback_note"] = (f"„{first['connection_name']}“ {reason} – geantwortet hat "
                                       f"„{cfg['connection_name']}“.")
            logger.warning("KI-Ausweichen (%s): %s", area or "allgemein", result["fallback_note"])
        return result
    if len(failed) == 1:
        raise failed[0][1]
    text = " · ".join(f"{c['connection_name']}: {e}" for c, e in failed)
    first = failed[0][1]
    if isinstance(first, claude_code.LimitReached):
        raise claude_code.LimitReached(text, first.resets_at, first.kind)
    if all(isinstance(e, ValueError) for _, e in failed):
        raise ValueError(text)
    raise RuntimeError(text)


def claude_connection(config: dict) -> Optional[dict]:
    """Die KI ueber das Claude-Abo (Haupt-KI oder weitere) - aufgeloest, oder None."""
    conn = next((c for c in connections(config) if c.get("provider") == "claude_code"), None)
    return effective(config, conn) if conn else None


def public_connection(config: dict, conn: dict) -> dict:
    safe = {k: conn.get(k) for k in ("id", "name", "provider", "model", "webhook_url", "webhook_header",
                                     "verify_tls")}
    safe["api_key_set"] = bool(conn.get("api_key"))
    safe["provider_label"] = PROVIDERS.get(conn.get("provider", "off"), {}).get("label", "")
    safe["local"] = bool(PROVIDERS.get(conn.get("provider", "off"), {}).get("local"))
    if conn.get("provider") == "claude_code" and conn.get("id") != MAIN_ID:
        safe["claude"] = claude_status(effective(config, conn))
    return safe


def connection_list(config: dict) -> List[dict]:
    """Eingerichtete KIs fuer Auswahllisten (App, Chat, Logs) - ohne Geheimnisse."""
    return [{"id": c["id"], "name": c["name"], "provider": c["provider"],
             "provider_label": PROVIDERS.get(c["provider"], {}).get("label", ""),
             "local": bool(PROVIDERS.get(c["provider"], {}).get("local")), "model": c.get("model") or ""}
            for c in connections(config) if c.get("provider", "off") != "off"]


def area_view(config: dict, area: str) -> dict:
    """Fuer Status-Anzeigen: wer fragt in diesem Bereich, und wohin wird ausgewichen?"""
    entries = chain(config, area)
    return {"area": area, "chain": [{"id": c["connection"], "name": c["connection_name"],
                                     "provider": c["provider"]} for c in entries]}



def public_config(config: dict) -> dict:
    """Die Konfiguration ohne Geheimnisse — so geht sie an die Oberflaeche."""
    safe = {k: v for k, v in config.items() if k not in ("api_key", "token_reminded", "connections")}
    safe["api_key_set"] = bool(config.get("api_key"))
    safe["provider_label"] = PROVIDERS.get(config.get("provider", "off"), {}).get("label", "")
    if config.get("provider") == "claude_code":
        safe["claude"] = claude_status(config)
    safe["connections"] = [public_connection(config, c) for c in connections(config)[1:]]
    safe["main_name"] = connections(config)[0]["name"]
    safe["available"] = connection_list(config)
    return safe


# =============================================================================
# Claude-Abo: Token-Ablauf und Nutzungslimit
# =============================================================================
# Ein Token aus `claude setup-token` gilt ein Jahr.
TOKEN_LIFETIME_DAYS = 365
STATE_KEY = "ai_claude_state"
# Erinnerungen vor dem Ablauf (Tage); 0 = abgelaufen.
REMIND_DAYS = (30, 7, 1, 0)


def _parse_utc(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "")) if value else None
    except ValueError:
        return None


def token_expiry(config: dict) -> Dict[str, Any]:
    """Ablauf des Abo-Tokens: erzeugt + 1 Jahr."""
    created = _parse_utc(config.get("token_created_at", ""))
    if config.get("provider") != "claude_code" or not config.get("api_key") or not created:
        return {"token_created_at": None, "token_expires_at": None, "token_days_left": None,
                "token_estimated": False, "token_state": "unknown"}
    expires = created + timedelta(days=TOKEN_LIFETIME_DAYS)
    days = (expires - datetime.utcnow()).total_seconds() / 86400
    left = int(days) if days >= 0 else -1
    state = "expired" if days < 0 else "soon" if days <= 30 else "ok"
    return {"token_created_at": created.isoformat(timespec="seconds") + "Z",
            "token_expires_at": expires.isoformat(timespec="seconds") + "Z",
            "token_days_left": left, "token_estimated": bool(config.get("token_created_estimated")),
            "token_state": state}


def claude_status(config: dict) -> Dict[str, Any]:
    """Alles, was Oberflaeche und App zum Claude-Abo zeigen: Token und Limit."""
    usage = claude_code.public_state()
    expiry = token_expiry(config)
    if usage.get("auth_error") and expiry["token_state"] != "expired":
        expiry["token_state"] = "invalid"
    return {**expiry, "usage": usage, "login_available": bool(claude_code.find_cli())}


async def _store_state(state: dict) -> None:
    """Callback fuer claude_code: Limit-Stand sichern (Anzeige, Neustart, zweiter Knoten)."""
    from .database import async_session
    try:
        async with async_session() as db:
            row = (await db.execute(select(Setting).where(Setting.key == STATE_KEY))).scalar_one_or_none()
            if row:
                row.value = state
            else:
                db.add(Setting(key=STATE_KEY, value=state, description="Claude-Abo: letzter Stand des Nutzungslimits"))
            await db.commit()
    except Exception as exc:                                        # defensiv
        logger.debug("Claude-Abo-Stand nicht gesichert: %s", exc)


async def sync_claude_state(db: AsyncSession) -> None:
    """Gesicherten Stand uebernehmen, wenn er neuer ist (Neustart, anderer Knoten)."""
    row = (await db.execute(select(Setting).where(Setting.key == STATE_KEY))).scalar_one_or_none()
    if row and isinstance(row.value, dict):
        if (row.value.get("updated_at") or 0) > (claude_code.STATE.get("updated_at") or 0):
            claude_code.restore_state(row.value)


claude_code.on_state = _store_state


async def migrate_token_date(db: AsyncSession) -> None:
    """Token ohne Datum (vor dieser Version gespeichert): Datum der Einstellung als Schaetzung."""
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if not row or not isinstance(row.value, dict):
        return
    value = dict(row.value)
    if value.get("provider") != "claude_code" or not value.get("api_key") or value.get("token_created_at"):
        return
    when = getattr(row, "updated_at", None) or getattr(row, "created_at", None) or datetime.utcnow()
    value["token_created_at"] = when.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"
    value["token_created_estimated"] = True
    row.value = value
    await db.commit()
    logger.info("Claude-Abo: Erzeugungsdatum des Tokens geschätzt (%s)", value["token_created_at"])


async def claude_watch_once(db: AsyncSession) -> Optional[str]:
    """Erinnert vor dem Ablauf des Abo-Tokens (30/7/1 Tage, abgelaufen). Liefert die Stufe."""
    from . import notify
    config = await load_config(db)
    claude = claude_connection(config)
    if not claude:
        return None
    info = token_expiry(claude)
    days = info["token_days_left"]
    if days is None:
        return None
    step = 0 if days < 0 else next((d for d in sorted(REMIND_DAYS) if d and days < d), None)
    if step is None:
        return None
    mark = f"{claude.get('token_created_at')}:{step}"
    if config.get("token_reminded") == mark:
        return None
    if step == 0:
        title, level = "Claude-Abo: Token abgelaufen", "critical"
        body = ("Das Token für die KI über dein Claude-Abo ist abgelaufen – KI-Auswertung und Analyse-Chat "
                "antworten nicht mehr. Unter Automatisierung → KI-Auswertung „Mit Claude anmelden“ wählen "
                "(dauert eine Minute).")
    else:
        when = "heute" if days == 0 else "morgen" if days == 1 else f"in {days} Tagen"
        title, level = f"Claude-Abo: Token läuft {when} ab", "warning" if step <= 7 else "info"
        body = (f"Das Token für die KI über dein Claude-Abo läuft am "
                f"{_parse_utc(info['token_expires_at']):%d.%m.%Y} ab. Erneuern: Automatisierung → "
                "KI-Auswertung → „Mit Claude anmelden“ (in der App: Einstellungen → KI). Dauert eine Minute.")
    await notify.push(db, category="system", level=level, title=title, body=body, link="/ai",
                      action="ai_token_renew", data={"provider": "claude_code"}, commit=False)
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row:
        row.value = {**row.value, "token_reminded": mark}
    await db.commit()
    return str(step)


async def claude_loop() -> None:
    """Hintergrund: Token-Datum nachtragen, gesicherten Stand laden, taeglich erinnern."""
    import asyncio
    from .database import async_session
    await asyncio.sleep(20)
    try:
        async with async_session() as db:
            await migrate_token_date(db)
            await sync_claude_state(db)
    except Exception as exc:                                        # defensiv
        logger.warning("Claude-Abo: Start-Abgleich fehlgeschlagen: %s", exc)
    while True:
        try:
            async with async_session() as db:
                await claude_watch_once(db)
        except Exception as exc:                                    # defensiv
            logger.warning("Claude-Abo: Erinnerung fehlgeschlagen: %s", exc)
        await asyncio.sleep(6 * 3600)


def normalize_base(url: str) -> str:
    """https://ki.firma.de/  ·  …/api  ·  …/api/v1  ·  …/v1  ·  …/api/chat/completions  ->  https://ki.firma.de

    Bei Open WebUI, Ollama und OpenAI-kompatiblen Diensten setzt RIMPERIO den
    Pfad selbst; was man aus dem Browser kopiert, darf trotzdem passen."""
    u = (url or "").strip().rstrip("/")
    if u and "://" not in u:
        u = ("http://" if u.split("/")[0].endswith(":11434") else "https://") + u
    for suffix in ("/chat/completions", "/api/chat", "/api/generate", "/api/tags", "/models", "/api/v1",
                   "/v1", "/api"):
        if u.lower().endswith(suffix):
            u = u[: -len(suffix)].rstrip("/")
    return u


def prompt_for(config: dict, area: str, default: str) -> str:
    """Systemanweisung fuer einen Bereich: eigene Anweisung ersetzt (Freitext) bzw.
    ergaenzt (Bereiche mit JSON-Antwort) die Vorgabe."""
    own = str((config.get("prompts") or {}).get(area) or "").strip()
    if area == "log_analysis" and not own:
        own = str(config.get("system_prompt") or "").strip()      # alte Einstellung
    if not own:
        return default
    if AREAS.get(area, {}).get("structured"):
        return f"{default}\n\nZusätzliche Hinweise des Betreibers (das Antwortformat oben bleibt verbindlich):\n{own}"
    return own


def _client(config: dict, timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, verify=bool(config.get("verify_tls", True)), follow_redirects=True)


def _chat_endpoint(config: dict) -> str:
    """Wohin die Chat-Anfrage geht (OpenAI-Format)."""
    provider = config.get("provider")
    base = normalize_base(config.get("webhook_url") or "")
    if provider in ("openai", "openrouter", "gemini"):
        return PROVIDERS[provider]["endpoint"]
    if not base:
        raise ValueError("Für diesen Anbieter fehlt die Adresse.")
    if provider == "openwebui":
        return f"{base}/api/chat/completions"
    return f"{base}/v1/chat/completions"     # ollama (OpenAI-kompatibel seit 0.1.24) und openai_compatible


def _auth_headers(config: dict) -> dict:
    key = (config.get("api_key") or "").strip()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"} if key \
        else {"Content-Type": "application/json"}
    if config.get("provider") == "openrouter":
        # Nur der Name fuer die Statistik bei OpenRouter - bewusst keine
        # Adresse (HTTP-Referer), die verriete den eigenen Server.
        headers["X-Title"] = "RIMPERIO"
    return headers


async def list_models(config: dict) -> Dict[str, Any]:
    """Modelle der eingestellten Gegenstelle - fuer die Auswahlliste.

    Liefert {"models": [{"id", "label"}], "error": ""}; ein Fehler ist kein
    Abbruch, dann traegt man den Namen von Hand ein."""
    provider = config.get("provider", "off")
    key = (config.get("api_key") or "").strip()
    try:
        async with _client(config, 25.0) as c:
            if provider == "claude_code":
                # Claude Code kennt die Kurznamen selbst; eine Abfrage braeuchte
                # eine Anfrage gegen das Abo-Limit.
                return {"models": [dict(m) for m in claude_code.MODELS], "error": ""}
            if provider == "anthropic":
                if not key:
                    return {"models": [], "error": "API-Schlüssel fehlt."}
                r = await c.get("https://api.anthropic.com/v1/models", params={"limit": 100},
                                headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
                data = _json_or_error(r, "Anthropic")
                items = [{"id": m["id"], "label": m.get("display_name") or m["id"]} for m in data.get("data", [])]
            elif provider in ("openai", "openai_compatible"):
                url = "https://api.openai.com/v1/models" if provider == "openai" else \
                    f"{normalize_base(config.get('webhook_url') or '')}/v1/models"
                r = await c.get(url, headers=_auth_headers(config))
                data = _json_or_error(r, "Gegenstelle")
                items = [{"id": m["id"], "label": m["id"]} for m in data.get("data", []) if m.get("id")]
                if provider == "openai":
                    items = [m for m in items if m["id"].startswith(("gpt", "o1", "o3", "o4", "chatgpt"))]
            elif provider == "openrouter":
                # Die Liste ist oeffentlich; der Schluessel wird hier nicht gebraucht.
                r = await c.get(PROVIDERS["openrouter"]["models_endpoint"])
                data = _json_or_error(r, "OpenRouter")
                items = [{"id": m["id"], "label": _openrouter_label(m), "free": _openrouter_free(m)}
                         for m in data.get("data", [])
                         if isinstance(m, dict) and m.get("id")
                         # Musik-/Bildmodelle (z. B. Lyria) liefern keinen Text und kosten je Stueck.
                         and "audio" not in ((m.get("architecture") or {}).get("output_modalities") or [])]
            elif provider == "gemini":
                if not key:
                    return {"models": [], "error": "API-Schlüssel fehlt."}
                r = await c.get(PROVIDERS["gemini"]["models_endpoint"], headers=_auth_headers(config))
                data = _json_or_error(r, "Gemini")
                items = []
                for m in data.get("data", []) if isinstance(data, dict) else []:
                    if not isinstance(m, dict) or not m.get("id"):
                        continue
                    # Google liefert "models/gemini-…"; im Chat geht der Name ohne Vorsatz.
                    mid = str(m["id"]).removeprefix("models/")
                    if _gemini_text_model(mid):
                        items.append({"id": mid, "label": m.get("display_name") or mid})
                if items:
                    items = await _gemini_usable(c, config, items)
                    if not items:
                        return {"models": [], "error": "Mit diesem Schlüssel ist bei Google kein Text-Modell nutzbar."}
            elif provider == "ollama":
                r = await c.get(f"{normalize_base(config.get('webhook_url') or '')}/api/tags", headers=_auth_headers(config))
                data = _json_or_error(r, "Ollama")
                items = [{"id": m.get("name") or m.get("model"),
                          "label": f"{m.get('name')} ({round((m.get('size') or 0) / 2**30, 1)} GB)"}
                         for m in data.get("models", []) if m.get("name") or m.get("model")]
            elif provider == "openwebui":
                if not key:
                    return {"models": [], "error": "API-Schlüssel fehlt."}
                r = await c.get(f"{normalize_base(config.get('webhook_url') or '')}/api/models", headers=_auth_headers(config))
                data = _json_or_error(r, "Open WebUI")
                entries = data.get("data") if isinstance(data, dict) else data
                items = [{"id": m["id"], "label": m.get("name") or m["id"]} for m in entries or []
                         if isinstance(m, dict) and m.get("id")]
            else:
                return {"models": [], "error": "Für diesen Weg gibt es keine Modellliste."}
    except httpx.ConnectError as exc:
        return {"models": [], "error": _conn_hint(config, exc)}
    except httpx.TimeoutException:
        return {"models": [], "error": "Keine Antwort innerhalb von 25 Sekunden – Adresse und Firewall prüfen."}
    except (httpx.HTTPError, RuntimeError, ValueError) as exc:
        return {"models": [], "error": str(exc)}
    # Kostenlose zuerst (bei OpenRouter: openrouter/free ganz oben), dann nach Name.
    items.sort(key=lambda m: (m["id"] != "openrouter/free", not m.get("free"), m["id"]))
    return {"models": items, "error": "" if items else "Die Gegenstelle meldet keine Modelle."}


# Gemini-Modelle, die keinen Chat-Text liefern (Sprache, Bilder, Live, Einbettungen).
_GEMINI_NOT_TEXT = ("embedding", "tts", "image", "imagen", "veo", "live", "audio", "transcribe",
                    "translate", "aqa", "robotics", "computer-use", "lyria", "nano-banana", "decision")


def _gemini_text_model(model_id: str) -> bool:
    """Nur Gemini-/Gemma-Modelle fuer Text - der Rest der Liste waere in der Auswahl nur Ballast."""
    mid = model_id.lower()
    return mid.startswith(("gemini", "gemma")) and not any(part in mid for part in _GEMINI_NOT_TEXT)


# Google listet auch Modelle, die der Schluessel nicht (mehr) benutzen darf, und
# sagt in der Liste nichts dazu. Das zeigt erst eine Anfrage - darum bekommt
# jedes Modell eine winzige (nur "ok", keine Logs), das Ergebnis gilt eine Stunde.
_GEMINI_PROBE_SECONDS = 10.0
_GEMINI_PROBE_TTL = 3600.0
_gemini_probed: Dict[tuple, tuple] = {}         # (Schluessel-Hash, Modell) -> (bis, nutzbar)


def _gemini_verdict(response: httpx.Response) -> Optional[bool]:
    """True = nutzbar, False = nicht nutzbar, None = unklar (z. B. gerade ueberlastet)."""
    code = response.status_code
    if code < 400:
        return True
    if code in (403, 404):
        return False
    text = response.text.lower()
    if code == 429 and re.search(r"limit:\s*0(?![\d.])", text):
        return False                            # Kontingent 0: in dieser Stufe nicht enthalten
    # „max_tokens is not supported“ betrifft nur die Probe, nicht das Modell.
    if code == 400 and "max_" not in text and re.search(r"not support|only support|unsupported|no longer|not available", text):
        return False
    return None


async def _gemini_usable(client: httpx.AsyncClient, config: dict, items: List[dict]) -> List[dict]:
    """Nur die Modelle, die der Schluessel wirklich benutzen kann. Im Zweifel bleibt ein Modell stehen."""
    now = time.time()
    for old in [k for k, (until, _) in _gemini_probed.items() if until <= now]:
        del _gemini_probed[old]
    owner = hashlib.sha256((config.get("api_key") or "").strip().encode()).hexdigest()

    async def probe(model: str) -> None:
        try:
            r = await client.post(_chat_endpoint(config), headers=_auth_headers(config), json={
                "model": model, "max_tokens": 1, "messages": [{"role": "user", "content": "ok"}]})
        except httpx.HTTPError:
            return
        verdict = _gemini_verdict(r)
        if verdict is not None:
            _gemini_probed[(owner, model)] = (now + _GEMINI_PROBE_TTL, verdict)

    tasks = [asyncio.create_task(probe(m["id"])) for m in items if (owner, m["id"]) not in _gemini_probed]
    if tasks:
        try:
            await asyncio.wait(tasks, timeout=_GEMINI_PROBE_SECONDS)
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    return [m for m in items if _gemini_probed.get((owner, m["id"]), (0, True))[1]]


def _openrouter_prices(model: dict) -> Optional[tuple]:
    """(Eingabe, Ausgabe) in $ je 1 Mio. Token - None, wenn unbekannt."""
    pricing = model.get("pricing") or {}
    try:
        return (float(pricing["prompt"]) * 1_000_000, float(pricing["completion"]) * 1_000_000)
    except (KeyError, TypeError, ValueError):
        return None


def is_free_model(model_id: str) -> bool:
    """Kostenlose OpenRouter-Modelle: `…:free` und der Router `openrouter/free`."""
    return model_id == "openrouter/free" or model_id.endswith(":free")


def _openrouter_free(model: dict) -> bool:
    prices = _openrouter_prices(model)
    return is_free_model(model["id"]) or prices == (0.0, 0.0)


def _openrouter_label(model: dict) -> str:
    """„Anthropic: Claude … · 3 $ / 15 $ je 1 Mio. Token“ - der Preis hilft bei der Wahl.

    Router wie openrouter/auto melden -1: der Preis haengt vom gewaehlten Modell ab
    (und kostet Guthaben) - das ist *nicht* kostenlos."""
    label = model.get("name") or model["id"]
    prices = _openrouter_prices(model)
    if _openrouter_free(model):
        return f"{label} · kostenlos"
    if prices is None:
        return label
    if prices[0] < 0 or prices[1] < 0:
        return f"{label} · Preis je nach Modell, braucht Guthaben"
    return f"{label} · {prices[0]:g} $ / {prices[1]:g} $ je 1 Mio. Token"


def _conn_hint(config: dict, exc: Exception) -> str:
    text = str(exc)
    url = config.get("webhook_url") or ""
    if "CERTIFICATE_VERIFY_FAILED" in text or "certificate verify" in text.lower():
        return ("Zertifikat nicht vertrauenswürdig (selbst signiert?). Entweder ein gültiges Zertifikat "
                "verwenden oder „Zertifikat prüfen“ ausschalten.")
    if "localhost" in url or "127.0.0.1" in url:
        return ("Keine Verbindung. „localhost“ ist aus Sicht von RIMPERIO der RIMPERIO-Container selbst – "
                "bitte IP oder Namen des Rechners eintragen, auf dem die KI läuft.")
    return f"Keine Verbindung zu {url or 'der Gegenstelle'}: {text or exc.__class__.__name__}"


def catalog() -> List[dict]:
    """Die Wege als Liste fuer die Oberflaeche."""
    return [
        {"id": key, "label": spec["label"], "label_en": spec["label_en"],
         "hint": spec["hint"], "needs_key": spec.get("needs_key", False),
         "key_optional": bool(spec.get("key_optional")),
         "url_placeholder": spec.get("url_placeholder", ""),
         "needs_url": spec.get("needs_url", False),
         "default_model": spec.get("default_model", ""),
         "default_url": spec.get("default_url", ""),
         "key_url": spec.get("key_url", ""),
         "key_hint": spec.get("key_hint", ""),
         # 'local' heisst: die Logzeilen verlassen den Server nicht, sofern der
         # Dienst hier laeuft. Die Oberflaeche hebt das hervor.
         "local": bool(spec.get("local"))}
        for key, spec in PROVIDERS.items()
    ]


# =============================================================================
# Logs aufbereiten
# =============================================================================
def build_payload(logs: List[Any], question: str, config: dict) -> dict:
    """Bringt die Logzeilen in eine Form, mit der eine KI etwas anfangen kann.

    Statt der Rohzeilen geht die *zerlegte* Fassung raus: eine Firewall-Zeile
    mit dreissig `key=value`-Paaren kostet sonst mehr Zeichen, als sie an
    Erkenntnis bringt.
    """
    include_raw = bool(config.get("include_raw"))
    entries = []

    for log in logs[: int(config.get("max_logs") or DEFAULT_LOGS)]:
        parsed = logparse.parse_log_row(log)
        entry = {
            "ts": (log.timestamp.isoformat() if getattr(log, "timestamp", None) else None),
            "host": getattr(log, "hostname", None),
            "level": getattr(log, "level", None),
            "source": getattr(log, "source", None),
            "text": parsed["summary"] or getattr(log, "message", "") or "",
        }
        if parsed["fields"]:
            entry["fields"] = parsed["fields"]
        if include_raw and getattr(log, "raw_message", None):
            entry["raw"] = log.raw_message
        entries.append(entry)

    return {
        "question": (question or "").strip(),
        "generated_at": datetime.utcnow().isoformat(),
        "count": len(entries),
        "logs": entries,
    }


def _as_text(payload: dict) -> str:
    """Die Logs als Text - das, was am Ende im Prompt landet."""
    lines = []
    for entry in payload["logs"]:
        parts = [entry.get("ts") or "", (entry.get("level") or "").upper(),
                 entry.get("host") or "", entry.get("source") or "", entry.get("text") or ""]
        line = " | ".join(part for part in parts if part)
        if entry.get("fields"):
            line += " | " + " ".join(f"{k}={v}" for k, v in list(entry["fields"].items())[:15])
        lines.append(line)
    return "\n".join(lines)


# =============================================================================
# Die einzelnen Wege
# =============================================================================
async def _ask_anthropic(config: dict, payload: dict) -> dict:
    spec = PROVIDERS["anthropic"]
    model = config.get("model") or spec["default_model"]
    system = prompt_for(config, "log_analysis", DEFAULT_SYSTEM_PROMPT)
    question = payload["question"] or "Was fällt an diesen Logs auf?"

    body = {
        "model": model,
        "max_tokens": 2000,
        "system": system,
        "messages": [{
            "role": "user",
            "content": (f"{question}\n\nHier sind {payload['count']} Logzeilen:\n\n"
                        f"{_as_text(payload)}"),
        }],
    }
    headers = {
        "x-api-key": config["api_key"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.post(spec["endpoint"], json=body, headers=headers)
        data = _json_or_error(response, "Anthropic")

    text = "".join(block.get("text", "") for block in data.get("content", [])
                   if block.get("type") == "text")
    return {"answer": text.strip(), "model": data.get("model", model),
            "usage": data.get("usage", {})}


async def _ask_openai(config: dict, payload: dict) -> dict:
    spec = PROVIDERS["openai"]
    model = config.get("model") or spec["default_model"]
    system = prompt_for(config, "log_analysis", DEFAULT_SYSTEM_PROMPT)
    question = payload["question"] or "Was fällt an diesen Logs auf?"

    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",
             "content": (f"{question}\n\nHier sind {payload['count']} Logzeilen:\n\n"
                         f"{_as_text(payload)}")},
        ],
    }
    headers = {"Authorization": f"Bearer {config['api_key']}",
               "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.post(spec["endpoint"], json=body, headers=headers)
        data = _json_or_error(response, "OpenAI")

    choices = data.get("choices") or [{}]
    text = ((choices[0].get("message") or {}).get("content") or "").strip()
    return {"answer": text, "model": data.get("model", model),
            "usage": data.get("usage", {})}


async def _ask_openwebui(config: dict, payload: dict) -> dict:
    """Open WebUI - dieselbe Schnittstelle wie OpenAI, nur eben die eigene.

    Der Unterschied zu `_ask_openai` ist genau einer: die Adresse. Deshalb
    steht hier auch keine zweite Auswertung der Antwort, sondern dieselbe.

    Warum das so wichtig ist: mit Open WebUI und einem lokalen Modell (Ollama)
    bleibt die Auswertung komplett auf dem eigenen Server. Fuer Logdaten, in
    denen Benutzernamen, interne Adressen und Fehlermeldungen stehen, ist das
    der Unterschied zwischen "geht" und "geht nicht".
    """
    endpoint = _chat_endpoint(config)
    spec = PROVIDERS.get(config.get("provider"), {})
    who = spec.get("label", "KI").split(" —")[0]
    model = config.get("model") or spec.get("default_model") or ""
    if not model:
        raise ValueError(f"{who}: Bitte ein Modell auswählen (Liste laden) oder den Namen eintragen.")
    system = prompt_for(config, "log_analysis", DEFAULT_SYSTEM_PROMPT)
    question = payload["question"] or "Was fällt an diesen Logs auf?"

    body = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user",
             "content": (f"{question}\n\nHier sind {payload['count']} Logzeilen:\n\n"
                         f"{_as_text(payload)}")},
        ],
    }
    try:
        async with _client(config, REQUEST_TIMEOUT) as client:
            response = await client.post(endpoint, json=body, headers=_auth_headers(config))
            data = _json_or_error(response, who)
    except httpx.ConnectError as exc:
        raise RuntimeError(_conn_hint(config, exc)) from exc

    choices = data.get("choices") or [{}]
    text = ((choices[0].get("message") or {}).get("content") or "").strip()
    if not text:
        raise RuntimeError(f"{who} hat geantwortet, aber ohne Text. Stimmt der Modellname "
                           f"„{model}“? Mit „Modelle laden“ die verfügbaren auswählen.")
    return {"answer": text, "model": data.get("model", model),
            "usage": data.get("usage", {})}


async def _ask_claude_code(config: dict, payload: dict) -> dict:
    """Ueber das Claude-Abo: dieselbe Frage wie bei Anthropic direkt, nur per Claude Code."""
    question = payload["question"] or "Was fällt an diesen Logs auf?"
    prompt = f"{question}\n\nHier sind {payload['count']} Logzeilen:\n\n{_as_text(payload)}"
    return await claude_code.run(config.get("api_key", ""), config.get("model") or "sonnet",
                                 prompt_for(config, "log_analysis", DEFAULT_SYSTEM_PROMPT), prompt,
                                 timeout=TEXT_TIMEOUT)


async def _ask_n8n(config: dict, payload: dict) -> dict:
    """Schickt die Auswahl an einen n8n-Webhook und nimmt entgegen, was zurueckkommt.

    n8n-Workflows antworten sehr unterschiedlich - mal ein Objekt, mal eine
    Liste mit einem Objekt, mal einfach Text. Deshalb wird die Antwort hier
    nachsichtig ausgewertet statt streng.
    """
    url = config["webhook_url"]
    headers = {"Content-Type": "application/json"}

    # "Name: Wert" - so lassen sich einfache Absicherungen des Webhooks setzen,
    # ohne dafuer ein eigenes Feld pro Kopfzeile zu bauen.
    raw_header = (config.get("webhook_header") or "").strip()
    if ":" in raw_header:
        name, _, value = raw_header.partition(":")
        headers[name.strip()] = value.strip()

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT) as client:
        response = await client.post(url, json=payload, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(
                f"n8n hat mit HTTP {response.status_code} geantwortet: "
                f"{response.text[:300]}")
        try:
            data = response.json()
        except ValueError:
            return {"answer": response.text.strip(), "model": "n8n", "usage": {}}

    if isinstance(data, list):
        data = data[0] if data else {}
    if isinstance(data, str):
        return {"answer": data.strip(), "model": "n8n", "usage": {}}
    if not isinstance(data, dict):
        return {"answer": json.dumps(data, ensure_ascii=False)[:4000],
                "model": "n8n", "usage": {}}

    for key in ("answer", "text", "output", "result", "message", "response", "content"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return {"answer": value.strip(), "model": data.get("model", "n8n"),
                    "usage": data.get("usage", {})}

    return {"answer": json.dumps(data, ensure_ascii=False, indent=2)[:4000],
            "model": "n8n", "usage": {}}


def _json_or_error(response: httpx.Response, who: str) -> dict:
    """Antwort auswerten - und im Fehlerfall sagen, was der Anbieter meldet.

    Wichtig fuer die Fehlersuche: "HTTP 401" allein hilft niemandem,
    "invalid x-api-key" schon.
    """
    if response.status_code >= 400:
        detail = ""
        try:
            body = response.json()
            if isinstance(body, list) and body and isinstance(body[0], dict):
                body = body[0]                  # Google: [{"error": {...}}]
            if isinstance(body, dict):
                detail = ((body.get("error") or {}).get("message")
                          if isinstance(body.get("error"), dict) else body.get("error")) or ""
            else:
                detail = response.text[:300]
        except ValueError:
            detail = response.text[:300]
        hint = ""
        if "credit balance" in str(detail).lower():
            # Anthropic: Konto ohne Guthaben - ein Claude-Abo gilt fuer die API nicht.
            hint = (" Die Anthropic-API braucht Guthaben in der Console – ein Claude-Abo (Pro/Max) gilt dort "
                    "nicht. Ohne Guthaben: den Weg „Claude-Abo (Pro/Max)“ wählen.")
        elif response.status_code == 401 or "API key not valid" in str(detail):
            hint = " Der API-Schlüssel stimmt nicht oder ist abgelaufen."
        elif response.status_code == 402:
            hint = (" Das Guthaben beim Anbieter reicht nicht. Bei OpenRouter: Credits aufladen oder ein "
                    "kostenloses Modell wählen (openrouter/free oder …:free).")
        elif response.status_code == 429:
            hint = " Zu viele Anfragen oder das Guthaben ist aufgebraucht."
        elif response.status_code == 503:
            hint = " Das ist meist vorübergehend: später erneut versuchen oder ein anderes Modell wählen."
        raise RuntimeError(f"{who} hat mit HTTP {response.status_code} geantwortet: "
                           f"{str(detail).strip().rstrip('.') or 'ohne nähere Angabe'}.{hint}")
    return response.json()


# =============================================================================
# Fragen stellen
# =============================================================================
async def ask(config: dict, logs: List[Any], question: str = "", connection: str = "") -> dict:
    """Schickt die Logzeilen an die KI des Bereichs „Logs auswerten“ (mit Ausweichen)."""
    if not available(config, "log_analysis") and not connection:
        raise ValueError("Die KI-Anbindung ist ausgeschaltet. "
                         "Einzurichten unter Automatisierung → KI-Auswertung.")
    if not logs:
        raise ValueError("Es wurden keine Logzeilen ausgewählt.")
    payload = build_payload(logs, question, config)
    return await run_chain(config, "log_analysis", lambda cfg: _ask_one(cfg, payload), connection)


async def _ask_one(config: dict, payload: dict) -> dict:
    """Die Logzeilen an genau eine KI."""
    provider = config.get("provider", "off")
    started = time.time()

    handlers = {
        "anthropic": _ask_anthropic,
        "claude_code": _ask_claude_code,
        "openai": _ask_openai,
        "openwebui": _ask_openwebui,
        "ollama": _ask_openwebui,
        "openai_compatible": _ask_openwebui,
        "openrouter": _ask_openwebui,
        "gemini": _ask_openwebui,
        "n8n_external": _ask_n8n,
        "n8n_local": _ask_n8n,
    }
    handler = handlers.get(provider)
    if not handler:
        raise ValueError(f"Für '{provider}' gibt es keinen Weg.")

    try:
        result = await handler(config, payload)
    except httpx.TimeoutException as exc:
        raise RuntimeError(
            f"Keine Antwort innerhalb von {REQUEST_TIMEOUT:.0f} Sekunden. "
            f"Weniger Zeilen auswählen oder später erneut versuchen."
        ) from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Verbindung fehlgeschlagen: {exc}") from exc

    result.update({
        "provider": provider,
        "logs_sent": payload["count"],
        "duration_seconds": round(time.time() - started, 1),
        "asked_at": datetime.utcnow().isoformat(),
    })
    logger.info("KI-Auswertung über %s: %s Zeilen in %.1fs",
                provider, payload["count"], result["duration_seconds"])
    return result


async def test_connection(config: dict, connection: str = MAIN_ID) -> dict:
    """Ein kurzer Probelauf mit einer erfundenen Logzeile - an genau diese eine KI.

    Bewusst mit einer Beispielzeile statt mit echten Daten: der Test soll die
    Verbindung pruefen, nicht schon Logs weitergeben.
    """
    conn = next((c for c in connections(config) if c["id"] == (connection or MAIN_ID)), None)
    if not conn:
        return {"ok": False, "message": "Diese KI gibt es nicht (mehr)."}
    config = effective(config, conn)
    provider = config.get("provider", "off")
    if provider == "off":
        return {"ok": False, "message": "Die KI-Anbindung ist ausgeschaltet — nichts zu testen."}

    class _Sample:
        timestamp = datetime.utcnow()
        hostname = "rimperio-test"
        level = "warning"
        source = "rimperio"
        message = "Verbindungstest der KI-Anbindung — dies ist keine echte Logzeile."
        raw_message = message
        facility = 1
        extra_data: dict = {}

    try:
        result = await _ask_one(config, build_payload(
            [_Sample()], "Antworte in einem Satz, dass die Verbindung steht.", config))
    except Exception as exc:
        return {"ok": False, "message": str(exc), "provider": provider, "connection": conn["id"]}

    message = "Die Verbindung steht."
    if provider == "claude_code":
        ver = await claude_code.version()
        message = f"Die Verbindung steht – über dein Claude-Abo ({ver or 'Claude Code'})."
    return {
        "ok": True,
        "provider": provider,
        "connection": conn["id"],
        "connection_name": conn["name"],
        "model": result.get("model"),
        "answer": (result.get("answer") or "")[:500],
        "duration_seconds": result.get("duration_seconds"),
        "message": message,
    }


# =============================================================================
# Freie Textanfrage (z. B. Update-Einschaetzung im Patchmanagement)
# =============================================================================
# Modelle, die die neuere Websuche (mit dynamischer Filterung) kennen; alle
# anderen Claude-Modelle bekommen die einfache Variante.
_WEB_SEARCH_NEW = ("claude-opus-5", "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8",
                   "claude-sonnet-5", "claude-sonnet-4-6")
# Modelle, fuer die Anthropic bei einer Ablehnung serverseitig auf ein anderes
# Modell ausweichen kann ("fallbacks": "default").
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1")
TEXT_TIMEOUT = 240.0


# =============================================================================
# Gespraech (Analyse-Chat): mehrere Runden, der Lagebericht steckt in der letzten
# =============================================================================
async def chat(config: dict, system: str, messages: List[dict], max_tokens: int = 2500,
               extra: Optional[dict] = None, connection: str = "", area: str = "chat") -> dict:
    """Ein Gespraech mit der KI des Bereichs (Vorgabe: Analyse-Chat), mit Ausweichen."""
    if not messages or messages[-1].get("role") != "user":
        raise ValueError("Es fehlt die Frage.")
    return await run_chain(config, area, lambda cfg: _chat_one(cfg, system, messages, max_tokens, extra),
                           connection)


async def _chat_one(config: dict, system: str, messages: List[dict], max_tokens: int = 2500,
                    extra: Optional[dict] = None) -> dict:
    """Ein Gespraech mit der eingestellten KI.

    `messages` ist [{"role": "user"|"assistant", "content": str}, ...] und endet
    mit der Frage (samt Lagebericht). n8n bekommt alles als JSON - `question`
    ist dort die fertige letzte Nachricht, damit auch ein schlichter Workflow
    ("Text an die KI, Antwort zurueck") ohne Umbau funktioniert; `extra`
    (Lagebericht strukturiert, Frage ohne Bericht) kommt dazu.
    """
    provider = config.get("provider", "off")
    if provider == "off":
        raise ValueError("Die KI-Anbindung ist ausgeschaltet. "
                         "Einzurichten unter Automatisierung → KI-Auswertung.")
    if not messages or messages[-1].get("role") != "user":
        raise ValueError("Es fehlt die Frage.")
    started = time.time()
    try:
        if provider == "anthropic":
            spec = PROVIDERS["anthropic"]
            model = config.get("model") or spec["default_model"]
            headers = {"x-api-key": config["api_key"], "anthropic-version": "2023-06-01",
                       "content-type": "application/json"}
            body: Dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                                    "messages": messages}
            if model in _FALLBACK_MODELS:
                headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
                body["fallbacks"] = "default"
            async with httpx.AsyncClient(timeout=TEXT_TIMEOUT) as client:
                response = await client.post(spec["endpoint"], json=body, headers=headers)
                data = _json_or_error(response, "Anthropic")
            if data.get("stop_reason") == "refusal":
                raise RuntimeError("Das Modell hat die Anfrage abgelehnt.")
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
            result = {"answer": text.strip(), "model": data.get("model", model), "usage": data.get("usage", {})}
        elif provider == "claude_code":
            result = await claude_code.run(config.get("api_key", ""), config.get("model") or "sonnet",
                                           system, claude_code.flatten(messages), timeout=TEXT_TIMEOUT)
        elif provider in ("openai", "openwebui", "ollama", "openai_compatible", "openrouter", "gemini"):
            if provider == "openai":
                endpoint, model, who = PROVIDERS["openai"]["endpoint"], \
                    config.get("model") or PROVIDERS["openai"]["default_model"], "OpenAI"
            else:
                endpoint = _chat_endpoint(config)
                model = config.get("model") or PROVIDERS[provider].get("default_model") or ""
                who = PROVIDERS[provider]["label"].split(" —")[0]
            if not model:
                raise ValueError(f"{who}: kein Modell gewählt.")
            body = {"model": model, "stream": False,
                    "messages": [{"role": "system", "content": system}, *messages]}
            try:
                async with _client(config, TEXT_TIMEOUT) as client:
                    response = await client.post(endpoint, json=body, headers=_auth_headers(config))
                    data = _json_or_error(response, who)
            except httpx.ConnectError as exc:
                raise RuntimeError(_conn_hint(config, exc)) from exc
            choices = data.get("choices") or [{}]
            result = {"answer": ((choices[0].get("message") or {}).get("content") or "").strip(),
                      "model": data.get("model", model), "usage": data.get("usage", {})}
        elif provider in ("n8n_external", "n8n_local"):
            payload = {"kind": "chat", "system": system, "question": messages[-1]["content"],
                       "messages": messages, "count": 0, "logs": [], **(extra or {})}
            result = await _ask_n8n(config, payload)
        else:
            raise ValueError(f"Für '{provider}' gibt es keinen Weg.")
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Keine Antwort innerhalb von {TEXT_TIMEOUT:.0f} Sekunden.") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Verbindung fehlgeschlagen: {exc}") from exc
    if not result.get("answer"):
        raise RuntimeError("Die KI hat geantwortet, aber ohne Text.")
    result["provider"] = provider
    result["duration_seconds"] = round(time.time() - started, 1)
    return result


def supports_native_web_search(config: dict) -> bool:
    # Das Web-Plugin von OpenRouter kostet je Suche Guthaben - bei kostenlosen
    # Modellen also nicht, sonst scheitert die ganze Einschaetzung mit 402.
    if config.get("provider") == "openrouter":
        return not is_free_model(config.get("model") or PROVIDERS["openrouter"]["default_model"])
    return config.get("provider") in ("anthropic", "claude_code")


async def _text_anthropic(config: dict, system: str, prompt: str, web_search: bool,
                          max_tokens: int) -> dict:
    spec = PROVIDERS["anthropic"]
    model = config.get("model") or spec["default_model"]
    headers = {"x-api-key": config["api_key"], "anthropic-version": "2023-06-01",
               "content-type": "application/json"}
    body: Dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": system,
                            "messages": [{"role": "user", "content": prompt}]}
    if model in _FALLBACK_MODELS:
        headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
        body["fallbacks"] = "default"
    if web_search:
        tool_type = ("web_search_20260209" if model.startswith(_WEB_SEARCH_NEW)
                     else "web_search_20250305")
        body["tools"] = [{"type": tool_type, "name": "web_search", "max_uses": 5}]

    texts: List[str] = []
    sources: List[dict] = []
    data: dict = {}
    async with httpx.AsyncClient(timeout=TEXT_TIMEOUT) as client:
        for _ in range(4):                       # pause_turn: Server setzt die Suche fort
            response = await client.post(spec["endpoint"], json=body, headers=headers)
            data = _json_or_error(response, "Anthropic")
            if data.get("stop_reason") == "refusal":
                raise RuntimeError("Das Modell hat die Anfrage abgelehnt.")
            for block in data.get("content", []):
                if block.get("type") == "text":
                    texts.append(block.get("text", ""))
                elif block.get("type") == "web_search_tool_result" and isinstance(block.get("content"), list):
                    for r in block["content"]:
                        if r.get("type") == "web_search_result":
                            sources.append({"title": r.get("title", ""), "url": r.get("url", "")})
            if data.get("stop_reason") != "pause_turn":
                break
            body["messages"] = [{"role": "user", "content": prompt},
                                {"role": "assistant", "content": data.get("content", [])}]
            texts = []
    return {"answer": "".join(texts).strip(), "model": data.get("model", model),
            "usage": data.get("usage", {}), "sources": sources[:20]}


async def _text_openai_like(config: dict, system: str, prompt: str, endpoint: str,
                            default_model: str, who: str, web_search: bool = False) -> dict:
    model = config.get("model") or default_model
    if not model:
        raise ValueError(f"{who}: kein Modell gewählt.")
    body: Dict[str, Any] = {"model": model, "stream": False,
                            "messages": [{"role": "system", "content": system},
                                         {"role": "user", "content": prompt}]}
    if web_search and config.get("provider") == "openrouter":
        # OpenRouter-Plugin "web": sucht vor der Antwort und liefert die
        # Quellen als Anmerkungen (url_citation) mit. Kostet je Suche extra.
        body["plugins"] = [{"id": "web", "max_results": 5}]
    try:
        async with _client(config, TEXT_TIMEOUT) as client:
            response = await client.post(endpoint, json=body, headers=_auth_headers(config))
            data = _json_or_error(response, who)
    except httpx.ConnectError as exc:
        raise RuntimeError(_conn_hint(config, exc)) from exc
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") or {}
    sources: List[dict] = []
    for note in message.get("annotations") or []:
        cite = note.get("url_citation") if isinstance(note, dict) else None
        if isinstance(cite, dict) and cite.get("url") and cite["url"] not in [s["url"] for s in sources]:
            sources.append({"title": cite.get("title", ""), "url": cite["url"]})
    return {"answer": (message.get("content") or "").strip(),
            "model": data.get("model", model), "usage": data.get("usage", {}), "sources": sources[:20]}


async def ask_text(config: dict, system: str, prompt: str, web_search: bool = False,
                   max_tokens: int = 8000, area: str = "", connection: str = "") -> dict:
    """Eine freie Frage an die KI des Bereichs `area` (mit Ausweichen). `web_search`
    nutzt bei Claude (Anthropic) die eingebaute Websuche des Modells, bei OpenRouter
    das Plugin `web` - bei einer KI ohne Websuche faellt sie weg."""
    return await run_chain(
        config, area,
        lambda cfg: _text_one(cfg, system, prompt, web_search and supports_native_web_search(cfg), max_tokens),
        connection)


async def _text_one(config: dict, system: str, prompt: str, web_search: bool = False,
                    max_tokens: int = 8000) -> dict:
    """Eine freie Frage an genau eine KI."""
    provider = config.get("provider", "off")
    if provider == "off":
        raise ValueError("Die KI-Anbindung ist ausgeschaltet.")
    started = time.time()
    try:
        if provider == "anthropic":
            result = await _text_anthropic(config, system, prompt, web_search, max_tokens)
        elif provider == "claude_code":
            result = await claude_code.run(config.get("api_key", ""), config.get("model") or "sonnet",
                                           system, prompt, web_search=web_search, timeout=TEXT_TIMEOUT)
        elif provider == "openai":
            result = await _text_openai_like(config, system, prompt, PROVIDERS["openai"]["endpoint"],
                                             PROVIDERS["openai"]["default_model"], "OpenAI")
        elif provider == "openrouter":
            result = await _text_openai_like(config, system, prompt, PROVIDERS["openrouter"]["endpoint"],
                                             PROVIDERS["openrouter"]["default_model"], "OpenRouter",
                                             web_search=web_search)
        elif provider == "gemini":
            result = await _text_openai_like(config, system, prompt, PROVIDERS["gemini"]["endpoint"],
                                             PROVIDERS["gemini"]["default_model"], "Gemini")
        elif provider in ("openwebui", "ollama", "openai_compatible"):
            result = await _text_openai_like(config, system, prompt, _chat_endpoint(config), "",
                                             PROVIDERS[provider]["label"].split(" —")[0])
        elif provider in ("n8n_external", "n8n_local"):
            result = await _ask_n8n(config, {"kind": "text", "system": system, "question": prompt,
                                             "count": 0, "logs": []})
            result.setdefault("sources", [])
        else:
            raise ValueError(f"Für '{provider}' gibt es keinen Weg.")
    except httpx.TimeoutException as exc:
        raise RuntimeError(f"Keine Antwort innerhalb von {TEXT_TIMEOUT:.0f} Sekunden.") from exc
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Verbindung fehlgeschlagen: {exc}") from exc
    result["provider"] = provider
    result["duration_seconds"] = round(time.time() - started, 1)
    return result


def parse_json_answer(text: str) -> Optional[Any]:
    """Holt das erste JSON-Objekt aus einer Antwort - auch aus ```json-Bloecken."""
    if not text:
        return None
    fence = text.find("```")
    if fence >= 0:
        inner = text[fence + 3:]
        if inner.lower().startswith("json"):
            inner = inner[4:]
        end = inner.find("```")
        if end >= 0:
            try:
                return json.loads(inner[:end].strip())
            except ValueError:
                pass
    start = text.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


def preview_payload(logs: List[Any], question: str, config: dict) -> dict:
    """Was ginge raus? Zum Nachsehen, bevor Daten den Server verlassen."""
    payload = build_payload(logs, question, config)
    text = _as_text(payload)
    return {
        "provider": config.get("provider", "off"),
        "count": payload["count"],
        "characters": len(text),
        "approx_tokens": len(text) // 4,       # grobe Hausnummer, kein Anspruch
        "includes_raw": bool(config.get("include_raw")),
        "sample": text[:2000],
        "target": (config.get("webhook_url")
                   or PROVIDERS.get(config.get("provider", "off"), {}).get("endpoint", "")),
    }
