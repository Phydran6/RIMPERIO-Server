# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Autopilot: RIMPERIO haelt sich selbst aktuell
#               (Releases, fremde Images, Sicherheitsupdates des Hosts).
# ==============================================================================
"""
RIMPERIO haelt sich selbst aktuell
==================================

Bisher hiess "aktuell bleiben": jemand schaut nach, klickt auf Update - oder
fragt jemanden, der es tut. Der Autopilot macht das selbst und holt nur dann
einen Menschen, wenn es wirklich einen braucht.

Was er tut (jeder Teil einzeln abschaltbar unter RIMPERIO-Server → Updates):

1. **RIMPERIO-Releases** (Kanal "Stabil"): Fehlerbehebungen (PATCH) und neue
   Funktionen (MINOR) spielt er im Wartungsfenster ein - mit Datenbank-
   Sicherung vorher und dem automatischen Rueckfall des Wartungsskripts, falls
   die Oberflaeche danach nicht antwortet. **Sicherheits-Releases** (im
   Release-Text: Sicherheit, Security, CVE) wartet er nicht auf das Fenster.
2. **Freigabe noetig** sind Hauptversionen (MAJOR - etwas Inkompatibles) und
   Releases, deren Text "[Freigabe]" oder "BREAKING" enthaelt. Dann kommt eine
   Meldung mit Freigabe-Knopf - in der Oberflaeche und als Push in der App.
   Nach der Freigabe laeuft das Update sofort.
3. **Fremde Images** (Caddy, Postfix, n8n, Portainer …): neuer Stand desselben
   Tags wird geholt, sobald er da ist (Pruefung alle 6 Stunden) - wahlweise nur
   im Wartungsfenster. Datenbank-Images nur, wenn ausdruecklich eingeschaltet
   (die gehoeren zu den DB-Updates mit Probelauf).
4. **Basis-Images der eigenen Container** (nginx:alpine im Frontend,
   python:3.12-slim in Backend und Syslog): hat die Registry einen neuen Stand,
   baut das Wartungsskript (`refresh`) die eigenen Container sofort neu - ein
   Sicherheitsfix in nginx muss so nicht auf ein RIMPERIO-Release warten.
5. **Host-Betriebssystem**: richtet die Werkzeuge der Distribution ein -
   `unattended-upgrades` (Debian/Ubuntu, samt Docker-Engine und `needrestart`)
   bzw. `dnf-automatic` (RHEL/Alma/Rocky/Fedora). Sicherheitsupdates laufen
   taeglich von selbst; braucht ein Kernel-Update einen Neustart, startet der
   Host zu Beginn des Wartungsfensters neu (abschaltbar).
6. **Taegliche Erinnerung**: Liegt auf GitHub ein neuerer Server-Stand, kommt
   einmal am Tag (ab `reminder_time`, Zeitzone des Wartungsfensters) eine
   Meldung in den Eingang - die App zeigt sie als Push. Unabhaengig davon, ob
   der Autopilot an ist und auf welchem Kanal der Server steht. Keine
   Erinnerung, waehrend das Update ohnehin laeuft oder fuer eine
   uebersprungene Version; die Erinnerung vom Vortag gilt dann als gelesen.

Ist ein automatisches Update fehlgeschlagen (Rueckfall gelaufen), versucht er
dieselbe Version nicht noch einmal von selbst, sondern meldet sich.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from sqlalchemy import select

from .config import settings
from .versioning import compare_versions, version_key

logger = logging.getLogger("rimperio.selfupdate")

SETTING_KEY = "self_update"
STATE_KEY = "self_update_state"
LOOP_SECONDS = 600

DEFAULT: Dict[str, Any] = {
    "enabled": True,
    "auto_patch": True,            # 0.3.0 -> 0.3.1
    "auto_minor": True,            # 0.3.x -> 0.4.0
    "security_now": True,          # Sicherheits-Releases ohne Wartungsfenster
    "images": True,                # fremde Images (gleicher Tag, neuer Stand)
    "images_now": True,            # ... sobald da, nicht erst im Wartungsfenster
    "images_db": False,            # auch PostgreSQL & Co.
    "base_images": True,           # eigene Container neu bauen, wenn ihr Basis-Image neu ist
    "host_security": True,         # unattended-upgrades / dnf-automatic auf dem Host
    "host_reboot": True,           # Neustart zu Beginn des Fensters, wenn ein Update ihn braucht
    "daily_reminder": True,        # einmal am Tag per App-Push an ein offenes Update erinnern
    "reminder_time": "09:00",      # ab dann (Zeitzone des Wartungsfensters)
    "window": {"days": [0, 1, 2, 3, 4, 5, 6], "start": "03:00", "end": "05:00", "tz": "Europe/Berlin"},
}

# Wie oft fremde Images und Basis-Images geprueft werden (ausserhalb des Fensters).
IMAGE_CHECK_HOURS = 6
# Stand der Voreinstellungen: wer eine aeltere gespeichert hat, bekommt die neuen
# Sicherheits-Voreinstellungen einmalig dazu (danach gilt, was er einstellt).
DEFAULTS_REV = 2
# Stand des Host-Skripts: aendert es sich, wird es einmal neu angewendet.
HOST_SECURITY_REV = 2

_SECURITY = re.compile(r"(?i)\b(sicherheit|security|cve-\d{4}-\d+|schwachstelle|vulnerab)")
_APPROVAL = re.compile(r"(?i)(\[freigabe\]|breaking|freigabe n[öo]tig|manuelle? freigabe)")


# -----------------------------------------------------------------------------
# Einstellungen und Zustand
# -----------------------------------------------------------------------------
async def _get(key: str, default: dict) -> dict:
    from .database import async_session
    from .models import Setting
    async with async_session() as db:
        row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
    out = dict(default)
    if row and isinstance(row.value, dict):
        out.update(row.value)
    return out


async def _put(key: str, value: dict, description: str = "") -> None:
    from .database import async_session
    from .models import Setting
    async with async_session() as db:
        row = (await db.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()
        if row:
            row.value = value
        else:
            db.add(Setting(key=key, value=value, description=description))
        await db.commit()


async def load_config() -> dict:
    cfg = await _get(SETTING_KEY, DEFAULT)
    cfg["window"] = {**DEFAULT["window"], **(cfg.get("window") or {})}
    if int(cfg.get("defaults_rev") or 0) < DEFAULTS_REV:
        # Bis 0.16: Host-Sicherheitsupdates aus, fremde Images nur im Fenster.
        # Wartungsfrei heisst: Sicherheitsupdates laufen, ohne dass jemand klickt.
        cfg.update(host_security=True, host_reboot=True, images_now=True, base_images=True,
                   defaults_rev=DEFAULTS_REV)
        await _put(SETTING_KEY, cfg, "Autopilot: RIMPERIO haelt sich selbst aktuell")
    return cfg


async def save_config(incoming: dict) -> dict:
    cfg = await load_config()
    host_before = (cfg.get("host_security"), cfg.get("host_reboot"), (cfg.get("window") or {}).get("start"))
    for k in ("enabled", "auto_patch", "auto_minor", "security_now", "images", "images_now", "images_db",
              "base_images", "host_security", "host_reboot", "daily_reminder"):
        if k in incoming and incoming[k] is not None:
            cfg[k] = bool(incoming[k])
    if incoming.get("reminder_time"):
        if not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(incoming["reminder_time"])):
            raise ValueError("Uhrzeit bitte als HH:MM.")
        cfg["reminder_time"] = str(incoming["reminder_time"])
    w = incoming.get("window")
    if isinstance(w, dict):
        days = [int(d) for d in (w.get("days") or []) if str(d).isdigit() and 0 <= int(d) <= 6]
        for t in ("start", "end"):
            if w.get(t) and not re.match(r"^([01]\d|2[0-3]):[0-5]\d$", str(w[t])):
                raise ValueError("Uhrzeit bitte als HH:MM.")
        cfg["window"] = {**cfg["window"], **{k: v for k, v in w.items() if k in ("start", "end", "tz")},
                         "days": days or cfg["window"]["days"]}
    await _put(SETTING_KEY, cfg, "Autopilot: RIMPERIO haelt sich selbst aktuell")
    if cfg.get("host_security") and host_before != (cfg.get("host_security"), cfg.get("host_reboot"),
                                                     cfg["window"].get("start")):
        asyncio.create_task(_ensure_host_security(cfg))
    return cfg


async def load_state() -> dict:
    return await _get(STATE_KEY, {"pending": None, "approved": [], "failed": [], "skipped": [],
                                  "last_check": None, "last_images": None, "history": [],
                                  "last_base": None, "base_digests": {}, "base_pending": None,
                                  "host_security": None, "awaiting": None, "last_reminder": None})


async def _save_state(st: dict) -> None:
    st["history"] = (st.get("history") or [])[-30:]
    await _put(STATE_KEY, st, "Zustand des Autopiloten")


def _now() -> str:
    return datetime.utcnow().isoformat(timespec="seconds") + "Z"


# -----------------------------------------------------------------------------
# Entscheiden
# -----------------------------------------------------------------------------
def classify(installed: str, release: dict) -> dict:
    """Welche Art Update ist das, und darf es von selbst laufen?"""
    tag = release.get("tag") or ""
    notes = f"{release.get('name') or ''}\n{release.get('notes') or ''}"
    a, b = version_key(installed), version_key(tag)
    level = "unknown"
    if a and b and a[0] == b[0] == 1:                # SemVer (1, (major, minor, patch), pre)
        (ma, mi, pa), (mb, mib, pb) = a[1][:3], b[1][:3]
        level = "major" if mb != ma else "minor" if mib != mi else "patch"
    elif a and b and a[0] == 0 and b[0] == 1:
        level = "minor"                              # alte Zeitstempel-Version -> SemVer
    security = bool(_SECURITY.search(notes))
    approval = level in ("major", "unknown") or bool(_APPROVAL.search(notes))
    return {"tag": tag, "level": level, "security": security, "needs_approval": approval,
            "name": release.get("name") or tag, "url": release.get("url"), "notes": (release.get("notes") or "")[:3000]}


def in_window(window: dict, now_utc: Optional[datetime] = None) -> bool:
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo(window.get("tz") or "Europe/Berlin")
    except Exception:                                               # defensiv
        tz = ZoneInfo("UTC")
    now = (now_utc or datetime.utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    start, end = window.get("start", "03:00"), window.get("end", "05:00")
    cur = now.strftime("%H:%M")
    days = window.get("days") or list(range(7))
    if start <= end:
        return now.weekday() in days and start <= cur < end
    # ueber Mitternacht (22:00-02:00): Tag des Beginns zaehlt
    if cur >= start:
        return now.weekday() in days
    return (now - timedelta(days=1)).weekday() in days and cur < end


def reminder_due(cfg: dict, last: Optional[str], now_utc: Optional[datetime] = None) -> Optional[str]:
    """Ist die taegliche Erinnerung heute noch faellig? Gibt dann den Tag (YYYY-MM-DD) zurueck."""
    if not cfg.get("daily_reminder"):
        return None
    from zoneinfo import ZoneInfo
    try:
        tz = ZoneInfo((cfg.get("window") or {}).get("tz") or "Europe/Berlin")
    except Exception:                                               # defensiv
        tz = ZoneInfo("UTC")
    now = (now_utc or datetime.utcnow()).replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)
    if now.strftime("%H:%M") < (cfg.get("reminder_time") or "09:00"):
        return None
    today = now.date().isoformat()
    return None if last == today else today


async def plan(force: bool = False) -> dict:
    """Was wuerde der Autopilot jetzt tun? (auch fuer die Oberflaeche)"""
    from . import updater
    cfg, st = await load_config(), await load_state()
    channel = await updater.load_channel()
    installed = settings.app_version
    out: Dict[str, Any] = {"config": cfg, "state": st, "installed": installed, "channel": channel.get("channel"),
                           "in_window": in_window(cfg["window"]), "candidate": None, "action": "none", "reason": ""}
    if channel.get("channel") != "stable":
        out["reason"] = ("Der Autopilot spielt nur Releases ein (Kanal „Stabil“). Auf diesem Kanal bleibt "
                         "es beim Hinweis.")
        return out
    latest = await updater.latest_release(force=force)
    if not latest or compare_versions(latest.get("tag"), installed) != 1:
        out["reason"] = "RIMPERIO ist aktuell."
        return out
    c = classify(installed, latest)
    out["candidate"] = c
    tag = c["tag"]
    if tag in (st.get("failed") or []):
        out.update(action="blocked", reason=f"{tag} ist beim letzten Versuch fehlgeschlagen (Rückfall). "
                                             "Bitte von Hand einspielen oder das Protokoll ansehen.")
    elif tag in (st.get("skipped") or []):
        out.update(action="skipped", reason=f"{tag} wurde übersprungen.")
    elif c["needs_approval"] and tag not in (st.get("approved") or []):
        out.update(action="await_approval", reason=("Hauptversion – " if c["level"] == "major" else "")
                   + f"{tag} braucht eine Freigabe (Oberfläche oder App).")
    elif not cfg.get("enabled"):
        out.update(action="manual", reason="Autopilot ist aus – Update nur von Hand.")
    elif tag in (st.get("approved") or []):
        out.update(action="install_now", reason=f"{tag} ist freigegeben.")
    elif c["level"] == "patch" and not cfg.get("auto_patch") or c["level"] == "minor" and not cfg.get("auto_minor"):
        out.update(action="manual", reason=f"{c['level'].upper()}-Updates sind auf „von Hand“ gestellt.")
    elif c["security"] and cfg.get("security_now"):
        out.update(action="install_now", reason=f"Sicherheits-Release {tag} – wird sofort eingespielt.")
    elif out["in_window"]:
        out.update(action="install_now", reason=f"{tag} im Wartungsfenster.")
    else:
        w = cfg["window"]
        out.update(action="wait_window", reason=f"{tag} kommt im nächsten Wartungsfenster ({w['start']}–{w['end']}).")
    return out


# -----------------------------------------------------------------------------
# Handeln
# -----------------------------------------------------------------------------
async def _notify(title: str, body: str, level: str = "info", action: str = "", data: Optional[dict] = None,
                  key: str = "") -> None:
    from . import notify
    from .database import async_session
    try:
        async with async_session() as db:
            await notify.push(db, category="system", title=title, body=body, level=level, link="/updates",
                              action=action, data=data or {}, event="update_available", key=key or title)
    except Exception as exc:                                        # defensiv
        logger.warning("Meldung des Autopiloten nicht abgesetzt: %s", exc)


async def _resolve_approval(tag: str) -> None:
    from . import notify
    from .database import async_session
    try:
        async with async_session() as db:
            await notify.resolve(db, action="rimperio_update", match={"version": tag})
    except Exception:                                               # defensiv
        pass


async def approve(tag: str, user: str) -> dict:
    st = await load_state()
    if tag not in st["approved"]:
        st["approved"].append(tag)
    st["failed"] = [t for t in st.get("failed") or [] if t != tag]
    st["skipped"] = [t for t in st.get("skipped") or [] if t != tag]
    st["history"].append({"at": _now(), "event": "approved", "version": tag, "by": user})
    await _save_state(st)
    await _resolve_approval(tag)
    asyncio.create_task(tick())                       # sofort, nicht erst in 10 Minuten
    return {"approved": tag}


async def skip(tag: str, user: str) -> dict:
    st = await load_state()
    if tag not in st["skipped"]:
        st["skipped"].append(tag)
    st["history"].append({"at": _now(), "event": "skipped", "version": tag, "by": user})
    await _save_state(st)
    await _resolve_approval(tag)
    return {"skipped": tag}


async def _check_pending(st: dict) -> None:
    """Nach einem automatischen Update: hat es geklappt?"""
    p = st.get("pending")
    if not p:
        return
    from . import updater
    if compare_versions(settings.app_version, p["version"]) >= 0:
        st["history"].append({"at": _now(), "event": "installed", "version": p["version"]})
        st["pending"] = None
        st["approved"] = [t for t in st.get("approved") or [] if t != p["version"]]
        await _save_state(st)
        await _notify(f"RIMPERIO {p['version']} eingespielt", f"Der Autopilot hat RIMPERIO auf {p['version']} "
                      "aktualisiert. Alles läuft.", key=f"selfupdate:ok:{p['version']}")
        return
    run = await updater.read_run_state()
    started = datetime.fromisoformat(p["started_at"].rstrip("Z"))
    if run.get("status") == "running" and datetime.utcnow() - started < timedelta(hours=2):
        return
    if run.get("status") in ("failed", "error") or datetime.utcnow() - started > timedelta(minutes=45):
        st["failed"] = sorted(set((st.get("failed") or []) + [p["version"]]))
        st["history"].append({"at": _now(), "event": "failed", "version": p["version"],
                              "detail": (run.get("message") or "")[:300]})
        st["pending"] = None
        await _save_state(st)
        await _notify(f"Automatisches Update auf {p['version']} fehlgeschlagen",
                      f"Der Rückfall auf {settings.app_version} lief, RIMPERIO arbeitet weiter. {run.get('message') or ''} "
                      "Bitte unter RIMPERIO-Server → Updates das Protokoll ansehen; die Version wird nicht noch "
                      "einmal automatisch versucht.", level="critical", key=f"selfupdate:fail:{p['version']}")


def _due(last: Optional[str], hours: float) -> bool:
    return not last or datetime.utcnow() - datetime.fromisoformat(last.rstrip("Z")) >= timedelta(hours=hours)


async def _images(cfg: dict, st: dict) -> None:
    """Fremde Images: neue Staende desselben Tags holen - sofort oder im Wartungsfenster."""
    if not cfg.get("images"):
        return
    if cfg.get("images_now"):
        if not _due(st.get("last_images"), IMAGE_CHECK_HOURS):
            return
    elif not in_window(cfg["window"]) or not _due(st.get("last_images"), 20):
        return
    from . import containers
    st["last_images"] = _now()
    await _save_state(st)
    try:
        data = await containers.check_updates(force=True)
    except Exception as exc:                                        # defensiv
        logger.warning("Autopilot: Image-Prüfung fehlgeschlagen: %s", exc)
        return
    done, failed = [], []
    for item in data.get("containers") or []:
        if not (item.get("update") or {}).get("update_available"):
            continue
        comp = item.get("component") or ""
        if not cfg.get("images_db") and re.search(r"(?i)postgres|mariadb|mysql|mongo|redis|valkey", item.get("image") or ""):
            continue
        try:
            await containers.pull_and_recreate(comp)
            done.append(comp)
        except Exception as exc:
            failed.append(f"{comp}: {exc}")
    if done or failed:
        st = await load_state()
        st["history"].append({"at": _now(), "event": "images", "done": done, "failed": failed[:5]})
        await _save_state(st)
        await _notify("Fremde Images aktualisiert" if not failed else "Fremde Images: nicht alle aktualisiert",
                      ("Aktualisiert: " + ", ".join(done) if done else "") + ("\nFehler: " + "; ".join(failed) if failed else ""),
                      level="warning" if failed else "info", key=f"selfupdate:images:{_now()[:10]}")


REMINDER_KIND = "server_update_daily"


async def _daily_reminder(cfg: dict, p: dict) -> None:
    """Einmal am Tag: Gibt es ein Server-Update, kommt es per App-Push in Erinnerung.

    Nur Eingang und App (kein `event`): Mail/Telegram melden den neuen Stand
    schon einmal beim Erscheinen (updater.announce_if_new) - taeglich dort
    nachzuhaken waere Laerm.
    """
    from . import notify, updater
    from .database import async_session
    from .models import Notification
    st = await load_state()
    day = reminder_due(cfg, st.get("last_reminder"))
    if not day or st.get("pending"):
        return
    status = await updater.version_check(force=False)
    if not status.get("update_available"):
        return
    if p.get("action") == "install_now" or (await updater.read_run_state()).get("status") == "running":
        return                                        # wird gerade eingespielt
    remote, local = status.get("remote") or {}, status.get("local") or {}
    available = remote.get("version") or remote.get("commit_short") or "?"
    if any(compare_versions(available, t) == 0 for t in st.get("skipped") or []):
        return
    installed = local.get("version") or settings.app_version
    c = p.get("candidate") or {}
    approval = p.get("action") == "await_approval" and compare_versions(c.get("tag"), available) == 0
    if approval:
        hint = "Wartet auf deine Freigabe – hier in der App oder unter RIMPERIO-Server → Updates."
    elif p.get("action") == "wait_window":
        hint = p.get("reason") or ""
    else:
        hint = "Einspielen unter RIMPERIO-Server → Updates."
    note = (remote.get("commit_message") or "").strip().splitlines()[:1]
    body = f"Installiert: {installed}, verfügbar: {available}." + (f" {note[0][:200]}" if note and not c else "")
    body += f" {hint}" + (" Enthält Sicherheitskorrekturen." if c.get("security") else "")
    data = {"kind": REMINDER_KIND, "version": c.get("tag") if approval else available, "installed": installed}
    try:
        async with async_session() as db:
            # Die Erinnerung vom Vortag ist durch die neue ueberholt.
            old = (await db.execute(select(Notification).where(
                Notification.category == "system", Notification.link == "/updates",
                Notification.read_at.is_(None)))).scalars().all()
            for n in old:
                if (n.data or {}).get("kind") == REMINDER_KIND:
                    n.read_at = datetime.utcnow()
            await notify.push(db, category="system", title=f"Server-Update verfügbar: {available}", body=body,
                              level="warning" if c.get("security") else "info", link="/updates",
                              action="rimperio_update" if approval else "", data=data, tenant_id=None)
    except Exception as exc:                                        # defensiv
        logger.warning("Tägliche Update-Erinnerung nicht abgesetzt: %s", exc)
        return
    st = await load_state()
    st["last_reminder"] = day
    await _save_state(st)


# -----------------------------------------------------------------------------
# Basis-Images der eigenen Container
# -----------------------------------------------------------------------------
_FROM = re.compile(r"(?im)^\s*FROM\s+(?:--platform=\S+\s+)?(\S+)")


async def base_images() -> list:
    """Das Basis-Image der letzten Stufe jedes eigenen Dockerfiles (das laeuft spaeter wirklich)."""
    from . import hostexec
    d = hostexec.host_paths()["install_dir"]
    out = []
    for svc in ("backend", "frontend", "syslog"):
        r = await hostexec.run_host(["cat", f"{d}/server/{svc}/Dockerfile"], timeout=10.0)
        found = _FROM.findall(r.stdout or "") if r.ok else []
        if found and found[-1] not in out:
            out.append(found[-1])
    return out


async def _check_base_pending(st: dict) -> None:
    """Ist das Auffrischen der Basis-Images durch? Ergebnis merken und melden."""
    p = st.get("base_pending")
    if not p:
        return
    from . import updater
    run = await updater.read_run_state()
    started = datetime.fromisoformat(p["started_at"].rstrip("Z"))
    if run.get("status") == "running" and datetime.utcnow() - started < timedelta(hours=2):
        return
    ok = run.get("action") == "refresh" and run.get("status") == "success"
    # Auch nach einem Fehlschlag merken: derselbe Stand wird nicht alle 6 Stunden
    # erneut versucht - der naechste neue Stand aus der Registry schon.
    st["base_digests"] = {**(st.get("base_digests") or {}), **(p.get("digests") or {})}
    st["base_pending"] = None
    msg = (run.get("message") or "")[:300]
    st["history"].append({"at": _now(), "event": "base_images" if ok else "base_images_failed",
                          "images": p.get("images") or [], "detail": msg})
    await _save_state(st)
    if not ok:
        await _notify("Basis-Images: Auffrischen fehlgeschlagen",
                      f"{', '.join(p.get('images') or [])}: {msg} RIMPERIO läuft mit den bisherigen Images weiter.",
                      level="warning", key=f"selfupdate:base:fail:{_now()[:10]}")
    elif "nichts zu tun" not in msg:
        await _notify("Sicherheitsupdates der eigenen Container eingespielt",
                      f"Neue Basis-Images ({', '.join(p.get('images') or [])}) – Backend, Frontend und Syslog "
                      "laufen neu gebaut.", key=f"selfupdate:base:ok:{_now()[:13]}")


async def _base_images(cfg: dict, st: dict) -> None:
    """Neuer Stand von nginx:alpine, python:3.12-slim ...? Dann die eigenen Container sofort neu bauen."""
    if not cfg.get("base_images") or st.get("pending") or st.get("base_pending") \
            or not _due(st.get("last_base"), IMAGE_CHECK_HOURS):
        return
    from . import containers, hostexec, updater
    if not hostexec.nsenter_available():
        return
    st["last_base"] = _now()
    await _save_state(st)
    digests = {}
    for img in await base_images():
        digest, error = await containers.remote_digest(img)
        if digest and not error:
            digests[img] = digest
    known = st.get("base_digests") or {}
    changed = [img for img, dg in digests.items() if known.get(img) != dg]
    if not changed or (await updater.read_run_state()).get("status") == "running":
        return
    res = await updater.start_run("refresh")
    st = await load_state()
    if res.get("started"):
        st["base_pending"] = {"digests": digests, "images": changed, "started_at": _now()}
        logger.warning("Autopilot: neue Basis-Images %s - eigene Container werden neu gebaut", ", ".join(changed))
    else:
        st["history"].append({"at": _now(), "event": "base_not_started", "detail": (res.get("error") or "")[:300]})
    await _save_state(st)


# -----------------------------------------------------------------------------
# Host-Betriebssystem: die Werkzeuge der Distribution, nichts Eigenes
# -----------------------------------------------------------------------------
HOST_SECURITY_SCRIPT = r"""set -e
REBOOT="$1"; REBOOT_TIME="$2"
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  need=""
  dpkg -s unattended-upgrades >/dev/null 2>&1 || need="unattended-upgrades"
  dpkg -s needrestart >/dev/null 2>&1 || need="$need needrestart"
  if [ -n "$need" ]; then apt-get update -qq; apt-get install -y -qq $need; fi
  cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF
  cat > /etc/apt/apt.conf.d/52rimperio-unattended <<EOF
// RIMPERIO (Autopilot): Sicherheitsupdates der Distribution und die Docker-Engine
// taeglich von selbst. Wird neu geschrieben, wenn sich die Einstellung aendert.
Unattended-Upgrade::Origins-Pattern { "origin=Docker"; };
Unattended-Upgrade::Automatic-Reboot "$REBOOT";
Unattended-Upgrade::Automatic-Reboot-Time "$REBOOT_TIME";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
EOF
  # Dienste, die eine gepatchte Bibliothek (OpenSSL, glibc ...) geladen haben,
  # gleich neu starten - sonst laeuft der alte Code weiter.
  mkdir -p /etc/needrestart/conf.d
  echo "\$nrconf{restart} = 'a';" > /etc/needrestart/conf.d/rimperio.conf
  systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true
  echo "OK: unattended-upgrades (Sicherheitsupdates und Docker täglich, Neustart: $REBOOT $REBOOT_TIME)"
elif command -v dnf >/dev/null 2>&1; then
  rpm -q dnf-automatic >/dev/null 2>&1 || rpm -q dnf5-plugin-automatic >/dev/null 2>&1 \
    || dnf install -y -q dnf-automatic >/dev/null 2>&1 || dnf install -y -q dnf5-plugin-automatic >/dev/null
  if [ "$REBOOT" = "true" ]; then RB="when-needed"; else RB="never"; fi
  mkdir -p /etc/dnf
  cat > /etc/dnf/automatic.conf <<EOF
# RIMPERIO (Autopilot): Sicherheitsupdates taeglich von selbst einspielen.
[commands]
upgrade_type = security
download_updates = yes
apply_updates = yes
reboot = $RB
[emitters]
emit_via = stdio
EOF
  systemctl enable --now dnf-automatic.timer >/dev/null 2>&1 \
    || systemctl enable --now dnf5-automatic.timer >/dev/null 2>&1 || true
  echo "OK: dnf-automatic (Sicherheitsupdates täglich, Neustart: $RB)"
else
  echo "UNSUPPORTED: weder apt noch dnf - Sicherheitsupdates des Hosts bitte selbst einrichten"
fi
"""


async def _ensure_host_security(cfg: Optional[dict] = None) -> dict:
    from . import hostexec
    cfg = cfg or await load_config()
    reboot = "true" if cfg.get("host_reboot") else "false"
    when = (cfg.get("window") or {}).get("start") or "03:00"
    if not hostexec.nsenter_available():
        res = {"ok": False, "message": "Kein Zugriff auf den Host (gehärtetes Compose)."}
    else:
        r = await hostexec.run_host(["sh", "-c", HOST_SECURITY_SCRIPT, "rimperio", reboot, when], timeout=900.0)
        out = (r.stdout or "").strip().splitlines()[-1:] or [""]
        ok = r.ok and out[0].startswith("OK")
        res = {"ok": ok, "message": out[0] if (ok or out[0]) else (r.stderr or r.error or "fehlgeschlagen")[-300:]}
    st = await load_state()
    st["host_security"] = {**res, "at": _now(), "rev": HOST_SECURITY_REV, "reboot": reboot, "time": when}
    await _save_state(st)
    return res


async def tick() -> dict:
    from . import updater
    st = await load_state()
    await _check_pending(st)
    st = await load_state()
    p = await plan(force=False)
    st["last_check"] = _now()
    c = p.get("candidate")
    if p["action"] == "await_approval" and c and st.get("awaiting") != c["tag"]:
        st["awaiting"] = c["tag"]
        await _save_state(st)
        await _notify(f"RIMPERIO {c['tag']} wartet auf Freigabe",
                      (f"Installiert: {p['installed']}. {c['name']}. "
                       + ("Hauptversion – kann Inkompatibles enthalten. " if c["level"] == "major" else "")
                       + ("Enthält Sicherheitskorrekturen. " if c["security"] else "")
                       + "Freigeben in der App oder unter RIMPERIO-Server → Updates."),
                      level="critical" if c["security"] else "warning", action="rimperio_update",
                      data={"version": c["tag"], "level": c["level"], "security": c["security"]},
                      key=f"selfupdate:approve:{c['tag']}")
    elif p["action"] == "install_now" and c and not st.get("pending"):
        run = await updater.read_run_state()
        if run.get("status") != "running":
            res = await updater.start_run("apply", database_backup=True, ref=c["tag"])
            if res.get("started"):
                st["pending"] = {"version": c["tag"], "started_at": _now(), "reason": p["reason"]}
                st["history"].append({"at": _now(), "event": "started", "version": c["tag"], "reason": p["reason"]})
                logger.warning("Autopilot: Update auf %s gestartet (%s)", c["tag"], p["reason"])
            else:
                st["history"].append({"at": _now(), "event": "not_started", "version": c["tag"],
                                      "detail": (res.get("error") or "")[:300]})
    await _save_state(st)
    cfg = await load_config()
    try:
        await _daily_reminder(cfg, p)
    except Exception as exc:                                        # defensiv
        logger.warning("Autopilot: Update-Erinnerung: %s", exc)
    await _images(cfg, await load_state())
    await _check_base_pending(await load_state())
    await _base_images(cfg, await load_state())
    hs = (await load_state()).get("host_security") or {}
    if cfg.get("host_security") and (hs.get("rev") != HOST_SECURITY_REV
                                     or not hs.get("ok") and _due(hs.get("at"), 24)):
        await _ensure_host_security(cfg)
    return p


async def loop() -> None:
    await asyncio.sleep(90)
    while True:
        try:
            await tick()
        except Exception as exc:                                    # defensiv
            logger.warning("Autopilot: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
