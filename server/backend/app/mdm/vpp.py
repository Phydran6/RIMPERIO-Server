# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.19.30.00
# Beschreibung: RIMPERIO - App-Lizenzen aus Apple Business (Apps & Bücher)
# ==============================================================================
"""
Firmen kaufen Apps (auch kostenlose) in Apple Business. RIMPERIO weist die
Lizenz dem GERÄT zu - über die Seriennummer. Damit braucht niemand einen
Apple-Account, und auf betreuten Geräten installiert sich die App ohne Rückfrage.

Der Zugang ist das „Inhaltstoken“ aus Apple Business (Einstellungen →
Zahlungen und Abrechnung → Apps und Bücher), eine Datei ``.vpptoken``. Sie gilt
ein Jahr. Nur EINE Verwaltung darf ein Token benutzen, sonst nehmen sich zwei
gegenseitig die Lizenzen weg.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmApp, MdmConnection, MdmDevice, MdmDeviceApp
from . import apps, store

logger = logging.getLogger("rimperio.mdm.vpp")

URL = os.getenv("RIMPERIO_VPP_URL", "https://vpp.itunes.apple.com/mdm/v2").rstrip("/")
MAX_ASSETS, MAX_SERIALS = 25, 500
MESSAGES = {
    9621: "Das Token ist abgelaufen - bitte in Apple Business ein neues herunterladen.",
    9622: "Apple erkennt das Token nicht an.",
    9625: "Das Token wurde in Apple Business widerrufen - bitte ein neues herunterladen.",
    9634: "Apple bietet diesen Dienst nicht mehr an.",
    9644: "Apple wartet den Dienst gerade. RIMPERIO versucht es später noch einmal.",
    9646: "Zu viele Anfragen - RIMPERIO versucht es gleich noch einmal.",
    9707: "Diese App lässt sich nicht an Geräte vergeben, nur an Personen.",
    9709: "Es sind nicht genug Lizenzen frei.",
}


class VppError(RuntimeError):
    """Klartext für die Oberfläche."""

    def __init__(self, text: str, number: int = 0):
        super().__init__(text)
        self.number = number


def _time(value: Any) -> Optional[datetime]:
    for form in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            parsed = datetime.strptime(str(value or ""), form)
            return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            continue
    return None


def read_token(raw: bytes) -> Dict[str, Any]:
    """Datei aus Apple Business prüfen: {raw, org, expires}."""
    text = "".join(raw.decode("ascii", "ignore").split())
    try:
        data = json.loads(base64.b64decode(text, validate=True))
        if not data.get("token"):
            raise ValueError
    except (ValueError, AttributeError) as exc:
        raise VppError("Das ist kein Inhaltstoken aus Apple Business (Datei mit der Endung .vpptoken).") from exc
    expires = _time(data.get("expDate"))
    if expires and expires < datetime.utcnow():
        raise VppError(MESSAGES[9621])
    return {"raw": text, "org": str(data.get("orgName") or ""), "expires": expires}


async def _call(token: str, method: str, path: str, *, params: Optional[dict] = None,
                body: Optional[dict] = None) -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=40) as client:
            response = await client.request(method, f"{URL}{path}", params=params, json=body,
                                            headers={"Authorization": f"Bearer {token}"})
            data = response.json() if response.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise VppError(f"Apple Business antwortet nicht ({type(exc).__name__}).") from exc
    number = int(data.get("errorNumber") or 0)
    if response.status_code >= 400 or number:
        raise VppError(MESSAGES.get(number) or str(data.get("errorMessage") or f"Fehler {response.status_code}")[:300],
                       number)
    return data


async def _pages(token: str, path: str, field: str, params: Dict[str, Any]) -> tuple[List[dict], Dict[str, Any]]:
    out: List[dict] = []
    page, last = 0, {}
    while True:
        last = await _call(token, "GET", path, params={**params, "pageIndex": page})
        out += last.get(field) or []
        following = last.get("nextPageIndex")
        if following is None or int(following) <= page or page > 2000:
            return out, last
        page = int(following)


async def _token(db: AsyncSession, connection: MdmConnection) -> str:
    token = await store.get(db, f"connection/{connection.id}")
    if not token:
        raise VppError("Das Token fehlt - bitte neu hochladen.")
    return token


async def sync(db: AsyncSession, connection: MdmConnection, *, country: str = "") -> Dict[str, int]:
    """Gekaufte Apps und freie Lizenzen einlesen; neue Apps kommen in den Katalog."""
    try:
        token = await _token(db, connection)
        client = await _call(token, "GET", "/client/config")
        assets, last = await _pages(token, "/assets", "assets", {"productType": "App"})
    except VppError as exc:
        connection.status, connection.error, connection.synced_at = "error", str(exc)[:500], datetime.utcnow()
        await db.commit()
        raise
    own = MdmApp.tenant_id.is_(None) if connection.tenant_id is None else MdmApp.tenant_id == connection.tenant_id
    known = {a.store_id: a for a in (await db.execute(select(MdmApp).where(
        own, MdmApp.kind == "vpp", MdmApp.platform == "apple").execution_options(**tenancy.ALL_TENANTS))).scalars()}
    bought = {}
    for asset in assets:
        platforms = asset.get("supportedPlatforms") or ["iOS"]
        if asset.get("productType", "App") == "App" and "iOS" in platforms and asset.get("deviceAssignable", True):
            bought[str(asset.get("adamId"))] = asset
    land = (country or str(client.get("countryISO2ACode") or "DE")).lower()[:2]
    unknown = [i for i in bought if i not in known]
    details = {d["store_id"]: d for d in await apps.store_lookup(unknown, land)} if unknown else {}
    added = 0
    for store_id, asset in bought.items():
        app = known.get(store_id)
        if app is None:
            info = details.get(store_id)
            if not info:
                continue                    # firmeneigene oder nicht mehr angebotene App ohne Eintrag im Store
            app = MdmApp(tenant_id=connection.tenant_id, platform="apple", kind="vpp", name=info["name"][:200],
                         identifier=info["identifier"][:255], store_id=store_id, publisher=info["publisher"][:200],
                         version=info["version"][:64], icon_url=info["icon_url"][:512], created_by="Apple Business")
            db.add(app)
            added += 1
        app.connection_id = connection.id
        app.licenses = {"total": int(asset.get("totalCount") or 0), "used": int(asset.get("assignedCount") or 0),
                        "available": int(asset.get("availableCount") or 0)}
    for store_id, app in known.items():
        if app.connection_id == connection.id and store_id not in bought:
            app.licenses = {"total": 0, "used": 0, "available": 0}
    connection.status, connection.error, connection.synced_at = "ok", "", datetime.utcnow()
    connection.expires_at = _time(client.get("tokenExpirationDate") or last.get("tokenExpirationDate")) \
        or connection.expires_at
    connection.state = {**(connection.state or {}), "location": str(client.get("locationName") or ""),
                        "country": land, "apps": len(bought)}
    foreign = str((client.get("mdmInfo") or {}).get("name") or "")
    connection.config = {**(connection.config or {}), "used_by": foreign}
    await db.commit()
    return {"apps": len(bought), "added": added}


async def claim(db: AsyncSession, connection: MdmConnection, *, server_id: str, name: str) -> None:
    """Token als „von RIMPERIO benutzt“ kennzeichnen - so warnen andere Verwaltungen davor."""
    await _call(await _token(db, connection), "POST", "/client/config", body={
        "mdmInfo": {"id": server_id[:100], "name": "RIMPERIO", "metadata": name[:200]}})
    connection.config = {**(connection.config or {}), "used_by": "RIMPERIO"}
    await db.commit()


async def _wait(token: str, event_id: str) -> List[Dict[str, Any]]:
    """Auf das Ergebnis eines Auftrags warten: Liste der Fehler."""
    for pause in (1, 1, 2, 3, 5, 8, 10, 10):
        await asyncio.sleep(pause)
        data = await _call(token, "GET", "/status", params={"eventId": event_id})
        if data.get("eventStatus") in ("COMPLETE", "FAILED"):
            return data.get("failures") or []
    return []


async def _change(token: str, path: str, assets: List[str], serials: List[str]) -> Dict[str, str]:
    """Lizenzen zuweisen oder zurückholen: {Seriennummer: Fehler}."""
    bad: Dict[str, str] = {}
    for a in range(0, len(assets), MAX_ASSETS):
        for s in range(0, len(serials), MAX_SERIALS):
            part = serials[s:s + MAX_SERIALS]
            answer = await _call(token, "POST", path, body={
                "assets": [{"adamId": i, "pricingParam": "STDQ"} for i in assets[a:a + MAX_ASSETS]],
                "serialNumbers": part})
            for failure in await _wait(token, str(answer.get("eventId") or "")):
                text = MESSAGES.get(int(failure.get("errorNumber") or 0)) or str(failure.get("errorMessage") or "")
                hit = (failure.get("errorInfo") or {}).get("serialNumbers") or part
                bad.update({serial: text[:480] for serial in hit})
    return bad


async def assign_wanted(db: AsyncSession) -> List[int]:
    """Angeforderte Lizenzen (``license = wanted``) zuweisen: Geräte, bei denen es jetzt weitergeht."""
    rows = (await db.execute(select(MdmDeviceApp, MdmApp, MdmDevice)
                             .join(MdmApp, MdmApp.id == MdmDeviceApp.app_id)
                             .join(MdmDevice, MdmDevice.id == MdmDeviceApp.device_id)
                             .where(MdmDeviceApp.license == "wanted", MdmDevice.status == "enrolled",
                                    MdmApp.connection_id.isnot(None)).limit(2000)
                             .execution_options(**tenancy.ALL_TENANTS))).all()
    by_app: Dict[int, List[tuple]] = {}
    for row, app, device in rows:
        if not device.serial:
            row.license, row.status, row.error = "", "failed", "Ohne Seriennummer lässt sich keine Lizenz zuweisen."
            continue
        by_app.setdefault(app.id, []).append((row, app, device))
    ready: List[int] = []
    for items in by_app.values():
        app = items[0][1]
        connection = (await db.execute(select(MdmConnection).where(MdmConnection.id == app.connection_id)
                                       .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
        try:
            if connection is None:
                raise VppError("Die Verbindung zu Apple Business fehlt.")
            bad = await _change(await _token(db, connection), "/assets/associate", [app.store_id],
                                sorted({d.serial for _, _, d in items}))
        except (VppError, store.StoreError) as exc:
            bad = {d.serial: str(exc)[:480] for _, _, d in items}
        for row, _, device in items:
            if device.serial in bad:
                row.license, row.status, row.error = "", "failed", bad[device.serial]
            else:
                row.license, row.error = "assigned", ""
                ready.append(device.id)
        used = len([1 for _, _, d in items if d.serial not in bad])
        if app.licenses:
            app.licenses = {**app.licenses, "used": app.licenses.get("used", 0) + used,
                            "available": max(0, app.licenses.get("available", 0) - used)}
        await db.commit()
    return sorted(set(ready))


async def release(db: AsyncSession, device: MdmDevice) -> int:
    """Lizenzen eines Geräts zurückholen (abgemeldet, zurückgesetzt, ausgemustert)."""
    rows = (await db.execute(select(MdmDeviceApp, MdmApp).join(MdmApp, MdmApp.id == MdmDeviceApp.app_id).where(
        MdmDeviceApp.device_id == device.id, MdmDeviceApp.license == "assigned")
        .execution_options(**tenancy.ALL_TENANTS))).all()
    by_connection: Dict[int, List[tuple]] = {}
    for row, app in rows:
        if app.connection_id:
            by_connection.setdefault(app.connection_id, []).append((row, app))
    count = 0
    for connection_id, items in by_connection.items():
        connection = (await db.execute(select(MdmConnection).where(MdmConnection.id == connection_id)
                                       .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
        if connection is None or not device.serial:
            continue
        try:
            await _change(await _token(db, connection), "/assets/disassociate", [a.store_id for _, a in items],
                          [device.serial])
        except (VppError, store.StoreError) as exc:
            logger.warning("Lizenzen von Gerät %s nicht zurückgeholt: %s", device.id, exc)
            continue
        for row, _ in items:
            row.license = ""
            count += 1
    await db.commit()
    return count
