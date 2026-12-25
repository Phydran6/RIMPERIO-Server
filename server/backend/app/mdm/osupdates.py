# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.19.00.00
# Beschreibung: RIMPERIO - Betriebssystem-Updates: verfügbare Versionen und Stichtage
# ==============================================================================
"""
Apple veröffentlicht, welche iOS-Version es für welches Modell gibt
(``gdmf.apple.com``). RIMPERIO macht daraus je Gerät ein Ziel mit Stichtag:
ab dann installiert das iPhone das Update von selbst, vorher erinnert es daran.

Seit iOS 27 geht das ausschließlich über die deklarative Verwaltung; ab iOS 17
nutzt RIMPERIO sie immer. Für ältere Geräte bleibt nur der Hinweis in der
Compliance ("mindestens iOS ...").

Der Stichtag steht fest, sobald eine Version zum ersten Mal auftaucht - sonst
schöbe jeder Neustart des Servers ihn weiter nach hinten.
"""
from __future__ import annotations

import logging
import os
import re
import ssl
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmDevice, MdmUpdatePlan, Setting
from . import catalog, commands, pki

logger = logging.getLogger("rimperio.mdm.osupdates")

URL = os.getenv("RIMPERIO_GDMF_URL", "https://gdmf.apple.com/v2/pmv")
SETTING = "mdm_os_catalog"
ANDROID_TYPES = ("automatic", "windowed", "postpone")


# -----------------------------------------------------------------------------
# Apples Liste
# -----------------------------------------------------------------------------
def parse(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """[{version, build, released, expires, products}] - nur iPhone und iPad, neueste zuerst."""
    out: List[Dict[str, Any]] = []
    for entry in (data.get("PublicAssetSets") or {}).get("iOS") or []:
        products = sorted(p for p in entry.get("SupportedDevices") or [] if re.match(r"(iPhone|iPad|iPod)\d", str(p)))
        if not products or not catalog.VERSION.match(str(entry.get("ProductVersion") or "")):
            continue
        out.append({"version": str(entry["ProductVersion"]), "build": str(entry.get("Build") or ""),
                    "released": str(entry.get("PostingDate") or "")[:10],
                    "expires": str(entry.get("ExpirationDate") or "")[:10], "products": products})
    # Manche Versionen stehen mit zwei Build-Nummern da; erzwungen wird nur die Version.
    merged: Dict[str, Dict[str, Any]] = {}
    for entry in sorted(out, key=lambda e: (len(e["build"]), e["build"])):
        known = merged.setdefault(entry["version"], entry)
        known["products"] = sorted(set(known["products"]) | set(entry["products"]))
    return sorted(merged.values(), key=lambda e: catalog.version_tuple(e["version"]), reverse=True)


async def fetch() -> List[Dict[str, Any]]:
    # Die Adresse trägt ein Zertifikat aus Apples eigener Wurzel - die steht in
    # keinem Betriebssystem-Speicher und wird hier ausdrücklich dazugenommen.
    context = ssl.create_default_context()
    context.load_verify_locations(cadata=(pki.CERT_DIR / "apple_roots.crt").read_text())
    async with httpx.AsyncClient(timeout=30, verify=context) as client:
        response = await client.get(URL, headers={"Accept": "application/json"})
        response.raise_for_status()
        return parse(response.json())


async def load(db: AsyncSession) -> Dict[str, Any]:
    row = (await db.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()
    return dict(row.value or {}) if row is not None and isinstance(row.value, dict) else {}


async def refresh(db: AsyncSession, *, force: bool = False) -> Dict[str, Any]:
    """Liste einmal am Tag holen (mehr will Apple nicht). Bei Störung gilt die alte weiter."""
    known = await load(db)
    now = datetime.utcnow()
    try:
        age = now - datetime.strptime(known.get("at") or "", "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        age = timedelta(days=999)
    if age < timedelta(hours=1 if force else 24):
        return known
    try:
        versions, error = await fetch(), ""
    except (httpx.HTTPError, ssl.SSLError, OSError, ValueError) as exc:
        logger.warning("Apples Update-Liste ist nicht erreichbar: %s", exc)
        versions, error = known.get("versions") or [], f"Nicht erreichbar ({type(exc).__name__})"
    value = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ") if not error else known.get("at") or "", "versions": versions,
             "error": error}
    row = (await db.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=SETTING, value=value, description="Mobilgeräte: Apples Liste der iOS-Versionen"))
    else:
        row.value = value
    await db.commit()
    return value


def newest(versions: List[Dict[str, Any]], product: str, *, major: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Neueste Version für ein Modell; ``major`` bleibt auf der Hauptversion."""
    for entry in versions or []:
        if product in entry["products"] and (major is None or catalog.version_tuple(entry["version"])[0] == major):
            return entry
    return None


# -----------------------------------------------------------------------------
# Pläne
# -----------------------------------------------------------------------------
def clean(platform: str, config: Dict[str, Any]) -> Dict[str, Any]:
    """Plan prüfen. Wirft ValueError mit Klartext."""
    if platform == "android":
        kind = config.get("type") or "automatic"
        if kind not in ANDROID_TYPES:
            raise ValueError("Art des Updates: automatic, windowed oder postpone.")
        out: Dict[str, Any] = {"type": kind}
        if kind == "windowed":
            for name in ("start", "end"):
                value = int(config.get(name) or 0)
                if not 0 <= value < 1440:
                    raise ValueError("Bitte eine Uhrzeit angeben.")
                out[name] = value
            if out["start"] == out["end"]:
                raise ValueError("Das Zeitfenster braucht Anfang und Ende.")
        freeze = []
        for entry in config.get("freeze") or []:
            start, end = str(entry.get("start") or ""), str(entry.get("end") or "")
            if not re.fullmatch(r"\d\d-\d\d", start) or not re.fullmatch(r"\d\d-\d\d", end):
                raise ValueError("Sperrzeit bitte als Monat-Tag angeben, z. B. 12-15 bis 01-06.")
            a, b = date(2027, *map(int, start.split("-"))), date(2027, *map(int, end.split("-")))
            days = (b - a).days if b >= a else (b - a).days + 365
            if days > 90:
                raise ValueError("Android erlaubt eine Sperrzeit von höchstens 90 Tagen.")
            freeze.append({"start": start, "end": end})
        if freeze:
            out["freeze"] = freeze[:4]
        return out
    mode = config.get("mode") or "latest"
    if mode not in ("latest", "minor", "version"):
        raise ValueError("Ziel: neueste Version, neueste derselben Hauptversion oder eine bestimmte.")
    out = {"mode": mode, "days": max(0, min(90, int(config.get("days") if config.get("days") is not None else 7)))}
    if mode == "version":
        if not catalog.VERSION.match(str(config.get("version") or "").strip()):
            raise ValueError("Bitte die Version so angeben: 26.2")
        out["version"] = str(config["version"]).strip()
        deadline = str(config.get("date") or "").strip()
        if deadline:
            try:
                out["date"] = date.fromisoformat(deadline).isoformat()
            except ValueError as exc:
                raise ValueError("Der Stichtag ist kein Datum.") from exc
    time = str(config.get("time") or "20:00").strip()
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError("Bitte die Uhrzeit so angeben: 20:00")
    out["time"] = time
    url = str(config.get("url") or "").strip()
    if url:
        if not url.startswith("https://"):
            raise ValueError("Die Seite mit Hinweisen beginnt mit https://")
        out["url"] = url[:250]
    return out


def target(plan: MdmUpdatePlan, device: MdmDevice, versions: List[Dict[str, Any]],
           today: Optional[date] = None) -> Optional[Dict[str, str]]:
    """Ziel für ein iPhone: {version, build, date, time, url} - None, wenn nichts zu tun ist.

    Merkt sich den Stichtag in ``plan.state`` (der Aufrufer speichert)."""
    if not commands.is_apple(device) or not device.os_version:
        return None
    config, today = plan.config or {}, today or datetime.utcnow().date()
    have = catalog.version_tuple(device.os_version)
    if config.get("mode") == "version":
        version = config.get("version") or ""
        fits = next((v for v in versions or [] if device.product in v["products"]
                     and catalog.version_tuple(v["version"]) == catalog.version_tuple(version)), None)
        if versions and fits is None:
            return None                                             # gibt es für dieses Modell nicht (mehr)
        entry = fits or {"version": version, "build": ""}
    else:
        found = newest(versions, device.product or "", major=have[0] if config.get("mode") == "minor" else None)
        if found is None:
            return None
        entry = found
    if catalog.version_tuple(entry["version"]) <= have:
        return None
    if config.get("date"):
        deadline = config["date"]
    else:
        known = dict((plan.state or {}).get("deadlines") or {})
        deadline = known.get(entry["version"])
        if deadline is None:
            deadline = (today + timedelta(days=int(config.get("days") or 0))).isoformat()
            known[entry["version"]] = deadline
            newest_first = sorted(known, key=catalog.version_tuple, reverse=True)[:12]
            plan.state = {**(plan.state or {}), "deadlines": {v: known[v] for v in newest_first}}
    return {"version": entry["version"], "build": entry.get("build") or "", "date": deadline,
            "time": config.get("time") or "20:00", "url": config.get("url") or ""}


def declaration(goal: Dict[str, str]) -> Dict[str, str]:
    """Inhalt von ``softwareupdate.enforcement.specific``."""
    out = {"TargetOSVersion": goal["version"], "TargetLocalDateTime": f"{goal['date']}T{goal['time']}:00"}
    if goal.get("url"):
        out["DetailsURL"] = goal["url"]
    return out


def supported(device: MdmDevice) -> bool:
    """Lässt sich ein Update mit Stichtag erzwingen? Ab iOS 17, nicht auf privat registrierten Geräten."""
    return device.channel != "user" and catalog.version_tuple(device.os_version) >= (17,)
