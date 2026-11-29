# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Paketquelle fuer das Synology-Paketzentrum.
#
# In DSM: Paket-Zentrum -> Einstellungen -> Paketquellen -> Hinzufuegen,
# Ort = https://<RIMPERIO>/api/dsm/packages. Danach findet DSM neue Versionen
# des Pakets "RIMPERIO Agent" selbst, und "Automatisch aktualisieren" greift.
#
# Ohne Anmeldung erreichbar (DSM kann sich nicht anmelden). Ausgeliefert wird nur,
# was ohnehin oeffentlich ist: das Agent-Programm aus dem GitHub-Release, die
# Paketskripte und die Server-Adresse - keine Einladung, kein Geheimnis.
# ==============================================================================

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import dsmpackage, public_url
from ..limiter import limiter

router = APIRouter(prefix="/api/dsm/packages", tags=["DSM-Paketquelle"])


def _base(request: Request) -> str:
    return public_url.base_url(request).rstrip("/")


@router.api_route("", methods=["GET", "POST"])
@limiter.limit("60/minute")
async def catalog(request: Request) -> JSONResponse:
    """Liste der Pakete, so wie DSM sie von einer Paketquelle erwartet."""
    base = _base(request)
    spk = await dsmpackage.source_spk(base)
    return JSONResponse(dsmpackage.source_catalog(spk, base), headers={"Cache-Control": "no-store"})


@router.get("/icon_{size}.png")
async def icon(size: int) -> Response:
    data = dsmpackage.icon(size) if size in (72, 256) else None
    if not data:
        raise HTTPException(status_code=404, detail="Kein Symbol.")
    return Response(content=data, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{filename}")
@limiter.limit("20/minute")
async def download(filename: str, request: Request) -> Response:
    spk = await dsmpackage.source_spk(_base(request))
    if filename != spk["filename"]:
        raise HTTPException(status_code=404, detail="Dieses Paket gibt es nicht (mehr) – Paketliste neu laden.")
    return Response(content=spk["data"], media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{spk["filename"]}"',
                             "Content-MD5-Hex": str(spk["md5"]), "Cache-Control": "no-store"})
