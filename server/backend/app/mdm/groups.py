# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.20.00.00
# Beschreibung: RIMPERIO - Gerätegruppen (von Hand oder nach Regeln) und Zuweisungen auflösen
# ==============================================================================
"""
Wer bekommt was? Eine Zuweisung zeigt auf alle Geräte, eine Gruppe oder ein
einzelnes Gerät - und „nicht für“ schlägt immer „für“.

Alle Abfragen nennen den Mandanten ausdrücklich. Hintergrundaufgaben laufen
ohne Mandanten-Filter (app/tenancy.py); „alle Geräte“ hieße dort sonst
wirklich alle, über Kunden hinweg.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import tenancy
from ..models import MdmApp, MdmAssignment, MdmCompliance, MdmDevice, MdmGroup, MdmGroupMember, MdmProfile, MdmUpdatePlan
from . import catalog, commands

FIELDS: Dict[str, Dict[str, Any]] = {
    "platform": {"label": "System", "type": "choice", "values": {"ios": "iPhone", "ipados": "iPad", "android": "Android"}},
    "ownership": {"label": "Gehört", "type": "choice", "values": {"company": "der Firma", "personal": "der Person"}},
    "channel": {"label": "Registrierung", "type": "choice", "values": {
        "ade": "Apple Business", "device": "Profil von Hand", "user": "Privates iPhone (Benutzerregistrierung)",
        "owner": "Android vollständig verwaltet", "work": "Android-Arbeitsprofil",
        "app": "Android ohne Arbeitsprofil", "amapi": "Google-Verwaltung"}},
    "supervised": {"label": "Betreut", "type": "bool"},
    "os_version": {"label": "Version des Betriebssystems", "type": "version"},
    "model": {"label": "Modell", "type": "text"}, "product": {"label": "Modellnummer", "type": "text"},
    "manufacturer": {"label": "Hersteller", "type": "text"}, "name": {"label": "Gerätename", "type": "text"},
    "serial": {"label": "Seriennummer", "type": "text"}, "user_email": {"label": "Mailadresse der Person", "type": "text"},
    "user_name": {"label": "Name der Person", "type": "text"},
    "compliance": {"label": "Compliance", "type": "choice", "values": {
        "ok": "in Ordnung", "grace": "Frist läuft", "violation": "Verstoß", "unknown": "unbekannt"}},
}
OPS = {"eq": "ist", "ne": "ist nicht", "contains": "enthält", "not_contains": "enthält nicht", "starts": "beginnt mit",
       "ge": "mindestens", "lt": "kleiner als"}


def of_tenant(model, tenant_id: Optional[int]):
    """Bedingung „gehört genau diesem Mandanten“ (auch: keinem)."""
    return model.tenant_id.is_(None) if tenant_id is None else model.tenant_id == tenant_id


# -----------------------------------------------------------------------------
# Regeln
# -----------------------------------------------------------------------------
def check_rule(rule: Dict[str, Any]) -> Dict[str, Any]:
    """Regel prüfen und bereinigen. Wirft ValueError mit Klartext."""
    match = rule.get("match") if rule.get("match") in ("all", "any") else "all"
    out = []
    for entry in rule.get("rules") or []:
        name, op, value = entry.get("field"), entry.get("op"), entry.get("value")
        spec = FIELDS.get(name or "")
        if spec is None or op not in OPS:
            raise ValueError("Unbekannte Bedingung in der Regel.")
        if spec["type"] == "choice" and value not in spec["values"]:
            raise ValueError(f"{spec['label']}: Bitte einen Wert auswählen.")
        if spec["type"] == "bool":
            value = bool(value)
        elif not str(value or "").strip():
            raise ValueError(f"{spec['label']}: Wert fehlt.")
        out.append({"field": name, "op": op, "value": value if isinstance(value, bool) else str(value).strip()[:200]})
    if not out:
        raise ValueError("Die Regel braucht mindestens eine Bedingung.")
    return {"match": match, "rules": out[:20]}


def _hit(device: MdmDevice, entry: Dict[str, Any]) -> bool:
    spec, have, op, value = FIELDS.get(entry["field"]), getattr(device, entry["field"], None), entry["op"], entry["value"]
    if spec is None:
        return False
    if spec["type"] == "bool":
        return (bool(have) == bool(value)) == (op != "ne")
    if spec["type"] == "version":
        a, b = catalog.version_tuple(have), catalog.version_tuple(value)
        if op == "ge":
            return a >= b
        if op == "lt":
            return a < b
        same = a[:len(b)] == b                                      # „26“ passt auf 26.1
        return same == (op not in ("ne", "not_contains"))
    a, b = str(have or "").lower(), str(value).lower()
    return {"eq": a == b, "ne": a != b, "contains": b in a, "not_contains": b not in a, "starts": a.startswith(b),
            "ge": a >= b, "lt": a < b}[op]


def matches(device: MdmDevice, rule: Dict[str, Any]) -> bool:
    results = [_hit(device, entry) for entry in (rule or {}).get("rules") or []]
    if not results:
        return False
    return any(results) if (rule or {}).get("match") == "any" else all(results)


async def refresh(db: AsyncSession, device: MdmDevice, rows: Optional[List[MdmGroup]] = None) -> Set[int]:
    """Mitgliedschaft in Regel-Gruppen nachführen (ohne commit): Gruppen, die sich geändert haben."""
    if rows is None:
        rows = list((await db.execute(select(MdmGroup).where(
            of_tenant(MdmGroup, device.tenant_id), MdmGroup.kind == "dynamic")
            .execution_options(**tenancy.ALL_TENANTS))).scalars().all())
    if not rows:
        return set()
    member = {m.group_id: m for m in (await db.execute(select(MdmGroupMember).where(
        MdmGroupMember.device_id == device.id, MdmGroupMember.group_id.in_([g.id for g in rows]))
        .execution_options(**tenancy.ALL_TENANTS))).scalars().all()}
    changed: Set[int] = set()
    for group in rows:
        hit = matches(device, group.rule or {})
        if hit and group.id not in member:
            db.add(MdmGroupMember(group_id=group.id, device_id=device.id))
            changed.add(group.id)
        elif not hit and group.id in member:
            await db.delete(member[group.id])
            changed.add(group.id)
    if changed:
        await db.flush()
    return changed


# -----------------------------------------------------------------------------
# Zuweisungen
# -----------------------------------------------------------------------------
@dataclass
class Assigned:
    profiles: List[MdmProfile] = field(default_factory=list)
    apps: Dict[int, str] = field(default_factory=dict)              # App -> required | available | remove
    compliance: List[MdmCompliance] = field(default_factory=list)
    update: Optional[MdmUpdatePlan] = None


_RANK = {"all": 0, "group": 1, "device": 2}
_INTENT = {"available": 0, "required": 1, "remove": 2}


def resolve(rows: Iterable[MdmAssignment], device_id: int, group_ids: Set[int]) -> Dict[str, Dict[int, str]]:
    """{Art: {Objekt: Absicht}} für ein Gerät. „Nicht für“ gewinnt immer; sonst die genauere Zuweisung."""
    hits: Dict[tuple, List[MdmAssignment]] = defaultdict(list)
    for row in rows:
        if row.target == "all" or (row.target == "group" and row.target_id in group_ids) \
                or (row.target == "device" and row.target_id == device_id):
            hits[(row.kind, row.object_id)].append(row)
    out: Dict[str, Dict[int, str]] = defaultdict(dict)
    for (kind, object_id), found in hits.items():
        if any(r.mode == "exclude" for r in found):
            continue
        best = max(found, key=lambda r: (_RANK.get(r.target, 0), _INTENT.get(r.intent or "required", 1)))
        out[kind][object_id] = best.intent or "required"
    return out


async def group_ids(db: AsyncSession, device_id: int) -> Set[int]:
    return set((await db.execute(select(MdmGroupMember.group_id).where(MdmGroupMember.device_id == device_id)
                                 .execution_options(**tenancy.ALL_TENANTS))).scalars().all())


async def assigned(db: AsyncSession, device: MdmDevice) -> Assigned:
    rows = (await db.execute(select(MdmAssignment).where(of_tenant(MdmAssignment, device.tenant_id))
                             .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    found = resolve(rows, device.id, await group_ids(db, device.id))
    world, out = ("apple" if commands.is_apple(device) else "android"), Assigned()

    async def load(model, kind: str) -> list:
        ids = list(found.get(kind) or {})
        if not ids:
            return []
        return list((await db.execute(select(model).where(
            model.id.in_(ids), of_tenant(model, device.tenant_id), model.enabled.is_(True))
            .execution_options(**tenancy.ALL_TENANTS))).scalars().all())

    out.profiles = sorted((p for p in await load(MdmProfile, "profile") if p.platform == world),
                          key=lambda p: (p.priority or 100, p.id))
    out.apps = {a.id: found["app"][a.id] for a in await load(MdmApp, "app") if a.platform == world}
    out.compliance = [c for c in await load(MdmCompliance, "compliance") if c.platform in ("any", world)]
    plans = sorted((p for p in await load(MdmUpdatePlan, "update") if p.platform == world), key=lambda p: p.id)
    out.update = plans[-1] if plans else None
    return out


async def devices_of(db: AsyncSession, tenant_id: Optional[int], target: str, target_id: Optional[int]) -> List[int]:
    """Welche verwalteten Geräte trifft eine Zuweisung? (Für Vorschau und Anstoß.)"""
    query = select(MdmDevice.id).where(of_tenant(MdmDevice, tenant_id), MdmDevice.status == "enrolled")
    if target == "device":
        query = query.where(MdmDevice.id == target_id)
    elif target == "group":
        query = query.where(MdmDevice.id.in_(select(MdmGroupMember.device_id).where(MdmGroupMember.group_id == target_id)))
    return list((await db.execute(query.execution_options(**tenancy.ALL_TENANTS))).scalars().all())


async def set_assignments(db: AsyncSession, tenant_id: Optional[int], kind: str, object_id: int,
                          items: List[Dict[str, Any]]) -> None:
    """Zuweisungen eines Objekts ersetzen (ohne commit). Fremde Gruppen und Geräte werden abgelehnt."""
    for item in items:
        model = {"group": MdmGroup, "device": MdmDevice}.get(item.get("target", ""))
        if model is None:
            continue
        found = (await db.execute(select(model.id).where(model.id == item.get("target_id"), of_tenant(model, tenant_id))
                                  .execution_options(**tenancy.ALL_TENANTS))).first()
        if found is None:
            raise ValueError("Gruppe oder Gerät nicht gefunden.")
    old = (await db.execute(select(MdmAssignment).where(
        MdmAssignment.kind == kind, MdmAssignment.object_id == object_id, of_tenant(MdmAssignment, tenant_id))
        .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    for row in old:
        await db.delete(row)
    for item in items:
        db.add(MdmAssignment(tenant_id=tenant_id, kind=kind, object_id=object_id, target=item.get("target") or "all",
                             target_id=item.get("target_id") if item.get("target") != "all" else None,
                             mode=item.get("mode") or "include", intent=item.get("intent") or "required"))
    await db.flush()
