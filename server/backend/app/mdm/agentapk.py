# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.29.12.00.00
# Beschreibung: RIMPERIO - Verwaltungs-App für Android: holen, prüfen, bereithalten
# ==============================================================================
"""
Handys laden die Verwaltungs-App vom eigenen Server, nicht aus dem Internet:
beim ersten Einrichten (QR-Code) kennt das Gerät nur die Adresse im Code, und
spätere Fassungen verteilt die Verwaltung selbst.

Woher der Server sie hat: aus den Releases von Phydran6/RIMPERIO-App auf GitHub
(``rimperio-mdm-<Version>.apk``, höchste Version), geprüft über die Prüfsumme, die GitHub zum
Anhang nennt, und über die Unterschrift. Ohne Internet lädt man die Datei
unter „Einrichtung“ von Hand hoch.

Nimmt der Server nur unterschriebene Releases (docs/security/release-signing.md),
zaehlen nur Releases ``mdm-v<Version>``, deren Manifest der Besitzer
unterschrieben hat.

Die Unterschrift darf sich nie ändern - Android nähme eine anders
unterschriebene Fassung nicht an, und ein untergeschobenes Paket fiele auf.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import releasetrust
from ..models import Setting
from . import apk

NAME = "MDM RIMPERIO"
PACKAGE = "de.phytech.rimperio.mdm"
COMPONENT = f"{PACKAGE}/.Admin"
SETTING = "mdm_agent_apk"
REPO = os.getenv("RIMPERIO_APP_REPO", "Phydran6/RIMPERIO-App")
API = os.getenv("RIMPERIO_APP_API", "https://api.github.com").rstrip("/")
DATA_DIR = Path(os.getenv("RIMPERIO_DATA_DIR", "/app/data")) / "mdm" / "agent"
MAX_SIZE = 100 * 1024 * 1024
ASSET = re.compile(r"^rimperio-mdm-(\d+)\.(\d+)\.(\d+)\.apk$")
logger = logging.getLogger("rimperio.mdm.agentapk")
_lock = asyncio.Lock()


class AgentError(ValueError):
    """Klartext für die Oberfläche."""


async def _row(db: AsyncSession) -> Optional[Setting]:
    return (await db.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()


async def info(db: AsyncSession) -> Dict[str, Any]:
    """{version, version_code, sha256, signer, size, at, source, error} - leer, wenn noch keine da ist."""
    row = await _row(db)
    value = dict(row.value or {}) if row else {}
    if value.get("sha256") and path(value) is None:
        value = {"error": value.get("error", "")}                    # Datei fehlt, z. B. nach dem Zurückspielen
    return value


def path(value: Dict[str, Any]) -> Optional[Path]:
    digest = str(value.get("sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    file = DATA_DIR / f"{digest}.apk"
    return file if file.is_file() else None


def checksum(value: Dict[str, Any]) -> str:
    """Unterschrift, wie sie im QR-Code stehen muss."""
    return base64.urlsafe_b64encode(bytes.fromhex(value["signer"])).rstrip(b"=").decode()


async def _save(db: AsyncSession, value: Dict[str, Any]) -> None:
    row = await _row(db)
    if row is None:
        db.add(Setting(key=SETTING, value=value, description="Mobilgeräte: Verwaltungs-App für Android"))
    else:
        row.value = value
    await db.commit()


async def _store(db: AsyncSession, chunks: AsyncIterator[bytes], source: str, *, sha256: str = "",
                 replace_signer: bool = False) -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp, digest, size = DATA_DIR / f".upload-{os.urandom(6).hex()}", hashlib.sha256(), 0
    try:
        with temp.open("wb") as handle:
            async for block in chunks:
                size += len(block)
                if size > MAX_SIZE:
                    raise AgentError("Die Datei ist zu groß für die Verwaltungs-App.")
                digest.update(block)
                handle.write(block)
        if sha256 and digest.hexdigest() != sha256:
            raise AgentError("Die Prüfsumme der geladenen Datei stimmt nicht.")
        try:
            data = await asyncio.to_thread(apk.read, temp)
        except apk.ApkError as exc:
            raise AgentError(str(exc)) from exc
        if data["identifier"] != PACKAGE:
            raise AgentError(f"Das ist nicht die Verwaltungs-App, sondern „{data['name'] or data['identifier']}“.")
        row = await _row(db)
        known = str(((row.value if row else {}) or {}).get("signer") or "")
        if known and known != data["signer"] and not replace_signer:
            raise AgentError("Die Datei ist anders unterschrieben als die bisherige. Registrierte Geräte könnten sie "
                             "nicht installieren.")
        temp.replace(DATA_DIR / f"{digest.hexdigest()}.apk")
    finally:
        temp.unlink(missing_ok=True)
    value = {"version": data["version"], "version_code": int(data["version_code"]), "sha256": digest.hexdigest(),
             "signer": data["signer"], "size": size, "min_sdk": data["min_sdk"], "source": source, "error": "",
             "at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
             "checked": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")}
    await _save(db, value)
    for file in DATA_DIR.glob("*.apk"):
        if file.stem != value["sha256"]:
            file.unlink(missing_ok=True)
    return value


async def upload(db: AsyncSession, chunks: AsyncIterator[bytes], *, replace_signer: bool = False) -> Dict[str, Any]:
    async with _lock:
        return await _store(db, chunks, "upload", replace_signer=replace_signer)


def _version(value: Dict[str, Any]) -> tuple:
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(value.get("version") or ""))
    return tuple(map(int, m.groups())) if m else (0, 0, 0)


async def _signed(client: httpx.AsyncClient, releases: list) -> tuple:
    """(Anhang, Pruefsumme) der hoechsten Fassung mit gueltiger Unterschrift oder Freigabe. Wirft AgentError."""
    found, st = [], await releasetrust.state()
    for release in releases:
        assets = {str(a.get("name") or ""): a for a in release.get("assets") or []}
        m = re.fullmatch(r"mdm-v(\d+)\.(\d+)\.(\d+)", str(release.get("tag_name") or ""))
        if m and not release.get("draft") and releasetrust.accepted(st, "rimperio-mdm", ".".join(m.groups()), release.get("assets")):
            found.append((tuple(map(int, m.groups())), assets))
    reason = "Noch keine Fassung der Verwaltungs-App ist freigegeben (RIMPERIO-Server → Updates)."
    for version, assets in sorted(found, key=lambda f: f[0], reverse=True)[:5]:
        name = "rimperio-mdm-{}.{}.{}.apk".format(*version)
        manifest = st["approved"].get(("rimperio-mdm", name[13:-4]))     # mit Passkey, vom Host geprueft
        if manifest is None:
            texts = []
            for part in (releasetrust.MANIFEST, releasetrust.SIGNATURE):
                answer = await client.get(assets[part]["browser_download_url"])
                answer.raise_for_status()
                texts.append(answer.text)
            try:
                manifest = await releasetrust.verify(*texts)
            except releasetrust.TrustError as exc:
                reason = f"{name}: {exc}"
                continue
        if (manifest.get("product"), manifest.get("version")) != ("rimperio-mdm", name[13:-4]) or \
                name not in manifest["files"] or name not in assets:
            reason = f"{name}: Das unterschriebene Manifest gehört zu etwas anderem."
            continue
        return assets[name], manifest["files"][name]
    raise AgentError(reason)


async def refresh(db: AsyncSession) -> Dict[str, Any]:
    """Neueste Fassung von GitHub holen. Klappt es nicht, bleibt die vorhandene - mit dem Grund dabei."""
    async with _lock:
        have = await info(db)
        try:
            async with httpx.AsyncClient(timeout=60, follow_redirects=True) as client:
                answer = await client.get(f"{API}/repos/{REPO}/releases", params={"per_page": 100},
                                          headers={"Accept": "application/vnd.github+json"})
                answer.raise_for_status()
                # Die App hat eigene Releases und hängt zusätzlich an denen der Haupt-App. Es zählt die höchste Version,
                # nicht das jüngste Release; bei gleicher Version die erste Datei.
                found = [(tuple(map(int, m.groups())), a) for r in answer.json() if not r.get("draft") and not r.get("prerelease")
                         for a in r.get("assets") or [] if (m := ASSET.match(str(a.get("name") or "")))]
                if not found:
                    raise AgentError("Es gibt noch keine veröffentlichte Verwaltungs-App.")
                asset = max(found, key=lambda f: f[0])[1]
                digest = str(asset.get("digest") or "").removeprefix("sha256:")
                if await releasetrust.enforced():
                    asset, digest = await _signed(client, answer.json())
                    if tuple(map(int, ASSET.match(asset["name"]).groups())) < _version(have):
                        raise AgentError("Die neueste unterschriebene Verwaltungs-App ist älter als die vorhandene.")
                if not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise AgentError("GitHub nennt keine Prüfsumme zur Verwaltungs-App.")
                if have.get("sha256") == digest:
                    have["checked"], have["error"] = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), ""
                    await _save(db, have)
                    return have
                async with client.stream("GET", asset["browser_download_url"]) as stream:
                    stream.raise_for_status()
                    return await _store(db, stream.aiter_bytes(), "github", sha256=digest)
        except (httpx.HTTPError, ValueError, KeyError, releasetrust.TrustError) as exc:
            text = str(exc) if isinstance(exc, (AgentError, releasetrust.TrustError)) else f"GitHub ist nicht erreichbar ({type(exc).__name__})."
            logger.warning("Verwaltungs-App für Android: %s", text)
            row = await _row(db)
            await _save(db, {**(dict(row.value or {}) if row else {}), "error": text,
                             "checked": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})
            if isinstance(exc, AgentError) and not have.get("sha256"):
                raise
            if not have.get("sha256"):
                raise AgentError(text) from exc
            return {**have, "error": text}


async def ensure(db: AsyncSession) -> Dict[str, Any]:
    """Für neue Einladungen: vorhandene Fassung oder jetzt holen. Wirft AgentError."""
    value = await info(db)
    return value if value.get("sha256") else await refresh(db)
