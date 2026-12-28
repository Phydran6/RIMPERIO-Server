# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.09.00.00
# Beschreibung: RIMPERIO - unterschriebene Adressen für Dateien, die ein Gerät holt
# ==============================================================================
"""
iPhones laden App-Dateien, Manifeste und Zugangsdaten ohne Anmeldung - die
Adresse selbst ist der Schlüssel. Sie trägt darum eine Prüfsumme, die nur
RIMPERIO rechnen kann, und nennt genau ein Gerät und genau einen Inhalt.

Gleicher Inhalt ergibt gleiche Adresse: die deklarative Verwaltung erkennt
Änderungen an der Beschreibung, und eine jedes Mal andere Adresse sähe für das
Gerät jedes Mal nach einer Änderung aus.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import secrets
import time
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmOrg
from . import org as orgs
from . import store

_keys: Dict[int, bytes] = {}


async def _key(db: AsyncSession, org: MdmOrg) -> bytes:
    known = _keys.get(org.id)
    if known:
        return known
    raw = await store.get(db, f"org/{org.id}/links")
    if not raw:
        raw = secrets.token_hex(32)
        await store.put(db, f"org/{org.id}/links", raw, org.tenant_id)
        await db.commit()
    _keys[org.id] = bytes.fromhex(raw)
    return _keys[org.id]


def forget() -> None:
    _keys.clear()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


async def make(db: AsyncSession, org: MdmOrg, kind: str, data: Dict[str, Any], ttl: Optional[int] = None) -> str:
    body = {"o": org.id, "k": kind, **data}
    if ttl:
        body["exp"] = int(time.time()) + ttl
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    mac = hmac.new(await _key(db, org), raw, hashlib.sha256).digest()[:20]
    return f"{_b64(raw)}.{_b64(mac)}"


async def read(db: AsyncSession, kind: str, token: str) -> Optional[Tuple[MdmOrg, Dict[str, Any]]]:
    """(Organisation, Angaben) - oder None, wenn etwas nicht stimmt."""
    try:
        body, _, mac = (token or "").partition(".")
        raw, given = _unb64(body), _unb64(mac)
        data = json.loads(raw)
        org_id = int(data["o"])
    except (ValueError, KeyError, TypeError):
        return None
    from sqlalchemy import select
    from .. import tenancy
    org = (await db.execute(select(MdmOrg).where(MdmOrg.id == org_id)
                            .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()
    if org is None or data.get("k") != kind:
        return None
    wanted = hmac.new(await _key(db, org), raw, hashlib.sha256).digest()[:20]
    if not hmac.compare_digest(wanted, given) or (data.get("exp") and data["exp"] < time.time()):
        return None
    return org, data


def url(org: MdmOrg, path: str) -> str:
    return orgs.server_url(org) + path


def qr(text: str) -> str:
    """QR-Code als Bildadresse (data:…) für Oberfläche, App und Einladungsseite."""
    import qrcode
    buffer = io.BytesIO()
    # Lange Inhalte (Einrichtung von Android) mit wenig Reserve - sonst werden die Punkte zu klein für die Kamera.
    level = qrcode.constants.ERROR_CORRECT_L if len(text) > 300 else qrcode.constants.ERROR_CORRECT_M
    qrcode.make(text, box_size=6, border=2, error_correction=level).save(buffer)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()
