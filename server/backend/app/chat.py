# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Analyse-Chat: "Was ist los?" - Lagebericht sammeln, KI fragen
# ==============================================================================
"""
Der Analyse-Chat.

Man fragt in Alltagssprache ("Warum ist nas2 so langsam?", "Was ist heute Nacht
passiert?"), und RIMPERIO sucht *selbst* zusammen, was dazugehoert - statt dass
man vorher Logzeilen markieren muss:

* **Geraete**, die in der Frage vorkommen (Name, Kurzname, IP) - auf die wird
  der Bericht zugespitzt.
* **Logzeilen**: Warnungen und Fehler im Zeitraum, alle Zeilen der genannten
  Geraete, und Zeilen, in denen die Stichworte der Frage stehen.
* **Haeufungen**: welche Meldung wie oft, welches Geraet wie viele Fehler -
  ueber *alle* Zeilen im Zeitraum, nicht nur die mitgeschickten.
* **Aktive Alarme**, **fehlgeschlagene Pruefungen**, **Rechner offline**,
  **NAS mit Problemen**, **fehlgeschlagene Patch-Laeufe**, **offene Meldungen**
  und - nur fuer Betreiber - das **Systemtagebuch** von RIMPERIO selbst.

Daraus wird ein Lagebericht in Textform; die KI antwortet mit "Das hier
koennte es sein: ..." und belegt mit `[#ID]` der Logzeilen. Die belegten Zeilen
gehen an die App zurueck, damit man sie antippen kann.

Drei Wege fragen hier an: die App (`/api/app/chat`), der Telegram-Bot
(`telegram_chat.py`) und n8n (`/api/webhook/{id}/chat`). Die KI selbst ist die
unter Automatisierung -> KI-Auswertung eingestellte - nativ (Claude, ChatGPT,
Open WebUI, Ollama ...) oder ein n8n-Workflow.

**Was den Server verlaesst:** der Lagebericht geht an die eingestellte KI. Die
Zahl der Logzeilen begrenzt `max_logs` aus der KI-Einstellung.

**Mandanten:** die Abfragen laufen durch die normale Mandanten-Trennung. Ein
Kunde bekommt nur seinen Bericht; das Systemtagebuch sehen nur Betreiber.
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import ai, claude_code, logparse, logquery, tenancy
from .models import (Agent, Check, CheckResult, Log, NasDevice, Notification, PatchRun, RmmAlert,
                     SystemEvent)

logger = logging.getLogger("rimperio.chat")

MAX_HISTORY = 8                  # so viele Nachrichten (Frage + Antwort) gehen mit
MAX_HISTORY_CHARS = 4000         # je Nachricht
MAX_QUESTION = 2000
DEFAULT_HOURS = 24
# So lange darf die KI fuer eine Antwort brauchen, dann wird abgebrochen.
ANSWER_DEADLINE = 300
ERROR_RANK = 4                   # bis "warning"

DEFAULT_CHAT_PROMPT = (
    "Du bist der Analyse-Assistent von RIMPERIO, einem Log-Server mit Fernwartung. Der Benutzer fragt, "
    "was los ist. Zu jeder Frage bekommst du einen Lagebericht, den RIMPERIO gerade aus seiner Datenbank "
    "zusammengestellt hat: Geräte, aktive Alarme, fehlgeschlagene Prüfungen, offene Meldungen, "
    "Häufungen und Logzeilen (jede mit [#ID]).\n\n"
    "So antwortest du:\n"
    "1. Erster Satz: die wahrscheinlichste Ursache – beginnend mit „Das hier könnte es sein: …“. "
    "Gibt es mehrere Kandidaten, nenne den wahrscheinlichsten zuerst.\n"
    "2. Belege: die passenden Einträge, Logzeilen als [#ID] (genau die IDs aus dem Bericht, keine erfundenen).\n"
    "3. Was sonst noch auffällt, nur wenn es zur Frage passt.\n"
    "4. Was jetzt zu prüfen oder zu tun ist – konkret, in Schritten.\n\n"
    "Gibt der Bericht keine Ursache her, sag das ehrlich und was fehlt (z. B. anderer Zeitraum, Gerät "
    "schickt keine Logs). Erfinde nichts. Antworte auf Deutsch, knapp, als reiner Text ohne Markdown "
    "(keine #, **, Tabellen, Codeblöcke); Aufzählungen mit „•“."
)

# Woerter, die als Stichwort fuer die Logsuche nichts taugen.
_STOP = set("""
aber alle allem allen aller alles also auch auf aus bei beim bin bis bitte da dabei damit dann das dass
dein deine dem den denn der des dessen die dies diese diesem diesen dieser dieses doch dort du durch
ein eine einem einen einer eines er es etwa etwas euch fuer für gab gar gibt hab habe haben hat hatte
heute gestern morgen nacht hier ich ihr im in ist ja jetzt kann kannst kein keine keinen letzte letzten
los mal man mehr mein meine mir mit muss nach nicht nichts noch nun nur ob oder ohne schon sehr sein
seit sich sie sind so soll sollte sonst tun über ueber um und uns unser unter vom von vor war warum
was weil welche welcher welches wenn wer werden wie wieder wieso will wir wird wo woher wurde zu zum
zur zwischen läuft laeuft geht ging gerade passiert problem probleme fehler fehlern warnung warnungen
log logs zeig zeige sag sage bitte stunde stunden tag tage woche minuten what why the and for with
""".split())


# =============================================================================
# Lagebericht sammeln
# =============================================================================
def _keywords(question: str) -> List[str]:
    words = re.findall(r"[\wÄÖÜäöüß.\-:/]{4,}", question or "")
    out: List[str] = []
    for w in words:
        w = w.strip(".-:/")
        if len(w) < 4 or w.lower() in _STOP or w.isdigit():
            continue
        if w.lower() not in (x.lower() for x in out):
            out.append(w)
    return out[:6]


def _hours_from_question(question: str) -> Optional[int]:
    """'letzte 3 Stunden', 'seit 2 Tagen', 'diese Woche', 'heute Nacht' -> Stunden."""
    q = (question or "").lower()
    m = re.search(r"(\d{1,3})\s*(h\b|std|stunde)", q)
    if m:
        return max(1, min(int(m.group(1)), 720))
    m = re.search(r"(\d{1,2})\s*(tag|tage|tagen|d\b)", q)
    if m:
        return max(1, min(int(m.group(1)) * 24, 720))
    if "woche" in q:
        return 168
    if "gestern" in q or "heute nacht" in q or "letzte nacht" in q:
        return 36
    if "gerade" in q or "eben" in q or "jetzt" in q:
        return 3
    return None


def _match_hosts(question: str, agents: List[dict]) -> List[dict]:
    """Geraete, die in der Frage genannt sind - voller Name, Kurzname oder IP."""
    q = (question or "").lower()
    tokens = set(re.findall(r"[\w.\-]+", q))
    found = []
    for a in agents:
        name = (a.get("hostname") or "").lower()
        if not name:
            continue
        short = name.split(".")[0]
        ip = (a.get("ip") or "").lower()
        if name in tokens or short in tokens or (len(short) >= 4 and short in q) or (ip and ip in tokens):
            found.append(a)
    return found[:5]


def _iso(dt: Optional[datetime]) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "–"


def _log_line(log: Any) -> Tuple[str, dict]:
    parsed = logparse.parse_log_row(log)
    text = (parsed.get("summary") or getattr(log, "message", "") or "").replace("\n", " ").strip()
    if len(text) > 400:
        text = text[:400] + " …"
    ts = getattr(log, "timestamp", None)
    level = (getattr(log, "level", "") or "").lower()
    host = getattr(log, "hostname", "") or "?"
    source = getattr(log, "source", "") or ""
    line = f"[#{log.id}] {_iso(ts)} {level.upper() or '-'} {host}" + (f" {source}" if source else "") + f": {text}"
    item = {"id": log.id, "ts": ts.isoformat() if ts else None, "host": host, "level": level,
            "source": source, "text": text}
    return line, item


async def _safe(db: AsyncSession, what: str, coro):
    """Ein Teil des Berichts darf scheitern, ohne den Rest mitzunehmen."""
    try:
        return await coro
    except Exception as exc:                                        # defensiv
        logger.info("Lagebericht: %s nicht gelesen: %s", what, exc)
        try:
            await db.rollback()
        except Exception:
            pass
        return None


async def gather(db: AsyncSession, question: str, *, hours: Optional[int] = None,
                 host: Optional[str] = None, host_like: Optional[str] = None,
                 max_logs: int = ai.DEFAULT_LOGS) -> dict:
    """Stellt den Lagebericht zur Frage zusammen.

    Liefert {"text", "stats", "logs" (die mitgeschickten Zeilen), "focus_hosts", "hours"}.
    """
    hours = int(hours or _hours_from_question(question) or DEFAULT_HOURS)
    hours = max(1, min(hours, 720))
    now = datetime.utcnow()
    since = now - timedelta(hours=hours)
    max_logs = max(10, min(int(max_logs or ai.DEFAULT_LOGS), ai.MAX_LOGS))
    is_provider = tenancy.current() is None
    sections: List[str] = []
    stats: Dict[str, Any] = {"hours": hours}

    # --- Geraete ---------------------------------------------------------------
    async def _agents():
        rows = (await db.execute(select(
            Agent.id, Agent.hostname, Agent.ip_address, Agent.site, Agent.platform, Agent.os,
            Agent.last_seen, Agent.rmm_last_seen, Agent.agent_uid, Agent.last_cpu, Agent.last_mem,
            Agent.last_disk, Agent.maintenance_until, Agent.description))).all()
        return [{"id": r.id, "hostname": r.hostname, "ip": r.ip_address, "site": r.site,
                 "platform": r.platform, "os": r.os, "last_seen": r.last_seen,
                 "rmm_last_seen": r.rmm_last_seen, "rmm": bool(r.agent_uid), "cpu": r.last_cpu,
                 "mem": r.last_mem, "disk": r.last_disk, "maintenance_until": r.maintenance_until,
                 "description": r.description} for r in rows]

    agents = await _safe(db, "Geräte", _agents()) or []
    focus = []
    if host:
        focus = [a for a in agents if (a["hostname"] or "").lower() == host.strip().lower()] or \
                [{"id": None, "hostname": host.strip(), "ip": None}]
    else:
        focus = _match_hosts(question, agents)
    focus_names = [a["hostname"] for a in focus if a.get("hostname")]
    stats["devices"] = len(agents)
    stats["focus_hosts"] = focus_names

    offline_after = 30
    try:
        from . import alerts as _alerts
        offline_after = int(_alerts.current().get("agent_offline_minutes") or 30)
    except Exception:
        pass
    offline = [a for a in agents if a["rmm"] and a["rmm_last_seen"]
               and a["rmm_last_seen"] < now - timedelta(minutes=offline_after)
               and not (a["maintenance_until"] and a["maintenance_until"] > now)]
    stats["offline"] = len(offline)

    lines = [f"Zeitraum: letzte {hours} h (bis {_iso(now)} UTC). Geräte gesamt: {len(agents)}, "
             f"davon mit RIMPERIO-Agent: {sum(1 for a in agents if a['rmm'])}, offline: {len(offline)}."]
    if focus_names:
        lines.append("In der Frage genannt: " + ", ".join(focus_names) + ".")
    for a in focus:
        if not a.get("id"):
            lines.append(f"• {a['hostname']}: in RIMPERIO nicht als Gerät bekannt (nur Logs, falls vorhanden).")
            continue
        seen = a["rmm_last_seen"] or a["last_seen"]
        parts = [f"• {a['hostname']}", a.get("ip") or "", a.get("os") or a.get("platform") or "",
                 f"Standort {a['site']}" if a.get("site") else "", f"zuletzt gemeldet {_iso(seen)}"]
        if a["rmm"] and a["cpu"] is not None:
            parts.append(f"CPU {a['cpu']:.0f} %, RAM {a['mem'] or 0:.0f} %, Platte {a['disk'] or 0:.0f} %")
        if a.get("maintenance_until") and a["maintenance_until"] > now:
            parts.append(f"in Wartung bis {_iso(a['maintenance_until'])}")
        if a in offline:
            parts.append("OFFLINE")
        lines.append(" · ".join(p for p in parts if p))
    if offline:
        lines.append("Offline (Agent meldet sich nicht): " + ", ".join(
            f"{a['hostname']} seit {_iso(a['rmm_last_seen'])}" for a in offline[:15]))
    sections.append("GERÄTE\n" + "\n".join(lines))

    focus_ids = [a["id"] for a in focus if a.get("id")]

    focus_conds = []
    if focus_ids:
        focus_conds.append(Log.agent_id.in_(focus_ids))
    if focus_names:
        focus_conds.append(await logquery.column_equals(db, "hostname", *focus_names))
    scope_cond = await logquery.column_contains(db, "hostname", host_like) if host_like else None

    def _host_filter(q):
        return q.where(or_(*focus_conds)) if focus_conds else q

    def _scope(q):
        return q.where(scope_cond) if scope_cond is not None else q

    # --- Aktive Alarme ---------------------------------------------------------
    async def _alarms():
        q = (select(RmmAlert, Agent.hostname).outerjoin(Agent, Agent.id == RmmAlert.agent_id)
             .where(RmmAlert.active.is_(True)).order_by(desc(RmmAlert.created_at)).limit(30))
        return (await db.execute(q)).all()

    alarms = await _safe(db, "Alarme", _alarms()) or []
    stats["alarms"] = len(alarms)
    if alarms:
        sections.append("AKTIVE ALARME\n" + "\n".join(
            f"• {(al.severity or '').upper()} {hn or al.subject or '?'}: {al.message} (seit {_iso(al.created_at)})"
            for al, hn in alarms))

    # --- Fehlgeschlagene Pruefungen -------------------------------------------
    async def _checks():
        q = (select(CheckResult, Check.name, Check.type, Agent.hostname)
             .join(Check, Check.id == CheckResult.check_id).join(Agent, Agent.id == CheckResult.agent_id)
             .where(CheckResult.status == "fail").order_by(desc(CheckResult.ts)).limit(30))
        return (await db.execute(q)).all()

    checks = await _safe(db, "Prüfungen", _checks()) or []
    stats["checks_failed"] = len(checks)
    if checks:
        sections.append("FEHLGESCHLAGENE PRÜFUNGEN\n" + "\n".join(
            f"• {hn}: {name} ({ctype}) = {cr.value or '-'}"
            + (f" – {(cr.output or '').strip()[:200]}" if cr.output else "") + f" ({_iso(cr.ts)})"
            for cr, name, ctype, hn in checks))

    # --- NAS -------------------------------------------------------------------
    async def _nas():
        q = select(NasDevice.name, NasDevice.host, NasDevice.status, NasDevice.state).where(
            NasDevice.enabled.is_(True), NasDevice.status.notin_(("ok", "unknown")))
        return (await db.execute(q)).all()

    nas = await _safe(db, "NAS", _nas()) or []
    stats["nas_problems"] = len(nas)
    if nas:
        out = []
        for r in nas:
            problems = []
            state = r.state if isinstance(r.state, dict) else {}
            for p in (state.get("problems") or [])[:5]:
                problems.append(p.get("text") if isinstance(p, dict) else str(p))
            out.append(f"• NAS {r.name} ({r.host}): {r.status}" + (" – " + "; ".join(problems) if problems else ""))
        sections.append("NAS\n" + "\n".join(out))

    # --- Patch-Laeufe ----------------------------------------------------------
    async def _runs():
        q = (select(PatchRun.id, PatchRun.status, PatchRun.error, PatchRun.finished_at, Agent.hostname)
             .join(Agent, Agent.id == PatchRun.agent_id)
             .where(PatchRun.created_at >= since,
                    or_(PatchRun.status.ilike("%fail%"), PatchRun.status.ilike("%error%"),
                        PatchRun.status.ilike("%roll%")))
             .order_by(desc(PatchRun.created_at)).limit(10))
        return (await db.execute(q)).all()

    runs = await _safe(db, "Patch-Läufe", _runs()) or []
    stats["patch_failed"] = len(runs)
    if runs:
        sections.append("PATCH-LÄUFE MIT PROBLEMEN\n" + "\n".join(
            f"• {r.hostname}: Lauf {r.id} {r.status}" + (f" – {(r.error or '')[:200]}" if r.error else "")
            for r in runs))

    # --- Offene Meldungen -------------------------------------------------------
    async def _notes():
        q = (select(Notification.created_at, Notification.level, Notification.title, Notification.body)
             .where(Notification.created_at >= since, Notification.resolved_at.is_(None),
                    Notification.level.in_(("warning", "critical")))
             .order_by(desc(Notification.created_at)).limit(15))
        return (await db.execute(q)).all()

    notes = await _safe(db, "Meldungen", _notes()) or []
    stats["notifications"] = len(notes)
    if notes:
        sections.append("OFFENE MELDUNGEN\n" + "\n".join(
            f"• {_iso(n.created_at)} {n.level.upper()}: {n.title}"
            + (f" – {(n.body or '').strip()[:160]}" if n.body else "") for n in notes))

    # --- Systemtagebuch (nur Betreiber) ----------------------------------------
    if is_provider:
        async def _journal():
            q = (select(SystemEvent.at, SystemEvent.level, SystemEvent.event, SystemEvent.message)
                 .where(SystemEvent.at >= since,
                        or_(SystemEvent.ok.is_(False), SystemEvent.level.in_(("error", "critical"))))
                 .order_by(desc(SystemEvent.at)).limit(10))
            return (await db.execute(q)).all()

        journal = await _safe(db, "Systemtagebuch", _journal()) or []
        stats["system_events"] = len(journal)
        if journal:
            sections.append("RIMPERIO SELBST (Systemtagebuch, Fehler)\n" + "\n".join(
                f"• {_iso(j.at)} {j.level.upper()} {j.event}: {j.message[:200]}" for j in journal))

    # --- Haeufungen ueber alle Zeilen im Zeitraum -------------------------------
    is_bad = await logquery.column_equals(db, "level", *logquery.levels_up_to(ERROR_RANK))

    async def _counts():
        base = _scope(select(func.count(Log.id)).where(Log.timestamp >= since))
        total = (await db.execute(base)).scalar() or 0
        bad = (await db.execute(base.where(is_bad))).scalar() or 0
        by_host = (await db.execute(_scope(
            select(Log.hostname, func.count(Log.id).label("n"))
            .where(Log.timestamp >= since, is_bad)
            .group_by(Log.hostname).order_by(desc("n")).limit(8)))).all()
        top_msgs = (await db.execute(_host_filter(_scope(
            select(Log.hostname, Log.message, func.count(Log.id).label("n"), func.max(Log.timestamp).label("last"))
            .where(Log.timestamp >= since, is_bad)))
            .group_by(Log.hostname, Log.message).order_by(desc("n")).limit(10))).all()
        return total, bad, by_host, top_msgs

    counts = await _safe(db, "Häufungen", _counts())
    if counts:
        total, bad, by_host, top_msgs = counts
        stats["logs_total"] = int(total)
        stats["logs_problem"] = int(bad)
        out = [f"Logzeilen im Zeitraum: {total}, davon Warnung oder schlimmer: {bad}."]
        if by_host:
            out.append("Warnungen/Fehler je Gerät: " + ", ".join(f"{h or '?'} {n}" for h, n in by_host))
        if top_msgs:
            out.append("Häufigste Warnungen/Fehler" + (" (genannte Geräte)" if focus_names else "") + ":")
            for h, msg, n, last in top_msgs:
                text = (msg or "").replace("\n", " ").strip()
                out.append(f"• {n}× {h or '?'}: {text[:220]} (zuletzt {_iso(last)})")
        sections.append("HÄUFUNGEN\n" + "\n".join(out))

    # --- Logzeilen -------------------------------------------------------------
    picked: Dict[int, Any] = {}

    async def _fetch(q, limit):
        rows = (await db.execute(q.order_by(desc(Log.timestamp)).limit(limit))).scalars().all()
        for r in rows:
            if len(picked) >= max_logs:
                break
            picked.setdefault(r.id, r)

    window = _scope(select(Log).where(Log.timestamp >= since))
    keywords = _keywords(question)
    # Stichworte, die nur Geraetenamen sind, sucht schon der Geraetefilter.
    host_words = {n.lower() for n in focus_names} | {n.lower().split(".")[0] for n in focus_names}
    keywords = [k for k in keywords if k.lower() not in host_words]
    stats["keywords"] = keywords
    budget = max_logs
    if focus_names:
        # Genanntes Geraet: erst seine Probleme, dann das Neueste von ihm.
        await _safe(db, "Logs (Gerät, Fehler)",
                    _fetch(_host_filter(window).where(is_bad), budget // 2))
        await _safe(db, "Logs (Gerät)", _fetch(_host_filter(window), budget // 4))
    if keywords:
        cond = or_(*[c for k in keywords for c in (logquery.contains(Log.message, k),
                                                   await logquery.column_contains(db, "source", k))])
        q = window.where(cond)
        if focus_names:
            q = _host_filter(q)
        await _safe(db, "Logs (Stichworte)", _fetch(q, budget // 3))
    await _safe(db, "Logs (Fehler)", _fetch(window.where(is_bad), budget))

    logs = sorted(picked.values(), key=lambda r: r.timestamp or datetime.min)
    items: List[dict] = []
    log_lines: List[str] = []
    for r in logs:
        line, item = _log_line(r)
        log_lines.append(line)
        items.append(item)
    stats["logs_sent"] = len(items)
    if log_lines:
        sections.append(f"LOGZEILEN ({len(log_lines)}, älteste zuerst; ausgewählt nach Gerät, Stichworten "
                        f"{', '.join(keywords) or '–'} und Schweregrad)\n" + "\n".join(log_lines))
    else:
        sections.append("LOGZEILEN\nIm Zeitraum gibt es zu dieser Frage keine passenden Logzeilen.")

    return {"text": "\n\n".join(sections), "stats": stats, "logs": items,
            "focus_hosts": focus_names, "hours": hours}


# =============================================================================
# Fragen
# =============================================================================
def _clean_history(history: Optional[List[dict]]) -> List[dict]:
    out: List[dict] = []
    for m in (history or [])[-MAX_HISTORY:]:
        role = (m or {}).get("role")
        content = str((m or {}).get("content") or "").strip()
        if role not in ("user", "assistant") or not content:
            continue
        if out and out[-1]["role"] == role:        # zwei gleiche hintereinander mag Claude nicht
            out[-1]["content"] += "\n\n" + content[:MAX_HISTORY_CHARS]
            continue
        out.append({"role": role, "content": content[:MAX_HISTORY_CHARS]})
    while out and out[0]["role"] != "user":
        out.pop(0)
    if out and out[-1]["role"] == "user":           # unbeantwortete Frage davor: weglassen
        out.pop()
    return out


def summary_line(stats: dict) -> str:
    """'Geprüft: 120 Logzeilen (von 8 412) · 2 Alarme · 1 Prüfung fehlgeschlagen · 24 h'"""
    parts = [f"{stats.get('logs_sent', 0)} Logzeilen"
             + (f" (von {stats['logs_total']:,})".replace(",", ".") if stats.get("logs_total") else "")]
    for key, one, many in (("alarms", "Alarm", "Alarme"), ("checks_failed", "Prüfung fehlgeschlagen",
                                                           "Prüfungen fehlgeschlagen"),
                           ("offline", "Gerät offline", "Geräte offline"),
                           ("nas_problems", "NAS-Problem", "NAS-Probleme"),
                           ("patch_failed", "Patch-Lauf fehlgeschlagen", "Patch-Läufe fehlgeschlagen")):
        n = stats.get(key) or 0
        if n:
            parts.append(f"{n} {one if n == 1 else many}")
    parts.append(f"{stats.get('hours', DEFAULT_HOURS)} h")
    return "Geprüft: " + " · ".join(parts)


async def prepare(db: AsyncSession, question: str, *, history: Optional[List[dict]] = None,
                  hours: Optional[int] = None, host: Optional[str] = None, host_like: Optional[str] = None,
                  channel: str = "app", config: Optional[dict] = None, connection: str = "") -> dict:
    """Lagebericht sammeln und die Nachrichten an die KI zusammenstellen.

    Laeuft in der Anfrage (Datenbank, Mandanten-Trennung); die KI selbst fragt
    `answer` - bei der App auch im Hintergrund (`start_job`).
    """
    question = (question or "").strip()[:MAX_QUESTION]
    if not question:
        raise ValueError("Bitte eine Frage stellen.")
    config = config or await ai.load_config(db)
    # Keine KI, oder alle am Claude-Abo-Limit (ohne Ausweich-KI): gar nicht erst sammeln.
    ai.precheck(config, "chat", connection)
    started = time.time()
    report = await gather(db, question, hours=hours, host=host, host_like=host_like,
                          max_logs=int(config.get("max_logs") or ai.DEFAULT_LOGS))
    system = ai.prompt_for(config, "chat", DEFAULT_CHAT_PROMPT)
    if channel == "telegram":
        system += "\n\nDie Antwort geht in einen Telegram-Chat: kurz halten (höchstens etwa 15 Zeilen)."
    content = (f"Frage: {question}\n\n"
               f"=== LAGEBERICHT von RIMPERIO ({_iso(datetime.utcnow())} UTC) ===\n{report['text']}")
    messages = _clean_history(history) + [{"role": "user", "content": content}]
    return {"config": config, "system": system, "messages": messages, "report": report,
            "question": question, "channel": channel, "started": started, "connection": connection}


def _timeout_message(config: dict) -> str:
    config = ai.primary(config, "chat")
    msg = (f"Die KI hat nach {ANSWER_DEADLINE // 60} Minuten noch nicht geantwortet – "
           "die Frage wurde abgebrochen.")
    model = str(config.get("model") or "")
    if config.get("provider") == "openrouter" and (model.endswith(":free") or model == "openrouter/free"
                                                   or not model):
        msg += (" Kostenlose OpenRouter-Modelle sind oft überlastet und stehen lange in der "
                "Warteschlange. Später nochmal fragen, ein anderes kostenloses Modell oder ein "
                "bezahltes Modell wählen (Automatisierung → KI-Auswertung).")
    else:
        msg += " Später nochmal fragen oder unter Automatisierung → KI-Auswertung ein schnelleres Modell wählen."
    return msg


async def answer(prepared: dict) -> dict:
    """Die vorbereitete Frage an die KI - mit fester Obergrenze, damit nichts ewig haengt.

    Die Zeitgrenze von httpx gilt je Lesevorgang: schickt der Anbieter zwischendurch
    Lebenszeichen (OpenRouter tut das, solange ein kostenloses Modell in der
    Warteschlange steht), griffe sie nie. Darum hier die Gesamtgrenze.
    """
    config, report, question = prepared["config"], prepared["report"], prepared["question"]
    try:
        result = await asyncio.wait_for(
            ai.chat(config, prepared["system"], prepared["messages"], extra={
                "channel": prepared["channel"], "user_question": question, "report": report["text"],
                "stats": report["stats"], "logs": report["logs"], "count": len(report["logs"])},
                connection=prepared.get("connection") or ""),
            timeout=ANSWER_DEADLINE)
    except asyncio.TimeoutError as exc:
        raise RuntimeError(_timeout_message(config)) from exc

    text = result["answer"]
    cited = {int(x) for x in re.findall(r"#(\d{1,12})", text)}
    evidence = [it for it in report["logs"] if it["id"] in cited]
    result.update({
        "question": question,
        "hours": report["hours"],
        "focus_hosts": report["focus_hosts"],
        "checked": report["stats"],
        "summary": summary_line(report["stats"]),
        "evidence": evidence[:30],
        "duration_seconds": round(time.time() - prepared["started"], 1),
        "asked_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
    })
    result.pop("usage", None)
    logger.info("Analyse-Chat (%s): %s Logzeilen, %s Belege, %.1fs", prepared["channel"],
                report["stats"].get("logs_sent"), len(evidence), result["duration_seconds"])
    return result


async def ask(db: AsyncSession, question: str, *, history: Optional[List[dict]] = None,
              hours: Optional[int] = None, host: Optional[str] = None, host_like: Optional[str] = None,
              channel: str = "app", config: Optional[dict] = None, connection: str = "") -> dict:
    """Lagebericht sammeln, KI fragen, Antwort mit Belegen zurueck - in einem Zug."""
    prepared = await prepare(db, question, history=history, hours=hours, host=host,
                             host_like=host_like, channel=channel, config=config, connection=connection)
    return await answer(prepared)


# =============================================================================
# Fragen im Hintergrund (App): sofort annehmen, Antwort abholen
# =============================================================================
# Eine KI - vor allem ein kostenloses Modell - braucht schon mal einige Minuten.
# So lange haelt kaum ein Proxy vor dem Server eine Anfrage offen (Nginx Proxy
# Manager 60 s, Cloudflare 100 s ...) und antwortet dann mit 504. Darum nimmt
# der Server die Frage an, fragt die KI im Hintergrund, und die App holt die
# Antwort mit kurzen Anfragen ab. Nur im Speicher: die API laeuft immer auf
# einem Prozess (im Cluster auf dem Leader).
JOB_KEEP_SECONDS = 15 * 60       # fertige Antworten so lange abholbar
JOB_MAX_RUNNING = 3              # je Benutzer gleichzeitig
_jobs: Dict[str, dict] = {}
_tasks: set = set()


def _prune_jobs() -> None:
    now = time.time()
    for key in [k for k, j in _jobs.items()
                if j["status"] != "running" and now - (j.get("finished_at") or now) > JOB_KEEP_SECONDS]:
        _jobs.pop(key, None)


def start_job(prepared: dict, owner: str) -> dict:
    """Die vorbereitete Frage im Hintergrund an die KI geben; kehrt sofort zurueck."""
    _prune_jobs()
    running = sum(1 for j in _jobs.values() if j["owner"] == owner and j["status"] == "running")
    if running >= JOB_MAX_RUNNING:
        raise ValueError("Es laufen schon mehrere Fragen – bitte die Antworten abwarten.")
    job_id = secrets.token_urlsafe(16)
    state = {"id": job_id, "owner": owner, "status": "running", "started_at": time.time(),
             "finished_at": None, "result": None, "error": None,
             "summary": summary_line(prepared["report"]["stats"])}
    _jobs[job_id] = state

    async def run() -> None:
        try:
            state["result"] = await answer(prepared)
            state["status"] = "done"
        except Exception as exc:                    # Auftrag darf nie haengen bleiben
            state["error"] = str(exc)[:2000] or exc.__class__.__name__
            state["status"] = "error"
            if isinstance(exc, claude_code.LimitReached):
                state["limit"] = claude_code.public_state()
            logger.info("Analyse-Chat (Hintergrund) fehlgeschlagen: %s", state["error"])
        finally:
            state["finished_at"] = time.time()

    task = asyncio.get_running_loop().create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return job_view(state)


def job_view(state: dict) -> dict:
    out = {"job": state["id"], "status": state["status"], "summary": state["summary"],
           "elapsed_seconds": round((state["finished_at"] or time.time()) - state["started_at"], 1),
           "deadline_seconds": ANSWER_DEADLINE}
    if state["status"] == "done":
        out["result"] = state["result"]
    elif state["status"] == "error":
        out["error"] = state["error"]
        if state.get("limit"):
            out["limit"] = state["limit"]       # Claude-Abo: Limit erreicht, mit Zeitpunkt
    return out


def get_job(job_id: str, owner: str) -> Optional[dict]:
    _prune_jobs()
    state = _jobs.get(job_id)
    if not state or state["owner"] != owner:
        return None
    return job_view(state)


# =============================================================================
# Gespraechsgedaechtnis fuer Telegram und n8n (die App schickt den Verlauf selbst)
# =============================================================================
class Memory:
    """Letzte Runden je Gespraech, im Speicher. Nach `ttl` Minuten Ruhe vergessen."""

    def __init__(self, ttl_minutes: int = 60, size: int = MAX_HISTORY):
        self.ttl = timedelta(minutes=ttl_minutes)
        self.size = size
        self._data: Dict[str, Tuple[datetime, List[dict]]] = {}

    def get(self, key: str) -> List[dict]:
        entry = self._data.get(key)
        if not entry or datetime.utcnow() - entry[0] > self.ttl:
            self._data.pop(key, None)
            return []
        return list(entry[1])

    def add(self, key: str, question: str, answer: str) -> None:
        hist = self.get(key) + [{"role": "user", "content": question},
                                {"role": "assistant", "content": answer[:MAX_HISTORY_CHARS]}]
        self._data[key] = (datetime.utcnow(), hist[-self.size:])
        if len(self._data) > 500:                   # aufraeumen
            cutoff = datetime.utcnow() - self.ttl
            for k in [k for k, (t, _) in self._data.items() if t < cutoff]:
                self._data.pop(k, None)

    def reset(self, key: str) -> None:
        self._data.pop(key, None)


memory = Memory()
