# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.27.14.30.00
# Beschreibung: RIMPERIO - Auth Hilfsfunktionen (JWT, MFA-Pending-Token, Lockout)
# ==============================================================================

import asyncio
import hashlib
import hmac
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Optional
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import PyJWTError
import bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from .config import settings
from .database import get_db
from . import guests, tenancy
from .models import Tenant, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")

# Scope-Konstanten für JWTs
SCOPE_ACCESS = "access"
SCOPE_MFA_PENDING = "mfa_pending"
# Kurzlebiger Einmal-Zugang fuer Wege, die keinen Authorization-Kopf schicken
# koennen (EventSource, WebSocket, Download-Link). Siehe create_ticket().
SCOPE_TICKET = "ticket"
TICKET_SECONDS = 60
TICKET_PURPOSES = ("shell", "journal", "updates", "update-log", "backup-download", "api-docs", "console", "license-export")

# MFA-Pending-Token: 5 Minuten, reicht für Code-Eingabe
MFA_PENDING_TOKEN_MINUTES = 5

# Lockout-Politik: 10 Falschversuche → 15min Sperre, danach Reset
MFA_FAIL_THRESHOLD = 10
MFA_LOCKOUT_MINUTES = 15


# Vergleichs-Hash fuer unbekannte Benutzernamen: so dauert "gibt es nicht"
# genauso lange wie "Passwort falsch" - der Login verraet ueber die Antwortzeit
# nicht mehr, welche Konten es gibt.
_DUMMY_HASH = bcrypt.hashpw(b"rimperio-timing-guard", bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode('utf-8'), hashed.encode('utf-8'))
    except (ValueError, TypeError):
        # Kaputter oder leerer Hash in der Datenbank: kein Zugang, kein 500.
        return False


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


# bcrypt rechnet je Pruefung rund eine Viertelsekunde - mit Absicht. In der
# Ereignisschleife steht so lange alles: jede Anfrage, jeder Agent, der Log-
# Eingang. Darum in eigenen Threads. Es sind wenige: eine Flut von Anmelde-
# versuchen soll weder alle Kerne belegen noch die Threads, die der Rest des
# Servers braucht.
_HASH_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="bcrypt")


async def in_hash_pool(func, *args):
    """Fuehrt eine bcrypt-Rechnung ausserhalb der Ereignisschleife aus."""
    return await asyncio.get_running_loop().run_in_executor(_HASH_POOL, func, *args)


async def check_password(plain: str, hashed: str) -> bool:
    """verify_password, ohne den Server anzuhalten."""
    return await in_hash_pool(verify_password, plain, hashed)


async def hash_password(password: str) -> str:
    """get_password_hash, ohne den Server anzuhalten."""
    return await in_hash_pool(get_password_hash, password)


async def burn_password_check(plain: str) -> None:
    """Rechnet eine Passwortpruefung ins Leere (gleiche Laufzeit wie echt)."""
    await check_password(plain or "", _DUMMY_HASH)


def password_fingerprint(user: User) -> str:
    """Kurzer Abdruck des Passwort-Hashes - wandert als `pv` in jeden Token.

    Aendert sich das Passwort, passt der Abdruck nicht mehr, und alle vorher
    ausgestellten Sitzungen sind sofort ungueltig - statt bis zu 24 Stunden
    weiterzulaufen. Aus dem Abdruck laesst sich nichts zurueckrechnen: er ist
    ein HMAC mit dem JWT-Secret ueber den (ohnehin gesalzenen) bcrypt-Hash.
    """
    raw = (user.password_hash or "").encode("utf-8")
    return hmac.new(settings.jwt_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()[:16]


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    # Default-Scope auf "access" setzen, falls nicht überschrieben
    to_encode.setdefault("scope", SCOPE_ACCESS)
    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=settings.jwt_expire_minutes))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def issue_access_token(user: User) -> str:
    """Vollwertiger Sitzungs-Token fuer diesen Benutzer (mit Passwort-Abdruck)."""
    return create_access_token({"sub": user.username, "pv": password_fingerprint(user)})


def create_ticket(user: User, purpose: str) -> str:
    """Einmal-Zugang fuer genau einen Zweck, 60 Sekunden gueltig.

    Wozu: EventSource, WebSocket und Download-Links koennen keinen
    Authorization-Kopf mitschicken. Frueher stand deshalb der volle 24-Stunden-
    Token in der Adresse - und damit in Proxy-Protokollen und im
    Browserverlauf. Ein Ticket dort ist wertlos, sobald es verbraucht oder
    abgelaufen ist, und es oeffnet nur den einen Weg, fuer den es ausgestellt
    wurde.
    """
    if purpose not in TICKET_PURPOSES:
        raise ValueError(f"Unbekannter Zweck '{purpose}'.")
    return create_access_token(
        {"sub": user.username, "scope": SCOPE_TICKET, "purpose": purpose,
         "pv": password_fingerprint(user), "jti": secrets.token_urlsafe(16),
         # Gast: das Ticket gilt fuer den Mandanten, in dem er gerade arbeitet.
         **({"tid": user.tenant_id} if getattr(user, "is_guest", False) else {})},
        expires_delta=timedelta(seconds=TICKET_SECONDS),
    )


# Verbrauchte Tickets (jti -> Ablauf als Unix-Zeit). Ein Ticket gilt genau
# einmal: wer es aus einem Proxy-Protokoll oder dem Browserverlauf fischt,
# kommt damit nicht mehr hinein, auch nicht innerhalb der 60 Sekunden. Der
# Speicher reicht, weil das Backend als ein Prozess laeuft und Tickets nach
# spaetestens 60 s ohnehin verfallen.
_USED_TICKETS: dict = {}


def _consume_ticket(payload: dict) -> bool:
    """True beim ersten Einloesen, False bei jeder Wiederholung."""
    jti = payload.get("jti")
    if not jti:
        # Ticket ohne Kennung (aelter als diese Fassung): hoechstens 60 s alt,
        # wird nach dem Update nicht mehr ausgestellt.
        return True
    now = time.time()
    if len(_USED_TICKETS) > 5000:
        for key, exp in list(_USED_TICKETS.items()):
            if exp < now:
                _USED_TICKETS.pop(key, None)
    if jti in _USED_TICKETS:
        return False
    try:
        exp = float(payload.get("exp") or 0)
    except (TypeError, ValueError):
        exp = 0.0
    _USED_TICKETS[jti] = max(exp, now + TICKET_SECONDS)
    return True


# Sitzung fuer die API-Dokumentation (/api/docs): ein Ticket wird beim Oeffnen
# gegen dieses Cookie getauscht, damit Swagger danach /api/openapi.json laden
# kann. Nur fuer die Doku, nur unter /api, eine Stunde gueltig.
DOCS_COOKIE = "rimperio_docs"
DOCS_SESSION_PURPOSE = "api-docs-session"
DOCS_SESSION_SECONDS = 3600


def create_docs_session(user: User) -> str:
    return create_access_token(
        {"sub": user.username, "scope": SCOPE_TICKET, "purpose": DOCS_SESSION_PURPOSE,
         "pv": password_fingerprint(user)},
        expires_delta=timedelta(seconds=DOCS_SESSION_SECONDS),
    )


def _fingerprint_ok(payload: dict, user: User) -> bool:
    presented = payload.get("pv")
    return bool(presented) and hmac.compare_digest(str(presented), password_fingerprint(user))


def create_mfa_pending_token(username: str) -> str:
    """Kurzlebiger JWT, der nur am /login/mfa-Endpoint akzeptiert wird."""
    return create_access_token(
        {"sub": username, "scope": SCOPE_MFA_PENDING},
        expires_delta=timedelta(minutes=MFA_PENDING_TOKEN_MINUTES),
    )


def decode_mfa_pending_token(token: str) -> str:
    """Validiert den Pending-Token und gibt den Username zurück."""
    exc = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="MFA-Token ungültig oder abgelaufen")
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except PyJWTError:
        raise exc
    if payload.get("scope") != SCOPE_MFA_PENDING:
        raise exc
    username = payload.get("sub")
    if not username:
        raise exc
    return username


def is_user_mfa_locked(user: User) -> bool:
    """True wenn der User aktuell wegen zu vieler Falschversuche gesperrt ist."""
    return bool(user.mfa_locked_until and user.mfa_locked_until > datetime.utcnow())


def register_mfa_failure(user: User) -> None:
    """Zählt einen MFA-Fehlversuch und sperrt ggf. den User. Caller committet."""
    user.mfa_failed_count = (user.mfa_failed_count or 0) + 1
    if user.mfa_failed_count >= MFA_FAIL_THRESHOLD:
        user.mfa_locked_until = datetime.utcnow() + timedelta(minutes=MFA_LOCKOUT_MINUTES)
        user.mfa_failed_count = 0


def clear_mfa_failures(user: User) -> None:
    """Reset nach erfolgreichem MFA-Login. Caller committet."""
    user.mfa_failed_count = 0
    user.mfa_locked_until = None


# Was ein Konto mit Startpasswort darf, bevor es ein eigenes gesetzt hat.
PASSWORD_CHANGE_ALLOWED = ("/api/auth/me", "/api/auth/change-password", "/api/auth/logout")


async def get_current_user(request: Request, token: str = Depends(oauth2_scheme),
                           db: AsyncSession = Depends(get_db)) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Ungültige Anmeldedaten",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        # Nur vollwertige Access-Tokens akzeptieren – kein MFA-Pending durchschleichen
        if payload.get("scope", SCOPE_ACCESS) != SCOPE_ACCESS:
            raise credentials_exception
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
    except PyJWTError:
        raise credentials_exception

    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise credentials_exception
    # Passwort seit Ausstellung geaendert (oder Token aus einer Fassung ohne
    # Abdruck)? Dann gilt die Sitzung nicht mehr.
    if not _fingerprint_ok(payload, user):
        raise credentials_exception
    if getattr(user, "must_change_password", False) and request.url.path not in PASSWORD_CHANGE_ALLOWED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Bitte zuerst das Startpasswort ändern.",
                            headers={"X-Password-Change-Required": "1"})
    if getattr(user, "is_guest", False) and not user.mfa_enabled and not guests.MFA_SETUP_ALLOWED.fullmatch(request.url.path):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Bitte zuerst den Zweitfaktor einrichten.",
                            headers={"X-MFA-Setup-Required": "1"})
    await apply_tenant_scope(db, user, request.url.path, request.method,
                             request.headers.get(tenancy.HEADER))
    return user


async def apply_tenant_scope(db: AsyncSession, user: User, path: str, method: str = "GET",
                             header_value: Optional[str] = None) -> None:
    """Setzt den Mandanten fuer den Rest der Anfrage (siehe app/tenancy.py).

    Mandanten-Benutzer: immer ihr Mandant, und nur die freigegebenen Wege.
    Betreiber: auf Wunsch ein Mandant (Kopf X-Rimperio-Tenant), sonst alles.
    """
    guest = bool(getattr(user, "is_guest", False))
    if guest:
        # Gast: Mandant und Rolle kommen aus seinen Rechten, nie aus dem Konto.
        choice = guests.choose(await guests.choices(db, user), header_value,
                               strict=method.upper() not in ("GET", "HEAD"))
        if choice is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="Dieser Gastzugang hat darauf keinen Zugriff.")
        guests.apply(user, choice)
    tid = getattr(user, "tenant_id", None)
    if tid is None:
        tenancy.set_scope(tenancy.scope_for_user(user, header_value))
        return
    if not guest:                        # beim Gast fehlen gesperrte Mandanten schon in der Auswahl
        tenant = (await db.execute(select(Tenant).where(Tenant.id == tid))).scalar_one_or_none()
        if tenant is None or not tenant.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                                detail="Der Mandant dieses Kontos ist gesperrt.")
    if not tenancy.tenant_path_allowed(path, method):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Diese Funktion steht nur dem Betreiber zur Verfügung.")
    tenancy.set_scope(int(tid), force=True, guest_id=user.id if guest else None)


async def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin erforderlich")
    return current_user


async def get_operator_admin(current_user: User = Depends(get_current_admin)) -> User:
    """Admin des Betreibers (ohne Mandant).

    Fuer Einstellungen, die fuer die ganze Instanz gelten (z. B. das Branding,
    das jeder Besucher samt Betreiber ausgeliefert bekommt). Ein Admin eines
    Mandanten darf sie lesen, aber nicht aendern.
    """
    if getattr(current_user, "tenant_id", None) is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Diese Funktion steht nur dem Betreiber zur Verfügung.")
    return current_user


async def admin_from_token(token: str, purpose: Optional[str] = None) -> Optional[User]:
    """Prueft einen Token von Hand und gibt den Admin zurueck - sonst None.

    Wofuer: Wege, die keinen `Authorization`-Kopf mitschicken koennen - der
    Ereignisstrom (`EventSource`), das Terminal (`WebSocket`) und der
    Download-Link. Mit `purpose` wird hier **nur** ein passendes Ticket
    angenommen (siehe create_ticket), kein voller Sitzungs-Token: der wuerde
    sonst in der Adresszeile und in Proxy-Protokollen landen.

    Ohne `purpose` (Aufruf mit Token aus dem Kopf) gilt der normale
    Sitzungs-Token.

    Kein HTTPException: die Aufrufer muessen den Fehler selbst in ihrem
    Protokoll melden (SSE-Ereignis bzw. WebSocket-Schliessgrund).
    """
    from .database import async_session

    if not token:
        return None
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except PyJWTError:
        return None
    scope = payload.get("scope", SCOPE_ACCESS)
    if purpose is None:
        if scope != SCOPE_ACCESS:
            return None
    elif scope != SCOPE_TICKET or payload.get("purpose") != purpose:
        return None
    username = payload.get("sub")
    if not username:
        return None

    async with async_session() as session:
        user = (await session.execute(
            select(User).where(User.username == username)
        )).scalar_one_or_none()
        if user is not None and user.is_guest:
            tid = payload.get("tid")
            choice = (guests.choose(await guests.choices(session, user), str(tid), strict=True)
                      if tid is not None and user.mfa_enabled else None)
            if choice is None:
                return None
            guests.apply(user, choice)

    if not user or not user.is_active or user.role != "admin":
        return None
    if not _fingerprint_ok(payload, user):
        return None
    if user.tenant_id is not None:
        if purpose not in tenancy.TENANT_TICKETS:
            return None
    # Erst ganz zum Schluss verbrauchen: ein abgelehntes Ticket (falscher
    # Zweck, falscher Benutzer) soll ein gueltiges nicht entwerten. Die
    # Doku-Sitzung ist kein Einmal-Ticket - Swagger laedt mehrfach nach.
    if purpose is not None and purpose != DOCS_SESSION_PURPOSE and not _consume_ticket(payload):
        return None
    if user.tenant_id is not None:
        # Mandanten-Admins: nur die Wege, die ihren Mandanten betreffen (die
        # Proxmox-Konsole ihrer eigenen Hosts) - nie Server-Konsole, Updates,
        # Sicherungen oder das Systemtagebuch.
        if purpose not in tenancy.TENANT_TICKETS:
            return None
        if not user.is_guest:
            async with async_session() as session:
                tenant = await session.get(Tenant, user.tenant_id)
            if tenant is None or not tenant.is_active:
                return None
        tenancy.set_scope(int(user.tenant_id), force=True, guest_id=user.id if user.is_guest else None)
    return user
