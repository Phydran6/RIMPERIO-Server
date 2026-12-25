# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.08.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Geheimnisse aus OpenBao in der Sicherung (ab 0.56):
#               mitnehmen beim Sichern, zurücklegen beim Zurückspielen - in
#               OpenBao oder, ohne OpenBao, verschlüsselt in der Datenbank
# ==============================================================================
"""
Seit 0.52 stehen Geheimnisse nicht mehr in der Datenbank, sondern in OpenBao:
In ``settings`` steht an ihrer Stelle ``@openbao`` (Inhalt unter
``rimperio/config/<schlüssel>``), Zugänge in ``stored_secrets`` haben
``backend = 'openbao'`` (Inhalt unter ``rimperio/secrets/<id>``). Eine
Sicherung nur der Tabellen trüge also bloß die Verweise - auf einem neuen
Server zeigten sie ins Leere.

Darum legt die Sicherung den Inhalt mit in den Payload (der ist immer
verschlüsselt, siehe app/backup.py):

* ``openbao/settings.json``    ``{"<schlüssel>": {feld: wert}}`` (Bereich settings)
* ``openbao/nas_backup.json``  ``{"<id>": {...Zugang...}}``      (Bereich nas_backup)

Beim Zurückspielen kommen die Inhalte über die üblichen Wege zurück
(``secretstore.hide`` bzw. ``vault._store``): nach OpenBao, wenn es erreichbar
ist, sonst verschlüsselt in die Datenbank (secretbox) - so geht das auch auf
einem Server ohne OpenBao (Cluster). Im Modus *merge* bleibt, was in OpenBao
schon liegt. Was danach noch auf einen fehlenden Eintrag zeigt (Sicherung von
0.52 bis 0.55, ohne diese Dateien), wird gemeldet statt verschwiegen.

Nicht dabei: das JWT-Geheimnis (``config/jwt``) - es gehört zum Server - und
die Einrichtung von OpenBao selbst (PKI, SSH-CA, Datenbank-Engine). Die legt
der Host-Helfer auf jedem Server neu an.
"""
from __future__ import annotations

import copy
import logging
from typing import Any, Dict, Iterable, List, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import bao, secretstore

logger = logging.getLogger("rimperio.backupsecrets")

SCOPES = ("settings", "nas_backup", "mdm")


def entry(scope: str) -> str:
    return f"openbao/{scope}.json"


def _marked(key: str, value: Any) -> List[str]:
    """Felder einer Einstellung, die auf OpenBao verweisen."""
    if not isinstance(value, dict):
        return []
    return [n for n in secretstore.names(key, value)
            if secretstore.kind(secretstore._get(value, n)) == "openbao"]


# -----------------------------------------------------------------------------
# Sichern
# -----------------------------------------------------------------------------
async def export_settings(rows: Iterable[Any]) -> Tuple[Dict[str, Dict[str, str]], List[str]]:
    """Einstellungen mit ``@openbao`` -> {schlüssel: {feld: wert}}, dazu Unlesbares."""
    out: Dict[str, Dict[str, str]] = {}
    unreadable: List[str] = []
    for row in rows:
        fields = _marked(row.key, row.value)
        if not fields:
            continue
        try:
            kv = await bao.kv_get(secretstore.KV_PREFIX + row.key)
        except bao.BaoError as exc:
            unreadable.append(f"Einstellung {row.key}: {exc}")
            continue
        if kv is None:
            unreadable.append(f"Einstellung {row.key}: fehlt in OpenBao")
            continue
        out[row.key] = {n: str(kv.get(n) or "") for n in fields}
    return out, unreadable


async def export_secrets(rows: Iterable[Any]) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Zugänge in OpenBao -> {id: Inhalt}, dazu Unlesbares."""
    out: Dict[str, Dict[str, Any]] = {}
    unreadable: List[str] = []
    for row in rows:
        if row.backend != "openbao":
            continue
        try:
            kv = await bao.kv_get(f"secrets/{row.id}")
        except bao.BaoError as exc:
            unreadable.append(f"Zugang #{row.id} {row.name}: {exc}")
            continue
        if kv is None:
            unreadable.append(f"Zugang #{row.id} {row.name}: fehlt in OpenBao")
            continue
        out[str(row.id)] = kv
    return out, unreadable


async def collect(session: AsyncSession, scope: str) -> Tuple[Dict[str, Any], List[str]]:
    """Inhalte eines Bereichs aus OpenBao ({} ohne OpenBao oder ohne Verweise)."""
    from .models import Setting, StoredSecret
    if scope == "settings":
        rows = (await session.execute(select(Setting).where(Setting.key.in_(list(secretstore.FIELDS))))).scalars().all()
        return await export_settings(rows)
    if scope == "nas_backup":
        rows = (await session.execute(select(StoredSecret).where(StoredSecret.backend == "openbao"))).scalars().all()
        return await export_secrets(rows)
    if scope == "mdm":
        from .mdm import store
        from .models import MdmSecret
        rows = (await session.execute(select(MdmSecret).where(MdmSecret.backend == "openbao"))).scalars().all()
        return await store.export_all(rows)
    return {}, []


# -----------------------------------------------------------------------------
# Zurückspielen
# -----------------------------------------------------------------------------
async def _present(path: str) -> bool:
    """Liegt unter rimperio/<path> schon etwas? (Unlesbar zählt als vorhanden.)"""
    try:
        return await bao.kv_get(path) is not None
    except bao.BaoError:
        return True


async def import_settings(rows: Iterable[Any], data: Dict[str, Dict[str, str]], mode: str) -> List[str]:
    """Inhalte zurück in die Einstellungen (Zeilen werden geändert). Gibt die Schlüssel zurück."""
    done: List[str] = []
    for row in rows:
        values = data.get(row.key)
        fields = _marked(row.key, row.value)
        if not isinstance(values, dict) or not fields:
            continue
        if mode == "merge" and await _present(secretstore.KV_PREFIX + row.key):
            continue
        clear = await secretstore.reveal(row.key, row.value)
        for n in fields:
            if n in values:
                secretstore._set(clear, n, str(values[n] or ""))
        row.value = await secretstore.hide(row.key, clear)
        done.append(row.key)
    return done


async def import_secrets(session: Any, rows: Iterable[Any], data: Dict[str, Dict[str, Any]], mode: str) -> List[int]:
    """Inhalte zurück zu den Zugängen (OpenBao oder secretbox). Gibt die IDs zurück."""
    from . import vault
    done: List[int] = []
    for row in rows:
        content = data.get(str(row.id))
        if row.backend != "openbao" or not isinstance(content, dict):
            continue
        if mode == "merge" and await _present(f"secrets/{row.id}"):
            continue
        await vault._store(session, row, copy.deepcopy(content))
        done.append(row.id)
    return done


async def apply(session: AsyncSession, scope: str, data: Dict[str, Any], mode: str) -> int:
    from .models import Setting, StoredSecret
    if scope == "settings":
        rows = (await session.execute(select(Setting).where(Setting.key.in_(list(data))))).scalars().all()
        done = await import_settings(rows, data, mode)
    elif scope == "nas_backup":
        ids = [int(k) for k in data if str(k).isdigit()]
        rows = (await session.execute(select(StoredSecret).where(StoredSecret.id.in_(ids)))).scalars().all() \
            if ids else []
        done = await import_secrets(session, rows, data, mode)
    elif scope == "mdm":
        from .mdm import store
        from .models import MdmSecret
        rows = (await session.execute(select(MdmSecret).where(MdmSecret.name.in_(list(data))))).scalars().all()
        done = await store.import_all(rows, data, mode)
    else:
        return 0
    return len(done)


async def dangling_settings(rows: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for row in rows:
        if not _marked(row.key, row.value):
            continue
        try:
            if await bao.kv_get(secretstore.KV_PREFIX + row.key) is None:
                out.append(f"Einstellung {row.key}")
        except bao.BaoError:
            out.append(f"Einstellung {row.key} (OpenBao nicht erreichbar)")
    return out


async def dangling_secrets(rows: Iterable[Any]) -> List[str]:
    out: List[str] = []
    for row in rows:
        if row.backend != "openbao":
            continue
        try:
            if await bao.kv_get(f"secrets/{row.id}") is None:
                out.append(f"Zugang #{row.id} {row.name}")
        except bao.BaoError:
            out.append(f"Zugang #{row.id} {row.name} (OpenBao nicht erreichbar)")
    return out


async def dangling(session: AsyncSession, scopes: Iterable[str]) -> List[str]:
    """Verweise auf OpenBao, hinter denen nichts liegt (nach dem Zurückspielen)."""
    from .models import Setting, StoredSecret
    out: List[str] = []
    scopes = list(scopes)
    if "settings" in scopes:
        rows = (await session.execute(select(Setting).where(Setting.key.in_(list(secretstore.FIELDS))))).scalars().all()
        out += await dangling_settings(rows)
    if "nas_backup" in scopes:
        rows = (await session.execute(select(StoredSecret).where(StoredSecret.backend == "openbao"))).scalars().all()
        out += await dangling_secrets(rows)
    if "mdm" in scopes:
        from .mdm import store
        from .models import MdmSecret
        rows = (await session.execute(select(MdmSecret).where(MdmSecret.backend == "openbao"))).scalars().all()
        out += (await store.export_all(rows))[1]
    return out
