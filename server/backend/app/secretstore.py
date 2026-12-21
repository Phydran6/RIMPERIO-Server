# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.21.19.45.00
# Beschreibung: RIMPERIO - Geheimnisse in Einstellungen (SMTP-Passwort,
#               API-Schluessel, Client-Secrets ...) nicht in der Datenbank:
#               in OpenBao, sonst verschluesselt (secretbox)
# ==============================================================================
"""
Viele Einstellungen tragen ein Geheimnis: das SMTP-Passwort, das Client-Secret
fuer Single Sign-on, den API-Schluessel der KI ... Bis 0.50 stand das im
Klartext in der Tabelle ``settings``. Jetzt:

* **OpenBao** (Standard): alle Geheimnisse einer Einstellung liegen zusammen
  unter ``rimperio/config/<schluessel>``; in der Datenbank steht an ihrer
  Stelle nur ``@openbao``.
* **secretbox** (Rueckfall, solange OpenBao nicht erreichbar ist, und im
  Cluster bis Stufe 4d): ``sb1:...`` - AES-256-GCM mit dem Schluessel
  ausserhalb der Datenbank.

``reveal`` macht aus einer gespeicherten Einstellung wieder Klartext (beim
Laden), ``hide`` das Gegenteil (vor dem Speichern). ``migrate`` zieht beim
Start alles nach: Klartext wird verschluesselt, secretbox wandert nach
OpenBao, sobald es geht.

Felder in verschachtelten Einstellungen werden mit Punkt benannt
(``channels.telegram.bot_token``), Eintraege einer Liste ueber ihre ``id``:
``connections[*].api_key`` steht fuer ``connections[k1a2b3c4].api_key`` je
Eintrag (weitere KIs).
"""

from __future__ import annotations

import copy
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import bao, secretbox

logger = logging.getLogger("rimperio.secretstore")

MARK = "@openbao"
KV_PREFIX = "config/"
# Steht nach ``reveal`` im Feld, wenn das Geheimnis in OpenBao liegt, OpenBao
# aber gerade nicht antwortet. ``hide`` laesst solche Felder unangetastet -
# sonst wuerde ein Speichern waehrend eines Ausfalls das Geheimnis loeschen.
UNREADABLE = "[OpenBao nicht erreichbar]"

# Einstellung -> Felder mit Geheimnissen.
FIELDS: Dict[str, Tuple[str, ...]] = {
    "mail_config": ("smtp_password", "relay_password", "m365_client_secret"),
    "sso_config": ("client_secret",),
    "ai_config": ("api_key", "webhook_header",
                  "connections[*].api_key", "connections[*].webhook_header"),
    "ldap": ("bind_password",),
    "alert_config": ("channels.telegram.bot_token", "channels.webhook.secret"),
    "archiving": ("password",),
    "advisory_config": ("websearch.api_key",),
    "vault_config": ("master_password", "client_secret", "remember_token"),
}


class SecretStoreError(RuntimeError):
    """Ein Geheimnis liegt in OpenBao, aber OpenBao ist gerade nicht lesbar."""


_ITEM = re.compile(r"^(?P<list>[A-Za-z0-9_]+)\[(?P<id>[^\]]*)\]$")


def _item(cur: Any, part: str) -> Tuple[bool, Any]:
    """``connections[k1]`` -> (True, Eintrag mit id k1 | None); sonst (False, None)."""
    m = _ITEM.match(part)
    if not m:
        return False, None
    items = cur.get(m["list"]) if isinstance(cur, dict) else None
    if not isinstance(items, list):
        return True, None
    return True, next((e for e in items if isinstance(e, dict) and str(e.get("id")) == m["id"]), None)


def _get(cfg: dict, field: str) -> Any:
    cur: Any = cfg
    for part in field.split("."):
        is_item, entry = _item(cur, part)
        if is_item:
            cur = entry
            continue
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _set(cfg: dict, field: str, value: Any) -> None:
    parts = field.split(".")
    cur = cfg
    for part in parts[:-1]:
        is_item, entry = _item(cur, part)
        if is_item:
            if entry is None:
                return                      # Eintrag gibt es nicht (mehr) - nichts zu tun
            cur = entry
            continue
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = value


def names(key: str, cfg: Any) -> Tuple[str, ...]:
    """Die Felder mit Geheimnissen dieser Einstellung - Listen je Eintrag aufgeloest."""
    out: List[str] = []
    for pattern in FIELDS.get(key, ()):
        if "[*]" not in pattern:
            out.append(pattern)
            continue
        head, tail = pattern.split("[*]", 1)
        items = _get(cfg, head) if isinstance(cfg, dict) else None
        for entry in items if isinstance(items, list) else ():
            if isinstance(entry, dict) and entry.get("id"):
                out.append(f"{head}[{entry['id']}]{tail}")
    return tuple(out)


def kind(value: Any) -> str:
    """'' | 'openbao' | 'secretbox' | 'plain'"""
    if not value:
        return ""
    if value == MARK:
        return "openbao"
    if isinstance(value, str) and value.startswith(secretbox.PREFIX):
        return "secretbox"
    return "plain"


async def reveal(key: str, cfg: dict, fields: Optional[Iterable[str]] = None) -> dict:
    """Gespeicherte Einstellung -> Klartext (Kopie).

    Liegt ein Geheimnis in OpenBao und OpenBao antwortet nicht, bleibt das
    Feld leer und es gibt eine Warnung - wie bei gesperrtem Vaultwarden.
    """
    out = copy.deepcopy(cfg)
    fields = tuple(fields or names(key, out))
    kv: Optional[Dict[str, Any]] = None
    for name in fields:
        value = _get(out, name)
        k = kind(value)
        if k == "openbao":
            if kv is None:
                try:
                    kv = await bao.kv_get(KV_PREFIX + key) or {}
                except bao.BaoError as exc:
                    logger.warning("%s: Geheimnisse in OpenBao nicht lesbar: %s", key, exc)
                    kv = {"__unreadable__": True}
            _set(out, name, UNREADABLE if kv.get("__unreadable__") else str(kv.get(name) or ""))
        elif k == "secretbox":
            try:
                _set(out, name, secretbox.decrypt(value))
            except secretbox.SecretBoxError as exc:
                logger.warning("%s.%s nicht entschlüsselbar: %s", key, name, exc)
                _set(out, name, "")
    return out


async def hide(key: str, cfg: dict, fields: Optional[Iterable[str]] = None) -> dict:
    """Klartext-Einstellung -> was in die Datenbank darf (Kopie)."""
    out = copy.deepcopy(cfg)
    fields = tuple(fields or names(key, out))
    if not fields:
        return out
    values = {n: str(_get(out, n) or "") for n in fields}
    keep = {n for n, v in values.items() if v == UNREADABLE}
    if keep:
        # Diese Felder nicht anfassen: sie stehen weiter (nur) in OpenBao.
        for n in keep:
            _set(out, n, MARK)
        try:
            old = await bao.kv_get(KV_PREFIX + key) or {}
            values.update({n: str(old.get(n) or "") for n in keep})
            keep = set()
        except bao.BaoError:
            # Weiter nicht lesbar: nur die uebrigen Felder speichern.
            values = {n: v for n, v in values.items() if n not in keep}
            if not values:
                return out
            for n, v in values.items():
                try:
                    _set(out, n, secretbox.encrypt(v) if v else "")
                except secretbox.SecretBoxError:
                    _set(out, n, v)
            return out
    if await bao.usable():
        try:
            present = {n: v for n, v in values.items() if v}
            if present:
                await bao.kv_put(KV_PREFIX + key, present)
            else:
                await bao.kv_delete(KV_PREFIX + key)
            for n, v in values.items():
                _set(out, n, MARK if v else "")
            return out
        except bao.BaoError as exc:
            logger.warning("%s: OpenBao nimmt nichts an (%s) - vorerst verschlüsselt in der Datenbank", key, exc)
    for n, v in values.items():
        try:
            _set(out, n, secretbox.encrypt(v) if v else "")
        except secretbox.SecretBoxError as exc:
            # Ohne Schluessel ginge das Geheimnis verloren - dann lieber wie bisher.
            logger.error("%s.%s: weder OpenBao noch secretbox verfügbar (%s) - bleibt im Klartext", key, n, exc)
    return out


def seal_local(key: str, cfg: Optional[dict]) -> Optional[dict]:
    """Fuer Spiegel-Dateien (ohne OpenBao, synchron): Geheimnisse mit secretbox."""
    if not isinstance(cfg, dict):
        return cfg
    out = copy.deepcopy(cfg)
    for name in names(key, out):
        value = _get(out, name)
        if not value or kind(value) != "plain" or value == UNREADABLE:
            if value == UNREADABLE:
                _set(out, name, "")
            continue
        try:
            _set(out, name, secretbox.encrypt(value))
        except secretbox.SecretBoxError:
            _set(out, name, "")             # lieber leer als im Klartext auf der Platte
    return out


def open_local(key: str, cfg: Optional[dict]) -> Optional[dict]:
    """Gegenstueck zu seal_local."""
    if not isinstance(cfg, dict):
        return cfg
    out = copy.deepcopy(cfg)
    for name in names(key, out):
        value = _get(out, name)
        if kind(value) == "secretbox":
            try:
                _set(out, name, secretbox.decrypt(value))
            except secretbox.SecretBoxError:
                _set(out, name, "")
        elif kind(value) == "openbao":
            _set(out, name, "")
    return out


def summary(cfg: dict, key: str) -> Dict[str, str]:
    """Wo liegt welches Feld? (Fuer Anzeige und Tests, ohne Inhalt.)"""
    return {n: kind(_get(cfg, n)) for n in names(key, cfg)}


async def migrate(db: AsyncSession) -> Dict[str, List[str]]:
    """Beim Start: Klartext weg, secretbox nach OpenBao (wenn erreichbar)."""
    from .models import Setting
    target = "openbao" if await bao.usable() else "secretbox"
    moved: Dict[str, List[str]] = {}
    rows = (await db.execute(select(Setting).where(Setting.key.in_(list(FIELDS))))).scalars().all()
    for row in rows:
        if not isinstance(row.value, dict):
            continue
        kinds = summary(row.value, row.key)
        todo = [n for n, k in kinds.items() if k == "plain" or (k and k != target and k != "openbao")]
        if not todo:
            continue
        clear = await reveal(row.key, row.value)
        stored = await hide(row.key, clear)
        if summary(stored, row.key) == kinds:
            continue
        row.value = stored
        moved[row.key] = todo
    if moved:
        await db.commit()
        logger.warning("Geheimnisse in Einstellungen umgezogen (%s): %s", target,
                       ", ".join(f"{k}: {'/'.join(v)}" for k, v in moved.items()))
    return moved


async def report(db: AsyncSession) -> Dict[str, Dict[str, str]]:
    """Wo liegen die Geheimnisse aller Einstellungen? (Anzeige)"""
    from .models import Setting
    out: Dict[str, Dict[str, str]] = {}
    rows = (await db.execute(select(Setting).where(Setting.key.in_(list(FIELDS))))).scalars().all()
    for row in rows:
        if isinstance(row.value, dict):
            kinds = {n: k for n, k in summary(row.value, row.key).items() if k}
            if kinds:
                out[row.key] = kinds
    return out
