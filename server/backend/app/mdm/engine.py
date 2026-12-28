# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.21.00.00
# Beschreibung: RIMPERIO - Soll und Ist der Mobilgeräte abgleichen, Befehle auslösen, Geräte wecken
# ==============================================================================
"""
Niemand "schickt" eine Richtlinie an ein Handy. Geändert wird das Soll
(Zuweisung, Gruppe, Inhalt), und ``reconcile`` rechnet für ein Gerät aus, was
zum Ist fehlt. Es darf beliebig oft laufen: ist alles gleich, passiert nichts.

Ein Gerät wird dabei immer über seine Zeile in ``mdm_devices`` gesperrt - so
können sich eine Anfrage des Geräts und eine Änderung in der Oberfläche nicht
in die Quere kommen.

Die Schleife (``loop``) kümmert sich um alles, was Zeit braucht: noch einmal
wecken, Bestand auffrischen, Zertifikate erneuern, Fristen, Aufräumen.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import background, journal, tenancy
from ..database import async_session
from ..events import bus
from ..models import (MdmApp, MdmCertificate, MdmChallenge, MdmCommand, MdmConnection, MdmDevice, MdmDeviceApp, MdmEnrollment,
                      MdmDeviceProfile, MdmEvent, MdmGroup, MdmOrg, MdmProfile, MdmPushCert)
from . import (alerting, apns, appbackup, catalog, commands, compliance, databackup, ddm, devicelogs, groups, mediabackup, osupdates, pki,
               profiles, store)
from . import org as orgs

logger = logging.getLogger("rimperio.mdm.engine")

ALL = tenancy.ALL_TENANTS
HARD_ACTIONS = ("lock", "quarantine", "retire")
# So oft wird ein Gerät für wartende Befehle erneut geweckt (Minuten seit dem letzten Mal)
PUSH_AGAIN = (2, 10, 60, 240, 720)
CLIENT_RENEW_DAYS = 30


def _now_text() -> str:
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(value: Any) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value or ""), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def org_stamp(org: MdmOrg) -> str:
    return hashlib.sha256(json.dumps([org.name, org.phone, org.email]).encode()).hexdigest()[:16]


# =============================================================================
# Soll-Zustand
# =============================================================================
def _active_profiles(device: MdmDevice, assigned: groups.Assigned) -> List[MdmProfile]:
    if (device.state or {}).get("quarantine"):
        return [p for p in assigned.profiles if (p.options or {}).get("quarantine_keep")]
    return assigned.profiles


async def _profile_rows(db: AsyncSession, device: MdmDevice) -> Dict[str, MdmDeviceProfile]:
    rows = (await db.execute(select(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id)
                             .execution_options(**ALL))).scalars().all()
    return {r.identifier: r for r in rows}


def _round(rows: Dict[str, MdmDeviceProfile], identifier: str) -> int:
    row = rows.get(identifier)
    return int(((row.detail or {}) if row else {}).get("cert_round") or 0)


async def _build(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned,
                 rows: Dict[str, MdmDeviceProfile]) -> Dict[str, Dict[str, Any]]:
    parts = []
    for profile in _active_profiles(device, assigned):
        sections = profiles.split(profile, device)[0]["ddm"]
        if sections:
            parts.append((profile, sections))
    goal = None
    if assigned.update is not None and osupdates.supported(device):
        versions = (await osupdates.load(db)).get("versions") or []
        goal = osupdates.target(assigned.update, device, versions)
    if (device.state or {}).get("os_target") != goal:
        device.state = {**(device.state or {}), "os_target": goal}
    return await ddm.build(db, device, org, parts, osupdates.declaration(goal) if goal else None,
                           rounds={p.id: _round(rows, f"ddm:{p.id}") for p, _ in parts})


async def declarations(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> Dict[str, Dict[str, Any]]:
    return await _build(db, device, org, await groups.assigned(db, device), await _profile_rows(db, device))


async def _profile_for(db: AsyncSession, device: MdmDevice, profile_id: int) -> Optional[MdmProfile]:
    """Die Richtlinie - aber nur, wenn das Gerät sie (noch) haben soll."""
    assigned = await groups.assigned(db, device)
    return next((p for p in _active_profiles(device, assigned) if p.id == profile_id), None)


async def render(db: AsyncSession, org: MdmOrg, device: MdmDevice, profile_id: int) -> Optional[bytes]:
    profile = await _profile_for(db, device, profile_id)
    sections = profiles.split(profile, device)[0]["payload"] if profile else []
    if not sections:
        return None
    return await profiles.signed(db, org, await profiles.render(db, profile, sections, device, org))


async def setting_items(db: AsyncSession, org: MdmOrg, device: MdmDevice, profile_id: int) -> List[Dict[str, Any]]:
    from . import devicesettings
    profile = await _profile_for(db, device, profile_id)
    sections = profiles.split(profile, device)[0]["settings"] if profile else []
    if not sections:
        return []
    secrets = await store.get_json(db, f"profile/{profile.id}")
    return devicesettings.items(sections, secrets, device, org)


# =============================================================================
# Abgleich
# =============================================================================
async def reconcile(db: AsyncSession, device: MdmDevice, *, org: Optional[MdmOrg] = None, retry: bool = False) -> None:
    """Fehlende Schritte einreihen (ohne commit). ``retry``: auch Gescheitertes noch einmal versuchen."""
    if device.status != "enrolled":
        return
    org = org or await orgs.find(db, device.tenant_id)
    if org is None:
        return
    await db.flush()
    await groups.refresh(db, device)
    assigned = await groups.assigned(db, device)
    if commands.is_apple(device):
        await _apple(db, device, org, assigned, retry)
    else:
        from . import android
        await android.reconcile(db, device, org, assigned, retry)
    await db.flush()


async def _apple(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned, retry: bool) -> None:
    rows = await _profile_rows(db, device)
    want: set = set()
    if (device.state or {}).get("org") != org_stamp(org):
        await commands.enqueue(db, device, "org_info")
    for profile in _active_profiles(device, assigned):
        parts, skipped = profiles.split(profile, device)
        for part, identifier in (("payload", profiles.identifier(profile.id)), ("ddm", f"ddm:{profile.id}"),
                                 ("settings", f"set:{profile.id}")):
            sections = parts[part]
            # Passt gar nichts, bleibt eine Zeile stehen - sonst sähe es aus, als fehle die Zuweisung.
            nothing = part == "payload" and not any(parts.values())
            if not sections and not nothing:
                continue
            want.add(identifier)
            row = rows.get(identifier)
            if row is None:
                row = MdmDeviceProfile(device_id=device.id, identifier=identifier, detail={}, status="pending")
                db.add(row)
                rows[identifier] = row
            row.profile_id = profile.id
            if (row.detail or {}).get("skipped") != skipped:
                row.detail = {**(row.detail or {}), "skipped": skipped}
            if nothing:
                row.status, row.want_hash, row.error = "skipped", "", "Kein Baustein passt zu diesem Gerät."
                if row.have_hash:
                    await commands.enqueue(db, device, "remove_profile", {"identifier": identifier}, same=("identifier",))
                continue
            wanted = profiles.want_hash(profile, sections, device, org, extra=_round(rows, identifier))
            if row.want_hash != wanted or row.status in ("removing", "skipped"):
                row.want_hash, row.error = wanted, ""
                row.status = "installed" if row.have_hash == wanted else "pending"
            if retry and row.status in ("failed", "partial"):
                row.have_hash, row.status, row.error = "", "pending", ""
            if row.have_hash == wanted or part == "ddm":
                continue
            await commands.enqueue(db, device, "install_profile" if part == "payload" else "settings",
                                   {"profile_id": profile.id, "hash": wanted}, origin="policy", same=("profile_id",))
    for identifier, row in rows.items():
        if identifier in want or row.status == "removing" and not retry:
            continue
        if not row.have_hash or identifier.startswith("set:"):
            await db.delete(row)
            continue
        row.status = "removing"
        if identifier.startswith(profiles.PREFIX):
            await commands.enqueue(db, device, "remove_profile", {"identifier": identifier}, origin="policy",
                                   same=("identifier",))
    await _apple_ddm(db, device, org, assigned, rows)
    await _apple_apps(db, device, assigned, retry)


async def _apple_ddm(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned,
                     rows: Dict[str, MdmDeviceProfile]) -> None:
    if not profiles.ddm_ready(device):
        return
    found = await _build(db, device, org, assigned, rows)
    for identifier, row in rows.items():
        if identifier.startswith("ddm:") and row.status != "removing":
            prefix = f"{ddm.PREFIX}.p{identifier[4:]}."
            tokens = {k[len(prefix):]: d["ServerToken"] for k, d in found.items() if k.startswith(prefix)}
            if (row.detail or {}).get("tokens") != tokens:
                row.detail = {**(row.detail or {}), "tokens": tokens}
    token = ddm.declarations_token(found)
    if (device.state or {}).get("ddm_token") != token:
        await commands.enqueue(db, device, "ddm", {"token": token}, origin="policy")


def app_obstacle(app: MdmApp, device: MdmDevice) -> str:
    """Warum kann diese App nicht auf dieses Gerät? "" = kann."""
    low = str((app.file or {}).get("min_os") or "")
    if low and catalog.version_tuple(device.os_version) < catalog.version_tuple(low):
        return f"Die App braucht mindestens {'iOS' if commands.is_apple(device) else 'Android'} {low}."
    if app.kind == "vpp" and not device.serial:
        return "Ohne Seriennummer lässt sich keine Lizenz zuweisen."
    return ""


def _wait_over(row: MdmDeviceApp, now: datetime) -> bool:
    """Nach Fehlschlägen immer länger warten: 1, 2, 4 ... höchstens 24 Stunden."""
    return now - (row.updated_at or now) >= timedelta(hours=min(24, 2 ** max(0, (row.tries or 1) - 1)))


def outdated(app: MdmApp, row: MdmDeviceApp) -> bool:
    if app.kind == "enterprise":
        return bool(app.version_code and row.version_code and app.version_code != row.version_code)
    return bool(app.kind == "vpp" and row.update_available and (app.options or {}).get("auto_update", True))


async def app_rows(db: AsyncSession, device: MdmDevice) -> List[MdmDeviceApp]:
    return list((await db.execute(select(MdmDeviceApp).where(MdmDeviceApp.device_id == device.id)
                                  .execution_options(**ALL))).scalars().all())


async def _apple_apps(db: AsyncSession, device: MdmDevice, assigned: groups.Assigned, retry: bool) -> None:
    if not assigned.apps:
        return
    now, licenses = datetime.utcnow(), False
    rows = await app_rows(db, device)
    by_id, by_identifier = {r.app_id: r for r in rows if r.app_id}, {r.identifier: r for r in rows}
    wanted = (await db.execute(select(MdmApp).where(MdmApp.id.in_(list(assigned.apps)))
                               .order_by(MdmApp.id).execution_options(**ALL))).scalars().all()
    requested = set((device.state or {}).get("requested_apps") or [])
    for app in wanted:
        intent = assigned.apps[app.id]
        if app.kind == "web" or not app.identifier:
            continue
        row = by_identifier.get(app.identifier) or by_id.get(app.id)
        if intent == "remove":
            if row is not None and row.installed and row.managed and row.status != "removing":
                row.status, row.app_id = "removing", app.id
                await commands.enqueue(db, device, "remove_app", {"identifier": app.identifier}, origin="policy",
                                       same=("identifier",))
            continue
        if intent == "available" and app.id not in requested and (row is None or not row.managed):
            continue
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=app.identifier, name=app.name, status="pending",
                               installed=False, managed=False, tries=0, revision=0, license="")
            db.add(row)
        row.app_id = app.id
        problem = app_obstacle(app, device)
        if problem:
            row.status, row.error = "failed", problem
            continue
        take_over = row.installed and not row.managed and (app.options or {}).get("take_over", True)
        fresh = row.installed and row.managed and row.status == "installed"
        if fresh and not outdated(app, row):
            if row.revision != app.revision:
                if row.revision or app.config or (app.options or {}).get("attributes"):
                    await commands.enqueue(db, device, "app_config", {"app_id": app.id, "revision": app.revision},
                                           origin="policy", same=("app_id",))
                else:
                    row.revision = app.revision
            continue
        if row.installed and not row.managed and not take_over:
            continue
        if row.status in ("installing", "prompting") and not retry:
            continue
        if not retry and (row.tries or 0) > 0 and not _wait_over(row, now):
            continue
        if app.kind == "vpp" and row.license != "assigned":
            row.license, row.status, row.error, licenses = "wanted", "pending", "Lizenz wird zugewiesen.", True
            continue
        if await commands.enqueue(db, device, "install_app", {"app_id": app.id, "revision": app.revision},
                                  origin="policy", same=("app_id",)):
            row.tries, row.error = (row.tries or 0) + 1, ""
            if not row.installed:
                row.status = "pending"
    if licenses:
        _kick_licenses()


# =============================================================================
# Compliance
# =============================================================================
async def evaluate(db: AsyncSession, device: MdmDevice, *, org: Optional[MdmOrg] = None) -> None:
    """Regeln prüfen und fällige Maßnahmen auslösen (ohne commit)."""
    if device.status != "enrolled":
        return
    policies = (await groups.assigned(db, device)).compliance
    state = dict((device.state or {}).get("compliance") or {})
    if not policies:
        device.compliance, device.compliance_detail, device.violation_since = "unknown", [], None
        await _all_good(db, device, state)
        return
    now = datetime.utcnow()
    installed = {r.identifier: bool(r.installed) for r in await app_rows(db, device)}
    states = [r.status for r in (await _profile_rows(db, device)).values()]
    everything: List[Dict[str, Any]] = []
    fresh: Dict[str, Any] = {}
    level = "ok"
    for policy in policies:
        results = compliance.check(device, policy.rules or {}, apps=installed, profiles=states, now=now)
        everything += [{**r, "policy": policy.name} for r in results]
        key, bad = str(policy.id), any(r["state"] == compliance.BAD for r in results)
        alarm = f"compliance:{policy.id}"
        if not bad:
            await alerting.resolve(db, alerting.device_kind(device, alarm))
            if level == "ok" and any(r["state"] == compliance.UNKNOWN for r in results):
                level = "unknown"
            continue
        entry = state.get(key) or {"since": _now_text(), "done": []}
        since = _when(entry.get("since")) or now
        actions = policy.actions or []
        first = min([a["after_hours"] for a in actions if a["do"] in HARD_ACTIONS] or [0])
        worst = compliance.summarize(results, since, first, now)
        level = worst if level in ("ok", "unknown") or worst == "violation" else level
        text, _ = compliance.describe(results)
        for action in compliance.due(actions, since, entry.get("done") or [], now):
            await _act(db, device, action["do"], policy.name, text, alarm)
            entry = {**entry, "done": (entry.get("done") or []) + [f"{action['do']}@{action['after_hours']}"]}
        fresh[key] = entry
    before = device.compliance
    device.compliance = level
    if (device.compliance_detail or []) != everything:
        device.compliance_detail = everything
    if fresh and device.violation_since is None:
        device.violation_since = now
        commands.event(db, device, "compliance", "Regelverstoß: " + compliance.describe(everything)[0], level="warning")
    if (device.state or {}).get("compliance") != fresh:
        device.state = {**(device.state or {}), "compliance": fresh}
    if not fresh:
        if device.violation_since is not None:
            commands.event(db, device, "compliance", "Alle Regeln werden wieder eingehalten.")
        device.violation_since = None
        await _all_good(db, device, state)
    if before != device.compliance:
        _publish(device)


async def _all_good(db: AsyncSession, device: MdmDevice, state: Dict[str, Any]) -> None:
    for policy_id in state:
        await alerting.resolve(db, alerting.device_kind(device, f"compliance:{policy_id}"))
    if state or (device.state or {}).get("quarantine"):
        lifted = bool((device.state or {}).get("quarantine"))
        device.state = {**(device.state or {}), "compliance": {}, "quarantine": False}
        if lifted:
            commands.event(db, device, "quarantine", "Richtlinien werden wieder installiert.")
            await reconcile(db, device)


async def _act(db: AsyncSession, device: MdmDevice, action: str, policy: str, text: str, alarm: str) -> None:
    name = alerting.device_name(device)
    if action == "alert":
        await alerting.for_device(db, device, alarm, "warning", f"Regel „{policy}“ verletzt: {text}")
    elif action == "message":
        if not commands.is_apple(device):
            await commands.enqueue(db, device, "message", {"message": f"Bitte beheben: {text}"}, origin="compliance")
    elif action == "mail_user":
        background.spawn(_mail(device.user_email or "", f"{name}: bitte etwas ändern",
                               f"Hallo {device.user_name or ''}\n\nmit Ihrem Gerät „{name}“ stimmt etwas nicht:\n\n"
                               f"{text}\n\nBitte beheben Sie das. Bei Fragen hilft Ihre IT."))
    elif action == "lock":
        await commands.enqueue(db, device, "lock", {"message": f"Bitte beheben: {text}"[:250]}, origin="compliance")
    elif action == "quarantine":
        device.state = {**(device.state or {}), "quarantine": True}
        commands.event(db, device, "quarantine", f"Richtlinien entzogen: {text}", level="warning")
        await reconcile(db, device)
    elif action == "retire":
        await commands.enqueue(db, device, "unenroll", {}, origin="compliance")
        commands.event(db, device, "retire", f"Aus der Verwaltung entlassen: {text}", level="warning")
    journal.fire(category="mdm", event=f"compliance.{action}", actor="system", level="warning",
                 message=f"{name}: {compliance.ACTIONS[action]['label']} – Regel „{policy}“ verletzt ({text})"[:500])


async def _mail(address: str, subject: str, body: str) -> None:
    if "@" not in address:
        return
    from .. import alerts, mail
    try:
        config = alerts._current_mail()
        if config and config.get("mode") != "off":
            await mail.send(config, [address], subject, body)
    except Exception as exc:
        logger.warning("Hinweis an die Person nicht verschickt: %s", exc)


async def on_unenrolled(db: AsyncSession, device: MdmDevice, reason: str) -> None:
    """Aufräumen, wenn ein Gerät geht (ohne commit)."""
    await alerting.clear_device(db, device, quiet=True)
    await db.execute(delete(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id)
                     .execution_options(synchronize_session=False, **ALL))
    replaced = (device.state or {}).get("replaced")                  # android._replace: umgestellt, nicht verloren
    device.state = {k: v for k, v in (device.state or {}).items() if k in ("mdm", "rts")}
    name = alerting.device_name(device)
    journal.fire(category="mdm", event="device.unenrolled", actor=device.user_name or "Gerät", level="warning",
                 message=f"{name}: {reason}")
    org = await orgs.find(db, device.tenant_id)
    if device.status == "unenrolled" and not replaced and orgs.settings(org)["notify_unenroll"]:
        await alerting.inform(db, device, f"{name} ist nicht mehr verwaltet", reason, level="warning")
    if commands.is_apple(device):
        background.spawn(_release(device.id))
    _publish(device)


async def _release(device_id: int) -> None:
    from . import vpp
    tenancy.set_scope(None)
    await asyncio.sleep(3)                                          # erst muss die Abmeldung gespeichert sein
    async with async_session() as db:
        device = await db.get(MdmDevice, device_id)
        if device is not None and device.status != "enrolled":
            await vpp.release(db, device)


def _publish(device: MdmDevice) -> None:
    try:
        bus.publish("mdm", {"device_id": device.id, "status": device.status, "compliance": device.compliance},
                    sticky=False)
    except Exception:                                               # Anzeige ist Beiwerk
        pass


# =============================================================================
# Wecken und Warteschlange
# =============================================================================
async def wake(db: AsyncSession, device: MdmDevice) -> Tuple[bool, str]:
    """Gerät sofort melden lassen (ohne commit)."""
    if not commands.is_apple(device):
        from . import android
        return android.wake(device)
    ok, text = await apns.send(db, device)
    device.pushed_at, device.push_error = datetime.utcnow(), "" if ok else text[:255]
    return ok, text


_queue: "OrderedDict[int, bool]" = OrderedDict()
_worker: Optional[asyncio.Task] = None


def touch(device_ids: Iterable[int], *, retry: bool = False) -> None:
    """Diese Geräte im Hintergrund abgleichen und wecken. Erst nach dem commit aufrufen."""
    global _worker
    for device_id in device_ids:
        _queue[device_id] = _queue.get(device_id, False) or retry
    if _queue and (_worker is None or _worker.done()):
        _worker = background.spawn(_work())


async def _work() -> None:
    tenancy.set_scope(None)
    while _queue:
        device_id, retry = _queue.popitem(last=False)
        try:
            await process(device_id, retry=retry)
        except Exception:
            logger.exception("Abgleich von Gerät %s fehlgeschlagen", device_id)


def _android_pending(device: MdmDevice) -> bool:
    from . import android
    return android.pending(device)


async def process(device_id: int, *, retry: bool = False) -> None:
    async with async_session() as db:
        device = (await db.execute(select(MdmDevice).where(MdmDevice.id == device_id).with_for_update()
                                   .execution_options(**ALL))).scalar_one_or_none()
        if device is None or device.status not in ("enrolled", "wiping"):
            return
        await reconcile(db, device, retry=retry)
        await evaluate(db, device)
        await db.commit()
        if await commands.open_commands(db, device.id) or (not commands.is_apple(device) and _android_pending(device)):
            await wake(db, device)
            await db.commit()


async def touch_tenant(db: AsyncSession, tenant_id: Optional[int]) -> int:
    """Alle verwalteten Geräte eines Mandanten abgleichen - nach Änderungen an Zuweisungen oder Gruppen."""
    ids = await groups.devices_of(db, tenant_id, "all", None)
    touch(ids)
    return len(ids)


# --- Lizenzen aus Apple Business (dauern bei Apple einige Sekunden) ----------
_licenses: Optional[asyncio.Task] = None


def _kick_licenses() -> None:
    global _licenses
    if _licenses is None or _licenses.done():
        try:
            _licenses = background.spawn(_assign_licenses())
        except RuntimeError:
            pass


async def _assign_licenses() -> None:
    from . import vpp
    tenancy.set_scope(None)
    await asyncio.sleep(2)
    async with async_session() as db:
        touch(await vpp.assign_wanted(db))


# =============================================================================
# Schleife
# =============================================================================
async def _enrolled(db: AsyncSession, *criteria) -> List[MdmDevice]:
    return list((await db.execute(select(MdmDevice).where(MdmDevice.status == "enrolled", *criteria)
                                  .execution_options(**ALL))).scalars().all())


async def _push_again(db: AsyncSession) -> None:
    """Wartet ein Befehl, obwohl das Gerät geweckt wurde? Pushs gehen verloren."""
    now = datetime.utcnow()
    waiting = select(MdmCommand.device_id).where(MdmCommand.status.in_(commands.OPEN))
    rows = (await db.execute(select(MdmDevice).where(
        MdmDevice.status.in_(("enrolled", "wiping")), MdmDevice.id.in_(waiting), MdmDevice.platform != "android")
        .limit(2000).execution_options(**ALL))).scalars().all()
    for device in rows:
        state = dict((device.state or {}).get("push_again") or {})
        # Hat sich das Gerät nach dem letzten Push gemeldet, beginnt die Zählung neu.
        count = 0 if device.last_seen_at and device.pushed_at and device.last_seen_at > device.pushed_at \
            else int(state.get("n") or 0)
        if device.pushed_at and now - device.pushed_at < timedelta(minutes=PUSH_AGAIN[min(count, len(PUSH_AGAIN) - 1)]):
            continue
        device.state = {**(device.state or {}), "push_again": {"n": count + 1}}
        await wake(db, device)
        await db.commit()


async def _watch_apps(db: AsyncSession) -> None:
    """Läuft eine Installation, fragt RIMPERIO bis zu zwei Stunden lang nach, ob sie fertig ist."""
    now = datetime.utcnow()
    busy = select(MdmDeviceApp.device_id).where(MdmDeviceApp.status.in_(("installing", "prompting")))
    for device in await _enrolled(db, MdmDevice.id.in_(busy), MdmDevice.platform != "android"):
        since = _when((device.state or {}).get("watch_apps"))
        if since is None:
            continue
        if now - since > timedelta(hours=2):
            for row in await app_rows(db, device):
                if row.status == "installing":
                    row.status, row.error = "failed", "Die Installation ist nicht fertig geworden."
            device.state = {k: v for k, v in (device.state or {}).items() if k != "watch_apps"}
            await db.commit()
            continue
        await commands.enqueue(db, device, "managed_apps")
        await db.commit()
        if device.pushed_at is None or now - device.pushed_at > timedelta(minutes=2):
            await wake(db, device)
            await db.commit()


async def _inventory(db: AsyncSession) -> None:
    from . import apple
    now, cache = datetime.utcnow(), {}
    for device in await _enrolled(db, MdmDevice.platform != "android"):
        if device.tenant_id not in cache:
            cache[device.tenant_id] = orgs.settings(await orgs.find(db, device.tenant_id))["inventory_hours"]
        if device.inventory_at and now - device.inventory_at < timedelta(hours=cache[device.tenant_id]):
            continue
        for kind in ("info", "security"):
            await commands.enqueue(db, device, kind)
        await apple.request_lists(db, device)
        await db.commit()


async def _certificates(db: AsyncSession) -> None:
    """Gerätezertifikate und Zertifikate für WLAN/VPN rechtzeitig erneuern."""
    now = datetime.utcnow()
    limit = now + timedelta(days=pki.RENEW_BEFORE_DAYS)
    newest = (await db.execute(select(MdmCertificate.device_id, func.max(MdmCertificate.not_after)).where(
        MdmCertificate.purpose == "identity", MdmCertificate.device_id.isnot(None), MdmCertificate.revoked_at.is_(None))
        .group_by(MdmCertificate.device_id).having(func.max(MdmCertificate.not_after) < limit)
        .execution_options(**ALL))).all()
    for device_id, _ in newest:
        device = await db.get(MdmDevice, device_id)
        if device is None or device.status != "enrolled" or not commands.is_apple(device):
            continue
        last = _when((device.state or {}).get("renewed"))
        if last is None or now - last > timedelta(days=7):
            await commands.enqueue(db, device, "renew")
            await db.commit()
            touch([device_id])
    rows = (await db.execute(select(MdmCertificate).where(
        MdmCertificate.purpose == "client", MdmCertificate.device_id.isnot(None), MdmCertificate.revoked_at.is_(None))
        .order_by(MdmCertificate.id).execution_options(**ALL))).scalars().all()
    latest = {(c.device_id, (c.detail or {}).get("section") or ""): c for c in rows}
    for (device_id, section), cert in latest.items():
        life = (cert.not_after - cert.not_before).days if cert.not_after and cert.not_before else 365
        if not section or cert.not_after is None or cert.not_after > now + timedelta(days=min(CLIENT_RENEW_DAYS, life // 3)):
            continue
        profile_id = section.partition("/")[0]
        for row in (await db.execute(select(MdmDeviceProfile).where(
                MdmDeviceProfile.device_id == device_id,
                MdmDeviceProfile.identifier.in_((f"{profiles.PREFIX}.p{profile_id}", f"ddm:{profile_id}")))
                .execution_options(**ALL))).scalars():
            if (row.detail or {}).get("round_for") != cert.serial:
                row.detail = {**(row.detail or {}), "round_for": cert.serial,
                              "cert_round": int((row.detail or {}).get("cert_round") or 0) + 1}
                await db.commit()
                touch([device_id])


async def _offline(db: AsyncSession) -> None:
    now, cache = datetime.utcnow(), {}
    for device in await _enrolled(db):
        if device.tenant_id not in cache:
            cache[device.tenant_id] = orgs.settings(await orgs.find(db, device.tenant_id))["offline_days"]
        days = (now - (device.last_seen_at or device.enrolled_at or now)).days
        if days >= cache[device.tenant_id]:
            await alerting.for_device(db, device, "offline", "warning", f"Seit {days} Tagen ohne Kontakt.")
        else:
            await alerting.resolve(db, alerting.device_kind(device, "offline"))
    await db.commit()


async def _expiries(db: AsyncSession) -> None:
    """Push-Zertifikat und Tokens gelten ein Jahr. Läuft eins ab, steht die ganze Verwaltung."""
    now = datetime.utcnow()
    items = [(f"mdm:push:{r.id}", "Push-Zertifikat von Apple", r.not_after, r.tenant_id) for r in (await db.execute(
        select(MdmPushCert).where(MdmPushCert.status == "active").execution_options(**ALL))).scalars()]
    names = {"ade": "Apple Business (Geräte)", "vpp": "Apple Business (Apps)", "amapi": "Google"}
    items += [(f"mdm:conn:{r.id}", names.get(r.kind, r.kind), r.expires_at, r.tenant_id) for r in (await db.execute(
        select(MdmConnection).execution_options(**ALL))).scalars()]
    for kind, title, end, tenant_id in items:
        days = (end - now).days if end else 999
        if days > 30:
            await alerting.resolve(db, kind, quiet=True)
            continue
        text = f"Gilt noch {days} Tage - bitte jetzt verlängern." if days >= 0 else "Ist abgelaufen."
        await alerting.raise_alert(db, kind, "critical" if days < 7 else "warning", title, text, link="/mdm/setup",
                                   tenant_id=tenant_id)
    await db.commit()


async def _connections(db: AsyncSession) -> None:
    from . import ade, vpp
    for row in (await db.execute(select(MdmConnection).where(MdmConnection.kind.in_(("ade", "vpp")),
                                                             MdmConnection.status != "new")
                                 .execution_options(**ALL))).scalars().all():
        try:
            await (ade.sync(db, row) if row.kind == "ade" else vpp.sync(db, row))
        except (ade.AdeError, vpp.VppError, store.StoreError) as exc:
            logger.warning("Abgleich mit Apple Business (%s): %s", row.id, exc)


async def cleanup(db: AsyncSession) -> None:
    now = datetime.utcnow()
    keep: Dict[Optional[int], int] = {}
    for org in (await db.execute(select(MdmOrg).execution_options(**ALL))).scalars():
        keep[org.tenant_id] = orgs.settings(org)["events_days"]
    for tenant_id, days in keep.items():
        mine = select(MdmDevice.id).where(groups.of_tenant(MdmDevice, tenant_id))
        for model, extra in ((MdmEvent, []), (MdmCommand, [MdmCommand.status.in_(("done", "error", "canceled"))])):
            await db.execute(delete(model).where(model.device_id.in_(mine), model.created_at < now - timedelta(days=days),
                                                 *extra).execution_options(synchronize_session=False, **ALL))
    await devicelogs.cleanup(db)
    await mediabackup.cleanup(db)
    await databackup.cleanup(db)
    await appbackup.cleanup(db)
    # Bestandsabfragen füllen den Verlauf sonst im Stundentakt.
    await db.execute(delete(MdmCommand).where(
        MdmCommand.origin == "system", MdmCommand.status.in_(("done", "canceled")),
        MdmCommand.created_at < now - timedelta(days=14)).execution_options(synchronize_session=False, **ALL))
    await db.execute(delete(MdmChallenge).where(MdmChallenge.expires_at < now - timedelta(days=30))
                     .execution_options(synchronize_session=False, **ALL))
    for command in (await db.execute(select(MdmCommand).where(
            MdmCommand.status == commands.APPROVAL, MdmCommand.expires_at < now).execution_options(**ALL))).scalars():
        commands.finish(command, "canceled", error="Niemand hat rechtzeitig freigegeben.")
    await db.commit()


async def _reconcile_all(db: AsyncSession) -> None:
    touch((await db.execute(select(MdmDevice.id).where(MdmDevice.status == "enrolled")
                            .execution_options(**ALL))).scalars().all())


async def _evaluate_all(db: AsyncSession) -> None:
    for device_id in (await db.execute(select(MdmDevice.id).where(MdmDevice.status == "enrolled")
                                       .execution_options(**ALL))).scalars().all():
        device = (await db.execute(select(MdmDevice).where(MdmDevice.id == device_id).with_for_update()
                                   .execution_options(**ALL))).scalar_one_or_none()
        if device is not None:
            await evaluate(db, device)
        await db.commit()


async def _android_agent(db: AsyncSession) -> None:
    """Neue Fassung der Verwaltungs-App oder ihrer Zusatz-App? Die Geräte aktualisieren sich dann selbst."""
    enrolled = select(MdmDevice.id).where(MdmDevice.platform == "android", MdmDevice.status == "enrolled")
    # Auch wer erst eingeladen ist, soll die neueste Fassung laden - gerade dann, wenn die alte nicht durchkam.
    invited = select(MdmEnrollment.id).where(
        MdmEnrollment.platform == "android", MdmEnrollment.revoked.isnot(True),
        or_(MdmEnrollment.expires_at.is_(None), MdmEnrollment.expires_at > datetime.utcnow()),
        or_(MdmEnrollment.max_uses == 0, MdmEnrollment.uses < MdmEnrollment.max_uses))
    for query in (enrolled, invited):
        if (await db.execute(query.limit(1).execution_options(**ALL))).first() is not None:
            return await _fetch_agent(db)


async def fetch_addon() -> None:
    """Gerade wurden SMS eingeschaltet und die Zusatz-App fehlt noch: gleich holen statt erst beim nächsten Takt."""
    tenancy.set_scope(None)
    async with async_session() as db:
        await _fetch_agent(db)


async def _fetch_agent(db: AsyncSession) -> None:
    from . import agentapk
    before = await agentapk.public(db)
    try:
        await agentapk.refresh(db)
    except agentapk.AgentError:
        return
    after = await agentapk.public(db)
    if (after.get("sha256"), after["sms"].get("sha256")) != (before.get("sha256"), before["sms"].get("sha256")):
        touch(d.id for d in await _enrolled(db, MdmDevice.platform == "android"))


async def _versions(db: AsyncSession) -> None:
    if (await db.execute(select(MdmDevice.id).where(MdmDevice.platform != "android").limit(1)
                         .execution_options(**ALL))).first():
        await osupdates.refresh(db)


MINUTE = 60
TASKS = [(MINUTE, _push_again), (2 * MINUTE, _watch_apps), (10 * MINUTE, _inventory), (10 * MINUTE, _evaluate_all),
         (60 * MINUTE, _offline), (60 * MINUTE, _versions), (120 * MINUTE, _reconcile_all),
         (180 * MINUTE, _connections), (360 * MINUTE, _certificates), (360 * MINUTE, _expiries),
         (720 * MINUTE, _android_agent),
         (1440 * MINUTE, cleanup)]


async def loop() -> None:
    from .. import modules
    tenancy.set_scope(None)
    due = {task: time.monotonic() + 30 + 5 * i for i, (_, task) in enumerate(TASKS)}
    while True:
        await modules.wait_active("mdm")
        for every, task in TASKS:
            if due[task] > time.monotonic():
                continue
            due[task] = time.monotonic() + every
            try:
                async with async_session() as db:
                    await task(db)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("MDM-Aufgabe %s fehlgeschlagen", task.__name__)
        await asyncio.sleep(15)


async def group_changed(db: AsyncSession, group: MdmGroup) -> None:
    """Nach einer neuen Regel: Mitglieder neu bestimmen (ohne commit)."""
    if group.kind != "dynamic":
        return
    for device in (await db.execute(select(MdmDevice).where(groups.of_tenant(MdmDevice, group.tenant_id))
                                    .execution_options(**ALL))).scalars().all():
        await groups.refresh(db, device, [group])
