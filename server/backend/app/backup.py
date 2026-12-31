# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Sicherung und Wiederherstellung (ZIP, granular, immer
#               verschluesselt, mit Versionspruefung beim Zurueckspielen: nur
#               gleiche Hauptversion, nie auf einen aelteren Server). Ab 0.56
#               mit den Geheimnissen aus OpenBao (app/backupsecrets.py).
# ==============================================================================
"""
Sicherung und Wiederherstellung.

Aufbau einer Sicherungsdatei (immer eine ganz normale ZIP-Datei):

    rimperio-backup-20260909-120000.zip
      manifest.json      <- IMMER unverschluesselt lesbar
      payload.bin        <- die eigentlichen Daten (payload.zip), AES-256-GCM
                            verschluesselt
      (payload.zip       <- nur in alten Sicherungen: unverschluesselt; lesbar
                            bleiben sie, neu angelegt werden sie nicht mehr)

Im Payload: ``data/<bereich>/<tabelle>.jsonl.gz``, ``files/<bereich>/...`` und
ab 0.56 ``openbao/<bereich>.json`` - die Geheimnisse, die in OpenBao liegen
(settings, nas_backup und mdm, siehe app/backupsecrets.py). Ab 0.61 mit dem
Bereich settings auch ``openbao/vault.json``: der ganze Tresor als
Raft-Snapshot vom Host-Helfer, samt seinem Token in einer Box, die nur der
Wiederherstellungsschlüssel öffnet (zurück nur mit dessen Teilen).

Jede neue Sicherung ist verschluesselt: mit dem angegebenen Passwort oder,
ohne Passwort, mit dem Backup-Schluessel des Servers (wird bei der Einrichtung
einmal angezeigt und liegt im Tresor). Ohne diesen Schluessel kein Restore.

Warum das Manifest aussen und im Klartext liegt: beim Zurueckspielen muss man
*vor* der Passwortabfrage sehen koennen, von welchem Server und welcher Version
die Sicherung stammt. Sonst faellt ein Versionskonflikt erst auf, wenn die Daten
schon halb in der Datenbank stehen. Im Manifest steht deshalb kein Inhalt,
sondern nur: Version, Commit, Zeitpunkt, Umfang, Zeilenzahlen, Pruefsummen.

Der Umfang ist granular: jeder Bereich (Logs, Benutzer, Geraete, ...) wird
einzeln gesichert und laesst sich einzeln zurueckspielen. Man kann also die
Logs eines alten Servers behalten und nur die Benutzer zurueckholen.
"""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from . import backupsecrets, live, retention
from .config import settings
from .versioning import version_key

logger = logging.getLogger("rimperio.backup")

# Wo die Sicherungen liegen. Eigenes Docker-Volume, damit sie einen Neubau der
# Container ueberstehen (siehe docker-compose.yml -> backup_data).
BACKUP_DIR = Path(os.getenv("RIMPERIO_BACKUP_DIR", "/backups"))

# Verzeichnis mit Branding-Konfiguration und hochgeladenen Dateien.
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data"))

# Formatversion der Sicherungsdatei. Wird erhoeht, wenn sich der Aufbau der
# Datei so aendert, dass ein aelterer Server sie nicht mehr lesen kann.
FORMAT_VERSION = 1

# Wie viele Zeilen auf einmal aus der Datenbank geholt werden. Die logs-Tabelle
# hat Millionen Zeilen - alles auf einmal zu laden sprengt den Speicher.
CHUNK = 5000

NAME_PATTERN = re.compile(r"^rimperio-backup-\d{8}-\d{6}(-[a-z0-9]{6})?\.zip$")


# =============================================================================
# Umfang: was gehoert zu welchem Bereich
# =============================================================================
# Reihenfolge ist wichtig: beim Zurueckspielen muessen Tabellen, auf die andere
# per Fremdschluessel zeigen, zuerst da sein (agents vor logs, users vor mfa_*).
SCOPES: Dict[str, dict] = {
    "settings": {
        "label": "Einstellungen",
        "label_en": "Settings",
        "hint": "Allgemeine Einstellungen, Aufbewahrung, Archivierung, KI, Mail.",
        "tables": ["settings"],
        "order": 10,
    },
    "branding": {
        "label": "Erscheinungsbild",
        "label_en": "Appearance",
        "hint": "Farben, Texte, hochgeladenes Logo und Favicon.",
        "tables": [],
        "files": ["branding_config.json", "assets"],
        "order": 20,
    },
    "users": {
        "label": "Benutzer & Anmeldung",
        "label_en": "Users & sign-in",
        "hint": "Konten, Gäste, Rollen, MFA-Geheimnisse, Passkeys, Backup-Codes.",
        "tables": ["users", "guest_access", "guest_invites", "mfa_backup_codes", "webauthn_credentials"],
        "order": 30,
        "sensitive": True,
    },
    "agents": {
        "label": "Geräte & Agent-Token",
        "label_en": "Devices & agent tokens",
        "hint": "Bekannte Geräte samt Aufbewahrungsregeln und die Agent-Token.",
        "tables": ["agents", "agent_tokens"],
        "order": 40,
        "sensitive": True,
    },
    "webhooks": {
        "label": "Webhooks",
        "label_en": "Webhooks",
        "hint": "Webhook-Definitionen inklusive Token.",
        "tables": ["webhooks"],
        "order": 50,
        "sensitive": True,
    },
    "rmm": {
        "label": "Fernwartung (RMM)",
        "label_en": "Remote management (RMM)",
        "hint": "Skripte, Checks, Patch-Stand, Befehlsverlauf und Alarme der RMM-Agents.",
        "tables": ["scripts", "checks", "check_results", "patch_reports", "commands", "rmm_alerts"],
        "order": 55,
    },
    "patching": {
        "label": "Patchmanagement",
        "label_en": "Patch management",
        "hint": "Richtlinien, Update-Stand, Läufe, Proxmox-Anbindung, Update-Quellen und Eingang.",
        "tables": ["patch_policies", "patch_items", "patch_runs", "patch_knowledge", "pve_hosts",
                   "pve_links", "update_sources", "advisories", "notifications"],
        "order": 56,
        "sensitive": True,
    },
    "snmp": {
        "label": "SNMP-Überwachung",
        "label_en": "SNMP monitoring",
        "hint": "Geräte, Zugangsdaten, eigene Vorlagen und letzte Messwerte (ohne Verlauf).",
        "tables": ["snmp_credentials", "snmp_templates", "snmp_devices", "snmp_metrics"],
        "order": 57,
        "sensitive": True,
    },
    "nas_backup": {
        "label": "NAS, Backup & Zugangsdaten",
        "label_en": "NAS, backup & credentials",
        "hint": "NAS- und VMware-Anbindungen, Backup-Orte und -Aufträge samt Verlauf, Zugangsdaten (lokal "
                "verschlüsselt bzw. Verweise auf Vaultwarden). Der Schlüssel dazu (secret_key / "
                "RIMPERIO_SECRET_KEY) ist NICHT enthalten – separat sichern!",
        "tables": ["stored_secrets", "nas_devices", "nas_jobs", "backup_targets", "backup_jobs", "backup_runs",
                   "vmware_hosts"],
        # Bewusst KEIN secret.key: Schluessel und Chiffrat in derselben Datei
        # hiesse, wer die Sicherung hat, hat die Klartexte. Alte Sicherungen
        # mit files/nas_backup/secret.key lassen sich weiter zurueckspielen.
        "files": [],
        "order": 58,
        "sensitive": True,
    },
    "mdm": {
        "label": "Mobilgeräte (MDM) & Familie",
        "label_en": "Mobile devices (MDM) & family",
        "hint": "Geräte, Richtlinien, Apps, Gruppen, Push-Zertifikat und die eigene Zertifizierungsstelle. Ohne sie "
                "müssten nach einem Totalausfall alle iPhones neu registriert werden. Eigene App-Dateien (.ipa, .apk), "
                "die Logs der Geräte und die Dateien der Handy-Sicherungen sind nicht enthalten. Dazu die Kindersicherung: Kinder, Regeln, Nutzungszeiten.",
        "tables": ["mdm_orgs", "mdm_secrets", "mdm_devices", "mdm_groups", "mdm_group_members", "mdm_profiles",
                   "mdm_apps", "mdm_assignments", "mdm_device_profiles", "mdm_device_apps", "mdm_commands",
                   "mdm_events", "mdm_device_details", "mdm_device_controls", "mdm_app_backups", "mdm_media", "mdm_data_backups", "mdm_blobs",
                   "mdm_enrollments", "mdm_certificates", "mdm_challenges", "mdm_push_certs",
                   "mdm_compliance", "mdm_update_plans", "mdm_connections", "mdm_ade_profiles", "mdm_ade_devices",
                   "family_children", "family_devices", "family_usage", "family_events"],
        "order": 59,
        "sensitive": True,
    },
    "logs": {
        "label": "Logdaten",
        "label_en": "Log data",
        "hint": "Die eigentlichen Logzeilen. Mit Abstand der größte Teil.",
        "tables": ["logs"],
        "order": 60,
    },
}

# Bereiche, die standardmaessig angehakt sind, wenn vor einem Eingriff gefragt wird.
DEFAULT_SCOPES = ["settings", "branding", "users", "agents", "webhooks", "rmm", "patching", "snmp", "nas_backup",
                  "mdm"]


def scope_catalog() -> List[dict]:
    """Der Umfang als Liste fuer die Oberflaeche."""
    return [
        {
            "id": key,
            "label": spec["label"],
            "label_en": spec["label_en"],
            "hint": spec["hint"],
            "sensitive": bool(spec.get("sensitive")),
            "default": key in DEFAULT_SCOPES,
        }
        for key, spec in sorted(SCOPES.items(), key=lambda kv: kv[1]["order"])
    ]


def has_sensitive(scopes: Iterable[str]) -> bool:
    """Steckt ein Bereich mit Geheimnissen (Passwort-Hashes, Token, Zugaenge) drin?"""
    return any(SCOPES.get(s, {}).get("sensitive") for s in scopes or [])


# Sicherungen gibt es nur verschluesselt; diese Meldung kommt nur, wenn weder
# ein Passwort angegeben wurde noch der Backup-Schluessel des Servers lesbar ist.
SENSITIVE_NEEDS_PASSPHRASE = ("Sicherungen gibt es nur verschlüsselt – der Backup-Schlüssel des Servers ist "
                              "gerade nicht lesbar, bitte ein Passwort für die Verschlüsselung angeben.")
MIN_PASSPHRASE = 8


def normalize_scopes(scopes: Optional[Iterable[str]]) -> List[str]:
    """Unbekannte Bereiche verwerfen und in die richtige Reihenfolge bringen."""
    wanted = set(scopes or [])
    return [k for k, _ in sorted(SCOPES.items(), key=lambda kv: kv[1]["order"]) if k in wanted]


# =============================================================================
# Versionen vergleichen
# =============================================================================
def parse_version(value: str):
    """Sortierschluessel (SemVer oder alter Zeitstempel), unlesbar -> None.

    Die Regeln stehen in `versioning.py`.
    """
    return version_key(value)


def compare_versions(backup_version: str, server_version: str) -> dict:
    """Passt die Sicherung zu diesem Server?

    Regeln (ISO- und Cluster-Konzept):

    * gleiche Hauptversion, Sicherung aelter oder gleich -> erlaubt; der Server
      migriert beim Start (2.1 -> 2.4).
    * Sicherung NEUER als der Server -> gesperrt (2.4 -> 2.1). Erst den Server
      aktualisieren.
    * andere Hauptversion -> gesperrt (1.x -> 2.x und umgekehrt). Ein Sprung
      ueber eine Hauptversion braucht eine eigene Migration.
    * Sicherungen aus der Zeit vor SemVer (Zeitstempel-Versionen) gelten als
      aelter und duerfen auf jeden SemVer-Server.

    "blocking" laesst sich nicht erzwingen.
    """
    a, b = parse_version(backup_version), parse_version(server_version)
    if a is None or b is None:
        return {
            "level": "warn",
            "match": False,
            "message": ("Die Version der Sicherung oder des Servers ist nicht lesbar. "
                        "Das Zurückspielen ist möglich, aber ungeprüft."),
        }
    if a == b:
        return {"level": "ok", "match": True,
                "message": "Sicherung und Server haben dieselbe Version."}
    # a[0] == 1: SemVer; a[1][0]: Hauptversion.
    if a[0] == 1 and b[0] == 1 and a[1][0] != b[1][0]:
        return {
            "level": "blocking", "match": False,
            "message": (f"Die Sicherung ({backup_version}) stammt aus einer anderen "
                        f"Hauptversion als dieser Server ({server_version}). Zurückspielen "
                        f"geht nur innerhalb derselben Hauptversion."),
        }
    if a < b:
        return {
            "level": "info", "match": False,
            "message": (f"Die Sicherung ({backup_version}) ist älter als der Server "
                        f"({server_version}). Das ist der Normalfall: fehlende Spalten "
                        f"füllt der Server beim Start mit seinen Standardwerten."),
        }
    return {
        "level": "blocking", "match": False,
        "message": (f"Die Sicherung ({backup_version}) ist NEUER als dieser Server "
                    f"({server_version}). Sie kann Daten enthalten, die dieser Stand nicht "
                    f"kennt. Erst den Server auf mindestens {backup_version} aktualisieren."),
    }


# =============================================================================
# Verschluesselung (AES-256-GCM, Schluessel aus dem Passwort via PBKDF2)
# =============================================================================
# OWASP 2023: mindestens 600 000 Runden fuer PBKDF2-HMAC-SHA256. Aeltere
# Sicherungen tragen ihre Rundenzahl im Manifest und bleiben lesbar.
KDF_ITERATIONS = 600_000


class WrongPassphrase(ValueError):
    pass


def derive_key(passphrase: str, salt: bytes, iterations: int = KDF_ITERATIONS) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=32)


def encrypt_bytes(plain: bytes, passphrase: str) -> Tuple[bytes, dict]:
    """Verschluesselt und gibt (Chiffrat, Parameter fuers Manifest) zurueck."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    key = derive_key(passphrase, salt)
    cipher = AESGCM(key).encrypt(nonce, plain, None)
    return cipher, encryption_params(salt, nonce)


def encryption_params(salt: bytes, nonce: bytes) -> dict:
    """Angaben fuers Manifest, mit denen ``decrypt_bytes`` den Inhalt wieder oeffnet."""
    return {
        "algorithm": "AES-256-GCM",
        "kdf": "PBKDF2-HMAC-SHA256",
        "iterations": KDF_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
    }


def decrypt_bytes(cipher: bytes, passphrase: str, params: dict) -> bytes:
    """Entschluesselt. Falsches Passwort -> ValueError mit klarer Meldung."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        salt = base64.b64decode(params["salt"])
        nonce = base64.b64decode(params["nonce"])
        iterations = int(params.get("iterations", KDF_ITERATIONS))
    except Exception as exc:                                        # defensiv
        raise ValueError(f"Verschlüsselungsangaben unlesbar: {exc}") from exc

    key = derive_key(passphrase, salt, iterations)
    try:
        return AESGCM(key).decrypt(nonce, cipher, None)
    except InvalidTag as exc:
        raise WrongPassphrase("Falsches Passwort oder beschädigte Sicherungsdatei.") from exc


# =============================================================================
# Datenbank -> JSON
# =============================================================================
def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        # Postgres-Schreibweise fuer bytea: so laesst es sich beim Zurueckspielen
        # ohne Sonderbehandlung wieder einlesen.
        return "\\x" + bytes(value).hex()
    return str(value)


async def _table_columns(session: AsyncSession, table: str) -> List[Tuple[str, str]]:
    """Spalten der Tabelle mitsamt Typ, wie sie *hier* wirklich existieren.

    Nicht aus den Modellen, sondern aus der Datenbank: eine Bestandsdatenbank
    kann Spalten haben (oder ihr koennen welche fehlen), die das Modell anders
    sieht. So bleibt der Abzug ehrlich.

    Der Typ wird gebraucht, weil beim Zurueckspielen jeder Wert als Text
    ankommt (in JSON gibt es kein Datum). Postgres bekommt deshalb ein
    ausdrueckliches CAST und macht das Umwandeln selbst - zuverlaessiger, als
    es in Python nachzubauen.
    """
    result = await session.execute(
        text("SELECT column_name, data_type, udt_name FROM information_schema.columns "
             "WHERE table_schema = current_schema() AND table_name = :t "
             "ORDER BY ordinal_position"),
        {"t": table},
    )
    columns: List[Tuple[str, str]] = []
    for name, data_type, udt_name in result.fetchall():
        # 'USER-DEFINED' und 'ARRAY' sagen nichts - der echte Name steht in udt_name
        # ('_text' ist dabei Postgres' interne Schreibweise fuer text[]).
        cast = udt_name if data_type in ("USER-DEFINED", "ARRAY") else data_type
        columns.append((name, cast))
    return columns


def _column_names(columns: List[Tuple[str, str]]) -> List[str]:
    return [name for name, _ in columns]


def _write_rows(sink, columns: List[str], rows) -> None:
    for row in rows:
        record = dict(zip(columns, row))
        sink.write(json.dumps(record, default=_json_default, ensure_ascii=False).encode("utf-8"))
        sink.write(b"\n")


async def _dump_table(session: AsyncSession, table: str, sink) -> int:
    """Schreibt eine Tabelle als JSON-Lines (eine Zeile = ein Datensatz).

    Eine einzige Abfrage mit Cursor: sie sieht die Tabelle in genau einem Stand.
    Seitenweise mit OFFSET fehlten Zeilen, sobald nebenbei etwas geloescht
    wurde - bei den Logs macht das die Aufbewahrung laufend.
    """
    columns = _column_names(await _table_columns(session, table))
    if not columns:
        return 0

    quoted = ", ".join(f'"{c}"' for c in columns)
    order = ' ORDER BY "id"' if "id" in columns else ""
    written = 0

    result = await session.stream(text(f'SELECT {quoted} FROM "{table}"{order}'))
    async for rows in result.partitions(CHUNK):
        await asyncio.to_thread(_write_rows, sink, columns, rows)
        written += len(rows)

    return written


async def _restore_table(session: AsyncSession, table: str, payload: Iterable[bytes],
                         mode: str) -> dict:
    """Spielt eine Tabelle aus JSON-Lines zurueck (``payload``: Zeile fuer Zeile).

    mode="replace": Tabelle vorher leeren. mode="merge": vorhandene Datensaetze
    mit gleicher id bleiben unangetastet (ON CONFLICT DO NOTHING).
    """
    columns = await _table_columns(session, table)
    if not columns:
        return {"table": table, "inserted": 0, "skipped": 0,
                "note": "Tabelle existiert auf diesem Server nicht."}

    types = dict(columns)
    known = set(types)
    if mode == "replace":
        # TRUNCATE ... CASCADE waere schneller, riss aber auch Tabellen mit,
        # die gar nicht Teil der Auswahl sind. DELETE bleibt beim Gewaehlten.
        await session.execute(text(f'DELETE FROM "{table}"'))

    inserted = 0
    skipped = 0
    dropped_columns: set = set()
    batch: List[dict] = []

    async def flush(rows: List[dict]) -> None:
        nonlocal inserted
        if not rows:
            return
        cols = sorted({c for row in rows for c in row})
        # Jeder Wert kommt als Text an - JSON kennt weder Datum noch Zeitstempel.
        # Der doppelte CAST ist Absicht: der innere legt den Parametertyp auf
        # text fest (sonst leitet asyncpg ihn aus dem Ziel ab und verlangt ein
        # datetime-Objekt), der aeussere laesst Postgres daraus den richtigen Typ
        # machen. Damit muss die Typumwandlung nicht in Python nachgebaut werden.
        placeholders = ", ".join(f'CAST(CAST(:{c} AS text) AS {types[c]})' for c in cols)
        quoted = ", ".join(f'"{c}"' for c in cols)
        conflict = ' ON CONFLICT DO NOTHING' if "id" in known else ""
        # Fehlende Schluessel je Zeile auffuellen, sonst beschwert sich der Treiber.
        normalized = [{c: row.get(c) for c in cols} for row in rows]
        await session.execute(
            text(f'INSERT INTO "{table}" ({quoted}) VALUES ({placeholders}){conflict}'),
            normalized,
        )
        inserted += len(normalized)

    for line in payload:
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if not isinstance(record, dict):
            skipped += 1
            continue

        clean = {}
        for key, value in record.items():
            if key not in known:
                dropped_columns.add(key)
                continue
            if value is None:
                clean[key] = None
                continue
            # Alles als Text uebergeben - das CAST oben macht daraus den
            # richtigen Typ. Verschachteltes JSON wird dafuer wieder zu Text.
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            elif isinstance(value, bool):
                value = "true" if value else "false"
            elif not isinstance(value, str):
                value = str(value)
            clean[key] = value
        batch.append(clean)

        if len(batch) >= CHUNK:
            await flush(batch)
            batch = []

    await flush(batch)

    # Sequenzen nachziehen: sonst vergibt die naechste Einfuegung eine id, die
    # es schon gibt, und der Server wirft Unique-Fehler.
    if "id" in known:
        try:
            await session.execute(text(
                f"SELECT setval(pg_get_serial_sequence('\"{table}\"', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM \"{table}\"), 1), true)"
            ))
        except Exception as exc:                                    # defensiv
            logger.warning("Sequenz für %s nicht angepasst: %s", table, exc)

    result = {"table": table, "inserted": inserted, "skipped": skipped}
    if dropped_columns:
        result["dropped_columns"] = sorted(dropped_columns)
    return result


# =============================================================================
# Dateien (Branding-Konfiguration und Uploads)
# =============================================================================
def _collect_files(names: Iterable[str]) -> List[Tuple[str, bytes]]:
    """Sammelt Dateien aus dem Datenverzeichnis als (relativer Pfad, Inhalt)."""
    collected: List[Tuple[str, bytes]] = []
    for name in names:
        source = DATA_DIR / name
        if source.is_file():
            collected.append((name, source.read_bytes()))
        elif source.is_dir():
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    collected.append((str(path.relative_to(DATA_DIR)), path.read_bytes()))
    return collected


def _write_files(entries: Iterable[Tuple[str, bytes]]) -> int:
    """Schreibt Dateien ins Datenverzeichnis zurueck - nur innerhalb davon."""
    written = 0
    root = DATA_DIR.resolve()
    for relative, content in entries:
        target = (DATA_DIR / relative).resolve()
        # Ein praeparierter Pfad wie "../../etc/passwd" darf nicht aus dem
        # Datenverzeichnis herausfuehren.
        if root not in target.parents and target != root:
            logger.warning("Datei aus der Sicherung übersprungen (Pfad außerhalb): %s", relative)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        written += 1
    return written


# =============================================================================
# Sicherung erstellen
# =============================================================================
@live.traced("backup", "rimperio", "Sicherung von RIMPERIO", link="/backup")
async def create_backup(
    session: AsyncSession,
    scopes: Optional[Iterable[str]] = None,
    passphrase: str = "",
    note: str = "",
    trigger: str = "manual",
    created_by: str = "",
    outer_encrypted: bool = False,
    key_hint: str = "",
) -> dict:
    """Erstellt eine Sicherung und gibt ihr Manifest zurueck.

    Es gibt nur verschluesselte Sicherungen: mit ``passphrase``, ohne Passwort
    mit dem Backup-Schluessel des Servers (``key_hint`` "backup_key"), oder -
    nur fuer Backup-Auftraege - mit ``outer_encrypted=True``, wenn der Aufrufer
    die fertige Datei selbst sofort verschluesselt (RIMPBAK1) und die
    unverschluesselte Zwischendatei gleich wieder loescht.

    ``key_hint`` landet im Manifest (z. B. "backup_key": verschluesselt mit dem
    Backup-Schluessel des Servers) - das Passwort selbst natuerlich nicht.
    """
    selected = normalize_scopes(scopes if scopes is not None else DEFAULT_SCOPES)
    if not selected:
        raise ValueError("Es wurde kein Bereich zum Sichern ausgewählt.")
    if passphrase and len(passphrase) < MIN_PASSPHRASE:
        raise ValueError(f"Das Passwort für die Sicherung braucht mindestens {MIN_PASSPHRASE} Zeichen.")
    if not passphrase and not outer_encrypted:
        passphrase = await server_key(session, create=True)
        if not passphrase:
            raise ValueError(SENSITIVE_NEEDS_PASSPHRASE)
        key_hint = "backup_key"

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()

    payload_buffer = io.BytesIO()
    counts: Dict[str, Dict[str, int]] = {}
    file_count = 0
    openbao_info: Dict[str, int] = {}
    openbao_unreadable: List[str] = []
    vault_info: Optional[Dict[str, Any]] = None

    with zipfile.ZipFile(payload_buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as payload:
        for number, scope in enumerate(selected):
            spec = SCOPES[scope]
            scope_counts: Dict[str, int] = {}
            live.progress(number, len(selected), f"Bereich {spec.get('label') or scope}")

            for table in spec.get("tables", []):
                # Gleich beim Lesen packen: unkomprimiert waeren die Logs einer
                # grossen Installation mehrere GB im Arbeitsspeicher.
                packed = io.BytesIO()
                with gzip.GzipFile(fileobj=packed, mode="wb", compresslevel=6) as sink:
                    scope_counts[table] = await _dump_table(session, table, sink)
                payload.writestr(f"data/{scope}/{table}.jsonl.gz", packed.getbuffer(),
                                 compress_type=zipfile.ZIP_STORED)

            for relative, content in _collect_files(spec.get("files", [])):
                payload.writestr(f"files/{scope}/{relative}", content)
                file_count += 1

            counts[scope] = scope_counts
            live.say(f"Bereich {spec.get('label') or scope}: {sum(scope_counts.values())} Einträge in {len(scope_counts)} Tabellen")

            # Geheimnisse aus OpenBao (ab 0.56): sonst trüge die Sicherung nur
            # die Verweise ("@openbao") - auf einem neuen Server ins Leere.
            if scope in backupsecrets.SCOPES:
                found, unreadable = await backupsecrets.collect(session, scope)
                if found:
                    payload.writestr(backupsecrets.entry(scope), json.dumps(found, ensure_ascii=False))
                    openbao_info[scope] = len(found)
                openbao_unreadable.extend(unreadable)

        # Der ganze Tresor (ab 0.61) - mit dem Bereich settings.
        if "settings" in selected:
            vault_raw, vault_info = await _vault_snapshot()
            if vault_raw:
                payload.writestr(VAULT_ENTRY, vault_raw)

        payload.writestr("payload-info.json", json.dumps(
            {"scopes": selected, "counts": counts, "files": file_count, "openbao": openbao_info}, indent=2))

    def seal() -> Tuple[bytes, Optional[dict], str]:
        plain = payload_buffer.getvalue()
        digest = hashlib.sha256(plain).hexdigest()
        return (*encrypt_bytes(plain, passphrase), digest) if passphrase else (plain, None, digest)

    live.say("Wird verschlüsselt …" if passphrase else "Wird zusammengefasst …")
    payload_bytes, encryption, checksum = await asyncio.to_thread(seal)
    payload_buffer.close()

    now = datetime.now(timezone.utc)
    name = f"rimperio-backup-{now.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.zip"
    target = BACKUP_DIR / name

    manifest = {
        "format_version": FORMAT_VERSION,
        "name": name,
        "created_at": now.isoformat(),
        "server_version": settings.app_version,
        "note": (note or "").strip()[:500],
        "trigger": trigger,
        "created_by": created_by,
        "scopes": selected,
        "counts": counts,
        "files": file_count,
        "encrypted": bool(encryption),
        "encryption": encryption,
        "key_hint": key_hint if encryption else "",
        # Pruefsumme des *unverschluesselten* Inhalts: so laesst sich nach dem
        # Entschluesseln pruefen, ob die Datei unterwegs beschaedigt wurde.
        "payload_sha256": checksum,
        "payload_bytes": len(payload_bytes),
        # Wie viele Einträge aus OpenBao mitkamen (je Bereich) - und was nicht
        # lesbar war (dann fehlt es in dieser Sicherung).
        "openbao": openbao_info,
        "openbao_unreadable": openbao_unreadable[:50],
        # Ganzer Tresor (ab 0.61): drin oder warum nicht - ohne Geheimnisse.
        "openbao_vault": vault_info,
    }

    def store() -> None:
        # Erst fertig schreiben, dann umbenennen: bricht es ab (Platte voll,
        # Neustart), liegt keine halbe Sicherung in der Liste.
        part = target.with_name(target.name + ".part")
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as container:
                container.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
                container.writestr("payload.bin" if encryption else "payload.zip", payload_bytes)
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)

    await asyncio.to_thread(store)

    if vault_info and not vault_info.get("included") and vault_info.get("reason") != VAULT_OFF:
        logger.warning("Sicherung %s ohne den ganzen Tresor: %s", name, vault_info.get("reason"))
    if openbao_unreadable:
        logger.error("Sicherung %s: %s Geheimnisse aus OpenBao nicht lesbar und NICHT enthalten: %s",
                     name, len(openbao_unreadable), "; ".join(openbao_unreadable[:5]))
    manifest["size_bytes"] = target.stat().st_size
    manifest["duration_seconds"] = round(time.time() - started, 1)
    logger.warning("Sicherung erstellt: %s (%s Bereiche, %.1f MB)",
                   name, len(selected), manifest["size_bytes"] / 1024 / 1024)
    live.progress(len(selected), len(selected))
    live.say(f"Erstellt: {name} ({live.size(manifest['size_bytes'])})")
    return manifest


# =============================================================================
# Sicherungen auflisten / lesen / loeschen
# =============================================================================
def _safe_path(name: str) -> Path:
    """Schuetzt vor Pfadangaben wie '../../etc/passwd'."""
    if not NAME_PATTERN.match(name or ""):
        raise ValueError("Unbekannter Sicherungsname.")
    return BACKUP_DIR / name


def read_manifest(path: Path) -> dict:
    """Liest das Manifest aus einer Sicherungsdatei."""
    with zipfile.ZipFile(path) as container:
        if "manifest.json" not in container.namelist():
            raise ValueError("Das ist keine RIMPERIO-Sicherung (manifest.json fehlt).")
        manifest = json.loads(container.read("manifest.json").decode("utf-8"))
        is_open = "payload.zip" in container.namelist()
    if not isinstance(manifest, dict):
        raise ValueError("Manifest hat ein unerwartetes Format.")
    # Der Dateiname zaehlt: unter ihm wird heruntergeladen, zurueckgespielt und geloescht.
    manifest["name"] = path.name
    # Inhalt offen lesbar (Altbestand bis 0.89) - backupintake.seal() verschluesselt ihn.
    manifest["open"] = is_open
    manifest["size_bytes"] = path.stat().st_size
    return manifest


def list_backups() -> List[dict]:
    """Alle Sicherungen, neueste zuerst. Unlesbare werden mit Fehler gelistet."""
    if not BACKUP_DIR.is_dir():
        return []
    entries: List[dict] = []
    for path in sorted(BACKUP_DIR.glob("rimperio-backup-*.zip"), reverse=True):
        try:
            manifest = read_manifest(path)
            manifest["compatibility"] = compare_versions(
                manifest.get("server_version", ""), settings.app_version)
            entries.append(manifest)
        except Exception as exc:
            entries.append({
                "name": path.name,
                "size_bytes": path.stat().st_size,
                "error": f"Nicht lesbar: {exc}",
            })
    return entries


def delete_backup(name: str) -> bool:
    path = _safe_path(name)
    if not path.is_file():
        return False
    path.unlink()
    logger.warning("Sicherung gelöscht: %s", name)
    return True


def backup_path(name: str) -> Path:
    path = _safe_path(name)
    if not path.is_file():
        raise FileNotFoundError(f"Sicherung '{name}' gibt es nicht.")
    return path


def inspect(name: str) -> dict:
    """Vorschau: was steckt drin, und passt es zu diesem Server?"""
    manifest = read_manifest(backup_path(name))
    manifest["compatibility"] = compare_versions(
        manifest.get("server_version", ""), settings.app_version)
    manifest["scope_details"] = [
        {
            "id": scope,
            "label": SCOPES.get(scope, {}).get("label", scope),
            "label_en": SCOPES.get(scope, {}).get("label_en", scope),
            "rows": sum((manifest.get("counts", {}).get(scope) or {}).values()),
            "known": scope in SCOPES,
        }
        for scope in manifest.get("scopes", [])
    ]
    return manifest


# =============================================================================
# Zurueckspielen
# =============================================================================
VAULT_ENTRY = "openbao/vault.json"
VAULT_OFF = "OpenBao nicht aktiv"


async def _vault_snapshot() -> Tuple[Optional[bytes], Dict[str, Any]]:
    """Ganzer Tresor vom Host-Helfer (bao.snapshot) - oder warum nicht.

    Geht nicht ohne Wiederherstellungsschlüssel und nicht im Cluster; dann
    bleibt es bei den Inhalten aus openbao/<bereich>.json."""
    from . import bao, hostd
    if not bao.enabled():
        return None, {"included": False, "reason": VAULT_OFF}
    try:
        bundle = await hostd.call("bao.snapshot", timeout=300.0)
    except hostd.HostdError as exc:
        return None, {"included": False, "reason": str(exc)[:300]}
    if not isinstance(bundle, dict) or not bundle.get("snapshot") or not bundle.get("token_box"):
        return None, {"included": False, "reason": "Der Host-Helfer lieferte keinen Snapshot."}
    info = {"included": True, "created": bundle.get("created"), "server": bundle.get("server"),
            "scheme": bundle.get("scheme"), "threshold": bundle.get("threshold"),
            "bytes": len(bundle.get("snapshot") or "") * 3 // 4}
    return json.dumps(bundle).encode(), info


async def _vault_restore(raw: bytes, shares: List[str]) -> Dict[str, Any]:
    """Tresor zurückspielen (hostd bao.restore), danach neu anmelden.

    Der Helfer prüft die Teile, bevor er etwas ändert. Danach kennt der
    Tresor weder Token noch Ausweis noch DB-Konto dieses Prozesses."""
    from . import bao, dbcreds, hostd
    try:
        res = await hostd.call("bao.restore", timeout=900.0, bundle=raw.decode("utf-8"), keys=shares)
    except hostd.HostdError as exc:
        raise ValueError(f"Tresor nicht zurückgespielt: {exc}") from exc
    bao.forget()
    hostd.drop_tls()
    await dbcreds.after_vault_restore()
    logger.warning("Tresor aus der Sicherung zurückgespielt (Stand %s) - neuer Wiederherstellungsschlüssel",
                   (res or {}).get("snapshot_created"))
    return res if isinstance(res, dict) else {"restored": True}


@live.traced("backup", "rimperio", "RIMPERIO zurückspielen", link="/backup")
async def restore_backup(
    session: AsyncSession,
    name: str,
    scopes: Optional[Iterable[str]] = None,
    passphrase: str = "",
    mode: str = "replace",
    force_version_mismatch: bool = False,
    vault_shares: Optional[List[str]] = None,
) -> dict:
    """Spielt ausgewaehlte Bereiche einer Sicherung zurueck.

    mode="replace" ersetzt den Inhalt der betroffenen Tabellen,
    mode="merge" ergaenzt nur, was noch fehlt.

    ``vault_shares``: Teile des Wiederherstellungsschlüssels, der zur
    Sicherung gehört - dann zuerst den ganzen Tresor zurück (ab 0.61).
    """
    if mode not in ("replace", "merge"):
        raise ValueError("Unbekannter Modus (erlaubt: replace, merge).")

    path = backup_path(name)
    manifest = read_manifest(path)
    compatibility = compare_versions(manifest.get("server_version", ""), settings.app_version)

    # force_version_mismatch gibt es nur noch aus Gruenden der API-Stabilitaet:
    # gesperrt ist gesperrt (Konzept: Restore nur bei gleicher Hauptversion und
    # nie auf einen aelteren Server).
    if compatibility["level"] == "blocking":
        raise ValueError(compatibility["message"])

    if manifest.get("format_version", 1) > FORMAT_VERSION:
        raise ValueError(
            f"Das Dateiformat der Sicherung (v{manifest.get('format_version')}) ist neuer als "
            f"das, was dieser Server lesen kann (v{FORMAT_VERSION}). Erst aktualisieren."
        )

    live.say(f"Sicherung {name} wird gelesen und geprüft …")
    with zipfile.ZipFile(path) as container:
        names = container.namelist()
        if manifest.get("encrypted"):
            keys = [passphrase] if passphrase else []
            if not keys and manifest.get("key_hint") == "backup_key":
                keys = await own_keys(session)
            if not keys:
                raise ValueError("Diese Sicherung ist verschlüsselt — Passwort erforderlich.")
            if "payload.bin" not in names:
                raise ValueError("Verschlüsselte Sicherung ohne payload.bin.")
            payload_bytes = await asyncio.to_thread(
                _open_payload, container.read("payload.bin"), keys, manifest.get("encryption") or {}, bool(passphrase))
        else:
            if "payload.zip" not in names:
                raise ValueError("Sicherung ohne payload.zip.")
            payload_bytes = await asyncio.to_thread(container.read, "payload.zip")

    expected = manifest.get("payload_sha256")
    if expected and (await asyncio.to_thread(hashlib.sha256, payload_bytes)).hexdigest() != expected:
        raise ValueError("Prüfsumme stimmt nicht — die Sicherungsdatei ist beschädigt.")

    available = [s for s in manifest.get("scopes", []) if s in SCOPES]
    selected = normalize_scopes(scopes if scopes is not None else available)
    selected = [s for s in selected if s in available]
    if not selected:
        raise ValueError("Keiner der gewählten Bereiche steckt in dieser Sicherung.")

    report: List[dict] = []
    restored_files = 0

    with zipfile.ZipFile(io.BytesIO(payload_bytes)) as payload:
        entries = payload.namelist()

        # Der ganze Tresor zuerst: schlagen die Teile fehl, ist noch nichts
        # geändert (die Tabellen laufen mit dem bisherigen DB-Konto weiter).
        vault_result: Optional[Dict[str, Any]] = None
        shares = [s.strip() for s in (vault_shares or []) if s and s.strip()]
        if shares:
            if VAULT_ENTRY not in entries:
                raise ValueError("Diese Sicherung enthält nicht den ganzen Tresor (erst ab 0.61, nur mit "
                                 "Wiederherstellungsschlüssel und nicht im Cluster gesichert).")
            vault_result = await _vault_restore(payload.read(VAULT_ENTRY), shares)

        # Tabellen zuerst in der definierten Reihenfolge, danach die Dateien.
        for scope in selected:
            for table in SCOPES[scope].get("tables", []):
                entry = f"data/{scope}/{table}.jsonl.gz"
                if entry not in entries:
                    report.append({"table": table, "inserted": 0, "skipped": 0,
                                   "note": "In der Sicherung nicht enthalten."})
                    continue
                with payload.open(entry) as packed, gzip.open(packed) as lines:
                    report.append(await _restore_table(session, table, lines, mode))
                live.say(f"Tabelle {table}: {report[-1].get('inserted', 0)} zurückgespielt")

        for scope in selected:
            prefix = f"files/{scope}/"
            files = [(e[len(prefix):], payload.read(e)) for e in entries if e.startswith(prefix)]
            restored_files += _write_files(files)

        openbao_data = {}
        for scope in selected:
            if backupsecrets.entry(scope) in entries:
                try:
                    openbao_data[scope] = json.loads(payload.read(backupsecrets.entry(scope)))
                except ValueError:
                    logger.error("Sicherung %s: %s unlesbar", name, backupsecrets.entry(scope))

    await session.commit()

    # Geheimnisse aus OpenBao zurücklegen (ab 0.56) - nach OpenBao oder, ohne
    # OpenBao, verschlüsselt in die Datenbank. Danach melden, was noch ins Leere
    # zeigt (Sicherungen von 0.52 bis 0.55 tragen nur die Verweise).
    openbao_restored: Dict[str, int] = {}
    for scope, data in openbao_data.items():
        if isinstance(data, dict) and data:
            openbao_restored[scope] = await backupsecrets.apply(session, scope, data, mode)
    if openbao_restored:
        await session.commit()
    dangling = await backupsecrets.dangling(session, selected)
    openbao_missing: Optional[dict] = None
    if dangling:
        openbao_missing = {
            "count": len(dangling),
            "items": dangling[:20],
            "message": (f"{len(dangling)} zurückgespielte Einträge verweisen auf OpenBao, dort liegt aber nichts "
                        "(Sicherung ohne die Inhalte aus OpenBao, also von 0.52 bis 0.55, oder OpenBao nicht "
                        "erreichbar). Diese Zugangsdaten bitte neu eingeben."),
        }
        logger.error("Nach dem Zurückspielen ohne Inhalt in OpenBao: %s", ", ".join(dangling[:5]))

    # Lokale Geheimnisse pruefen: der Schluessel steckt (seit 0.20) nicht mehr in
    # der Sicherung. Fehlt er hier, sind die Zugaenge zwar zurueck, aber nicht
    # lesbar - das muss laut gesagt werden, nicht erst beim naechsten NAS-Login.
    key_problem: Optional[dict] = None
    if any(s in ("nas_backup", "settings") for s in selected):
        from . import secretbox, vault
        secretbox.reset_cache()                 # evtl. secret.key aus alter Sicherung
        try:
            rewrap = await vault.reencrypt_all(session)
            bad = [f["where"] for f in rewrap["failed"]]
        except secretbox.SecretBoxError as exc:
            bad = [str(exc)]
        if bad:
            key_problem = {
                "count": len(bad),
                "items": bad[:20],
                "message": (f"Schlüssel fehlt, bitte hinterlegen: {len(bad)} zurückgespielte Zugangsdaten "
                            "lassen sich mit dem Schlüssel dieses Servers nicht entschlüsseln. Den Schlüssel "
                            "des alten Servers (secrets/secret_key bzw. RIMPERIO_SECRET_KEY) als "
                            "RIMPERIO_SECRET_KEY_FILE hinterlegen und das Backend neu starten."),
            }
            logger.error("Nach dem Zurückspielen nicht lesbar: %s", ", ".join(bad[:5]))

    result = {
        "restored": True,
        "backup": name,
        "mode": mode,
        "scopes": selected,
        "tables": report,
        "files": restored_files,
        "compatibility": compatibility,
        "backup_version": manifest.get("server_version"),
        "server_version": settings.app_version,
        "secret_key_missing": key_problem,
        "openbao_restored": openbao_restored,
        "openbao_missing": openbao_missing,
        # Ganzer Tresor: neuer Wiederherstellungsschlüssel (nur hier, einmal).
        "vault": vault_result,
    }
    logger.warning("Sicherung zurückgespielt: %s (%s, Modus %s)", name, ", ".join(selected), mode)
    return result


def _open_payload(cipher: bytes, keys: List[str], params: dict, asked: bool) -> bytes:
    """Mit dem ersten passenden Schluessel oeffnen. ``asked``: der Schluessel wurde eingegeben."""
    for i, key in enumerate(keys, 1):
        try:
            return decrypt_bytes(cipher, key, params)
        except WrongPassphrase:
            if i == len(keys):
                if asked:
                    raise
                raise ValueError("Der Backup-Schlüssel dieses Servers passt nicht zu dieser Sicherung. Bitte den "
                                 "des Servers eingeben, der sie gemacht hat.") from None
    raise ValueError("Diese Sicherung ist verschlüsselt — Passwort erforderlich.")


async def own_keys(session: AsyncSession) -> List[str]:
    """Schluessel, die dieser Server von selbst probieren darf: sein Backup-Schluessel und der aus der
    Installation - nach dem Zurueckspielen eines anderen Servers gilt dessen Schluessel, was vorher
    entstand (etwa die Sicherung vor dem Eingriff), braucht aber noch den ersten."""
    from . import backupjobs
    return list(dict.fromkeys(k for k in (await server_key(session), backupjobs.initial_key()) if k))


async def server_key(session: AsyncSession, create: bool = False) -> str:
    """Backup-Schluessel des Servers (liegt in Vaultwarden bzw. lokal verschluesselt)."""
    from . import backupjobs, vault
    try:
        sid = await backupjobs.default_key(session, create=create)
        return (await vault.get(session, sid)).get("password") or "" if sid else ""
    except Exception as exc:                                        # defensiv
        logger.warning("Backup-Schlüssel des Servers nicht lesbar: %s", exc)
        return ""


# =============================================================================
# Aufraeumen
# =============================================================================
RETENTION_KEY = "backup.local_retention"


def default_retention() -> dict:
    """Vorgabe, solange unter *Sicherung -> Aufbewahrung* nichts gespeichert ist.

    ``RIMPERIO_KEEP_BACKUPS`` (bisher die einzige Stellschraube) bleibt als "letzte n"
    erhalten; dazu Generationen und ein Mindestmass an freiem Platz.
    """
    try:
        keep = int(os.getenv("RIMPERIO_KEEP_BACKUPS", "") or 5)
    except ValueError:
        keep = 5
    return retention.clean({"keep_last": keep, "daily": 7, "weekly": 4, "monthly": 6, "min_free_pct": 10})


async def get_retention(session: AsyncSession) -> dict:
    from .models import Setting
    from sqlalchemy import select
    row = (await session.execute(select(Setting).where(Setting.key == RETENTION_KEY))).scalar_one_or_none()
    if row is None or not isinstance(row.value, dict):
        return default_retention()
    return retention.clean(row.value, base=default_retention())


async def set_retention(session: AsyncSession, policy: dict) -> dict:
    from .models import Setting
    from sqlalchemy import select
    value = retention.clean(policy, base=await get_retention(session))
    row = (await session.execute(select(Setting).where(Setting.key == RETENTION_KEY))).scalar_one_or_none()
    if row is None:
        session.add(Setting(key=RETENTION_KEY, value=value,
                            description="Aufbewahrung der Sicherungen von RIMPERIO selbst (/backups)"))
    else:
        row.value = value
    await session.commit()
    return value


def _stamp(path: Path) -> datetime:
    """Zeitpunkt einer Sicherung: aus dem Namen (UTC), sonst Aenderungszeit der Datei."""
    m = re.match(r"^rimperio-backup-(\d{8}-\d{6})", path.name)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        except ValueError:
            pass
    return datetime.utcfromtimestamp(path.stat().st_mtime)


def retention_plan(policy: Optional[dict] = None) -> dict:
    """Was die Aufbewahrung jetzt behalten bzw. loeschen wuerde - ohne zu loeschen."""
    pol = retention.clean(policy if policy is not None else default_retention())
    items = []
    if BACKUP_DIR.is_dir():
        for path in BACKUP_DIR.glob("rimperio-backup-*.zip"):
            try:
                items.append({"id": path.name, "name": path.name, "at": _stamp(path),
                              "size": path.stat().st_size})
            except OSError:
                continue
    free = total = None
    if pol.get("min_free_pct") and BACKUP_DIR.is_dir():
        total, _, free = shutil.disk_usage(BACKUP_DIR)
    return retention.plan(items, pol, free_bytes=free, total_bytes=total)


def prune_policy(policy: dict) -> int:
    """Sicherungen nach der Regel loeschen; die neueste bleibt immer."""
    result = retention_plan(policy)
    removed = 0
    for item in result["delete"]:
        try:
            (BACKUP_DIR / item["name"]).unlink()
            removed += 1
        except OSError as exc:
            logger.warning("Alte Sicherung %s nicht gelöscht: %s", item["name"], exc)
    if removed:
        logger.info("%s alte Sicherungen entfernt (Aufbewahrung: %s)", removed, result["summary"])
    return removed


def prune(keep: int = 0) -> int:
    """Nur die neuesten ``keep`` behalten (alter Weg, z. B. ``POST /api/backup/prune?keep=5``).
    keep=0 nimmt die Vorgabe - die gespeicherte Regel gilt mit ``prune_auto``."""
    if keep <= 0:
        return prune_policy(default_retention())
    return prune_policy({"keep_last": keep})


async def prune_auto(session: AsyncSession) -> int:
    """Mit der gespeicherten Regel aufraeumen (nach jeder neuen Sicherung und taeglich)."""
    return prune_policy(await get_retention(session))


def disk_usage() -> dict:
    """Wie viel Platz belegen die Sicherungen, wie viel ist noch frei?"""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    from . import backupintake
    used = sum(p.stat().st_size for p in BACKUP_DIR.glob("rimperio-backup-*.zip")) + backupintake.waiting_bytes()
    total, _, free = shutil.disk_usage(BACKUP_DIR)
    return {
        "directory": str(BACKUP_DIR),
        "backup_bytes": used,
        "free_bytes": free,
        "total_bytes": total,
        "count": len(list(BACKUP_DIR.glob("rimperio-backup-*.zip"))),
    }
