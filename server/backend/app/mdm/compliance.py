# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.30.00
# Beschreibung: RIMPERIO - Compliance: Anforderungen prüfen, Fristen setzen, Maßnahmen auslösen
# ==============================================================================
"""
Eine Regel nennt Anforderungen ("Code gesetzt", "mindestens iOS 26.2") und
Maßnahmen, die nach und nach greifen: sofort melden, nach einem Tag die Person
anschreiben, nach drei Tagen die Firmendaten entziehen.

Was RIMPERIO (noch) nicht weiß, ist kein Verstoß: ein frisch registriertes
iPhone hat seine Sicherheitsdaten erst nach ein paar Sekunden geschickt. Solange
steht die Regel auf „unbekannt“.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from . import catalog, commands, ddm, inventory

OK, BAD, UNKNOWN = "ok", "violation", "unknown"

RULES: Dict[str, Dict[str, Any]] = {
    "passcode": {"label": "Gerätecode gesetzt", "type": "bool", "platform": ""},
    "passcode_compliant": {"label": "Code entspricht den Vorgaben", "type": "bool", "platform": ""},
    "encryption": {"label": "Gerät verschlüsselt", "type": "bool", "platform": ""},
    "min_os_apple": {"label": "Mindestens iOS/iPadOS", "type": "version", "platform": "apple"},
    "min_os_android": {"label": "Mindestens Android", "type": "version", "platform": "android"},
    "security_patch_days": {"label": "Sicherheitspatch höchstens … Tage alt", "type": "int", "platform": "android",
                            "min": 30, "max": 730},
    "max_offline_days": {"label": "Meldet sich mindestens alle … Tage", "type": "int", "platform": "", "min": 1,
                         "max": 180},
    "no_root": {"label": "Nicht gerootet oder manipuliert", "type": "bool", "platform": "android"},
    "play_protect": {"label": "Google Play Protect eingeschaltet", "type": "bool", "platform": "android"},
    "supervised": {"label": "Betreut bzw. vollständig verwaltet", "type": "bool", "platform": ""},
    "no_beta": {"label": "Keine Vorabversion von iOS", "type": "bool", "platform": "apple"},
    "required_apps": {"label": "Diese Apps sind installiert", "type": "apps", "platform": ""},
    "forbidden_apps": {"label": "Diese Apps sind nicht installiert", "type": "apps", "platform": ""},
    "profiles_ok": {"label": "Alle Richtlinien sind umgesetzt", "type": "bool", "platform": ""},
}
ACTIONS: Dict[str, Dict[str, Any]] = {
    "alert": {"label": "Alarm und Meldung", "hint": "An die Administratoren."},
    "message": {"label": "Person auf dem Gerät hinweisen", "hint": "Nur Android (Benachrichtigung des Agents)."},
    "mail_user": {"label": "Person per E-Mail hinweisen", "hint": "Braucht eine Mailadresse am Gerät."},
    "lock": {"label": "Gerät sperren", "hint": "Einmal je Verstoß."},
    "quarantine": {"label": "Richtlinien entziehen",
                   "hint": "WLAN, Mail und VPN der Firma verschwinden, bis alles wieder stimmt. Richtlinien mit "
                           "„bleibt bei Verstoß“ sind ausgenommen."},
    "retire": {"label": "Aus der Verwaltung entlassen", "hint": "Entfernt Firmendaten endgültig. Private Daten bleiben."},
}
OLD_PATCH = "%Y-%m-%d"


def clean_rules(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in (values or {}).items():
        spec = RULES.get(key)
        if spec is None or value in (None, "", False, [], 0):
            continue
        if spec["type"] == "bool":
            out[key] = True
        elif spec["type"] == "int":
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{spec['label']}: bitte eine Zahl angeben.") from exc
            if not spec["min"] <= number <= spec["max"]:
                raise ValueError(f"{spec['label']}: {spec['min']} bis {spec['max']}.")
            out[key] = number
        elif spec["type"] == "version":
            if not catalog.VERSION.match(str(value).strip()):
                raise ValueError(f"{spec['label']}: bitte so angeben: 26.2")
            out[key] = str(value).strip()
        else:
            apps = [{"identifier": str(a.get("identifier") or "").strip()[:255], "name": str(a.get("name") or "")[:200]}
                    for a in value if isinstance(a, dict) and str(a.get("identifier") or "").strip()]
            if apps:
                out[key] = apps[:200]
    if not out:
        raise ValueError("Bitte mindestens eine Anforderung einschalten.")
    return out


def clean_actions(values: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for value in values or []:
        if value.get("do") not in ACTIONS:
            raise ValueError("Unbekannte Maßnahme.")
        out.append({"do": value["do"], "after_hours": max(0, min(24 * 90, int(value.get("after_hours") or 0)))})
    return sorted(out, key=lambda a: a["after_hours"])[:20]


def _yes(value: Optional[bool]) -> str:
    return UNKNOWN if value is None else OK if value else BAD


def check(device, rules: Dict[str, Any], *, apps: Optional[Dict[str, Any]] = None,
          profiles: Optional[List[Any]] = None, now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """Alle Anforderungen prüfen: [{rule, label, state, text}]. Rechnet nur, ändert nichts.

    ``apps``: Kennung -> installiert?; ``profiles``: Zustände der Richtlinien."""
    now, apple = now or datetime.utcnow(), commands.is_apple(device)
    security, out = device.security or {}, []
    present, compliant = inventory.passcode_state(device)

    def add(key: str, state: str, text: str = "") -> None:
        out.append({"rule": key, "label": RULES[key]["label"], "state": state, "text": text})

    for key, value in (rules or {}).items():
        spec = RULES.get(key)
        if spec is None or (spec["platform"] and spec["platform"] != ("apple" if apple else "android")):
            continue
        if key == "passcode":
            add(key, _yes(present), "Kein Code gesetzt" if present is False else "")
        elif key == "passcode_compliant":
            add(key, _yes(compliant), "Der Code ist zu einfach" if compliant is False else "")
        elif key == "encryption":
            state = security.get("encrypted")
            add(key, _yes(state), "Nicht verschlüsselt" if state is False else "")
        elif key in ("min_os_apple", "min_os_android"):
            if not device.os_version:
                add(key, UNKNOWN)
            else:
                good = catalog.version_tuple(device.os_version) >= catalog.version_tuple(value)
                add(key, OK if good else BAD, "" if good else f"{device.os_version} statt {value}")
        elif key == "security_patch_days":
            try:
                age = (now.date() - datetime.strptime(device.security_patch or "", OLD_PATCH).date()).days
            except ValueError:
                add(key, UNKNOWN)
                continue
            add(key, OK if age <= value else BAD, "" if age <= value else f"{age} Tage alt")
        elif key == "max_offline_days":
            if device.last_seen_at is None:
                add(key, UNKNOWN)
            else:
                days = (now - device.last_seen_at).days
                add(key, OK if days < value else BAD, "" if days < value else f"seit {days} Tagen ohne Kontakt")
        elif key == "no_root":
            state = security.get("rooted")
            add(key, _yes(None if state is None else not state), "Das Gerät ist gerootet" if state else "")
        elif key == "play_protect":
            state = security.get("play_protect")
            add(key, _yes(state), "Play Protect ist aus" if state is False else "")
        elif key == "supervised":
            add(key, _yes(bool(device.supervised)), "" if device.supervised else "Nicht betreut")
        elif key == "no_beta":
            state = ddm.pick((device.ddm or {}).get("status") or {}, "softwareupdate.beta-enrollment")
            add(key, OK if not state else BAD, f"Beta-Programm: {state}" if state else "")
        elif key in ("required_apps", "forbidden_apps"):
            if apps is None or device.inventory_at is None:
                add(key, UNKNOWN)
                continue
            need = key == "required_apps"
            wrong = [a.get("name") or a["identifier"] for a in value if bool(apps.get(a["identifier"])) != need]
            add(key, BAD if wrong else OK, ("Fehlt: " if need else "Installiert: ") + ", ".join(wrong[:5]) if wrong else "")
        elif key == "profiles_ok":
            wrong = [p for p in profiles or [] if p in ("failed", "partial")]
            waiting = [p for p in profiles or [] if p == "pending"]
            add(key, BAD if wrong else UNKNOWN if waiting else OK,
                f"{len(wrong)} Richtlinie(n) nicht umgesetzt" if wrong else "")
    return out


def summarize(results: List[Dict[str, Any]], violation_since: Optional[datetime], first_action_hours: int,
              now: Optional[datetime] = None) -> str:
    """ok | grace | violation | unknown."""
    now = now or datetime.utcnow()
    if any(r["state"] == BAD for r in results):
        hours = (now - (violation_since or now)).total_seconds() / 3600
        return "violation" if hours >= first_action_hours else "grace"
    if any(r["state"] == UNKNOWN for r in results):
        return "unknown"
    return "ok" if results else "unknown"


def due(actions: List[Dict[str, Any]], since: datetime, done: List[str], now: Optional[datetime] = None
        ) -> List[Dict[str, Any]]:
    """Maßnahmen, deren Zeit gekommen ist und die noch nicht liefen."""
    hours = ((now or datetime.utcnow()) - since).total_seconds() / 3600
    return [a for a in actions or [] if a["after_hours"] <= hours and f"{a['do']}@{a['after_hours']}" not in done]


def patch_age(patch: str, today: Optional[date] = None) -> Optional[int]:
    try:
        return ((today or datetime.utcnow().date()) - datetime.strptime(patch or "", OLD_PATCH).date()).days
    except ValueError:
        return None


def describe(results: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    wrong = [f"{r['label']}: {r['text']}" if r["text"] else r["label"] for r in results if r["state"] == BAD]
    return "; ".join(wrong)[:480], wrong
