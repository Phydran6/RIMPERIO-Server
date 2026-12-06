# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Endpunkte fuer Single Sign-on (Microsoft 365 / OIDC)
# ==============================================================================
"""
Die Endpunkte fuer die Anmeldung ueber ein Firmenkonto.

Drei davon sind oeffentlich - sie muessen es sein, denn wer sich gerade erst
anmelden will, ist noch nicht angemeldet:

* ``GET  /api/auth/sso/status``   - gibt es den Knopf, und wie heisst er?
  Antwortet bewusst *nur* mit dem Noetigsten. Weder Mandant noch Anwendungs-ID
  stehen darin: das braucht der Anmeldeschirm nicht.
* ``GET  /api/auth/sso/start``    - beginnt den Vorgang und schickt zum Anbieter.
* ``GET  /api/auth/sso/callback`` - nimmt die Rueckkehr entgegen.

Die Verwaltung (``/api/sso/config``) ist Administratoren vorbehalten.

**Wie der Browser am Ende zu seiner Sitzung kommt.** Der Anbieter schickt den
Browser mit einem Code zurueck - per Umleitung, nicht per Skript. An dieser
Stelle laesst sich kein JSON zurueckgeben, das die Oberflaeche auswerten
koennte. Deshalb legt der Rueckweg einen kurzlebigen Einmal-Schluessel an
(dieselbe Machart wie beim Anmelden der App per QR-Code, ``app_login_tokens``)
und leitet auf ``/login?sso=<Schluessel>`` weiter. Die Oberflaeche tauscht ihn
ueber den bereits vorhandenen, erprobten Endpunkt gegen eine Sitzung. So gibt
es keinen zweiten, halb parallelen Anmeldeweg - und nichts Geheimes steht
jemals dauerhaft in einer Adresszeile.

**Die App.** Sie oeffnet ``/api/auth/sso/start?app_challenge=<...>`` im
System-Browser (Custom Tab bzw. ASWebAuthenticationSession) - dort liegt die
Microsoft-Sitzung, samt deren MFA. Die Rueckadresse bei Microsoft bleibt
dieselbe wie im Web; erst unser Rueckweg schickt den Browser weiter an
``de.phytech.rimperio://sso?code=<Einmal-Schluessel>``. Ein fremdes Programm,
das dasselbe Schema beansprucht, koennte den Schluessel zwar abfangen, aber
nicht einloesen: dafuer braucht es den Pruefwert, dessen Fingerabdruck
(``app_challenge``, SHA-256 wie bei PKCE) die App beim Start mitgegeben hat
und der das Telefon nie verlassen hat. Eingeloest wird ueber
``POST /api/auth/sso/app/exchange``. Ging dem Rueckweg ein Fingertipp voraus
(``Sec-Fetch-User: ?1``), leitet der Server direkt per 302 in die App weiter,
sonst ueber eine kleine Seite mit Knopf (siehe ``_back_to_app``).

**Zweitfaktor.** Wer ueber Single Sign-on kommt, hat den Zweitfaktor bei
Microsoft schon bestanden (Conditional Access / Entra-MFA). Der RIMPERIO-eigene
Zweitfaktor wird deshalb - im Web wie in der App - nicht noch einmal abgefragt.
"""

import base64
import hashlib
import hmac
import html
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, sso, sso_m365
from ..auth import get_current_admin, issue_access_token
from ..config import settings
from ..database import get_db
from ..limiter import limiter, client_ip as real_client_ip
from ..models import AppLoginToken, User

logger = logging.getLogger("rimperio.routes.sso")

router = APIRouter(tags=["Single Sign-on"])

# Wie lange der Einmal-Schluessel gilt, mit dem der Browser seine Sitzung
# abholt. Sehr kurz: er wandert einmal durch die Adresszeile und ist dann weg.
HANDOFF_SECONDS = 120

# Rueckweg in die App (Schema in der App: AndroidManifest bzw. Info.plist,
# eingerichtet von scripts/setup_platforms.sh im App-Repository).
APP_CALLBACK = "de.phytech.rimperio://sso"

# Fingerabdruck des Pruefwerts der App: base64url(SHA-256) ohne "=" - 43 Zeichen.
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")


class _AppHandoffs:
    """Einmal-Schluessel fuer die App - im Arbeitsspeicher, zwei Minuten.

    Getrennt von ``app_login_tokens``: diese Schluessel sind an den Pruefwert
    der App gebunden und duerfen gerade *nicht* ueber den allgemeinen
    QR-Code-Tausch einloesbar sein.
    """

    def __init__(self) -> None:
        self._items: dict = {}

    def put(self, user_id: int, challenge: str) -> str:
        self._expire()
        code = secrets.token_urlsafe(32)
        self._items[code] = {"user_id": user_id, "challenge": challenge, "at": time.time()}
        return code

    def take(self, code: str) -> Optional[dict]:
        self._expire()
        return self._items.pop(code or "", None)

    def _expire(self) -> None:
        deadline = time.time() - HANDOFF_SECONDS
        for key in [k for k, v in self._items.items() if v["at"] < deadline]:
            self._items.pop(key, None)
        if len(self._items) > 500:
            for key in sorted(self._items, key=lambda k: self._items[k]["at"])[:250]:
                self._items.pop(key, None)


app_handoffs = _AppHandoffs()


class AppExchangeRequest(BaseModel):
    code: str = Field(..., min_length=20, max_length=100)
    verifier: str = Field(..., min_length=43, max_length=128)


def _challenge_of(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii", "ignore")).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def _back_to_app(request: Optional[Request] = None, **params: str):
    """Schickt den Browser zurueck in die App.

    Ging der Navigation ein Fingertipp voraus (Browser sendet
    ``Sec-Fetch-User: ?1`` - etwa "Anmelden" oder "Angemeldet bleiben?" bei
    Microsoft, samt der Weiterleitungen danach), leitet der Server direkt per
    302 auf das App-Schema weiter: das lassen die Browser zu, und die App ist
    ohne weiteren Tipp wieder vorne.

    Sonst (z. B. automatische Anmeldung ohne Eingabe) eine kleine Seite:
    manche Browser sperren eine Weiterleitung auf ein fremdes Schema ohne
    Fingertipp. Die Seite versucht es selbst (meta refresh) und zeigt sonst
    einen Knopf - ein Tipp genuegt dann.
    """
    from urllib.parse import urlencode
    target = f"{APP_CALLBACK}?{urlencode(params)}"
    if request is not None and request.headers.get("sec-fetch-user") == "?1":
        return RedirectResponse(url=target, status_code=302, headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        })
    t = html.escape(target, quote=True)
    ok = "code" in params
    title = "Angemeldet" if ok else "Anmeldung fehlgeschlagen"
    text = ("Zurück zur RIMPERIO-App …" if ok
            else html.escape(params.get("error") or "Unbekannter Fehler"))
    body = f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="0;url={t}">
<title>RIMPERIO – {title}</title>
<style>body{{font-family:system-ui,sans-serif;background:#030B1A;color:#e6edf7;
display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0;padding:16px}}
main{{max-width:360px;text-align:center}}a{{display:inline-block;margin-top:20px;padding:12px 22px;
border-radius:10px;background:#2f6fed;color:#fff;text-decoration:none;font-weight:600}}</style>
</head><body><main><h1>{title}</h1><p>{text}</p>
<a href="{t}">Zur App</a></main></body></html>"""
    return HTMLResponse(body, headers={
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    })


class SSOConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    provider: Optional[str] = Field(default=None, pattern="^(entra|generic)$")
    label: Optional[str] = Field(default=None, max_length=100)
    tenant_id: Optional[str] = Field(default=None, max_length=100)
    client_id: Optional[str] = Field(default=None, max_length=200)
    client_secret: Optional[str] = Field(default=None, max_length=500)
    clear_client_secret: bool = False
    discovery_url: Optional[str] = Field(default=None, max_length=500)
    scopes: Optional[str] = Field(default=None, max_length=300)
    redirect_uri: Optional[str] = Field(default=None, max_length=500)
    auto_create_users: Optional[bool] = None
    default_role: Optional[str] = Field(default=None, pattern="^(user|admin)$")
    admin_groups: Optional[str] = Field(default=None, max_length=1000)
    admin_role_claim: Optional[str] = Field(default=None, max_length=100)
    allowed_domains: Optional[str] = Field(default=None, max_length=500)
    username_claim: Optional[str] = Field(default=None, max_length=60)


def _base_url(request: Request) -> str:
    """Unter welcher Adresse ist dieser Server von aussen zu erreichen?"""
    # Zentrale Regel (SITE_URL, gespeicherte Adresse, Browser, Proxy-Erkennung):
    # hinter einem externen HTTPS-Proxy stand hier sonst http:// - Entra lehnt
    # eine solche Rueckadresse ab.
    from .. import public_url
    return public_url.base_url(request)


# =============================================================================
# Oeffentlich: gibt es den Knopf?
# =============================================================================
@router.get("/api/auth/sso/status")
async def sso_status(db: AsyncSession = Depends(get_db)):
    """Für den Anmeldeschirm: Knopf anzeigen — ja oder nein?

    Antwortet absichtlich knapp. Mandant, Anwendungs-ID und alles Weitere
    gehen niemanden etwas an, der noch nicht angemeldet ist.
    """
    try:
        config = await sso.load_config(db)
    except Exception as exc:                                        # DB noch nicht da
        logger.debug("SSO-Status nicht lesbar: %s", exc)
        return {"enabled": False, "label": ""}
    return {
        "enabled": bool(config.get("enabled")),
        "label": config.get("label") or "Mit Microsoft 365 anmelden",
        # Die App zeigt den Knopf nur, wenn der Server ihren Rueckweg kennt.
        "app": True,
    }


@router.get("/api/auth/sso/start")
@limiter.limit("20/minute")
async def sso_start(request: Request, next: str = Query("", max_length=200),
                    app_challenge: str = Query("", max_length=64),
                    db: AsyncSession = Depends(get_db)):
    """Beginnt den Anmeldevorgang und schickt den Browser zum Anbieter.

    ``app_challenge`` (nur die App): SHA-256 ihres geheimen Pruefwerts. Dann
    fuehrt der Rueckweg in die App statt auf die Anmeldeseite.
    """
    if app_challenge and not _CHALLENGE.match(app_challenge):
        raise HTTPException(status_code=400, detail="app_challenge hat nicht das erwartete Format.")

    config = await sso.load_config(db)
    if not config.get("enabled"):
        if app_challenge:
            return _back_to_app(request, error="Single Sign-on ist auf diesem Server nicht eingeschaltet.")
        raise HTTPException(status_code=404, detail="Single Sign-on ist nicht eingeschaltet.")

    try:
        flow = await sso.begin(config, _base_url(request), next_url=next,
                               app_challenge=app_challenge)
    except (ValueError, RuntimeError) as exc:
        await journal.record(db, category="auth", event="sso.start.failed", level="error",
                             message=f"Anmeldung über Single Sign-on nicht möglich: {exc}",
                             actor="anonymous", source_ip=real_client_ip(request), ok=False)
        if app_challenge:
            return _back_to_app(request, error=str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return RedirectResponse(url=flow["url"], status_code=302)


@router.get("/api/auth/sso/callback")
@limiter.limit("30/minute")
async def sso_callback(request: Request, code: str = Query(default=""),
                       state: str = Query(default=""),
                       error: str = Query(default=""),
                       error_description: str = Query(default=""),
                       db: AsyncSession = Depends(get_db)):
    """Nimmt die Rückkehr vom Anbieter entgegen und macht daraus eine Sitzung."""
    source_ip = real_client_ip(request)

    # Kam die Anmeldung aus der App? Dann gehen auch Fehler dorthin zurueck -
    # sonst stuende der Nutzer im Browser auf der Web-Anmeldeseite.
    pending = sso.flows.peek(state)
    from_app = bool(pending and pending.get("app_challenge"))

    def fail(message: str):
        if from_app:
            return _back_to_app(request, error=(message or "Unbekannter Fehler")[:300])
        return RedirectResponse(url=f"/login?sso_error={_short(message)}", status_code=302)

    if error:
        if from_app:
            sso.flows.take(state)                  # Vorgang ist ohnehin beendet
        await journal.record(
            db, category="auth", event="sso.denied", level="warning",
            message=f"Der Anbieter hat die Anmeldung abgelehnt: {error_description or error}",
            actor="anonymous", source_ip=source_ip, ok=False)
        return fail(error_description or error)

    if not code or not state:
        return fail("Unvollständige Antwort")

    config = await sso.load_config(db)
    if not config.get("enabled"):
        return fail("Nicht eingeschaltet")

    try:
        claims = await sso.exchange(config, code, state, _base_url(request))
        user = await sso.upsert_user(db, config, claims)
    except PermissionError as exc:
        await journal.record(
            db, category="auth", event="sso.rejected", level="warning",
            message=f"Anmeldung abgewiesen: {exc}", actor="anonymous",
            source_ip=source_ip, ok=False)
        return fail(str(exc))
    except (ValueError, RuntimeError) as exc:
        await journal.record(
            db, category="auth", event="sso.failed", level="error",
            message=f"Anmeldung fehlgeschlagen: {exc}", actor="anonymous",
            source_ip=source_ip, ok=False)
        return fail(str(exc))

    app_challenge = claims.get("_app_challenge") or ""
    if app_challenge:
        # App: Einmal-Schluessel, gebunden an den Pruefwert der App. Die
        # Sitzung entsteht erst beim Einloesen (/api/auth/sso/app/exchange).
        handoff = app_handoffs.put(user.id, app_challenge)
        return _back_to_app(request, code=handoff)

    # Einmal-Schluessel fuer die Uebergabe an die Oberflaeche.
    handoff = secrets.token_hex(32)
    db.add(AppLoginToken(
        user_id=user.id, token=handoff,
        expires_at=datetime.utcnow() + timedelta(seconds=HANDOFF_SECONDS)))
    await db.commit()

    await journal.record(
        db, category="auth", event="sso.login",
        message=f"'{user.username}' hat sich über Single Sign-on angemeldet.",
        actor=user.username, source_ip=source_ip,
        detail={"role": user.role, "provider": config.get("provider")})

    target = claims.get("_next") or ""
    # Nur Pfade auf diesem Server: "//boese.example" oder "/\\boese" waeren fuer
    # den Browser fremde Adressen (offene Weiterleitung). Und kodiert, damit
    # niemand ueber "next" weitere Parameter einschmuggelt.
    from urllib.parse import quote
    safe_target = (target.startswith("/") and not target.startswith(("//", "/\\"))
                   and "\\" not in target and len(target) <= 200)
    suffix = f"&next={quote(target, safe='/')}" if safe_target else ""
    return RedirectResponse(url=f"/login?sso={handoff}{suffix}", status_code=302)


def _short(text: str) -> str:
    """Fehlertext fuer die Adresszeile - kurz und ohne Sonderzeichen-Aerger."""
    from urllib.parse import quote
    return quote((text or "Unbekannter Fehler").strip()[:200], safe="")


@router.post("/api/auth/sso/app/exchange")
@limiter.limit("20/minute")
async def sso_app_exchange(request: Request, data: AppExchangeRequest,
                           db: AsyncSession = Depends(get_db)):
    """App: Einmal-Schluessel + Pruefwert gegen eine Sitzung tauschen.

    Kein RIMPERIO-Zweitfaktor: den hat Microsoft bei der Anmeldung schon
    verlangt - genau wie beim Web-Weg ueber ``/login?sso=``.
    """
    source_ip = real_client_ip(request)
    entry = app_handoffs.take(data.code)
    # Pruefwert vergleichen, auch wenn der Schluessel fehlt (gleiche Laufzeit).
    expected = (entry or {}).get("challenge") or "x" * 43
    if not hmac.compare_digest(_challenge_of(data.verifier), expected) or not entry:
        await journal.record(
            db, category="auth", event="sso.app.exchange.failed", level="warning",
            message="Die App hat einen ungültigen oder abgelaufenen SSO-Schlüssel vorgelegt.",
            actor="anonymous", source_ip=source_ip, ok=False)
        raise HTTPException(status_code=401, detail="Anmeldung abgelaufen oder ungültig — "
                                                    "bitte noch einmal anmelden.")

    user = await db.get(User, entry["user_id"])
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Benutzer nicht verfügbar")

    config = await sso.load_config(db)
    await journal.record(
        db, category="auth", event="sso.login",
        message=f"'{user.username}' hat sich in der App über Single Sign-on angemeldet.",
        actor=user.username, source_ip=source_ip,
        detail={"role": user.role, "provider": config.get("provider"), "client": "app",
                "mfa": "provider"})
    return {"access_token": issue_access_token(user), "token_type": "bearer",
            "username": user.username}


# =============================================================================
# Verwaltung
# =============================================================================
admin_router = APIRouter(prefix="/api/sso", tags=["Single Sign-on"])


@admin_router.get("/config")
async def get_config(request: Request, db: AsyncSession = Depends(get_db),
                     _=Depends(get_current_admin)):
    """Die Einstellung — ohne das Client-Geheimnis."""
    config = await sso.load_config(db)
    return {
        "config": sso.public_config(config),
        "providers": [{"id": key, **value} for key, value in sso.PROVIDERS.items()],
        "guide": sso.setup_guide(config, _base_url(request)),
    }


@admin_router.put("/config")
async def put_config(data: SSOConfigRequest, request: Request,
                     db: AsyncSession = Depends(get_db),
                     admin=Depends(get_current_admin)):
    """Speichert die Einstellung."""
    try:
        config = await sso.save_config(db, data.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await journal.record(
        db, category="settings", event="sso.configured", level="warning",
        message=(f"Single Sign-on {'eingeschaltet' if config.get('enabled') else 'ausgeschaltet'} "
                 f"({config.get('provider')})."),
        actor=admin.username, source_ip=real_client_ip(request))
    return {"config": config, "guide": sso.setup_guide(await sso.load_config(db),
                                                       _base_url(request))}


@admin_router.post("/test")
async def test_connection(db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    """Erreichen wir den Anbieter, und beschreibt er sich vollständig?

    Das prüft die halbe Einrichtung, ohne dass sich jemand anmelden muss:
    stimmt die Verzeichnis-ID, antwortet der Anbieter, liefert er seine
    Schlüssel? Was der Test nicht prüfen kann, ist das Client-Geheimnis — das
    zeigt sich erst bei der ersten echten Anmeldung.
    """
    config = await sso.load_config(db)
    try:
        meta = await sso.metadata(config, force=True)
        keys = await sso.jwks(config, force=True)
    except (ValueError, RuntimeError) as exc:
        return {"ok": False, "message": str(exc)}
    except Exception as exc:                                        # defensiv
        return {"ok": False, "message": f"Der Anbieter war nicht erreichbar: {exc}"}

    return {
        "ok": True,
        "issuer": meta.get("issuer"),
        "authorization_endpoint": meta.get("authorization_endpoint"),
        "keys": len(keys.get("keys", [])),
        "message": ("Der Anbieter antwortet und liefert seine Schlüssel. Ob das "
                    "Client-Geheimnis stimmt, zeigt die erste Anmeldung."),
    }


# =============================================================================
# Automatische Einrichtung: Microsoft-Anmeldung -> App-Registrierung anlegen
# =============================================================================
@admin_router.post("/m365/start")
async def m365_start(request: Request, db: AsyncSession = Depends(get_db),
                     admin=Depends(get_current_admin)):
    """Holt einen Gerätecode bei Microsoft. Danach /m365/status abfragen."""
    config = await sso.load_config(db)
    base = _base_url(request)
    redirect = (config.get("redirect_uri") or "").strip() or f"{base.rstrip('/')}/api/auth/sso/callback"
    try:
        result = await sso_m365.start(redirect, admin.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    journal.fire(category="settings", event="sso.m365.setup.started", actor=admin.username,
                 message="Automatische Einrichtung der Microsoft-365-Anmeldung gestartet.",
                 source_ip=real_client_ip(request))
    return result


@admin_router.get("/m365/status/{flow}")
async def m365_status(flow: str, _=Depends(get_current_admin)):
    try:
        return await sso_m365.status(flow)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@admin_router.delete("/m365/{flow}")
async def m365_cancel(flow: str, _=Depends(get_current_admin)):
    sso_m365.cancel(flow)
    return {"cancelled": True}


router.include_router(admin_router)
