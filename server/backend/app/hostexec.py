# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.19.10.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Pfade der Installation auf dem Host (ohne Host-Zugriff)
# ==============================================================================
"""
Frueher: Befehle per nsenter als root auf dem Host ausfuehren (privileged +
pid:host). Das gibt es seit 0.41 nicht mehr - wer im Backend Code ausfuehren
konnte, hatte damit den ganzen Server.

Uebrig sind die Angaben, WO die Installation auf dem Host liegt (fuer
Anzeigen und Hinweise) und ein paar kleine Helfer. Auf den Host geht es nur
noch ueber den Host-Helfer (app/hostd.py) mit festen Aktionen, an Docker nur
lesend ueber den Socket Proxy (app/dockerapi.py).
"""

import os
from typing import List

from . import hostd

# Installationsverzeichnis auf dem Host (dort liegen docker-compose.yml und .env).
INSTALL_DIR = os.getenv("RIMPERIO_INSTALL_DIR", "/opt/rimperio")

# Die Quellen dieser Installation, nur lesend eingehaengt (docker-compose.yml).
SOURCE_DIR = os.getenv("RIMPERIO_SOURCE_DIR", "/srv/rimperio")


def host_available() -> bool:
    """Ist der Host-Helfer erreichbar? (Ersetzt die fruehere nsenter-Pruefung.)"""
    return hostd.available()


def legacy_privileged() -> bool:
    """Laeuft das Backend im Notfall-Overlay server/deploy/privileged.yml?"""
    return os.getenv("RIMPERIO_LEGACY_PRIVILEGED", "").lower() == "true"


def host_paths() -> dict:
    """Die Pfade, mit denen Update und Diagnose auf dem Host arbeiten."""
    base = INSTALL_DIR.rstrip("/") or "/opt/rimperio"
    return {
        "install_dir": base,
        "state_dir": f"{base}/data",
        "state_file": f"{base}/data/update-state.json",
        "log_file": f"{base}/data/update.log",
        "script": "/var/lib/rimperio-hostd/rimperio-update.sh",
        "backup_dir": f"{base}-backups",
    }


def source_file(relative: str) -> str:
    """Pfad einer Datei der Installation im Backend (nur lesend eingehaengt)."""
    relative = relative.lstrip("/")
    if ".." in relative.split("/"):
        raise ValueError("Unzulässiger Pfad.")
    return os.path.join(SOURCE_DIR, relative)


def read_source_file(relative: str) -> str | None:
    """Liest eine Datei der Installation (agent/..., server/...). None, wenn sie fehlt."""
    try:
        with open(source_file(relative), encoding="utf-8") as handle:
            return handle.read()
    except (OSError, ValueError):
        return None


def split_lines(text: str, limit: int = 200) -> List[str]:
    """Ausgabe in Zeilen zerlegen und bei `limit` abschneiden (fuer die Oberflaeche)."""
    lines = [line.rstrip() for line in (text or "").splitlines() if line.strip()]
    return lines[-limit:]
