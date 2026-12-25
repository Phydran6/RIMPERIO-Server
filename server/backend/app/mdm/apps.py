# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.13.00.00
# Beschreibung: RIMPERIO - App-Katalog: App Store durchsuchen, eigene Apps prüfen und ausliefern
# ==============================================================================
"""
Vier Arten von Apps:

* ``store``      - aus dem App Store; der Benutzer meldet sich mit seinem
  Apple-Account an (oder bestätigt)
* ``vpp``        - mit Lizenz aus Apple Business: installiert sich ohne
  Apple-Account und auf betreuten Geräten ohne Rückfrage (app/mdm/vpp.py)
* ``enterprise`` - eigene Datei (.ipa bzw. .apk), RIMPERIO liefert sie aus
* ``web``        - Webseite als Symbol auf dem Startbildschirm

Eigene Dateien werden beim Hochladen gelesen: Kennung und Version stehen darin,
und eine falsch signierte Datei soll hier auffallen und nicht erst auf hundert
Geräten.
"""
from __future__ import annotations

import hashlib
import os
import plistlib
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx
from asn1crypto import cms as asn1_cms
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmApp, MdmDevice, MdmOrg
from . import catalog, links, profiles, store

STORE_URL = os.getenv("RIMPERIO_ITUNES_URL", "https://itunes.apple.com").rstrip("/")
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data")) / "mdm" / "apps"
CHUNK = 10 * 1024 * 1024
MAX_FILE = 4 * 1024 * 1024 * 1024
ATTRIBUTES = {"VPNUUID", "ContentFilterUUID", "DNSProxyUUID", "RelayUUID", "AssociatedDomains",
              "AssociatedDomainsEnableDirectDownloads", "Removable", "TapToPayScreenLock", "CellularSliceUUID",
              "Hideable", "Lockable"}


class AppError(ValueError):
    """Klartext für die Oberfläche."""


# -----------------------------------------------------------------------------
# App Store
# -----------------------------------------------------------------------------
def _entry(item: Dict[str, Any]) -> Dict[str, Any]:
    return {"store_id": str(item.get("trackId") or ""), "identifier": item.get("bundleId") or "",
            "name": item.get("trackName") or "", "publisher": item.get("sellerName") or "",
            "version": item.get("version") or "", "icon_url": item.get("artworkUrl100") or "",
            "price": item.get("formattedPrice") or "", "free": not item.get("price"),
            "min_os": item.get("minimumOsVersion") or "", "rating": item.get("trackContentRating") or "",
            "ipad": "iPad" in " ".join(item.get("supportedDevices") or [])[:4000],
            "url": item.get("trackViewUrl") or "", "description": str(item.get("description") or "")[:600]}


async def _get(path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            response = await client.get(f"{STORE_URL}{path}", params=params)
        response.raise_for_status()
        return [_entry(r) for r in response.json().get("results") or [] if r.get("bundleId")]
    except (httpx.HTTPError, ValueError) as exc:
        raise AppError(f"Der App Store antwortet nicht ({type(exc).__name__}).") from exc


async def store_search(term: str, country: str = "de", limit: int = 25) -> List[Dict[str, Any]]:
    term = term.strip()
    found = re.search(r"/id(\d{6,12})", term) or re.fullmatch(r"(?:id)?(\d{6,12})", term)
    if found:
        return await store_lookup([found.group(1)], country)
    return await _get("/search", {"term": term, "country": country, "entity": "software", "limit": limit})


async def store_lookup(ids: List[str], country: str = "de") -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for start in range(0, len(ids), 150):
        out += await _get("/lookup", {"id": ",".join(ids[start:start + 150]), "country": country, "entity": "software"})
    return out


# -----------------------------------------------------------------------------
# Eigene Dateien
# -----------------------------------------------------------------------------
async def save(chunks: AsyncIterator[bytes], suffix: str) -> Dict[str, Any]:
    """Datei ablegen (Name = Prüfsumme) und dabei die Teil-Prüfsummen für das Gerät rechnen."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = DATA_DIR / f".upload-{os.urandom(6).hex()}"
    whole, part, parts, size, filled = hashlib.sha256(), hashlib.sha256(), [], 0, 0
    try:
        with temp.open("wb") as handle:
            async for block in chunks:
                size += len(block)
                if size > MAX_FILE:
                    raise AppError("Die Datei ist zu groß (höchstens 4 GB).")
                handle.write(block)
                whole.update(block)
                view = memoryview(block)
                while view:
                    take = min(CHUNK - filled, len(view))
                    part.update(view[:take])
                    filled, view = filled + take, view[take:]
                    if filled == CHUNK:
                        parts.append(part.hexdigest())
                        part, filled = hashlib.sha256(), 0
        if filled or not parts:
            parts.append(part.hexdigest())
        if not size:
            raise AppError("Die Datei ist leer.")
        digest = whole.hexdigest()
        temp.replace(DATA_DIR / f"{digest}{suffix}")
    finally:
        temp.unlink(missing_ok=True)
    return {"stored": f"{digest}{suffix}", "sha256": digest, "size": size, "chunk": CHUNK, "chunks": parts}


def path_of(file: Optional[Dict[str, Any]]) -> Optional[Path]:
    name = str((file or {}).get("stored") or "")
    if not re.fullmatch(r"[0-9a-f]{64}\.(ipa|apk)", name):
        return None
    path = DATA_DIR / name
    return path if path.is_file() else None


def _plist(archive: zipfile.ZipFile, name: str) -> Dict[str, Any]:
    info = archive.getinfo(name)
    if info.file_size > 20 * 1024 * 1024:
        raise AppError("Die Datei ist kein lesbares App-Paket.")
    return plistlib.loads(archive.read(name))


def read_ipa(path: Path) -> Dict[str, Any]:
    """Kennung, Version und Signatur einer .ipa lesen. Wirft AppError."""
    try:
        with zipfile.ZipFile(path) as archive:
            base = next((n for n in archive.namelist() if re.fullmatch(r"Payload/[^/]+\.app/Info\.plist", n)), None)
            if base is None:
                raise AppError("In der Datei steckt keine iPhone-App (.ipa).")
            info = _plist(archive, base)
            folder = base.rsplit("/", 1)[0]
            out: Dict[str, Any] = {
                "identifier": str(info.get("CFBundleIdentifier") or ""),
                "version": str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or ""),
                "version_code": str(info.get("CFBundleVersion") or "")[:32],
                "name": str(info.get("CFBundleDisplayName") or info.get("CFBundleName") or ""),
                "min_os": str(info.get("MinimumOSVersion") or ""), "warnings": [],
            }
            provision = f"{folder}/embedded.mobileprovision"
            if provision in archive.namelist() and archive.getinfo(provision).file_size < 5 * 1024 * 1024:
                out.update(_provision(archive.read(provision)))
    except (zipfile.BadZipFile, KeyError, plistlib.InvalidFileException, ValueError) as exc:
        if isinstance(exc, AppError):
            raise
        raise AppError("Die Datei ist kein lesbares App-Paket (.ipa).") from exc
    if not out["identifier"]:
        raise AppError("In der App fehlt die Kennung (Bundle-ID).")
    return out


def _provision(raw: bytes) -> Dict[str, Any]:
    """Bereitstellungsprofil: wer hat signiert, für welche Geräte, bis wann."""
    try:
        signed = asn1_cms.ContentInfo.load(raw, strict=False)["content"]
        data = plistlib.loads(signed["encap_content_info"]["content"].native)
    except Exception:
        return {"warnings": ["Das Bereitstellungsprofil ist nicht lesbar."]}
    out: Dict[str, Any] = {"signer": str(data.get("TeamName") or ""), "warnings": []}
    expires = data.get("ExpirationDate")
    if isinstance(expires, datetime):
        out["expires"] = expires.strftime("%Y-%m-%dT%H:%M:%SZ")
        if expires < datetime.utcnow():
            out["warnings"].append("Das Bereitstellungsprofil ist abgelaufen - die App startet nicht mehr.")
    if not data.get("ProvisionsAllDevices"):
        count = len(data.get("ProvisionedDevices") or [])
        out["warnings"].append(f"Die App ist nur für {count} eingetragene Geräte signiert (Ad-hoc)." if count else
                               "Die App ist nicht für die Verteilung in der Firma signiert.")
    return out


def manifest(app: MdmApp, file_url: str) -> bytes:
    file = app.file or {}
    return plistlib.dumps({"items": [{
        "assets": [{"kind": "software-package", "url": file_url, "sha256-size": file.get("chunk") or CHUNK,
                    "sha256s": file.get("chunks") or [file.get("sha256") or ""]}],
        "metadata": {"bundle-identifier": app.identifier, "bundle-version": app.version_code or app.version or "1",
                     "kind": "software", "title": app.name}}]})


def read_apk(path: Path) -> Dict[str, Any]:
    from . import apk
    try:
        return apk.read(path)
    except apk.ApkError as exc:
        raise AppError(str(exc)) from exc


# -----------------------------------------------------------------------------
# Vorgaben für eine App (Managed App Configuration)
# -----------------------------------------------------------------------------
def split_config(config: Dict[str, Any], known: Dict[str, str]) -> tuple[Dict[str, Any], Dict[str, str]]:
    """``{"$plain": "..."}`` = neuer geheimer Wert, ``{"$secret": ...}`` = unverändert."""
    import secrets as pysecrets
    kept: Dict[str, str] = {}

    def walk(value: Any) -> Any:
        if catalog.is_secret(value):
            if value["$secret"] in known:
                kept[value["$secret"]] = known[value["$secret"]]
                return value
            return None
        if isinstance(value, dict) and set(value) == {"$plain"}:
            if not str(value["$plain"] or ""):
                return None
            marker = pysecrets.token_hex(6)
            kept[marker] = str(value["$plain"])
            return {"$secret": marker}
        if isinstance(value, dict):
            return {str(k): v for k, v in ((k, walk(v)) for k, v in value.items()) if v is not None}
        if isinstance(value, list):
            return [v for v in (walk(v) for v in value) if v is not None]
        return value

    return walk(config or {}), kept


async def config_for(db: AsyncSession, app: MdmApp, device: MdmDevice, org: MdmOrg) -> Dict[str, Any]:
    if not app.config:
        return {}
    values = catalog.join_secrets(app.config, await store.get_json(db, f"app/{app.id}"))
    return profiles.substitute(values, profiles.variables(device, org))


def attributes(app: MdmApp) -> Dict[str, Any]:
    return {k: v for k, v in ((app.options or {}).get("attributes") or {}).items()
            if k in ATTRIBUTES and v not in (None, "", [])}


async def install_request(db: AsyncSession, app: MdmApp, device: MdmDevice, org: MdmOrg) -> Dict[str, Any]:
    """Befehl ``InstallApplication`` für dieses Gerät."""
    options = app.options or {}
    flags = (1 if options.get("remove_on_unenroll", True) else 0) + (4 if options.get("no_backup") else 0)
    out: Dict[str, Any] = {"RequestType": "InstallApplication"}
    if flags:
        out["ManagementFlags"] = flags
    if app.kind == "enterprise":
        token = await links.make(db, org, "app", {"a": app.id, "d": device.id, "v": (app.file or {}).get("sha256", "")[:16]},
                                 ttl=14 * 86400)
        out["ManifestURL"] = links.url(org, f"/api/mdm/apple/manifest/{token}")
    else:
        if not str(app.store_id or "").isdigit():
            raise AppError("Der App fehlt die Nummer im App Store.")
        out["iTunesStoreID"] = int(app.store_id)
        out["Options"] = {"PurchaseMethod": 1 if app.kind == "vpp" else 0}
    config = await config_for(db, app, device, org)
    if config:
        out["Configuration"] = config
    extra = attributes(app)
    if extra:
        out["Attributes"] = extra
    if options.get("take_over", True) and not profiles.is_byod(device):
        out["ChangeManagementState"] = "Managed"
    return out


async def config_settings(db: AsyncSession, app: MdmApp, device: MdmDevice, org: MdmOrg) -> List[Dict[str, Any]]:
    """Einträge für ``Settings``, wenn sich nur die Vorgaben geändert haben. Fehlt der
    Inhalt, nimmt iOS die alten Vorgaben weg - genau so gewollt."""
    config, extra = await config_for(db, app, device, org), attributes(app)
    first: Dict[str, Any] = {"Item": "ApplicationConfiguration", "Identifier": app.identifier}
    if config:
        first["Configuration"] = config
    second: Dict[str, Any] = {"Item": "ApplicationAttributes", "Identifier": app.identifier}
    if extra:
        second["Attributes"] = extra
    return [first, second]
