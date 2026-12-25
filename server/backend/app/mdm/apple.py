# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.22.30.00
# Beschreibung: RIMPERIO - Gespräch mit iPhone und iPad: Anmeldung, Befehle abholen, Antworten
# ==============================================================================
"""
Zwei Adressen, an denen sich ein registriertes iPhone meldet:

* ``checkin`` - "ich bin neu", "das ist mein Push-Schlüssel", "ich melde mich ab"
* ``connect`` - "was soll ich tun?" - Antwort: ein Befehl oder nichts

Wer da spricht, sagt die Unterschrift in der Kopfzeile ``Mdm-Signature``: sie
stammt von dem Zertifikat, das RIMPERIO dem Gerät bei der Registrierung
ausgestellt hat (app/mdm/scep.py).

Vorsicht mit Fehlern: Auf ``403`` mit dem Code ``com.apple.unrecognized.device``
wirft sich ein iPhone selbst aus der Verwaltung. Diese Antwort gibt es deshalb
nur für Geräte, die in RIMPERIO ausdrücklich entlassen wurden - nie, weil
gerade eine Datenbank fehlt oder ein Zertifikat unbekannt ist.
"""
from __future__ import annotations

import base64
import json
import logging
import plistlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from cryptography import x509
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, tenancy
from ..models import (MdmApp, MdmCertificate, MdmCommand, MdmDevice, MdmDeviceApp, MdmDeviceProfile, MdmEnrollment,
                      MdmGroupMember, MdmOrg, MdmProfile)
from . import apns, apps, catalog, commands, ddm, inventory, pki, profiles, store
from . import org as orgs

logger = logging.getLogger("rimperio.mdm.apple")

MAX_ATTEMPTS = 6
SHARED_USER = "FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"
UNRECOGNIZED = {"code": "com.apple.unrecognized.device", "description": "released"}


class Refused(Exception):
    """Anfrage abweisen. ``body`` wird als Property-Liste mitgeschickt."""

    def __init__(self, status: int, text: str, body: Optional[dict] = None):
        super().__init__(text)
        self.status, self.text, self.body = status, text, body


@dataclass
class Caller:
    row: MdmCertificate
    org: MdmOrg
    cert: x509.Certificate


def read_plist(raw: bytes) -> Dict[str, Any]:
    try:
        data = plistlib.loads(raw)
    except Exception as exc:
        raise Refused(400, "Nachricht nicht lesbar") from exc
    if not isinstance(data, dict):
        raise Refused(400, "Nachricht nicht lesbar")
    return data


async def identify(db: AsyncSession, header: str, body: bytes) -> Caller:
    """Wer spricht? Danach gilt der Mandant dieses Geräts."""
    try:
        cert = pki.verify_header(header, body)
    except pki.PkiError as exc:
        raise Refused(400, str(exc)) from exc
    row = (await db.execute(select(MdmCertificate).where(MdmCertificate.fingerprint == pki.fingerprint(cert))
                            .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    if row is None or row.purpose != "identity":
        raise Refused(400, "Unbekanntes Gerätezertifikat")
    if row.released:
        raise Refused(403, "Gerät wurde aus der Verwaltung entlassen", UNRECOGNIZED)
    org = (await db.execute(select(MdmOrg).where(MdmOrg.id == row.org_id)
                            .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    if org is None:
        raise Refused(400, "Organisation unbekannt")
    if row.tenant_id is not None:
        tenancy.set_scope(int(row.tenant_id), force=True)
    return Caller(row, org, cert)


def _udid(message: Dict[str, Any]) -> str:
    return str(message.get("UDID") or message.get("EnrollmentID") or "")[:128]


async def _device(db: AsyncSession, caller: Caller, message: Dict[str, Any]) -> MdmDevice:
    device = None
    if caller.row.device_id is not None:
        device = (await db.execute(select(MdmDevice).where(MdmDevice.id == caller.row.device_id)
                                   .with_for_update())).scalar_one_or_none()
    if device is None:
        raise Refused(400, "Zu diesem Zertifikat gibt es kein Gerät")
    udid = _udid(message)
    if udid and device.udid and udid != device.udid:
        raise Refused(400, "Die Kennung passt nicht zum Zertifikat")
    return device


# =============================================================================
# Check-in
# =============================================================================
async def checkin(db: AsyncSession, caller: Caller, message: Dict[str, Any]) -> Optional[bytes]:
    """Antwort als Datei (oder None = nur 200)."""
    kind = message.get("MessageType")
    if kind == "Authenticate":
        await _authenticate(db, caller, message)
        return None
    if kind == "UserAuthenticate":
        # Einen eigenen Kanal je Benutzer gibt es nur auf dem Mac.
        raise Refused(410, "Benutzerkanal nicht vorgesehen")
    device = await _device(db, caller, message)
    if message.get("UserID") or message.get("UserShortName"):
        return await _user_channel(db, device, message)
    if kind == "TokenUpdate":
        await _token_update(db, caller, device, message)
        return None
    if kind == "CheckOut":
        await unenrolled(db, device, "Vom Gerät abgemeldet.")
        await db.commit()
        return None
    if kind == "DeclarativeManagement":
        return await _declarative(db, caller.org, device, message)
    if kind == "SetBootstrapToken":
        raw = message.get("BootstrapToken") or b""
        await store.update_json(db, f"device/{device.id}", device.tenant_id,
                                bootstrap_token=base64.b64encode(raw).decode() if raw else None)
        await db.commit()
        return None
    if kind == "GetBootstrapToken":
        raw = (await store.get_json(db, f"device/{device.id}")).get("bootstrap_token")
        return plistlib.dumps({"BootstrapToken": base64.b64decode(raw)} if raw else {})
    if kind == "ReturnToService":
        return plistlib.dumps(await return_to_service(db, caller.org, device))
    if kind == "GetToken":
        from . import ade
        token = await ade.account_token(db, device, str(message.get("TokenServiceType") or ""))
        if token is None:
            raise Refused(400, "Dieser Dienst wird nicht unterstützt")
        return plistlib.dumps({"TokenData": token})
    raise Refused(400, f"Nachricht {str(kind)[:40]} ist unbekannt")


async def _authenticate(db: AsyncSession, caller: Caller, message: Dict[str, Any]) -> None:
    """Ein Gerät tritt bei. Verwaltet ist es erst, wenn sein Push-Schlüssel kommt."""
    udid, serial = _udid(message), str(message.get("SerialNumber") or "")[:64]
    if not udid:
        raise Refused(400, "Kennung fehlt")
    detail, org = caller.row.detail or {}, caller.org
    channel = detail.get("channel") or "device"
    found = (await db.execute(select(MdmDevice).where(MdmDevice.udid == udid, _tenant(org))
                              .order_by(MdmDevice.id.desc()))).scalars().first()
    if found is None and serial and channel != "user":
        # Nach dem Zurücksetzen bleibt die Seriennummer; angelegte Geräte aus Apple
        # Business warten ebenfalls unter ihr.
        found = (await db.execute(select(MdmDevice).where(
            MdmDevice.serial == serial, _tenant(org), MdmDevice.platform.in_(("ios", "ipados")),
            MdmDevice.channel != "user").order_by(MdmDevice.id.desc()))).scalars().first()
    again = found is not None and found.enrolled_at is not None
    if found is None:
        await _count_use(db, caller.row.enrollment_id)
        found = MdmDevice(tenant_id=org.tenant_id, platform="ios", created_at=datetime.utcnow())
        db.add(found)
    device = found
    product = str(message.get("ProductName") or "")[:64]
    device.udid, device.product = udid, product or device.product
    device.platform = "ipados" if product.startswith("iPad") else "ios"
    device.manufacturer = "Apple"
    device.serial = serial or device.serial or ""
    device.imei = str(message.get("IMEI") or device.imei or "").replace(" ", "")[:32]
    device.os_version = str(message.get("OSVersion") or device.os_version or "")[:32]
    device.build = str(message.get("BuildVersion") or device.build or "")[:64]
    device.model = str(message.get("ModelName") or device.model or product)[:128]
    device.name = str(message.get("DeviceName") or device.name or device.model or product)[:255]
    device.channel, device.enrollment_id = channel, caller.row.enrollment_id
    device.ownership = detail.get("ownership") or ("personal" if channel == "user" else "company")
    device.supervised = channel == "ade" or (again and bool(device.supervised) and channel != "user")
    for field in ("user_name", "user_email"):
        if detail.get(field):
            setattr(device, field, str(detail[field])[:200])
    device.status, device.status_reason, device.push = "pending", "Registrierung läuft", {}
    device.lost_mode, device.unenrolled_at, device.last_seen_at = False, None, datetime.utcnow()
    device.state = {"mdm": detail.get("mdm") or {}, "groups": detail.get("groups") or [],
                    **({"rts": detail["rts"]} if detail.get("rts") else {})}
    device.ddm = {}
    await db.flush()
    await commands.cancel_open(db, device.id, "Das Gerät wurde neu registriert.")
    await db.execute(update(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id)
                     .values(have_hash="", status="pending", error=""))
    await db.execute(delete(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id,
                                                func.coalesce(MdmDeviceApp.license, "") == ""))
    await db.execute(update(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id)
                     .values(installed=False, status="pending", tries=0, revision=0))
    await store.update_json(db, f"device/{device.id}", device.tenant_id, bootstrap_token=None, unlock_token=None)
    # Alte Zertifikate dieses Geräts gelten nicht mehr.
    await db.execute(update(MdmCertificate).where(
        MdmCertificate.device_id == device.id, MdmCertificate.id != caller.row.id,
        MdmCertificate.purpose == "identity", MdmCertificate.revoked_at.is_(None)).values(revoked_at=datetime.utcnow()))
    caller.row.device_id = device.id
    commands.event(db, device, "enroll", "Neu registriert (Gerät war schon bekannt)." if again
                   else "Registrierung begonnen.")
    await db.commit()


def _tenant(org: MdmOrg):
    return MdmDevice.tenant_id.is_(None) if org.tenant_id is None else MdmDevice.tenant_id == org.tenant_id


async def _count_use(db: AsyncSession, enrollment_id: Optional[int]) -> None:
    """Eine Einladung gilt für so viele Geräte, wie sie soll - gezählt wird hier, nicht beim Öffnen des Links."""
    if enrollment_id is None:
        return
    row = (await db.execute(select(MdmEnrollment).where(MdmEnrollment.id == enrollment_id)
                            .with_for_update())).scalar_one_or_none()
    if row is None or row.revoked:
        raise Refused(400, "Die Einladung gilt nicht mehr")
    if row.max_uses and (row.uses or 0) >= row.max_uses:
        raise Refused(400, "Die Einladung ist schon aufgebraucht")
    row.uses, row.last_used_at = (row.uses or 0) + 1, datetime.utcnow()


async def _token_update(db: AsyncSession, caller: Caller, device: MdmDevice, message: Dict[str, Any]) -> None:
    from . import engine
    token, magic = message.get("Token"), message.get("PushMagic")
    if not isinstance(token, bytes) or not magic:
        raise Refused(400, "Push-Schlüssel fehlt")
    device.push = {"topic": str(message.get("Topic") or ""), "token": token.hex(), "magic": str(magic)}
    cert = await apns.for_device(db, device)
    device.push_cert_id, device.push_error = cert.id if cert else None, ""
    device.awaiting = bool(message.get("AwaitingConfiguration"))
    device.last_seen_at = datetime.utcnow()
    if message.get("UnlockToken"):
        await store.update_json(db, f"device/{device.id}", device.tenant_id,
                                unlock_token=base64.b64encode(message["UnlockToken"]).decode())
    if device.status != "enrolled":
        await _enrolled(db, device)
    await engine.reconcile(db, device, org=caller.org)
    if device.awaiting:
        await commands.enqueue(db, device, "configured")
    await db.commit()


async def _enrolled(db: AsyncSession, device: MdmDevice) -> None:
    now = datetime.utcnow()
    device.status, device.status_reason, device.enrolled_at = "enrolled", "", now
    device.compliance, device.compliance_detail, device.violation_since = "unknown", [], None
    for group_id in (device.state or {}).get("groups") or []:
        known = (await db.execute(select(MdmGroupMember.id).where(
            MdmGroupMember.group_id == group_id, MdmGroupMember.device_id == device.id))).first()
        if known is None:
            db.add(MdmGroupMember(group_id=int(group_id), device_id=device.id))
    if device.enrollment_id:
        from ..family import engine as family
        invite = (await db.execute(select(MdmEnrollment.options).where(MdmEnrollment.id == device.enrollment_id))).scalar_one_or_none()
        # Den Plan gibt der Takt der Familie an die übrigen Geräte weiter.
        await family.join(db, device, (invite or {}).get("child_id"))
    who = f" ({device.user_name})" if device.user_name else ""
    commands.event(db, device, "enroll", "Registrierung abgeschlossen.")
    journal.fire(category="mdm", event="device.enrolled", actor=device.user_name or "Gerät",
                 message=f"{device.name or device.model}{who} ist jetzt verwaltet.")
    for kind in ("info", "security", "org_info"):
        await commands.enqueue(db, device, kind)
    await request_lists(db, device)
    await db.flush()


async def request_lists(db: AsyncSession, device: MdmDevice) -> None:
    """Apps, Profile und Zertifikate lesen."""
    for kind in ("profiles", "apps", "managed_apps", "certs"):
        await commands.enqueue(db, device, kind)


async def unenrolled(db: AsyncSession, device: MdmDevice, reason: str, *, status: str = "unenrolled") -> None:
    """Gerät ist nicht mehr in der Verwaltung (ohne commit)."""
    from . import engine
    if device.status in ("unenrolled", "wiped"):
        return
    if device.status == "wiping":
        status, reason = "wiped", "Zurückgesetzt."
    device.status, device.status_reason, device.unenrolled_at = status, reason[:255], datetime.utcnow()
    device.push, device.lost_mode, device.awaiting = {}, False, False
    device.compliance, device.violation_since = "unknown", None
    await commands.cancel_open(db, device.id, "Das Gerät ist nicht mehr verwaltet.")
    commands.event(db, device, "unenroll", reason, level="warning")
    await engine.on_unenrolled(db, device, reason)


async def _user_channel(db: AsyncSession, device: MdmDevice, message: Dict[str, Any]) -> Optional[bytes]:
    """Geteiltes iPad: der angemeldete Benutzer spricht mit. Eigene Einstellungen je
    Benutzer gibt es (noch) nicht - er bekommt eine leere, gültige Antwort."""
    kind, name = message.get("MessageType"), str(message.get("UserShortName") or message.get("UserID") or "")[:200]
    if kind == "TokenUpdate":
        users = dict((device.state or {}).get("users") or {})
        users[name] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
        device.state = {**(device.state or {}), "users": dict(list(users.items())[-50:])}
        await db.commit()
        return None
    if kind == "DeclarativeManagement":
        answer = ddm.answer({}, str(message.get("Endpoint") or ""))
        if message.get("Endpoint") == "status":
            return None
        if answer is None:
            raise Refused(404, "Unbekannte Deklaration")
        return ddm.as_plist_data(answer)
    return None


async def _declarative(db: AsyncSession, org: MdmOrg, device: MdmDevice, message: Dict[str, Any]) -> Optional[bytes]:
    from . import engine
    endpoint = str(message.get("Endpoint") or "")
    device.last_seen_at = datetime.utcnow()
    if endpoint == "status":
        try:
            report = json.loads(message.get("Data") or b"{}")
        except ValueError as exc:
            raise Refused(400, "Statusbericht nicht lesbar") from exc
        if isinstance(report, dict):
            before = device.os_version
            await inventory.apply_status(db, device, report)
            if device.os_version != before:
                await engine.reconcile(db, device, org=org)
            await engine.evaluate(db, device, org=org)
        await db.commit()
        return None
    declarations = await engine.declarations(db, device, org)
    answer = ddm.answer(declarations, endpoint)
    await db.commit()
    if answer is None:
        raise Refused(404, "Unbekannte Deklaration")
    return ddm.as_plist_data(answer)


async def return_to_service(db: AsyncSession, org: MdmOrg, device: MdmDevice,
                            wifi_profile_id: Optional[int] = None) -> Dict[str, Any]:
    """Angaben, mit denen sich ein Gerät nach dem Löschen von selbst neu einrichtet."""
    from . import enroll
    wifi_profile_id = wifi_profile_id or ((device.state or {}).get("rts") or {}).get("wifi_profile_id")
    out: Dict[str, Any] = {"Enabled": True}
    if wifi_profile_id:
        profile = (await db.execute(select(MdmProfile).where(
            MdmProfile.id == int(wifi_profile_id), MdmProfile.platform == "apple"))).scalar_one_or_none()
        sections = [s for s in (profile.content if profile else []) or [] if s.get("type") == "com.apple.wifi.managed"]
        if not sections:
            raise commands.CommandError("In der gewählten Richtlinie steckt kein WLAN.")
        out["WiFiProfileData"] = await profiles.signed(db, org, await profiles.render(db, profile, sections, device, org))
    if device.channel != "ade":
        out["MDMProfileData"] = await enroll.profile_again(db, org, device)
    token = (await store.get_json(db, f"device/{device.id}")).get("bootstrap_token")
    if token and catalog.version_tuple(device.os_version) >= (26,):
        out["BootstrapToken"] = base64.b64decode(token)
    if catalog.version_tuple(device.os_version) >= (27,):
        out["ShouldRetryEnrollment"] = True
    return {"ReturnToService": out}


# =============================================================================
# Befehle abholen
# =============================================================================
async def connect(db: AsyncSession, caller: Caller, message: Dict[str, Any]) -> Optional[bytes]:
    """Antwort auf den letzten Befehl annehmen und den nächsten ausgeben (None = nichts zu tun)."""
    device = await _device(db, caller, message)
    status = str(message.get("Status") or "Idle")
    if message.get("UserID") or message.get("UserShortName"):
        return None
    device.last_seen_at = datetime.utcnow()
    if device.status in ("unenrolled", "wiped"):
        # Abmeldung kam vom Gerät zurück oder es wurde aus einer Sicherung geholt.
        device.status, device.status_reason, device.unenrolled_at = "enrolled", "", None
        commands.event(db, device, "enroll", "Das Gerät meldet sich wieder.")
    if message.get("CommandUUID"):
        await _answer(db, caller, device, status, message)
        await db.commit()
        device = await _device(db, caller, message)
    raw = await _next(db, caller, device, idle=status == "Idle")
    await db.commit()
    return raw


async def _next(db: AsyncSession, caller: Caller, device: MdmDevice, *, idle: bool) -> Optional[bytes]:
    now = datetime.utcnow()
    for command in await commands.open_commands(db, device.id):
        # „Jetzt nicht“ (Gerät gesperrt): erst beim nächsten Weckruf wieder versuchen.
        # Ein ausgegebener Befehl ohne Antwort ging unterwegs verloren.
        if not idle and command.status != "queued":
            continue
        if command.expires_at and command.expires_at < now:
            commands.finish(command, "canceled", error="Zu spät: Das Gerät war nicht rechtzeitig erreichbar.")
            continue
        if (command.attempts or 0) >= MAX_ATTEMPTS:
            commands.finish(command, "error", error="Das Gerät beantwortet diesen Befehl nicht.")
            await _failed(db, caller, device, command)
            continue
        try:
            body = await build(db, caller.org, device, command)
        except (commands.CommandError, profiles.ProfileError, apps.AppError, pki.PkiError, store.StoreError) as exc:
            commands.finish(command, "error", error=str(exc))
            await _failed(db, caller, device, command)
            continue
        if body is None:
            commands.finish(command, "done")
            continue
        command.status, command.sent_at, command.attempts = "sent", now, (command.attempts or 0) + 1
        if command.kind == "wipe":
            device.status, device.status_reason = "wiping", "Wird zurückgesetzt."
        return plistlib.dumps({"CommandUUID": command.uuid, "Command": body})
    return None


async def _own(db: AsyncSession, model, object_id: Any):
    return (await db.execute(select(model).where(model.id == int(object_id or 0)))).scalar_one_or_none()


async def build(db: AsyncSession, org: MdmOrg, device: MdmDevice, command: MdmCommand) -> Optional[Dict[str, Any]]:
    """Befehl in Apples Schreibweise. None = hat sich erledigt."""
    kind, values = command.kind, commands.plain(command.payload or {})
    request: Dict[str, Any] = {"RequestType": commands.KINDS[kind].apple}
    text = {k: v for k, v in (("Message", values.get("message")), ("PhoneNumber", values.get("phone")),
                              ("Footnote", values.get("footnote"))) if v}
    if kind == "lock":
        return {**request, **text}
    if kind == "clear_passcode":
        token = (await store.get_json(db, f"device/{device.id}")).get("unlock_token")
        if not token:
            raise commands.CommandError("Das Gerät hat keinen Schlüssel zum Zurücksetzen des Codes geliefert.")
        return {**request, "UnlockToken": base64.b64decode(token)}
    if kind == "lost_on":
        return {**request, **text}
    if kind == "wipe":
        out = {**request, "PreserveDataPlan": bool(values.get("preserve_data_plan", True)),
               "DisallowProximitySetup": bool(values.get("disallow_proximity"))}
        if values.get("return_to_service"):
            if catalog.version_tuple(device.os_version) < (17,):
                raise commands.CommandError("Von selbst wieder einrichten geht erst ab iOS 17.")
            out.update(await return_to_service(db, org, device, values.get("wifi_profile_id")))
        return out
    if kind == "unenroll":
        return {**request, "Identifier": profiles.ENROLL_ID}
    if kind == "rename":
        return {**request, "Settings": [{"Item": "DeviceName", "DeviceName": values["name"]}]}
    if kind == "mirror_on":
        names = (("DestinationName", "name"), ("DestinationDeviceID", "device_id"), ("Password", "password"))
        return {**request, "ScanTime": 30, **{a: values[b] for a, b in names if values.get(b)}}
    if kind == "esim_refresh":
        return {**request, "eSIMServerURL": values["url"]}
    if kind == "validate_apps":
        ids = (await db.execute(select(MdmApp.identifier).join(MdmDeviceApp, MdmDeviceApp.app_id == MdmApp.id).where(
            MdmDeviceApp.device_id == device.id, MdmApp.kind == "enterprise"))).scalars().all()
        return {**request, **({"Identifiers": sorted(set(ids))} if ids else {})}
    if kind == "delete_user":
        return {**request, "UserName": values["name"], "ForceDeletion": bool(values.get("force"))}
    if kind == "info":
        return {**request, "Queries": inventory.queries(device)}
    if kind == "apps":
        return {**request, "ManagedAppsOnly": not inventory.personal_apps_allowed(device, org) or profiles.is_byod(device)}
    if kind in ("profiles", "certs"):
        return {**request, "ManagedOnly": device.ownership == "personal"}
    if kind == "feedback":
        return {**request, "Identifiers": values.get("identifiers") or [], "DeleteFeedback": False}
    if kind == "org_info":
        info = {k: v for k, v in (("OrganizationName", orgs.display_name(org)), ("OrganizationPhone", org.phone),
                                  ("OrganizationEmail", org.email)) if v}
        return {**request, "Settings": [{"Item": "OrganizationInfo", "OrganizationInfo": info}]}
    if kind == "ddm":
        from . import engine
        return {**request, "Data": ddm.as_plist_data(ddm.tokens(await engine.declarations(db, device, org)))}
    if kind == "renew":
        from . import enroll
        return {**request, "Payload": await enroll.profile_again(db, org, device)}
    if kind == "install_profile":
        from . import engine
        raw = await engine.render(db, org, device, int(values["profile_id"]))
        return None if raw is None else {**request, "Payload": raw}
    if kind == "remove_profile":
        return {**request, "Identifier": values["identifier"]}
    if kind == "settings":
        from . import engine
        items = await engine.setting_items(db, org, device, int(values["profile_id"]))
        return {**request, "Settings": items} if items else None
    if kind in ("install_app", "app_config"):
        app = await _own(db, MdmApp, values.get("app_id"))
        if app is None:
            return None
        if kind == "install_app":
            return await apps.install_request(db, app, device, org)
        return {**request, "Settings": await apps.config_settings(db, app, device, org)}
    if kind == "remove_app":
        return {**request, "Identifier": values["identifier"]}
    return request


# =============================================================================
# Antworten auswerten
# =============================================================================
def reasons(message: Dict[str, Any]) -> str:
    out = []
    for entry in message.get("ErrorChain") or []:
        if isinstance(entry, dict):
            text = str(entry.get("LocalizedDescription") or entry.get("USEnglishDescription") or "").strip()
            code = f"{entry.get('ErrorDomain') or ''} {entry.get('ErrorCode') or ''}".strip()
            line = f"{text} ({code})" if text and code else text or code
            if line and line not in out:
                out.append(line)
    if message.get("RejectionReason"):
        out.insert(0, REJECTIONS.get(str(message["RejectionReason"]), str(message["RejectionReason"])))
    return "; ".join(out)[:1500]


REJECTIONS = {
    "AppAlreadyInstalled": "Die App ist schon installiert, aber nicht verwaltet.",
    "AppAlreadyQueued": "Die App ist schon in der Warteschlange.",
    "NotSupported": "Das Gerät unterstützt diese App nicht.",
    "CouldNotVerifyAppID": "Der App Store kennt die App nicht (oder nicht in diesem Land).",
    "AppStoreDisabled": "Der App Store ist auf dem Gerät gesperrt.",
    "NotAnApp": "Das ist keine App.",
    "PurchaseMethodNotSupported": "Diese Art der Lizenz geht hier nicht.",
}


async def _answer(db: AsyncSession, caller: Caller, device: MdmDevice, status: str, message: Dict[str, Any]) -> None:
    command = (await db.execute(select(MdmCommand).where(
        MdmCommand.uuid == str(message["CommandUUID"]), MdmCommand.device_id == device.id))).scalar_one_or_none()
    if command is None or command.status not in commands.OPEN:
        return
    if status == "NotNow":
        command.status, command.attempts = "notnow", max(0, (command.attempts or 1) - 1)
        return
    if status in ("Error", "CommandFormatError"):
        text = reasons(message) or ("Das Gerät versteht den Befehl nicht." if status == "CommandFormatError"
                                    else "Das Gerät lehnt ab.")
        commands.finish(command, "error", error=text)
        await _failed(db, caller, device, command)
        return
    commands.finish(command, "done")
    await _succeeded(db, caller, device, command, message)


async def _failed(db: AsyncSession, caller: Caller, device: MdmDevice, command: MdmCommand) -> None:
    kind, values = command.kind, command.payload or {}
    if kind == "wipe" and device.status == "wiping":
        device.status, device.status_reason = "enrolled", ""
    if kind in ("install_profile", "settings"):
        prefix = profiles.identifier(int(values.get("profile_id") or 0)) if kind == "install_profile" \
            else f"set:{values.get('profile_id')}"
        row = await _state_row(db, device, prefix)
        if row is not None:
            # Nicht endlos wiederholen: derselbe Stand gilt als versucht.
            row.status, row.error, row.have_hash = "failed", command.error[:1000], row.want_hash
    elif kind == "remove_profile":
        row = await _state_row(db, device, str(values.get("identifier") or ""))
        if row is not None and row.status == "removing":
            await db.delete(row)
    elif kind in ("install_app", "app_config", "remove_app"):
        row = await _app_row(db, device, command)
        if row is not None:
            if command.error.startswith(REJECTIONS["AppAlreadyInstalled"]):
                row.status, row.installed, row.error = "installed", True, ""
            else:
                row.status, row.error = "failed", command.error[:500]
    if command.origin == "user":
        commands.event(db, device, kind, f"{commands.label(kind)}: {command.error}", level="error",
                       actor=command.created_by or "system")
    elif kind in ("install_profile", "install_app", "renew"):
        commands.event(db, device, kind, f"{commands.label(kind)} fehlgeschlagen: {command.error}", level="warning")


async def _state_row(db: AsyncSession, device: MdmDevice, identifier: str) -> Optional[MdmDeviceProfile]:
    return (await db.execute(select(MdmDeviceProfile).where(
        MdmDeviceProfile.device_id == device.id, MdmDeviceProfile.identifier == identifier))).scalar_one_or_none()


async def _app_row(db: AsyncSession, device: MdmDevice, command: MdmCommand) -> Optional[MdmDeviceApp]:
    values = command.payload or {}
    query = select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id)
    if values.get("app_id"):
        query = query.where(MdmDeviceApp.app_id == int(values["app_id"]))
    else:
        query = query.where(MdmDeviceApp.identifier == str(values.get("identifier") or ""))
    return (await db.execute(query)).scalars().first()


async def _succeeded(db: AsyncSession, caller: Caller, device: MdmDevice, command: MdmCommand,
                     message: Dict[str, Any]) -> None:
    from . import engine
    kind, values, org = command.kind, command.payload or {}, caller.org
    check = False
    if kind == "info":
        before = (device.os_version, device.supervised, device.name)
        inventory.apply_info(device, message.get("QueryResponses") or {})
        check = before != (device.os_version, device.supervised, device.name)
    elif kind == "security":
        inventory.apply_security(device, message.get("SecurityInfo") or {})
        await engine.evaluate(db, device, org=org)
    elif kind == "apps":
        only = not inventory.personal_apps_allowed(device, org) or profiles.is_byod(device)
        await inventory.apply_apps(db, device, message.get("InstalledApplicationList") or [], managed_only=only)
        check = True
    elif kind == "managed_apps":
        if await inventory.apply_managed(db, device, message.get("ManagedApplicationList") or {}):
            await commands.enqueue(db, device, "apps")              # erst dort steht die Version
    elif kind == "profiles":
        check = bool(await inventory.apply_profiles(db, device, message.get("ProfileList") or []))
    elif kind == "certs":
        inventory.apply_certs(device, message.get("CertificateList") or [])
    elif kind == "feedback":
        command.result = {"feedback": inventory.jsonable(message.get("ManagedApplicationFeedback") or [])}
    elif kind == "users":
        users = [inventory.jsonable(u) for u in message.get("Users") or []]
        device.info = {**(device.info or {}), "Users": users[:200]}
        command.result = {"users": len(users)}
    elif kind == "locate":
        _location(db, device, command, message)
    elif kind == "lost_on":
        device.lost_mode = True
        await commands.enqueue(db, device, "locate", origin="system")
    elif kind == "lost_off":
        device.lost_mode, device.location = False, None
    elif kind == "bypass_code":
        code = str(message.get("ActivationLockBypassCode") or "")
        if code:
            await store.update_json(db, f"device/{device.id}", device.tenant_id, bypass_code=code)
        device.state = {**(device.state or {}), "bypass": bool(code)}
        command.result = {"stored": bool(code)}
    elif kind == "mirror_on":
        command.result = {"result": str(message.get("MirroringResult") or "")}
    elif kind == "lock" and message.get("MessageResult"):
        command.result = {"result": str(message["MessageResult"])}
    elif kind == "org_info":
        device.state = {**(device.state or {}), "org": engine.org_stamp(org)}
    elif kind == "ddm":
        device.state = {**(device.state or {}), "ddm_token": (command.payload or {}).get("token", "")}
    elif kind == "configured":
        device.awaiting = False
    elif kind == "renew":
        device.state = {**(device.state or {}), "renewed": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
    elif kind == "unenroll":
        await unenrolled(db, device, "Verwaltung von RIMPERIO aus beendet.")
    elif kind == "wipe":
        await unenrolled(db, device, "Zurückgesetzt.", status="wiped")
    elif kind == "install_profile":
        row = await _state_row(db, device, profiles.identifier(int(values.get("profile_id") or 0)))
        if row is not None:
            row.have_hash, row.error = values.get("hash") or row.want_hash, ""
            row.status = "installed" if row.have_hash == row.want_hash else "pending"
            check = row.status == "pending"                         # Soll hat sich unterwegs geändert
    elif kind == "settings":
        row = await _state_row(db, device, f"set:{values.get('profile_id')}")
        if row is not None:
            bad = [f"{s.get('Item')}: {reasons(s) or s.get('Status')}" for s in message.get("Settings") or []
                   if isinstance(s, dict) and s.get("Status") not in (None, "Acknowledged")]
            row.have_hash, row.status = values.get("hash") or row.want_hash, "partial" if bad else "installed"
            row.error = "; ".join(bad)[:1000]
            check = row.have_hash != row.want_hash
    elif kind == "remove_profile":
        row = await _state_row(db, device, str(values.get("identifier") or ""))
        if row is not None:
            if row.status == "removing":
                await db.delete(row)
            else:
                row.have_hash = ""
                check = True
    elif kind == "install_app":
        await _app_answer(db, device, command, message)
    elif kind == "app_config":
        row = await _app_row(db, device, command)
        if row is not None:
            row.revision = int(values.get("revision") or row.revision or 0)
    elif kind == "remove_app":
        row = await _app_row(db, device, command)
        if row is not None:
            row.installed, row.status = False, "missing"
        await commands.enqueue(db, device, "managed_apps")
    if command.origin == "user":
        commands.event(db, device, kind, f"{commands.label(kind)}: erledigt.", actor=command.created_by or "system")
    await db.flush()
    if check and device.status == "enrolled":
        await engine.reconcile(db, device, org=org)


async def _app_answer(db: AsyncSession, device: MdmDevice, command: MdmCommand, message: Dict[str, Any]) -> None:
    row = await _app_row(db, device, command)
    if row is None:
        return
    status, text = inventory.STATES.get(str(message.get("State")), ("installing", ""))
    row.managed, row.error = True, reasons(message) or text
    row.status = "installing" if status in ("pending", "installed", "missing") else status
    row.revision = int((command.payload or {}).get("revision") or row.revision or 0)
    # Ob die App wirklich da ist, sagt erst die Liste der verwalteten Apps.
    device.state = {**(device.state or {}), "watch_apps": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}


def _location(db: AsyncSession, device: MdmDevice, command: MdmCommand, message: Dict[str, Any]) -> None:
    if message.get("Latitude") is None or message.get("Longitude") is None:
        command.status, command.error = "error", "Das Gerät kennt seinen Standort gerade nicht."
        return
    stamp = message.get("Timestamp")
    device.location = {
        "lat": round(float(message["Latitude"]), 6), "lon": round(float(message["Longitude"]), 6),
        "accuracy": message.get("HorizontalAccuracy"), "altitude": message.get("Altitude"),
        "speed": message.get("Speed"), "course": message.get("Course"),
        "at": str(stamp or datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"))[:32], "source": "lost"}
    command.result = {"found": True}


def certificate_state(device: MdmDevice, cert: MdmCertificate) -> Tuple[Optional[datetime], bool]:
    """(läuft ab, bald erneuern?)"""
    if cert.not_after is None:
        return None, False
    return cert.not_after, (cert.not_after - datetime.utcnow()).days < pki.RENEW_BEFORE_DAYS
