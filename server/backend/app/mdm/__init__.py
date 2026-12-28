# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - Mobilgeräteverwaltung (MDM) für iPhone, iPad und Android
# ==============================================================================
"""
Mobilgeräteverwaltung (ab 0.65.0).

RIMPERIO spricht die offenen Verwaltungsprotokolle der Hersteller direkt - es
steht kein fremder MDM-Dienst dazwischen. Was wohin gehört:

============  ==================================================================
``store``     Geheimnisse (OpenBao, sonst secretbox)
``org``       Grunddaten und Einstellungen je Mandant, feste Serveradresse
``pki``       eigene Zertifizierungsstelle, Signaturen (CMS) prüfen und setzen
``scep``      Zertifikate an Geräte ausgeben
``apns``      Push an iPhones und iPads, Push-Zertifikat beantragen und erneuern
``catalog``   alle Einstellungen aus Apples Schema (``schema/apple.json``)
``profiles``  aus einer Richtlinie wird ein signiertes Profil
``ddm``       deklarative Verwaltung (Apple, ab iOS 15)
``apple``     das Gespräch mit dem Gerät: Anmeldung, Befehle, Antworten
``ade``       Apple Business: Geräte kommen fertig verwaltet aus dem Karton
``vpp``       Apple Business: App-Lizenzen
``osupdates`` welche iOS-Version gibt es, welche muss bis wann drauf sein
``enroll``    Einladungen und die Seite, die das Handy öffnet
``engine``    Soll und Ist vergleichen, Befehle einreihen, Geräte wecken
``groups``    Gerätegruppen, auch nach Regeln
``compliance`` Anforderungen prüfen und handeln
``commands``  alle Befehle, Warteschlange, Freigabe durch eine zweite Person
``inventory`` Bestandsdaten einlesen
``apps``      Katalog, App Store, eigene App-Dateien
``appbackup`` Family: Apps sichern und zurückholen
``mediabackup`` Family: Bilder und andere Dateien sichern, Gelöschtes zurückholen
``databackup`` Family: Kontakte, Kalender, Anrufliste, SMS, Hintergrundbild, Einstellungen
``transfer``  Family: alles Gesicherte auf ein anderes Handy holen
``export``    ein ganzes Gerät als Backup-Auftrag und wieder zurück
``devicesettings`` Gerätename, Hintergrundbild und andere Schalter (Apple)
``controls``  Einstellungen eines einzelnen Android-Handys lesen und ändern
``links``     unterschriebene Adressen für ein einzelnes Gerät
``pages``     Seiten, die auf dem Handy erscheinen
``alerting``  Alarme und Meldungen
``templates`` fertige Vorlagen für Firma und Zuhause
``views``     Darstellung für Oberfläche und App
============  ==================================================================

Grundsatz: Der Soll-Zustand steht in der Datenbank. Meldet sich ein Gerät,
vergleicht ``engine`` Soll und Ist und schickt nur, was fehlt. Push weckt das
Gerät bloß - geht einer verloren, holt der nächste Kontakt alles nach.
"""
from __future__ import annotations

import logging

from . import store

logger = logging.getLogger("rimperio.mdm")


async def ensure_schema() -> None:
    from .. import schema
    from ..database import Base, engine as db_engine
    from ..models import MDM_TABLES
    try:
        async with db_engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=MDM_TABLES))
            # Seit 0.68.0: Stand der Anmeldung je Einladung.
            await schema.add_columns(conn, "mdm_enrollments", ("progress JSON",))
            # Seit 0.69.0: Quelle, Datum und Rechte je App.
            await schema.add_columns(conn, "mdm_device_apps", ("details JSON",))
            # Seit 0.71.0: Regeln für einzelne Apps eines Geräts.
            await schema.add_columns(conn, "mdm_devices", ("app_rules JSON",))
        logger.info("Mobilgeräte-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("Mobilgeräte-Schema nicht angelegt: %s", exc)
