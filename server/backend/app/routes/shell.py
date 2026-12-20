# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Endpunkte fuer das Terminal im Browser (SSH als normaler
#               Benutzer), SSH-Haertung und zweiter Faktor fuer sudo
# ==============================================================================
"""
Das Terminal haengt an einem WebSocket - anders geht es nicht: eine Shell
schickt jederzeit von sich aus Ausgabe, und der Browser jederzeit Tasten.

Zur Anmeldung: ein WebSocket kann keinen `Authorization`-Kopf mitschicken. Der
Token kommt deshalb als Abfrageparameter, und er wird hier von Hand geprueft -
dieselbe Pruefung wie bei jedem anderen Endpunkt, nur eben nicht ueber die
uebliche Abhaengigkeit.

Das Protokoll auf der Leitung ist bewusst einfach:

    Browser -> Server:  {"type": "input",  "data": "ls -l\\r"}
                        {"type": "resize", "rows": 40, "cols": 120}
                        {"type": "ping"}
    Server -> Browser:  {"type": "output", "data": "..."}
                        {"type": "ready",  "session": "..."}
                        {"type": "error",  "message": "..."}
                        {"type": "closed", "reason": "..."}

Dazu die Einstellungen des Terminals (seit 0.48): SSH-Haertung des Servers
(Passwort-Anmeldung und root-Login aus, mit Probe vorher und nachher) und ein
zweiter Faktor fuer sudo (TOTP ueber pam_oath). Alles laeuft ueber den
Host-Helfer; das Backend selbst darf am Server nichts davon aendern.
"""

import asyncio
import base64
import io
import json
import logging

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .. import hostterm, journal, shell
from ..auth import admin_from_token, get_current_admin
from ..limiter import client_ip as real_client_ip

logger = logging.getLogger("rimperio.routes.shell")

router = APIRouter(prefix="/api/shell", tags=["Terminal"])


@router.get("/status")
async def status(_=Depends(get_current_admin)):
    """Gibt es das Terminal auf diesem Server — und was ist gerade offen?"""
    info = await shell.availability()
    info["sessions"] = shell.sessions()
    return info


class HardenRequest(BaseModel):
    mode: str = Field(pattern="^(strict|default)$")
    confirm: bool = False


class CodeRequest(BaseModel):
    code: str = Field(pattern="^[0-9]{6}$")


def _qr(uri: str) -> str:
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=8, border=4)
    qr.add_data(uri)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


async def _terminal_status() -> dict:
    info = await hostterm.status(force=True)
    return {"available": bool(info.get("available")), **hostterm.public_status(info)}


@router.get("/ssh")
async def ssh_status(_=Depends(get_current_admin)):
    """Terminal-Konto, SSH-Einstellungen und zweiter Faktor des Servers."""
    return await _terminal_status()


@router.post("/ssh/harden")
async def ssh_harden(data: HardenRequest, request: Request, admin=Depends(get_current_admin)):
    """SSH härten (nur Schlüssel/Zertifikate, kein root-Login) oder zurücknehmen.

    Vorher und nachher meldet sich das Backend mit einem neuen Zertifikat an;
    klappt das danach nicht, wird die Änderung sofort zurückgenommen.
    """
    try:
        await hostterm.harden(data.mode, admin.username, confirm=data.confirm)
    except hostterm.TerminalError as exc:
        journal.fire(category="shell", event="ssh.harden.failed", level="warning",
                     actor=admin.username, source_ip=real_client_ip(request),
                     message=f"SSH-Härtung ({data.mode}) nicht übernommen: {exc}")
        raise HTTPException(status_code=409, detail=str(exc))
    text = ("SSH gehärtet: keine Passwort-Anmeldung, kein root-Login."
            if data.mode == "strict" else "SSH-Härtung von RIMPERIO zurückgenommen.")
    journal.fire(category="shell", event=f"ssh.harden.{data.mode}", level="warning",
                 actor=admin.username, source_ip=real_client_ip(request), message=text)
    return await _terminal_status()


@router.post("/totp/setup")
async def totp_setup(request: Request, admin=Depends(get_current_admin)):
    """Neuen Schlüssel für den zweiten Faktor anlegen (aktiv erst nach confirm)."""
    try:
        result = await hostterm.totp_setup()
    except hostterm.TerminalError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    journal.fire(category="shell", event="sudo.totp.setup", actor=admin.username,
                 source_ip=real_client_ip(request),
                 message=f"Zweiter Faktor für sudo ({result.get('user')}) wird eingerichtet.")
    uri = result.get("uri") or ""
    return {"user": result.get("user"), "secret": result.get("secret"), "uri": uri,
            "qr": _qr(uri) if uri else ""}


@router.post("/totp/confirm")
async def totp_confirm(data: CodeRequest, request: Request, admin=Depends(get_current_admin)):
    """Mit einem Code aus der App bestätigen - erst dann fragt sudo danach."""
    try:
        await hostterm.totp_set(True, data.code)
    except hostterm.TerminalError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    journal.fire(category="shell", event="sudo.totp.enabled", level="warning",
                 actor=admin.username, source_ip=real_client_ip(request),
                 message="Zweiter Faktor für sudo eingeschaltet.")
    return await _terminal_status()


@router.post("/totp/disable")
async def totp_disable(data: CodeRequest, request: Request, admin=Depends(get_current_admin)):
    """Abschalten - nur mit einem gültigen Code (sonst könnte das Backend es selbst)."""
    try:
        await hostterm.totp_set(False, data.code)
    except hostterm.TerminalError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    journal.fire(category="shell", event="sudo.totp.disabled", level="warning",
                 actor=admin.username, source_ip=real_client_ip(request),
                 message="Zweiter Faktor für sudo abgeschaltet.")
    return await _terminal_status()


@router.delete("/sessions/{session_id}")
async def close(session_id: str, admin=Depends(get_current_admin)):
    """Beendet eine offene Sitzung (auch die von jemand anderem)."""
    if not shell.close_session(session_id, reason=f"von {admin.username} geschlossen"):
        raise HTTPException(status_code=404, detail="Diese Sitzung gibt es nicht (mehr).")
    return {"closed": True, "session": session_id}


@router.websocket("/ws")
async def terminal(websocket: WebSocket,
                   token: str = Query(..., description="Ticket aus /api/auth/ticket (Zweck: shell)"),
                   rows: int = Query(24, ge=4, le=300),
                   cols: int = Query(80, ge=20, le=500)):
    """Öffnet eine Shell auf dem Server (SSH als Terminal-Konto) für den Browser."""
    user = await admin_from_token(token, purpose="shell")
    if not user:
        # 1008 = "policy violation". Die Verbindung wird angenommen und sofort
        # wieder geschlossen, damit der Browser einen sauberen Grund bekommt.
        await websocket.accept()
        await websocket.send_json({"type": "error",
                                   "message": "Nicht angemeldet oder keine Administratorrechte."})
        await websocket.close(code=1008)
        return

    availability = await shell.availability()
    if not availability["available"]:
        await websocket.accept()
        await websocket.send_json({"type": "error", "message": availability["reason"]})
        await websocket.close(code=1008)
        return

    await websocket.accept()

    try:
        session = await shell.open_session(user.username, rows=rows, cols=cols,
                                           source_ip=real_client_ip(websocket))
    except (PermissionError, RuntimeError) as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
        await websocket.close(code=1011)
        return

    await websocket.send_json({
        "type": "ready",
        "session": session.id,
        "user": user.username,
        "account": session.account,
        "warning": availability.get("warning") or "Die Sitzung wird protokolliert.",
    })

    async def pump_output() -> None:
        """Alles, was die Shell ausgibt, an den Browser weiterreichen."""
        try:
            async for chunk in shell.read_stream(session.id):
                await websocket.send_json({"type": "output", "data": chunk})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            # Die Shell ist weg - der Browser soll das erfahren und nicht
            # stumm vor einem toten Terminal sitzen.
            try:
                await websocket.send_json({"type": "closed", "reason": "Die Shell wurde beendet."})
                await websocket.close()
            except (WebSocketDisconnect, RuntimeError):
                pass

    output_task = asyncio.create_task(pump_output())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                # Nachsichtig: reiner Text gilt als Eingabe.
                shell.write(session.id, raw)
                continue

            kind = message.get("type")
            if kind == "input":
                if not shell.write(session.id, message.get("data", "")):
                    break
            elif kind == "resize":
                shell.resize(session.id, message.get("rows", 24), message.get("cols", 80))
            elif kind == "ping":
                await websocket.send_json({"type": "pong"})
            elif kind == "close":
                break
    except WebSocketDisconnect:
        logger.info("Terminal-Verbindung von %s getrennt", user.username)
    except Exception as exc:                                        # defensiv
        logger.warning("Terminal-Sitzung %s abgebrochen: %s", session.id, exc)
    finally:
        output_task.cancel()
        shell.close_session(session.id, reason="Verbindung beendet")
