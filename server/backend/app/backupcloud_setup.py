# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Assistent fuer Cloud-Backup-Orte: SharePoint und
#               OneDrive for Business (eigene Entra-App mit Logo, Zugriff nur auf
#               den gewaehlten Ort), OneDrive privat, Google Drive, Dropbox;
#               Website, Bibliothek und Ordner im Assistenten waehlen oder anlegen
# ==============================================================================
"""
Assistent fuer Cloud-Orte - wie die Microsoft-365-Anmeldung (``sso_m365.py``):
anmelden, RIMPERIO erledigt den Rest. Der Ort muss vorher nicht existieren.

SharePoint / OneDrive for Business
----------------------------------
1. Administrator meldet sich per Geraetecode an (Microsoft Graph Command Line
   Tools, Rechte: Apps anlegen, Admin-Zustimmung erteilen).
2. RIMPERIO legt die App-Registrierung "RIMPERIO Backup" mit Logo,
   Dienstprinzipal und Client-Geheimnis an und erteilt ihr *vorlaeufig*
   Sites.FullControl.All, User.Read.All und Group.ReadWrite.All - nur damit der
   Assistent Websites, Bibliotheken, Benutzer und Ordner zeigen und anlegen kann.
3. Im Assistenten: Website suchen oder neu anlegen (Microsoft-365-Gruppe mit
   Teamwebsite), Bibliothek waehlen oder anlegen, Ordner waehlen oder anlegen.
   Bei OneDrive for Business: Benutzer suchen, dann Ordner in seinem OneDrive.
4. Abschluss: Die App bekommt ``Sites.Selected`` und auf genau dieser Website
   (bzw. diesem OneDrive) das Recht "write". Die vorlaeufigen Rechte werden
   wieder entzogen. Wer will, laesst stattdessen ``Files.ReadWrite.All`` stehen
   (alle Bibliotheken des Mandanten). Ort speichern, testen, eine fruehere App
   desselben Orts loeschen.

OneDrive (privat)
-----------------
Private Microsoft-Konten melden sich nur an einer App an, die das erlaubt. Der
Assistent legt sie mit der Entra-Administrator-Anmeldung an ("RIMPERIO Backup
OneDrive", oeffentlicher Client, Konten in allen Verzeichnissen und private
Konten, Rechte Files.ReadWrite und offline_access) - oder nimmt eine vorhandene
App-ID. Danach meldet sich das private Konto per Geraetecode an; gespeichert
wird der Refresh-Token.

Google Drive
------------
* Google-Konto: eigener OAuth-Client vom Typ "Fernseher und Geraete mit
  begrenzter Eingabe" (Google erlaubt keine fremde App), Geraetecode, Recht
  ``drive.file`` - RIMPERIO sieht nur, was es selbst anlegt. Ordner legt der
  Assistent an.
* Google Workspace: Dienstkonto (JSON-Schluessel) als Mitglied einer geteilten
  Ablage. Der Assistent zeigt die Ablagen, legt auf Wunsch eine an (und traegt
  eine Person als Verwalter ein) und Ordner darin.

Dropbox
-------
App-Key aus der Dropbox-App-Konsole, Freigabe per PKCE (Code von Dropbox in den
Assistenten kopieren), Refresh-Token. Bei Dropbox-Teams wahlweise der
Team-Bereich. Ordner waehlen oder anlegen.

Alles laeuft im Speicher des Servers (ein Worker); ein abgebrochener oder
abgelaufener Assistent raeumt eine halb angelegte App wieder weg.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode, urlparse

import httpx

from . import background
from . import backupcloud as bc
from .mail_m365 import (CLI_CLIENT_ID, GRAPH_APP_ID, LOGIN, GraphError, _graph, _json, _retry, set_app_logo,
                        unverified_claims)

logger = logging.getLogger("rimperio.backupcloud.setup")

GRAPH = bc.GRAPH
FLOW_TTL_SECONDS = 2700         # 45 min: das Admin-Token haelt mindestens eine Stunde
ENTRA_SCOPES = ("https://graph.microsoft.com/Application.ReadWrite.All "
                "https://graph.microsoft.com/AppRoleAssignment.ReadWrite.All "
                "https://graph.microsoft.com/User.Read")
GOOGLE_DEVICE = "https://oauth2.googleapis.com/device/code"
GOOGLE_SCOPE_USER = "https://www.googleapis.com/auth/drive.file"
DROPBOX_AUTH = "https://www.dropbox.com/oauth2/authorize"

# Anwendungsrechte von Microsoft Graph (IDs werden aus dem Mandanten gelesen, das hier ist der Rueckfall).
APP_ROLES = {
    "Sites.Selected": "883ea226-0bf2-4a8f-9f9d-92c9162a727d",
    "Sites.FullControl.All": "a82116e5-55eb-4c41-a434-62fe8a61c773",
    "User.Read.All": "df021288-bdef-4463-88db-98f22de89214",
    "Group.ReadWrite.All": "62a82d76-70ea-41e2-9197-370581804d09",
    "Files.ReadWrite.All": "75359482-378d-4052-8f01-80520e7db3cd",
}
BROWSE_ROLES = ("Sites.FullControl.All", "User.Read.All", "Group.ReadWrite.All")
MSA_DELEGATED = {
    "Files.ReadWrite": "5c28f0bf-8a70-41f1-8ab2-9032436ddb65",
    "offline_access": "7427e0e9-2fba-42fe-b0c0-848c9e6a8182",
    "User.Read": "e1fe6dd8-ba31-4d61-89e7-88639da4683d",
}
APP_NAME = "RIMPERIO Backup"
NATIVE_REDIRECT = "https://login.microsoftonline.com/common/oauth2/nativeclient"

STEPS = {
    "business": [
        ("login", "Bei Microsoft angemeldet (Administrator)"),
        ("app", "App-Registrierung „RIMPERIO Backup“ mit Logo anlegen"),
        ("consent", "Vorläufige Rechte erteilen – nur zum Auswählen und Anlegen des Orts"),
        ("secret", "Client-Geheimnis erzeugen"),
        ("wait", "Warten, bis Microsoft die Rechte verteilt hat"),
        ("place", "Ort wählen oder anlegen"),
        ("grant", "Zugriff auf genau diesen Ort erteilen"),
        ("cleanup", "Vorläufige Rechte wieder entziehen"),
        ("save", "Ort speichern und testen"),
        ("old", "Frühere App dieses Orts entfernen"),
    ],
    "onedrive": [
        ("login", "Bei Microsoft angemeldet (Entra-Administrator)"),
        ("app", "App-Registrierung „RIMPERIO Backup OneDrive“ mit Logo anlegen"),
        ("user", "Mit dem privaten Microsoft-Konto anmelden"),
        ("place", "Ordner wählen oder anlegen"),
        ("save", "Ort speichern und testen"),
        ("old", "Frühere App dieses Orts entfernen"),
    ],
    "onedrive_own": [
        ("user", "Mit dem privaten Microsoft-Konto anmelden"),
        ("place", "Ordner wählen oder anlegen"),
        ("save", "Ort speichern und testen"),
    ],
    "gdrive": [
        ("user", "Bei Google anmelden und RIMPERIO freigeben"),
        ("place", "Ordner wählen oder anlegen"),
        ("save", "Ort speichern und testen"),
    ],
    "gdrive_sa": [
        ("user", "Dienstkonto prüfen"),
        ("place", "Geteilte Ablage und Ordner wählen oder anlegen"),
        ("save", "Ort speichern und testen"),
    ],
    "dropbox": [
        ("user", "Bei Dropbox freigeben"),
        ("place", "Ordner wählen oder anlegen"),
        ("save", "Ort speichern und testen"),
    ],
}


class SetupError(Exception):
    """Fehler mit einer Meldung fuer die Oberflaeche."""


_flows: Dict[str, Dict[str, Any]] = {}


# =============================================================================
# Verwaltung der laufenden Assistenten
# =============================================================================
def _expire() -> None:
    now = time.time()
    for key in [k for k, v in _flows.items() if v["created"] + FLOW_TTL_SECONDS < now]:
        flow = _flows[key]
        task = flow.get("task")
        if task and not task.done():
            continue
        _flows.pop(key, None)
        _spawn_abandon(flow)


def _spawn_abandon(flow: dict) -> None:
    if flow.get("_app") and not flow.get("_saved"):
        try:
            asyncio.get_running_loop()
        except RuntimeError:                                        # keine Schleife (Tests)
            return
        background.spawn(_abandon(flow))


async def _abandon(flow: dict) -> None:
    """Halb angelegte App wieder entfernen - sonst bleibt eine Leiche im Mandanten."""
    app = flow.get("_app") or {}
    token = flow.get("_admin_token")
    if not (app.get("id") and token):
        return
    try:
        async with httpx.AsyncClient(timeout=20, headers={"Authorization": f"Bearer {token}"}) as client:
            await _graph(client, "DELETE", f"/applications/{app['id']}")
        logger.info("Abgebrochener Backup-Assistent: App %s entfernt", app.get("appId"))
    except Exception as exc:                                        # defensiv
        logger.warning("Abgebrochener Backup-Assistent: App %s nicht entfernt: %s", app.get("appId"), exc)


def public(flow: dict) -> dict:
    return {
        "flow": flow["id"], "kind": flow["kind"], "mode": flow["mode"], "status": flow["status"],
        "prompt": flow.get("prompt"), "user_code": flow.get("user_code"),
        "verification_uri": flow.get("verification_uri"), "auth_url": flow.get("auth_url"),
        "expires_at": flow.get("expires_at"), "steps": flow["steps"], "error": flow.get("error"),
        "result": flow.get("result"), "account": flow.get("account"), "team": flow.get("team"),
        "home": flow.get("home"), "target_id": flow.get("target_id"),
    }


def _step(flow: dict, step_id: str, status: str, detail: str = "") -> None:
    for step in flow["steps"]:
        if step["id"] == step_id:
            step["status"] = status
            if detail:
                step["detail"] = detail


def _fail(flow: dict, step_id: str, message: str) -> None:
    flow["status"] = "error"
    flow["error"] = message
    _step(flow, step_id, "error", message[:300])


def get_flow(flow_id: str, admin: str) -> dict:
    _expire()
    flow = _flows.get(flow_id)
    if not flow or flow["admin"] != admin:
        raise KeyError("Dieser Assistent ist abgelaufen. Bitte neu starten.")
    return flow


def cancel(flow_id: str, admin: str) -> None:
    flow = _flows.get(flow_id)
    if not flow or flow["admin"] != admin:
        return
    _flows.pop(flow_id, None)
    if flow.get("task") and not flow["task"].done():
        flow["task"].cancel()
    _spawn_abandon(flow)


def _new_flow(kind: str, mode: str, admin: str, target_id: Optional[int]) -> dict:
    _expire()
    steps_key = {"sharepoint": "business", "onedrive_biz": "business"}.get(kind, kind)
    if kind == "onedrive" and mode == "own":
        steps_key = "onedrive_own"
    if kind == "gdrive" and mode == "service":
        steps_key = "gdrive_sa"
    flow_id = secrets.token_urlsafe(16)
    flow = {"id": flow_id, "kind": kind, "mode": mode, "admin": admin, "target_id": target_id,
            "created": time.time(), "status": "starting", "error": None, "result": None, "task": None,
            "steps": [{"id": sid, "label": label, "status": "pending", "detail": ""} for sid, label in STEPS[steps_key]]}
    _flows[flow_id] = flow
    return flow


def _site_host() -> str:
    from .config import settings
    return urlparse(settings.site_url or "").hostname or ""


# =============================================================================
# Start
# =============================================================================
async def start(kind: str, admin: str, *, mode: str = "", target_id: Optional[int] = None,
                client_id: str = "", client_secret: str = "", service_account: str = "",
                app_key: str = "", app_secret: str = "") -> dict:
    if kind not in bc.CLOUD_KINDS:
        raise SetupError("Unbekannte Art von Cloud-Ort.")
    if kind == "onedrive":
        mode = "own" if client_id.strip() else "app"
    elif kind == "gdrive":
        mode = "service" if service_account.strip() else "user"
    else:
        mode = mode or "app"
    flow = _new_flow(kind, mode, admin, target_id)
    try:
        if kind in ("sharepoint", "onedrive_biz") or (kind == "onedrive" and mode == "app"):
            flow["prompt"] = ("Mit einem Entra-Administrator anmelden (Globaler Administrator oder "
                              "Anwendungsadministrator + Administrator für privilegierte Rollen).")
            await _device_entra(flow)
        elif kind == "onedrive":
            flow["_msa_client"] = client_id.strip()
            await _device_msa(flow)
        elif kind == "gdrive" and mode == "service":
            await _google_service(flow, service_account)
        elif kind == "gdrive":
            if not client_id.strip() or not client_secret.strip():
                raise SetupError("Bitte Client-ID und Clientschlüssel des Google-OAuth-Clients eintragen.")
            flow["_blob"] = {"client_id": client_id.strip(), "client_secret": client_secret.strip()}
            await _device_google(flow)
        else:
            if not app_key.strip():
                raise SetupError("Bitte den App-Key aus der Dropbox-App-Konsole eintragen.")
            _dropbox_start(flow, app_key.strip(), app_secret.strip())
    except Exception:
        _flows.pop(flow["id"], None)
        raise
    return public(flow)


async def _device_code(url: str, data: dict) -> dict:
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(url, data=data)
    body = _json(r)
    if r.status_code != 200 or "device_code" not in body:
        raise SetupError(bc._err_text(r))
    return body


def _set_device(flow: dict, body: dict, token_url: str, data: dict, stage: str) -> None:
    now = time.time()
    flow.update(status="waiting", user_code=body["user_code"],
                verification_uri=body.get("verification_uri") or body.get("verification_url"),
                expires_at=now + int(body.get("expires_in", 900)))
    flow["_device"] = {"token_url": token_url, "data": {**data, "device_code": body["device_code"]},
                       "interval": max(int(body.get("interval", 5)), 3), "next": now + 3, "stage": stage}


async def _device_entra(flow: dict) -> None:
    try:
        body = await _device_code(f"{LOGIN}/organizations/oauth2/v2.0/devicecode",
                                  {"client_id": CLI_CLIENT_ID, "scope": ENTRA_SCOPES})
    except SetupError as exc:
        raise SetupError(f"Microsoft hat keinen Anmeldecode ausgegeben: {exc}") from exc
    _set_device(flow, body, f"{LOGIN}/organizations/oauth2/v2.0/token",
                {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": CLI_CLIENT_ID},
                "entra")


async def _device_msa(flow: dict, wait: float = 0) -> None:
    """Geraetecode fuer das private Konto. Eine frisch angelegte App kennt Microsoft erst nach
    einer Weile - bis dahin heisst es 'unauthorized_client' bzw. AADSTS700016."""
    client_id = flow["_msa_client"]
    deadline = time.time() + wait
    while True:
        try:
            body = await _device_code(f"{LOGIN}/consumers/oauth2/v2.0/devicecode",
                                      {"client_id": client_id, "scope": bc.MSA_SCOPES})
            break
        except SetupError as exc:
            if time.time() < deadline:
                await asyncio.sleep(8)
                continue
            text = str(exc)
            if "AADSTS700016" in text or "unauthorized_client" in text or "AADSTS70002" in text:
                text = ("Die App lässt keine privaten Microsoft-Konten oder keine Gerätecode-Anmeldung zu. "
                        "In Entra bei der App: „Unterstützte Kontotypen“ = Konten in allen Organisationen und "
                        "persönliche Microsoft-Konten, „Öffentliche Clientflows zulassen“ = Ja. " + text)
            raise SetupError(f"Microsoft hat keinen Anmeldecode für das private Konto ausgegeben: {text}") from exc
    flow["prompt"] = ("Jetzt mit dem PRIVATEN Microsoft-Konto anmelden, in dessen OneDrive gesichert werden soll "
                      "(outlook.com, hotmail.de, live.de …) – nicht mit dem Firmenkonto.")
    _set_device(flow, body, f"{LOGIN}/consumers/oauth2/v2.0/token",
                {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": client_id}, "msa")
    _step(flow, "user", "running")


async def _device_google(flow: dict) -> None:
    blob = flow["_blob"]
    try:
        body = await _device_code(GOOGLE_DEVICE, {"client_id": blob["client_id"], "scope": GOOGLE_SCOPE_USER})
    except SetupError as exc:
        text = str(exc)
        if "invalid_client" in text or "unauthorized_client" in text or "Invalid client type" in text:
            text = ("Google kennt diesen Client nicht oder er hat den falschen Typ. In der Google Cloud Console "
                    "unter „Clients“ einen OAuth-Client vom Typ „Fernseher und Geräte mit begrenzter Eingabe“ "
                    "anlegen und dessen ID und Schlüssel eintragen. " + text)
        raise SetupError(f"Google hat keinen Anmeldecode ausgegeben: {text}") from exc
    flow["prompt"] = "Im Google-Fenster den Code eingeben, mit dem Google-Konto anmelden und RIMPERIO zulassen."
    _set_device(flow, body, bc.GOOGLE_TOKEN,
                {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                 "client_id": blob["client_id"], "client_secret": blob["client_secret"]}, "google")
    _step(flow, "user", "running")


# =============================================================================
# Status: Geraetecode abfragen
# =============================================================================
async def status(flow_id: str, admin: str) -> dict:
    flow = get_flow(flow_id, admin)
    dev = flow.get("_device")
    now = time.time()
    if flow["status"] == "waiting" and dev:
        if now > (flow.get("expires_at") or 0):
            _fail(flow, "user" if dev["stage"] != "entra" else "login",
                  "Der Anmeldecode ist abgelaufen. Bitte neu starten.")
        elif now >= dev["next"]:
            dev["next"] = now + dev["interval"]
            await _poll(flow)
    return public(flow)


async def _poll(flow: dict) -> None:
    dev = flow["_device"]
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(dev["token_url"], data=dev["data"])
    body = _json(r)
    if r.status_code == 200 and body.get("access_token"):
        flow["_device"] = None
        flow.update(user_code=None, verification_uri=None)
        stage = dev["stage"]
        if stage == "entra":
            flow["status"] = "preparing"
            flow["_admin_token"] = body["access_token"]
            job = _prepare_business if flow["kind"] in ("sharepoint", "onedrive_biz") else _prepare_msa_app
            flow["task"] = asyncio.create_task(job(flow))
        elif stage == "msa":
            await _ready_msa(flow, body)
        else:
            await _ready_google(flow, body)
        return
    error = body.get("error", "")
    if error == "authorization_pending":
        return
    if error == "slow_down":
        dev["interval"] += 5
        return
    step = "login" if dev["stage"] == "entra" else "user"
    text = body.get("error_description") or error or f"HTTP {r.status_code}"
    if error in ("authorization_declined", "access_denied"):
        text = "Die Anmeldung wurde abgebrochen bzw. die Freigabe verweigert."
    elif error == "expired_token":
        text = "Der Anmeldecode ist abgelaufen. Bitte neu starten."
    elif "AADSTS65001" in text or "consent" in text.lower():
        text = ("Microsoft verlangt eine Zustimmung, die dieses Konto nicht geben darf. Mit einem Globalen "
                "Administrator anmelden und „Im Namen Ihrer Organisation zustimmen“ anhaken. " + text)
    elif "AADSTS53003" in text or "AADSTS50105" in text:
        text = ("Eine Richtlinie für bedingten Zugriff blockiert die Anmeldung per Gerätecode. Richtlinie kurz "
                "ausnehmen. " + text)
    _fail(flow, step, f"Anmeldung fehlgeschlagen: {text}")


# =============================================================================
# SharePoint / OneDrive for Business: App anlegen, vorlaeufige Rechte
# =============================================================================
def _app_display_name(kind: str) -> str:
    host = _site_host()
    what = {"sharepoint": "SharePoint", "onedrive_biz": "OneDrive for Business", "onedrive": "OneDrive"}[kind]
    return f"{APP_NAME} {what}" + (f" ({host})" if host else "")


async def _add_secret(client: httpx.AsyncClient, app_object_id: str) -> dict:
    for months in (24, 12, 6, 3):
        end = datetime.now(timezone.utc) + timedelta(days=30 * months)
        try:
            return await _graph(client, "POST", f"/applications/{app_object_id}/addPassword",
                                json={"passwordCredential": {"displayName": "RIMPERIO Backup",
                                                             "endDateTime": end.strftime("%Y-%m-%dT%H:%M:%SZ")}})
        except GraphError as exc:
            if exc.status != 400:                                   # Richtlinie begrenzt die Laufzeit
                raise
    raise SetupError("Microsoft hat kein Geheimnis ausgegeben (auch nicht mit 3 Monaten Laufzeit).")


async def _graph_sp(client: httpx.AsyncClient) -> dict:
    data = await _graph(client, "GET", f"/servicePrincipals?$filter=appId eq '{GRAPH_APP_ID}'"
                                       "&$select=id,appRoles,oauth2PermissionScopes")
    sp = (data.get("value") or [None])[0]
    if not sp:
        raise SetupError("Der Dienstprinzipal von Microsoft Graph fehlt im Mandanten.")
    return sp


def _role_ids(graph_sp: dict) -> Dict[str, str]:
    known = {r.get("value"): r.get("id") for r in graph_sp.get("appRoles") or []}
    return {name: known.get(name) or fallback for name, fallback in APP_ROLES.items()}


async def _admin_me(flow: dict, client: httpx.AsyncClient) -> dict:
    me = await _graph(client, "GET", "/me?$select=id,displayName,userPrincipalName,mail")
    flow["_me"] = me
    upn = me.get("userPrincipalName") or me.get("mail") or "?"
    flow["_tenant"] = unverified_claims(flow["_admin_token"]).get("tid", "")
    _step(flow, "login", "ok", f"{me.get('displayName') or upn} ({upn})")
    return me


def _explain(step: str, exc: Exception) -> str:
    if isinstance(exc, GraphError) and exc.status == 403 and step in ("app", "consent"):
        return ("Dieses Konto hat nicht genug Rechte in Entra ID. Nötig ist Globaler Administrator (oder "
                f"Anwendungsadministrator + Administrator für privilegierte Rollen). Microsoft meldet: {exc}")
    return f"Einrichtung abgebrochen ({step}): {exc}"


async def _prepare_business(flow: dict) -> None:
    step = "login"
    headers = {"Authorization": f"Bearer {flow['_admin_token']}"}
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            me = await _admin_me(flow, client)
            admin_upn = me.get("userPrincipalName") or "?"

            step = "app"
            _step(flow, "app", "running")
            graph_sp = await _graph_sp(client)
            roles = _role_ids(graph_sp)
            flow["_graph_sp"], flow["_roles"] = graph_sp["id"], roles
            name = _app_display_name(flow["kind"])
            wanted = ("Sites.Selected", *BROWSE_ROLES)
            app = await _graph(client, "POST", "/applications", json={
                "displayName": name, "signInAudience": "AzureADMyOrg",
                "notes": (f"Von RIMPERIO angelegt am {datetime.now(timezone.utc):%Y-%m-%d} durch {admin_upn}. "
                          "Legt verschlüsselte Sicherungen an einem Backup-Ort ab. Löschen beendet die Sicherung "
                          "dorthin."),
                "requiredResourceAccess": [{"resourceAppId": GRAPH_APP_ID,
                                            "resourceAccess": [{"id": roles[r], "type": "Role"} for r in wanted]}],
            })
            flow["_app"] = {"id": app["id"], "appId": app["appId"], "name": name}
            sp = await _retry(lambda: _graph(client, "POST", "/servicePrincipals", json={"appId": app["appId"]}))
            flow["_app"]["sp"] = sp["id"]
            logo = await set_app_logo(client, app["id"])
            _step(flow, "app", "ok", f"{name} — App-ID {app['appId']}" + (f" (ohne Logo: {logo})" if logo else ""))

            step = "consent"
            _step(flow, "consent", "running")
            flow["_assigned"] = {}
            for role in wanted:
                res = await _retry(lambda role=role: _graph(
                    client, "POST", f"/servicePrincipals/{graph_sp['id']}/appRoleAssignedTo",
                    json={"principalId": sp["id"], "resourceId": graph_sp["id"], "appRoleId": roles[role]}))
                flow["_assigned"][role] = res.get("id")
            _step(flow, "consent", "ok", ", ".join(wanted))

            step = "secret"
            _step(flow, "secret", "running")
            secret = await _add_secret(client, app["id"])
            flow["_blob"] = {"client_secret": secret["secretText"]}
            flow["_app"]["secret_expires"] = secret.get("endDateTime", "")
            _step(flow, "secret", "ok", f"gültig bis {flow['_app']['secret_expires'][:10]}")

        step = "wait"
        _step(flow, "wait", "running")
        flow["_opts"] = {"tenant_id": flow["_tenant"], "client_id": flow["_app"]["appId"]}
        deadline = time.time() + 240
        while True:
            try:
                cloud = _cloud(flow)
                token = await asyncio.to_thread(cloud.token, True)
                have = set(unverified_claims(token).get("roles") or [])
                if {"Sites.FullControl.All", "User.Read.All"} <= have:
                    async with httpx.AsyncClient(timeout=30) as c:
                        r = await c.get(f"{GRAPH}/sites/root?$select=id",
                                        headers={"Authorization": f"Bearer {token}"})
                    if r.status_code == 200:
                        break
            except Exception as exc:                                # noch nicht so weit
                logger.debug("Backup-Assistent wartet auf Rechte: %s", exc)
            if time.time() > deadline:
                raise SetupError("Microsoft hat die Rechte nach 4 Minuten noch nicht verteilt. Bitte neu starten.")
            await asyncio.sleep(6)
        _step(flow, "wait", "ok")
        _step(flow, "place", "running")
        flow["account"] = f"{me.get('displayName') or admin_upn} ({admin_upn})"
        flow["status"] = "ready"
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _fail(flow, step, _explain(step, exc))
        logger.warning("Backup-Assistent (%s) fehlgeschlagen bei '%s': %s", flow["kind"], step, exc)
        await _abandon(flow)
        flow["_app"] = None


# =============================================================================
# OneDrive privat: oeffentliche App anlegen, dann privates Konto
# =============================================================================
async def _prepare_msa_app(flow: dict) -> None:
    step = "login"
    headers = {"Authorization": f"Bearer {flow['_admin_token']}"}
    try:
        async with httpx.AsyncClient(timeout=30, headers=headers) as client:
            me = await _admin_me(flow, client)
            step = "app"
            _step(flow, "app", "running")
            graph_sp = await _graph_sp(client)
            known = {s.get("value"): s.get("id") for s in graph_sp.get("oauth2PermissionScopes") or []}
            scopes = [{"id": known.get(n) or fid, "type": "Scope"} for n, fid in MSA_DELEGATED.items()]
            name = _app_display_name("onedrive")
            app = await _graph(client, "POST", "/applications", json={
                "displayName": name, "signInAudience": "AzureADandPersonalMicrosoftAccount",
                "isFallbackPublicClient": True, "api": {"requestedAccessTokenVersion": 2},
                "publicClient": {"redirectUris": [NATIVE_REDIRECT]},
                "notes": (f"Von RIMPERIO angelegt am {datetime.now(timezone.utc):%Y-%m-%d} durch "
                          f"{me.get('userPrincipalName')}. Sicherungen in ein privates OneDrive (Anmeldung des "
                          "Kontoinhabers per Gerätecode). Löschen beendet die Sicherung dorthin."),
                "requiredResourceAccess": [{"resourceAppId": GRAPH_APP_ID, "resourceAccess": scopes}],
            })
            flow["_app"] = {"id": app["id"], "appId": app["appId"], "name": name}
            logo = await set_app_logo(client, app["id"])
            _step(flow, "app", "ok", f"{name} — App-ID {app['appId']}" + (f" (ohne Logo: {logo})" if logo else ""))
        step = "user"
        _step(flow, "user", "running", "Microsoft verteilt die neue App – das dauert bis zu zwei Minuten …")
        flow["_msa_client"] = app["appId"]
        await _device_msa(flow, wait=180)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _fail(flow, step, _explain(step, exc))
        await _abandon(flow)
        flow["_app"] = None


async def _ready_msa(flow: dict, body: dict) -> None:
    flow["_blob"] = {"refresh_token": body.get("refresh_token", "")}
    flow["_opts"] = {"client_id": flow["_msa_client"]}
    if not flow["_blob"]["refresh_token"]:
        _fail(flow, "user", "Microsoft hat keinen Refresh-Token ausgegeben (Recht offline_access fehlt in der App).")
        return
    cloud = _cloud(flow)
    cloud._token, cloud._token_until = body["access_token"], time.time() + int(body.get("expires_in", 3600))
    try:
        me = await _call(flow, "GET", f"{GRAPH}/me?$select=displayName,userPrincipalName,mail")
        drive = await _call(flow, "GET", f"{GRAPH}/me/drive?$select=id,driveType,quota")
    except SetupError as exc:
        _fail(flow, "user", f"OneDrive nicht erreichbar: {exc}")
        return
    who = me.get("userPrincipalName") or me.get("mail") or ""
    flow["account"] = f"{me.get('displayName') or who} ({who})" if who else (me.get("displayName") or "")
    flow["_user"] = who
    flow["home"] = {"drive_id": drive.get("id"), "name": "OneDrive"}
    _step(flow, "user", "ok", flow["account"])
    _step(flow, "place", "running")
    flow["status"] = "ready"


# =============================================================================
# Google
# =============================================================================
async def _ready_google(flow: dict, body: dict) -> None:
    if not body.get("refresh_token"):
        _fail(flow, "user", "Google hat keinen Refresh-Token ausgegeben. Freigabe unter myaccount.google.com → "
                            "Sicherheit → Drittanbieter-Apps entfernen und neu starten.")
        return
    flow["_blob"] = {**flow["_blob"], "refresh_token": body["refresh_token"]}
    flow["_opts"] = {}
    cloud = _cloud(flow)
    cloud._token, cloud._token_until = body["access_token"], time.time() + int(body.get("expires_in", 3600))
    try:
        about = await _call(flow, "GET", f"{bc.GAPI}/about?fields=user(displayName,emailAddress)")
    except SetupError as exc:
        _fail(flow, "user", f"Google Drive nicht erreichbar (Google Drive API im Projekt eingeschaltet?): {exc}")
        return
    user = about.get("user") or {}
    flow["_user"] = user.get("emailAddress") or ""
    flow["account"] = f"{user.get('displayName') or ''} ({flow['_user']})".strip()
    flow["home"] = {"id": "root", "name": "Meine Ablage"}
    _step(flow, "user", "ok", flow["account"])
    _step(flow, "place", "running")
    flow["status"] = "ready"


async def _google_service(flow: dict, raw: str) -> None:
    try:
        sa = json.loads(raw)
    except ValueError as exc:
        raise SetupError("Der Dienstkonto-Schlüssel ist kein gültiges JSON (die heruntergeladene .json-Datei "
                         "vollständig einfügen).") from exc
    if not isinstance(sa, dict) or sa.get("type") != "service_account" or not sa.get("private_key"):
        raise SetupError("Das ist kein Dienstkonto-Schlüssel (\"type\": \"service_account\" fehlt).")
    # Nur, was fuer das Token noetig ist - das Passwortfeld im Tresor ist begrenzt.
    keep = ("type", "project_id", "private_key_id", "private_key", "client_email", "client_id", "token_uri")
    flow["_blob"] = {"service_account": {k: sa[k] for k in keep if sa.get(k)}}
    flow["_opts"] = {}
    try:
        await asyncio.to_thread(_cloud(flow).token, True)
    except bc.CloudError as exc:
        raise SetupError(str(exc)) from exc
    flow["_user"] = sa.get("client_email", "")
    flow["account"] = flow["_user"]
    _step(flow, "user", "ok", flow["_user"])
    _step(flow, "place", "running")
    flow["status"] = "ready"


# =============================================================================
# Dropbox
# =============================================================================
def _dropbox_start(flow: dict, app_key: str, app_secret: str) -> None:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    flow["_verifier"] = verifier
    flow["_blob"] = {"app_key": app_key, **({"app_secret": app_secret} if app_secret else {})}
    flow["auth_url"] = DROPBOX_AUTH + "?" + urlencode({
        "client_id": app_key, "response_type": "code", "token_access_type": "offline",
        "code_challenge": challenge, "code_challenge_method": "S256"})
    flow["status"] = "code"
    flow["prompt"] = "Im Dropbox-Fenster „Zulassen“ wählen, den angezeigten Code kopieren und hier einfügen."
    _step(flow, "user", "running")


async def dropbox_code(flow_id: str, admin: str, code: str) -> dict:
    flow = get_flow(flow_id, admin)
    if flow["kind"] != "dropbox" or flow["status"] not in ("code", "error"):
        raise SetupError("Dieser Assistent wartet auf keinen Dropbox-Code.")
    data = {"code": code.strip(), "grant_type": "authorization_code", "client_id": flow["_blob"]["app_key"],
            "code_verifier": flow["_verifier"]}
    if flow["_blob"].get("app_secret"):
        data["client_secret"] = flow["_blob"]["app_secret"]
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(bc.DROPBOX_TOKEN, data=data)
    body = _json(r)
    if r.status_code != 200 or not body.get("refresh_token"):
        text = bc._err_text(r)
        if "invalid_grant" in text or "code" in text.lower():
            text = "Der Code passt nicht oder ist abgelaufen – im Dropbox-Fenster neu freigeben. " + text
        flow["status"], flow["error"] = "code", f"Dropbox lehnt ab: {text}"
        return public(flow)
    flow["error"] = None
    flow["_blob"] = {**flow["_blob"], "refresh_token": body["refresh_token"]}
    flow["_opts"] = {}
    cloud = _cloud(flow)
    cloud._token, cloud._token_until = body["access_token"], time.time() + int(body.get("expires_in", 14400))
    try:
        acc = await _dropbox_rpc(flow, "users/get_current_account", None)
    except SetupError as exc:
        _fail(flow, "user", f"Dropbox-Konto nicht lesbar (Recht account_info.read in der App?): {exc}")
        return public(flow)
    root = acc.get("root_info") or {}
    flow["_user"] = acc.get("email", "")
    flow["account"] = f"{(acc.get('name') or {}).get('display_name') or ''} ({flow['_user']})".strip()
    if root.get(".tag") == "team" and root.get("root_namespace_id") != root.get("home_namespace_id"):
        flow["team"] = {"root_ns": root.get("root_namespace_id"), "name": (acc.get("team") or {}).get("name") or "Team"}
    _step(flow, "user", "ok", flow["account"])
    _step(flow, "place", "running")
    flow["status"] = "ready"
    return public(flow)


async def _dropbox_rpc(flow: dict, endpoint: str, args: Optional[dict], space: str = "") -> dict:
    headers = {"Content-Type": "application/json"}
    if space == "team" and flow.get("team"):
        headers["Dropbox-API-Path-Root"] = json.dumps({".tag": "root", "root": str(flow["team"]["root_ns"])})
    return await _call(flow, "POST", f"{bc.DAPI}/{endpoint}", headers=headers,
                       content=json.dumps(args).encode() if args is not None else b"null")


# =============================================================================
# Anfragen mit dem Token des Assistenten
# =============================================================================
def _cloud(flow: dict) -> bc.Cloud:
    """Cloud-Objekt aus dem Stand des Assistenten - fuer Token und Erneuerung."""
    cloud = flow.get("_cloud")
    if cloud is None:
        t = SimpleNamespace(kind=flow["kind"], options=flow.get("_opts") or {}, path="")
        cloud = bc.make(t, {"username": "", "password": json.dumps(flow.get("_blob") or {})})
        flow["_cloud"] = cloud
    return cloud


async def _call(flow: dict, method: str, url: str, allow=(), **kw) -> dict:
    cloud = _cloud(flow)
    try:
        token = await asyncio.to_thread(cloud.token)
    except bc.CloudError as exc:
        raise SetupError(str(exc)) from exc
    if cloud.rotated:
        flow["_blob"] = dict(cloud.rotated)
    headers = {"Authorization": f"Bearer {token}", **(kw.pop("headers", None) or {})}
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.request(method, url, headers=headers, **kw)
    if r.status_code in allow:
        return {"_status": r.status_code, **_json(r)}
    if r.status_code >= 400:
        raise SetupError(bc._err_text(r))
    return _json(r) if r.content else {}


def _need_ready(flow: dict) -> None:
    if flow["status"] != "ready":
        raise SetupError("Der Assistent ist noch nicht so weit (erst anmelden).")


def _odq(text: str) -> str:
    return text.replace("'", "''")


def _norm_path(path: str) -> str:
    parts = [p.strip() for p in (path or "").replace("\\", "/").split("/") if p.strip()]
    for p in parts:
        if p in (".", "..") or re.search(r'[\x00-\x1f"*:<>?|]', p):
            raise SetupError(f"Ungültiger Ordnername „{p}“.")
    return "/".join(parts)


def _graph_item(drive: str, path: str) -> str:
    path = _norm_path(path)
    return f"{GRAPH}/drives/{drive}/root" + (f":/{quote(path, safe='/')}:" if path else "")


# =============================================================================
# Durchsuchen
# =============================================================================
async def browse(flow_id: str, admin: str, what: str, *, q: str = "", site: str = "", drive: str = "",
                 path: str = "", parent: str = "", user: str = "", space: str = "") -> dict:
    flow = get_flow(flow_id, admin)
    _need_ready(flow)
    kind = flow["kind"]
    if kind in ("sharepoint", "onedrive_biz", "onedrive"):
        if what == "sites" and kind == "sharepoint":
            return {"items": await _sites(flow, q)}
        if what == "drives" and kind == "sharepoint":
            data = await _call(flow, "GET", f"{GRAPH}/sites/{site}/drives?$select=id,name,webUrl,driveType,description")
            items = [{"id": d["id"], "name": d.get("name"), "web_url": d.get("webUrl"), "detail": d.get("description")}
                     for d in data.get("value") or [] if d.get("driveType") == "documentLibrary"]
            return {"items": sorted(items, key=lambda d: (d["name"] or "").lower())}
        if what == "users" and kind == "onedrive_biz":
            return {"items": await _users(flow, q)}
        if what == "userdrive" and kind == "onedrive_biz":
            return {"item": await _user_drive(flow, user)}
        if what == "folders":
            drive = drive or (flow.get("home") or {}).get("drive_id") or ""
            if not drive:
                raise SetupError("Bitte zuerst die Bibliothek wählen.")
            data = await _call(flow, "GET", _graph_item(drive, path) + "/children?$select=id,name,folder,webUrl&$top=500",
                               allow=(404,))
            if data.get("_status") == 404:
                return {"items": [], "missing": True}
            items = [{"id": i["id"], "name": i["name"], "path": "/".join(p for p in (_norm_path(path), i["name"]) if p),
                      "web_url": i.get("webUrl"), "count": (i.get("folder") or {}).get("childCount")}
                     for i in data.get("value") or [] if "folder" in i]
            return {"items": sorted(items, key=lambda d: d["name"].lower())}
    elif kind == "gdrive":
        if what == "drives":
            data = await _call(flow, "GET", f"{bc.GAPI}/drives", params={"pageSize": 100, "fields": "drives(id,name)"})
            return {"items": sorted([{"id": d["id"], "name": d["name"]} for d in data.get("drives") or []],
                                    key=lambda d: d["name"].lower())}
        if what == "folders":
            parent = parent or drive or "root"
            params = {"q": f"'{bc._gq(parent)}' in parents and mimeType = '{bc.FOLDER_MIME}' and trashed = false",
                      "fields": "files(id,name)", "pageSize": 500, "orderBy": "name",
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if drive:
                params.update(corpora="drive", driveId=drive)
            data = await _call(flow, "GET", f"{bc.GAPI}/files", params=params)
            return {"items": [{"id": f["id"], "name": f["name"]} for f in data.get("files") or []]}
    elif kind == "dropbox" and what == "folders":
        p = _norm_path(path)
        data = await _dropbox_rpc(flow, "files/list_folder", {"path": f"/{p}" if p else "", "limit": 2000}, space)
        items = [{"id": e.get("id"), "name": e["name"], "path": "/".join(x for x in (p, e["name"]) if x)}
                 for e in data.get("entries") or [] if e.get(".tag") == "folder"]
        return {"items": sorted(items, key=lambda d: d["name"].lower())}
    raise SetupError("Unbekannte Abfrage für diese Art von Ort.")


async def _sites(flow: dict, q: str) -> List[dict]:
    term = (q or "").strip() or "*"
    data = await _call(flow, "GET", f"{GRAPH}/sites", params={"search": term, "$select": "id,displayName,name,webUrl"})
    found = data.get("value") or []
    if term == "*":
        try:
            found.insert(0, await _call(flow, "GET", f"{GRAPH}/sites/root?$select=id,displayName,name,webUrl"))
        except SetupError:
            pass
    seen, items = set(), []
    for s in found:
        url = s.get("webUrl") or ""
        if s.get("id") in seen or "-my.sharepoint." in url or "/portals/" in url:
            continue                                                # OneDrive-Seiten und Systemseiten nicht
        seen.add(s.get("id"))
        items.append({"id": s["id"], "name": s.get("displayName") or s.get("name") or url, "web_url": url})
    return sorted(items, key=lambda d: d["name"].lower())


async def _users(flow: dict, q: str) -> List[dict]:
    params = {"$select": "id,displayName,userPrincipalName,mail", "$top": "50"}
    q = (q or "").strip()
    if q:
        e = _odq(q)
        params["$filter"] = (f"startswith(displayName,'{e}') or startswith(userPrincipalName,'{e}') "
                             f"or startswith(mail,'{e}')")
    data = await _call(flow, "GET", f"{GRAPH}/users", params=params)
    return sorted([{"id": u["id"], "name": u.get("displayName") or u.get("userPrincipalName"),
                    "detail": u.get("userPrincipalName")} for u in data.get("value") or []],
                  key=lambda d: (d["name"] or "").lower())


async def _user_drive(flow: dict, user: str) -> dict:
    if not user:
        raise SetupError("Bitte einen Benutzer wählen.")
    data = await _call(flow, "GET", f"{GRAPH}/users/{quote(user)}/drive?$select=id,name,webUrl,sharePointIds,owner",
                       allow=(404,))
    if data.get("_status") == 404:
        raise SetupError("Für diesen Benutzer gibt es noch kein OneDrive. Er braucht eine Lizenz mit OneDrive und "
                         "muss OneDrive einmal geöffnet haben (oder ein Administrator richtet es im "
                         "SharePoint Admin Center vorab ein).")
    ids = data.get("sharePointIds") or {}
    host = urlparse(ids.get("siteUrl") or data.get("webUrl") or "").hostname or ""
    site = f"{host},{ids['siteId']},{ids['webId']}" if host and ids.get("siteId") and ids.get("webId") else ""
    owner = ((data.get("owner") or {}).get("user") or {}).get("displayName") or ""
    return {"id": data["id"], "name": owner or data.get("name") or "OneDrive", "site_id": site,
            "web_url": data.get("webUrl")}


# =============================================================================
# Anlegen
# =============================================================================
def _alias(name: str) -> str:
    table = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})
    alias = re.sub(r"[^A-Za-z0-9-]", "", name.translate(table).replace(" ", "-")).strip("-")[:56]
    return alias or f"rimperio-backup-{secrets.token_hex(3)}"


async def create(flow_id: str, admin: str, what: str, *, name: str, site: str = "", drive: str = "",
                 path: str = "", parent: str = "", alias: str = "", member: str = "", space: str = "",
                 private: bool = True) -> dict:
    flow = get_flow(flow_id, admin)
    _need_ready(flow)
    name = (name or "").strip()
    if not name:
        raise SetupError("Bitte einen Namen angeben.")
    kind = flow["kind"]
    if kind == "sharepoint" and what == "site":
        return {"item": await _create_site(flow, name, alias, private)}
    if kind == "sharepoint" and what == "library":
        if not site:
            raise SetupError("Bitte zuerst die Website wählen.")
        lst = await _call(flow, "POST", f"{GRAPH}/sites/{site}/lists",
                          json={"displayName": name, "list": {"template": "documentLibrary"}})
        for _ in range(10):
            try:
                d = await _call(flow, "GET", f"{GRAPH}/sites/{site}/lists/{lst['id']}/drive?$select=id,name,webUrl")
                return {"item": {"id": d["id"], "name": d.get("name") or name, "web_url": d.get("webUrl")}}
            except SetupError:
                await asyncio.sleep(3)
        raise SetupError("Die Bibliothek wurde angelegt, ist aber noch nicht erreichbar. Liste neu laden.")
    if kind in ("sharepoint", "onedrive_biz", "onedrive") and what == "folder":
        drive = drive or (flow.get("home") or {}).get("drive_id") or ""
        if not drive:
            raise SetupError("Bitte zuerst die Bibliothek wählen.")
        base = _norm_path(path)
        _norm_path(name)
        data = await _call(flow, "POST", _graph_item(drive, base) + "/children", allow=(409,),
                           json={"name": name, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"})
        full = "/".join(p for p in (base, name) if p)
        return {"item": {"id": data.get("id"), "name": name, "path": full, "existed": data.get("_status") == 409}}
    if kind == "gdrive" and what == "folder":
        par = parent or drive or "root"
        data = await _call(flow, "POST", f"{bc.GAPI}/files", params={"supportsAllDrives": "true", "fields": "id,name"},
                           json={"name": name, "mimeType": bc.FOLDER_MIME, "parents": [par]})
        return {"item": {"id": data["id"], "name": data.get("name") or name}}
    if kind == "gdrive" and what == "shared_drive":
        if flow["mode"] != "service":
            raise SetupError("Geteilte Ablagen gibt es nur mit einem Dienstkonto (Google Workspace).")
        data = await _call(flow, "POST", f"{bc.GAPI}/drives", params={"requestId": str(uuid.uuid4())},
                           json={"name": name})
        note = ""
        if member.strip():
            try:
                await _call(flow, "POST", f"{bc.GAPI}/files/{data['id']}/permissions",
                            params={"supportsAllDrives": "true", "sendNotificationEmail": "true"},
                            json={"type": "user", "role": "organizer", "emailAddress": member.strip()})
            except SetupError as exc:
                note = f"Ablage angelegt, aber {member} nicht als Verwalter eingetragen: {exc}"
        return {"item": {"id": data["id"], "name": data.get("name") or name}, "note": note}
    if kind == "dropbox" and what == "folder":
        full = "/".join(p for p in (_norm_path(path), _norm_path(name)) if p)
        try:
            await _dropbox_rpc(flow, "files/create_folder_v2", {"path": f"/{full}", "autorename": False}, space)
        except SetupError as exc:
            if "conflict" not in str(exc):
                raise
        return {"item": {"id": full, "name": name, "path": full}}
    raise SetupError("Das lässt sich für diese Art von Ort nicht anlegen.")


async def _create_site(flow: dict, name: str, alias: str, private: bool) -> dict:
    """Neue Teamwebsite = neue Microsoft-365-Gruppe. Der Administrator wird Besitzer."""
    me = flow.get("_me") or {}
    owner = [f"{GRAPH}/users/{me['id']}"] if me.get("id") else []
    group = await _call(flow, "POST", f"{GRAPH}/groups", json={
        "displayName": name, "mailNickname": _alias(alias or name),
        "description": "Ablage für RIMPERIO-Sicherungen", "groupTypes": ["Unified"],
        "mailEnabled": True, "securityEnabled": False, "visibility": "Private" if private else "Public",
        **({"owners@odata.bind": owner, "members@odata.bind": owner} if owner else {})})
    deadline = time.time() + 180
    while time.time() < deadline:
        await asyncio.sleep(6)
        data = await _call(flow, "GET", f"{GRAPH}/groups/{group['id']}/sites/root?$select=id,displayName,webUrl",
                           allow=(400, 404))
        if data.get("id"):
            return {"id": data["id"], "name": data.get("displayName") or name, "web_url": data.get("webUrl")}
    raise SetupError("Microsoft legt die Website noch an (Gruppe ist da). In ein, zwei Minuten die Websites neu "
                     "laden und sie dort auswählen.")


# =============================================================================
# Abschluss
# =============================================================================
async def finish(flow_id: str, admin: str, *, name: str, place: dict, enabled: bool = True,
                 restrict: bool = True) -> dict:
    flow = get_flow(flow_id, admin)
    _need_ready(flow)
    kind = flow["kind"]
    name = (name or "").strip() or bc.LABELS[kind]
    path = _norm_path(place.get("path") or "")
    opts: Dict[str, Any] = dict(flow.get("_opts") or {})
    if kind == "sharepoint":
        if not (place.get("site_id") and place.get("drive_id")):
            raise SetupError("Bitte Website und Bibliothek wählen.")
        opts.update(site_id=place["site_id"], drive_id=place["drive_id"],
                    label=f"{place.get('site_name') or 'Website'} › {place.get('drive_name') or 'Bibliothek'}",
                    web_url=place.get("web_url") or "")
    elif kind == "onedrive_biz":
        if not place.get("drive_id"):
            raise SetupError("Bitte den Benutzer wählen, in dessen OneDrive gesichert wird.")
        opts.update(drive_id=place["drive_id"], site_id=place.get("site_id") or "",
                    label=f"OneDrive von {place.get('user_name') or 'Benutzer'}", user=place.get("user_name") or "")
    elif kind == "onedrive":
        opts.update(drive_id=(flow.get("home") or {}).get("drive_id"), label=f"OneDrive von {flow.get('_user')}")
        if flow.get("_app"):
            opts.update(app_object_id=flow["_app"]["id"], tenant_id=flow.get("_tenant", ""))
    elif kind == "gdrive":
        folder = place.get("folder_id") or ""
        if not folder:
            raise SetupError("Bitte einen Ordner wählen oder anlegen.")
        where = place.get("drive_name") or ("Meine Ablage" if flow["mode"] == "user" else "")
        opts.update(folder_id=folder, mode=flow["mode"],
                    label="/".join(p for p in (where, place.get("path_label") or "") if p) or "Google Drive")
        if place.get("drive_id"):
            opts["drive_id"] = place["drive_id"]
        path = ""                                                   # Google: es zaehlt die Ordner-ID
    else:
        team = place.get("space") == "team" and flow.get("team")
        opts.update(label=(flow["team"]["name"] + " (Team-Bereich)") if team else f"Dropbox von {flow.get('_user')}")
        if team:
            opts["root_ns"] = str(flow["team"]["root_ns"])
    flow["_place"] = {"name": name, "path": path, "opts": opts, "enabled": enabled, "restrict": restrict,
                      "place": place}
    _step(flow, "place", "ok", opts.get("label", "") + (f" › {path}" if path else ""))
    flow["status"] = "working"
    flow["task"] = asyncio.create_task(_finish_business(flow) if kind in ("sharepoint", "onedrive_biz")
                                       else _finish_simple(flow))
    return public(flow)


async def _remove_old_app(flow: dict, old_opts: dict) -> None:
    old_id = old_opts.get("app_object_id")
    new_id = (flow.get("_app") or {}).get("id")
    if not old_id or old_id == new_id:
        _step(flow, "old", "ok", "keine vorhanden")
        return
    if not flow.get("_admin_token") or old_opts.get("tenant_id") != flow.get("_tenant"):
        _step(flow, "old", "warn", "frühere App liegt in einem anderen Mandanten – dort von Hand löschen")
        return
    try:
        async with httpx.AsyncClient(timeout=20, headers={"Authorization": f"Bearer {flow['_admin_token']}"}) as c:
            await _graph(c, "DELETE", f"/applications/{old_id}")
        _step(flow, "old", "ok", "frühere App gelöscht")
    except GraphError as exc:
        _step(flow, "old", "warn", f"Konnte die frühere App nicht löschen ({exc}).")


async def _finish_business(flow: dict) -> None:
    pl = flow["_place"]
    opts, app = pl["opts"], flow["_app"]
    step = "grant"
    try:
        _step(flow, "grant", "running")
        final = ["Sites.Selected"]
        site = opts.get("site_id")
        if pl["restrict"] and not site:
            d = await _call(flow, "GET", f"{GRAPH}/drives/{opts['drive_id']}?$select=sharePointIds,webUrl")
            ids = d.get("sharePointIds") or {}
            host = urlparse(ids.get("siteUrl") or d.get("webUrl") or "").hostname or ""
            if host and ids.get("siteId") and ids.get("webId"):
                site = opts["site_id"] = f"{host},{ids['siteId']},{ids['webId']}"
        granted = False
        if pl["restrict"] and site:
            try:
                await _call(flow, "POST", f"{GRAPH}/sites/{site}/permissions", json={
                    "roles": ["write"],
                    "grantedToIdentities": [{"application": {"id": app["appId"], "displayName": app["name"]}}]})
                granted = True
                _step(flow, "grant", "ok", "Sites.Selected – Schreibrecht nur auf "
                      + (opts.get("label") or "diesem Ort"))
            except SetupError as exc:
                _step(flow, "grant", "warn", f"Beschränken nicht möglich ({exc}) – stattdessen Files.ReadWrite.All")
        if pl["restrict"] and not site:
            _step(flow, "grant", "warn", "Website des Orts nicht ermittelbar – stattdessen Files.ReadWrite.All")
        if not granted:
            final.append("Files.ReadWrite.All")
            async with httpx.AsyncClient(timeout=30, headers={"Authorization": f"Bearer {flow['_admin_token']}"}) as c:
                await _retry(lambda: _graph(c, "POST", f"/servicePrincipals/{flow['_graph_sp']}/appRoleAssignedTo",
                                            json={"principalId": app["sp"], "resourceId": flow["_graph_sp"],
                                                  "appRoleId": flow["_roles"]["Files.ReadWrite.All"]}))
            if not pl["restrict"]:
                _step(flow, "grant", "ok", "Files.ReadWrite.All – alle Bibliotheken und OneDrives des Mandanten")
        opts["permission"] = "selected" if granted else "tenant"

        step = "cleanup"
        _step(flow, "cleanup", "running")
        problems = []
        async with httpx.AsyncClient(timeout=30, headers={"Authorization": f"Bearer {flow['_admin_token']}"}) as c:
            for role in BROWSE_ROLES:
                aid = (flow.get("_assigned") or {}).get(role)
                if not aid:
                    continue
                try:
                    await _graph(c, "DELETE", f"/servicePrincipals/{flow['_graph_sp']}/appRoleAssignedTo/{aid}")
                except GraphError as exc:
                    problems.append(f"{role}: {exc}")
            try:
                await _graph(c, "PATCH", f"/applications/{app['id']}", json={"requiredResourceAccess": [{
                    "resourceAppId": GRAPH_APP_ID,
                    "resourceAccess": [{"id": flow["_roles"][r], "type": "Role"} for r in final]}]})
            except GraphError as exc:
                problems.append(f"Rechteliste: {exc}")
        if problems:
            _step(flow, "cleanup", "warn", "Bitte im Entra-Portal unter Unternehmensanwendungen → "
                  f"{app['name']} → Berechtigungen entfernen: " + "; ".join(problems))
        else:
            _step(flow, "cleanup", "ok", "übrig: " + ", ".join(final))

        step = "save"
        opts.update(app_object_id=app["id"], secret_expires=app.get("secret_expires", ""))
        await _save_and_test(flow, username=app["appId"], wait=180)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _fail(flow, step, f"Einrichtung abgebrochen ({step}): {exc}")
        logger.warning("Backup-Assistent (%s) fehlgeschlagen bei '%s': %s", flow["kind"], step, exc)
        if not flow.get("_saved"):
            await _abandon(flow)
            flow["_app"] = None


async def _finish_simple(flow: dict) -> None:
    try:
        await _save_and_test(flow, username=flow.get("_user") or "", wait=0)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _fail(flow, "save", f"Speichern nicht möglich: {exc}")
        if not flow.get("_saved"):
            await _abandon(flow)
            flow["_app"] = None


async def _save_and_test(flow: dict, *, username: str, wait: float) -> None:
    from . import backupjobs as bj
    from . import journal, vault
    from .database import async_session
    from .models import BackupTarget

    pl = flow["_place"]
    kind = flow["kind"]
    _step(flow, "save", "running")
    async with async_session() as db:
        t = await db.get(BackupTarget, flow["target_id"]) if flow.get("target_id") else None
        new = t is None
        old_opts = {} if new else dict(t.options or {})
        if new:
            t = BackupTarget()
            db.add(t)
        t.name, t.kind, t.host, t.port, t.share = pl["name"], kind, "", None, ""
        t.path, t.enabled, t.nas_id, t.options = pl["path"], pl["enabled"], None, pl["opts"]
        secret = await vault.put(db, secret_id=t.secret_id, kind="backup_target", name=f"Backup-Ort {pl['name']}",
                                 username=username, password=json.dumps(flow["_blob"]), uri=bc.URIS[kind],
                                 notes=bc.NOTES)
        t.secret_id = secret.id
        await db.commit()
        await db.refresh(t)
        flow["_saved"] = True
        target_id = t.id

        # Testen - bei Microsoft mit Geduld: das Schreibrecht auf den Ort braucht etwas.
        deadline = time.time() + wait
        message, ok = "", False
        while True:
            try:
                store = await bj.store_for(db, t)
                res = await asyncio.wait_for(asyncio.to_thread(store.test), timeout=90)
                ok = bool(res.get("ok"))
                message = res.get("where", "")
                t.last_ok_at, t.last_error, t.free_bytes = datetime.utcnow(), None, res.get("free_bytes")
                break
            except Exception as exc:
                message = str(exc) or exc.__class__.__name__
                if time.time() >= deadline:
                    t.last_error = message[:500]
                    break
                _step(flow, "save", "running", "gespeichert – Microsoft verteilt das Schreibrecht noch, teste erneut …")
                await asyncio.sleep(10)
        await db.commit()
        public_t = bj.public_target(t, secret)
    if ok:
        _step(flow, "save", "ok", f"Schreiben, Lesen, Löschen ok: {message}")
    else:
        _step(flow, "save", "warn", f"gespeichert, Test noch nicht ok: {message}. Später unter „Testen“ erneut prüfen.")
    if any(s["id"] == "old" for s in flow["steps"]):
        await _remove_old_app(flow, old_opts)
    flow["status"] = "done"
    flow["result"] = {"target": public_t, "test_ok": ok, "message": message}
    if new:
        journal.fire(category="backup", event="backup.target.created", actor=flow["admin"],
                     message=f"Backup-Ort „{pl['name']}“ ({bc.LABELS[kind]}) per Assistent angelegt.")
    logger.warning("Backup-Ort %s (%s) per Assistent eingerichtet von %s", target_id, kind, flow["admin"])
