# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.10.00.00
# Beschreibung: RIMPERIO - Geheimnisse des MDM: OpenBao, sonst secretbox
# ==============================================================================
"""
Schlüssel der Zertifizierungsstelle, Push-Schlüssel, Token von Apple, Codes der
Geräte und Kennwörter aus Richtlinien liegen hier - nie in den Fachtabellen und
nie in einer API-Antwort.

Mit OpenBao steht der Inhalt unter ``rimperio/mdm/<name>``, sonst mit secretbox
verschlüsselt in ``mdm_secrets``. Vaultwarden ist absichtlich kein Ort dafür:
ist der Tresor gesperrt, könnte RIMPERIO kein iPhone mehr sperren.

Geht der Schlüssel der Zertifizierungsstelle oder des Push-Zertifikats
verloren, müssen ALLE iPhones neu registriert werden. Deshalb nimmt die
Sicherung (Bereich „Mobilgeräte“) die Inhalte mit - siehe app/backupsecrets.py.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, Iterable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import bao, secretbox, tenancy
from ..models import MdmSecret

logger = logging.getLogger("rimperio.mdm.store")

BAO_PREFIX = "mdm/"


class StoreError(RuntimeError):
    """Ein Geheimnis ist gerade nicht lesbar (OpenBao versiegelt, Schlüssel falsch)."""


async def _row(db: AsyncSession, name: str) -> Optional[MdmSecret]:
    # Namen vergibt nur der Server selbst; der Mandant ist vorher geprüft.
    return (await db.execute(select(MdmSecret).where(MdmSecret.name == name)
                             .execution_options(**tenancy.ALL_TENANTS))).scalar_one_or_none()


async def write(row: MdmSecret, value: str) -> None:
    """Inhalt an seinen Ort legen (OpenBao, wenn erreichbar)."""
    if await bao.usable():
        try:
            await bao.kv_put(BAO_PREFIX + row.name, {"value": value})
            row.backend, row.value = "openbao", ""
            return
        except bao.BaoError as exc:
            logger.warning("%s: OpenBao nimmt nichts an (%s) - verschlüsselt in der Datenbank", row.name, exc)
    try:
        row.backend, row.value = "local", secretbox.encrypt(value)
    except secretbox.SecretBoxError as exc:
        raise StoreError(f"Geheimnis lässt sich nicht verschlüsseln: {exc}") from exc


async def read(row: MdmSecret) -> str:
    if row.backend == "openbao":
        try:
            data = await bao.kv_get(BAO_PREFIX + row.name)
        except bao.BaoError as exc:
            raise StoreError(f"OpenBao ist gerade nicht lesbar: {exc}") from exc
        if data is None:
            raise StoreError(f"Geheimnis {row.name} fehlt in OpenBao")
        return str(data.get("value") or "")
    try:
        return secretbox.decrypt(row.value or "")
    except secretbox.SecretBoxError as exc:
        raise StoreError(f"Geheimnis {row.name} ist nicht entschlüsselbar: {exc}") from exc


async def put(db: AsyncSession, name: str, value: str, tenant_id: Optional[int] = None) -> None:
    """Speichern (ohne commit). Leerer Wert löscht."""
    if not value:
        await delete(db, name)
        return
    row = await _row(db, name)
    if row is None:
        row = MdmSecret(name=name, tenant_id=tenant_id)
        db.add(row)
    await write(row, value)
    row.updated_at = datetime.utcnow()
    await db.flush()


async def get(db: AsyncSession, name: str) -> Optional[str]:
    """Klartext oder None. StoreError, wenn der Ort gerade nicht antwortet."""
    row = await _row(db, name)
    return None if row is None else await read(row)


async def has(db: AsyncSession, name: str) -> bool:
    return await _row(db, name) is not None


async def put_json(db: AsyncSession, name: str, value: Dict[str, Any], tenant_id: Optional[int] = None) -> None:
    await put(db, name, json.dumps(value, ensure_ascii=False) if value else "", tenant_id)


async def get_json(db: AsyncSession, name: str) -> Dict[str, Any]:
    raw = await get(db, name)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


async def update_json(db: AsyncSession, name: str, tenant_id: Optional[int] = None, **values: Any) -> None:
    """Einzelne Felder ändern (None entfernt das Feld)."""
    data = await get_json(db, name)
    for key, value in values.items():
        if value is None:
            data.pop(key, None)
        else:
            data[key] = value
    await put_json(db, name, data, tenant_id)


async def delete(db: AsyncSession, name: str) -> None:
    row = await _row(db, name)
    if row is None:
        return
    if row.backend == "openbao":
        try:
            await bao.kv_delete(BAO_PREFIX + name)
        except bao.BaoError as exc:
            logger.warning("%s: nicht aus OpenBao gelöscht: %s", name, exc)
    await db.delete(row)
    await db.flush()


async def migrate(db: AsyncSession) -> int:
    """Nach OpenBao umziehen, sobald es offen ist (und Altschlüssel erneuern)."""
    moved = 0
    to_bao = await bao.usable()
    rows = (await db.execute(select(MdmSecret).where(MdmSecret.backend == "local")
                             .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    for row in rows:
        try:
            if not to_bao and not secretbox.needs_rewrap(row.value):
                continue
            await write(row, await read(row))
            moved += 1
        except (StoreError, secretbox.SecretBoxError) as exc:
            logger.error("Umzug übersprungen: %s", exc)
    if moved:
        await db.commit()
        logger.info("MDM: %s Geheimnis(se) %s", moved, "nach OpenBao umgezogen" if to_bao else "neu verschlüsselt")
    return moved


# -----------------------------------------------------------------------------
# Sicherung (app/backupsecrets.py): Inhalte wandern in den verschlüsselten Payload
# -----------------------------------------------------------------------------
async def export_all(rows: Iterable[MdmSecret]) -> tuple[Dict[str, str], list[str]]:
    out: Dict[str, str] = {}
    unreadable: list[str] = []
    for row in rows:
        try:
            out[row.name] = await read(row)
        except StoreError as exc:
            unreadable.append(f"Mobilgeräte {row.name}: {exc}")
    return out, unreadable


async def import_all(rows: Iterable[MdmSecret], data: Dict[str, str], mode: str) -> list[str]:
    """Zurückspielen: mit dem Schlüssel DIESES Servers neu ablegen."""
    done: list[str] = []
    for row in rows:
        if row.name not in data:
            continue
        if mode == "merge":
            try:
                if await read(row):
                    continue
            except StoreError:
                pass
        await write(row, str(data[row.name]))
        done.append(row.name)
    return done
