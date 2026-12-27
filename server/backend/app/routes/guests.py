# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Gäste einladen und verwalten, Einladung annehmen
# ==============================================================================
"""Gäste (app/guests.py). Verwalten darf nur ein Administrator des Betreibers;
eine Einladung annehmen kann jeder, der den Link aus der Mail hat."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import branding, guests, journal, mail, public_url, tenancy
from ..auth import hash_password
from ..database import get_db
from ..limiter import client_ip as real_client_ip, limiter
from ..models import GuestAccess, GuestInvite, Tenant, User
from .tenants import provider_admin

logger = logging.getLogger("rimperio.guests")

router = APIRouter(prefix="/api/guests", tags=["Gäste"])
invite_router = APIRouter(prefix="/api/auth/invite", tags=["Gäste"])

INVALID = "Dieser Link ist abgelaufen oder wurde schon benutzt. Bitte um eine neue Einladung bitten."


class AccessIn(BaseModel):
    # None = alle Mandanten, auch künftige
    tenant_id: Optional[int] = Field(default=None, ge=1)
    role: Literal["user", "admin"] = "user"


class InviteIn(BaseModel):
    email: str = Field(..., max_length=200)
    access: List[AccessIn] = Field(..., min_length=1, max_length=500)


class GuestUpdate(BaseModel):
    access: Optional[List[AccessIn]] = Field(default=None, min_length=1, max_length=500)
    is_active: Optional[bool] = None


class TokenIn(BaseModel):
    token: str = Field(..., min_length=20, max_length=100)


class AcceptIn(TokenIn):
    password: str = Field(..., max_length=128)


async def _access(db: AsyncSession, wanted: List[AccessIn]) -> tuple:
    """(Rechte zum Speichern, Namen für Mail und Tagebuch)."""
    ids = [a.tenant_id for a in wanted]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="Ein Mandant ist doppelt angegeben.")
    names = {t.id: t.name for t in (await db.execute(select(Tenant))).scalars()}
    specific = [i for i in ids if i is not None]
    if specific and not tenancy.enabled():
        raise HTTPException(status_code=400, detail="Die Mandantenfähigkeit ist ausgeschaltet.")
    if any(i not in names for i in specific):
        raise HTTPException(status_code=400, detail="Unbekannter Mandant.")
    areas = ["alle Mandanten"] if None in ids and tenancy.enabled() else []
    return [(a.tenant_id, a.role) for a in wanted], areas + [names[i] for i in specific]


async def _guest(db: AsyncSession, guest_id: int) -> User:
    user = await db.get(User, guest_id)
    if user is None or not user.is_guest:
        raise HTTPException(status_code=404, detail="Gast nicht gefunden.")
    return user


def _public(user: User, access: list, invite: Optional[GuestInvite]) -> dict:
    waiting = invite is not None and invite.accepted_at is None
    expired = waiting and invite.expires_at <= datetime.utcnow()
    return {
        "id": user.id, "email": user.email, "is_active": bool(user.is_active),
        "mfa_enabled": bool(user.mfa_enabled),
        # Offene Einladung: beim ersten Mal ohne, bei einem neuen Link evtl. mit altem Passwort.
        "invite": "expired" if expired else "open" if waiting else "accepted",
        "invite_expires_at": invite.expires_at.isoformat() + "Z" if waiting else None,
        "invited_by": invite.created_by if invite else "",
        "created_at": user.created_at.isoformat() + "Z" if user.created_at else None,
        "access": [{"tenant_id": a.tenant_id, "role": a.role} for a in access],
    }


async def _one(db: AsyncSession, user: User) -> dict:
    access = (await db.execute(select(GuestAccess).where(GuestAccess.user_id == user.id)
                               .order_by(GuestAccess.id))).scalars().all()
    invite = (await db.execute(select(GuestInvite).where(GuestInvite.user_id == user.id))).scalar_one_or_none()
    return _public(user, access, invite)


async def _send(db: AsyncSession, request: Request, user: User, token: str, inviter: str,
                areas: List[str], renewed: bool = False) -> dict:
    """Schickt den Link. Geht die Mail nicht raus, bekommt der Admin ihn zum
    Weitergeben - die Einladung selbst steht ja schon."""
    link = guests.invite_link(public_url.base_url(request), token)
    try:
        company = branding.load_config().company_name
        config = await mail.load_config(db)
        subject, text = guests.mail_text(company, inviter, link, areas, renewed)
        result = await mail.send(config, [user.email], subject, text)
        if (result or {}).get("refused"):
            raise RuntimeError("Der Mailserver hat den Empfänger abgelehnt.")
        return {"mail_sent": True}
    except Exception as exc:
        logger.warning("Einladung nicht verschickt: %s", exc)
        return {"mail_sent": False, "mail_error": str(exc)[:300], "link": link}


@router.get("")
async def list_guests(db: AsyncSession = Depends(get_db), _: User = Depends(provider_admin)):
    users = (await db.execute(select(User).where(User.is_guest.is_(True)).order_by(User.username))).scalars().all()
    access: dict = {}
    for a in (await db.execute(select(GuestAccess).order_by(GuestAccess.id))).scalars():
        access.setdefault(a.user_id, []).append(a)
    invites = {i.user_id: i for i in (await db.execute(select(GuestInvite))).scalars()}
    return {"items": [_public(u, access.get(u.id, []), invites.get(u.id)) for u in users],
            "mail_ready": (await mail.load_config(db)).get("mode") != "off"}


@router.post("", status_code=201)
@limiter.limit("30/minute")
async def invite_guest(request: Request, data: InviteIn, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(provider_admin)):
    """Gast anlegen und den Link zum Passwort-Setzen per Mail schicken."""
    try:
        email = guests.clean_email(data.email)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    access, areas = await _access(db, data.access)
    if (await db.execute(select(User.id).where(User.username == email))).first() is not None:
        raise HTTPException(status_code=409, detail=f"Für {email} gibt es schon ein Konto.")
    # Das Konto steht sofort, mit unbrauchbarem Passwort: So kann in der
    # Zwischenzeit kein Single-Sign-on-Konto mit dieser Adresse entstehen.
    user = User(username=email, email=email, password_hash=await hash_password(secrets.token_urlsafe(32)),
                role="user", is_active=True, is_guest=True)
    db.add(user)
    await db.flush()
    await guests.set_access(db, user.id, access)
    token = await guests.new_invite(db, user.id, admin.username)
    await db.commit()
    sent = await _send(db, request, user, token, admin.username, areas)
    await journal.record(
        db, category="auth", event="guest.invited", level="warning",
        message=f"Gast '{email}' eingeladen ({', '.join(areas) or 'ganze Instanz'}).",
        actor=admin.username, source_ip=real_client_ip(request), target=email,
        detail={"access": [a.model_dump() for a in data.access], "mail_sent": sent["mail_sent"]})
    return {"guest": await _one(db, user), **sent}


@router.put("/{guest_id}")
async def update_guest(guest_id: int, data: GuestUpdate, request: Request, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(provider_admin)):
    """Rechte ändern oder sperren - wirkt ab der nächsten Anfrage des Gasts."""
    user = await _guest(db, guest_id)
    changed = []
    if data.access is not None:
        access, areas = await _access(db, data.access)
        await guests.set_access(db, user.id, access)
        changed.append("Rechte: " + (", ".join(areas) or "ganze Instanz"))
    if data.is_active is not None and data.is_active != user.is_active:
        user.is_active = data.is_active
        changed.append("entsperrt" if data.is_active else "gesperrt")
    await db.commit()
    if changed:
        await journal.record(
            db, category="auth", event="guest.updated", level="warning",
            message=f"Gast '{user.username}' geändert: {'; '.join(changed)}.",
            actor=admin.username, source_ip=real_client_ip(request), target=user.username,
            detail=data.model_dump(exclude_none=True))
    return await _one(db, user)


@router.post("/{guest_id}/invite")
@limiter.limit("30/minute")
async def renew_invite(guest_id: int, request: Request, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(provider_admin)):
    """Neuen Link schicken - auch, wenn der Gast sein Passwort vergessen hat."""
    user = await _guest(db, guest_id)
    if not user.is_active:
        raise HTTPException(status_code=400, detail="Der Gast ist gesperrt – bitte zuerst entsperren.")
    token = await guests.new_invite(db, user.id, admin.username)
    await db.commit()
    sent = await _send(db, request, user, token, admin.username, [], renewed=True)
    await journal.record(
        db, category="auth", event="guest.reinvited", level="warning",
        message=f"Neuer Zugangslink für Gast '{user.username}'.", actor=admin.username,
        source_ip=real_client_ip(request), target=user.username, detail={"mail_sent": sent["mail_sent"]})
    return {"guest": await _one(db, user), **sent}


@router.delete("/{guest_id}", status_code=204)
async def delete_guest(guest_id: int, request: Request, db: AsyncSession = Depends(get_db),
                       admin: User = Depends(provider_admin)):
    user = await _guest(db, guest_id)
    name = user.username
    await db.delete(user)
    await db.commit()
    await journal.record(
        db, category="auth", event="guest.deleted", level="warning", message=f"Gast '{name}' gelöscht.",
        actor=admin.username, source_ip=real_client_ip(request), target=name)


# =============================================================================
# Öffentlich: Einladung annehmen
# =============================================================================
@invite_router.post("/check")
@limiter.limit("20/minute")
async def check_invite(request: Request, data: TokenIn, db: AsyncSession = Depends(get_db)):
    """Für die Einladungsseite: gilt der Link noch, und für welche Adresse?"""
    user = await guests.find_invite(db, data.token)
    if user is None:
        raise HTTPException(status_code=410, detail=INVALID)
    return {"email": user.username, "min_length": guests.MIN_PASSWORD}


@invite_router.post("/accept")
@limiter.limit("10/minute")
async def accept_invite(request: Request, data: AcceptIn, db: AsyncSession = Depends(get_db)):
    """Setzt das Passwort. Bewusst ohne Sitzung in der Antwort: Angemeldet wird
    über den normalen Weg, sonst umginge ein neuer Link den Zweitfaktor."""
    user = await guests.find_invite(db, data.token)
    if user is None:
        raise HTTPException(status_code=410, detail=INVALID)
    try:
        guests.check_new_password(data.password, user.username)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    hashed = await hash_password(data.password)
    if not await guests.consume_invite(db, data.token):
        await db.rollback()
        raise HTTPException(status_code=410, detail=INVALID)
    user.password_hash = hashed
    user.must_change_password = False
    await db.commit()
    await journal.record(
        db, category="auth", event="guest.accepted", level="warning",
        message=f"Gast '{user.username}' hat die Einladung angenommen und ein Passwort gesetzt.",
        actor=user.username, source_ip=real_client_ip(request))
    return {"username": user.username}
