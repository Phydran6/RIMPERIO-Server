# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.29.20.55.00
# Beschreibung: RIMPERIO - Gerät hinzufügen: was es zur Auswahl gibt und was in der Einladung per E-Mail steht
# ==============================================================================
"""
Eine Quelle für Web und App: ``options`` nennt die Arten von Geräten, die es in
dieser Betriebsart gibt, und was dafür noch fehlt. Family kennt kein
Arbeitsprofil; wer noch nichts gewählt hat, bekommt auch keines angeboten.

``send`` verschickt den Link. Wie es am Gerät weitergeht, steht schon in der
Mail - bei der Familie per Du, in der Firma per Sie.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import FamilyChild, MdmEnrollment, MdmGroup, MdmOrg
from . import agentapk, apns, enroll, groups
from . import org as orgs

logger = logging.getLogger("rimperio.mdm.invites")


def _kind(key: str, title: str, text: str, channel: str, *, ownership: str = "company", child: bool = False, best: bool = False,
          email: bool = False) -> Dict[str, Any]:
    """``child``: geht mit Kindersicherung, ``best``: vorausgewählt, ``email``: ohne Adresse geht es nicht."""
    return {"key": key, "title": title, "text": text, "platform": "android" if channel in ("owner", "work", "app") else "apple",
            "channel": channel, "ownership": ownership, "child": child, "best": best, "email": email}


FAMILY = [
    _kind("app", "Android-Handy, das schon benutzt wird",
          "Das Handy bleibt, wie es ist: kein Arbeitsprofil, kein Zurücksetzen. RIMPERIO läuft im privaten Bereich, sieht und "
          "sichert die Apps und schlägt neue vor. Die Person bestätigt am Handy.", "app", best=True),
    _kind("owner", "Android, neu oder zurückgesetzt",
          "Volle Verwaltung, ebenfalls ohne Arbeitsprofil: Richtlinien, App-Sperren und Kindersicherung wirken ohne Rückfrage. "
          "Das Handy wird dafür neu eingerichtet.", "owner", child=True),
    _kind("own", "iPhone oder iPad", "RIMPERIO stellt alles ein, was Apple erlaubt.", "device", child=True),
]
COMPANY = [
    _kind("own", "iPhone der Firma", "iPhone oder iPad, das der Firma gehört.", "device", best=True),
    _kind("person", "iPhone der Person, voll verwaltet",
          "Gehört der Person; sie stimmt der Verwaltung des ganzen Geräts zu.", "device", ownership="personal"),
    _kind("private", "Privates iPhone, nur der Arbeitsbereich",
          "Firmendaten liegen getrennt, Privates bleibt unsichtbar. Braucht einen verwalteten Apple-Account aus Apple Business.",
          "user", ownership="personal", email=True),
    _kind("owner", "Android der Firma", "Vollständig verwaltet. Wird beim ersten Einschalten eingerichtet.", "owner"),
    _kind("work", "Privates Android, nur der Arbeitsbereich",
          "Firmen-Apps in einem getrennten Arbeitsprofil, Privates bleibt unsichtbar.", "work", ownership="personal"),
    _kind("app", "Android ohne Arbeitsprofil",
          "Die App läuft im privaten Bereich. RIMPERIO kann Apps vorschlagen und aktualisieren, die Person bestätigt. Keine "
          "Richtlinien, keine Trennung von Firma und Privat.", "app", ownership="personal"),
]


def kinds(org: MdmOrg) -> List[Dict[str, Any]]:
    if orgs.is_home(org):
        return FAMILY
    return COMPANY if orgs.chosen(org) else [k for k in COMPANY if k["channel"] != "work"]


def mail_config() -> Optional[Dict[str, Any]]:
    from .. import alerts
    config = alerts._current_mail()
    return config if config and config.get("mode") != "off" else None


async def options(db: AsyncSession, org: MdmOrg) -> Dict[str, Any]:
    """Alles, was „Gerät hinzufügen“ wissen muss - in einer Antwort."""
    home, push = orgs.is_home(org), await apns.active(db, org.tenant_id) is not None
    children = (await db.execute(select(FamilyChild.id, FamilyChild.name).where(groups.of_tenant(FamilyChild, org.tenant_id))
                                 .order_by(FamilyChild.name))).all() if home else []
    static = (await db.execute(select(MdmGroup.id, MdmGroup.name).where(
        groups.of_tenant(MdmGroup, org.tenant_id), MdmGroup.kind == "static").order_by(MdmGroup.name))).all()
    blocked = "Dafür fehlt noch das Push-Zertifikat von Apple (im Web unter Mobilgeräte → Einrichtung)."
    return {"mode": orgs.settings(org)["mode"], "chosen": orgs.chosen(org), "address": orgs.server_url(org),
            "name": orgs.display_name(org), "mail": mail_config() is not None,
            "kinds": [{**k, "blocked": blocked if k["platform"] == "apple" and not push else ""} for k in kinds(org)],
            "children": [{"id": i, "name": n} for i, n in children], "groups": [{"id": i, "name": n} for i, n in static]}


# =============================================================================
# E-Mail
# =============================================================================
def _until(row: MdmEnrollment) -> str:
    many = "" if row.max_uses != 1 else " und nur für ein Gerät"
    if row.expires_at is None:
        return f"Der Link gilt, bis er zurückgezogen wird{many}."
    return f"Der Link gilt bis {row.expires_at:%d.%m.%Y}{many}."


def _steps(org: MdmOrg, row: MdmEnrollment, url: str) -> List[str]:
    """Die Schritte am Gerät - passend dazu, wie es verwaltet wird."""
    home = orgs.is_home(org)
    channel = row.channel if row.platform == "apple" else enroll.android_channel(org, row.channel)
    if channel == "user":
        return [f"Auf dem iPhone oder iPad diese Seite öffnen und den Schritten folgen:\n{url}"]
    if row.platform == "apple":
        return [f"Diesen Link auf dem iPhone oder iPad in Safari öffnen:\n{url}",
                "„Profil laden“ antippen und zulassen.",
                "Die Einstellungen öffnen, oben „Profil geladen“ antippen und installieren."]
    if row.platform == "any" and channel != "owner":
        return [f"Diesen Link auf dem Gerät öffnen, das angemeldet werden soll:\n{url}", "Den Schritten auf der Seite folgen."]
    if channel == "owner":
        return [f"Diesen Link auf einem anderen Gerät öffnen, zum Beispiel am Computer:\n{url}",
                "Das neue oder zurückgesetzte Handy einschalten und auf dem ersten Bild sechsmal auf dieselbe Stelle tippen.",
                "Mit dem Handy den QR-Code von der Seite scannen und den Schritten folgen."]
    asks = "Android fragt, ob der Browser Apps installieren darf - bitte zustimmen."
    last = "Zurück auf der Seite „Jetzt anmelden“ antippen. Die App führt durch den Rest." if channel == "app" else \
        "Zurück auf der Seite „Jetzt anmelden“ antippen. Die App richtet das Arbeitsprofil ein."
    return [f"Diesen Link auf dem {'Handy' if home else 'Android-Gerät'} öffnen:\n{url}",
            f"„App laden“ antippen und „{agentapk.NAME}“ installieren. {asks}", last]


def mail_text(org: MdmOrg, row: MdmEnrollment, url: str) -> Tuple[str, str]:
    """(Betreff, Text) der Einladung - ruhig und klar im RIMPERIO-Stil."""
    home, name, who = orgs.is_home(org), orgs.display_name(org), (row.user_name or "").strip()
    hi = f"Hallo{' ' + who if who else ''},"
    steps = "\n\n".join(f"{i}. {text}" for i, text in enumerate(_steps(org, row, url), 1))
    keep = "Dein Handy bleibt, wie es ist: kein Arbeitsprofil, nichts wird gelöscht. " \
        if row.platform == "android" and enroll.android_channel(org, row.channel) == "app" else ""
    if home:
        intro = f"dein Handy soll bei „{name}“ mitgeschützt werden."
        label = "So richtest du es ein:"
        tail = f"{keep}Auf der Seite steht auch, was die Verwaltung sehen kann und was nicht – du entscheidest, ob du das möchtest."
        bye = "Kommt diese Mail unerwartet, kannst du sie einfach löschen."
    else:
        intro = f"bitte melden Sie Ihr Gerät bei {name} an."
        label = "So melden Sie das Gerät an:"
        tail = f"{keep}Auf der Seite steht auch, was wir sehen können und was nicht."
        bye = "Kommt diese Mail unerwartet, können Sie sie einfach löschen."
    contact = " · ".join(p for p in (org.email or "", org.phone or "") if p)
    blocks = [hi, "", intro, "", label, "", steps, "", tail, "",
              f"{_until(row)} Bitte nicht weitergeben.", "", bye]
    if contact:
        blocks += ["", f"Fragen? {name}: {contact}"]
    subject = f"{'Dein Handy' if home and row.platform == 'android' else 'Gerät'} bei {name} anmelden"
    return subject, "\n".join(blocks)


async def send(org: MdmOrg, row: MdmEnrollment, url: str) -> Tuple[bool, str]:
    """(verschickt, sonst der Grund in Klartext)"""
    from .. import mail
    address = (row.user_email or "").strip()
    if "@" not in address:
        return False, "Es fehlt eine E-Mail-Adresse."
    config = mail_config()
    if config is None:
        return False, "Der Mailversand ist noch nicht eingerichtet (Einstellungen → E-Mail). Der Link lässt sich auch kopieren und selbst schicken."
    try:
        await mail.send(config, [address], *mail_text(org, row, url))
    except Exception as exc:                                        # der Grund steht in der Oberfläche
        logger.warning("Einladung %s nicht verschickt: %s", row.id, exc)
        return False, f"Die E-Mail ging nicht raus: {exc}"[:300]
    row.progress = {**(row.progress or {}), "mailed": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
    return True, ""
