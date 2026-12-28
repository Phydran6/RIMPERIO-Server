# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - Adressen, die Mobilgeräte selbst aufrufen (ohne Anmeldung am Portal)
# ==============================================================================
"""
Hier klopfen Geräte an, keine Benutzer. Ausgewiesen wird sich je Adresse anders:

* ``scep``              Einmal-Kennwort aus dem Registrierungsprofil
* ``checkin/connect``   Unterschrift mit dem Gerätezertifikat (``Mdm-Signature``)
* ``asset/manifest``    unterschriebener Link, nur für dieses eine Gerät
* ``ade``               Werkszertifikat des iPhones und die Adresse, die nur Apple kennt
* ``byod``              Einladungscode des Benutzers
* ``android``           Geräteschlüssel aus der Registrierung (Bearer), gespeichert ist nur sein Abdruck

Alle Antworten sind knapp: Wer hier Fehler probiert, soll nichts lernen.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import plistlib
import re
import time
from datetime import datetime
from typing import Any, Dict
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import agentwake, diskguard, tenancy
from ..database import async_session, get_db
from ..family import engine as family
from ..limiter import limiter
from ..mdm import ade, agentapk, android, apple, apps, ddm, devicelogs, enroll, links, pages, pki, profiles, scep, store
from ..mdm import org as orgs
from ..models import MdmAdeProfile, MdmApp, MdmCertificate, MdmChallenge, MdmDevice, MdmOrg, MdmProfile

router = APIRouter(prefix="/api/mdm", tags=["Mobilgeräte (Geräte)"])
wellknown = APIRouter(tags=["Mobilgeräte (Geräte)"])
logger = logging.getLogger("rimperio.mdm.device")

ALL = tenancy.ALL_TENANTS
PROFILE_TYPE = "application/x-apple-aspen-config"
SCEP_LIMIT = 256 * 1024
MESSAGE_LIMIT = 40 * 1024 * 1024            # Listen aller Apps und Zertifikate können groß sein


async def _body(request: Request, limit: int) -> bytes:
    """Rumpf lesen, aber nie mehr als ``limit`` Bytes."""
    if int(request.headers.get("content-length") or 0) > limit:
        raise HTTPException(status_code=413, detail="Zu groß")
    out = bytearray()
    async for chunk in request.stream():
        out += chunk
        if len(out) > limit:
            raise HTTPException(status_code=413, detail="Zu groß")
    return bytes(out)


def _profile(raw: bytes) -> Response:
    return Response(raw, media_type=PROFILE_TYPE, headers={
        "Content-Disposition": 'attachment; filename="rimperio.mobileconfig"', "Cache-Control": "no-store"})


def _plist(data: Dict[str, Any], status: int = 200) -> Response:
    return Response(plistlib.dumps(data), status_code=status, media_type="application/xml")


# =============================================================================
# SCEP: Zertifikate für Geräte
# =============================================================================
@router.get("/apple/scep/{org_uuid}", include_in_schema=False)
@limiter.limit("240/minute")
async def scep_get(request: Request, org_uuid: str, operation: str = "", message: str = "",
                   db: AsyncSession = Depends(get_db)):
    org = await orgs.by_uuid(db, org_uuid)
    if org is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    if operation == "GetCACaps":
        return Response(scep.CAPS, media_type="text/plain")
    cert, _ = await pki.ensure_ca(db, org)
    if operation == "GetCACert":
        return Response(pki.der(cert), media_type="application/x-x509-ca-cert")
    if operation == "PKIOperation":
        try:
            raw = base64.b64decode(unquote(message).replace(" ", "+"))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Anfrage nicht lesbar") from exc
        return await _issue(db, org, raw)
    raise HTTPException(status_code=400, detail="Unbekannter Vorgang")


@router.post("/apple/scep/{org_uuid}", include_in_schema=False)
@limiter.limit("240/minute")
async def scep_post(request: Request, org_uuid: str, operation: str = "", db: AsyncSession = Depends(get_db)):
    org = await orgs.by_uuid(db, org_uuid)
    if org is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    if operation not in ("", "PKIOperation"):
        raise HTTPException(status_code=400, detail="Unbekannter Vorgang")
    return await _issue(db, org, await _body(request, SCEP_LIMIT))


async def _issue(db: AsyncSession, org: MdmOrg, raw: bytes) -> Response:
    ca_cert, ca_key = await pki.ensure_ca(db, org)
    try:
        wanted = scep.parse(raw, ca_cert, ca_key)
    except scep.ScepError as exc:
        logger.warning("SCEP-Anfrage abgelehnt: %s", exc)
        raise HTTPException(status_code=400, detail="Anfrage abgelehnt") from exc
    try:
        cert = await _certificate(db, org, wanted, ca_cert, ca_key)
        await db.commit()
        answer = scep.respond(wanted, ca_cert, ca_key, cert=cert)
    except scep.ScepError as exc:
        await db.rollback()
        logger.warning("SCEP: kein Zertifikat ausgestellt: %s", exc)
        answer = scep.respond(wanted, ca_cert, ca_key, fail=exc.fail)
    return Response(answer, media_type="application/x-pki-message")


async def _certificate(db: AsyncSession, org: MdmOrg, wanted: scep.Request, ca_cert, ca_key):
    """Zertifikat ausstellen - wofür, steht im Einmal-Kennwort, nicht in der Anfrage."""
    public = wanted.csr.public_key()
    if getattr(public, "key_size", 0) < 2048:
        raise scep.ScepError("Der Schlüssel ist zu kurz", scep.BAD_ALG)
    now = datetime.utcnow()
    if not wanted.challenge:
        # Erneuerung ohne Kennwort: nur mit dem noch gültigen Zertifikat unterschrieben.
        old = (await db.execute(select(MdmCertificate).where(
            MdmCertificate.fingerprint == pki.fingerprint(wanted.signer), MdmCertificate.org_id == org.id,
            MdmCertificate.revoked_at.is_(None), MdmCertificate.not_after > now)
            .execution_options(**ALL))).scalar_one_or_none()
        if old is None or old.purpose != "client":
            raise scep.ScepError("Ohne Kennwort", scep.BAD_MESSAGE_CHECK)
        purpose, detail, device_id, enrollment_id = "client", dict(old.detail or {}), old.device_id, None
    else:
        # In einem Schritt einlösen: zwei gleichzeitige Anfragen bekommen nie zwei Zertifikate.
        row = (await db.execute(update(MdmChallenge).where(
            MdmChallenge.token_hash == pki.digest(wanted.challenge), MdmChallenge.org_id == org.id,
            MdmChallenge.purpose.in_(("identity", "client")), MdmChallenge.used_at.is_(None),
            MdmChallenge.expires_at > now).values(used_at=now)
            .returning(MdmChallenge.purpose, MdmChallenge.detail, MdmChallenge.device_id, MdmChallenge.enrollment_id)
            .execution_options(synchronize_session=False, **ALL))).first()
        if row is None:
            raise scep.ScepError("Das Einmal-Kennwort gilt nicht", scep.BAD_MESSAGE_CHECK)
        purpose, detail, device_id, enrollment_id = row[0], dict(row[1] or {}), row[2], row[3]
    if device_id is not None:
        device = (await db.execute(select(MdmDevice.status).where(MdmDevice.id == device_id)
                                   .execution_options(**ALL))).scalar_one_or_none()
        if device not in ("enrolled", "pending"):
            raise scep.ScepError("Das Gerät ist nicht mehr verwaltet")
    name = orgs.display_name(org)
    if purpose == "identity":
        cert = pki.issue(ca_cert, ca_key, public, common_name="RIMPERIO MDM", organization=name, unit=pki.IDENTITY_UNIT)
    else:
        cert = pki.issue(ca_cert, ca_key, public, common_name=str(detail.get("cn") or "Gerät"), organization=name,
                         days=int(detail.get("days") or 365), email=detail.get("email") or "",
                         dns=detail.get("dns") or "", upn=detail.get("upn") or "")
    db.add(pki.record(cert, org, purpose=purpose, device_id=device_id, enrollment_id=enrollment_id, detail=detail))
    await db.flush()
    return cert


# =============================================================================
# Check-in und Befehle
# =============================================================================
async def _talk(request: Request, db: AsyncSession, handler) -> Response:
    raw = await _body(request, MESSAGE_LIMIT)
    try:
        caller = await apple.identify(db, request.headers.get("mdm-signature") or "", raw)
        answer = await handler(db, caller, apple.read_plist(raw))
    except apple.Refused as exc:
        await db.rollback()
        if exc.status != 410:
            logger.info("Mobilgerät abgewiesen (%s): %s", exc.status, exc.text)
        return _plist(exc.body, exc.status) if exc.body else Response(status_code=exc.status)
    if answer is None:
        return Response(status_code=200)
    kind = "application/json" if answer[:1] == b"{" else "application/xml"
    return Response(answer, media_type=kind)


@router.put("/apple/checkin", include_in_schema=False)
async def checkin(request: Request, db: AsyncSession = Depends(get_db)):
    return await _talk(request, db, apple.checkin)


@router.put("/apple/connect", include_in_schema=False)
async def connect(request: Request, db: AsyncSession = Depends(get_db)):
    return await _talk(request, db, apple.connect)


# =============================================================================
# Dateien, die ein Gerät über einen unterschriebenen Link holt
# =============================================================================
async def _linked(db: AsyncSession, kind: str, token: str):
    found = await links.read(db, kind, token)
    if found is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    org, data = found
    device = (await db.execute(select(MdmDevice).where(MdmDevice.id == int(data.get("d") or 0))
                               .execution_options(**ALL))).scalar_one_or_none()
    if device is None or device.status != "enrolled" or device.tenant_id != org.tenant_id:
        raise HTTPException(status_code=404, detail="Unbekannt")
    return org, data, device


@router.get("/apple/asset/{token}", include_in_schema=False)
@limiter.limit("300/minute")
async def asset(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    from ..mdm import engine
    org, data, device = await _linked(db, "asset", token)
    # Nur, was dem Gerät gerade zugewiesen ist - ein alter Link öffnet nichts mehr.
    known = await engine.declarations(db, device, org)
    if ddm.declaration_id(int(data["p"]), str(data["s"])) not in known:
        raise HTTPException(status_code=404, detail="Unbekannt")
    profile = (await db.execute(select(MdmProfile).where(MdmProfile.id == int(data["p"]))
                                .execution_options(**ALL))).scalar_one_or_none()
    section = next((s for s in (profile.content if profile else []) or [] if s.get("id") == data["s"]), None)
    if section is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    try:
        raw, kind = await ddm.asset_content(db, org, device, profile, section)
    except (store.StoreError, profiles.ProfileError, KeyError, ValueError) as exc:
        logger.warning("Baustein %s für Gerät %s nicht lieferbar: %s", data["s"], device.id, exc)
        raise HTTPException(status_code=503, detail="Gerade nicht verfügbar") from exc
    return Response(raw, media_type=kind, headers={"Cache-Control": "no-store"})


async def _package(db: AsyncSession, token: str):
    org, data, device = await _linked(db, "app", token)
    app = (await db.execute(select(MdmApp).where(MdmApp.id == int(data.get("a") or 0))
                            .execution_options(**ALL))).scalar_one_or_none()
    path = apps.path_of(app.file) if app is not None and app.tenant_id == org.tenant_id else None
    if path is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    return org, app, path


@router.get("/apple/manifest/{token}", include_in_schema=False)
@limiter.limit("120/minute")
async def manifest(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    org, app, _ = await _package(db, token)
    return Response(apps.manifest(app, links.url(org, f"/api/mdm/apple/app/{token}/app.ipa")), media_type="text/xml")


@router.get("/apple/app/{token}/app.ipa", include_in_schema=False)
@limiter.limit("600/minute")
async def package(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    _, _, path = await _package(db, token)
    return FileResponse(path, media_type="application/octet-stream")


# =============================================================================
# Einladung: Seite auf dem Gerät
# =============================================================================
def _page(content: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(content, status_code=status, headers={
        "Content-Security-Policy": pages.CSP, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/enroll/{token}", include_in_schema=False)
@limiter.limit("30/minute")
async def enroll_page(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    row = await enroll.find(db, token)
    reason = enroll.usable(row)
    if reason:
        return _page(pages.message("Einladung gilt nicht", reason), 404 if row is None else 410)
    org = await orgs.ensure(db, row.tenant_id)
    agent, code, qr = request.headers.get("user-agent") or "", enroll.normalize(token), ""
    if row.platform == "android" and row.channel == "owner":
        app = await agentapk.info(db)                       # ohne WLAN: Danach fragt das neue Handy selbst
        qr = links.qr(android.provisioning(org, app, code, {"system_apps": (row.options or {}).get("system_apps", True)})) \
            if app.get("sha256") else ""
    page = pages.invitation(org, row, code, agent, qr)
    if re.search(r"iPhone|iPad|Android", agent):            # nicht die Vorschau eines Mailprogramms
        enroll.track(row, "opened")
        await db.commit()
    return _page(page)


@router.get("/enroll/{token}/profile", include_in_schema=False)
@limiter.limit("10/minute")
async def enroll_profile(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    row = await enroll.find(db, token)
    if row is None:
        return _page(pages.message("Einladung gilt nicht", enroll.usable(None)), 404)
    try:
        return _profile(await enroll.for_invitation(db, row))
    except (enroll.EnrollError, store.StoreError) as exc:
        return _page(pages.message("Das hat nicht geklappt", str(exc)), 409)


# =============================================================================
# Apple Business: Gerät richtet sich beim ersten Einschalten ein
# =============================================================================
@router.post("/apple/ade/{token}", include_in_schema=False)
@limiter.limit("120/minute")
async def ade_enroll(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    found = await links.read(db, "ade", token)
    if found is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    org, data = found
    setup = (await db.execute(select(MdmAdeProfile).where(MdmAdeProfile.id == int(data.get("p") or 0))
                              .execution_options(**ALL))).scalar_one_or_none()
    if setup is None or setup.tenant_id != org.tenant_id:
        raise HTTPException(status_code=404, detail="Unbekannt")
    try:
        info = ade.machine_info(await _body(request, SCEP_LIMIT))
        outdated = enroll.needs_update(setup, info)
        if outdated:
            return JSONResponse(outdated, status_code=403)
        return _profile(await enroll.for_ade(db, org, setup, info))
    except (ade.AdeError, enroll.EnrollError, store.StoreError) as exc:
        logger.warning("Automatische Einrichtung abgewiesen: %s", exc)
        raise HTTPException(status_code=400, detail="Abgelehnt") from exc


# =============================================================================
# Private iPhones: Anmeldung mit dem verwalteten Apple-Account
# =============================================================================
@wellknown.get("/.well-known/com.apple.remotemanagement", include_in_schema=False)
@limiter.limit("60/minute")
async def discovery(request: Request, db: AsyncSession = Depends(get_db)):
    org = await enroll.org_for_account(db, request.query_params.get("user-identifier") or "")
    if org is None or not orgs.server_url(org):
        return JSONResponse({"code": "com.apple.well-known.failed", "description": "unknown account",
                             "message": "Für diesen Account liegt keine Einladung vor. Bitte bei der IT melden."},
                            status_code=403)
    return JSONResponse(enroll.discovery(org))


@router.get("/apple/discovery", include_in_schema=False)
@limiter.limit("60/minute")
async def discovery_apple(request: Request, db: AsyncSession = Depends(get_db)):
    """Dieselbe Auskunft unter einer Adresse, die man Apple Business nennen kann."""
    return await discovery(request, db)


async def _org(db: AsyncSession, org_uuid: str) -> MdmOrg:
    org = await orgs.by_uuid(db, org_uuid)
    if org is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    return org


@router.post("/apple/byod/{org_uuid}", include_in_schema=False)
@limiter.limit("30/minute")
async def byod(request: Request, org_uuid: str, db: AsyncSession = Depends(get_db)):
    org = await _org(db, org_uuid)
    bearer = (request.headers.get("authorization") or "").partition(" ")[2].strip()
    if bearer:
        try:
            raw = await enroll.for_byod(db, org, bearer)
        except enroll.EnrollError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if raw is not None:
            return _profile(raw)
    page = links.url(org, f"/api/mdm/apple/byod/{org.uuid}/login")
    return Response(status_code=401, headers={"WWW-Authenticate": f'Bearer method="apple-as-web", url="{page}"'})


@router.get("/apple/byod/{org_uuid}/login", include_in_schema=False)
@limiter.limit("30/minute")
async def byod_page(request: Request, org_uuid: str, db: AsyncSession = Depends(get_db)):
    org = await _org(db, org_uuid)
    return _page(pages.sign_in(org, request.query_params.get("user-identifier") or ""))


@router.post("/apple/byod/{org_uuid}/login", include_in_schema=False)
@limiter.limit("10/minute")
async def byod_sign_in(request: Request, org_uuid: str, db: AsyncSession = Depends(get_db)):
    from urllib.parse import parse_qs
    org = await _org(db, org_uuid)
    form = parse_qs((await _body(request, 8192)).decode("utf-8", "replace"))
    account, code = (form.get("account") or [""])[0], (form.get("code") or [""])[0]
    try:
        token = await enroll.sign_in(db, org, account, code)
    except enroll.EnrollError as exc:
        return _page(pages.sign_in(org, account, str(exc)), 403)
    return Response(status_code=308, headers={
        "Location": f"apple-remotemanagement-user-login://authentication-results?access-token={quote(token)}"})


# =============================================================================
# Android: die eigene Verwaltungs-App
# =============================================================================
ANDROID_LIMIT = 8 * 1024 * 1024
WAIT_SECONDS = 50


async def _json(request: Request, limit: int = ANDROID_LIMIT) -> Dict[str, Any]:
    try:
        data = json.loads(await _body(request, limit) or b"{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Anfrage nicht lesbar") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Anfrage nicht lesbar")
    return data


def _refused(exc: android.Refused) -> JSONResponse:
    return JSONResponse({"error": exc.text}, status_code=exc.status)


@router.get("/enroll/{token}/ca", include_in_schema=False)
@limiter.limit("30/minute")
async def enroll_ca(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    """Eigene Zertifizierungsstelle des Webservers. Die App prüft sie gegen die Prüfsumme aus dem QR-Code."""
    row = await enroll.find(db, token)
    pem = "" if enroll.usable(row) else orgs.settings(await orgs.ensure(db, row.tenant_id))["tls_ca"]
    if not pem:
        raise HTTPException(status_code=404, detail="Unbekannt")
    return Response(pem, media_type="application/x-pem-file")


@router.get("/android/agent.apk", include_in_schema=False)
@limiter.limit("120/minute")
async def agent_apk(request: Request, db: AsyncSession = Depends(get_db)):
    path = agentapk.path(await agentapk.info(db))
    if path is None:
        raise HTTPException(status_code=404, detail="Die Verwaltungs-App liegt noch nicht auf dem Server.")
    return FileResponse(path, media_type="application/vnd.android.package-archive", filename="rimperio-mdm.apk")


@router.get("/android/sms.apk", include_in_schema=False)
@limiter.limit("120/minute")
async def sms_apk(request: Request, db: AsyncSession = Depends(get_db)):
    path = agentapk.path(await agentapk.info(db, agentapk.SMS))
    if path is None:
        raise HTTPException(status_code=404, detail="Die Zusatz-App für SMS liegt noch nicht auf dem Server.")
    return FileResponse(path, media_type="application/vnd.android.package-archive", filename="rimperio-sms.apk")


@router.post("/android/enroll", include_in_schema=False)
@limiter.limit("20/minute")
async def android_enroll(request: Request, db: AsyncSession = Depends(get_db)):
    data = await _json(request, SCEP_LIMIT)
    try:
        return await android.enroll_device(db, data)
    except android.Refused as exc:
        await db.rollback()
        await android.note_failure(db, str(data.get("code") or ""), exc.text, data.get("info"))
        return _refused(exc)
    except Exception:
        await db.rollback()
        await android.note_failure(db, str(data.get("code") or ""), "Fehler auf dem Server - Einzelheiten im Protokoll des "
                                                                    "Backends.", data.get("info"))
        raise


@router.post("/android/progress", include_in_schema=False)
@limiter.limit("30/minute")
async def android_progress(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        return await android.progress(db, await _json(request, 16 * 1024))
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)


@router.post("/android/checkin", include_in_schema=False)
async def android_checkin(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        # Erst ausweisen, dann lesen: Wer keinen Schlüssel hat, soll keine 8 MB schicken können.
        await android.identify(db, request.headers.get("authorization") or "")
        data = await _json(request)
        device, org = await android.identify(db, request.headers.get("authorization") or "", lock=True)
        return await android.checkin(db, device, org, data)
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)


@router.post("/android/logs", include_in_schema=False)
@limiter.limit("120/minute")
async def android_logs(request: Request, db: AsyncSession = Depends(get_db)):
    """Protokollzeilen des Geräts. Erst nach der Antwort löscht die App sie bei sich."""
    try:
        await android.identify(db, request.headers.get("authorization") or "")
        if diskguard.ingest_blocked():
            raise android.Refused(503, "Der Speicher des Servers ist fast voll")
        data = await _json(request, 4 * 1024 * 1024)
        device, org = await android.identify(db, request.headers.get("authorization") or "")
        return {"stored": await devicelogs.store(db, device, org, data.get("lines"))}
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)


@router.post("/android/family/ask", include_in_schema=False)
@limiter.limit("20/minute")
async def android_family_ask(request: Request, db: AsyncSession = Depends(get_db)):
    """Kindersicherung: „Mehr Zeit?“ aus der Verwaltungs-App (der Browser ist dann ja gesperrt)."""
    try:
        device, _ = await android.identify(db, request.headers.get("authorization") or "")
        minutes = (await _json(request, SCEP_LIMIT)).get("minutes")
        link = await family.link_of(db, device.id)
        child = await family.lock(db, link.child_id) if link else None
        if child is None or not isinstance(minutes, int) or not 1 <= minutes <= 240:
            raise android.Refused(400, "Das geht hier nicht.")
        event = await family.ask_time(db, child, minutes)
        await db.commit()
        return {"status": event.status}
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)


@router.post("/android/wait", include_in_schema=False)
async def android_wait(request: Request):
    """Offene Verbindung: antwortet, sobald es für das Gerät etwas zu tun gibt - sonst nach 50 Sekunden."""
    header = request.headers.get("authorization") or ""

    async def look():
        async with async_session() as db:
            device, _ = await android.identify(db, header)
            return device.id, await android.has_work(db, device)

    try:
        device_id, work = await look()
        key = android.wait_id(device_id)
        number, event, end = agentwake.begin_wait(key), agentwake.event(key), time.monotonic() + WAIT_SECONDS
        while not work and time.monotonic() < end and agentwake.is_current(key, number):
            agentwake.mark_waiting(key)
            try:
                await asyncio.wait_for(event.wait(), min(20.0, max(0.1, end - time.monotonic())))
                event.clear()
            except asyncio.TimeoutError:
                pass
            if await request.is_disconnected():
                break
            _, work = await look()
        agentwake.mark_waiting(key)
        return {"work": work}
    except android.Refused as exc:
        return _refused(exc)


@router.post("/android/move", include_in_schema=False)
@limiter.limit("10/minute")
async def android_move(request: Request, db: AsyncSession = Depends(get_db)):
    """Family: Ein Handy will aus dem alten Arbeitsprofil in den privaten Bereich umziehen."""
    try:
        device, org = await android.identify(db, request.headers.get("authorization") or "", lock=True)
        return await android.move(db, device, org)
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)


@router.post("/android/gone", include_in_schema=False)
@limiter.limit("20/minute")
async def android_gone(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await android.identify(db, request.headers.get("authorization") or "", lock=True)
        await android.gone(db, device, org, "Auf dem Gerät entfernt.")
        return {"ok": True}
    except android.Refused as exc:
        return _refused(exc)


@router.get("/android/apps/{app_id}/apk", include_in_schema=False)
@limiter.limit("600/minute")
async def android_app(request: Request, app_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await android.identify(db, request.headers.get("authorization") or "")
        path = await android.app_file(db, device, app_id)
    except android.Refused as exc:
        return _refused(exc)
    if path is None:
        raise HTTPException(status_code=404, detail="Unbekannt")
    return FileResponse(path, media_type="application/vnd.android.package-archive")


@router.get("/android/shop", include_in_schema=False)
async def android_shop(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, _ = await android.identify(db, request.headers.get("authorization") or "")
        return await android.shop(db, device)
    except android.Refused as exc:
        return _refused(exc)


@router.post("/android/shop/{app_id}", include_in_schema=False)
async def android_shop_request(request: Request, app_id: int, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await android.identify(db, request.headers.get("authorization") or "", lock=True)
        if not await android.request_app(db, device, org, app_id):
            raise HTTPException(status_code=404, detail="Unbekannt")
        return {"ok": True}
    except android.Refused as exc:
        return _refused(exc)


@router.post("/android/certificate", include_in_schema=False)
@limiter.limit("60/minute")
async def android_certificate(request: Request, db: AsyncSession = Depends(get_db)):
    try:
        device, org = await android.identify(db, request.headers.get("authorization") or "", lock=True)
        data = await _json(request, SCEP_LIMIT)
        return {"chain": await android.certificate(db, device, org, str(data.get("section") or ""), str(data.get("csr") or ""))}
    except android.Refused as exc:
        await db.rollback()
        return _refused(exc)
