# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Gastkonten: Einladung per Mail, Rechte je Mandant
# ==============================================================================
"""Gäste: Leute von außen, per Mail eingeladen, mit Rechten je Mandant.

**Ein Gast ist nie Betreiber.** In der Datenbank steht er ohne Mandant und mit
der Rolle ``user``; was er darf, steht nur in ``guest_access``: eine Zeile je
Mandant mit der Rolle dort, oder eine Zeile ohne Mandant für alle Mandanten
(auch künftige). Eine Zeile für einen bestimmten Mandanten geht vor.

Je Anfrage gilt genau EIN Mandant (Kopf ``X-Rimperio-Tenant``, sonst der
erste). ``auth.apply_tenant_scope`` trägt Mandant und Rolle für die Dauer der
Anfrage am Benutzer ein. Ab da ist ein Gast für den Rest des Servers ein
gewöhnliches Mandanten-Konto, mit denselben Grenzen (``tenancy.TENANT_PATHS``).

**Anmeldung:** nur mit eigenem RIMPERIO-Passwort und Zweitfaktor, nie über
Single Sign-on. Kunden haben ihr eigenes Microsoft 365; RIMPERIO müsste sonst
jedes einzelne ansprechen. ``sso.upsert_user`` weist Gäste darum ab.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import Iterable, List, NamedTuple, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm.attributes import set_committed_value

from . import tenancy
from .models import GuestAccess, GuestInvite, Tenant, User

INVITE_DAYS = 7
MIN_PASSWORD = 10
# Benutzername = E-Mail-Adresse; users.username fasst 50 Zeichen.
MAX_EMAIL = 50
_EMAIL = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)+")

# Was ein Gast ohne Zweitfaktor aufrufen darf: nur, was er zum Einrichten braucht.
MFA_SETUP_ALLOWED = re.compile(r"/api/auth/(me|logout|change-password|mfa/(status|setup|verify))")


class Choice(NamedTuple):
    """Ein Mandant, in dem der Gast arbeiten darf (0 = ohne Mandantenfähigkeit)."""
    tenant_id: int
    name: str
    slug: str
    role: str


def clean_email(value: str) -> str:
    """Adresse in Kleinschreibung - oder ValueError mit Klartext."""
    email = (value or "").strip().lower()
    if not _EMAIL.fullmatch(email):
        raise ValueError("Das ist keine gültige E-Mail-Adresse.")
    if len(email) > MAX_EMAIL:
        raise ValueError(f"Die E-Mail-Adresse darf höchstens {MAX_EMAIL} Zeichen haben.")
    return email


def check_new_password(password: str, email: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Das Passwort braucht mindestens {MIN_PASSWORD} Zeichen.")
    # bcrypt nimmt nur 72 Bytes an.
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Das Passwort ist zu lang (höchstens 72 Bytes).")
    if not re.search(r"[A-ZÄÖÜ]", password) or not re.search(r"[0-9]", password):
        raise ValueError("Das Passwort braucht mindestens einen Großbuchstaben und eine Ziffer.")
    if email and email.split("@")[0] in password.lower():
        raise ValueError("Das Passwort darf den eigenen Namen nicht enthalten.")


def token_hash(token: str) -> str:
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------
# Rechte
# ------------------------------------------------------------------------------
def pick(grants: Iterable, tenants: Iterable, multi: bool) -> List[Choice]:
    """Rechte -> Mandanten, in denen der Gast arbeiten darf (ohne gesperrte)."""
    by_tenant = {g.tenant_id: g.role for g in grants}
    out = []
    everywhere = by_tenant.get(None)
    if everywhere and not multi:
        # Mandantenfähigkeit aus: es gibt nur den einen Bestand.
        out.append(Choice(tenancy.UNASSIGNED, "", "", everywhere))
    for t in sorted(tenants, key=lambda t: (t.name or "").lower()):
        role = by_tenant.get(t.id) or (everywhere if multi else None)
        if role and t.is_active:
            out.append(Choice(t.id, t.name, t.slug, role))
    return out


async def choices(db, user) -> List[Choice]:
    grants = (await db.execute(select(GuestAccess).where(GuestAccess.user_id == user.id))).scalars().all()
    if not grants:
        return []
    tenants = (await db.execute(select(Tenant))).scalars().all()
    return pick(grants, tenants, tenancy.enabled())


def choose(options: List[Choice], header: Optional[str], *, strict: bool) -> Optional[Choice]:
    """Der gewünschte Mandant, sonst der erste.

    ``strict`` (schreibende Anfragen): Wer einen Mandanten nennt, auf den er
    keinen Zugriff (mehr) hat, bekommt nichts - sonst träfe die Änderung
    stillschweigend einen anderen Kunden.
    """
    wanted = (header or "").strip()
    if wanted:
        for option in options:
            if str(option.tenant_id) == wanted:
                return option
        if strict:
            return None
    return options[0] if options else None


def apply(user: User, choice: Choice) -> None:
    """Mandant und Rolle für diese Anfrage - wird nie gespeichert."""
    set_committed_value(user, "tenant_id", choice.tenant_id)
    set_committed_value(user, "role", choice.role)


async def set_access(db, user_id: int, access: Iterable[tuple]) -> None:
    """Ersetzt alle Rechte: [(tenant_id | None, role)]. Der Aufrufer committet."""
    await db.execute(delete(GuestAccess).where(GuestAccess.user_id == user_id))
    for tenant_id, role in access:
        db.add(GuestAccess(user_id=user_id, tenant_id=tenant_id, role=role))


# ------------------------------------------------------------------------------
# Einladung
# ------------------------------------------------------------------------------
async def new_invite(db, user_id: int, created_by: str) -> str:
    """Neue Einladung; eine frühere gilt damit nicht mehr. Der Aufrufer committet.

    Gespeichert wird nur der Abdruck - der Link steht allein in der Mail.
    """
    token = secrets.token_urlsafe(32)
    await db.execute(delete(GuestInvite).where(GuestInvite.user_id == user_id))
    db.add(GuestInvite(user_id=user_id, token_hash=token_hash(token), created_by=created_by[:50],
                       expires_at=datetime.utcnow() + timedelta(days=INVITE_DAYS)))
    return token


async def find_invite(db, token: str) -> Optional[User]:
    """Der Gast zu einer offenen Einladung - sonst None."""
    return (await db.execute(
        select(User).join(GuestInvite, GuestInvite.user_id == User.id)
        .where(GuestInvite.token_hash == token_hash(token), GuestInvite.accepted_at.is_(None),
               GuestInvite.expires_at > datetime.utcnow(),
               User.is_guest.is_(True), User.is_active.is_(True)))).scalar_one_or_none()


async def consume_invite(db, token: str) -> bool:
    """Verbraucht die Einladung in EINEM Schritt: zwei gleichzeitige Aufrufe
    mit demselben Link dürfen nicht beide ein Passwort setzen."""
    now = datetime.utcnow()
    return (await db.execute(
        update(GuestInvite)
        .where(GuestInvite.token_hash == token_hash(token), GuestInvite.accepted_at.is_(None),
               GuestInvite.expires_at > now)
        .values(accepted_at=now).returning(GuestInvite.id)
        .execution_options(synchronize_session=False))).first() is not None


def invite_link(base: str, token: str) -> str:
    # Hinter "#": dieser Teil verlässt den Browser nicht und steht damit in
    # keinem Proxy-Protokoll.
    return f"{(base or '').rstrip('/')}/invite#{token}"


def mail_text(company: str, inviter: str, link: str, areas: List[str], renewed: bool) -> tuple:
    """(Betreff, Text) der Einladung."""
    one_line = lambda s: " ".join(str(s or "").split())             # noqa: E731
    company = one_line(company) or "RIMPERIO"
    if renewed:
        subject = f"{company}: neuer Zugangslink"
        intro = f"für deinen Gastzugang bei {company} gibt es einen neuen Link."
    else:
        subject = f"Einladung zu {company}"
        intro = f"{one_line(inviter)} hat dich als Gast zu {company} eingeladen."
    lines = ["Hallo,", "", intro, ""]
    if areas:
        lines += ["Zugriff auf: " + ", ".join(one_line(a) for a in areas), ""]
    lines += ["Hier legst du dein Passwort fest:", link, "",
              f"Der Link gilt {INVITE_DAYS} Tage und nur einmal. Danach richtest du einen Zweitfaktor ein "
              "(Authenticator-App).",
              "Du meldest dich mit deiner E-Mail-Adresse und diesem Passwort an, nicht über Microsoft 365.", "",
              "Kommt diese Mail unerwartet, kannst du sie einfach löschen."]
    return subject, "\n".join(lines)
