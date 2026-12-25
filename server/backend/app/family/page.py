# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: Seite des Kindes - wie viel Zeit ist noch, mehr Zeit erbitten
# ==============================================================================
"""Ohne Anmeldung, ohne JavaScript. Wer den Link hat, sieht nur Name und Restzeit und kann fragen - mehr nicht."""
from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Optional

from ..mdm.pages import _shell
from ..models import FamilyChild, FamilyEvent
from . import plan as plans

CHOICES = (15, 30, 60)
REASONS = {"pause": "Gerade ist Pause.", "time": "Jetzt ist keine Gerätezeit.", "limit": "Die Zeit für heute ist aufgebraucht."}


def clock(stamp: int, tz: str, now: datetime) -> str:
    when, today = datetime.fromtimestamp(stamp, plans.zone(tz)), now.astimezone(plans.zone(tz)).date()
    text = when.strftime("%H:%M Uhr")
    days = (when.date() - today).days
    return text if days == 0 else f"morgen, {text}" if days == 1 else f"{when.strftime('%d.%m.')}, {text}"


def ask(child: FamilyChild, verdict: plans.Verdict, now: datetime, last: Optional[FamilyEvent], sent: bool = False) -> str:
    if verdict.mode == "blocked":
        head = REASONS.get(verdict.reason, "Gerade gesperrt.")
        more = f"Weiter geht es: {clock(verdict.until, child.timezone, now)}" if verdict.until else ""
    elif verdict.mode == "learning":
        head, more = "Lernzeit", f"Bis {clock(verdict.until, child.timezone, now)} gehen nur die Lern-Apps."
    else:
        head = f"Noch {verdict.left} Minuten" if verdict.left is not None else "Du hast Zeit"
        more = f"Heute bis {clock(verdict.until, child.timezone, now)}" if verdict.until else ""
    body = [f"<h1>Hallo {escape(child.name)}</h1><div class=\"card\"><h2>{escape(head)}</h2><p>{escape(more)}</p></div>"]
    if last is not None and last.status == "open":
        body.append("<div class=\"card\"><h2>" + ("Gefragt!" if sent else "Deine Frage ist unterwegs") + "</h2><p>"
                    "Deine Eltern haben eine Nachricht bekommen. Lade die Seite neu, um die Antwort zu sehen.</p></div>")
        return _shell("Mehr Zeit", "".join(body))
    if last is not None and last.status in ("approved", "denied"):
        given = (last.data or {}).get("given")
        body.append(f"<div class=\"card\"><p>{'Ja: ' + str(given) + ' Minuten mehr.' if last.status == 'approved' else 'Heute leider nicht.'}</p></div>")
    body.append("<form class=\"card\" method=\"post\"><h2>Mehr Zeit?</h2><label for=\"note\">Wofür? (freiwillig)</label>"
                "<input id=\"note\" name=\"note\" maxlength=\"200\" autocomplete=\"off\">")
    body.extend(f"<button class=\"go\" name=\"minutes\" value=\"{m}\">{m} Minuten</button>" for m in CHOICES)
    return _shell("Mehr Zeit", "".join(body) + "</form>")
