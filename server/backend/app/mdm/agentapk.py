# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.21.05.00
# Beschreibung: RIMPERIO - Verwaltungs-App für Android und ihre Zusatz-App für SMS: holen, prüfen, bereithalten
# ==============================================================================
"""
Handys laden die Verwaltungs-App vom eigenen Server, nicht aus dem Internet:
beim ersten Einrichten (QR-Code) kennt das Gerät nur die Adresse im Code, und
spätere Fassungen verteilt die Verwaltung selbst.

Woher der Server sie hat: aus den Releases von Phydran6/RIMPERIO-App auf GitHub
(``rimperio-mdm-<Version>.apk``, höchste Version), geprüft über die Prüfsumme, die GitHub zum
Anhang nennt, und über die Unterschrift. Ohne Internet lädt man die Datei
unter „Einrichtung“ von Hand hoch.

Die Unterschrift darf sich nie ändern - Android nähme eine anders
unterschriebene Fassung nicht an, und ein untergeschobenes Paket fiele auf.

Ebenso kommt die Zusatz-App für SMS (``rimperio-sms-<Version>.apk``).
Sie muss unterschrieben sein wie die Verwaltungs-App: Nur dann reden beide
miteinander. Fehlt sie, fehlen bloß die SMS.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Setting
from . import apk

NAME = "RIMPERIO-MDM"
PACKAGE = "de.phytech.rimperio.mdm"
COMPONENT = f"{PACKAGE}/.Admin"
REPO = os.getenv("RIMPERIO_APP_REPO", "Phydran6/RIMPERIO-App")
API = os.getenv("RIMPERIO_APP_API", "https://api.github.com").rstrip("/")
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data")) / "mdm" / "agent"
MAX_SIZE = 100 * 1024 * 1024
logger = logging.getLogger("rimperio.mdm.agentapk")
_lock = asyncio.Lock()


@dataclass(frozen=True)
class App:
    package: str
    title: str                                  # für die Oberflächen, mit „die“ davor
    asset: str                                  # Name im Release, dahinter Version und „.apk“
    setting: str


AGENT = App(PACKAGE, "Verwaltungs-App", "rimperio-mdm", "mdm_agent_apk")
SMS = App("de.phytech.rimperio.sms", "Zusatz-App für SMS", "rimperio-sms", "mdm_sms_apk")
APPS = {a.package: a for a in (AGENT, SMS)}


class AgentError(ValueError):
    """Klartext für die Oberfläche."""


async def _row(db: AsyncSession, app: App = AGENT) -> Optional[Setting]:
    return (await db.execute(select(Setting).where(Setting.key == app.setting))).scalar_one_or_none()


async def info(db: AsyncSession, app: App = AGENT) -> Dict[str, Any]:
    """{version, version_code, sha256, signer, size, at, source, error} - leer, wenn noch keine da ist."""
    row = await _row(db, app)
    value = dict(row.value or {}) if row else {}
    if value.get("sha256") and path(value) is None:
        value = {"error": value.get("error", "")}                    # Datei fehlt, z. B. nach dem Zurückspielen
    return value


async def public(db: AsyncSession) -> Dict[str, Any]:
    """Für die Oberflächen: die Verwaltungs-App, darin unter ``sms`` die Zusatz-App."""
    return {**await info(db), "sms": await info(db, SMS)}


async def offer(db: AsyncSession, app: App) -> Optional[Dict[str, Any]]:
    """Teil des Soll-Zustands: Was das Gerät braucht, um sie zu laden und zu prüfen."""
    value = await info(db, app)
    return {k: value[k] for k in ("version", "version_code", "sha256", "size")} if value.get("sha256") else None


def path(value: Dict[str, Any]) -> Optional[Path]:
    digest = str(value.get("sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    file = DATA_DIR / f"{digest}.apk"
    return file if file.is_file() else None


def checksum(value: Dict[str, Any]) -> str:
    """Unterschrift, wie sie im QR-Code stehen muss."""
    return base64.urlsafe_b64encode(bytes.fromhex(value["signer"])).rstrip(b"=").decode()


async def _save(db: AsyncSession, app: App, value: Dict[str, Any]) -> None:
    row = await _row(db, app)
    if row is None:
        db.add(Setting(key=app.setting, value=value, description=f"Mobilgeräte: {app.title} (Android)"))
    else:
        row.value = value
    await db.commit()


def _now() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


async def _store(db: AsyncSession, chunks: AsyncIterator[bytes], source: str, *, only: Optional[App] = None, sha256: str = "",
                 replace_signer: bool = False) -> Dict[str, Any]:
    """Prüfen und ablegen. Welche der beiden Apps es ist, steht im Paket selbst; ``only``: Es darf nur diese sein."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp, digest, size = DATA_DIR / f".upload-{os.urandom(6).hex()}", hashlib.sha256(), 0
    try:
        with temp.open("wb") as handle:
            async for block in chunks:
                size += len(block)
                if size > MAX_SIZE:
                    raise AgentError(f"Die Datei ist zu groß für die {(only or AGENT).title}.")
                digest.update(block)
                handle.write(block)
        if sha256 and digest.hexdigest() != sha256:
            raise AgentError("Die Prüfsumme der geladenen Datei stimmt nicht.")
        try:
            data = await asyncio.to_thread(apk.read, temp)
        except apk.ApkError as exc:
            raise AgentError(str(exc)) from exc
        app = APPS.get(data["identifier"])
        if app is None or only not in (None, app):
            raise AgentError(f"Das ist nicht die {(only or AGENT).title}, sondern „{data['name'] or data['identifier']}“.")
        row = await _row(db)
        known = str(((row.value if row else {}) or {}).get("signer") or "")
        if app is SMS and known != data["signer"]:
            raise AgentError("Die Zusatz-App ist anders unterschrieben als die Verwaltungs-App, so arbeiten beide nicht zusammen." if known
                             else "Bitte zuerst die Verwaltungs-App hinterlegen.")
        if app is AGENT and known and known != data["signer"] and not replace_signer:
            raise AgentError("Die Datei ist anders unterschrieben als die bisherige. Registrierte Geräte könnten sie "
                             "nicht installieren.")
        temp.replace(DATA_DIR / f"{digest.hexdigest()}.apk")
    finally:
        temp.unlink(missing_ok=True)
    value = {"version": data["version"], "version_code": int(data["version_code"]), "sha256": digest.hexdigest(),
             "signer": data["signer"], "size": size, "min_sdk": data["min_sdk"], "source": source, "error": "",
             "at": _now(), "checked": _now()}
    await _save(db, app, value)
    current = {str((await info(db, a)).get("sha256") or "") for a in APPS.values()}
    for file in DATA_DIR.glob("*.apk"):
        if file.stem not in current:
            file.unlink(missing_ok=True)
    return {**value, "title": app.title}


async def upload(db: AsyncSession, chunks: AsyncIterator[bytes], *, replace_signer: bool = False) -> Dict[str, Any]:
    """Eine der beiden Apps von Hand hinterlegen. Rückgabe: ihre Angaben und wie sie heißt (``title``)."""
    async with _lock:
        return await _store(db, chunks, "upload", replace_signer=replace_signer)


async def _fetch(db: AsyncSession, client: httpx.AsyncClient, assets: List[Dict[str, Any]], app: App) -> Dict[str, Any]:
    # Beide Apps haben eigene Releases und hängen zusätzlich an denen der Haupt-App. Es zählt die höchste Version,
    # nicht das jüngste Release; bei gleicher Version die erste Datei.
    name = re.compile(rf"^{app.asset}-(\d+)\.(\d+)\.(\d+)\.apk$")
    found = [(tuple(map(int, m.groups())), a) for a in assets if (m := name.match(str(a.get("name") or "")))]
    if not found:
        raise AgentError(f"Es gibt noch keine veröffentlichte {app.title}.")
    asset = max(found, key=lambda f: f[0])[1]
    digest = str(asset.get("digest") or "").removeprefix("sha256:")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise AgentError(f"GitHub nennt keine Prüfsumme zur {app.title}.")
    have = await info(db, app)
    if have.get("sha256") == digest:
        have["checked"], have["error"] = _now(), ""
        await _save(db, app, have)
        return have
    async with client.stream("GET", asset["browser_download_url"]) as stream:
        stream.raise_for_status()
        return await _store(db, stream.aiter_bytes(), "github", only=app, sha256=digest)


async def _addon(db: AsyncSession, client: httpx.AsyncClient, assets: List[Dict[str, Any]]) -> None:
    """Die Zusatz-App. Klappt es nicht, stört das sonst niemanden - der Grund steht unter „Einrichtung“."""
    try:
        await _fetch(db, client, assets, SMS)
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        text = str(exc) if isinstance(exc, AgentError) else f"GitHub ist nicht erreichbar ({type(exc).__name__})."
        logger.warning("%s: %s", SMS.title, text)
        row = await _row(db, SMS)
        await _save(db, SMS, {**(dict(row.value or {}) if row else {}), "error": text, "checked": _now()})


async def refresh(db: AsyncSession) -> Dict[str, Any]:
    """Neueste Fassungen von GitHub holen. Klappt es nicht, bleibt die vorhandene - mit dem Grund dabei."""
    async with _lock:
        have = await info(db)
        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
                answer = await client.get(f"{API}/repos/{REPO}/releases", params={"per_page": 100},
                                          headers={"Accept": "application/vnd.github+json"})
                answer.raise_for_status()
                assets = [a for r in answer.json() if not r.get("draft") and not r.get("prerelease") for a in r.get("assets") or []]
                value = await _fetch(db, client, assets, AGENT)
                await _addon(db, client, assets)
                return value
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            text = str(exc) if isinstance(exc, AgentError) else f"GitHub ist nicht erreichbar ({type(exc).__name__})."
            logger.warning("Verwaltungs-App für Android: %s", text)
            row = await _row(db)
            await _save(db, AGENT, {**(dict(row.value or {}) if row else {}), "error": text, "checked": _now()})
            if isinstance(exc, AgentError) and not have.get("sha256"):
                raise
            if not have.get("sha256"):
                raise AgentError(text) from exc
            return {**have, "error": text}


async def ensure(db: AsyncSession) -> Dict[str, Any]:
    """Für neue Einladungen: vorhandene Fassung oder jetzt holen. Wirft AgentError."""
    value = await info(db)
    return value if value.get("sha256") else await refresh(db)
