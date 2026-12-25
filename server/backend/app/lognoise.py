# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Rauschfilter: bekannte Routine-Zeilen erkennen, bevor
#               sie gespeichert werden (Regeln: lognoise.json)
# ==============================================================================
"""
Der Rauschfilter kennt die Zeilen, die ein Rechner im Normalbetrieb hundertfach
am Tag schreibt und die niemand liest: Cron-Aufrufe, Sitzungen auf/zu, die
Zwischenschritte von systemd, virtuelle Netzwerkkarten der Container,
Netzwerkanmeldungen unter Windows ...

Er wirkt an drei Stellen mit denselben Regeln:

* im **Agent**, bevor er etwas uebertraegt (agent/internal/core/lognoise.go),
* im **Syslog-Empfaenger** (server/syslog/, Kopie dieser Datei),
* beim **HTTPS-Empfang** (logingest.py) - fuer aeltere Agents und Sammler.

Stufen: ``standard`` (Voreinstellung) laesst bekannte Routine weg, ``strict``
behaelt von Info/Hinweis/Debug nur Sicherheitsrelevantes (``important``),
``off`` laesst alles durch.

Zwei Zusagen, auf denen alles beruht: Warnungen und Fehler laesst der Filter
stehen, wenn eine Regel sie nicht ausdruecklich nennt (``"levels": "any"``). Und
eine Regel fuer ein ganzes Programm (ohne Textmuster) gilt nie fuer Zeilen, die
nach einem Problem klingen (``trouble``).

Diese Datei braucht nur die Standardbibliothek - der Syslog-Empfaenger nutzt sie
unveraendert mit. Nach Aenderungen: ``bash scripts/lognoise.sh sync``.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

MODES = ("standard", "strict", "off")
INFO_AND_BELOW = frozenset(("debug", "info", "informational"))
LOW_LEVELS = INFO_AND_BELOW | {"notice"}

# Rauschen erkennt man am Anfang der Meldung. Die Grenze haelt die Ausdruecke
# auch bei Meldungen von 64 KB schnell.
LIMIT = 2000

# Manche Geraete schicken die Uhr des Kernels mit: "[   12.345678] usb 1-1: ..."
_KERNEL_TIME = re.compile(r"\[\s*(\d+)\.\d+\]\s*")


def _regex(pattern: Optional[str]) -> Optional["re.Pattern[str]"]:
    # ASCII: \d, \w und \b gelten damit genau wie in Go.
    return re.compile(pattern, re.ASCII) if pattern else None


class Rule:
    """Eine Regel aus lognoise.json."""
    __slots__ = ("id", "drop", "levels", "contains", "message", "unless", "trouble", "uptime_max",
                 "programs", "prefixes", "source", "channel", "channel_unless", "providers", "events", "other_events")

    def __init__(self, raw: Dict[str, Any], trouble: Optional["re.Pattern[str]"] = None) -> None:
        self.id: str = raw.get("id", "")
        self.drop: bool = raw.get("action", "drop") == "drop"        # sonst: als Info weiterfuehren
        self.levels: str = raw.get("levels", "low")                  # low | any | debug
        self.contains: Tuple[str, ...] = tuple(raw.get("contains") or ())    # eines davon genuegt
        self.message = _regex(raw.get("message"))
        self.unless = _regex(raw.get("except"))
        self.uptime_max: Optional[int] = raw.get("uptime_max")
        # Fuer welche Zeilen kommt sie infrage? Programm (Linux, Syslog) ...
        names = raw.get("programs") or ()
        self.programs = frozenset(n for n in names if not n.endswith("*"))
        self.prefixes = tuple(n[:-1] for n in names if n.endswith("*"))     # "*" allein: jedes
        self.source = _regex(raw.get("source"))
        # ... oder Kanal, Anbieter und Ereignis (Windows)
        self.channel = _regex(raw.get("channel"))
        self.channel_unless = _regex(raw.get("channel_except"))
        self.providers: Dict[str, frozenset] = {name: frozenset(ids) for name, ids in (raw.get("providers") or {}).items()}
        self.events = frozenset(raw["events"]) if raw.get("events") else None
        self.other_events = frozenset(raw["events_except"]) if raw.get("events_except") else None
        self.trouble = trouble if names and self.message is None else None

    def for_program(self, program: str, source: str) -> bool:
        return ((program in self.programs or program.startswith(self.prefixes))
                and (self.source is None or self.source.search(source) is not None))

    def for_channel(self, channel: str, provider: str) -> Tuple[bool, Optional[frozenset]]:
        """Gilt sie fuer diese Quelle - und wenn ja, nur fuer welche Ereignisse?"""
        if (self.channel is None or not self.channel.search(channel)
                or (self.channel_unless is not None and self.channel_unless.search(channel))):
            return False, None
        if not self.providers:
            return True, self.events
        ids = self.providers.get(provider)
        if ids is None:
            ids = next((found for name, found in self.providers.items()
                        if name.endswith("*") and provider.startswith(name[:-1])), None)
        return ids is not None, ids or None                         # leer = alle Ereignisse

    def hits(self, text: str, uptime: Optional[int]) -> bool:
        if self.uptime_max is not None and (uptime is None or uptime > self.uptime_max):
            return False
        if self.contains and not any(part in text for part in self.contains):
            return False
        if self.message is not None:
            if not self.message.search(text):
                return False
        elif self.trouble is not None and self.trouble.search(text):
            return False
        return self.unless is None or not self.unless.search(text)


# Alles Uebrige unterhalb von Warnung, wenn die Stufe "strict" gilt.
STRICT = Rule({"id": "strict"})

# (Regel, nur diese Ereignisse, alle ausser diesen)
_Candidate = Tuple[Rule, Optional[frozenset], Optional[frozenset]]


class NoiseFilter:
    """Prueft Zeilen gegen die Regeln. ``check`` kostet im Normalfall einen
    Blick in ein Woerterbuch: Welche Regeln fuer eine Quelle infrage kommen,
    steht nach der ersten Zeile fest."""

    MAX_SOURCES = 5000

    def __init__(self, doc: Dict[str, Any], mode: str = "standard", keep: Iterable[str] = ()) -> None:
        self.doc = doc
        trouble = _regex(doc.get("trouble"))
        self.rules: List[Rule] = [Rule(raw, trouble) for raw in doc["rules"]]
        self.important: List[Rule] = [Rule(raw) for raw in doc.get("important", ())]
        self.ids = frozenset(rule.id for rule in self.rules)
        self._known: Dict[Tuple[str, bool], tuple] = {}
        self.configure(mode, keep)

    def configure(self, mode: str, keep: Iterable[str] = ()) -> None:
        """Stufe und Regeln, deren Zeilen trotzdem gespeichert werden."""
        self.mode = mode if mode in MODES else MODES[0]
        self.keep = frozenset(keep or ()) & self.ids

    def _candidates(self, source: str, windows: bool) -> tuple:
        low = (source or "").lower()
        head, _, last = low.rpartition("/")

        def pick(rules: List[Rule]) -> Tuple[_Candidate, ...]:
            found: List[_Candidate] = []
            for rule in rules:
                if windows:
                    match, ids = rule.for_channel(head, last)
                    if match:
                        found.append((rule, ids, rule.other_events))
                elif rule.for_program(last, low):
                    found.append((rule, None, None))
            return tuple(found)

        noise = pick(self.rules)
        entry = (noise, any(c[0].levels == "any" for c in noise), pick(self.important), last == "kernel")
        if len(self._known) >= self.MAX_SOURCES:                    # Absender mit staendig neuen Namen
            self._known.clear()
        self._known[(source, windows)] = entry
        return entry

    def check(self, source: str, level: str, message: str, event_id: Optional[int] = None,
              uptime: Optional[int] = None) -> Optional[Rule]:
        """Die Regel, die diese Zeile trifft - oder None: ganz normal speichern.

        Bei ``rule.drop`` faellt die Zeile weg, sonst gilt sie nur noch als Info.
        ``uptime``: Sekunden seit dem Hochfahren, soweit bekannt."""
        if self.mode == "off":
            return None
        windows = event_id is not None
        noise, any_level, important, kernel = (self._known.get((source, windows))
                                               or self._candidates(source, windows))
        level = (level or "").lower()
        low = level in LOW_LEVELS
        if not low and not any_level:
            return None
        found: Optional[Rule] = None
        text = (message or "")[:LIMIT]
        if kernel and text[:1] == "[":
            clock = _KERNEL_TIME.match(text)
            if clock:
                text = text[clock.end():]
                if uptime is None:
                    uptime = int(clock.group(1))
        for rule, events, others in noise:
            if rule.levels != "any" and (not low or (rule.levels == "debug" and level != "debug")):
                continue
            if (events is not None and event_id not in events) or (others is not None and event_id in others):
                continue
            if rule.hits(text, uptime):
                if rule.id in self.keep:
                    return None
                if rule.drop:
                    return rule
                found = rule if level not in INFO_AND_BELOW else None   # ist schon Info: nichts zu tun
                break
        if self.mode == "strict" and (low or found):
            for rule, events, _ in important:
                if (events is None or event_id in events) and rule.hits(text, uptime):
                    return found
            return STRICT
        return found


def load(path: Optional[str] = None) -> NoiseFilter:
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)), "lognoise.json")
    with open(path, encoding="utf-8") as fh:
        return NoiseFilter(json.load(fh))
