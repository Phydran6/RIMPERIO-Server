# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.15.00.00
# Beschreibung: RIMPERIO - Bestand von iPhone und iPad: was wird gefragt, was bedeutet die Antwort
# ==============================================================================
"""
Antworten der Geräte in die Tabellen übernehmen.

Datenschutz steht hier im Code, nicht nur in der Oberfläche: Bei privaten
Geräten werden Telefonnummer, private Apps und private Profile gar nicht erst
abgefragt. Was nicht ankommt, kann niemand versehentlich sehen.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from cryptography import x509
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmApp, MdmDevice, MdmDeviceApp, MdmDeviceProfile, MdmOrg
from . import catalog, commands, ddm, pki, profiles
from . import org as orgs

# Frage, nur betreut, auch privat, ab iOS, entfallen ab iOS
QUERIES: List[Tuple[str, bool, bool, str, str]] = [
    ("DeviceName", False, True, "4", ""), ("OSVersion", False, True, "4", ""), ("BuildVersion", False, True, "4", ""),
    ("SupplementalOSVersionExtra", False, True, "16.1", ""), ("SupplementalBuildVersion", False, True, "16.1", ""),
    ("ModelName", False, True, "4", ""), ("Model", False, True, "4", ""), ("ModelNumber", False, True, "16.4", ""),
    ("ProductName", False, True, "4", ""), ("SerialNumber", False, False, "4", ""), ("UDID", False, False, "4", ""),
    ("DeviceCapacity", False, True, "4", ""), ("AvailableDeviceCapacity", False, True, "4", ""),
    ("IMEI", False, False, "4", "26"), ("MEID", False, False, "4", "26"), ("ICCID", False, False, "4", "26"),
    ("PhoneNumber", False, False, "4", "26"), ("CurrentCarrierNetwork", False, False, "4", "26"),
    ("SubscriberCarrierNetwork", False, False, "5", "26"), ("IsRoaming", False, False, "4.2", "26"),
    ("ServiceSubscriptions", False, False, "12", ""), ("ModemFirmwareVersion", False, False, "4", ""),
    ("CellularTechnology", False, True, "4.2.6", ""), ("BatteryLevel", False, True, "5", ""),
    ("IsSupervised", False, True, "6", ""), ("IsMultiUser", False, True, "9.3", ""),
    ("IsDeviceLocatorServiceEnabled", False, True, "7", ""), ("IsActivationLockEnabled", False, False, "7", ""),
    ("IsCloudBackupEnabled", False, False, "7.1", ""), ("LastCloudBackupDate", False, False, "8", ""),
    ("IsMDMLostModeEnabled", False, False, "9.3", ""), ("AwaitingConfiguration", False, False, "9", ""),
    ("iTunesStoreAccountIsActive", False, False, "7", ""), ("EASDeviceIdentifier", False, True, "7", ""),
    ("DataRoamingEnabled", False, False, "5", ""), ("PersonalHotspotEnabled", False, False, "7", ""),
    ("IsNetworkTethered", False, True, "10.3", ""), ("BluetoothMAC", False, False, "4", ""),
    ("WiFiMAC", False, False, "4", ""), ("TimeZone", False, True, "14", ""),
    ("AccessibilitySettings", True, False, "16", ""), ("EstimatedResidentUsers", True, False, "14", ""),
    ("ResidentUsers", True, False, "13.4", ""), ("QuotaSize", True, False, "13.4", ""),
]
# Was auf einem privat genutzten Gerät niemanden etwas angeht
PRIVATE = {"PhoneNumber", "ServiceSubscriptions", "IMEI", "MEID", "ICCID", "CurrentCarrierNetwork",
           "SubscriberCarrierNetwork", "LastCloudBackupDate", "iTunesStoreAccountIsActive", "WiFiMAC",
           "BluetoothMAC", "IsRoaming"}
KEEP = {name for name, *_ in QUERIES}


def queries(device: MdmDevice) -> List[str]:
    have, byod = catalog.version_tuple(device.os_version), profiles.is_byod(device)
    out = []
    for name, supervised, private, low, high in QUERIES:
        if (supervised and not device.supervised) or (byod and not private):
            continue
        if have != (0,) and (have < catalog.version_tuple(low) or (high and have >= catalog.version_tuple(high))):
            continue
        if device.ownership == "personal" and name in PRIVATE:
            continue
        out.append(name)
    return out


def jsonable(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex() if len(value) <= 64 else f"({len(value)} Bytes)"
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


def _text(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


# -----------------------------------------------------------------------------
# DeviceInformation / SecurityInfo
# -----------------------------------------------------------------------------
def apply_info(device: MdmDevice, answers: Dict[str, Any]) -> None:
    data = {k: jsonable(v) for k, v in (answers or {}).items() if k in KEEP and v is not None}
    info = {k: v for k, v in (device.info or {}).items() if k not in KEEP}
    info.update(data)
    device.info = info
    device.name = _text(data.get("DeviceName"), 255) or device.name
    device.os_version = _text(data.get("OSVersion"), 32) or device.os_version
    device.build = _text(data.get("SupplementalBuildVersion") or data.get("BuildVersion"), 64) or device.build
    device.product = _text(data.get("ProductName"), 64) or device.product
    if not device.model or device.model == device.product:
        device.model = _text(data.get("ModelName"), 128) or device.model
    if device.product:
        device.platform = "ipados" if device.product.startswith("iPad") else "ios"
    if data.get("SerialNumber"):
        device.serial = _text(data["SerialNumber"], 64)
    if "IsSupervised" in data:
        device.supervised = bool(data["IsSupervised"])
    if "IsMDMLostModeEnabled" in data:
        device.lost_mode = bool(data["IsMDMLostModeEnabled"])
    level = data.get("BatteryLevel")
    device.battery = round(level * 100) if isinstance(level, (int, float)) and 0 <= level <= 1 else device.battery
    if isinstance(data.get("DeviceCapacity"), (int, float)):
        device.storage_total = round(float(data["DeviceCapacity"]), 1)
    if isinstance(data.get("AvailableDeviceCapacity"), (int, float)):
        device.storage_free = round(float(data["AvailableDeviceCapacity"]), 1)
    subscriptions = [s for s in data.get("ServiceSubscriptions") or [] if isinstance(s, dict)]
    first = next((s for s in subscriptions if s.get("IsVoicePreferred")), subscriptions[0] if subscriptions else {})
    device.imei = _text((data.get("IMEI") or first.get("IMEI") or next(
        (s["IMEI"] for s in subscriptions if s.get("IMEI")), "")), 64).replace(" ", "")[:32] or device.imei
    device.phone = _text(data.get("PhoneNumber") or first.get("PhoneNumber"), 64) or device.phone
    device.inventory_at = datetime.utcnow()


def apply_security(device: MdmDevice, answers: Dict[str, Any]) -> None:
    data = {k: jsonable(v) for k, v in (answers or {}).items()}
    caps = data.get("HardwareEncryptionCaps")
    data["encrypted"] = bool(caps) and (data.get("PasscodePresent") is not False)
    # iPhones verschlüsseln immer; wirksam ist es erst mit gesetztem Code.
    old = device.security or {}
    device.security = {**{k: v for k, v in old.items() if k in ("jailbreak",)}, **data}
    # Der Statusbericht kennt den Code auch. Es gilt, was zuletzt gemeldet wurde.
    status = (device.ddm or {}).get("status") or {}
    if isinstance(status.get("passcode"), dict) and data.get("PasscodePresent") is not None:
        code = {**status["passcode"], "is-present": data["PasscodePresent"]}
        if data.get("PasscodeCompliant") is not None:
            code["is-compliant"] = data["PasscodeCompliant"]
        device.ddm = {**device.ddm, "status": {**status, "passcode": code}}


def passcode_state(device: MdmDevice) -> Tuple[Optional[bool], Optional[bool]]:
    """(gesetzt?, entspricht den Vorgaben?) - aus Statusbericht oder Abfrage, je nachdem was da ist."""
    status, security = (device.ddm or {}).get("status") or {}, device.security or {}
    present = ddm.pick(status, "passcode.is-present")
    compliant = ddm.pick(status, "passcode.is-compliant")
    if present is None:
        present = security.get("PasscodePresent")
    if compliant is None:
        compliant = security.get("PasscodeCompliant")
    return present, compliant


# -----------------------------------------------------------------------------
# Apps
# -----------------------------------------------------------------------------
STATES = {
    "Queued": ("pending", ""), "Installing": ("installing", ""), "Updating": ("installing", ""),
    "ValidatingPurchase": ("installing", ""), "ValidatingUpdate": ("installing", ""), "Redeeming": ("installing", ""),
    "Prompting": ("prompting", "Der Benutzer wird gefragt."),
    "PromptingForLogin": ("prompting", "Der Benutzer muss sich beim App Store anmelden."),
    "PromptingForUpdate": ("prompting", "Der Benutzer wird nach dem Update gefragt."),
    "PromptingForUpdateLogin": ("prompting", "Der Benutzer muss sich für das Update beim App Store anmelden."),
    "PromptingForManagement": ("prompting", "Der Benutzer soll die App der Verwaltung überlassen."),
    "Managed": ("installed", ""), "ManagedButUninstalled": ("missing", "Vom Benutzer gelöscht."),
    "UserInstalledApp": ("unmanaged", "Privat installiert - lässt sich nicht verwalten."),
    "UserRejected": ("failed", "Der Benutzer hat abgelehnt."),
    "UpdateRejected": ("installed", "Der Benutzer hat das Update abgelehnt."),
    "ManagementRejected": ("failed", "Der Benutzer will die App nicht verwalten lassen."),
    "NeedsRedemption": ("failed", "Die App braucht einen Einlösecode."),
    "Failed": ("failed", "Die Installation ist fehlgeschlagen."), "Unknown": ("failed", "Unbekannter Zustand."),
}


async def _apps_by_id(db: AsyncSession, device: MdmDevice) -> Dict[str, MdmDeviceApp]:
    rows = (await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id))).scalars().all()
    return {r.identifier: r for r in rows}


async def catalog_ids(db: AsyncSession, device: MdmDevice) -> Dict[str, int]:
    from .. import tenancy
    crit = MdmApp.tenant_id.is_(None) if device.tenant_id is None else MdmApp.tenant_id == device.tenant_id
    rows = (await db.execute(select(MdmApp.identifier, MdmApp.id).where(
        crit, MdmApp.platform == ("apple" if commands.is_apple(device) else "android"), MdmApp.identifier != "")
        .execution_options(**tenancy.ALL_TENANTS))).all()
    return {identifier: app_id for identifier, app_id in rows}


async def apply_apps(db: AsyncSession, device: MdmDevice, items: List[Dict[str, Any]], *, managed_only: bool) -> None:
    """Liste der installierten Apps. ``managed_only``: Antwort enthält nur verwaltete."""
    known, ids = await _apps_by_id(db, device), await catalog_ids(db, device)
    seen = set()
    for item in items or []:
        identifier = _text(item.get("Identifier"), 255)
        if not identifier or identifier in seen or item.get("IsAppClip"):
            continue
        seen.add(identifier)
        row = known.get(identifier)
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=identifier, status="installed", managed=managed_only)
            db.add(row)
        row.name = _text(item.get("Name"), 255) or row.name or identifier
        row.version = _text(item.get("ShortVersion") or item.get("Version"), 64)
        row.version_code = _text(item.get("ExternalVersionIdentifier") or item.get("Version"), 32)
        row.app_id = row.app_id or ids.get(identifier)
        row.update_available = bool(item.get("HasUpdateAvailable"))
        size = (item.get("BundleSize") or 0) + (item.get("DynamicSize") or 0)
        row.size_mb = round(size / 1e6, 1) if size else row.size_mb
        if item.get("DownloadFailed") or item.get("DownloadCancelled"):
            row.installed, row.status, row.error = False, "failed", "Der Download ist fehlgeschlagen."
        elif item.get("Installing") or item.get("DownloadWaiting") or item.get("DownloadPaused"):
            row.installed, row.status = False, "installing"
        else:
            row.installed = True
            if row.status in ("pending", "installing", "missing", "failed"):
                row.status, row.error, row.tries = "installed", "", 0
    for identifier, row in known.items():
        if identifier in seen:
            continue
        if row.managed or row.status in ("pending", "installing", "prompting", "failed"):
            row.installed = False
            if row.status == "installed":
                row.status = "missing"
        elif not managed_only:
            await db.delete(row)
    if managed_only:
        # Umgestellt auf „nur verwaltete“: früher Gelesenes wieder vergessen.
        await db.execute(delete(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id,
                                                    MdmDeviceApp.managed.is_(False), MdmDeviceApp.app_id.is_(None)))


async def apply_managed(db: AsyncSession, device: MdmDevice, items: Dict[str, Dict[str, Any]]) -> bool:
    """Zustand der verwalteten Apps. True = eine ist gerade fertig geworden (ihre Version fehlt noch)."""
    known, ids, fresh = await _apps_by_id(db, device), await catalog_ids(db, device), False
    for identifier, item in (items or {}).items():
        row = known.get(identifier)
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=identifier[:255], name=identifier[:255])
            db.add(row)
        status, text = STATES.get(str(item.get("Status")), ("pending", ""))
        fresh = fresh or (status == "installed" and row.status != "installed")
        row.app_id = row.app_id or ids.get(identifier)
        row.managed, row.status, row.error = status != "unmanaged", status, text
        if status == "installed":
            row.installed = True
        elif status in ("missing", "failed"):
            row.installed = False
    return fresh


# -----------------------------------------------------------------------------
# Profile und Zertifikate
# -----------------------------------------------------------------------------
async def apply_profiles(db: AsyncSession, device: MdmDevice, items: List[Dict[str, Any]]) -> List[str]:
    """Liste der Profile. Fehlt eins, das RIMPERIO für installiert hielt, kommt es neu dran."""
    listed = []
    for item in items or []:
        listed.append({"identifier": item.get("PayloadIdentifier"), "name": item.get("PayloadDisplayName") or "",
                       "organization": item.get("PayloadOrganization") or "", "managed": bool(item.get("IsManaged")),
                       "removable": not item.get("PayloadRemovalDisallowed"),
                       "types": sorted({c.get("PayloadType") for c in item.get("PayloadContent") or []
                                        if isinstance(c, dict) and c.get("PayloadType")})})
    device.info = {**(device.info or {}), "profiles": listed[:200]}
    there = {p["identifier"] for p in listed}
    missing = []
    rows = (await db.execute(select(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id))).scalars().all()
    for row in rows:
        if row.identifier.startswith(profiles.PREFIX) and row.status == "installed" and row.identifier not in there:
            row.have_hash, row.status = "", "pending"
            missing.append(row.identifier)
        elif row.status == "removing" and row.identifier not in there:
            await db.delete(row)
    return missing


def apply_certs(device: MdmDevice, items: List[Dict[str, Any]]) -> None:
    out = []
    for item in items or []:
        entry = {"name": _text(item.get("CommonName"), 200), "identity": bool(item.get("IsIdentity"))}
        try:
            cert = x509.load_der_x509_certificate(item.get("Data") or b"")
            entry.update(issuer=cert.issuer.rfc4514_string()[:200], serial=f"{cert.serial_number:x}",
                         not_after=pki.not_after(cert).strftime("%Y-%m-%dT%H:%M:%SZ"))
        except ValueError:
            pass
        out.append(entry)
    device.info = {**(device.info or {}), "certificates": out[:200]}


# -----------------------------------------------------------------------------
# Statusbericht der deklarativen Verwaltung
# -----------------------------------------------------------------------------
async def apply_status(db: AsyncSession, device: MdmDevice, report: Dict[str, Any]) -> None:
    status = ddm.merge((device.ddm or {}).get("status") or {}, report)
    device.ddm = {**(device.ddm or {}), "status": status, "at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
    model = ddm.pick(status, "device.model.marketing-name")
    if model:
        device.model = _text(model, 128)
    version = ddm.pick(status, "device.operating-system.version")
    if version:
        if device.os_version and version != device.os_version:
            commands.event(db, device, "os", f"Betriebssystem aktualisiert: {device.os_version} → {version}")
        device.os_version = _text(version, 32)
    build = ddm.pick(status, "device.operating-system.supplemental.build-version") or ddm.pick(
        status, "device.operating-system.build-version")
    if build:
        device.build = _text(build, 64)
    serial = ddm.pick(status, "device.identifier.serial-number")
    if serial and not profiles.is_byod(device):
        device.serial = _text(serial, 64)
    known, ids = await _apps_by_id(db, device), None
    for item in ddm.pick(status, "app.managed.list") or []:
        row = known.get(item.get("identifier") or "")
        if row is None and item.get("identifier"):
            ids = ids if ids is not None else await catalog_ids(db, device)
            if item["identifier"] not in ids:
                continue
            row = MdmDeviceApp(device_id=device.id, identifier=item["identifier"][:255], app_id=ids[item["identifier"]],
                               name=_text(item.get("name"), 255) or item["identifier"][:255], managed=True)
            db.add(row)
        if row is not None and item.get("state") == "managed":
            row.installed, row.managed, row.status, row.error = True, True, "installed", ""
            row.version = _text(item.get("short-version") or item.get("version"), 64) or row.version
            row.version_code = _text(item.get("external-version-id") or item.get("version"), 32) or row.version_code
    await _declaration_results(db, device, status)


async def _declaration_results(db: AsyncSession, device: MdmDevice, status: Dict[str, Any]) -> None:
    states = ddm.states(status)
    if not states:
        return
    rows = (await db.execute(select(MdmDeviceProfile).where(
        MdmDeviceProfile.device_id == device.id, MdmDeviceProfile.identifier.like("ddm:%")))).scalars().all()
    for row in rows:
        prefix = f"{ddm.PREFIX}.p{row.identifier.partition(':')[2]}."
        mine = {k[len(prefix):]: v for k, v in states.items() if k.startswith(prefix)}
        if row.status == "removing":
            if not mine:
                await db.delete(row)
            continue
        if not mine:
            continue
        bad = {k: v for k, v in mine.items() if v["valid"] == "invalid"}
        expected = set((row.detail or {}).get("tokens") or {})
        fresh = all(mine.get(k, {}).get("token") == t for k, t in ((row.detail or {}).get("tokens") or {}).items())
        detail = dict(row.detail or {})
        detail["sections"] = {k: v["reason"] or ("ok" if v["valid"] == "valid" else v["valid"]) for k, v in mine.items()}
        row.detail = detail
        if bad:
            row.status = "partial" if len(bad) < len(expected or mine) else "failed"
            row.error = "; ".join(v["reason"] or "vom Gerät abgelehnt" for v in bad.values())[:1000]
            row.have_hash = row.want_hash if fresh else row.have_hash
        elif fresh and expected:
            row.status, row.error, row.have_hash = "installed", "", row.want_hash


def personal_apps_allowed(device: MdmDevice, org: Optional[MdmOrg]) -> bool:
    options = orgs.settings(org)
    return bool(options["personal_apps"]) if device.ownership == "personal" else bool(options["company_apps"])
