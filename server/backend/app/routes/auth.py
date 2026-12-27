# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.27.14.30.00
# Beschreibung: RIMPERIO - Auth API Endpoints + App-Login (QR-Code) + MFA-Login
# ==============================================================================

import io
import json
import base64
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Union
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select, delete, update
from sqlalchemy.ext.asyncio import AsyncSession
import qrcode

from ..database import get_db
from ..limiter import limiter
from ..models import User, AppLoginToken
from ..schemas import (
    Token,
    UserResponse,
    AppTokenResponse,
    AppTokenExchangeRequest,
    AppQRResponse,
    LoginMFARequired,
    MFALoginRequest,
)
from .. import journal, ldap_auth, startpassword, tenancy
from ..limiter import client_ip as real_client_ip
from ..auth import (
    check_password,
    burn_password_check,
    hash_password,
    issue_access_token,
    create_ticket,
    TICKET_PURPOSES,
    TICKET_SECONDS,
    get_current_admin,
    create_mfa_pending_token,
    decode_mfa_pending_token,
    is_user_mfa_locked,
    register_mfa_failure,
    clear_mfa_failures,
    get_current_user,
    MFA_PENDING_TOKEN_MINUTES,
)
from ..config import settings
from .mfa import consume_totp_or_backup

router = APIRouter(prefix="/api/auth", tags=["Auth"])

_APP_TOKEN_TTL_MINUTES = 15


async def _login_via_ldap(db: AsyncSession, username: str, password: str):
    """Anmeldung am Verzeichnis; legt den Benutzer bei Bedarf an. None = kein Zugang.

    Ein bereits vorhandenes **lokales** Konto gleichen Namens wird nicht
    übernommen: sonst könnte ein gleichnamiges Verzeichniskonto das lokale
    Admin-Konto kapern. Solche Fälle müssen die Admins selbst auflösen.
    """
    config = await ldap_auth.load_config(db)
    if not config.get("enabled"):
        return None

    ok, details = await ldap_auth.authenticate(config, username, password)
    if not ok:
        return None

    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()

    if user:
        if (user.auth_source or "local") != "ldap":
            logging.getLogger("rimperio.ldap").warning(
                "LDAP-Anmeldung für '%s' abgelehnt: es gibt bereits ein lokales Konto mit diesem Namen",
                username,
            )
            return None
        # Stammdaten bei jeder Anmeldung nachziehen - Gruppenwechsel wirken sofort.
        user.role = details.get("role", "user")
        if details.get("email"):
            user.email = details["email"]
    else:
        if not config.get("auto_create_users", True):
            return None
        user = User(
            username=username,
            email=details.get("email"),
            # Unbrauchbarer Hash: Anmeldung ist nur über das Verzeichnis möglich.
            password_hash=await hash_password(secrets.token_urlsafe(32)),
            role=details.get("role", "user"),
            is_active=True,
            auth_source="ldap",
        )
        db.add(user)

    await db.commit()
    await db.refresh(user)
    return user


@router.post("/login", response_model=None)
@limiter.limit("10/minute")
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
) -> Union[Token, LoginMFARequired]:
    result = await db.execute(select(User).where(User.username == form_data.username))
    user = result.scalar_one_or_none()
    if user is None and "@" in form_data.username:
        # Gaeste melden sich mit ihrer Adresse an - Gross/klein und Leerzeichen egal.
        user = (await db.execute(select(User).where(User.username == form_data.username.strip().lower(),
                                                    User.is_guest.is_(True)))).scalar_one_or_none()

    if user is None:
        # Gleiche Laufzeit wie bei falschem Passwort - sonst verraet die
        # Antwortzeit, welche Benutzernamen es gibt.
        await burn_password_check(form_data.password)
    if not user or not await check_password(form_data.password, user.password_hash):
        # Zweiter Versuch über das Verzeichnis, falls eingerichtet.
        user = await _login_via_ldap(db, form_data.username, form_data.password)
    elif user.username == startpassword.ACCOUNT and form_data.password == startpassword.DEFAULT_PASSWORD:
        # admin/admin gilt nie - auch dann nicht, wenn der Tausch beim Start
        # ausgefallen ist. Dann hier nachholen und trotzdem abweisen.
        await startpassword.replace_default(db)
        user = None

    source_ip = real_client_ip(request)

    # Gleiche Fehlermeldung für "User existiert nicht" und "Passwort falsch"
    # verhindert User-Enumeration
    if not user:
        # Ins Systemtagebuch gehoert der Fehlversuch trotzdem: dort faellt eine
        # Reihe von Versuchen aus demselben Netz sofort auf.
        await journal.record(
            db, category="auth", event="login.failed", level="warning",
            message=f"Fehlgeschlagene Anmeldung für '{form_data.username}'.",
            actor=form_data.username, source_ip=source_ip, ok=False)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Falsche Anmeldedaten")
    if not user.is_active:
        await journal.record(
            db, category="auth", event="login.disabled", level="warning",
            message=f"Anmeldung abgelehnt: '{user.username}' ist deaktiviert.",
            actor=user.username, source_ip=source_ip, ok=False)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Benutzer deaktiviert")

    # MFA aktiv → kein Vollzugriffs-Token, sondern Pending-Token zurückgeben
    if user.mfa_enabled:
        if is_user_mfa_locked(user):
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"MFA gesperrt bis {user.mfa_locked_until.isoformat()}Z",
            )
        return LoginMFARequired(
            mfa_token=create_mfa_pending_token(user.username),
            expires_in_seconds=MFA_PENDING_TOKEN_MINUTES * 60,
        )

    await journal.record(
        db, category="auth", event="login.ok",
        message=f"'{user.username}' hat sich angemeldet.",
        actor=user.username, source_ip=source_ip,
        detail={"role": user.role, "source": user.auth_source or "local", "mfa": False})
    return Token(access_token=issue_access_token(user))


@router.post("/login/mfa", response_model=Token)
@limiter.limit("10/minute")
async def login_mfa(
    request: Request,
    data: MFALoginRequest,
    db: AsyncSession = Depends(get_db),
):
    """Zweiter Login-Schritt: Pending-Token + TOTP/Backup-Code → Access-Token."""
    username = decode_mfa_pending_token(data.mfa_token)
    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()
    if not user or not user.is_active or not user.mfa_enabled:
        raise HTTPException(status_code=401, detail="MFA-Token ungültig")

    if is_user_mfa_locked(user):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"MFA gesperrt bis {user.mfa_locked_until.isoformat()}Z",
        )

    if not await consume_totp_or_backup(db, user, data.code):
        register_mfa_failure(user)
        await db.commit()
        await journal.record(
            db, category="auth", event="mfa.failed", level="warning",
            message=f"Falscher Zweitfaktor für '{user.username}'.",
            actor=user.username, source_ip=real_client_ip(request), ok=False)
        raise HTTPException(status_code=401, detail="Code ungültig")

    clear_mfa_failures(user)
    await db.commit()
    await journal.record(
        db, category="auth", event="login.ok",
        message=f"'{user.username}' hat sich angemeldet (mit Zweitfaktor).",
        actor=user.username, source_ip=real_client_ip(request),
        detail={"role": user.role, "mfa": True})
    return Token(access_token=issue_access_token(user))


# =============================================================================
# Startpasswort
# =============================================================================
class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


def _hint_text() -> str:
    install_dir = os.getenv("RIMPERIO_INSTALL_DIR", "/opt/rimperio")
    return (f"Das Startpasswort für „admin“ hat der Installer am Ende in der Konsole angezeigt. "
            f"Es steht außerdem in {install_dir}/.env (Zeile RIMPERIO_ADMIN_INITIAL_PASSWORD, "
            f"nur als root lesbar: sudo grep INITIAL {install_dir}/.env) bzw. im Protokoll: "
            f"sudo docker logs {settings.container('app-backend')} 2>&1 | grep Startpasswort")


@router.get("/initial-hint")
async def initial_hint(db: AsyncSession = Depends(get_db)):
    """Oeffentlich: Steht das Startpasswort noch? Dann zeigt die Anmeldeseite,
    WO man es findet - nie das Passwort selbst."""
    pending = (await db.execute(select(User.id).where(User.must_change_password.is_(True)).limit(1))).first()
    return {"pending": bool(pending), "username": "admin" if pending else None,
            "hint": _hint_text() if pending else ""}


@router.post("/change-password", response_model=Token)
@limiter.limit("10/minute")
async def change_password(request: Request, data: ChangePasswordRequest,
                          db: AsyncSession = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    """Eigenes Passwort aendern. Liefert eine neue Sitzung - die alte gilt nach
    der Aenderung nicht mehr (Abdruck im Token)."""
    if (current_user.auth_source or "local") != "local":
        raise HTTPException(status_code=400, detail="Dieses Konto hat hier kein Passwort.")
    if not await check_password(data.current_password, current_user.password_hash):
        await journal.record(
            db, category="auth", event="password.change.failed", level="warning",
            message=f"Passwortänderung für '{current_user.username}' abgelehnt: altes Passwort falsch.",
            actor=current_user.username, source_ip=real_client_ip(request), ok=False)
        raise HTTPException(status_code=403, detail="Das aktuelle Passwort stimmt nicht.")
    new = data.new_password or ""
    if len(new) < 10:
        raise HTTPException(status_code=400, detail="Das neue Passwort braucht mindestens 10 Zeichen.")
    if new == data.current_password or new.lower() in ("admin", "password", "passwort", current_user.username.lower()):
        raise HTTPException(status_code=400, detail="Bitte ein anderes, eigenes Passwort wählen.")
    current_user.password_hash = await hash_password(new)
    was_initial = bool(current_user.must_change_password)
    current_user.must_change_password = False
    await db.commit()
    await db.refresh(current_user)
    await journal.record(
        db, category="auth", event="password.changed", level="warning",
        message=(f"'{current_user.username}' hat das Startpasswort ersetzt." if was_initial
                 else f"'{current_user.username}' hat das eigene Passwort geändert."),
        actor=current_user.username, source_ip=real_client_ip(request))
    return Token(access_token=issue_access_token(current_user))


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)):
    return current_user


class TicketRequest(BaseModel):
    purpose: str


@router.post("/ticket")
@limiter.limit("60/minute")
async def issue_ticket(request: Request, data: TicketRequest,
                       admin: User = Depends(get_current_admin)):
    """Kurzlebiges Ticket fuer Terminal, Ereignisstroeme und Download-Links.

    Diese Wege koennen keinen Authorization-Kopf schicken. Statt des vollen
    Sitzungs-Tokens kommt deshalb ein Ticket in die Adresse: 60 Sekunden
    gueltig und nur fuer den genannten Zweck.
    """
    if data.purpose not in TICKET_PURPOSES:
        raise HTTPException(status_code=400,
                            detail=f"Unbekannter Zweck. Erlaubt: {', '.join(TICKET_PURPOSES)}")
    if admin.tenant_id is not None and data.purpose not in tenancy.TENANT_TICKETS:
        raise HTTPException(status_code=403, detail="Diese Funktion steht nur dem Betreiber zur Verfügung.")
    return {"ticket": create_ticket(admin, data.purpose), "expires_in_seconds": TICKET_SECONDS}


# =============================================================================
# App-Authentifizierung (Android App via URL oder QR-Code)
# =============================================================================

@router.post("/app-token", response_model=AppTokenResponse)
async def create_app_token(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Erstellt einen kurzlebigen Einmal-Token (15 min) für die App-Authentifizierung.
    Alle noch nicht verwendeten alten Tokens des Users werden dabei invalidiert.
    """
    # Alte, ungenutzte Tokens für diesen User löschen
    await db.execute(
        delete(AppLoginToken).where(
            AppLoginToken.user_id == current_user.id,
            AppLoginToken.used_at == None,  # noqa: E711
        )
    )

    token = secrets.token_hex(32)  # 64 Hex-Zeichen = 256 bit Entropie
    expires_at = datetime.utcnow() + timedelta(minutes=_APP_TOKEN_TTL_MINUTES)

    app_token = AppLoginToken(
        user_id=current_user.id,
        token=token,
        expires_at=expires_at,
    )
    db.add(app_token)
    await db.commit()

    return AppTokenResponse(
        token=token,
        expires_at=expires_at.replace(tzinfo=timezone.utc),
        expires_in_seconds=_APP_TOKEN_TTL_MINUTES * 60,
    )


@router.post("/app-token/exchange", response_model=Token)
@limiter.limit("20/minute")
async def exchange_app_token(
    request: Request,
    data: AppTokenExchangeRequest,
    db: AsyncSession = Depends(get_db),
):
    """
    Tauscht einen App-Einmal-Token gegen einen vollwertigen JWT aus.
    Öffentlicher Endpoint – wird von der Android-App nach QR-Code-Scan aufgerufen.
    """
    # In EINEM Schritt pruefen und verbrauchen: vorher lagen Lesen und
    # Markieren auseinander - zwei gleichzeitige Aufrufe mit demselben
    # (z. B. mitfotografierten) Code bekamen beide eine Sitzung.
    now = datetime.utcnow()
    user_id = (await db.execute(
        update(AppLoginToken)
        .where(AppLoginToken.token == data.token,
               AppLoginToken.used_at == None,  # noqa: E711
               AppLoginToken.expires_at > now)
        .values(used_at=now)
        .returning(AppLoginToken.user_id)
        .execution_options(synchronize_session=False)
    )).scalar_one_or_none()
    if user_id is None:
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token ungültig oder abgelaufen")

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        # Verbraucht bleibt er trotzdem - ein Code fuer ein gesperrtes Konto
        # soll nicht spaeter doch noch gelten.
        await db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Benutzer nicht verfügbar")

    await db.commit()

    return Token(access_token=issue_access_token(user))


@router.get("/app-qr", response_model=AppQRResponse)
async def get_app_qr(
    request: Request,
    origin: Optional[str] = Query(None, max_length=300,
                                  description="Adresse, die der Browser gerade benutzt (window.location.origin)"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Generiert einen QR-Code für die App-Authentifizierung.
    Der QR-Code enthält die API-URL und einen kurzlebigen Einmal-Token.
    Die App scannt den Code und ruft /api/auth/app-token/exchange auf.
    """
    # Alte, ungenutzte Tokens invalidieren
    await db.execute(
        delete(AppLoginToken).where(
            AppLoginToken.user_id == current_user.id,
            AppLoginToken.used_at == None,  # noqa: E711
        )
    )

    token = secrets.token_hex(32)
    expires_at = datetime.utcnow() + timedelta(minutes=_APP_TOKEN_TTL_MINUTES)

    app_token = AppLoginToken(
        user_id=current_user.id,
        token=token,
        expires_at=expires_at,
    )
    db.add(app_token)
    await db.commit()

    # API-URL: SITE_URL bzw. gespeicherte Adresse, sonst die Adresse, die der
    # Browser gerade benutzt. Frueher kam sie aus X-Forwarded-Proto - hinter
    # einem externen HTTPS-Proxy (Nginx Proxy Manager) stand dort "http", und
    # die App lehnte den Code ab: sie verbindet nur ueber https.
    from .. import public_url
    chosen = public_url.for_request(request, origin, prefer_https=True)
    api_url = chosen["url"]
    warning = None
    if not api_url.startswith("https://"):
        warning = ("Die App verbindet sich nur über https. Dieser Code nennt "
                   f"{api_url or 'keine Adresse'} - unter Einstellungen → HTTPS & Adresse die "
                   "öffentliche https-Adresse eintragen (oder die Seite über https öffnen) "
                   "und den Code neu erzeugen.")

    # QR-Code-Payload (JSON, damit die App es parsen kann)
    qr_payload = json.dumps({
        "url": api_url,
        "token": token,
        "type": "rimperio_app_auth_v1",
    }, separators=(",", ":"))

    # QR-Code als PNG generieren
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=4,
    )
    qr.add_data(qr_payload)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    qr_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return AppQRResponse(
        qr_image=f"data:image/png;base64,{qr_b64}",
        token=token,
        # Mit Zeitzone: ohne "Z" las der Browser die UTC-Zeit als Ortszeit, und
        # der Code galt in Deutschland schon beim Erscheinen als abgelaufen.
        expires_at=expires_at.replace(tzinfo=timezone.utc),
        expires_in_seconds=_APP_TOKEN_TTL_MINUTES * 60,
        api_url=api_url,
        url_source=chosen["source"],
        warning=warning,
    )
