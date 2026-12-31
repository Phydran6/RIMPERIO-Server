# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Befehle an Mobilgeräte: was gibt es, wer darf was, Warteschlange
# ==============================================================================
"""
Eine Liste für beide Welten. Der Name (``lock``, ``wipe`` ...) ist in
Oberfläche, App und Schnittstelle derselbe; wie er auf dem Gerät heißt, wissen
app/mdm/apple.py und app/mdm/android.py.

Alles läuft über die Warteschlange ``mdm_commands``: Handys sind oft aus, im
Funkloch oder gesperrt. Der Befehl wartet, bis sich das Gerät meldet.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import secretbox
from ..models import MdmCommand, MdmDevice, MdmEvent
from . import catalog, watch

OPEN = ("queued", "sent", "notnow")
APPROVAL = "approval"                   # wartet auf die Freigabe durch eine zweite Person
APPROVAL_HOURS = 72
# Android ohne Arbeitsprofil: Das kann eine gewöhnliche App, teils erst nach einer Freigabe am Gerät.
WITHOUT_PROFILE = ("sync", "refresh", "lock", "lost_sound", "locate", "message", "unenroll", "logs", "app_backup", "app_restore", "file_restore",
                   "data_restore", "device_restore")
SECRET_FIELDS = ("passcode", "password")


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "string"                # string | text | boolean | choice | secret | profile
    required: bool = False
    max: int = 500
    hint: str = ""
    platform: str = ""                  # "" = beide
    default: Any = None


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    hint: str = ""
    apple: str = ""                     # RequestType bei Apple ("" = gibt es dort nicht)
    android: bool = False
    supervised: bool = False            # Apple: nur betreut
    owner: bool = False                 # Android: nur vollständig verwaltet
    byod: bool = True                   # auch auf privaten Geräten
    min_os: str = ""                    # Apple
    danger: bool = False                # löscht etwas oder sperrt aus -> Rückfrage
    user: bool = True                   # darf von Hand ausgelöst werden
    fields: Tuple[Field, ...] = field(default_factory=tuple)
    hours: int = 0                      # danach nicht mehr zustellen (0 = unbegrenzt)
    priority: int = 50


_ALL = [
    Kind("sync", "Jetzt abgleichen", "Gerät wecken, fehlende Einstellungen und Apps nachschicken.", apple="*", android=True),
    Kind("refresh", "Bestand abfragen", "Gerätedaten, Sicherheit, Apps, Profile und Zertifikate neu einlesen.",
         apple="*", android=True),
    Kind("lock", "Sperren", "Bildschirm sofort sperren.", apple="DeviceLock", android=True, priority=5, hours=72, fields=(
        Field("message", "Text auf dem Sperrbildschirm", max=250), Field("phone", "Telefonnummer dazu", max=40))),
    Kind("clear_passcode", "Gerätecode zurücksetzen",
         "iPhone: Code entfernen, der Benutzer vergibt einen neuen. Android: neuen Code setzen.",
         apple="ClearPasscode", android=True, byod=False, danger=True, priority=5, hours=72, fields=(
             Field("passcode", "Neuer Code", type="secret", max=64, platform="android",
                   hint="Leer: Code entfernen, wenn die Richtlinie das zulässt."),)),
    Kind("lost_on", "Verloren-Modus einschalten",
         "Gerät sperren und Nachricht zeigen. Der Standort lässt sich danach abfragen.",
         apple="EnableLostMode", android=True, supervised=True, owner=True, byod=False, priority=4, fields=(
             Field("message", "Nachricht für Finder", type="text", max=500), Field("phone", "Telefonnummer", max=40),
             Field("footnote", "Fußzeile", max=120, platform="apple"))),
    Kind("lost_off", "Verloren-Modus ausschalten", apple="DisableLostMode", android=True, supervised=True, owner=True,
         byod=False, priority=4),
    Kind("lost_sound", "Ton abspielen", "Zwei Minuten lauter Ton, auch wenn das Gerät stumm ist.",
         apple="PlayLostModeSound", android=True, supervised=True, owner=True, byod=False, min_os="10.3",
         priority=4, hours=1),
    Kind("locate", "Standort abfragen", "iPhone: nur im Verloren-Modus.", apple="DeviceLocation", android=True,
         supervised=True, owner=True, byod=False, priority=4, hours=24),
    Kind("message", "Nachricht senden", "Erscheint als Benachrichtigung auf dem Gerät.", android=True, priority=20,
         hours=168, fields=(Field("message", "Nachricht", type="text", required=True, max=1000),)),
    Kind("restart", "Neu starten", apple="RestartDevice", android=True, supervised=True, owner=True, byod=False,
         min_os="10.3", danger=True, hours=24),
    Kind("shutdown", "Ausschalten", "Das Gerät ist danach nicht mehr erreichbar, bis es jemand einschaltet.",
         apple="ShutDownDevice", supervised=True, byod=False, min_os="10.3", danger=True, hours=24),
    Kind("wipe", "Zurücksetzen (alles löschen)",
         "Setzt das Gerät auf Werkseinstellungen zurück. Alle Daten sind weg.", apple="EraseDevice", android=True,
         owner=True, byod=False, danger=True, priority=1, fields=(
             Field("preserve_data_plan", "eSIM behalten", type="boolean", platform="apple", default=True),
             Field("disallow_proximity", "Schnellstart neben anderem iPhone verhindern", type="boolean",
                   platform="apple"),
             Field("return_to_service", "Danach von selbst wieder einrichten (ab iOS 17)", type="boolean",
                   platform="apple", hint="Das Gerät registriert sich ohne Zutun neu."),
             Field("wifi_profile_id", "Richtlinie mit dem WLAN dafür", type="profile", platform="apple"),
             Field("external_storage", "Speicherkarte mit löschen", type="boolean", platform="android"),
             Field("keep_frp", "Schutz vor Wiederverwendung (Google-Konto) aufheben", type="boolean",
                   platform="android", default=True))),
    Kind("unenroll", "Verwaltung beenden",
         "Entfernt Einstellungen und Firmen-Apps. Private Daten bleiben. Danach ist das Gerät nicht mehr verwaltet.",
         apple="RemoveProfile", android=True, danger=True, priority=2),
    Kind("rename", "Umbenennen", apple="Settings", android=False, supervised=True, byod=False, fields=(
        Field("name", "Gerätename", required=True, max=60),)),
    Kind("bypass_code", "Umgehungscode der Aktivierungssperre holen",
         "Damit lässt sich ein Gerät nach dem Zurücksetzen ohne den Apple-Account des Benutzers einrichten. "
         "Apple gibt den Code nur in den ersten 15 Tagen nach der Einrichtung heraus.",
         apple="ActivationLockBypassCode", supervised=True, byod=False),
    Kind("clear_bypass_code", "Umgehungscode auf dem Gerät löschen", apple="ClearActivationLockBypassCode",
         supervised=True, byod=False, danger=True),
    Kind("clear_restrictions", "Bildschirmzeit-Code entfernen", apple="ClearRestrictionsPassword", supervised=True,
         byod=False, danger=True),
    Kind("mirror_on", "Bildschirm auf AirPlay übertragen", "Der Benutzer muss zustimmen.", apple="RequestMirroring",
         hours=1, fields=(Field("name", "Name des Empfängers", max=120), Field("device_id", "oder MAC-Adresse", max=20),
                          Field("password", "Kennwort des Empfängers", type="secret", max=64))),
    Kind("mirror_off", "Übertragung beenden", apple="StopMirroring", supervised=True, byod=False, hours=1),
    Kind("esim_refresh", "eSIM neu laden", "Fragt beim Anbieter nach einem neuen eSIM-Profil.",
         apple="RefreshCellularPlans", byod=False, min_os="13.0", fields=(
             Field("url", "Adresse des eSIM-Servers (vom Anbieter)", required=True, max=250),)),
    Kind("validate_apps", "Firmen-Apps freischalten", "Prüft die Signatur eigener Apps neu.",
         apple="ValidateApplications", min_os="9.2"),
    Kind("users", "Benutzer abfragen (geteiltes iPad)", apple="UserList", byod=False, min_os="9.3"),
    Kind("logout_user", "Benutzer abmelden (geteiltes iPad)", apple="LogOutUser", byod=False, min_os="9.3", danger=True),
    Kind("delete_user", "Benutzer vom geteilten iPad löschen", apple="DeleteUser", byod=False, min_os="9.3",
         danger=True, fields=(Field("name", "Verwalteter Apple-Account", required=True, max=200),
                              Field("force", "Auch wenn noch Daten zu sichern sind", type="boolean"))),
    Kind("logs", "Protokoll des Agents holen", android=True, hours=72),
    # ab hier: löst RIMPERIO selbst aus
    Kind("app_backup", "Jetzt sichern", android=True, owner=True, user=False, priority=90, hours=24),
    Kind("app_restore", "App wiederherstellen", android=True, owner=True, user=False, priority=65, hours=168),
    Kind("file_restore", "Dateien zurückholen", android=True, owner=True, user=False, priority=66, hours=168),
    Kind("data_restore", "Kontakte und andere Daten zurückholen", android=True, owner=True, user=False, priority=64, hours=168),
    Kind("device_restore", "Alles zurückholen", android=True, owner=True, user=False, priority=67, hours=720),
    Kind("info", "Gerätedaten lesen", apple="DeviceInformation", user=False, priority=60),
    Kind("security", "Sicherheit lesen", apple="SecurityInfo", user=False, priority=61),
    Kind("apps", "Apps lesen", apple="InstalledApplicationList", user=False, priority=80),
    Kind("managed_apps", "Verwaltete Apps lesen", apple="ManagedApplicationList", user=False, priority=81),
    Kind("profiles", "Profile lesen", apple="ProfileList", user=False, priority=62),
    Kind("certs", "Zertifikate lesen", apple="CertificateList", user=False, priority=82),
    Kind("feedback", "Rückmeldung der App lesen", apple="ManagedApplicationFeedback", user=False, priority=83),
    Kind("org_info", "Absender eintragen", apple="Settings", user=False, priority=30),
    Kind("ddm", "Deklarationen abgleichen", apple="DeclarativeManagement", user=False, priority=35),
    Kind("renew", "Registrierung erneuern", apple="InstallProfile", user=False, priority=10),
    Kind("install_profile", "Richtlinie installieren", apple="InstallProfile", user=False, priority=40),
    Kind("remove_profile", "Richtlinie entfernen", apple="RemoveProfile", user=False, priority=41),
    Kind("settings", "Einstellungen setzen", apple="Settings", user=False, priority=45),
    Kind("install_app", "App installieren", apple="InstallApplication", user=False, priority=70),
    Kind("remove_app", "App entfernen", apple="RemoveApplication", user=False, priority=71),
    Kind("app_config", "App-Vorgaben setzen", apple="Settings", user=False, priority=72),
    Kind("configured", "Einrichtung freigeben", apple="DeviceConfigured", user=False, priority=900),
]
KINDS: Dict[str, Kind] = {k.key: k for k in _ALL}


class CommandError(ValueError):
    """Klartext für die Oberfläche."""


def label(kind: str) -> str:
    return KINDS[kind].label if kind in KINDS else kind


def is_apple(device: MdmDevice) -> bool:
    return device.platform in ("ios", "ipados")


def obstacle(kind: Kind, device: MdmDevice) -> str:
    """Warum geht der Befehl auf diesem Gerät nicht? "" = geht."""
    if is_apple(device):
        if not kind.apple:
            return "gibt es auf iPhone und iPad nicht"
        if kind.supervised and not device.supervised:
            return "braucht ein betreutes Gerät"
        if not kind.byod and device.channel == "user":
            return "auf privaten Geräten nicht möglich"
        if kind.key == "wipe" and device.ownership == "personal":
            return "auf privaten Geräten nicht möglich"
        if kind.min_os and catalog.version_tuple(device.os_version) < catalog.version_tuple(kind.min_os):
            return f"braucht iOS {kind.min_os}"
        if kind.key in ("locate", "lost_off", "lost_sound") and not device.lost_mode:
            return "nur im Verloren-Modus"
        if kind.key in ("users", "logout_user", "delete_user") and not (device.info or {}).get("IsMultiUser"):
            return "nur auf geteilten iPads"
        return ""
    if not kind.android:
        return "gibt es auf Android nicht"
    if (kind.owner or not kind.byod) and device.channel == "work":
        return "im Arbeitsprofil nicht möglich"
    if device.channel == "app":
        if kind.key == "locate" and device.ownership == "personal":
            return "auf privaten Geräten nicht möglich"
        if kind.key not in WITHOUT_PROFILE:
            return "ohne Arbeitsprofil nicht möglich"
    return ""


def available(device: MdmDevice) -> List[Dict[str, Any]]:
    """Befehle für die Oberfläche: was geht, was nicht und warum."""
    platform = "apple" if is_apple(device) else "android"
    out = []
    for kind in _ALL:
        if not kind.user or (platform == "apple" and not kind.apple) or (platform == "android" and not kind.android):
            continue
        out.append({"key": kind.key, "label": kind.label, "hint": kind.hint, "danger": kind.danger,
                    "blocked": obstacle(kind, device),
                    "fields": [{"name": f.name, "label": f.label, "type": f.type, "required": f.required,
                                "max": f.max, "hint": f.hint, "default": f.default}
                               for f in kind.fields if f.platform in ("", platform)]})
    return out


def clean(kind: Kind, device: MdmDevice, values: Dict[str, Any]) -> Dict[str, Any]:
    platform, out = "apple" if is_apple(device) else "android", {}
    for item in kind.fields:
        if item.platform not in ("", platform):
            continue
        value = values.get(item.name, item.default)
        if item.type == "boolean":
            out[item.name] = bool(value)
        elif item.type == "profile":
            if value:
                try:
                    out[item.name] = int(value)
                except (TypeError, ValueError) as exc:
                    raise CommandError(f"{item.label}: ungültig") from exc
        else:
            text = str(value or "").strip()
            if len(text) > item.max:
                raise CommandError(f"{item.label}: höchstens {item.max} Zeichen")
            if text:
                out[item.name] = text
        if item.required and not out.get(item.name):
            raise CommandError(f"{item.label} fehlt")
    if kind.key == "lost_on" and not (out.get("message") or out.get("phone")):
        raise CommandError("Bitte eine Nachricht oder eine Telefonnummer angeben.")
    if kind.key == "mirror_on" and not (out.get("name") or out.get("device_id")):
        raise CommandError("Bitte den Empfänger angeben.")
    if kind.key == "esim_refresh" and not str(out.get("url")).startswith("https://"):
        raise CommandError("Die Adresse des eSIM-Servers beginnt mit https://")
    return out


async def open_commands(db: AsyncSession, device_id: int, kinds: Optional[Iterable[str]] = None) -> List[MdmCommand]:
    query = select(MdmCommand).where(MdmCommand.device_id == device_id, MdmCommand.status.in_(OPEN))
    if kinds is not None:
        query = query.where(MdmCommand.kind.in_(list(kinds)))
    return list((await db.execute(query.order_by(MdmCommand.priority, MdmCommand.id))).scalars().all())


async def enqueue(db: AsyncSession, device: MdmDevice, kind: str, payload: Optional[Dict[str, Any]] = None, *,
                  origin: str = "system", user: str = "", once: bool = True,
                  same: Tuple[str, ...] = (), approval: bool = False) -> Optional[MdmCommand]:
    """Befehl einreihen (ohne commit).

    ``once``: wartet derselbe Befehl schon, kommt kein zweiter dazu. ``same``
    nennt die Felder, an denen „derselbe“ zu erkennen ist (z. B. die App).
    """
    spec, payload = KINDS[kind], protect(payload or {})
    if once:
        for waiting in await open_commands(db, device.id, [kind]):
            if all((waiting.payload or {}).get(k) == payload.get(k) for k in same):
                if waiting.status != "sent":
                    waiting.payload = {**(waiting.payload or {}), **payload}
                return waiting
    command = MdmCommand(device_id=device.id, uuid=str(uuid.uuid4()).upper(), kind=kind, payload=payload,
                         status=APPROVAL if approval else "queued", priority=spec.priority, origin=origin,
                         created_by=(user or "")[:64], expires_at=_expiry(spec, approval))
    db.add(command)
    await db.flush()
    return command


def _expiry(spec: Kind, approval: bool = False) -> Optional[datetime]:
    hours = APPROVAL_HOURS if approval else spec.hours
    return datetime.utcnow() + timedelta(hours=hours) if hours else None


def approve(command: MdmCommand, user: str) -> None:
    """Freigeben. Wer einen Befehl ausgelöst hat, kann ihn nicht selbst freigeben."""
    if command.status != APPROVAL:
        raise CommandError("Der Befehl wartet nicht auf eine Freigabe.")
    if (command.created_by or "") == user:
        raise CommandError("Die Freigabe muss von einer zweiten Person kommen.")
    command.status, command.expires_at = "queued", _expiry(KINDS[command.kind])
    command.result = {**(command.result or {}), "approved_by": user}


def protect(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Kennwörter liegen bis zur Zustellung verschlüsselt in der Warteschlange."""
    return {k: {"$enc": secretbox.encrypt(v)} if k in SECRET_FIELDS and isinstance(v, str) else v
            for k, v in payload.items()}


def plain(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Gegenstück zu ``protect`` - nur beim Zustellen."""
    return {k: secretbox.decrypt(v["$enc"]) if isinstance(v, dict) and set(v) == {"$enc"} else v
            for k, v in (payload or {}).items()}


async def cancel_open(db: AsyncSession, device_id: int, reason: str, *, keep: Iterable[str] = ()) -> int:
    keep, count = set(keep), 0
    for command in await open_commands(db, device_id):
        if command.kind in keep:
            continue
        finish(command, "canceled", error=reason)
        count += 1
    return count


def finish(command: MdmCommand, status: str, *, error: str = "", result: Optional[dict] = None) -> None:
    command.status, command.error = status, (error or "")[:2000]
    command.finished_at = datetime.utcnow()
    if result is not None:
        command.result = result
    watch.finished(command)
    # Kennwörter haben nach der Zustellung nichts mehr im Verlauf verloren.
    if command.payload and any(k in command.payload for k in SECRET_FIELDS):
        command.payload = {k: ("***" if k in SECRET_FIELDS else v) for k, v in command.payload.items()}


def event(db: AsyncSession, device: MdmDevice, kind: str, message: str, *, level: str = "info",
          actor: str = "system") -> None:
    """Zeile im Verlauf des Geräts (ohne commit)."""
    db.add(MdmEvent(device_id=device.id, kind=kind[:48], level=level, message=message[:1000], actor=actor[:64]))


def public(command: MdmCommand) -> Dict[str, Any]:
    from ..rmm import iso
    hidden = {k: v for k, v in (command.payload or {}).items() if k not in SECRET_FIELDS + ("hash",)}
    return {"id": command.id, "kind": command.kind, "label": label(command.kind), "status": command.status,
            "origin": command.origin, "created_by": command.created_by or "", "payload": hidden,
            "result": command.result or {}, "error": command.error or "", "attempts": command.attempts or 0,
            "created_at": iso(command.created_at), "sent_at": iso(command.sent_at),
            "finished_at": iso(command.finished_at), "expires_at": iso(command.expires_at)}
