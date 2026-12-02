# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     0.8.0
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Netzwerksuche API ("Systeme im Netz")
# ==============================================================================
"""
Endpunkte der Netzwerksuche. Alles nur fuer Administratoren: eine Suche
klopft an jede Adresse im Netz, und die Ergebnisliste ist eine Landkarte
des Netzes - beides gehoert nicht in die Hand eines Lesekontos.
"""

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from .. import discovery, journal, onboard, onboard_win, public_url
from ..auth import get_current_admin
from ..config import settings
from ..database import get_db
from ..limiter import client_ip as real_client_ip
from ..models import DiscoveredDevice

router = APIRouter(prefix="/api/discovery", tags=["Discovery"])


class RouterEntry(BaseModel):
    host: str = Field(..., min_length=1, max_length=255)
    community: str = Field("", max_length=100)


class NetworkEntry(BaseModel):
    """Ein weiteres Netz (VLAN, VM-Netz, Aussenstandort) mit Beschreibung."""
    name: str = Field("", max_length=100)
    range: str = Field(..., min_length=1, max_length=100)
    gateway: str = Field("", max_length=64)
    note: str = Field("", max_length=500)
    enabled: bool = True

    @field_validator("range")
    @classmethod
    def _check_range(cls, value: str) -> str:
        value = value.strip()
        try:
            discovery.range_size(value)
        except ValueError as exc:
            raise ValueError(f"Bereich „{value}“ ist ungültig: {exc}") from exc
        return value

    @field_validator("gateway")
    @classmethod
    def _check_gateway(cls, value: str) -> str:
        value = (value or "").strip()
        if value:
            import ipaddress
            try:
                ipaddress.IPv4Address(value)
            except ValueError as exc:
                raise ValueError(f"Gateway „{value}“ ist keine IPv4-Adresse.") from exc
        return value


class NetworkTest(BaseModel):
    range: str = Field(..., min_length=1, max_length=100)
    gateway: str = Field("", max_length=64)


class DiscoveryConfig(BaseModel):
    auto_scan: bool = True
    interval_hours: int = Field(24, ge=0, le=24 * 30)
    scan_local: bool = True
    query_gateway: bool = True
    scan_router_subnets: bool = True
    routers: List[RouterEntry] = []
    snmp_community: str = Field("public", max_length=100)
    snmp_probe_hosts: bool = True
    extra_ranges: List[str] = []
    networks: List[NetworkEntry] = []
    max_hosts: int = Field(4096, ge=1, le=65536)

    @field_validator("extra_ranges")
    @classmethod
    def _check_ranges(cls, value: List[str]) -> List[str]:
        cleaned = []
        for text in value:
            text = (text or "").strip()
            if not text:
                continue
            try:
                discovery.range_size(text)
            except ValueError as exc:
                raise ValueError(f"Bereich „{text}“ ist ungültig: {exc}") from exc
            cleaned.append(text)
        return cleaned


class DeviceUpdate(BaseModel):
    ignored: Optional[bool] = None
    note: Optional[str] = Field(None, max_length=2000)


@router.get("/devices")
async def list_devices(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    nets = await discovery.host_networks()
    return {"items": await discovery.list_devices(db, nets)}


@router.get("/status")
async def status(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Laufende Suche, letzter Lauf und was der Server selbst ueber sein Netz weiss."""
    nets = await discovery.host_networks()
    return {
        "scan": discovery.STATE.as_dict(),
        "last_run": await discovery.load_state(db),
        "config": await discovery.load_config(db),
        "host": {
            "host_access": nets.host_access,
            "interfaces": nets.interfaces,
            "gateways": nets.gateways,
            "routes": nets.routes,
        },
        # Fuer die Anleitungen in der Oberflaeche: unter welchem Namen die
        # Agents den Server erreichen.
        "site_url": public_url.site_url() or None,
        "kinds": discovery.KIND_LABELS,
    }


@router.post("/scan", status_code=202)
async def start_scan(request: Request, admin=Depends(get_current_admin)):
    if not await discovery.start_scan(trigger="manual", actor=admin.username):
        raise HTTPException(status_code=409, detail="Es läuft bereits eine Suche.")
    journal.fire(category="discovery", event="discovery.scan.started",
                 message="Netzwerksuche von Hand gestartet.", actor=admin.username,
                 source_ip=real_client_ip(request))
    return {"started": True, "scan": discovery.STATE.as_dict()}


@router.post("/networks/test")
async def test_network(data: NetworkTest, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Stichprobe: Antwortet aus diesem Netz jemand auf Ping, TCP oder SNMP?"""
    cfg = await discovery.load_config(db)
    candidates = await discovery.snmp_candidates(db, cfg)
    try:
        result = await discovery.test_network(data.range.strip(), data.gateway, candidates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    journal.fire(category="discovery", event="discovery.network.test", actor=admin.username,
                 message=f"Netz {data.range} getestet: {'erreichbar' if result['ok'] else 'keine Antwort'}.",
                 ok=result["ok"])
    return result


@router.get("/config")
async def get_config(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    return await discovery.load_config(db)


@router.put("/config")
async def put_config(data: DiscoveryConfig, request: Request,
                     db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    saved = await discovery.save_config(db, data.model_dump())
    # Die Community ist ein (Lese-)Passwort - im Tagebuch steht nur, dass es eine gibt.
    await journal.record(
        db, category="settings", event="discovery.config",
        message="Einstellungen der Netzwerksuche geändert.",
        actor=admin.username, source_ip=real_client_ip(request),
        detail={"auto_scan": saved["auto_scan"], "interval_hours": saved["interval_hours"],
                "extra_ranges": saved["extra_ranges"],
                "networks": [n.get("range") for n in saved.get("networks") or []],
                "routers": [r["host"] for r in saved["routers"]]})
    return saved


@router.put("/devices/{device_id}")
async def update_device(device_id: int, data: DeviceUpdate,
                        db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")
    if data.ignored is not None:
        device.ignored = data.ignored
    if data.note is not None:
        device.note = data.note.strip() or None
    await db.commit()
    return {"ok": True}


@router.delete("/devices/{device_id}", status_code=204)
async def delete_device(device_id: int, db: AsyncSession = Depends(get_db),
                        _=Depends(get_current_admin)):
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")
    await db.delete(device)
    await db.commit()


class OnboardRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)
    sudo_password: str = Field("", max_length=256)
    # Der Fingerabdruck, den der Administrator zuvor bestätigt hat.
    fingerprint: str = Field(..., min_length=10, max_length=120)
    # Unter diesem Konto läuft der Agent auf dem Ziel — nie root. Fehlt es,
    # legt der Installer es an.
    service_user: str = Field(onboard.DEFAULT_SERVICE_USER, max_length=32)
    # Zusätzlich den RMM-Agent (Patchen, Checks, Inventur, Befehle) einrichten.
    # Aus: nur der Log-Agent, wie bis 2026.11.08.
    with_rmm: bool = True

    @field_validator("service_user")
    @classmethod
    def _check_service_user(cls, value: str) -> str:
        value = (value or "").strip() or onboard.DEFAULT_SERVICE_USER
        if value == "root":
            raise ValueError("Der Agent läuft nicht als root — bitte ein eigenes Dienstkonto nennen.")
        if not onboard.valid_service_user(value):
            raise ValueError("Dienstkonto: nur Kleinbuchstaben, Ziffern, _ und - (höchstens 32 Zeichen).")
        return value


@router.get("/devices/{device_id}/fingerprint")
async def device_fingerprint(device_id: int, db: AsyncSession = Depends(get_db),
                             _=Depends(get_current_admin)):
    """Holt den SSH-Hostschlüssel zum Bestätigen — noch ohne Anmeldung."""
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")
    loop = asyncio.get_running_loop()
    try:
        info = await loop.run_in_executor(
            None, onboard.read_host_fingerprint, device.ip_address, 22)
    except Exception as exc:
        raise HTTPException(status_code=502,
                            detail=f"Kein SSH-Zugang zu {device.ip_address}: {exc}") from exc
    return {"host": device.ip_address, **info}


@router.post("/devices/{device_id}/onboard", status_code=202)
async def onboard_device(device_id: int, data: OnboardRequest, request: Request,
                         db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Bindet ein Linux-System per SSH ein. Zugangsdaten bleiben nur für diesen Vorgang."""
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")

    creds = onboard.Credentials(
        username=data.username.strip(), password=data.password,
        sudo_password=data.sudo_password)
    started = await onboard.start(
        device_id, creds, data.fingerprint.strip(),
        actor=admin.username, source_ip=real_client_ip(request),
        service_user=data.service_user, with_rmm=data.with_rmm)
    if not started:
        raise HTTPException(status_code=409, detail="Für dieses System läuft bereits ein Einbinden.")
    return {"started": True, "state": onboard.state_for(device_id)}


class WindowsOnboardRequest(BaseModel):
    """Windows per WinRM einbinden. Zugangsdaten nur für diesen Vorgang."""
    # Domänenkonto als DOMÄNE\benutzer oder benutzer@domäne, lokal nur der Name.
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)
    transport: str = Field("https", pattern="^(https|http)$")
    # Bei HTTPS: der SHA-256-Fingerabdruck, den der Administrator bestätigt hat.
    cert_sha256: str = Field("", max_length=120)
    # Bei HTTP: ausdrücklich zugestimmt, dass die Gegenstelle nicht nachweisbar ist.
    accept_http: bool = False
    site: str = Field("Standard", max_length=64)

    @field_validator("site")
    @classmethod
    def _check_site(cls, value: str) -> str:
        value = (value or "").strip() or "Standard"
        if not onboard_win.valid_site(value):
            raise ValueError("Standort: Buchstaben, Ziffern, Leerzeichen und . , ( ) + - (höchstens 64 Zeichen).")
        return value


@router.get("/devices/{device_id}/winrm")
async def device_winrm(device_id: int, db: AsyncSession = Depends(get_db),
                       _=Depends(get_current_admin)):
    """Prüft WinRM (5986/5985) und holt das HTTPS-Zertifikat — noch ohne Anmeldung."""
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")
    loop = asyncio.get_running_loop()
    info = await loop.run_in_executor(None, onboard_win.probe, device.ip_address)
    if not info["https"] and not info["http"]:
        raise HTTPException(
            status_code=502,
            detail=(f"WinRM auf {device.ip_address} nicht erreichbar (weder 5986 noch 5985). "
                    "Auf dem Server „Enable-PSRemoting -Force“ ausführen und die Firewall für "
                    "den RIMPERIO-Server öffnen." + (f" {info['https_error']}" if info["https_error"] else "")))
    return info


@router.post("/devices/{device_id}/onboard-windows", status_code=202)
async def onboard_windows(device_id: int, data: WindowsOnboardRequest, request: Request,
                          db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Bindet einen Windows-Rechner per WinRM ein und richtet den RIMPERIO-Agent ein."""
    device = await db.get(DiscoveredDevice, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="System nicht gefunden")
    use_tls = data.transport == "https"
    fingerprint = onboard_win.normalize_fingerprint(data.cert_sha256)
    if use_tls and not fingerprint:
        raise HTTPException(status_code=422, detail="Für HTTPS bitte zuerst das Zertifikat bestätigen.")
    if not use_tls and not data.accept_http:
        raise HTTPException(status_code=422,
                            detail="WinRM über HTTP nur mit ausdrücklicher Zustimmung (Gegenstelle nicht nachweisbar).")

    creds = onboard.Credentials(username=data.username.strip(), password=data.password)
    started = await onboard_win.start(
        device_id, creds, port=onboard_win.WINRM_HTTPS if use_tls else onboard_win.WINRM_HTTP,
        use_tls=use_tls, cert_sha256=fingerprint, site=data.site,
        actor=admin.username, source_ip=real_client_ip(request))
    if not started:
        raise HTTPException(status_code=409, detail="Für dieses System läuft bereits ein Einbinden.")
    return {"started": True, "state": onboard.state_for(device_id)}


@router.get("/devices/{device_id}/onboard")
async def onboard_status(device_id: int, _=Depends(get_current_admin)):
    state = onboard.state_for(device_id)
    if state is None:
        raise HTTPException(status_code=404, detail="Für dieses System läuft kein Einbinden.")
    return state


@router.post("/forget")
async def forget_missing(request: Request, days: int = 30,
                         db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Systeme entfernen, die seit `days` Tagen keine Suche mehr gefunden hat."""
    if days < 1:
        raise HTTPException(status_code=400, detail="Mindestens ein Tag")
    removed = await discovery.forget_missing(db, days)
    if removed:
        await journal.record(
            db, category="discovery", event="discovery.forget",
            message=f"{removed} nicht mehr gesehene Systeme aus der Liste entfernt (> {days} Tage).",
            actor=admin.username, source_ip=real_client_ip(request))
    return {"removed": removed}
