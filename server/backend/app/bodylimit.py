# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Obergrenze fuer den Rumpf jeder Anfrage
# ==============================================================================
"""FastAPI liest den Rumpf ganz ein, BEVOR es die Anmeldung prueft. Ohne Grenze
genuegt darum eine einzige grosse Anfrage ohne Konto, um den Speicher zu fuellen.

Wege, die ihren Rumpf stueckweise lesen und selbst begrenzen (Sicherungen, Apps),
stehen in ``STREAMED``.
"""

import re

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

MIB = 1024 * 1024
# Groesste gewoehnliche Lieferung: weitergeleitete NAS-Antworten der Agents
# (32 MB, als base64 im JSON). Derselbe Wert steht in frontend/nginx.conf.
DEFAULT_LIMIT = 64 * MIB
AUTH_LIMIT = 1 * MIB
# Sicherung hochladen: 1,5 GB (routes/backup.py) plus Rahmen des Formulars.
BACKUP_LIMIT = 1537 * MIB

STREAMED = re.compile(
    r"/api/backup-upload/[^/]+"
    r"|/api/mdm/android/backup/files/[^/]+"
    r"|/api/mdm/android/media/files/[^/]+"
    r"|/api/mdm/android/data/[^/]+/content"
    r"|/api/mdm/apps/upload"
    r"|/api/mdm/android-agent/upload")


def limit_for(path: str):
    """Hoechstens so viele Bytes - None: der Weg begrenzt selbst."""
    path = path.rstrip("/")
    if STREAMED.fullmatch(path):
        return None
    if path == "/api/backup/upload":
        return BACKUP_LIMIT
    if path.startswith("/api/auth/"):
        return AUTH_LIMIT
    return DEFAULT_LIMIT


class BodyLimitMiddleware:
    """Reines ASGI: zaehlt mit, statt den Rumpf selbst zu sammeln."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        limit = limit_for(scope["path"]) if scope["type"] == "http" else None
        if limit is None:
            await self.app(scope, receive, send)
            return
        announced = dict(scope["headers"]).get(b"content-length", b"")
        if announced.isdigit() and int(announced) > limit:
            await JSONResponse({"detail": "Die Anfrage ist zu groß."}, status_code=413)(scope, receive, send)
            return
        seen = 0

        async def counted():
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body") or b"")
                if seen > limit:
                    raise HTTPException(status_code=413, detail="Die Anfrage ist zu groß.")
            return message

        await self.app(scope, counted, send)
