# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.10.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Entsperr-Seite, solange das Backend nicht starten
#               kann, weil OpenBao versiegelt ist (kurzlebige Datenbank-Konten
#               kommen aus OpenBao). Ein kleiner Zwischenserver auf dem Port
#               des Backends nimmt nur den Wiederherstellungsschluessel an.
# ==============================================================================
"""
Mit ``RIMPERIO_DB_SOURCE=openbao`` wartet der Start in ``dbcreds.prepare()``
auf ein Datenbank-Konto. Ist OpenBao versiegelt und der Host kann es nicht
allein entsperren (TPM getauscht, PCR geaendert), kaeme ohne diese Seite nur
die Konsole in Frage.

Uvicorn bindet seinen Port erst nach dem Start (Lifespan). Bis dahin laeuft
hier ein eigener kleiner Server auf demselben Port. Er kennt genau:

- ``GET /api/health``  -> 503 ``{"status": "sealed"}``
- ``GET /api/sealed``  -> Zustand (versiegelt, wie viele Teile noetig)
- ``POST /api/sealed/unseal`` ``{"keys": [...]}`` -> Host-Helfer ``bao.unseal``

Eine Anmeldung gibt es hier nicht (ohne Datenbank keine Konten): die Teile
selbst sind der Ausweis. Der Host-Helfer prueft ihre Kennung, bevor OpenBao
einen Versuch zaehlt - fremde oder vertippte Teile stoeren ein laufendes
Entsperren nicht. Dazu hoechstens 10 Versuche je Minute und Absender.
"""

import asyncio
import contextlib
import logging
import os
import time
from collections import defaultdict, deque
from typing import Optional

from . import hostd

logger = logging.getLogger(__name__)

PORT = int(os.getenv("RIMPERIO_BACKEND_PORT", "8000") or 8000)
HOST = os.getenv("RIMPERIO_BACKEND_HOST", "0.0.0.0")
LIMIT_PER_MIN = 10

_state = {"server": None, "task": None, "unsealed": False}
# Weckt dbcreds.prepare() gleich nach dem Entsperren (statt bis zu 30 s).
wake = asyncio.Event()
_tries: "defaultdict[str, deque]" = defaultdict(deque)


def _allowed(who: str) -> bool:
    now = time.monotonic()
    q = _tries[who]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= LIMIT_PER_MIN:
        return False
    q.append(now)
    return True


def build_app():
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    msg = ("OpenBao ist versiegelt – RIMPERIO startet, sobald es mit dem Wiederherstellungsschlüssel "
           "entsperrt ist.")

    @app.get("/api/health")
    async def health():
        return JSONResponse({"status": "sealed", "detail": msg}, status_code=503)

    @app.get("/api/sealed")
    async def status():
        out = {"sealed": True, "detail": msg, "threshold": 1, "unsealed": _state["unsealed"]}
        try:
            st = await hostd.call("bao.status", timeout=15.0) or {}
            rec = st.get("recovery") or {}
            out.update(sealed=st.get("sealed") is not False and not _state["unsealed"],
                       threshold=rec.get("threshold") or 1, configured=bool(rec.get("configured")),
                       last_unseal=(st.get("seal") or {}).get("last_unseal"))
        except hostd.HostdError as exc:
            out["error"] = f"Host-Helfer: {exc}"
        return out

    @app.post("/api/sealed/unseal")
    async def unseal(request: Request):
        who = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or \
            (request.client.host if request.client else "?")
        if not _allowed(who):
            return JSONResponse({"detail": "Zu viele Versuche – bitte eine Minute warten."}, status_code=429)
        try:
            body = await request.json()
        except Exception:                                           # defensiv: kaputter Körper
            body = {}
        keys = body.get("keys") if isinstance(body, dict) else None
        if not isinstance(keys, list) or not 1 <= len(keys) <= 5 or \
                not all(isinstance(k, str) and 0 < len(k.strip()) <= 200 for k in keys):
            return JSONResponse({"detail": "keys: 1 bis 5 Teile als Text erwartet"}, status_code=422)
        try:
            res = await hostd.call("bao.unseal", timeout=70.0, keys=[k.strip() for k in keys]) or {}
        except hostd.HostdError as exc:
            logger.warning("Entsperr-Seite: nicht entsperrt (%s) - von %s", exc, who)
            return JSONResponse({"detail": str(exc)}, status_code=422)
        _state["unsealed"] = not res.get("sealed")
        if _state["unsealed"]:
            wake.set()
        logger.warning("Entsperr-Seite: OpenBao mit dem Wiederherstellungsschlüssel entsperrt (von %s).", who)
        return {"sealed": bool(res.get("sealed")), "rebound": bool(res.get("rebound")),
                "detail": "Entsperrt – RIMPERIO startet jetzt, das dauert etwa eine Minute."}

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def other(path: str):
        return JSONResponse({"detail": msg, "sealed": True}, status_code=503)

    return app


def running() -> bool:
    return _state["server"] is not None


async def start() -> None:
    """Zwischenserver starten (einmal). Scheitert das Binden, bleibt es beim
    Warten - die Konsole geht immer."""
    if running():
        return
    import uvicorn
    config = uvicorn.Config(build_app(), host=HOST, port=PORT, lifespan="off", log_level="warning",
                            access_log=False, proxy_headers=True, forwarded_allow_ips="*")
    server = uvicorn.Server(config)
    # Die Signale gehoeren dem eigentlichen Server (der gerade startet).
    server.capture_signals = contextlib.nullcontext  # type: ignore[method-assign]
    _state["server"] = server
    _state["task"] = asyncio.get_running_loop().create_task(server.serve())
    for _ in range(50):
        if server.started or _state["task"].done():
            break
        await asyncio.sleep(0.1)
    if _state["task"].done():
        logger.warning("Entsperr-Seite nicht gestartet: %s", _state["task"].exception())
        _state["server"] = _state["task"] = None
        return
    logger.warning("OpenBao versiegelt: Entsperr-Seite auf Port %s (bis RIMPERIO startet).", PORT)


async def stop() -> None:
    """Vor dem eigentlichen Start: Port wieder frei machen."""
    server: Optional[object] = _state["server"]
    task = _state["task"]
    if server is None:
        return
    server.should_exit = True                                       # type: ignore[attr-defined]
    try:
        await asyncio.wait_for(task, timeout=15)
    except Exception as exc:                                        # defensiv: haengt -> abbrechen
        logger.warning("Entsperr-Seite hielt nicht an (%s) - abgebrochen.", exc)
        task.cancel()
    _state["server"] = _state["task"] = None
    logger.warning("Entsperr-Seite beendet - RIMPERIO startet.")
