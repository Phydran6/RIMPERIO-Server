# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - Gesicherte Kontakte, Termine und SMS in gängigen Formaten (vCard, iCalendar, XML): lesbar auch ohne RIMPERIO
# ==============================================================================
"""
Die Handys sichern Kontakte und Kalender in eigenem JSON (``android-agent/…/Records.kt``), damit beim Zurückholen nichts
verloren geht. Für den Notfall ohne Server liegen in der Datei an den Backup-Orten (``export``) dieselben Angaben noch
einmal als ``kontakte.vcf``, je Kalender als ``….ics`` und als ``sms.xml``. Zurückgelesen werden sie hier nie.

Für SMS gibt es keine Norm. ``sms.xml`` ist so aufgebaut, wie es die verbreitete App „SMS Backup & Restore“ liest:
https://synctech.com.au/sms-backup-restore/fields-in-xml-backup-files/
"""
from __future__ import annotations

import gzip
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Tuple
from xml.sax.saxutils import quoteattr
from zoneinfo import ZoneInfo

ITEM = "vnd.android.cursor.item/"
_PHONES = {"1": "HOME", "2": "CELL", "3": "WORK", "4": "WORK,FAX", "5": "HOME,FAX", "6": "PAGER", "17": "WORK,CELL"}
_PLACES = {"1": "HOME", "2": "WORK"}


def load(raw: bytes, name: str) -> List[Dict[str, Any]]:
    """Liste ``name`` aus einem gesicherten Stand: ``contacts``, ``messages``, ``calendars`` oder ``events`` (nennt seinen ``calendar``)."""
    data = json.loads(gzip.decompress(raw))
    return [row for row in data.get(name) or [] if isinstance(row, dict)]


def _text(value: Any) -> str:
    return re.sub(r"\r\n|\r|\n", r"\\n", re.sub(r"([\\;,])", r"\\\1", str(value or "")))


def _fold(lines: Iterable[str]) -> str:
    """Höchstens 75 Bytes je Zeile, der Rest eingerückt darunter - so verlangen es beide Formate."""
    out: List[str] = []
    for line in lines:
        part, size = "", 0
        for char in line:
            wide = len(char.encode("utf-8"))
            if size + wide > 75:
                out.append(part)
                part, size = " ", 1
            part, size = part + char, size + wide
        out.append(part)
    return "\r\n".join(out) + "\r\n"


# =============================================================================
# Kontakte
# =============================================================================
def _card(contact: Dict[str, Any]) -> List[str]:
    rows = [r for r in contact.get("rows") or [] if isinstance(r, dict)]

    def of(kind: str) -> List[Dict[str, Any]]:
        return [r for r in rows if r.get("kind") == ITEM + kind]

    def typed(name: str, row: Dict[str, Any], types: Dict[str, str]) -> str:
        kind = types.get(str(row.get("data2") or ""))
        return f"{name};TYPE={kind}" if kind else name

    name = next(iter(of("name")), {})
    company = next(iter(of("organization")), {})
    shown = next((str(v) for v in (name.get("data1"), " ".join(str(name[k]) for k in ("data2", "data5", "data3") if name.get(k)), company.get("data1"),
                                   *(r.get("data1") for r in of("nickname") + of("phone_v2") + of("email_v2"))) if v), "Ohne Namen")
    out = ["BEGIN:VCARD", "VERSION:3.0", "N:" + ";".join(_text(name.get(k)) for k in ("data3", "data2", "data5", "data4", "data6")), f"FN:{_text(shown)}"]
    out += [f"{typed('TEL', r, _PHONES)}:{_text(r['data1'])}" for r in of("phone_v2") if r.get("data1")]
    out += [f"{typed('EMAIL', r, _PLACES)}:{_text(r['data1'])}" for r in of("email_v2") if r.get("data1")]
    out += [f"{typed('ADR', r, _PLACES)}:" + ";".join(_text(r.get(k)) for k in ("data5", "data6", "data4", "data7", "data8", "data9", "data10"))
            for r in of("postal-address_v2")]
    if company:
        out.append("ORG:" + ";".join(_text(company.get(k)) for k in ("data1", "data5")))
        out += [f"TITLE:{_text(company['data4'])}"] if company.get("data4") else []
    for field, kind in (("NICKNAME", "nickname"), ("URL", "website"), ("NOTE", "note")):
        out += [f"{field}:{_text(r['data1'])}" for r in of(kind) if r.get("data1")]
    out += [f"BDAY:{_text(r['data1'])}" for r in of("contact_event") if str(r.get("data2")) == "3" and r.get("data1")][:1]
    if groups := [_text(g) for g in contact.get("groups") or [] if g]:
        out.append("CATEGORIES:" + ",".join(groups))
    if photo := contact.get("photo"):
        kind = "PNG" if str(photo).startswith("iVBOR") else "JPEG"
        out.append(f"PHOTO;ENCODING=b;TYPE={kind}:{photo}")
    return [*out, "END:VCARD"]


def vcards(raw: bytes) -> bytes:
    return _fold(line for contact in load(raw, "contacts") for line in _card(contact)).encode("utf-8")


# =============================================================================
# Kalender
# =============================================================================
def _moment(name: str, at: int, all_day: bool, zone: str) -> str:
    """Serien behalten ihre Zeitzone, sonst verschöbe sie die Sommerzeit; einzelne Termine stehen in Weltzeit."""
    moment = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=at)
    if all_day:
        return f"{name};VALUE=DATE:{moment:%Y%m%d}"
    if zone:
        return f"{name};TZID={zone}:{moment.astimezone(ZoneInfo(zone)):%Y%m%dT%H%M%S}"
    return f"{name}:{moment:%Y%m%dT%H%M%SZ}"


def _zone(name: Any) -> str:
    try:
        return str(name) if name and ZoneInfo(str(name)) else ""
    except (KeyError, ValueError, OSError):
        return ""


def _event(event: Dict[str, Any], uids: Dict[Any, str], stamp: str) -> List[str]:
    first = uids.get(event.get("original"))
    whole, zone = bool(event.get("all_day")), _zone(event.get("zone")) if event.get("rrule") or event.get("rdate") or first else ""
    out = ["BEGIN:VEVENT", f"UID:{first or uids[event.get('id')]}", f"DTSTAMP:{stamp}", _moment("DTSTART", int(event["start"]), whole, zone)]
    if event.get("end"):
        out.append(_moment("DTEND", int(event["end"]), whole, zone))
    elif event.get("duration"):
        # Android schreibt „P3600S“, die Norm verlangt „PT3600S“.
        out.append("DURATION:" + re.sub(r"^P(\d+)S$", r"PT\1S", str(event["duration"])))
    if first and event.get("original_time") is not None:
        out.append(_moment("RECURRENCE-ID", int(event["original_time"]), whole, zone))
    out += [f"{field}:{_text(event[key])}" for field, key in (("SUMMARY", "title"), ("LOCATION", "place"), ("DESCRIPTION", "description")) if event.get(key)]
    out += [f"{field}:{line}" for field, key in (("RRULE", "rrule"), ("RDATE", "rdate"), ("EXDATE", "exdate"))
            for line in str(event.get(key) or "").splitlines() if line]
    if event.get("status") == 2:
        out.append("STATUS:CANCELLED")
    for alarm in event.get("alarms") or []:
        if isinstance(alarm, list) and alarm and type(alarm[0]) is int and alarm[0] >= 0:
            out += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_text(event.get('title')) or 'Termin'}", f"TRIGGER:-PT{alarm[0]}M", "END:VALARM"]
    return [*out, "END:VEVENT"]


def calendars(raw: bytes) -> List[Tuple[str, bytes]]:
    """Je Kalender (Name, Datei). Die Namen taugen als Dateiname und kommen nicht doppelt vor."""
    out: Dict[str, bytes] = {}
    found: Dict[Any, List[Dict[str, Any]]] = defaultdict(list)
    for event in load(raw, "events"):
        if type(event.get("start")) is int:
            found[event.get("calendar")].append(event)
    for calendar in load(raw, "calendars"):
        title = str(calendar.get("name") or calendar.get("account") or "Kalender")
        plain = re.sub(r"[^\w .-]+", "_", title).strip(" .")[:60] or "Kalender"
        name = next(n for n in (plain, *(f"{plain} {i}" for i in range(2, 1000))) if n not in out)
        events = found[calendar.get("id")]
        uids = {e.get("id"): f"{calendar.get('id')}-{e.get('id')}@rimperio" for e in events}
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//RIMPERIO//Handy-Sicherung//DE", f"X-WR-CALNAME:{_text(title)}"]
        for event in events:
            lines += _event(event, uids, "19700101T000000Z")
        out[name] = _fold([*lines, "END:VCALENDAR"]).encode("utf-8")
    return list(out.items())


# =============================================================================
# SMS
# =============================================================================
_NOT_XML = re.compile("[^\\t\\n\\r\\x20-\\uD7FF\\uE000-\\uFFFD\\U00010000-\\U0010FFFF]")


def smses(raw: bytes) -> bytes:
    rows = [row for row in load(raw, "messages") if type(row.get("at")) is int]
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>', f'<smses count="{len(rows)}">']
    for row in rows:
        at = (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=row["at"])).astimezone(ZoneInfo("Europe/Berlin"))
        fields = {"protocol": 0, "address": row.get("number") or "", "date": row["at"], "type": row.get("type"), "subject": "null", "body": row.get("text") or "",
                  "toa": "null", "sc_toa": "null", "service_center": "null", "read": 0 if row.get("unread") else 1, "status": -1, "locked": 0,
                  "date_sent": row.get("sent") or 0, "readable_date": f"{at:%d.%m.%Y %H:%M:%S}"}
        out.append("  <sms " + " ".join(f"{key}={quoteattr(_NOT_XML.sub('', str(value)))}" for key, value in fields.items()) + " />")
    return "\n".join([*out, "</smses>", ""]).encode("utf-8")
