# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.29.22.30.00
# Beschreibung: RIMPERIO - Android: Registrierung, Soll-Zustand, Befehle und Rückmeldungen
# ==============================================================================
"""
Auf einem Android-Gerät arbeitet die eigene Verwaltungs-App (android-agent/ in
RIMPERIO-App) - als Besitzer des Geräts (``owner``) oder des Arbeitsprofils
(``work``), oder als gewöhnliche App im privaten Bereich (``app``). Ohne Google
dazwischen: Sie spricht nur mit diesem Server.

Ablauf
------
* **Registrieren** (``enroll``): Einladungscode gegen einen Geräteschlüssel.
  Gespeichert ist nur dessen Abdruck.
* **Melden** (``checkin``): Das Gerät schickt Stand, Ergebnisse und den Stand
  des Soll-Zustands, den es hat. Zurück kommen offene Befehle und - nur wenn
  sich etwas geändert hat - der ganze neue Soll-Zustand.
* **Warten** (``/android/wait``): Eine offene Verbindung statt Googles Push.
  Was hier geschieht, ist nach Bruchteilen einer Sekunde auf dem Gerät. Dafür
  muss die App dauernd laufen, darum nur auf Wunsch (``android_live``), auf
  Kindergeräten bei eingeschaltetem Bildschirm und im Verloren-Modus.

Der Soll-Zustand liegt nirgends, er wird bei jeder Meldung aus den
Zuweisungen gerechnet (``desired``); seine Prüfsumme sagt, ob sich etwas
geändert hat.
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import agentwake, tenancy
from ..family import engine as family
from ..models import (MdmApp, MdmCertificate, MdmCommand, MdmDevice, MdmDeviceApp, MdmDeviceProfile, MdmEnrollment,
                      MdmOrg, MdmProfile)
from . import (agentapk, androidpolicy, appbackup, appcontrol, apps, catalog, commands, controls, databackup, devicelogs, groups,
               inventory, links, pki, profiles, store, transfer)
from . import org as orgs

ALL = tenancy.ALL_TENANTS
logger = logging.getLogger("rimperio.mdm.android")
RESEND_AFTER = timedelta(minutes=3)
RESEND_LONG = timedelta(hours=2)                 # laufen im Hintergrund, das Ergebnis kommt später
LONG = ("app_backup", "app_restore", "file_restore", "data_restore")
MAX_ATTEMPTS = 6
CHECKIN_MINUTES = 15
MOVING = "Gerät (Umzug)"                         # legt Einladungen für den Umzug aus einem Arbeitsprofil an
NO_PROFILE = "geht ohne Arbeitsprofil nicht - Android erlaubt das nur bei vollständiger Verwaltung"


class Refused(Exception):
    """``status`` geht ans Gerät: 401 = unbekannt, 410 = entlassen (es räumt sich selbst auf)."""

    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status, self.text = status, text


def _text(value: Any, size: int) -> str:
    return "".join(c for c in str(value if value is not None else "") if c >= " ")[:size].strip()


def _number(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


# =============================================================================
# Wer ist dran?
# =============================================================================
def wait_id(device_id: int) -> int:
    """agentwake kennt Rechner (positive Nummern); Handys bekommen den negativen Bereich."""
    return -device_id


_asked: Set[int] = set()        # sollen sich auch ohne Auftrag melden; wie agentwake nur im Arbeitsspeicher


def ask(device: MdmDevice) -> bool:
    """Das Handy soll jetzt sagen, was gerade gilt. False = es hält gerade keine Verbindung."""
    _asked.add(device.id)
    return wake(device)[0]


def wake(device: MdmDevice) -> Tuple[bool, str]:
    agentwake.notify(wait_id(device.id), delay=0.2)
    if agentwake.is_live(wait_id(device.id)):
        return True, ""
    return False, f"Das Gerät hält gerade keine Verbindung. Es meldet sich etwa alle {CHECKIN_MINUTES} Minuten, im Ruhezustand später."


async def identify(db: AsyncSession, header: str, *, lock: bool = False) -> Tuple[MdmDevice, MdmOrg]:
    kind, _, token = (header or "").partition(" ")
    if kind.lower() != "bearer" or len(token) < 32:
        raise Refused(401, "Ohne Geräteschlüssel")
    digest = pki.digest(token.strip())
    query = select(MdmDevice).where(MdmDevice.token_hash == digest).execution_options(**ALL)
    device = (await db.execute(query.with_for_update() if lock else query)).scalar_one_or_none()
    if device is None:
        gone = (await db.execute(select(MdmCertificate.id).where(
            MdmCertificate.fingerprint == digest, MdmCertificate.purpose == "android", MdmCertificate.released.is_(True))
            .execution_options(**ALL))).first()
        raise Refused(410 if gone else 401, "Nicht mehr verwaltet" if gone else "Unbekannter Geräteschlüssel")
    if device.status not in ("enrolled", "wiping"):
        raise Refused(410, "Nicht mehr verwaltet")
    org = await orgs.find(db, device.tenant_id)
    if org is None:
        raise Refused(503, "Mandant nicht eingerichtet")
    return device, org


# =============================================================================
# Registrieren
# =============================================================================
async def enroll_device(db: AsyncSession, data: Dict[str, Any]) -> Dict[str, Any]:
    from . import engine, enroll
    from .. import journal
    row = await enroll.find(db, str(data.get("code") or ""))
    if row is not None:
        row = (await db.execute(select(MdmEnrollment).where(MdmEnrollment.id == row.id).with_for_update()
                                .execution_options(populate_existing=True, **ALL))).scalar_one_or_none()
    reason = enroll.usable(row)
    if reason:
        raise Refused(403, reason)
    if row.platform == "apple" or row.channel in ("user", "device") and row.platform != "any":
        raise Refused(403, "Diese Einladung ist für ein iPhone oder iPad.")
    org = await orgs.ensure(db, row.tenant_id)
    channel, wanted = data.get("mode") if data.get("mode") in ("owner", "app") else "work", enroll.android_channel(org, row.channel)
    anyway = channel == "owner" and row.channel == "device"         # Einladung für alle Systeme: auch vollständig verwaltet
    if wanted == "owner" and channel != "owner":
        raise Refused(403, "Diese Einladung verlangt ein vollständig verwaltetes Gerät. Es muss dafür beim ersten "
                           "Einschalten eingerichtet werden.")
    if wanted == "app" and channel == "work":
        raise Refused(403, "Diese Einladung ist für die Verwaltung ohne Arbeitsprofil. Bitte das Arbeitsprofil entfernen und den "
                           "Link im privaten Bereich öffnen.")
    if wanted == "app" and channel == "owner" and not anyway and enroll.ownership(org, row) == "personal":
        raise Refused(403, "Diese Einladung ist für ein Handy, das der Person selbst gehört. Vollständig verwaltet darf es dafür nicht sein.")
    if wanted == "work" and channel != "work" and not anyway:
        raise Refused(403, "Diese Einladung ist für ein Arbeitsprofil auf einem eigenen Gerät.")
    info, now = data.get("info") or {}, datetime.utcnow()
    serial, ident = _text(info.get("serial"), 64), _text(data.get("ident"), 128)
    if not ident:
        raise Refused(400, "Die Kennung des Geräts fehlt")
    # Dasselbe Handy behält seinen Eintrag, auch wenn es inzwischen vollständig verwaltet ist oder es nicht mehr ist.
    query = select(MdmDevice).where(groups.of_tenant(MdmDevice, row.tenant_id), MdmDevice.platform == "android",
                                    MdmDevice.channel == "work" if channel == "work" else MdmDevice.channel.in_(("app", "owner")),
                                    or_(MdmDevice.udid == ident, MdmDevice.serial == serial) if serial else MdmDevice.udid == ident)
    device = (await db.execute(query.order_by(MdmDevice.id.desc()).limit(1).execution_options(**ALL))).scalar_one_or_none()
    if device is None:
        device = MdmDevice(tenant_id=row.tenant_id, platform="android", channel=channel, state={})
        db.add(device)
    else:
        await commands.cancel_open(db, device.id, "Das Gerät wurde neu registriert.")
        for known in (await db.execute(select(MdmDeviceProfile).where(MdmDeviceProfile.device_id == device.id)
                                       .execution_options(**ALL))).scalars():
            await db.delete(known)
        await _release_token(db, device, org)
        await controls.renew(db, device)
        device.channel = channel
    token = secrets.token_urlsafe(40)
    device.udid, device.serial, device.token_hash = ident, serial, pki.digest(token)
    device.ownership = "personal" if channel == "work" else enroll.ownership(org, row)
    device.supervised, device.enrollment_id = channel == "owner", row.id
    device.user_name, device.user_email = row.user_name or device.user_name or "", row.user_email or device.user_email or ""
    device.status, device.status_reason, device.enrolled_at, device.unenrolled_at = "enrolled", "", now, None
    device.compliance, device.compliance_detail, device.violation_since = "unknown", [], None
    device.lost_mode, device.location, device.push, device.push_error = False, None, {"kind": "agent"}, ""
    device.last_seen_at = now
    device.state = {"groups": row.group_ids or []}
    row.uses, row.last_used_at = (row.uses or 0) + 1, now
    await db.flush()
    await _apply_info(db, device, org, info)
    if not device.name:
        device.name = f"{device.model or 'Android'}{' ' + serial[-4:] if serial else ''}"[:255]
    from ..models import MdmGroupMember
    for group_id in row.group_ids or []:
        if (await db.execute(select(MdmGroupMember.id).where(MdmGroupMember.group_id == int(group_id),
                                                             MdmGroupMember.device_id == device.id))).first() is None:
            db.add(MdmGroupMember(group_id=int(group_id), device_id=device.id))
    before = await _replace(db, device, org, (row.options or {}).get("replaces"))
    effects = await family.join(db, device, (row.options or {}).get("child_id"))
    enroll.track(row, "done", device=device.name)
    commands.event(db, device, "enroll", "Registrierung abgeschlossen.")
    await engine.reconcile(db, device, org=org)
    await db.commit()
    effects.mdm.discard(device.id)
    effects.fire()
    if before is not None:
        wake(before)
    who = f" ({device.user_name})" if device.user_name else ""
    journal.fire(category="mdm", event="device.enrolled", actor=device.user_name or "Gerät",
                 message=f"{device.name}{who} ist jetzt verwaltet.")
    return {"device_id": device.id, "token": token, "org": orgs.display_name(org), "ownership": device.ownership}


async def _replace(db: AsyncSession, device: MdmDevice, org: MdmOrg, known: Any) -> Optional[MdmDevice]:
    """Umstellung: Das neue Gerät übernimmt Notiz und Gruppen, der Vorgänger geht (ohne commit).

    Ein Arbeitsprofil bekommt dafür „Verwaltung beenden“ und löscht sich selbst - nur sich, nichts Privates.
    """
    from . import apple
    from ..models import MdmGroup, MdmGroupMember
    if not isinstance(known, int) or known == device.id:
        return None
    before = (await db.execute(select(MdmDevice).where(MdmDevice.id == known, groups.of_tenant(MdmDevice, device.tenant_id),
                                                       MdmDevice.platform == "android").with_for_update()
                               .execution_options(**ALL))).scalar_one_or_none()
    if before is None:
        return None
    device.note = device.note or before.note
    await db.flush()
    mine = select(MdmGroupMember.group_id).where(MdmGroupMember.device_id == device.id)
    for group_id in (await db.execute(select(MdmGroupMember.group_id).join(MdmGroup, MdmGroup.id == MdmGroupMember.group_id).where(
            MdmGroupMember.device_id == before.id, MdmGroup.kind == "static", MdmGroupMember.group_id.not_in(mine))
            .execution_options(**ALL))).scalars().all():
        db.add(MdmGroupMember(group_id=group_id, device_id=device.id))
    if before.status != "enrolled":
        return None
    before.state = {**(before.state or {}), "replaced": device.id}    # das ist gewollt - dafür kein Alarm
    commands.event(db, before, "replaced", f"Umgestellt: Das Handy ist jetzt als „{device.name}“ angemeldet.")
    if before.channel == "work":
        await commands.enqueue(db, before, "unenroll")
        return before
    await apple.unenrolled(db, before, f"Ersetzt durch „{device.name}“.")
    await _release_token(db, before, org)
    return None


async def move(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> Dict[str, Any]:
    """Umzug auf Knopfdruck am Gerät: Das alte Arbeitsprofil holt sich selbst die Einladung für den privaten Bereich.

    Nur in der Familie. Die Einladung gilt einen Tag und genau einmal; meldet sich das Handy damit an, geht das Arbeitsprofil.
    """
    from . import enroll
    if device.channel != "work" or not orgs.is_home(org):
        raise Refused(403, "Dieses Arbeitsprofil gehört zu einer Firma und bleibt.")
    for row in (await db.execute(select(MdmEnrollment).where(
            groups.of_tenant(MdmEnrollment, device.tenant_id), MdmEnrollment.created_by == MOVING, MdmEnrollment.uses == 0,
            MdmEnrollment.revoked.is_(False)).execution_options(**ALL))).scalars():
        if (row.options or {}).get("replaces") == device.id:         # ein früherer Versuch
            row.revoked = True
    row, token = await enroll.create(db, org, {
        "platform": "android", "channel": "app", "label": "Umzug in den privaten Bereich", "user_name": device.user_name,
        "user_email": device.user_email, "days": 1, "replaces": device.id}, MOVING)
    commands.event(db, device, "move", "Umzug in den privaten Bereich begonnen.")
    await db.commit()
    return {"link": link(org, token), "url": links.url(org, f"/api/mdm/enroll/{token}")}


async def note_failure(db: AsyncSession, code: str, text: str, info: Any = None) -> None:
    """Abgewiesene Anmeldung an der Einladung vermerken, damit der Grund im Web steht."""
    from . import enroll
    row = await enroll.find(db, code)
    if not enroll.usable(row):
        enroll.track(row, "failed", text, _named(info))
        await db.commit()


def _named(info: Any) -> str:
    info = info if isinstance(info, dict) else {}
    maker, model, version = (_text(info.get(k), 60) for k in ("manufacturer", "model", "os_version"))
    name = model if model.lower().startswith(maker.lower()) else f"{maker[:1].upper()}{maker[1:]} {model}".strip()
    return f"{name} · Android {version}" if name and version else name


async def progress(db: AsyncSession, data: Dict[str, Any]) -> Dict[str, Any]:
    """Die Verwaltungs-App meldet, wie weit sie ist - lange bevor es ein Gerät gibt. Ausweis ist der Einladungscode.

    Die Antwort sagt ihr, wie es weitergeht. Ein Arbeitsprofil legt sie nur an, wenn hier beides steht: ``channel``
    work und ``mode`` company.
    """
    from . import enroll
    row = await enroll.find(db, str(data.get("code") or ""))
    reason = enroll.usable(row)
    if reason:
        raise Refused(403, reason)
    step = str(data.get("step") or "")
    if step not in enroll.FROM_APP:
        raise Refused(400, "Unbekannter Schritt")
    org = await orgs.ensure(db, row.tenant_id)
    channel = enroll.android_channel(org, row.channel)
    if channel == "app" and "app" not in (data.get("can") or []):
        # Ältere Fassungen legten trotzdem ein Arbeitsprofil an.
        text = "Die Verwaltungs-App auf dem Gerät ist zu alt. Bitte auf der Seite der Einladung neu laden und darüber installieren."
        enroll.track(row, "failed", text, _named(data.get("info")))
        await db.commit()
        raise Refused(403, text)
    enroll.track(row, step, _text(data.get("text"), 500), _named(data.get("info")))
    await db.commit()
    return {"org": orgs.display_name(org), "channel": channel, "ownership": enroll.ownership(org, row),
            "mode": orgs.settings(org)["mode"]}


async def _release_token(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> None:
    """Alter Schlüssel: Meldet sich damit noch jemand, erfährt er, dass er entlassen ist."""
    if not device.token_hash:
        return
    now = datetime.utcnow()
    db.add(MdmCertificate(tenant_id=device.tenant_id, org_id=org.id, device_id=None, purpose="android", serial="",
                          subject=(device.name or "")[:255], fingerprint=device.token_hash, not_before=now,
                          not_after=now + timedelta(days=730), revoked_at=now, released=True, detail={}))
    device.token_hash = ""


async def release(db: AsyncSession, device: MdmDevice) -> None:
    """Vor dem Löschen des Eintrags (ohne commit)."""
    org = await orgs.find(db, device.tenant_id)
    if org is not None and device.status in ("enrolled", "wiping"):
        await _release_token(db, device, org)


# =============================================================================
# Soll-Zustand
# =============================================================================
def sections(profile: MdmProfile, device: MdmDevice) -> Tuple[List[dict], Dict[str, str]]:
    """(passende Bausteine, {Baustein: Grund, warum nicht})"""
    good, skipped = [], {}
    if device.channel == "app":
        return [], {section.get("id", ""): NO_PROFILE for section in profile.content or []}
    for section in profile.content or []:
        item = catalog.get(section.get("type", ""))
        if item is None or item["platform"] != "android":
            skipped[section.get("id", "")] = "unbekannter Baustein"
            continue
        reason = androidpolicy.describe(item, os_version=device.os_version or "", owner=device.channel == "owner")
        if reason:
            skipped[section["id"]] = reason
        else:
            good.append(section)
    return good, skipped


async def _build(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned
                 ) -> Tuple[androidpolicy.Builder, Dict[str, str]]:
    from . import engine
    builder, errors = androidpolicy.Builder(device.os_version or "", device.channel == "owner"), {}
    known = profiles.variables(device, org)
    for profile in engine._active_profiles(device, assigned):
        hidden = await store.get_json(db, f"profile/{profile.id}")
        for section in sections(profile, device)[0]:
            key = f"{profile.id}/{section['id']}"
            try:
                values = profiles.substitute(catalog.join_secrets(section.get("values") or {}, hidden), known)
                builder.add(key, section["type"], values, section["id"])
            except (ValueError, KeyError, pki.PkiError) as exc:
                errors[key] = str(exc)[:300] or type(exc).__name__
    for kind, values in (await controls.sections(db, device)).items():      # Schalter nur für dieses Gerät
        builder.add(f"controls/{kind}", kind, values, "controls")
    return builder, errors


async def _apps(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned) -> List[Dict[str, Any]]:
    """Apps, um die sich das Gerät kümmern soll."""
    from . import engine
    if not assigned.apps:
        return []
    wanted = (await db.execute(select(MdmApp).where(MdmApp.id.in_(list(assigned.apps))).order_by(MdmApp.id)
                               .execution_options(**ALL))).scalars().all()
    requested = set((device.state or {}).get("requested_apps") or [])
    out = []
    for app in wanted:
        intent = assigned.apps[app.id]
        if not app.identifier or app.kind == "web" or engine.app_obstacle(app, device):
            continue
        if intent == "available":
            if app.id not in requested:
                continue
            intent = "required"
        entry: Dict[str, Any] = {"id": app.id, "package": app.identifier, "name": app.name, "kind": app.kind,
                                 "intent": intent}
        if intent != "remove":
            options = app.options or {}
            entry["config"] = await apps.config_for(db, app, device, org)
            entry["remove_on_unenroll"] = bool(options.get("remove_on_unenroll", True))
            if app.kind == "enterprise":
                entry.update(version_code=int(app.version_code or 0), version=app.version or "",
                             sha256=(app.file or {}).get("sha256") or "", size=(app.file or {}).get("size") or 0,
                             url=f"/api/mdm/android/apps/{app.id}/apk")
        out.append(entry)
    return out


def connection(settings: Dict[str, Any], guarded: bool) -> Dict[str, bool]:
    """Hält die App eine Verbindung offen? ``guarded``: Kindersicherung - eine Pause soll sofort gelten, aber nur, solange jemand
    das Handy benutzt (``awake``)."""
    live = bool(settings["android_live"])
    return {"instant": live or guarded, "awake": guarded and not live}


async def desired(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: Optional[groups.Assigned] = None
                  ) -> Tuple[Dict[str, Any], str, androidpolicy.Builder, Dict[str, str]]:
    """(Soll-Zustand, Prüfsumme, Übersetzer, Fehler je Baustein)"""
    assigned = assigned or await groups.assigned(db, device)
    builder, errors = await _build(db, device, org, assigned)
    policy, settings = builder.policy(), orgs.settings(org)
    policy["apps"] = await _apps(db, device, org, assigned)
    appcontrol.merge(policy, device)
    if assigned.update is not None and device.channel == "owner":
        policy["updates"] = assigned.update.config or {}
    policy["org"] = {"name": orgs.display_name(org), "phone": org.phone or "", "email": org.email or "",
                     "support_url": settings["support_url"], "note": org.note or ""}
    child = await family.for_android(db, device)
    if child is not None:
        policy["family"] = child
    saving = await appbackup.for_android(db, device, org)
    if saving is not None:
        policy["app_backup"] = saving
    moving = await transfer.for_android(db, device)
    if moving is not None:
        policy["transfer"] = moving
    # Googles eigene Sicherung ist auf verwalteten Geräten ab Werk aus. In der Familie bleibt sie an: Sie allein kennt das Innere der Apps.
    if device.channel == "owner" and settings["mode"] == "home" and "backup_service" not in (policy.get("off") or []):
        policy["backup"] = True
    policy["report"] = {"apps": "all" if child is not None or saving is not None or inventory.personal_apps_allowed(device, org) else "managed",
                        **connection(settings, device.channel == "owner" and child is not None), "minutes": CHECKIN_MINUTES,
                        **devicelogs.wanted(device, settings)}
    if device.channel == "app":                 # soll die App nach dem Standort fragen, volle Verwaltung anbieten?
        policy["report"]["locate"] = settings["location"] == "always" and device.ownership != "personal"
        policy["report"]["full"] = device.ownership != "personal"
    steering = await controls.for_android(db, device)
    if steering is not None:
        policy["controls"] = steering
    if device.channel == "work" and settings["mode"] == "home":
        policy["obsolete"] = True               # Arbeitsprofil von früher: Die App bietet an, es zu entfernen
    agent = await agentapk.info(db)
    if agent.get("sha256"):
        policy["agent"] = {k: agent[k] for k in ("version", "version_code", "sha256", "size")}
    token = hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]
    return policy, token, builder, errors


async def _rows(db: AsyncSession, device: MdmDevice) -> Dict[str, MdmDeviceProfile]:
    return {r.identifier: r for r in (await db.execute(select(MdmDeviceProfile).where(
        MdmDeviceProfile.device_id == device.id).execution_options(**ALL))).scalars()}


async def reconcile(db: AsyncSession, device: MdmDevice, org: MdmOrg, assigned: groups.Assigned, retry: bool) -> None:
    """Zeilen für die Oberfläche nachziehen und merken, welchen Stand das Gerät haben soll (ohne commit)."""
    from . import engine
    _, token, builder, errors = await desired(db, device, org, assigned)
    state = dict(device.state or {})
    if retry:
        state["apply_again"] = secrets.token_hex(4)
    state["policy"] = token
    device.state = state
    current = state.get("policy_have") == token and not retry
    report = dict(state.get("report") or {}) if current else {}
    rows, want = await _rows(db, device), set()
    for profile in engine._active_profiles(device, assigned):
        good, skipped = sections(profile, device)
        identifier = f"android:{profile.id}"
        want.add(identifier)
        row = rows.get(identifier)
        if row is None:
            row = MdmDeviceProfile(device_id=device.id, identifier=identifier, profile_id=profile.id, detail={})
            db.add(row)
        for section in good:
            note = builder.notes.get(f"{profile.id}/{section['id']}")
            if note:
                skipped[section["id"]] = note
        states, texts = [], []
        for section in good:
            key = f"{profile.id}/{section['id']}"
            state_, text = ("failed", errors[key]) if key in errors else \
                androidpolicy.section_state(builder.parts.get(key) or [], report) if current else ("pending", "")
            states.append(state_)
            if text:
                texts.append(f"{catalog.title(section['type'])}: {text}")
        row.profile_id, row.want_hash = profile.id, token
        row.have_hash = token if current else row.have_hash or ""
        if (row.detail or {}).get("skipped") != skipped:
            row.detail = {**(row.detail or {}), "skipped": skipped}
        if not good:
            row.status, row.error = "skipped", "Ohne Arbeitsprofil wirken Richtlinien nicht." if device.channel == "app" else \
                "Kein Baustein passt zu diesem Gerät."
        else:
            row.status, row.error = androidpolicy.profile_state(states), "; ".join(texts)[:1000]
    for identifier, row in rows.items():
        if identifier not in want:
            await db.delete(row)
    await _app_rows(db, device, assigned, retry)


async def _app_rows(db: AsyncSession, device: MdmDevice, assigned: groups.Assigned, retry: bool) -> None:
    from . import engine
    if not assigned.apps:
        return
    rows = {r.identifier: r for r in await engine.app_rows(db, device)}
    requested = set((device.state or {}).get("requested_apps") or [])
    for app in (await db.execute(select(MdmApp).where(MdmApp.id.in_(list(assigned.apps))).execution_options(**ALL))).scalars():
        intent, row = assigned.apps[app.id], rows.get(app.identifier)
        if not app.identifier or app.kind == "web":
            continue
        if intent == "remove":
            if row is not None and row.installed and row.status not in ("removing", "failed"):
                row.status, row.app_id = "removing", app.id
            continue
        if intent == "available" and app.id not in requested and row is None:
            continue
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=app.identifier, name=app.name, status="pending",
                               installed=False, managed=False, tries=0, revision=0, license="")
            db.add(row)
        row.app_id = app.id
        if intent == "available" and app.id not in requested:
            continue
        problem = engine.app_obstacle(app, device)
        if problem:
            row.status, row.error = "failed", problem
        elif retry and row.status == "failed":
            row.status, row.error = "pending", ""


def pending(device: MdmDevice) -> bool:
    state = device.state or {}
    return state.get("policy") != state.get("policy_have") or bool(state.get("apply_again"))


async def has_work(db: AsyncSession, device: MdmDevice) -> bool:
    """Lohnt es sich für das Gerät, sich jetzt zu melden?"""
    if device.id in _asked or pending(device):
        return True
    return any(c.status != "sent" or _again(c) for c in await commands.open_commands(db, device.id))


def _again(command: MdmCommand) -> bool:
    """Zugestellt, aber lange ohne Antwort."""
    if command.kind == transfer.KIND:           # steht im Soll-Zustand, bis das Handy „fertig“ meldet
        return False
    wait = RESEND_LONG if command.kind in LONG else RESEND_AFTER
    return bool(command.sent_at and datetime.utcnow() - command.sent_at >= wait)


# =============================================================================
# Melden
# =============================================================================
async def checkin(db: AsyncSession, device: MdmDevice, org: MdmOrg, data: Dict[str, Any]) -> Dict[str, Any]:
    from . import engine
    now, before = datetime.utcnow(), device.os_version
    device.last_seen_at, device.push_error = now, ""
    _asked.discard(device.id)
    for result in (data.get("results") or [])[:100]:
        if isinstance(result, dict):
            await _result(db, org, device, result)
    if device.status not in ("enrolled", "wiping"):
        await db.commit()
        return {"released": True}
    if data.get("partial"):                     # Zwischenstand: nur Ergebnisse, dafür keine neuen Aufträge
        if isinstance(data.get("app_states"), dict):
            await _apply_app_states(db, device, data["app_states"])
        await db.commit()
        return {"commands": []}
    if isinstance(data.get("info"), dict):
        await _apply_info(db, device, org, data["info"])
    if data.get("mode") == "owner" and device.channel == "app" and device.ownership != "personal":
        _promote(db, device, data.get("info") or {})
    await controls.from_android(db, device, data.get("controls"))
    databackup.note_states(device, data.get("saves"))
    if isinstance(data.get("apps"), list):
        await _apply_apps(db, device, org, data["apps"])
    if isinstance(data.get("details"), list):
        await devicelogs.save_details(db, device, org, data["details"])
    if isinstance(data.get("app_states"), dict):
        await _apply_app_states(db, device, data["app_states"])
    state = dict(device.state or {})
    if data.get("policy"):
        state["policy_have"] = _text(data["policy"], 64)
        if isinstance(data.get("report"), dict):
            state["report"] = {str(k)[:160]: _text(v, 300) for k, v in list(data["report"].items())[:2000]}
        if state.get("apply_again") and state["apply_again"] == data.get("applied"):
            state.pop("apply_again")
        device.state = state
    effects = await family.from_android(db, device, data.get("family"))
    if device.os_version != before:
        commands.event(db, device, "os", f"Jetzt Android {device.os_version}.")
    await engine.reconcile(db, device, org=org)
    await engine.evaluate(db, device, org=org)
    out: Dict[str, Any] = {"commands": await _next(db, device, org)}
    policy, token, _, _ = await desired(db, device, org)
    again = (device.state or {}).get("apply_again")
    if token != _text(data.get("policy"), 64) or again:
        out["policy"] = {**policy, "token": token, "again": again or ""}
        tls_ca = orgs.settings(org)["tls_ca"]
        if tls_ca:
            out["policy"]["tls_ca"] = tls_ca
    hours = orgs.settings(org)["inventory_hours"]
    if device.inventory_at is None or now - device.inventory_at > timedelta(hours=hours):
        out["want"] = ["apps"]
    if "details" in (data.get("can") or []) and await devicelogs.details_due(db, device, org, now - timedelta(hours=hours)):
        out["want"] = [*out.get("want", []), "details"]
    await db.commit()
    effects.mdm.discard(device.id)              # bekommt den neuen Stand mit dieser Antwort
    effects.fire()
    return out


def _promote(db: AsyncSession, device: MdmDevice, info: Dict[str, Any]) -> None:
    """Volle Verwaltung ohne Zurücksetzen: Die Person hat sie am Handy eingerichtet und bestätigt. Der Eintrag bleibt derselbe."""
    from .. import journal
    device.channel, device.supervised = "owner", True
    device.serial = device.serial or _text(info.get("serial"), 64)
    commands.event(db, device, "owner", "Jetzt vollständig verwaltet. Eingerichtet und bestätigt am Handy.")
    journal.fire(category="mdm", event="device.owner", actor=device.user_name or "Gerät",
                 message=f"{device.name} ist jetzt vollständig verwaltet.")


async def _next(db: AsyncSession, device: MdmDevice, org: MdmOrg) -> List[Dict[str, Any]]:
    now, out = datetime.utcnow(), []
    for command in await commands.open_commands(db, device.id):
        if command.expires_at and command.expires_at < now:
            commands.finish(command, "canceled", error="Zu spät: Das Gerät war nicht rechtzeitig erreichbar.")
            continue
        if command.status == "sent" and command.sent_at and not _again(command):
            continue
        if command.kind == transfer.KIND:
            command.status, command.sent_at = "sent", now
            continue
        if (command.attempts or 0) >= MAX_ATTEMPTS:
            commands.finish(command, "error", error="Das Gerät beantwortet diesen Befehl nicht.")
            continue
        if command.kind == "sync":                                  # ist mit dieser Meldung schon geschehen
            commands.finish(command, "done")
            continue
        command.status, command.sent_at, command.attempts = "sent", now, (command.attempts or 0) + 1
        if command.kind == "wipe":
            device.status, device.status_reason = "wiping", "Wird zurückgesetzt."
        out.append({"uuid": command.uuid, "kind": command.kind, "values": commands.plain(command.payload or {})})
    return out


async def _result(db: AsyncSession, org: MdmOrg, device: MdmDevice, message: Dict[str, Any]) -> None:
    from . import apple
    command = (await db.execute(select(MdmCommand).where(
        MdmCommand.uuid == str(message.get("uuid") or ""), MdmCommand.device_id == device.id)
        .execution_options(**ALL))).scalar_one_or_none()
    if command is None or command.status not in commands.OPEN:
        return
    error, values = _text(message.get("error"), 1000), message.get("result") if isinstance(message.get("result"), dict) else {}
    if error:
        commands.finish(command, "error", error=error)
        if command.kind == "wipe" and device.status == "wiping":
            device.status, device.status_reason = "enrolled", ""
        if command.kind == "app_restore":
            commands.event(db, device, "app_restore", f"„{(command.payload or {}).get('name')}“ ließ sich nicht wiederherstellen: {error}",
                           level="error")
        if command.kind == "file_restore":
            commands.event(db, device, "file_restore", f"Dateien ließen sich nicht zurückholen: {error}", level="error")
        if command.kind == "data_restore":
            commands.event(db, device, "data_restore", f"{(command.payload or {}).get('name')}: Zurückholen ging nicht. {error}", level="error")
        return
    commands.finish(command, "done")
    kind = command.kind
    if kind == "wipe":
        await apple.unenrolled(db, device, "Zurückgesetzt.", status="wiped")
        await _release_token(db, device, org)
    elif kind == "unenroll":
        await apple.unenrolled(db, device, "Verwaltung beendet.")
        await _release_token(db, device, org)
    elif kind == "lost_on":
        device.lost_mode = True
    elif kind == "lost_off":
        device.lost_mode, device.location = False, None
    elif kind == "locate":
        lat, lon = _number(values.get("lat")), _number(values.get("lon"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            command.status, command.error = "error", "Das Gerät kennt seinen Standort gerade nicht."
            return
        device.location = {"lat": round(lat, 6), "lon": round(lon, 6), "accuracy": _number(values.get("accuracy")),
                           "at": _text(values.get("at"), 32) or datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
                           "source": "lost" if device.lost_mode else "request"}
        command.result = {"found": True}
    elif kind == "app_restore":
        commands.event(db, device, "app_restore", f"„{(command.payload or {}).get('name')}“ ist wiederhergestellt.")
        command.result = {"text": _text(values.get("text"), 500)}
    elif kind == "file_restore":
        command.result = {"text": _text(values.get("text"), 500)}
        commands.event(db, device, "file_restore", f"Dateien zurückgeholt: {command.result['text'] or 'fertig'}")
    elif kind == "data_restore":
        command.result = {"text": _text(values.get("text"), 500)}
        commands.event(db, device, "data_restore", f"{(command.payload or {}).get('name')}: {command.result['text'] or 'zurückgeholt'}")
    elif kind == "logs":
        command.result = {"text": str(values.get("text") or "")[-60_000:]}


async def gone(db: AsyncSession, device: MdmDevice, org: MdmOrg, reason: str) -> None:
    """Das Gerät meldet sich selbst ab (die Person hat das Arbeitsprofil entfernt)."""
    from . import apple
    await apple.unenrolled(db, device, reason)
    await _release_token(db, device, org)
    await db.commit()


# =============================================================================
# Bestand
# =============================================================================
INFO = ("sdk", "device", "brand", "hardware", "language", "time_zone", "carrier", "network", "ip", "wifi_ssid",
        "encryption", "bootloader", "uptime_hours", "ram_mb", "agent_live", "gms", "sim_country", "kernel",
        "battery_health", "battery_charging", "accounts", "kiosk")
SECURITY = ("PasscodePresent", "PasscodeCompliant", "encrypted", "rooted", "root_signs", "play_protect", "adb", "developer",
            "unknown_sources", "verified_boot", "bootloader_locked")


async def _apply_info(db: AsyncSession, device: MdmDevice, org: MdmOrg, info: Dict[str, Any]) -> None:
    for name, size in (("manufacturer", 64), ("model", 128), ("product", 64), ("os_version", 32), ("build", 64),
                       ("security_patch", 32), ("agent_version", 32), ("imei", 32), ("phone", 64)):
        if name in info:
            setattr(device, name, _text(info[name], size))
    if device.ownership == "personal":
        device.imei = device.phone = ""
    if device.manufacturer and device.model and not device.model.lower().startswith(device.manufacturer.lower()):
        device.model = f"{device.manufacturer[:1].upper()}{device.manufacturer[1:]} {device.model}"[:128]
    battery = _number(info.get("battery"))
    device.battery = int(battery) if battery is not None and 0 <= battery <= 100 else device.battery
    for name in ("storage_total", "storage_free"):
        if _number(info.get(name)) is not None:
            setattr(device, name, round(float(info[name]), 1))
    if "lost_mode" in info:
        device.lost_mode = bool(info["lost_mode"])
    known = {k: info[k] for k in INFO if k in info and isinstance(info[k], (str, int, float, bool, type(None)))}
    if known:
        device.info = {**(device.info or {}), **{k: _text(v, 200) if isinstance(v, str) else v for k, v in known.items()}}
    security = info.get("security")
    if isinstance(security, dict):
        device.security = {k: _text(v, 300) if isinstance(v, str) else v for k, v in security.items()
                           if k in SECURITY and isinstance(v, (bool, str, type(None)))}


async def _apply_apps(db: AsyncSession, device: MdmDevice, org: MdmOrg, items: List[Any]) -> None:
    from . import engine
    rows, ids, seen = {r.identifier: r for r in await engine.app_rows(db, device)}, await inventory.catalog_ids(db, device), set()
    everything = inventory.personal_apps_allowed(device, org) or appbackup.active(device, org) or await family.link_of(db, device.id) is not None
    for item in items[:5000]:
        if not isinstance(item, dict):
            continue
        identifier = _text(item.get("package"), 255)
        if not identifier or identifier in seen or not (everything or item.get("managed") or identifier in ids):
            continue
        seen.add(identifier)
        row = rows.get(identifier)
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=identifier, status="installed", managed=False, tries=0,
                               revision=0, license="")
            db.add(row)
        row.name = _text(item.get("name"), 255) or row.name or identifier
        row.version, row.version_code = _text(item.get("version"), 64), _text(item.get("version_code"), 32)
        row.system, row.installed = bool(item.get("system")), True
        row.managed = bool(item.get("managed")) or bool(row.managed)
        row.app_id = row.app_id or ids.get(identifier)
        row.size_mb = _number(item.get("size_mb")) or row.size_mb
        if isinstance(item.get("details"), dict):
            row.details = devicelogs.app_details(item["details"])
        if row.status in ("missing", "pending"):
            row.status, row.error = "installed", ""
    for identifier, row in rows.items():
        if identifier in seen:
            continue
        if row.app_id or row.status in ("pending", "installing", "prompting", "failed"):
            row.installed = False
            if row.status in ("installed", "removing"):
                row.status = "missing"
        else:
            await db.delete(row)
    device.inventory_at = datetime.utcnow()


APP_STATES = ("pending", "installing", "prompting", "installed", "failed", "removing", "missing")


async def _apply_app_states(db: AsyncSession, device: MdmDevice, states: Dict[str, Any]) -> None:
    """Was aus den Aufträgen zu Apps geworden ist: {Paket: {state, error, version, version_code}}."""
    from . import engine
    rows, ids = {r.identifier: r for r in await engine.app_rows(db, device)}, await inventory.catalog_ids(db, device)
    for identifier, item in list(states.items())[:500]:
        if not isinstance(item, dict) or item.get("state") not in APP_STATES or identifier not in ids:
            continue
        row = rows.get(identifier)
        if row is None:
            row = MdmDeviceApp(device_id=device.id, identifier=identifier[:255], name=identifier[:255], tries=0, revision=0,
                               license="", managed=True, installed=False)
            db.add(row)
        row.app_id = row.app_id or ids[identifier]
        row.status, row.error = item["state"], _text(item.get("error"), 500)
        if item["state"] == "installed":
            row.installed, row.managed = True, True
            row.version = _text(item.get("version"), 64) or row.version
            row.version_code = _text(item.get("version_code"), 32) or row.version_code
        elif item["state"] == "missing":
            row.installed, row.managed = False, False


# =============================================================================
# Was das Gerät sonst noch holt
# =============================================================================
async def app_file(db: AsyncSession, device: MdmDevice, app_id: int):
    """Datei einer eigenen App - nur, wenn sie diesem Gerät zugewiesen ist."""
    assigned = await groups.assigned(db, device)
    if assigned.apps.get(app_id) in (None, "remove"):
        return None
    app = (await db.execute(select(MdmApp).where(MdmApp.id == app_id).execution_options(**ALL))).scalar_one_or_none()
    return apps.path_of(app.file) if app is not None and app.kind == "enterprise" else None


async def shop(db: AsyncSession, device: MdmDevice) -> List[Dict[str, Any]]:
    """Auswahl freiwilliger Apps für die Person am Gerät."""
    from . import engine
    assigned = await groups.assigned(db, device)
    if not assigned.apps:
        return []
    states = {r.app_id: r for r in await engine.app_rows(db, device) if r.app_id}
    out = []
    for app in (await db.execute(select(MdmApp).where(MdmApp.id.in_(list(assigned.apps))).order_by(MdmApp.name)
                                 .execution_options(**ALL))).scalars():
        intent, row = assigned.apps[app.id], states.get(app.id)
        if intent == "remove":
            continue
        out.append({"id": app.id, "name": app.name, "package": app.identifier or "", "kind": app.kind,
                    "publisher": app.publisher or "", "version": app.version or "", "required": intent == "required",
                    "state": row.status if row else "", "installed": bool(row and row.installed),
                    "problem": engine.app_obstacle(app, device)})
    return out


async def request_app(db: AsyncSession, device: MdmDevice, org: MdmOrg, app_id: int) -> bool:
    from . import engine
    assigned = await groups.assigned(db, device)
    if assigned.apps.get(app_id) not in ("available", "required"):
        return False
    asked = list((device.state or {}).get("requested_apps") or [])
    if app_id not in asked:
        device.state = {**(device.state or {}), "requested_apps": [*asked, app_id][-200:]}
    await engine.reconcile(db, device, org=org, retry=True)
    await db.commit()
    return True


async def certificate(db: AsyncSession, device: MdmDevice, org: MdmOrg, section: str, csr: str) -> List[str]:
    """Zertifikat für einen Schlüssel, den das Gerät selbst erzeugt hat. Inhalt bestimmt die Richtlinie."""
    from . import engine
    assigned = await groups.assigned(db, device)
    profile_id, _, sid = (section or "").partition("/")
    profile = next((p for p in engine._active_profiles(device, assigned) if str(p.id) == profile_id), None)
    found = next((s for s in (sections(profile, device)[0] if profile else [])
                  if s["id"] == sid and s["type"] == "android.device-cert"), None)
    if found is None:
        raise Refused(404, "Dieses Zertifikat ist dem Gerät nicht zugewiesen")
    try:
        request = x509.load_pem_x509_csr(csr.encode())
        valid = request.is_signature_valid
    except (ValueError, TypeError) as exc:
        raise Refused(400, "Die Anfrage ist nicht lesbar") from exc
    public = request.public_key()
    if not valid or getattr(public, "key_size", 0) < 256 or (hasattr(public, "public_numbers")
                                                             and "RSA" in type(public).__name__ and public.key_size < 2048):
        raise Refused(400, "Die Anfrage ist ungültig")
    values = profiles.substitute(found.get("values") or {}, profiles.variables(device, org))
    ca_cert, ca_key = await pki.ensure_ca(db, org)
    days = int(values.get("Days") or 365)
    cert = pki.issue(ca_cert, ca_key, public, common_name=str(values.get("CommonName") or device.name or f"device-{device.id}")[:64],
                     organization=orgs.display_name(org), days=days, email=values.get("Email") or "",
                     dns=values.get("DNS") or "", upn=values.get("UPN") or "")
    db.add(pki.record(cert, org, purpose="client", device_id=device.id, detail={"section": section}))
    await db.commit()
    return [c.public_bytes(serialization.Encoding.PEM).decode() for c in (cert, ca_cert)]


# =============================================================================
# Einrichten
# =============================================================================
EXTRA = "android.app.extra.PROVISIONING_"


def pin(org: MdmOrg) -> str:
    """Prüfsumme der eigenen Zertifizierungsstelle des Webservers (Homelab) - "" bei öffentlichem Zertifikat."""
    pem = orgs.settings(org)["tls_ca"]
    return pki.fingerprint(pki.load_cert(pem.encode())) if pem else ""


def link(org: MdmOrg, token: str) -> str:
    """Öffnet die Verwaltungs-App mit allen Angaben."""
    from urllib.parse import urlencode
    values = {"s": orgs.server_url(org), "c": token, **({"p": pin(org)} if pin(org) else {})}
    return "rimperio-mdm://enroll?" + urlencode(values)


def web_link(org: MdmOrg, token: str) -> str:
    """Wie [link], aber als ``intent://``-Link für den Knopf auf der Web-Seite. Chrome und Samsung Internet öffnen
    reine ``rimperio-mdm://``-Links aus einem Knopf oft nicht mehr; ``intent://`` mit Paketnamen tut es zuverlässig.
    Ist die App noch nicht da, führt der Fallback zurück auf die Einrichtungsseite (dort steht der Knopf „App laden“)."""
    from urllib.parse import quote, urlencode
    values = {"s": orgs.server_url(org), "c": token, **({"p": pin(org)} if pin(org) else {})}
    fallback = links.url(org, f"/api/mdm/enroll/{token}")
    return (f"intent://enroll?{urlencode(values)}#Intent;scheme=rimperio-mdm;package={agentapk.PACKAGE};"
            f"S.browser_fallback_url={quote(fallback, safe='')};end")


def provisioning(org: MdmOrg, agent: Dict[str, Any], token: str, options: Dict[str, Any]) -> str:
    """Inhalt des QR-Codes für die erste Einrichtung (sechsmal auf den Startbildschirm tippen)."""
    out: Dict[str, Any] = {
        EXTRA + "DEVICE_ADMIN_COMPONENT_NAME": agentapk.COMPONENT,
        EXTRA + "DEVICE_ADMIN_SIGNATURE_CHECKSUM": agentapk.checksum(agent),
        EXTRA + "DEVICE_ADMIN_PACKAGE_DOWNLOAD_LOCATION": links.url(org, "/api/mdm/android/agent.apk"),
        EXTRA + "LEAVE_ALL_SYSTEM_APPS_ENABLED": bool(options.get("system_apps", True)),
        EXTRA + "ADMIN_EXTRAS_BUNDLE": {"server": orgs.server_url(org), "code": token, "pin": pin(org)},
    }
    if options.get("wifi_ssid"):
        out[EXTRA + "WIFI_SSID"] = str(options["wifi_ssid"])[:32]
        out[EXTRA + "WIFI_HIDDEN"] = bool(options.get("wifi_hidden"))
        if options.get("wifi_password"):
            out[EXTRA + "WIFI_SECURITY_TYPE"] = "WPA"
            out[EXTRA + "WIFI_PASSWORD"] = str(options["wifi_password"])[:64]
    return json.dumps(out, separators=(",", ":"))


def adb(org: MdmOrg, token: str) -> List[str]:
    """Befehle für den Weg über das Kabel - ohne Google und ohne Zurücksetzen, solange keine Konten eingerichtet sind."""
    return ["adb install rimperio-mdm.apk", f"adb shell dpm set-device-owner {agentapk.COMPONENT}",
            f"adb shell \"am start -a android.intent.action.VIEW -d '{link(org, token)}'\""]
