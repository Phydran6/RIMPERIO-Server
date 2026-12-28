# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - API Mobilgeräte (MDM) für Oberfläche und App
# ==============================================================================
"""
``/api/mdm/…`` - lesen darf jeder angemeldete Benutzer seines Mandanten, ändern
nur Administratoren. Was ein Gerät selbst aufruft, steht in ``mdm_device.py``.

Grundsatz: Hier ändert sich nur das Soll. Was daraus auf dem Gerät wird,
rechnet ``app/mdm/engine.py`` aus - angestoßen über ``engine.touch``.

Zurücksetzen und Abmelden brauchen ``confirm`` mit dem Namen des Geräts und, wenn
eingeschaltet, die Freigabe durch eine zweite Person.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import background, journal, tenancy
from ..auth import get_current_admin, get_current_user, get_operator_admin
from ..database import get_db
from ..mdm import (ade, agentapk, alerting, android, androidpolicy, apns, appbackup, appcontrol, apps, catalog, commands, compliance,
                   controls, databackup, devicelogs, engine, enroll, groups, invites, links, osupdates, pki, profiles, store, templates,
                   transfer, views, vpp)
from ..mdm import org as orgs
from ..models import (FamilyChild, MdmAdeDevice, MdmAdeProfile, MdmApp, MdmAppBackup, MdmAssignment, MdmCertificate, MdmCommand,
                      MdmCompliance, MdmConnection, MdmDataBackup, MdmDevice, MdmDeviceApp, MdmDeviceProfile, MdmEnrollment, MdmEvent,
                      MdmGroup, MdmGroupMember, MdmMedia, MdmProfile, MdmPushCert, MdmUpdatePlan, User)

router = APIRouter(prefix="/api/mdm", tags=["Mobilgeräte"])

TROUBLE = (ValueError, apns.PushError, ade.AdeError, vpp.VppError, store.StoreError, pki.PkiError)
CONFIRM = ("wipe", "unenroll")              # nur mit abgetipptem Namen, auf Wunsch mit zweiter Person
SMALL_FILE = 5 * 1024 * 1024


def _bad(exc: Exception, status: int = 400) -> HTTPException:
    return HTTPException(status_code=status, detail=str(exc) or "Das hat nicht geklappt.")


async def _get(db: AsyncSession, model, object_id: int, what: str):
    """Eintrag holen - der Mandant filtert dabei von selbst (app/tenancy.py)."""
    row = (await db.execute(select(model).where(model.id == object_id))).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"{what} nicht gefunden")
    return row


async def _org(db: AsyncSession, tenant_id: Any = "current"):
    return await orgs.ensure(db, orgs.current_tenant() if tenant_id == "current" else tenant_id)


def _log(user: User, event: str, text: str, level: str = "info", target: str = "") -> None:
    journal.fire(category="mdm", event=event, actor=user.username, message=text[:500], level=level,
                 target=target or None)


async def _raw(request: Request, limit: int = SMALL_FILE) -> bytes:
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > limit:
            raise HTTPException(status_code=413, detail="Die Datei ist zu groß.")
    if not out:
        raise HTTPException(status_code=400, detail="Die Datei ist leer.")
    return bytes(out)


# =============================================================================
# Übersicht und Grunddaten
# =============================================================================
@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return await views.overview(db, await _org(db))


class OrgIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=200)
    phone: Optional[str] = Field(default=None, max_length=64)
    email: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = Field(default=None, max_length=4000)
    server_url: Optional[str] = Field(default=None, max_length=255)
    settings: Dict[str, Any] = Field(default_factory=dict)


@router.get("/org")
async def get_org(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return orgs.public(await _org(db))


async def _leave_family(db: AsyncSession, org) -> None:
    """Family → Enterprise nur ohne Kinder und App-Sicherungen: In einer Firma haben sie nichts verloren."""
    mine = groups.of_tenant(MdmDevice, org.tenant_id)
    kids = (await db.execute(select(FamilyChild.id).where(groups.of_tenant(FamilyChild, org.tenant_id)).limit(1))).first()
    saved = (await db.execute(select(MdmAppBackup.id).join(MdmDevice, MdmDevice.id == MdmAppBackup.device_id).where(mine).limit(1))).first()
    media = (await db.execute(select(MdmMedia.id).join(MdmDevice, MdmDevice.id == MdmMedia.device_id).where(mine).limit(1))).first()
    data = (await db.execute(select(MdmDataBackup.id).join(MdmDevice, MdmDevice.id == MdmDataBackup.device_id).where(mine).limit(1))).first()
    left = [text for found, text in ((kids, "die Kinder unter Kindersicherung"), (saved, "die gesicherten Apps"),
                                     (media, "die gesicherten Bilder und Dateien"), (data, "die gesicherten Kontakte und anderen Daten")) if found]
    if left:
        raise HTTPException(status_code=409, detail=f"Vor dem Wechsel zu Enterprise bitte löschen: {', '.join(left)}. "
                                                    "Das gibt es nur im Family-Betrieb.")


@router.put("/org")
async def put_org(data: OrgIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    org = await _org(db)
    before = orgs.server_url(org)
    if data.settings.get("mode") == "company" and orgs.settings(org)["mode"] == "home":
        await _leave_family(db, org)
    try:
        for key in ("name", "phone", "email", "note"):
            value = getattr(data, key)
            if value is not None:
                setattr(org, key, value.strip())
        if data.server_url is not None:
            org.server_url = orgs.clean_url(data.server_url)
        values = dict(data.settings)
        if values.get("mode") in orgs.MODES and not (org.settings or {}).get("mode"):
            values = {**orgs.MODES[values["mode"]], **values}       # erste Wahl: passende Vorgaben dazu
        org.settings = orgs.clean_settings(values, org.settings or {})
    except ValueError as exc:
        raise _bad(exc) from exc
    await db.commit()
    _log(admin, "org.updated", "Grunddaten der Mobilgeräte geändert")
    await engine.touch_tenant(db, org.tenant_id)
    if "backup_data" in data.settings and "sms" in orgs.settings(org)["backup_data"] and not (await agentapk.info(db, agentapk.SMS)).get("sha256"):
        background.spawn(engine.fetch_addon())
    out = orgs.public(org)
    if before and orgs.server_url(org) != before:
        out["warning"] = (f"Schon registrierte iPhones melden sich weiter unter {before}. Diese Adresse muss "
                          "erreichbar bleiben, bis sie neu registriert sind.")
    return out


@router.get("/templates")
async def get_templates(user: User = Depends(get_current_user)):
    return [templates.public(t) for t in templates.TEMPLATES]


class TemplateIn(BaseModel):
    assign_all: bool = False


@router.post("/templates/{key}")
async def use_template(key: str, data: TemplateIn, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(get_current_admin)):
    """Vorlage anlegen. Vorlagen mit offenen Angaben (``needs``) öffnet die Oberfläche im Editor."""
    template = templates.BY_KEY.get(key)
    if template is None:
        raise HTTPException(status_code=404, detail="Vorlage nicht gefunden")
    if template.get("needs"):
        raise HTTPException(status_code=400, detail=f"Hier fehlt noch etwas: {template['needs']}.")
    tenant_id, kind, created = orgs.current_tenant(), template["kind"], []
    if kind == "groups":
        known = set((await db.execute(select(MdmGroup.name).where(groups.of_tenant(MdmGroup, tenant_id)))).scalars())
        for name, rule in template["groups"]:
            if name not in known:
                group = MdmGroup(tenant_id=tenant_id, name=name, kind="dynamic", rule=groups.check_rule(rule))
                db.add(group)
                await db.flush()
                await engine.group_changed(db, group)
                created.append(group.id)
        await db.commit()
        return {"kind": kind, "ids": created}
    if kind == "profile":
        row, secrets = _build_profile(MdmProfile(tenant_id=tenant_id, uuid=str(uuid.uuid4()), platform=template["platform"],
                                                 version=1, created_by=admin.username),
                                      ProfileIn(name=template["name"], description=template["text"],
                                                content=template["content"]), {})
    elif kind == "compliance":
        row = MdmCompliance(tenant_id=tenant_id, platform=template["platform"], name=template["name"],
                            description=template["text"], rules=compliance.clean_rules(template["rules"]),
                            actions=compliance.clean_actions(template["actions"]))
    else:
        row = MdmUpdatePlan(tenant_id=tenant_id, platform=template["platform"], name=template["name"],
                            config=osupdates.clean(template["platform"], template["config"]))
    db.add(row)
    await db.flush()
    if data.assign_all:
        await groups.set_assignments(db, tenant_id, kind, row.id, [{"target": "all"}])
    await db.commit()
    _log(admin, "template.used", f"Vorlage „{template['name']}“ angelegt")
    if data.assign_all:
        await engine.touch_tenant(db, tenant_id)
    return {"kind": kind, "id": row.id}


# =============================================================================
# Push-Zertifikat von Apple
# =============================================================================
async def _push(db: AsyncSession, cert_id: int) -> MdmPushCert:
    return await _get(db, MdmPushCert, cert_id, "Push-Zertifikat")


@router.get("/push")
async def push_state(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    tenant_id = orgs.current_tenant()
    rows = (await db.execute(select(MdmPushCert).where(
        groups.of_tenant(MdmPushCert, tenant_id), MdmPushCert.status != "replaced")
        .order_by(desc(MdmPushCert.id)))).scalars().all()
    active = await apns.active(db, tenant_id)
    return {"active": apns.public(active) if active else None,
            "inherited": bool(active is not None and active.tenant_id != tenant_id),
            "requests": [apns.public(r) for r in rows if r.status == "request"],
            "vendor": await store.has(db, "vendor"), "signer": await store.has(db, "signer")}


class PushRequestIn(BaseModel):
    apple_id: str = Field(default="", max_length=200)
    renew: bool = False


@router.post("/push/request")
async def push_request(data: PushRequestIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    tenant_id = orgs.current_tenant()
    renews = await apns.active(db, tenant_id) if data.renew else None
    if renews is not None and renews.tenant_id != tenant_id:
        renews = None
    row = await apns.request_new(db, tenant_id, email=data.apple_id.strip(), renews=renews,
                                 name=f"{orgs.display_name(await _org(db))} MDM Push")
    _log(admin, "push.request", "Push-Zertifikat beantragt")
    return apns.public(row)


@router.get("/push/{cert_id}/request")
async def push_request_file(cert_id: int, signed: bool = False, db: AsyncSession = Depends(get_db),
                            admin: User = Depends(get_current_admin)):
    """Anfrage als Datei - gegengezeichnet (``signed``) für identity.apple.com, sonst zum Signieren lassen."""
    row = await _push(db, cert_id)
    try:
        raw = await apns.signed_by_vendor(db, row) if signed else row.csr.encode()
    except TROUBLE as exc:
        raise _bad(exc) from exc
    name = "rimperio-push-anfrage.plist" if signed else "rimperio-push.csr"
    return Response(raw, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class ServiceIn(BaseModel):
    email: str = Field(min_length=3, max_length=200)


@router.post("/push/{cert_id}/service")
async def push_service(cert_id: int, data: ServiceIn, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(get_current_admin)):
    """Anfrage an den hinterlegten Signaturdienst schicken; die Antwort kommt per Mail."""
    row, signer = await _push(db, cert_id), await store.get_json(db, "signer")
    if not signer.get("url"):
        raise HTTPException(status_code=400, detail="Es ist kein Signaturdienst eingerichtet.")
    try:
        await apns.send_to_service(db, row, url=signer["url"], key=signer.get("key") or "", email=data.email.strip())
    except TROUBLE as exc:
        raise _bad(exc, 502) from exc
    return {"ok": True}


@router.post("/push/{cert_id}/service-answer")
async def push_service_answer(cert_id: int, request: Request, db: AsyncSession = Depends(get_db),
                              admin: User = Depends(get_current_admin)):
    try:
        raw = await apns.open_service_answer(db, await _push(db, cert_id), await _raw(request))
    except TROUBLE as exc:
        raise _bad(exc) from exc
    return Response(raw, media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="rimperio-push-anfrage.plist"'})


class PushUploadIn(BaseModel):
    file: str = Field(max_length=2_000_000, description="Datei (Base64)")
    key_file: str = Field(default="", max_length=200_000)
    password: str = Field(default="", max_length=256)
    apple_id: str = Field(default="", max_length=200)


@router.post("/push")
async def push_install(data: PushUploadIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    tenant_id = orgs.current_tenant()
    try:
        row = await apns.install(db, tenant_id, catalog.decode(data.file), password=data.password,
                                 key_raw=catalog.decode(data.key_file) if data.key_file else b"",
                                 apple_id=data.apple_id.strip())
        await alerting.resolve(db, f"mdm:push:{row.id}", quiet=True)
        good, text = await apns.check(db, row)
    except TROUBLE as exc:
        raise _bad(exc) from exc
    _log(admin, "push.installed", "Push-Zertifikat von Apple hinterlegt")
    return {**apns.public(row), "checked": good, "check_error": text}


@router.post("/push/{cert_id}/check")
async def push_check(cert_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    good, text = await apns.check(db, await _push(db, cert_id))
    return {"ok": good, "error": text}


class SignerIn(BaseModel):
    url: str = Field(default="", max_length=255)
    key: str = Field(default="", max_length=255)


class VendorIn(BaseModel):
    file: str = Field(default="", max_length=2_000_000)
    password: str = Field(default="", max_length=256)
    signer: Optional[SignerIn] = None


@router.get("/vendor")
async def get_vendor(db: AsyncSession = Depends(get_db), admin: User = Depends(get_operator_admin)):
    found, signer = await apns.vendor(db), await store.get_json(db, "signer")
    return {"vendor": {"subject": found[0].subject.rfc4514_string(), "not_after": pki.not_after(found[0]).isoformat() + "Z"}
            if found else None, "signer": {"url": signer.get("url") or "", "key": bool(signer.get("key"))}}


@router.put("/vendor")
async def put_vendor(data: VendorIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_operator_admin)):
    """Eigene Anbieter-Zulassung („MDM CSR“) oder Signaturdienst - gilt für den ganzen Server."""
    try:
        if data.file:
            await apns.set_vendor(db, catalog.decode(data.file), data.password)
        if data.signer is not None:
            url = data.signer.url.strip()
            if url and not url.startswith("https://"):
                raise ValueError("Die Adresse des Signaturdienstes beginnt mit https://")
            if url:
                known = await store.get_json(db, "signer")
                await store.put_json(db, "signer", {"url": url, "key": data.signer.key.strip() or known.get("key") or ""})
            else:
                await store.delete(db, "signer")
            await db.commit()
    except TROUBLE as exc:
        raise _bad(exc) from exc
    _log(admin, "vendor.updated", "Signatur für Push-Anträge geändert")
    return await get_vendor(db, admin)


@router.delete("/vendor")
async def delete_vendor(db: AsyncSession = Depends(get_db), admin: User = Depends(get_operator_admin)):
    await store.delete(db, "vendor")
    await db.commit()
    return {"ok": True}


# =============================================================================
# Geräte
# =============================================================================
@router.get("/devices")
async def list_devices(q: str = "", status: str = "", platform: str = "", compliance_state: str = "",
                       area: str = Query(default="", pattern="^(child|family)?$"),
                       group: Optional[int] = None, limit: int = Query(default=1000, ge=1, le=5000), offset: int = 0,
                       db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    query = select(MdmDevice)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(*(c.ilike(like) for c in (
            MdmDevice.name, MdmDevice.serial, MdmDevice.model, MdmDevice.user_name, MdmDevice.user_email, MdmDevice.imei))))
    if status:
        query = query.where(MdmDevice.status == status)
    if platform:
        query = query.where(MdmDevice.platform == platform)
    if compliance_state:
        query = query.where(MdmDevice.compliance == compliance_state)
    if group is not None:
        query = query.where(MdmDevice.id.in_(select(MdmGroupMember.device_id).where(MdmGroupMember.group_id == group)))
    rows = (await db.execute(query.order_by(MdmDevice.name, MdmDevice.id).offset(offset).limit(limit))).scalars().all()
    # Kinder sehen sonst nur ihre Eltern (routes/family.py) - hier nur Admins.
    kids = await views.children(db, [d.id for d in rows]) if user.role == "admin" else {}
    return [{**views.device_row(d), "child": kids.get(d.id)} for d in rows if not area or (area == "child") == (d.id in kids)]


async def _device(db: AsyncSession, device_id: int) -> MdmDevice:
    return await _get(db, MdmDevice, device_id, "Gerät")


@router.get("/devices/{device_id}")
async def get_device(device_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    device = await _device(db, device_id)
    out = views.device_detail(device, await orgs.find(db, device.tenant_id))
    out["groups"] = [{"id": g.id, "name": g.name, "kind": g.kind} for g in (await db.execute(
        select(MdmGroup).join(MdmGroupMember, MdmGroupMember.group_id == MdmGroup.id)
        .where(MdmGroupMember.device_id == device.id).order_by(MdmGroup.name))).scalars()]
    out["child"] = (await views.children(db, [device.id])).get(device.id) if user.role == "admin" else None
    # Auch ausgeschaltet zeigen, solange noch etwas da ist - sonst ließe es sich nicht löschen.
    out["app_backup"] = appbackup.active(device, await orgs.find(db, device.tenant_id)) \
        or bool(await appbackup.used(db, device.id) or await databackup.used(db, device.id))
    out["policies"] = await views.device_policies(db, device)
    out["certificates"] = [views.certificate_row(c, device) for c in (await db.execute(
        select(MdmCertificate).where(MdmCertificate.device_id == device.id, MdmCertificate.revoked_at.is_(None))
        .order_by(desc(MdmCertificate.id)))).scalars()]
    return out


@router.get("/devices/{device_id}/apps")
async def device_apps(device_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    device = await _device(db, device_id)
    return await appcontrol.rows(db, device)


class AppControlIn(BaseModel):
    intent: str = Field(default="", pattern="^(required|available|remove)?$")
    lock: str = Field(default="", pattern="^(on|allow)?$")
    keep: bool = False


@router.put("/devices/{device_id}/apps/{package}")
async def control_app(device_id: int, package: str, data: AppControlIn, db: AsyncSession = Depends(get_db),
                      admin: User = Depends(get_current_admin)):
    """Eine App auf einem Gerät verteilen, sperren oder schützen - ohne Umweg über Katalog und Richtlinie."""
    device = await _device(db, device_id)
    try:
        name = await appcontrol.change(db, device, package, intent=data.intent, lock=data.lock, keep=data.keep,
                                       actor=admin.username)
    except appcontrol.Refused as exc:
        raise _bad(exc) from exc
    await db.commit()
    engine.touch([device.id], retry=True)
    what = [{"required": "installieren", "available": "anbieten", "remove": "entfernen"}.get(data.intent),
            {"on": "gesperrt", "allow": "erlaubt"}.get(data.lock), "nicht löschbar" if data.keep else None]
    _log(admin, "app.controlled", f"{alerting.device_name(device)}, App „{name}“: {', '.join(w for w in what if w) or 'keine Vorgabe'}")
    return await appcontrol.rows(db, device)


class ControlIn(BaseModel):
    value: Any = None
    hold: bool = False                      # festhalten: zurückholen, wenn es jemand am Handy verstellt


class ControlsIn(BaseModel):
    set: Dict[str, ControlIn] = Field(default_factory=dict, max_length=300)
    clear: List[str] = Field(default_factory=list, max_length=300)


@router.get("/devices/{device_id}/controls")
async def device_controls(device_id: int, ask: bool = Query(default=False), db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    """Einstellungen des Handys: was gilt, was vorgegeben ist und was dafür am Handy fehlt. ``ask``: Ist der Stand älter,
    fragt der Server beim Handy nach (``asked``); kurz darauf liefert derselbe Aufruf den neuen."""
    device = await _device(db, device_id)
    out = await controls.overview(db, device, await orgs.find(db, device.tenant_id))
    return {**out, "asked": ask and controls.old(out) and android.ask(device)}


@router.get("/devices/{device_id}/controls/raw")
async def device_controls_raw(device_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    device = await _device(db, device_id)
    return await controls.raw(db, device, await orgs.find(db, device.tenant_id))


@router.put("/devices/{device_id}/controls")
async def put_device_controls(device_id: int, data: ControlsIn, db: AsyncSession = Depends(get_db),
                              admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    try:
        said = await controls.change(db, device, {k: v.model_dump() for k, v in data.set.items()}, data.clear, admin.username)
    except controls.Refused as exc:
        raise _bad(exc) from exc
    await db.commit()
    if said:
        engine.touch([device.id])
        _log(admin, "device.controls", f"{alerting.device_name(device)}: {'; '.join(said)}"[:1000])
    return await controls.overview(db, device, await orgs.find(db, device.tenant_id))


class ControlsCopyIn(BaseModel):
    device_ids: List[int] = Field(min_length=1, max_length=200)


@router.post("/devices/{device_id}/controls/copy")
async def copy_device_controls(device_id: int, data: ControlsCopyIn, db: AsyncSession = Depends(get_db),
                               admin: User = Depends(get_current_admin)):
    """Dieselben Vorgaben auf andere Handys übertragen, zum Beispiel auf alle der Familie."""
    source, out = await _device(db, device_id), []
    for target_id in dict.fromkeys(data.device_ids):
        if target_id == source.id:
            continue
        target = await _device(db, target_id)
        row = {"device_id": target.id, "name": alerting.device_name(target), "copied": 0, "left": [], "error": ""}
        try:
            row["copied"], row["left"] = await controls.copy(db, source, target, admin.username)
        except controls.Refused as exc:
            row["error"] = str(exc)
        out.append(row)
    await db.commit()
    engine.touch([r["device_id"] for r in out if r["copied"]])
    _log(admin, "device.controls", f"Einstellungen von {alerting.device_name(source)} übertragen auf: "
                                   f"{', '.join(r['name'] for r in out if r['copied']) or 'kein Gerät'}"[:1000])
    return out


@router.get("/devices/{device_id}/history")
async def device_history(device_id: int, limit: int = Query(default=100, ge=1, le=500),
                         db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    device = await _device(db, device_id)
    waiting = (await db.execute(select(MdmCommand).where(MdmCommand.device_id == device.id)
                                .order_by(desc(MdmCommand.id)).limit(limit))).scalars().all()
    events = (await db.execute(select(MdmEvent).where(MdmEvent.device_id == device.id)
                               .order_by(desc(MdmEvent.id)).limit(limit))).scalars().all()
    return {"commands": [commands.public(c) for c in waiting], "events": [views.event_row(e) for e in events]}


@router.get("/devices/{device_id}/details")
async def device_details(device_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Alles, was das Gerät über sich verrät (Android, eigene Geräte)."""
    device = await _device(db, device_id)
    return await devicelogs.details(db, device, await orgs.find(db, device.tenant_id))


@router.get("/devices/{device_id}/logs")
async def device_logs(device_id: int, q: str = Query(default="", max_length=200),
                      level: str = Query(default="", pattern="^(debug|info|warning|error)?$"),
                      source: str = Query(default="", pattern="^(agent|security|network)?$"),
                      before: int = Query(default=0, ge=0), limit: int = Query(default=200, ge=1, le=1000),
                      db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Logs des Geräts, neueste zuerst. Nur Admins: Sie zeigen, wann jemand welche App öffnet."""
    device = await _device(db, device_id)
    return await devicelogs.search(db, device, await orgs.find(db, device.tenant_id), q=q.strip(), level=level,
                                   source=source, before=before, limit=limit)


class DeviceIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=200)
    user_name: Optional[str] = Field(default=None, max_length=200)
    user_email: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = Field(default=None, max_length=8000)
    ownership: Optional[str] = Field(default=None, pattern="^(company|personal)$")
    group_ids: Optional[List[int]] = None


@router.put("/devices/{device_id}")
async def put_device(device_id: int, data: DeviceIn, db: AsyncSession = Depends(get_db),
                     admin: User = Depends(get_current_admin)):
    device = await _device(db, device_id)
    name = (data.name or "").strip()
    if name and name != device.name:
        if commands.is_apple(device):
            raise HTTPException(status_code=400, detail="iPhone und iPad heißen, wie es am Gerät steht. Ändern geht mit dem "
                                                        "Befehl „Umbenennen“.")
        device.name = name
    for key in ("user_name", "user_email", "note"):
        value = getattr(data, key)
        if value is not None:
            setattr(device, key, value.strip())
    if data.ownership is not None and device.channel not in ("user", "work"):
        device.ownership = data.ownership
    if data.group_ids is not None:
        await _set_groups(db, device, data.group_ids)
    await db.commit()
    engine.touch([device.id])
    return await get_device(device_id, db, admin)


async def _set_groups(db: AsyncSession, device: MdmDevice, wanted: List[int]) -> None:
    """Gruppen von Hand - Regel-Gruppen füllen sich selbst und bleiben unberührt."""
    static = {g for g in (await db.execute(select(MdmGroup.id).where(
        MdmGroup.kind == "static", groups.of_tenant(MdmGroup, device.tenant_id)))).scalars()}
    have = {m.group_id: m for m in (await db.execute(select(MdmGroupMember).where(
        MdmGroupMember.device_id == device.id, MdmGroupMember.group_id.in_(static or {0})))).scalars()}
    for group_id in static & set(wanted) - set(have):
        db.add(MdmGroupMember(group_id=group_id, device_id=device.id))
    for group_id, member in have.items():
        if group_id not in wanted:
            await db.delete(member)


@router.delete("/devices/{device_id}")
async def delete_device(device_id: int, confirm: str = "", db: AsyncSession = Depends(get_db),
                        admin: User = Depends(get_current_admin)):
    """Eintrag löschen. Ein noch verwaltetes iPhone entlässt sich beim nächsten Kontakt selbst."""
    device = await _device(db, device_id)
    name = alerting.device_name(device)
    if device.status in ("enrolled", "wiping"):
        if confirm.strip() != name:
            raise HTTPException(status_code=409, detail="Das Gerät ist noch verwaltet. Zum Löschen bitte den Namen "
                                                        "eingeben - danach verliert es alle Einstellungen und Firmen-Apps.")
        org = await orgs.find(db, device.tenant_id)
        if orgs.settings(org)["approval"] and await views.second_admin(db, device.tenant_id, admin.username):
            raise HTTPException(status_code=409, detail="Bitte zuerst „Verwaltung beenden“ - das gibt eine zweite "
                                                        "Person frei. Danach lässt sich der Eintrag löschen.")
    if commands.is_apple(device):
        await vpp.release(db, device)
    else:
        await android.release(db, device)
    await alerting.clear_device(db, device, quiet=True)
    await db.execute(update(MdmCertificate).where(MdmCertificate.device_id == device.id, MdmCertificate.purpose == "identity")
                     .values(released=True))
    await db.execute(update(MdmCertificate).where(MdmCertificate.device_id == device.id, MdmCertificate.revoked_at.is_(None))
                     .values(revoked_at=datetime.utcnow()))
    await db.execute(delete(MdmAssignment).where(MdmAssignment.target == "device", MdmAssignment.target_id == device.id))
    await store.delete(db, f"device/{device.id}")
    await appbackup.forget(db, device)
    await engine.wake(db, device)                                   # damit es gleich geschieht
    await db.delete(device)
    await db.commit()
    _log(admin, "device.deleted", f"{name} gelöscht", level="warning")
    return {"ok": True}


# --- Befehle -----------------------------------------------------------------
class CommandIn(BaseModel):
    kind: str = Field(max_length=48)
    values: Dict[str, Any] = Field(default_factory=dict)
    confirm: str = Field(default="", max_length=255)


async def _send(db: AsyncSession, device: MdmDevice, kind: commands.Kind, values: Dict[str, Any], user: User) -> Dict[str, Any]:
    """Befehl einreihen. Wirft CommandError, wenn er auf diesem Gerät nicht geht."""
    from ..mdm import apple
    if device.status != "enrolled":
        raise commands.CommandError("Das Gerät ist nicht verwaltet.")
    problem = commands.obstacle(kind, device)
    if problem:
        raise commands.CommandError(f"{kind.label}: {problem}.")
    payload, org = commands.clean(kind, device, values), await orgs.find(db, device.tenant_id)
    if kind.key == "locate" and orgs.settings(org)["location"] == "never":
        raise commands.CommandError("Der Standort ist in den Einstellungen abgeschaltet.")
    if kind.key == "locate" and orgs.settings(org)["location"] == "lost" and not device.lost_mode:
        raise commands.CommandError("Der Standort lässt sich nur im Verloren-Modus abfragen.")
    if kind.key == "sync":
        await db.commit()
        engine.touch([device.id], retry=True)
        ok, text = await engine.wake(db, device)
        await db.commit()
        return {"status": "done" if ok else "error", "label": kind.label, "error": text if not ok else ""}
    if kind.key == "refresh" and not commands.is_apple(device):
        device.inventory_at = None                                  # die nächste Meldung bringt alles mit
        await commands.enqueue(db, device, "sync", origin="user", user=user.username)
        await db.commit()
        await engine.wake(db, device)
        return {"status": "queued", "label": kind.label}
    if kind.key == "refresh":
        for name in ("info", "security"):
            await commands.enqueue(db, device, name)
        await apple.request_lists(db, device)
        await db.commit()
        engine.touch([device.id])
        return {"status": "queued", "label": kind.label}
    approval = kind.key in CONFIRM and orgs.settings(org)["approval"] \
        and await views.second_admin(db, device.tenant_id, user.username)
    command = await commands.enqueue(db, device, kind.key, payload, origin="user", user=user.username, once=False,
                                     approval=approval)
    name = alerting.device_name(device)
    commands.event(db, device, kind.key, f"{kind.label}: {'wartet auf Freigabe' if approval else 'beauftragt'}.",
                   actor=user.username, level="warning" if kind.danger else "info")
    if approval:
        await alerting.inform(db, device, f"Freigabe nötig: {kind.label} – {name}",
                              f"{user.username} möchte das. Bitte unter Mobilgeräte → Freigaben entscheiden.",
                              level="warning", data={"approval": True})
    await db.commit()
    _log(user, f"command.{kind.key}", f"{name}: {kind.label}{' (wartet auf Freigabe)' if approval else ''}",
         level="warning" if kind.danger else "info", target=name)
    if not approval:
        await engine.wake(db, device)
        await db.commit()
    return commands.public(command)


def _kind(key: str) -> commands.Kind:
    kind = commands.KINDS.get(key)
    if kind is None or not kind.user:
        raise HTTPException(status_code=400, detail="Diesen Befehl gibt es nicht.")
    return kind


@router.post("/devices/{device_id}/commands")
async def send_command(device_id: int, data: CommandIn, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(get_current_admin)):
    device, kind = await _device(db, device_id), _kind(data.kind)
    if kind.key in CONFIRM and data.confirm.strip() != alerting.device_name(device):
        raise HTTPException(status_code=409, detail="Bitte zur Bestätigung den Namen des Geräts eingeben.")
    try:
        return await _send(db, device, kind, data.values, admin)
    except commands.CommandError as exc:
        raise _bad(exc) from exc


class BulkIn(BaseModel):
    device_ids: List[int] = Field(min_length=1, max_length=2000)
    kind: str = Field(max_length=48)
    values: Dict[str, Any] = Field(default_factory=dict)


@router.post("/commands")
async def send_bulk(data: BulkIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Ein Befehl an viele Geräte. Zurücksetzen und Abmelden gehen nur einzeln."""
    kind = _kind(data.kind)
    if kind.key in CONFIRM:
        raise HTTPException(status_code=400, detail=f"„{kind.label}“ geht nur einzeln, am Gerät selbst.")
    out = []
    for device in (await db.execute(select(MdmDevice).where(MdmDevice.id.in_(data.device_ids)))).scalars().all():
        name, error = alerting.device_name(device), ""
        try:
            await _send(db, device, kind, data.values, admin)
        except commands.CommandError as exc:                        # wirft, bevor etwas geändert ist
            error = str(exc)
        out.append({"device_id": device.id, "name": name, "ok": not error, "error": error})
    return out


@router.delete("/commands/{command_id}")
async def cancel_command(command_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    command = await _get(db, MdmCommand, command_id, "Befehl")
    # Der Umzug steht im Soll-Zustand, bis er fertig ist - auch mittendrin lässt er sich zurücknehmen.
    moving = command.kind == transfer.KIND and command.status in commands.OPEN
    if command.status not in ("queued", "notnow", commands.APPROVAL) and not moving:
        raise HTTPException(status_code=409, detail="Der Befehl ist schon beim Gerät.")
    commands.finish(command, "canceled", error=f"Abgebrochen von {admin.username}")
    await db.commit()
    if moving:
        engine.touch([command.device_id])
    return commands.public(command)


@router.get("/approvals")
async def list_approvals(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(MdmCommand, MdmDevice).join(MdmDevice, MdmDevice.id == MdmCommand.device_id)
                             .where(MdmCommand.status == commands.APPROVAL).order_by(MdmCommand.id))).all()
    return [{**commands.public(c), "device": views.device_row(d), "own": c.created_by == user.username} for c, d in rows]


@router.post("/approvals/{command_id}/{decision}")
async def decide(command_id: int, decision: str, db: AsyncSession = Depends(get_db),
                 admin: User = Depends(get_current_admin)):
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=404, detail="Unbekannt")
    command = await _get(db, MdmCommand, command_id, "Freigabe")
    device = await _device(db, command.device_id)
    name, label = alerting.device_name(device), commands.label(command.kind)
    try:
        if decision == "approve":
            commands.approve(command, admin.username)
        elif command.status != commands.APPROVAL:
            raise commands.CommandError("Der Befehl wartet nicht auf eine Freigabe.")
        else:
            commands.finish(command, "canceled", error=f"Abgelehnt von {admin.username}")
    except commands.CommandError as exc:
        raise _bad(exc, 409) from exc
    commands.event(db, device, command.kind, f"{label}: {'freigegeben' if decision == 'approve' else 'abgelehnt'}.",
                   actor=admin.username, level="warning")
    await db.commit()
    _log(admin, f"approval.{decision}", f"{name}: {label} {'freigegeben' if decision == 'approve' else 'abgelehnt'} "
         f"(beauftragt von {command.created_by})", level="warning", target=name)
    if decision == "approve":
        await engine.wake(db, device)
        await db.commit()
    return commands.public(command)


@router.post("/devices/{device_id}/bypass-code")
async def bypass_code(device_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Umgehungscode der Aktivierungssperre anzeigen - steht danach im Tagebuch."""
    device = await _device(db, device_id)
    code = (await store.get_json(db, f"device/{device.id}")).get("bypass_code")
    if not code:
        raise HTTPException(status_code=404, detail="Es ist kein Umgehungscode hinterlegt.")
    _log(admin, "bypass.shown", f"{alerting.device_name(device)}: Umgehungscode angezeigt", level="warning")
    return {"code": code}


# =============================================================================
# Registrierung
# =============================================================================
class EnrollmentIn(BaseModel):
    label: str = Field(default="", max_length=128)
    platform: str = Field(default="apple", pattern="^(any|apple|android)$")
    channel: str = Field(default="", max_length=16)
    ownership: str = Field(default="company", pattern="^(company|personal)$")
    user_name: str = Field(default="", max_length=200)
    user_email: str = Field(default="", max_length=200)
    group_ids: List[int] = Field(default_factory=list)
    max_uses: int = Field(default=1, ge=0, le=10000)
    days: int = Field(default=7, ge=0, le=365)
    options: Dict[str, Any] = Field(default_factory=dict)
    child_id: Optional[int] = None          # Family: gleich unter die Kindersicherung stellen
    replaces: Optional[int] = None          # Umstellen: dieses Gerät geht, sobald sich das neue angemeldet hat
    send_mail: bool = False


@router.get("/enrollments")
async def list_enrollments(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    org = await orgs.find(db, orgs.current_tenant())
    return [views.enrollment_row(r, org) for r in (await db.execute(select(MdmEnrollment)
                                                                    .order_by(desc(MdmEnrollment.id)).limit(500))).scalars()]


@router.get("/enrollments/options")
async def enrollment_options(db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Was sich hinzufügen lässt, für wen, und was dafür noch fehlt."""
    return await invites.options(db, await _org(db))


@router.post("/enrollments")
async def create_enrollment(data: EnrollmentIn, db: AsyncSession = Depends(get_db),
                            admin: User = Depends(get_current_admin)):
    """Einladung anlegen. Link und QR-Code gibt es nur in dieser Antwort - gespeichert ist nur ihr Abdruck."""
    org = await _org(db)
    if not orgs.server_url(org):
        raise HTTPException(status_code=409, detail="Zuerst unter Einrichtung eine Adresse mit https:// festlegen.")
    agent = None
    if data.platform == "android":
        try:
            agent = await agentapk.ensure(db)
        except agentapk.AgentError as exc:
            raise HTTPException(status_code=409, detail=f"Die Verwaltungs-App für Android fehlt noch: {exc} Sie lässt "
                                                        "sich unter Einrichtung auch von Hand hochladen.") from exc
    if data.platform != "android" and await apns.active(db, org.tenant_id) is None:
        raise HTTPException(status_code=409, detail="Zuerst unter Einrichtung das Push-Zertifikat von Apple hinterlegen.")
    if data.child_id is not None:
        if orgs.settings(org)["mode"] != "home":
            raise HTTPException(status_code=409, detail="Die Kindersicherung gibt es nur im Family-Betrieb.")
        crit = FamilyChild.tenant_id.is_(None) if org.tenant_id is None else FamilyChild.tenant_id == org.tenant_id
        if (await db.execute(select(FamilyChild.id).where(FamilyChild.id == data.child_id, crit))).first() is None:
            raise HTTPException(status_code=400, detail="Dieses Kind gibt es nicht.")
    if data.replaces is not None:
        before = await _device(db, data.replaces)
        if commands.is_apple(before) or data.platform != "android":
            raise HTTPException(status_code=400, detail="Umstellen lässt sich nur ein Android-Gerät.")
    if data.group_ids:
        known = set((await db.execute(select(MdmGroup.id).where(
            MdmGroup.id.in_(data.group_ids), MdmGroup.kind == "static", groups.of_tenant(MdmGroup, org.tenant_id)))).scalars())
        if known != set(data.group_ids):
            raise HTTPException(status_code=400, detail="Eine der Gruppen gibt es nicht (oder sie füllt sich selbst).")
    try:
        row, token = await enroll.create(db, org, data.model_dump(), admin.username)
    except ValueError as exc:
        raise _bad(exc) from exc
    await db.commit()
    _log(admin, "enrollment.created", f"Einladung „{_invited(row)}“ angelegt")
    return await _issued(db, org, row, token, agent, data.options, data.send_mail)


def _invited(row: MdmEnrollment) -> str:
    return row.label or row.user_name or row.user_email or f"Nr. {row.id}"


async def _issued(db: AsyncSession, org, row: MdmEnrollment, token: str, agent: Optional[Dict[str, Any]], options: Dict[str, Any],
                  send_mail: bool) -> Dict[str, Any]:
    """Antwort auf eine neue oder erneuerte Einladung: Link und QR-Codes, auf Wunsch schon verschickt."""
    url, codes, sent = links.url(org, f"/api/mdm/enroll/{token}"), {}, {"mailed": False}
    if agent and row.channel == "owner":
        codes = {"provisioning_qr": links.qr(android.provisioning(org, agent, token, options)), "adb": android.adb(org, token)}
    if send_mail:
        sent["mailed"], sent["mail_error"] = await invites.send(org, row, url)
        await db.commit()
    return {**views.enrollment_row(row, org), "token": token, "url": url, "qr": links.qr(url), **codes, **sent}


class ResendIn(BaseModel):
    user_name: Optional[str] = Field(default=None, max_length=200)
    user_email: Optional[str] = Field(default=None, max_length=200)
    days: int = Field(default=7, ge=0, le=365)
    options: Dict[str, Any] = Field(default_factory=dict)
    send_mail: bool = False


@router.post("/enrollments/{enrollment_id}/resend")
async def resend_enrollment(enrollment_id: int, data: ResendIn, db: AsyncSession = Depends(get_db),
                            admin: User = Depends(get_current_admin)):
    """Neuer Link zur selben Einladung: Mail verloren, Adresse vertippt oder abgelaufen. Der alte Link gilt danach nicht mehr."""
    org, row = await _org(db), await _get(db, MdmEnrollment, enrollment_id, "Einladung")
    agent = await agentapk.info(db) if row.platform == "android" else {}
    try:
        token = enroll.renew(row, data.days)
    except ValueError as exc:
        raise _bad(exc, 409) from exc
    for key in ("user_name", "user_email"):
        value = getattr(data, key)
        if value is not None:
            setattr(row, key, value.strip())
    await db.commit()
    _log(admin, "enrollment.renewed", f"Neuer Link für die Einladung „{_invited(row)}“")
    kept = {k: v for k, v in (row.options or {}).items() if k == "system_apps"}         # das WLAN-Kennwort kennt niemand mehr
    return await _issued(db, org, row, token, agent if agent.get("sha256") else None, {**kept, **data.options}, data.send_mail)


@router.delete("/enrollments/{enrollment_id}")
async def revoke_enrollment(enrollment_id: int, db: AsyncSession = Depends(get_db),
                            admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmEnrollment, enrollment_id, "Einladung")
    if row.revoked:
        await db.delete(row)
    row.revoked = True
    await db.commit()
    return {"ok": True}


# =============================================================================
# Gruppen
# =============================================================================
class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    kind: str = Field(default="static", pattern="^(static|dynamic)$")
    rule: Dict[str, Any] = Field(default_factory=dict)
    device_ids: Optional[List[int]] = None


@router.get("/groups")
async def list_groups(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    members = await views.member_counts(db)
    return [views.group_row(g, members.get(g.id, 0)) for g in (await db.execute(
        select(MdmGroup).order_by(MdmGroup.name))).scalars()]


@router.get("/groups/fields")
async def group_fields(user: User = Depends(get_current_user)):
    return {"fields": groups.FIELDS, "ops": groups.OPS}


@router.get("/groups/{group_id}")
async def get_group(group_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    group = await _get(db, MdmGroup, group_id, "Gruppe")
    devices = (await db.execute(select(MdmDevice).join(MdmGroupMember, MdmGroupMember.device_id == MdmDevice.id)
                                .where(MdmGroupMember.group_id == group.id).order_by(MdmDevice.name))).scalars().all()
    return {**views.group_row(group, len(devices)), "devices": [views.device_row(d) for d in devices]}


async def _save_group(db: AsyncSession, group: MdmGroup, data: GroupIn) -> List[int]:
    before = set((await db.execute(select(MdmGroupMember.device_id).where(MdmGroupMember.group_id == (group.id or 0)))).scalars())
    group.name, group.description, group.kind = data.name.strip(), data.description.strip(), data.kind
    group.rule = groups.check_rule(data.rule) if data.kind == "dynamic" else {}
    db.add(group)
    await db.flush()
    if data.kind == "dynamic":
        await engine.group_changed(db, group)
    elif data.device_ids is not None:
        known = set((await db.execute(select(MdmDevice.id).where(
            MdmDevice.id.in_(data.device_ids or [0]), groups.of_tenant(MdmDevice, group.tenant_id)))).scalars())
        for device_id in known - before:
            db.add(MdmGroupMember(group_id=group.id, device_id=device_id))
        if before - known:
            await db.execute(delete(MdmGroupMember).where(MdmGroupMember.group_id == group.id,
                                                          MdmGroupMember.device_id.in_(before - known)))
    await db.commit()
    after = set((await db.execute(select(MdmGroupMember.device_id).where(MdmGroupMember.group_id == group.id))).scalars())
    return list(before ^ after)


@router.post("/groups")
async def create_group(data: GroupIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    group = MdmGroup(tenant_id=orgs.current_tenant())
    try:
        engine.touch(await _save_group(db, group, data))
    except ValueError as exc:
        raise _bad(exc) from exc
    _log(admin, "group.created", f"Gruppe „{group.name}“ angelegt")
    return await get_group(group.id, db, admin)


@router.put("/groups/{group_id}")
async def update_group(group_id: int, data: GroupIn, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(get_current_admin)):
    group = await _get(db, MdmGroup, group_id, "Gruppe")
    try:
        engine.touch(await _save_group(db, group, data))
    except ValueError as exc:
        raise _bad(exc) from exc
    _log(admin, "group.updated", f"Gruppe „{group.name}“ geändert")
    return await get_group(group.id, db, admin)


@router.delete("/groups/{group_id}")
async def delete_group(group_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    group = await _get(db, MdmGroup, group_id, "Gruppe")
    affected = await groups.devices_of(db, group.tenant_id, "group", group.id)
    excluded = (await db.execute(select(MdmAssignment.id).where(
        MdmAssignment.target == "group", MdmAssignment.target_id == group.id, MdmAssignment.mode == "exclude").limit(1))).first()
    if excluded:
        raise HTTPException(status_code=409, detail="Die Gruppe nimmt Geräte von einer Zuweisung aus. Bitte zuerst dort "
                                                    "entfernen - sonst bekämen diese Geräte sie plötzlich.")
    await db.execute(delete(MdmAssignment).where(MdmAssignment.target == "group", MdmAssignment.target_id == group.id))
    name = group.name
    await db.delete(group)
    await db.commit()
    engine.touch(affected)
    _log(admin, "group.deleted", f"Gruppe „{name}“ gelöscht")
    return {"ok": True}


# =============================================================================
# Zuweisungen
# =============================================================================
class AssignmentIn(BaseModel):
    target: str = Field(pattern="^(all|group|device)$")
    target_id: Optional[int] = None
    mode: str = Field(default="include", pattern="^(include|exclude)$")
    intent: str = Field(default="required", pattern="^(required|available|remove)$")


MODELS = {"profile": (MdmProfile, "Richtlinie"), "app": (MdmApp, "App"), "compliance": (MdmCompliance, "Regel"),
          "update": (MdmUpdatePlan, "Update-Plan")}


@router.put("/assignments/{kind}/{object_id}")
async def put_assignments(kind: str, object_id: int, data: List[AssignmentIn], db: AsyncSession = Depends(get_db),
                          admin: User = Depends(get_current_admin)):
    if kind not in MODELS or len(data) > 500:
        raise HTTPException(status_code=404, detail="Unbekannt")
    row = await _get(db, MODELS[kind][0], object_id, MODELS[kind][1])
    if kind == "profile":
        _free(row)
    try:
        await groups.set_assignments(db, row.tenant_id, kind, row.id, [a.model_dump() for a in data])
    except ValueError as exc:
        raise _bad(exc) from exc
    await db.commit()
    count = await engine.touch_tenant(db, row.tenant_id)
    _log(admin, "assignment.updated", f"{MODELS[kind][1]} „{row.name}“: Zuweisung geändert")
    return {"assignments": (await views.assignments(db, kind, [row.id])).get(row.id, []), "devices": count}


def _free(profile: MdmProfile) -> MdmProfile:
    """Richtlinien einer Kindersicherung schreibt nur app/family."""
    if (profile.options or {}).get("family"):
        raise HTTPException(status_code=409, detail="Diese Richtlinie gehört zur Kindersicherung. Bitte dort die Regeln des Kindes ändern.")
    return profile


async def _drop(db: AsyncSession, kind: str, row) -> None:
    """Objekt samt Zuweisungen löschen; die Geräte räumen es beim Abgleich weg."""
    tenant_id = row.tenant_id
    await db.execute(delete(MdmAssignment).where(MdmAssignment.kind == kind, MdmAssignment.object_id == row.id))
    await store.delete(db, f"{kind}/{row.id}")
    await db.delete(row)
    await db.commit()
    await engine.touch_tenant(db, tenant_id)


# =============================================================================
# Katalog und Richtlinien
# =============================================================================
@router.get("/catalog")
async def get_catalog(platform: str = "apple", user: User = Depends(get_current_user)):
    meta = catalog.meta()
    return {"items": catalog.summary(platform), "groups": meta["groups"] if platform == "apple" else meta["android_groups"],
            "variables": meta["variables"], "skip": meta["skip"], "source": meta["source"]}


@router.get("/catalog/search")
async def search_catalog(q: str = Query(min_length=2, max_length=80), platform: str = "apple",
                         user: User = Depends(get_current_user)):
    return catalog.search(q, platform)


@router.get("/catalog/item")
async def get_catalog_item(type: str = Query(max_length=160), user: User = Depends(get_current_user)):
    item = catalog.get(type)
    if item is None:
        raise HTTPException(status_code=404, detail="Baustein nicht gefunden")
    return {**item, "refs": catalog.REFS.get(type) or {}}


class SectionIn(BaseModel):
    id: str = Field(default="", max_length=16)
    type: str = Field(max_length=160)
    name: str = Field(default="", max_length=128)
    values: Dict[str, Any] = Field(default_factory=dict)


class ProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=4000)
    platform: str = Field(default="apple", pattern="^(apple|android)$")
    priority: int = Field(default=100, ge=1, le=1000)
    enabled: bool = True
    options: Dict[str, Any] = Field(default_factory=dict)
    content: List[SectionIn] = Field(default_factory=list, max_length=100)
    version: Optional[int] = Field(default=None, description="Stand, den man bearbeitet hat - schützt vor Überschreiben")


def _build_profile(row: MdmProfile, data: ProfileIn, known: Dict[str, str]) -> tuple[MdmProfile, Dict[str, str]]:
    """Eingaben prüfen und übernehmen: (Richtlinie, Geheimnisse). Wirft ValueError mit allen Fehlern."""
    content, secrets, problems, seen, used = [], {}, [], set(), set()
    if not data.content:
        problems.append("Die Richtlinie ist noch leer.")
    for section in data.content:
        item = catalog.get(section.type)
        if item is None or item["platform"] != row.platform:
            problems.append(f"Baustein {section.type} gibt es nicht.")
            continue
        if section.type in seen and not item.get("multi"):
            problems.append(f"„{item['title']}“ darf nur einmal vorkommen.")
        seen.add(section.type)
        section_id = section.id if re.fullmatch(r"[0-9a-f]{8}", section.id or "") and section.id not in used \
            else catalog.new_section_id()
        used.add(section_id)
        try:
            values, own = catalog.split_secrets(section.type, section.values, known)
            entry = {"id": section_id, "type": section.type, "name": section.name.strip(),
                     "values": catalog.check(section.type, values)}
            profiles.normalize(entry, own)
            if row.platform == "android":
                androidpolicy.probe(entry, own)
        except catalog.CatalogError as exc:
            problems += exc.problems
            continue
        except ValueError as exc:
            problems.append(str(exc))
            continue
        secrets.update(own)
        content.append(entry)
    if problems:
        raise ValueError("\n".join(problems[:20]))
    row.name, row.description, row.content = data.name.strip(), data.description.strip(), content
    row.priority, row.enabled = data.priority, data.enabled
    row.options = {"quarantine_keep": True} if data.options.get("quarantine_keep") else {}
    return row, secrets


@router.get("/profiles")
async def list_profiles(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    assigned = await views.assignments(db, "profile")
    state = await views.counts(db, MdmDeviceProfile.profile_id, MdmDeviceProfile)
    return [{**views.profile_row(p), "assignments": assigned.get(p.id, []), "state": state.get(p.id, {})}
            for p in (await db.execute(select(MdmProfile).order_by(MdmProfile.name))).scalars() if not (p.options or {}).get("family")]


@router.get("/profiles/{profile_id}")
async def get_profile(profile_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    profile = await _get(db, MdmProfile, profile_id, "Richtlinie")
    rows = (await db.execute(select(MdmDeviceProfile, MdmDevice).join(MdmDevice, MdmDevice.id == MdmDeviceProfile.device_id)
                             .where(MdmDeviceProfile.profile_id == profile.id).order_by(MdmDevice.name).limit(2000))).all()
    return {**views.profile_row(profile, content=True),
            "assignments": (await views.assignments(db, "profile", [profile.id])).get(profile.id, []),
            "devices": [{"id": d.id, "name": alerting.device_name(d), "status": r.status, "error": r.error or "",
                         "skipped": list(((r.detail or {}).get("skipped") or {}).values())} for r, d in rows]}


@router.post("/profiles")
async def create_profile(data: ProfileIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = MdmProfile(tenant_id=orgs.current_tenant(), uuid=str(uuid.uuid4()), platform=data.platform, version=1,
                     created_by=admin.username)
    try:
        row, secrets = _build_profile(row, data, {})
    except ValueError as exc:
        raise _bad(exc) from exc
    db.add(row)
    await db.flush()
    if secrets:
        await store.put_json(db, f"profile/{row.id}", secrets, row.tenant_id)
    await db.commit()
    _log(admin, "profile.created", f"Richtlinie „{row.name}“ angelegt")
    return await get_profile(row.id, db, admin)


@router.put("/profiles/{profile_id}")
async def update_profile(profile_id: int, data: ProfileIn, db: AsyncSession = Depends(get_db),
                         admin: User = Depends(get_current_admin)):
    row = _free(await _get(db, MdmProfile, profile_id, "Richtlinie"))
    if data.version is not None and data.version != row.version:
        raise HTTPException(status_code=409, detail="Jemand hat die Richtlinie inzwischen geändert. Bitte neu laden.")
    try:
        row, secrets = _build_profile(row, data, await store.get_json(db, f"profile/{row.id}"))
    except ValueError as exc:
        raise _bad(exc) from exc
    row.version = (row.version or 1) + 1
    if secrets:
        await store.put_json(db, f"profile/{row.id}", secrets, row.tenant_id)
    else:
        await store.delete(db, f"profile/{row.id}")
    await db.commit()
    await engine.touch_tenant(db, row.tenant_id)
    _log(admin, "profile.updated", f"Richtlinie „{row.name}“ geändert (Stand {row.version})")
    return await get_profile(row.id, db, admin)


@router.post("/profiles/{profile_id}/copy")
async def copy_profile(profile_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    old = _free(await _get(db, MdmProfile, profile_id, "Richtlinie"))
    row = MdmProfile(tenant_id=old.tenant_id, uuid=str(uuid.uuid4()), platform=old.platform, version=1,
                     name=f"{old.name[:115]} (Kopie)", description=old.description, content=old.content,
                     priority=old.priority, options=old.options, enabled=old.enabled, created_by=admin.username)
    db.add(row)
    await db.flush()
    secrets = await store.get_json(db, f"profile/{old.id}")
    if secrets:
        await store.put_json(db, f"profile/{row.id}", secrets, row.tenant_id)
    await db.commit()
    return await get_profile(row.id, db, admin)


@router.delete("/profiles/{profile_id}")
async def delete_profile(profile_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = _free(await _get(db, MdmProfile, profile_id, "Richtlinie"))
    name = row.name
    await _drop(db, "profile", row)
    _log(admin, "profile.deleted", f"Richtlinie „{name}“ gelöscht", level="warning")
    return {"ok": True}


# =============================================================================
# Apps
# =============================================================================
class AppIn(BaseModel):
    platform: str = Field(default="apple", pattern="^(apple|android)$")
    store_id: str = Field(default="", max_length=300)
    country: str = Field(default="de", pattern="^[a-z]{2}$")
    config: Optional[Dict[str, Any]] = None
    options: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None
    name: Optional[str] = Field(default=None, max_length=200)


APP_SWITCHES = ("remove_on_unenroll", "no_backup", "take_over", "auto_update")


def _app_options(values: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {k: bool(values[k]) for k in APP_SWITCHES if k in values}
    extra = {k: v for k, v in (values.get("attributes") or {}).items() if k in apps.ATTRIBUTES and v not in (None, "", [])}
    if extra:
        out["attributes"] = extra
    return out


@router.get("/apps/search")
async def search_apps(q: str = Query(min_length=2, max_length=200), country: str = Query(default="de", pattern="^[a-z]{2}$"),
                      user: User = Depends(get_current_user)):
    try:
        return await apps.store_search(q, country)
    except apps.AppError as exc:
        raise _bad(exc, 502) from exc


@router.get("/apps")
async def list_apps(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    assigned = await views.assignments(db, "app")
    state = await views.counts(db, MdmDeviceApp.app_id, MdmDeviceApp)
    return [{**views.catalog_app(a), "assignments": assigned.get(a.id, []), "state": state.get(a.id, {})}
            for a in (await db.execute(select(MdmApp).order_by(MdmApp.name))).scalars()]


@router.get("/apps/{app_id}")
async def get_app(app_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    app = await _get(db, MdmApp, app_id, "App")
    rows = (await db.execute(select(MdmDeviceApp, MdmDevice).join(MdmDevice, MdmDevice.id == MdmDeviceApp.device_id)
                             .where(MdmDeviceApp.app_id == app.id).order_by(MdmDevice.name).limit(2000))).all()
    return {**views.catalog_app(app), "assignments": (await views.assignments(db, "app", [app.id])).get(app.id, []),
            "devices": [{"id": d.id, "name": alerting.device_name(d), "status": r.status, "version": r.version or "",
                         "error": r.error or "", "license": r.license or ""} for r, d in rows]}


@router.post("/apps")
async def create_app(data: AppIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """App aus dem App Store in den Katalog aufnehmen."""
    tenant_id = orgs.current_tenant()
    if data.platform == "android":
        return await _create_play(db, data, tenant_id, admin)
    try:
        found = await apps.store_lookup([data.store_id], data.country) if data.store_id.isdigit() else []
    except apps.AppError as exc:
        raise _bad(exc, 502) from exc
    if not found:
        raise HTTPException(status_code=404, detail="Der App Store kennt diese App nicht.")
    info = found[0]
    if (await db.execute(select(MdmApp.id).where(groups.of_tenant(MdmApp, tenant_id), MdmApp.platform == "apple",
                                                 MdmApp.identifier == info["identifier"]))).first():
        raise HTTPException(status_code=409, detail="Die App ist schon im Katalog.")
    app = MdmApp(tenant_id=tenant_id, platform="apple", kind="store", name=info["name"][:200], store_id=info["store_id"],
                 identifier=info["identifier"], publisher=info["publisher"][:200], version=info["version"][:64],
                 icon_url=info["icon_url"][:512], file={"min_os": info["min_os"]}, options=_app_options(data.options or {}),
                 created_by=admin.username)
    db.add(app)
    await db.commit()
    _log(admin, "app.created", f"App „{app.name}“ aufgenommen")
    return await get_app(app.id, db, admin)


async def _create_play(db: AsyncSession, data: AppIn, tenant_id: Optional[int], admin: User) -> Dict[str, Any]:
    """App aus Google Play: Paketname und Name genügen - installiert wird sie auf dem Gerät von der Person."""
    found = re.search(r"[?&]id=([A-Za-z0-9_.]+)", data.store_id)
    package = found.group(1) if found else data.store_id.strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+", package):
        raise HTTPException(status_code=400, detail="Bitte den Paketnamen (z. B. org.mozilla.firefox) oder den Link aus "
                                                    "Google Play angeben.")
    if (await db.execute(select(MdmApp.id).where(groups.of_tenant(MdmApp, tenant_id), MdmApp.platform == "android",
                                                 MdmApp.identifier == package))).first():
        raise HTTPException(status_code=409, detail="Die App ist schon im Katalog.")
    app = MdmApp(tenant_id=tenant_id, platform="android", kind="store", name=(data.name or package).strip()[:200],
                 store_id=package, identifier=package, file={}, options=_app_options(data.options or {}),
                 created_by=admin.username)
    db.add(app)
    await db.commit()
    _log(admin, "app.created", f"App „{app.name}“ aufgenommen")
    return await get_app(app.id, db, admin)


# --- Verwaltungs-App für Android ----------------------------------------------
@router.get("/android-agent")
async def android_agent(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Hinterlegte Verwaltungs-App, unter ``sms`` ihre Zusatz-App."""
    return await agentapk.public(db)


@router.post("/android-agent/refresh")
async def android_agent_refresh(db: AsyncSession = Depends(get_db), admin: User = Depends(get_operator_admin)):
    """Neueste Fassungen von GitHub holen."""
    try:
        await agentapk.refresh(db)
    except agentapk.AgentError as exc:
        raise _bad(exc, 502) from exc
    return await agentapk.public(db)


@router.post("/android-agent/upload")
async def android_agent_upload(request: Request, db: AsyncSession = Depends(get_db),
                               admin: User = Depends(get_operator_admin)):
    """Verwaltungs-App oder Zusatz-App von Hand hinterlegen - für Server ohne Internetzugang."""
    try:
        value = await agentapk.upload(db, request.stream())
    except agentapk.AgentError as exc:
        raise _bad(exc) from exc
    _log(admin, "agent.uploaded", f"{value['title']} {value['version']} hinterlegt")
    return await agentapk.public(db)


@router.post("/apps/upload")
async def upload_app(request: Request, filename: str = Query(max_length=300), app_id: Optional[int] = None,
                     db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Eigene App hochladen (.ipa oder .apk) - der Rumpf ist die Datei selbst. ``app_id``: neue Fassung einer App."""
    filename = unquote(filename).rsplit("/", 1)[-1]
    suffix = Path(filename.lower()).suffix
    if suffix not in (".ipa", ".apk"):
        raise HTTPException(status_code=400, detail="Bitte eine .ipa (iPhone) oder .apk (Android) hochladen.")
    platform = "apple" if suffix == ".ipa" else "android"
    app = await _get(db, MdmApp, app_id, "App") if app_id else None
    try:
        file = await apps.save(request.stream(), suffix)
        info = await asyncio.to_thread(apps.read_ipa if platform == "apple" else apps.read_apk, apps.path_of(file))
        if app is not None and app.identifier != info["identifier"]:
            raise apps.AppError(f"Das ist eine andere App ({info['identifier']} statt {app.identifier}).")
        if own := agentapk.APPS.get(info["identifier"]):
            raise apps.AppError(f"Die {own.title} verteilt RIMPERIO selbst. Hochladen geht unter Einrichtung.")
    except apps.AppError as exc:
        raise _bad(exc) from exc
    if app is None:
        tenant_id = orgs.current_tenant()
        app = (await db.execute(select(MdmApp).where(
            groups.of_tenant(MdmApp, tenant_id), MdmApp.platform == platform, MdmApp.kind == "enterprise",
            MdmApp.identifier == info["identifier"]))).scalar_one_or_none()
        if app is None:
            app = MdmApp(tenant_id=tenant_id, platform=platform, kind="enterprise", identifier=info["identifier"],
                         revision=0, options={}, created_by=admin.username)
            db.add(app)
    known_signer = str((app.file or {}).get("signer") or "")
    if platform == "android" and known_signer and known_signer != info["signer"]:
        raise HTTPException(status_code=409, detail="Diese Fassung ist anders unterschrieben als die vorige. Android nimmt sie "
                                                    "nicht als Update an. Bitte die alte App entfernen und neu aufnehmen.")
    app.name, app.version, app.version_code = (info["name"] or info["identifier"])[:200], info["version"][:64], info["version_code"]
    app.publisher, app.revision = str(info.get("signer") or "")[:200] if platform == "apple" else app.publisher or "", (app.revision or 0) + 1
    app.file = {**file, "name": filename, **{k: info[k] for k in ("min_os", "signer", "expires", "warnings") if info.get(k)}}
    await db.flush()
    # Neue Fassung, neuer Versuch: die Wartezeit nach dem letzten gilt nicht mehr.
    await db.execute(update(MdmDeviceApp).where(MdmDeviceApp.app_id == app.id).values(tries=0)
                     .execution_options(synchronize_session=False))
    await db.commit()
    await _tidy_files(db)
    await engine.touch_tenant(db, app.tenant_id)
    _log(admin, "app.uploaded", f"App „{app.name}“ {app.version} hochgeladen")
    return await get_app(app.id, db, admin)


async def _tidy_files(db: AsyncSession) -> None:
    """Dateien löschen, die zu keiner App mehr gehören - auch über Mandanten hinweg."""
    if not apps.DATA_DIR.is_dir():
        return
    used = {str((f or {}).get("stored") or "") for f in (await db.execute(
        select(MdmApp.file).execution_options(**tenancy.ALL_TENANTS))).scalars()}
    for path in apps.DATA_DIR.iterdir():
        if path.suffix in (".ipa", ".apk") and path.name not in used:
            path.unlink(missing_ok=True)


@router.put("/apps/{app_id}")
async def update_app(app_id: int, data: AppIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    app = await _get(db, MdmApp, app_id, "App")
    before = (app.config, (app.options or {}).get("attributes"))
    if data.name:
        app.name = data.name.strip()
    if data.enabled is not None:
        app.enabled = data.enabled
    if data.options is not None:
        app.options = _app_options(data.options)
    if data.config is not None:
        app.config, secrets = apps.split_config(data.config, await store.get_json(db, f"app/{app.id}"))
        if secrets:
            await store.put_json(db, f"app/{app.id}", secrets, app.tenant_id)
        else:
            await store.delete(db, f"app/{app.id}")
    if before != (app.config, (app.options or {}).get("attributes")):
        app.revision = (app.revision or 0) + 1
    await db.commit()
    await engine.touch_tenant(db, app.tenant_id)
    _log(admin, "app.updated", f"App „{app.name}“ geändert")
    return await get_app(app.id, db, admin)


@router.delete("/apps/{app_id}")
async def delete_app(app_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Aus dem Katalog nehmen. Auf den Geräten bleibt die App - zum Entfernen „entfernen“ zuweisen."""
    app = await _get(db, MdmApp, app_id, "App")
    name = app.name
    await db.execute(update(MdmDeviceApp).where(MdmDeviceApp.app_id == app.id).values(app_id=None)
                     .execution_options(synchronize_session=False))
    await _drop(db, "app", app)
    await _tidy_files(db)
    _log(admin, "app.deleted", f"App „{name}“ aus dem Katalog genommen")
    return {"ok": True}


# =============================================================================
# Regeln (Compliance) und Updates
# =============================================================================
class ComplianceIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=2000)
    platform: str = Field(default="any", pattern="^(any|apple|android)$")
    rules: Dict[str, Any] = Field(default_factory=dict)
    actions: List[Dict[str, Any]] = Field(default_factory=list, max_length=20)
    enabled: bool = True


@router.get("/compliance")
async def list_compliance(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    assigned = await views.assignments(db, "compliance")
    return {"rules": compliance.RULES, "actions": compliance.ACTIONS,
            "policies": [{**views.compliance_row(c), "assignments": assigned.get(c.id, [])}
                         for c in (await db.execute(select(MdmCompliance).order_by(MdmCompliance.name))).scalars()]}


async def _save_compliance(db: AsyncSession, row: MdmCompliance, data: ComplianceIn) -> Dict[str, Any]:
    try:
        row.rules, row.actions = compliance.clean_rules(data.rules), compliance.clean_actions(data.actions)
    except ValueError as exc:
        raise _bad(exc) from exc
    row.name, row.description, row.platform, row.enabled = data.name.strip(), data.description.strip(), data.platform, data.enabled
    db.add(row)
    await db.commit()
    await engine.touch_tenant(db, row.tenant_id)
    return {**views.compliance_row(row), "assignments": (await views.assignments(db, "compliance", [row.id])).get(row.id, [])}


@router.post("/compliance")
async def create_compliance(data: ComplianceIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    out = await _save_compliance(db, MdmCompliance(tenant_id=orgs.current_tenant()), data)
    _log(admin, "compliance.created", f"Regel „{data.name}“ angelegt")
    return out


@router.put("/compliance/{policy_id}")
async def update_compliance(policy_id: int, data: ComplianceIn, db: AsyncSession = Depends(get_db),
                            admin: User = Depends(get_current_admin)):
    out = await _save_compliance(db, await _get(db, MdmCompliance, policy_id, "Regel"), data)
    _log(admin, "compliance.updated", f"Regel „{data.name}“ geändert")
    return out


@router.delete("/compliance/{policy_id}")
async def delete_compliance(policy_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    await _drop(db, "compliance", await _get(db, MdmCompliance, policy_id, "Regel"))
    return {"ok": True}


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    platform: str = Field(default="apple", pattern="^(apple|android)$")
    config: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


@router.get("/updates")
async def list_updates(refresh: bool = False, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    known = await osupdates.load(db)
    if refresh or not known:
        known = await osupdates.refresh(db, force=True)
    assigned = await views.assignments(db, "update")
    devices = (await db.execute(select(MdmDevice).where(MdmDevice.status == "enrolled"))).scalars().all()
    return {"plans": [{**views.plan_row(p), "assignments": assigned.get(p.id, [])}
                      for p in (await db.execute(select(MdmUpdatePlan).order_by(MdmUpdatePlan.name))).scalars()],
            "catalog": {"at": known.get("at") or "", "error": known.get("error") or "",
                        "versions": [{k: v for k, v in e.items() if k != "products"} for e in known.get("versions") or []]},
            "devices": [{**views.device_row(d), "update": views.update_state(d),
                         "newest": (osupdates.newest(known.get("versions") or [], d.product or "") or {}).get("version", ""),
                         "enforceable": commands.is_apple(d) and osupdates.supported(d)} for d in devices]}


async def _save_plan(db: AsyncSession, row: MdmUpdatePlan, data: PlanIn) -> Dict[str, Any]:
    try:
        config = osupdates.clean(data.platform, data.config)
    except (ValueError, TypeError) as exc:
        raise _bad(exc) from exc
    if config != row.config:
        row.state = {}                                              # neue Vorgabe, neue Fristen
    row.name, row.platform, row.config, row.enabled = data.name.strip(), data.platform, config, data.enabled
    db.add(row)
    await db.commit()
    await engine.touch_tenant(db, row.tenant_id)
    return {**views.plan_row(row), "assignments": (await views.assignments(db, "update", [row.id])).get(row.id, [])}


@router.post("/updates")
async def create_plan(data: PlanIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    out = await _save_plan(db, MdmUpdatePlan(tenant_id=orgs.current_tenant()), data)
    _log(admin, "update.created", f"Update-Plan „{data.name}“ angelegt")
    return out


@router.put("/updates/{plan_id}")
async def update_plan(plan_id: int, data: PlanIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    out = await _save_plan(db, await _get(db, MdmUpdatePlan, plan_id, "Update-Plan"), data)
    _log(admin, "update.updated", f"Update-Plan „{data.name}“ geändert")
    return out


@router.delete("/updates/{plan_id}")
async def delete_plan(plan_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    await _drop(db, "update", await _get(db, MdmUpdatePlan, plan_id, "Update-Plan"))
    return {"ok": True}


# =============================================================================
# Apple Business: Geräte (ade) und App-Lizenzen (vpp)
# =============================================================================
class ConnectionIn(BaseModel):
    kind: str = Field(pattern="^(ade|vpp)$")
    name: str = Field(default="", max_length=128)


@router.get("/connections")
async def list_connections(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return [views.connection_row(c) for c in (await db.execute(select(MdmConnection).order_by(MdmConnection.id))).scalars()]


@router.post("/connections")
async def create_connection(data: ConnectionIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = MdmConnection(tenant_id=orgs.current_tenant(), kind=data.kind, name=data.name.strip(), status="new", config={}, state={})
    db.add(row)
    await db.flush()
    if data.kind == "ade":
        await ade.prepare(db, row)
    await db.commit()
    return views.connection_row(row)


async def _connection(db: AsyncSession, connection_id: int, kind: str = "") -> MdmConnection:
    row = await _get(db, MdmConnection, connection_id, "Verbindung")
    if kind and row.kind != kind:
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return row


@router.get("/connections/{connection_id}/key")
async def connection_key(connection_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Öffentlicher Schlüssel (.pem) zum Hochladen in Apple Business."""
    row = await _connection(db, connection_id, "ade")
    return Response((row.config or {}).get("cert") or "", media_type="application/x-pem-file",
                    headers={"Content-Disposition": 'attachment; filename="rimperio-apple-business.pem"'})


@router.post("/connections/{connection_id}/token")
async def connection_token(connection_id: int, request: Request, takeover: bool = False, db: AsyncSession = Depends(get_db),
                           admin: User = Depends(get_current_admin)):
    """Token-Datei aus Apple Business (.p7m bzw. .vpptoken) hinterlegen."""
    row, raw = await _connection(db, connection_id), await _raw(request)
    try:
        if row.kind == "ade":
            await ade.set_token(db, row, raw)
            await ade.sync(db, row)
        else:
            token, org = vpp.read_token(raw), await _org(db, row.tenant_id)
            await store.put(db, f"connection/{row.id}", token["raw"], row.tenant_id)
            row.expires_at, row.state, row.status = token["expires"], {**(row.state or {}), "org_name": token["org"]}, "ok"
            await db.commit()
            await vpp.sync(db, row)
            other = (row.config or {}).get("used_by") or ""
            if other and other != "RIMPERIO" and not takeover:
                return {**views.connection_row(row), "warning": f"Dieses Token benutzt schon eine andere Verwaltung: "
                        f"{other}. Zwei Verwaltungen nehmen sich gegenseitig die Lizenzen weg."}
            await vpp.claim(db, row, server_id=org.uuid, name=orgs.display_name(org))
    except TROUBLE as exc:
        raise _bad(exc) from exc
    await alerting.resolve(db, f"mdm:conn:{row.id}", quiet=True)
    await db.commit()
    _log(admin, "connection.token", "Token von Apple Business hinterlegt")
    return views.connection_row(row)


@router.post("/connections/{connection_id}/sync")
async def connection_sync(connection_id: int, full: bool = False, db: AsyncSession = Depends(get_db),
                          admin: User = Depends(get_current_admin)):
    row = await _connection(db, connection_id)
    try:
        counts = await (ade.sync(db, row, full=full) if row.kind == "ade" else vpp.sync(db, row))
    except TROUBLE as exc:
        raise _bad(exc, 502) from exc
    return {**views.connection_row(row), "counts": counts}


@router.post("/connections/{connection_id}/renew-key")
async def connection_renew(connection_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _connection(db, connection_id, "ade")
    await ade.prepare(db, row)
    return views.connection_row(row)


@router.post("/connections/{connection_id}/discovery")
async def connection_discovery(connection_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Private iPhones: Apple nennt den Geräten diesen Server - ohne eigene Datei auf der Firmen-Webseite."""
    row = await _connection(db, connection_id, "ade")
    from ..mdm import links
    try:
        await ade.set_discovery(db, row, links.url(await _org(db, row.tenant_id), "/api/mdm/apple/discovery"))
    except TROUBLE as exc:
        raise _bad(exc, 502) from exc
    return views.connection_row(row)


@router.delete("/connections/{connection_id}")
async def delete_connection(connection_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _connection(db, connection_id)
    await alerting.resolve(db, f"mdm:conn:{row.id}", quiet=True)
    await store.delete(db, f"connection/{row.id}")
    await db.delete(row)
    await db.commit()
    _log(admin, "connection.deleted", "Verbindung zu Apple Business entfernt", level="warning")
    return {"ok": True}


class AdeProfileIn(BaseModel):
    connection_id: int
    name: str = Field(min_length=1, max_length=125)
    settings: Dict[str, Any] = Field(default_factory=dict)
    group_ids: List[int] = Field(default_factory=list)
    is_default: bool = False


@router.get("/ade")
async def ade_state(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    return {"profiles": [views.ade_profile_row(p) for p in (await db.execute(
                select(MdmAdeProfile).order_by(MdmAdeProfile.name))).scalars()],
            "devices": [views.ade_device_row(d) for d in (await db.execute(select(MdmAdeDevice).where(
                MdmAdeDevice.removed.is_(False)).order_by(MdmAdeDevice.serial).limit(5000))).scalars()],
            "skip": catalog.meta()["skip"], "defaults": ade.PROFILE_DEFAULTS}


async def _save_ade(db: AsyncSession, row: MdmAdeProfile, data: AdeProfileIn) -> Dict[str, Any]:
    connection = await _connection(db, data.connection_id, "ade")
    try:
        row.settings = ade.clean_settings(data.settings)
    except ValueError as exc:
        raise _bad(exc) from exc
    row.tenant_id, row.connection_id, row.name = connection.tenant_id, connection.id, data.name.strip()
    row.group_ids = list((await db.execute(select(MdmGroup.id).where(
        MdmGroup.id.in_(data.group_ids or [0]), groups.of_tenant(MdmGroup, connection.tenant_id)))).scalars())
    if data.is_default:
        await db.execute(update(MdmAdeProfile).where(MdmAdeProfile.connection_id == connection.id).values(is_default=False))
    row.is_default = data.is_default
    db.add(row)
    await db.commit()
    try:
        await ade.publish(db, connection, row, await _org(db, connection.tenant_id))
    except TROUBLE as exc:
        row.error = str(exc)[:500]
        await db.commit()
    return views.ade_profile_row(row)


@router.post("/ade/profiles")
async def create_ade_profile(data: AdeProfileIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    return await _save_ade(db, MdmAdeProfile(), data)


@router.put("/ade/profiles/{profile_id}")
async def update_ade_profile(profile_id: int, data: AdeProfileIn, db: AsyncSession = Depends(get_db),
                             admin: User = Depends(get_current_admin)):
    return await _save_ade(db, await _get(db, MdmAdeProfile, profile_id, "Einrichtungsprofil"), data)


@router.delete("/ade/profiles/{profile_id}")
async def delete_ade_profile(profile_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    row = await _get(db, MdmAdeProfile, profile_id, "Einrichtungsprofil")
    devices = (await db.execute(select(MdmAdeDevice).where(MdmAdeDevice.profile_id == row.id))).scalars().all()
    if any(not d.removed for d in devices):
        raise HTTPException(status_code=409, detail="Das Profil ist noch Geräten zugeordnet.")
    await db.delete(row)
    await db.commit()
    return {"ok": True}


class AdeAssignIn(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=5000)
    profile_id: Optional[int] = None
    user_name: Optional[str] = Field(default=None, max_length=200)
    user_email: Optional[str] = Field(default=None, max_length=200)


@router.put("/ade/devices")
async def assign_ade(data: AdeAssignIn, db: AsyncSession = Depends(get_db), admin: User = Depends(get_current_admin)):
    """Geräten aus Apple Business ein Einrichtungsprofil oder vorab eine Person zuordnen."""
    rows = (await db.execute(select(MdmAdeDevice).where(MdmAdeDevice.id.in_(data.ids)))).scalars().all()
    touched: Dict[int, MdmConnection] = {}
    profile = await _get(db, MdmAdeProfile, data.profile_id, "Einrichtungsprofil") if data.profile_id else None
    for row in rows:
        if profile is not None:
            if row.connection_id != profile.connection_id:
                raise HTTPException(status_code=400, detail="Profil und Gerät gehören zu verschiedenen Verbindungen.")
            if row.profile_id != profile.id:
                row.profile_id, row.profile_status = profile.id, "empty"
        for key in ("user_name", "user_email"):
            if getattr(data, key) is not None:
                setattr(row, key, getattr(data, key).strip())
        touched[row.connection_id] = None
    await db.commit()
    done, error = 0, ""
    for connection_id in touched:
        try:
            done += await ade.assign_pending(db, await _connection(db, connection_id, "ade"))
        except TROUBLE as exc:
            error = str(exc)
    return {"assigned": done, "error": error}
