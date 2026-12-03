# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.01.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Installer des Agents, je Mandant auswaehlbar
# ==============================================================================
"""Welche Installer bietet „Agent hinzufügen“ an - und für wen?

Es gibt einen festen Katalog (``CATALOG``): PowerShell-Einzeiler, MSI,
Linux-Einzeiler und das Synology-Paket. Jeder Mandant kann daraus eine
eigene Auswahl bekommen, dazu einen Standort, der in die Befehle eingesetzt
wird, und die sudo-Stufe für Linux. Gespeichert wird das in
``tenants.installers`` (JSON); leer heißt: alle Installer, Standort
„Standard“, sudo ``limited``. Der Betreiber selbst bekommt immer alle.

Die Auswahl ist eine Frage der Oberfläche, keine Sicherheitsgrenze: Was ein
Rechner anmeldet und wem er gehört, entscheidet die Einladung (sie trägt den
Mandanten), nicht der Installer.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# Reihenfolge = Reihenfolge in der Oberfläche.
CATALOG: List[Dict[str, str]] = [
    {"id": "windows", "title": "Windows (PowerShell als Administrator)", "platform": "windows", "kind": "command",
     "hint": "Lädt das Skript von GitHub, installiert den Dienst und meldet den Rechner an."},
    {"id": "msi", "title": "Windows per MSI (GPO, Intune, SCCM)", "platform": "windows", "kind": "command",
     "hint": "Für die Softwareverteilung. Das MSI liegt am Release auf GitHub."},
    {"id": "linux", "title": "Linux", "platform": "linux", "kind": "command",
     "hint": "Läuft als Dienstkonto, nicht als root. Alles liegt unter /opt/RMM/rimperio."},
    {"id": "dsm", "title": "Synology-NAS (DSM 7, Paket)", "platform": "synology", "kind": "download",
     "hint": "Der Server baut das Paket mit Adresse und eigener Einladung; im Paketzentrum über "
             "„Manuelle Installation“ einspielen."},
]
IDS = [c["id"] for c in CATALOG]
SUDO_LEVELS = ("limited", "full", "none")
DEFAULT_SITE = "Standard"

# Standort: steht im Befehl (PowerShell, MSI, Shell) - darum nur harmlose Zeichen.
_SITE_RE = re.compile(r"[^\w .\-]", re.UNICODE)


def clean_site(value: Any) -> str:
    """Standort für Befehle: ohne Anführungszeichen, $, ` und Ähnliches."""
    site = _SITE_RE.sub("", str(value or "")).strip()[:100]
    return site or DEFAULT_SITE


def normalize(raw: Any) -> Dict[str, Any]:
    """Gespeicherte (oder eingegebene) Auswahl -> vollständige, gültige Fassung.

    Unbekannte Installer fallen weg, die Reihenfolge folgt dem Katalog. Eine
    leere Auswahl bleibt leer - dann bietet „Agent hinzufügen“ für diesen
    Mandanten nichts an (bewusst abgeschaltet).
    """
    data = raw if isinstance(raw, dict) else {}
    offered = data.get("offered")
    if offered is None or not isinstance(offered, (list, tuple)):
        offered = list(IDS)
    wanted = {str(x) for x in offered}
    sudo = str(data.get("linux_sudo") or "limited")
    return {
        "offered": [i for i in IDS if i in wanted],
        "site": clean_site(data.get("site")),
        "linux_sudo": sudo if sudo in SUDO_LEVELS else "limited",
    }


def for_tenant(tenant: Optional[Any]) -> Dict[str, Any]:
    """Was gilt für diesen Mandanten? ``None`` = Betreiber: alle Installer."""
    if tenant is None:
        return normalize(None)
    return normalize(getattr(tenant, "installers", None))


def catalog() -> List[Dict[str, str]]:
    return [dict(c) for c in CATALOG]
