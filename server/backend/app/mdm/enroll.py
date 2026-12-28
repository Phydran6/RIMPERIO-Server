# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.23.55.00
# Beschreibung: RIMPERIO - Geräte registrieren: Einladungen, Registrierungsprofil, private Geräte
# ==============================================================================
"""
Wege in die Verwaltung:

* **Link oder QR-Code** - iPhone: Seite öffnen, Profil laden, in den
  Einstellungen installieren. Android: QR-Code beim ersten Start scannen
  (vollständig verwaltet) oder Agent installieren - ohne Arbeitsprofil (``app``: Die App
  läuft im privaten Bereich und kann, was Android jeder App erlaubt) oder mit (``work``).
  Ein Arbeitsprofil gibt es nur bei Enterprise, siehe ``android_channel``.
* **Apple Business** - das iPhone richtet sich beim ersten Einschalten selbst
  ein (app/mdm/ade.py).
* **Privates iPhone** - in den Einstellungen mit dem verwalteten Apple-Account
  anmelden. Firma und Privates bleiben getrennt, die Firma sieht nichts Privates.

Der Link enthält ein langes Zufallswort; gespeichert ist nur sein Abdruck. Eine
Einladung zählt erst, wenn sich wirklich ein Gerät registriert - nicht schon,
wenn ein Mailprogramm den Link zur Vorschau öffnet.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmAdeDevice, MdmAdeProfile, MdmChallenge, MdmDevice, MdmEnrollment, MdmOrg
from . import apns, catalog, links, pki, profiles
from . import org as orgs

# Ohne 0/O und 1/I/L: der Code wird auch abgetippt.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CHANNELS = {"apple": ("device", "user"), "android": ("owner", "work", "app"), "any": ("device",)}


class EnrollError(ValueError):
    """Klartext für die Seite auf dem Gerät."""


def new_token() -> str:
    """20 Zeichen, in Vierergruppen lesbar (rund 99 Bit)."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(20))
    return "-".join(raw[i:i + 4] for i in range(0, 20, 4))


def normalize(token: str) -> str:
    raw = re.sub(r"[^A-Z0-9]", "", (token or "").upper())[:40]
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def android_channel(org: Optional[MdmOrg], channel: str) -> str:
    """Wie sich ein Android-Gerät mit so einer Einladung anmeldet: owner | app | work.

    In der Familie entsteht nie ein Arbeitsprofil - auch nicht mit Einladungen aus der Zeit vor dem Wechsel zu
    Family oder von einer älteren App, die noch eines verlangt.
    """
    if channel == "owner":
        return "owner"
    return "app" if channel == "app" or orgs.is_home(org) else "work"


def ownership(org: Optional[MdmOrg], row: MdmEnrollment) -> str:
    """Wem gehört das Android-Gerät? Die Handys der Familie gehören zum Haushalt."""
    return "company" if row.channel != "owner" and orgs.is_home(org) else row.ownership or "company"


async def create(db: AsyncSession, org: MdmOrg, values: Dict[str, Any], user: str) -> Tuple[MdmEnrollment, str]:
    platform = values.get("platform") or "any"
    channel = values.get("channel") or CHANNELS[platform][0]
    if platform not in CHANNELS or channel not in CHANNELS[platform] + (("owner", "work", "app") if platform == "any" else ()):
        raise EnrollError("Diese Art der Registrierung gibt es für das System nicht.")
    if channel in ("work", "app") and orgs.is_home(org):
        channel, values = "app", {**values, "ownership": "company"}
    elif channel == "work" and not orgs.chosen(org):
        raise EnrollError("Ein Arbeitsprofil gibt es nur bei Enterprise. Bitte zuerst wählen, ob es hier um die Familie oder um eine "
                          "Firma geht (Mobilgeräte → Einrichtung).")
    owned = "personal" if channel in ("user", "work") else (values.get("ownership") or "company")
    if owned not in ("company", "personal"):
        raise EnrollError("Bitte angeben, wem das Gerät gehört.")
    email = str(values.get("user_email") or "").strip()[:200]
    if channel == "user" and "@" not in email:
        raise EnrollError("Für ein privates iPhone braucht es den verwalteten Apple-Account der Person.")
    token, days = new_token(), values.get("days")
    options = {k: v for k, v in (values.get("options") or {}).items() if k not in ("wifi_password", "child_id", "replaces")}
    if values.get("child_id"):
        if channel in ("user", "work", "app"):
            raise EnrollError("Die Kindersicherung braucht ein vollständig verwaltetes Gerät.")
        options["child_id"] = int(values["child_id"])
    if values.get("replaces"):                                      # Umstellung: Dieses Gerät geht danach
        options["replaces"], values = int(values["replaces"]), {**values, "max_uses": 1}
    row = MdmEnrollment(
        tenant_id=org.tenant_id, label=str(values.get("label") or "")[:128], token_hash=pki.digest(token),
        platform=platform, channel=channel, ownership=owned,
        user_name=str(values.get("user_name") or "").strip()[:200], user_email=email,
        group_ids=[int(g) for g in values.get("group_ids") or []][:50],
        # Das WLAN-Kennwort steht nur im QR-Code, nie in der Datenbank.
        options=options,
        max_uses=max(0, int(values.get("max_uses") if values.get("max_uses") is not None else 1)),
        expires_at=datetime.utcnow() + timedelta(days=int(days)) if days else None, created_by=user[:64])
    db.add(row)
    await db.flush()
    return row, token


def renewable(row: MdmEnrollment) -> str:
    """"" = es gibt einen neuen Link dazu, sonst der Grund."""
    if row.revoked:
        return "Diese Einladung wurde zurückgezogen."
    if row.max_uses and (row.uses or 0) >= row.max_uses:
        return "Diese Einladung ist schon benutzt. Für ein weiteres Gerät bitte eine neue anlegen."
    return ""


def renew(row: MdmEnrollment, days: int) -> str:
    """Neuer Link zur selben Einladung (ohne commit). Den alten kennt niemand mehr - er gilt danach auch nicht mehr."""
    reason = renewable(row)
    if reason:
        raise EnrollError(reason)
    token = new_token()
    row.token_hash, row.progress = pki.digest(token), None
    row.expires_at = datetime.utcnow() + timedelta(days=days) if days else None
    return token


def usable(row: Optional[MdmEnrollment]) -> str:
    """"" = gilt, sonst der Grund."""
    if row is None:
        return "Diese Einladung gibt es nicht mehr. Bitte den Link aus der neuesten Einladung öffnen."
    if row.revoked:
        return "Diese Einladung wurde zurückgezogen."
    if row.expires_at and row.expires_at < datetime.utcnow():
        return "Diese Einladung ist abgelaufen."
    if row.max_uses and (row.uses or 0) >= row.max_uses:
        return "Diese Einladung ist schon benutzt."
    return ""


async def find(db: AsyncSession, token: str) -> Optional[MdmEnrollment]:
    return (await db.execute(select(MdmEnrollment).where(MdmEnrollment.token_hash == pki.digest(normalize(token)))
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


# -----------------------------------------------------------------------------
# Wie weit ist das Gerät gekommen?
# -----------------------------------------------------------------------------
# Schritt -> (Text in der Oberfläche, Farbe). Ohne das sähe man im Web nichts, bis alles geklappt hat.
STEPS: Dict[str, Tuple[str, str]] = {
    "opened": ("Link geöffnet", "info"),
    "app": ("Verwaltungs-App geöffnet", "info"),
    "blocked": ("Gerät lässt kein Arbeitsprofil zu", "error"),
    "provisioning": ("Arbeitsprofil wird angelegt", "info"),
    "profile": ("Arbeitsprofil ist da, Anmeldung läuft", "info"),
    "failed": ("Anmeldung gescheitert", "error"),
    "done": ("Angemeldet", "ok"),
}
FROM_APP = ("app", "blocked", "provisioning", "profile", "failed")


def track(row: MdmEnrollment, step: str, text: str = "", device: str = "") -> None:
    """Stand an der Einladung vermerken (ohne commit). Ein erneutes Öffnen des Links verdeckt keinen späteren Schritt."""
    before = row.progress or {}
    if step == "opened" and before.get("step") not in (None, "opened"):
        return
    row.progress = {"step": step, "text": text[:500], "device": device[:120] or before.get("device") or "",
                    "at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "mailed": before.get("mailed") or ""}


def progress(row: MdmEnrollment) -> Dict[str, str]:
    known = row.progress or {}
    if known.get("step") not in STEPS:
        known = {"step": "done" if row.uses else "waiting", "mailed": known.get("mailed")}
    label, level = STEPS.get(known["step"], ("Link noch nicht geöffnet", "none"))
    return {"step": known["step"], "label": label, "level": level, "text": known.get("text") or "",
            "device": known.get("device") or "", "at": known.get("at") or "", "mailed": known.get("mailed") or ""}


async def _org(db: AsyncSession, tenant_id: Optional[int]) -> MdmOrg:
    return await orgs.ensure(db, tenant_id)


# -----------------------------------------------------------------------------
# Registrierungsprofil
# -----------------------------------------------------------------------------
async def profile(db: AsyncSession, org: MdmOrg, detail: Dict[str, Any], *, enrollment_id: Optional[int] = None,
                  device_id: Optional[int] = None, removable: bool = True, hours: int = 48,
                  known: Optional[Dict[str, Any]] = None) -> bytes:
    """Unterschriebenes Registrierungsprofil. ``known``: Angaben eines schon registrierten Geräts."""
    if not orgs.server_url(org):
        raise EnrollError("RIMPERIO hat noch keine Adresse mit https://. Bitte an die Administration wenden.")
    if known:
        mdm = known
    else:
        cert = await apns.active(db, org.tenant_id)
        if cert is None:
            raise EnrollError("Es ist noch kein Push-Zertifikat von Apple eingerichtet. Bitte an die "
                              "Administration wenden.")
        mdm = profiles.mdm_settings(org, cert.topic, channel=detail.get("channel") or "device",
                                    ownership=detail.get("ownership") or "company",
                                    assigned_id=detail.get("user_email") or "", shared=bool(detail.get("shared")))
    value = await profiles.challenge(db, org, purpose="identity", device_id=device_id, enrollment_id=enrollment_id,
                                     detail={**detail, "mdm": mdm}, hours=hours)
    raw = profiles.enrollment_profile(org, mdm, value, removable=removable)
    signed = await profiles.signed(db, org, raw)
    await db.commit()
    return signed


def _detail(row: MdmEnrollment) -> Dict[str, Any]:
    return {"channel": "user" if row.channel == "user" else "device", "ownership": row.ownership or "company",
            "user_name": row.user_name or "", "user_email": row.user_email or "", "groups": row.group_ids or []}


async def for_invitation(db: AsyncSession, row: MdmEnrollment) -> bytes:
    reason = usable(row)
    if reason:
        raise EnrollError(reason)
    if row.platform == "android" or row.channel in ("owner", "work", "app"):
        raise EnrollError("Diese Einladung ist für Android.")
    if row.channel == "user":
        raise EnrollError("Ein privates iPhone wird in den Einstellungen angemeldet, nicht über ein Profil.")
    return await profile(db, await _org(db, row.tenant_id), _detail(row), enrollment_id=row.id)


async def profile_again(db: AsyncSession, org: MdmOrg, device: MdmDevice) -> bytes:
    """Neues Gerätezertifikat für ein registriertes Gerät - mit genau denselben festen Angaben wie damals."""
    known = (device.state or {}).get("mdm") or {}
    if not known.get("Topic"):
        raise profiles.ProfileError("Zu diesem Gerät fehlen die Angaben der ersten Registrierung.")
    detail = {"channel": device.channel, "ownership": device.ownership, "user_name": device.user_name or "",
              "user_email": device.user_email or "", "groups": []}
    return await profile(db, org, detail, enrollment_id=device.enrollment_id, device_id=device.id,
                         removable=device.channel != "ade" or bool((device.state or {}).get("removable")),
                         hours=24 * 14, known=known)


# -----------------------------------------------------------------------------
# Apple Business
# -----------------------------------------------------------------------------
async def for_ade(db: AsyncSession, org: MdmOrg, setup: MdmAdeProfile, info: Dict[str, Any]) -> bytes:
    from . import ade
    settings = {**ade.PROFILE_DEFAULTS, **(setup.settings or {})}
    serial = str(info.get("SERIAL") or "")
    row = (await db.execute(select(MdmAdeDevice).where(
        MdmAdeDevice.connection_id == setup.connection_id, MdmAdeDevice.serial == serial)
        .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    detail: Dict[str, Any] = {
        "channel": "ade", "ownership": "company", "groups": setup.group_ids or [], "shared": bool(settings["shared"]),
        "user_name": (row.user_name if row else "") or "", "user_email": (row.user_email if row else "") or ""}
    if settings["return_to_service"]:
        detail["rts"] = {"wifi_profile_id": settings["wifi_profile_id"]}
    return await profile(db, org, detail, removable=bool(settings["removable"]), hours=24)


def needs_update(setup: MdmAdeProfile, info: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Ist das iOS zu alt für dieses Einrichtungsprofil? Dann aktualisiert es sich vor der Registrierung."""
    wanted = (setup.settings or {}).get("min_os") or ""
    have = str(info.get("OS_VERSION") or "")
    if not wanted or not have or not info.get("MDM_CAN_REQUEST_SOFTWARE_UPDATE"):
        return None
    if catalog.version_tuple(have) >= catalog.version_tuple(wanted):
        return None
    return {"code": "com.apple.softwareupdate.required", "description": "minimum version",
            "message": f"Dieses Gerät braucht mindestens Version {wanted}.", "details": {"OSVersion": wanted}}


# -----------------------------------------------------------------------------
# Private iPhones (Anmeldung mit verwaltetem Apple-Account)
# -----------------------------------------------------------------------------
def discovery(org: MdmOrg) -> Dict[str, Any]:
    return {"Servers": [{"Version": "mdm-byod", "BaseURL": links.url(org, f"/api/mdm/apple/byod/{org.uuid}")}]}


async def org_for_account(db: AsyncSession, account: str) -> Optional[MdmOrg]:
    """Zu welcher Organisation gehört der Account? Über die offene Einladung dafür."""
    account = (account or "").strip().lower()
    if "@" not in account:
        return None
    rows = (await db.execute(select(MdmEnrollment).where(MdmEnrollment.channel == "user")
                             .order_by(MdmEnrollment.id.desc())
                             .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    for row in rows:
        if (row.user_email or "").strip().lower() == account and not usable(row):
            return await _org(db, row.tenant_id)
    return None


async def sign_in(db: AsyncSession, org: MdmOrg, account: str, code: str) -> str:
    """Einladungscode gegen einen kurzlebigen Schlüssel tauschen, mit dem das iPhone sein Profil holt."""
    row = await find(db, code)
    same = row is not None and row.channel == "user" and row.tenant_id == org.tenant_id and (
        not account or (row.user_email or "").strip().lower() == account.strip().lower())
    if not same:
        raise EnrollError("Der Code passt nicht zu diesem Account.")
    reason = usable(row)
    if reason:
        raise EnrollError(reason)
    value = await profiles.challenge(db, org, purpose="byod", enrollment_id=row.id, hours=1)
    await db.commit()
    return value


async def for_byod(db: AsyncSession, org: MdmOrg, bearer: str) -> Optional[bytes]:
    """Profil für den Schlüssel aus ``sign_in`` - None, wenn er nicht (mehr) gilt."""
    found = (await db.execute(select(MdmChallenge).where(
        MdmChallenge.token_hash == pki.digest(bearer or ""), MdmChallenge.purpose == "byod",
        MdmChallenge.org_id == org.id, MdmChallenge.expires_at > datetime.utcnow())
        .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    if found is None:
        return None
    row = (await db.execute(select(MdmEnrollment).where(MdmEnrollment.id == found.enrollment_id)
                            .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    if usable(row):
        return None
    return await profile(db, org, _detail(row), enrollment_id=row.id, hours=2)


# -----------------------------------------------------------------------------
# Was darf der Betreiber sehen? Steht auf der Seite, bevor jemand zustimmt.
# -----------------------------------------------------------------------------
def privacy(org: MdmOrg, channel: str, ownership: str, platform: str) -> Dict[str, List[str]]:
    options, personal = orgs.settings(org), ownership == "personal"
    if channel == "app":
        return _privacy_app(options, personal)
    can = ["Modell, Betriebssystem, freier Speicher, Akkustand", "ob ein Code gesetzt ist",
           "Einstellungen und Apps verteilen, die von uns kommen"]
    cannot = ["Fotos, Nachrichten, E-Mails, Anrufe, Browserverlauf", "Passwörter und Inhalte von Apps"]
    if personal:
        cannot += ["Ihre privaten Apps", "Ihren Standort", "das ganze Gerät löschen"]
        can.append("unsere Einstellungen und Apps wieder entfernen")
    else:
        can.append("das Gerät sperren und zurücksetzen (alles löschen)")
        if options["company_apps"]:
            can.append("welche Apps installiert sind (nicht, was darin passiert)")
        if platform == "android" and channel == "owner":
            can.append("Einstellungen des Handys ändern und einzelne Funktionen sperren")
        if platform == "android" and options["details"]:
            can.append("alle technischen Daten, die Android herausgibt (Netz, SIM, Sensoren, Einstellungen, Rechte der Apps)")
        if platform == "android" and channel == "owner" and options["device_logs"]:
            can.append("Protokolle des Geräts, zum Beispiel wann es entsperrt und welche App gestartet wurde")
            if options["network_logs"]:
                can.append("welche App sich mit welcher Adresse im Internet verbindet")
        if platform == "android" and channel == "owner" and options["mode"] == "home" and options["app_backup"]:
            can.append("Ihre Apps sichern und zurückholen" + (", dazu Dateien, die Apps offen ablegen" if options["backup_files"] else ""))
            can += _saved(options, cannot)
        if options["location"] == "always" and platform == "android":
            can.append("den Standort abfragen")
        elif options["location"] == "lost":
            can.append("den Standort, wenn das Gerät als verloren gemeldet ist")
        else:
            cannot.append("Ihren Standort")
    return {"can": can, "cannot": cannot}


def _saved(options: Dict[str, Any], cannot: List[str]) -> List[str]:
    """Bilder, Dateien, Kontakte ...: was gesichert wird. Streicht aus ``cannot``, was damit nicht mehr stimmt."""
    from . import databackup
    out, data = [], [k for k in options["backup_data"] if k not in databackup.PAUSED]
    if options["backup_all_files"]:
        out.append("alle Dateien im gemeinsamen Speicher sichern, ansehen und zurückholen (Bilder, Videos, Downloads, Dokumente), "
                   "wenn Sie das am Handy erlauben")
    elif options["backup_media"]:
        out.append("Ihre Bilder und Videos sichern, ansehen und zurückholen, wenn Sie das am Handy erlauben")
    if out:
        cannot[0] = cannot[0].replace("Fotos, ", "")
    named = [databackup.KINDS[k].label for k in data if databackup.KINDS[k].phone]
    if named:
        out.append(f"{', '.join(named[:-1])} und {named[-1]}".removeprefix(" und ") + " sichern und auf ein Handy von Ihnen zurückholen, wenn "
                   "Sie das am Handy erlauben - zu sehen ist nur die Anzahl")
    if "calls" in data:
        cannot[0] = cannot[0].replace("Anrufe, ", "")
    if "sms" in data:
        cannot[0] = cannot[0].replace("Nachrichten, ", "Chats, ")
    if "settings" in data:
        out.append("die Einstellungen des Handys sichern und zurückstellen")
    return out


def _privacy_app(options: Dict[str, Any], personal: bool) -> Dict[str, List[str]]:
    """Android ohne Arbeitsprofil: Alles Wichtige bestätigt die Person selbst."""
    can = ["Modell, Betriebssystem, freier Speicher, Akkustand, ob ein Code gesetzt ist",
           "Apps vorschlagen, aktualisieren und entfernen - Android fragt Sie dabei am Gerät",
           "Nachrichten schicken und einen Ton abspielen", "den Bildschirm sperren, wenn Sie das in der App einschalten"]
    cannot = ["Fotos, Nachrichten, E-Mails, Anrufe, Browserverlauf", "Passwörter und Inhalte von Apps"]
    if personal:
        cannot.append("das Gerät löschen, Einstellungen ändern oder Apps sperren")
    else:
        can.append("Einstellungen des Handys ändern, zum Beispiel Helligkeit und Töne - die übrigen erst, wenn Sie das in der App "
                   "freigeben")
        cannot.append("das Gerät löschen oder Apps sperren, solange Sie die volle Verwaltung nicht selbst in der App einschalten")
    if not personal and options["company_apps"] or personal and options["personal_apps"]:
        can.append("welche Apps installiert sind (nicht, was darin passiert)")
    else:
        cannot.append("Ihre übrigen Apps")
    if not personal and options["details"]:
        can.append("alle technischen Daten, die Android herausgibt (Netz, Sensoren, Einstellungen, Rechte der Apps)")
    if not personal and options["mode"] == "home" and options["app_backup"]:
        can.append("Ihre Apps sichern" + (", dazu Dateien, die Apps offen ablegen, wenn Sie den Dateizugriff einschalten"
                                          if options["backup_files"] else ""))
        can += _saved(options, cannot)
    if not personal and options["location"] == "always":
        can.append("den Standort abfragen, wenn Sie das in der App erlauben")
    else:
        cannot.append("Ihren Standort")
    return {"can": can, "cannot": cannot}
