# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.20.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: eine einzelne App auf einem Gerät steuern (Knopf „Verwalten“)
# ==============================================================================
"""
Zwei Fragen je App, beide nur für dieses eine Gerät:

* **Verteilen** (``intent``): gewöhnliche Zuweisung an das Gerät. Fehlt die App im Katalog, kommt sie dabei hinein.
* **Benutzen** (``lock``, ``keep``): steht in ``MdmDevice.app_rules`` als {Paket: {"lock": "on" | "allow", "keep": True}} und
  geht den Richtlinien vor. ``allow`` erlaubt eine App, die eine Richtlinie sperrt.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmApp, MdmAssignment, MdmDevice, MdmDeviceApp
from . import groups, views

INTENTS = ("required", "available", "remove")
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+")
# Ohne sie ist das Gerät nicht zu bedienen oder nicht mehr zu verwalten. Die App auf dem Gerät schützt dazu noch
# Startbildschirm, Telefon und Tastatur - welche das sind, weiß nur sie.
UNTOUCHABLE = {"de.phytech.rimperio.mdm", "android", "com.android.settings", "com.android.systemui", "com.google.android.gms",
               "com.android.vending", "com.google.android.packageinstaller"}


class Refused(ValueError):
    """Klartext für die Oberfläche."""


def merge(policy: Dict[str, Any], device: MdmDevice) -> None:
    """Regeln des Geräts über die der Richtlinien legen (im Soll-Zustand)."""
    rules = device.app_rules or {}
    if not rules:
        return
    locked = {p for p, r in rules.items() if r.get("lock") == "on"}
    free = {p for p, r in rules.items() if r.get("lock") == "allow"}
    out = policy["app_rules"] = dict(policy.get("app_rules") or {})
    out["blocked"] = sorted((set(out.get("blocked") or []) | locked) - free)
    if "allowed" in out:
        out["allowed"] = sorted((set(out["allowed"]) | free) - locked)
    out["keep"] = sorted(set(out.get("keep") or []) | {p for p, r in rules.items() if r.get("keep")})
    # Zugewiesene Apps sperrt das Gerät nie. Wer hier sperrt, meint es aber so.
    policy["apps"] = [a for a in policy.get("apps") or [] if a["intent"] == "remove" or a["package"] not in locked]


async def rows(db: AsyncSession, device: MdmDevice) -> List[Dict[str, Any]]:
    """App-Liste eines Geräts, jede Zeile mit dem, was für sie gilt."""
    found = (await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id)
                              .order_by(MdmDeviceApp.managed.desc(), MdmDeviceApp.name))).scalars().all()
    out = [views.app_row(r) for r in found]
    if device.platform != "android":
        return out
    rules, known = device.app_rules or {}, {r["identifier"] for r in out}
    # Regeln bleiben, wenn die App gerade fehlt - sonst höbe Löschen und neu Laden die Sperre auf.
    out += [{"identifier": p, "name": p, "version": "", "managed": False, "installed": False, "system": False, "status": "missing",
             "error": "", "size_mb": None, "app_id": None, "license": "", "update_available": False, "details": {}}
            for p in sorted(set(rules) - known)]
    own = {a.object_id: a.intent for a in (await db.execute(select(MdmAssignment).where(
        MdmAssignment.kind == "app", MdmAssignment.target == "device", MdmAssignment.target_id == device.id,
        MdmAssignment.mode == "include"))).scalars()}
    given = (await groups.assigned(db, device)).apps
    report = str(((device.state or {}).get("report") or {}).get("app_rules") or "")
    for row in out:
        rule = rules.get(row["identifier"]) or {}
        row["control"] = {"intent": own.get(row["app_id"], ""), "effective": given.get(row["app_id"], ""),
                          "lock": rule.get("lock", ""), "keep": bool(rule.get("keep")),
                          "fixed": row["identifier"] in UNTOUCHABLE,
                          "limited": device.channel == "app"}        # ohne Arbeitsprofil: nur installieren und entfernen
        if rule and re.search(rf"(?<![\w.]){re.escape(row['identifier'])}(?![\w.])", report):
            row["error"] = row["error"] or report
    return out


async def change(db: AsyncSession, device: MdmDevice, package: str, *, intent: str, lock: str, keep: bool, actor: str) -> str:
    """Anwenden (ohne commit). Rückgabe: Name der App."""
    if device.platform != "android" or device.status != "enrolled":
        raise Refused("Das geht nur bei Android-Geräten, die gerade verwaltet werden.")
    if not PACKAGE.fullmatch(package) or len(package) > 255:
        raise Refused("Das ist kein gültiger Paketname.")
    if package in UNTOUCHABLE:
        raise Refused("Diese App braucht das Gerät selbst. Sie lässt sich nicht verwalten.")
    if device.channel == "app" and (lock or keep):
        raise Refused("Ohne Arbeitsprofil lassen sich Apps nicht sperren oder festhalten.")
    if lock == "on" and intent in ("required", "available"):
        raise Refused("Entweder sperren oder installieren bzw. anbieten - beides zugleich geht nicht.")
    row = (await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id, MdmDeviceApp.identifier == package)
                            )).scalar_one_or_none()
    if intent == "remove" and row is not None and row.system:
        raise Refused("Vorinstallierte Apps lassen sich nicht entfernen. Bitte sperren.")
    app = (await db.execute(select(MdmApp).where(groups.of_tenant(MdmApp, device.tenant_id), MdmApp.platform == "android",
                                                 MdmApp.identifier == package).order_by(MdmApp.id).limit(1))).scalar_one_or_none()
    name = (row.name if row is not None else "") or (app.name if app is not None else "") or package
    if intent and app is None:
        # Die App gehört der Person: Beim Abmelden bleibt sie samt ihren Daten auf dem Gerät.
        app = MdmApp(tenant_id=device.tenant_id, platform="android", kind="store", name=name[:200], store_id=package[:64],
                     identifier=package, file={}, options={"remove_on_unenroll": False}, created_by=actor)
        db.add(app)
        await db.flush()
    if app is not None:
        await _assign(db, device, app, intent)
        if row is not None and intent:
            row.app_id = app.id
    rule = {**({"lock": lock} if lock else {}), **({"keep": True} if keep else {})}
    rules = {p: r for p, r in (device.app_rules or {}).items() if p != package}
    if rule:
        rules[package] = rule
    device.app_rules = rules
    return name


async def _assign(db: AsyncSession, device: MdmDevice, app: MdmApp, intent: str) -> None:
    mine: Optional[MdmAssignment] = None
    for old in (await db.execute(select(MdmAssignment).where(
            MdmAssignment.kind == "app", MdmAssignment.object_id == app.id, MdmAssignment.target == "device",
            MdmAssignment.target_id == device.id))).scalars():
        if intent and mine is None:
            mine = old
        elif intent or old.mode == "include":       # „Nicht für dieses Gerät“ bleibt, solange hier nichts gewählt ist
            await db.delete(old)
    if not intent:
        return
    if mine is None:
        mine = MdmAssignment(tenant_id=device.tenant_id, kind="app", object_id=app.id, target="device", target_id=device.id)
        db.add(mine)
    mine.mode, mine.intent = "include", intent
