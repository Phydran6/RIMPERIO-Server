# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.30.00.30.00
# Beschreibung: RIMPERIO - MDM-Grunddaten je Mandant: Absender, Adresse, Einstellungen
# ==============================================================================
"""
Je Mandant (bzw. einmal für den Betreiber) gibt es eine ``MdmOrg``: wie die
Firma auf den Geräten heißt, unter welcher Adresse sie sich melden und welche
Daten RIMPERIO von ihnen abfragt.

Die Adresse muss mit ``https://`` erreichbar sein - auch von unterwegs. Apple
und Android lehnen Verwaltung über unverschlüsseltes HTTP ab.
"""
from __future__ import annotations

import copy
import re
import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import public_url, tenancy
from ..models import MdmOrg, Tenant

DEFAULTS: Dict[str, Any] = {
    # company = Enterprise, home = Family. Family hat Kindersicherung und Sicherungen der Handys, Enterprise nicht.
    "mode": "company",
    "approval": False,               # Zurücksetzen und Abmelden erst nach Freigabe durch eine zweite Person
    "inventory_hours": 12,           # so oft wird der Bestand neu abgefragt
    "offline_days": 7,               # ohne Kontakt gilt ein Gerät danach als nicht erreichbar
    # Standort: never = nie, lost = nur im Verloren-Modus, always = jederzeit auf Knopfdruck
    "location": "lost",
    "personal_apps": False,          # private Apps auf eigenen Geräten der Mitarbeiter anzeigen
    "company_apps": True,            # alle Apps auf Firmengeräten auflisten
    "details": True,                 # Android, eigene Geräte: alles einlesen, was das Gerät hergibt
    "device_logs": False,            # Android, vollständig verwaltet: Sicherheitsprotokoll und Protokoll der App mitschreiben
    "network_logs": False,           # dazu jede Verbindung (App, Adresse) - zeigt, was jemand aufruft
    "logs_days": 30,                 # so lange bleiben Logs der Mobilgeräte stehen
    "notify_unenroll": True,         # melden, wenn sich ein Gerät abmeldet
    # Android: Verbindung für sofortige Befehle dauernd offen halten. Bis 0.94 hieß das ``android_instant`` und war an; der alte Wert
    # zählt nicht mehr, denn jedes Speichern der Vorgaben hat ihn mitgeschrieben, ohne dass ihn jemand gewählt hätte.
    "android_live": False,
    "events_days": 365,              # so lange bleiben Befehle und Verlauf eines Geräts stehen
    "app_backup": True,              # Family: Apps der Android-Geräte sichern (app/mdm/appbackup.py)
    "backup_files": True,            # dazu Dateien, die eine App offen ablegt
    "backup_self": True,             # die Person darf am Gerät selbst zurückholen (nie auf Kindergeräten)
    "backup_keep": 3,                # Sicherungen je App
    "backup_quota_gb": 20,           # Platz je Gerät
    "backup_folders": {},            # {Paket: [Ordner]}
    "backup_media": False,           # Family: Bilder und Videos sichern (app/mdm/mediabackup.py)
    "backup_media_folders": ["DCIM", "Pictures", "Movies"],
    "backup_media_days": 90,         # so lange bleibt am Gerät Gelöschtes auf dem Server
    "backup_media_gb": 100,          # Platz je Gerät, eigene Grenze neben backup_quota_gb
    "backup_all_files": False,       # statt der Ordner: alle Dateien im gemeinsamen Speicher
    "backup_target": 0,              # Ablage: 0 = dieser Server, sonst Nummer eines Backup-Orts (app/mdm/offsite.py)
    "backup_data": [],               # Family: Kontakte, Kalender, Anrufliste ... (app/mdm/databackup.py)
    "support_url": "",               # Hilfeseite, die auf den Geräten unter „Verwaltung“ steht
    "tls_ca": "",                    # PEM: eigene Zertifizierungsstelle des Webservers (Homelab ohne Let's Encrypt)
}
RANGES = {"backup_target": (0, 2 ** 31 - 1), "backup_keep": (1, 20), "backup_quota_gb": (1, 2000), "backup_media_gb": (1, 10000), "backup_media_days": (1, 3650), "inventory_hours": (1, 168), "offline_days": (1, 90), "events_days": (30, 3650), "logs_days": (1, 365)}
CHOICES = {"location": ("never", "lost", "always"), "mode": ("company", "home")}
# Was die Wahl „Firma“ oder „Zuhause“ beim Einrichten vorbelegt
MODES: Dict[str, Dict[str, Any]] = {
    "company": {"location": "lost", "personal_apps": False, "company_apps": True, "approval": True},
    "home": {"location": "always", "personal_apps": False, "company_apps": True, "approval": False},
}


async def find(db: AsyncSession, tenant_id: Optional[int]) -> Optional[MdmOrg]:
    crit = MdmOrg.tenant_id.is_(None) if tenant_id is None else MdmOrg.tenant_id == tenant_id
    return (await db.execute(select(MdmOrg).where(crit).order_by(MdmOrg.id).limit(1)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


async def by_uuid(db: AsyncSession, value: str) -> Optional[MdmOrg]:
    return (await db.execute(select(MdmOrg).where(MdmOrg.uuid == value)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


async def ensure(db: AsyncSession, tenant_id: Optional[int]) -> MdmOrg:
    """Grunddaten des Mandanten; beim ersten Zugriff mit dem Mandantennamen angelegt."""
    org = await find(db, tenant_id)
    if org is not None:
        return org
    name = ""
    if tenant_id is not None:
        tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
        name = tenant.name if tenant else ""
    org = MdmOrg(tenant_id=tenant_id, uuid=str(uuid.uuid4()), name=name, settings={})
    db.add(org)
    await db.commit()
    return org


def current_tenant() -> Optional[int]:
    """Mandant der laufenden Anfrage (None = Betreiber oder „alle“)."""
    tid = tenancy.current()
    return None if tid in (None, tenancy.UNASSIGNED) else int(tid)


def settings(org: Optional[MdmOrg]) -> Dict[str, Any]:
    out = copy.deepcopy(DEFAULTS)
    for key, value in ((org.settings if org else None) or {}).items():
        if key in out:
            out[key] = value
    return out


def is_home(org: Optional[MdmOrg]) -> bool:
    """Family-Betrieb? Dann gibt es nirgends ein Arbeitsprofil."""
    return settings(org)["mode"] == "home"


def chosen(org: Optional[MdmOrg]) -> bool:
    """Hat jemand Family oder Enterprise ausdrücklich gewählt? Ohne Wahl gelten die Vorgaben von Enterprise."""
    return ((org.settings if org else None) or {}).get("mode") in MODES


def clean_settings(values: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in current.items() if k in DEFAULTS}
    for key, value in values.items():
        if key not in DEFAULTS:
            continue
        default = DEFAULTS[key]
        if isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(default, int):
            low, high = RANGES[key]
            try:
                out[key] = max(low, min(high, int(value)))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{key}: bitte eine Zahl zwischen {low} und {high} angeben.") from exc
        elif key in CHOICES:
            if value not in CHOICES[key]:
                raise ValueError(f"{key}: {', '.join(CHOICES[key])}")
            out[key] = value
        elif key == "support_url":
            value = str(value or "").strip()
            if value and not re.match(r"https?://[^\s]{3,}$", value):
                raise ValueError("Die Hilfeseite beginnt mit https://")
            out[key] = value[:255]
        elif key == "tls_ca":
            out[key] = _clean_ca(str(value or ""))
        elif key == "backup_folders":
            from . import appbackup
            out[key] = appbackup.clean_folders(value or {})
        elif key == "backup_media_folders":
            from . import mediabackup
            out[key] = mediabackup.clean_folders(value)
        elif key == "backup_data":
            from . import databackup
            out[key] = databackup.clean_kinds(value)
    return out


def _clean_ca(value: str) -> str:
    """Zertifikat des eigenen Webservers (PEM). Wirft ValueError mit Klartext."""
    if not value.strip():
        return ""
    from . import pki
    try:
        cert = pki.load_cert(value)
    except ValueError as exc:
        raise ValueError("Das Serverzertifikat ist nicht lesbar (erwartet: PEM).") from exc
    if pki.not_after(cert) < datetime.utcnow():
        raise ValueError("Das Serverzertifikat ist abgelaufen.")
    return pki.pem(cert)


def clean_url(value: str) -> str:
    """``https://mdm.firma.de`` ohne Pfad. Wirft ValueError mit Klartext."""
    value = (value or "").strip().rstrip("/")
    if not value:
        return ""
    if not re.fullmatch(r"https://[A-Za-z0-9](?:[A-Za-z0-9.\-]{0,250}[A-Za-z0-9])?(?::\d{2,5})?", value):
        raise ValueError("Bitte die Adresse ohne Pfad angeben, z. B. https://mdm.firma.de - http:// geht nicht.")
    return value


def server_url(org: Optional[MdmOrg]) -> str:
    """Adresse, unter der sich die Geräte melden. Leer, wenn es keine mit HTTPS gibt."""
    own = (org.server_url if org else "") or ""
    if own:
        return own.rstrip("/")
    site = (public_url.site_url() or "").rstrip("/")
    return site if site.startswith("https://") else ""


def display_name(org: Optional[MdmOrg]) -> str:
    return ((org.name if org else "") or "").strip() or "RIMPERIO"


def public(org: MdmOrg) -> Dict[str, Any]:
    return {"id": org.id, "uuid": org.uuid, "name": org.name or "", "phone": org.phone or "",
            "email": org.email or "", "note": org.note or "", "server_url": org.server_url or "",
            "effective_url": server_url(org), "settings": settings(org), "chosen": chosen(org), "ca": bool(org.ca_cert)}
