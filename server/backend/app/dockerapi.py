# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.30.19.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Docker lesen (und starten/stoppen) ueber den Socket Proxy
# ==============================================================================
"""
Docker, so wie das Backend es seit 0.46 sieht: ueber den Docker Socket Proxy
(Dienst ``docker-proxy``), nie ueber den Socket selbst.

Der Proxy laesst nur lesen zu - Container, Images, Protokolle, Version - und
dazu ``start``, ``stop`` und ``restart`` eines vorhandenen Containers. Kein
``create``, kein ``exec``, kein Herauskopieren von Dateien
(server/docker-proxy/haproxy.cfg.template). Alles, was mehr braucht (ein
Image holen, einen Container neu erzeugen), laeuft ueber den Host-Helfer
(app/hostd.py) mit festen Aktionen.

``ps()`` liefert Zeilen im Format von ``docker ps --format '{{json .}}'``,
damit die Aufrufer gleich bleiben konnten.
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger("rimperio.dockerapi")

DOCKER_HOST = os.getenv("DOCKER_HOST", "tcp://docker-proxy:2375")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_avail_cache: Dict[str, float] = {}


def _base_url() -> str:
    host = DOCKER_HOST
    if host.startswith("tcp://"):
        return "http://" + host[len("tcp://"):]
    return host


def _client(timeout: float = 20.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=_base_url(), timeout=timeout)


class DockerError(RuntimeError):
    """Docker (bzw. der Proxy) hat abgelehnt oder ist nicht erreichbar."""


async def available(max_age: float = 30.0) -> bool:
    """Ist Docker ueber den Proxy erreichbar? Kurz zwischengespeichert."""
    now = time.monotonic()
    stamp = _avail_cache.get("ok")
    if stamp is not None and now - stamp < max_age:
        return True
    try:
        async with _client(timeout=4.0) as client:
            response = await client.get("/_ping")
        if response.status_code == 200:
            _avail_cache["ok"] = now
            return True
    except httpx.HTTPError:
        pass
    _avail_cache.pop("ok", None)
    return False


async def _get(path: str, params: Optional[dict] = None, timeout: float = 20.0) -> httpx.Response:
    try:
        async with _client(timeout=timeout) as client:
            response = await client.get(path, params=params)
    except httpx.HTTPError as exc:
        raise DockerError(f"Docker nicht erreichbar: {exc}") from exc
    if response.status_code == 404:
        raise DockerError("nicht gefunden")
    if response.status_code >= 400:
        raise DockerError(f"Docker antwortet mit HTTP {response.status_code}")
    return response


def _status_text(container: dict) -> str:
    """Status wie bei `docker ps` - die API liefert ihn schon als Text."""
    return container.get("Status") or container.get("State") or ""


async def ps(all_containers: bool = True) -> List[dict]:
    """Alle Container im Format von `docker ps --format '{{json .}}'`."""
    response = await _get("/containers/json", params={"all": "1" if all_containers else "0"})
    rows = []
    for c in response.json() or []:
        names = ",".join(n.lstrip("/") for n in (c.get("Names") or []))
        labels = c.get("Labels") or {}
        ports = ", ".join(
            (f"{p.get('IP', '')}:{p['PublicPort']}->" if p.get("PublicPort") else "")
            + f"{p.get('PrivatePort')}/{p.get('Type')}"
            for p in (c.get("Ports") or []) if p.get("PrivatePort"))
        created = c.get("Created")
        rows.append({
            "ID": c.get("Id", ""),
            "Names": names,
            "Image": c.get("Image", ""),
            "State": c.get("State", ""),
            "Status": _status_text(c),
            "Labels": ",".join(f"{k}={v}" for k, v in labels.items()),
            "LabelMap": labels,
            "CreatedAt": (datetime.fromtimestamp(created, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S +0000 UTC")
                          if isinstance(created, (int, float)) else ""),
            "Ports": ports,
        })
    return rows


async def image_inspect(image: str) -> dict:
    """``docker image inspect`` eines lokalen Images - leer, wenn es fehlt."""
    try:
        data = (await _get(f"/images/{image}/json")).json()
    except (DockerError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


async def image_digests(image: str) -> List[str]:
    """Welche Abdruecke traegt das lokal vorhandene Image?

    RepoDigests (nur der Abdruck hinter '@') und - beim containerd-Image-Speicher -
    der Abdruck, unter dem Docker es fuehrt (Descriptor; aeltere Docker kennen ihn nicht).
    """
    data = await image_inspect(image)
    digests = [str(e).split("@", 1)[-1] for e in (data.get("RepoDigests") or []) if "@" in str(e)]
    descriptor = str((data.get("Descriptor") or {}).get("digest") or (data.get("Descriptor") or {}).get("Digest") or "")
    if descriptor.startswith("sha256:") and descriptor not in digests:
        digests.append(descriptor)
    return digests


async def disk_usage() -> dict:
    """``docker system df``: Images, Build-Cache, Volumes und Container in Bytes."""
    # Feste API-Version: ab 1.52 (Docker 29) sieht die Antwort anders aus.
    # Aelteres Docker kennt 1.44 nicht - dort passt die Vorgabe.
    try:
        response = await _get("/v1.44/system/df", timeout=180.0)
    except DockerError:
        response = await _get("/system/df", timeout=180.0)
    try:
        data = response.json()
    except ValueError as exc:
        raise DockerError("Docker antwortet unlesbar.") from exc
    images = data.get("Images") or []
    volumes = [{"name": str(v.get("Name") or ""),
                "bytes": max(0, int((v.get("UsageData") or {}).get("Size") or 0)),
                "unused": (v.get("UsageData") or {}).get("RefCount") == 0}
               for v in (data.get("Volumes") or [])]
    return {
        "images_bytes": int(data.get("LayersSize") or 0),
        "images_count": len(images),
        "images_unused": sum(1 for i in images if i.get("Containers") == 0),
        "cache_bytes": sum(int(c.get("Size") or 0) for c in (data.get("BuildCache") or [])
                           if not c.get("Shared")),
        "containers_bytes": sum(int(c.get("SizeRw") or 0) for c in (data.get("Containers") or [])),
        "volumes_bytes": sum(v["bytes"] for v in volumes),
        "volumes": sorted(volumes, key=lambda v: v["bytes"], reverse=True)[:15],
    }


async def version() -> str:
    try:
        return str((await _get("/version", timeout=6.0)).json().get("Version") or "")
    except (DockerError, ValueError):
        return ""


def _demux(raw: bytes) -> str:
    """Docker-Protokollstrom (8-Byte-Kopf je Block) in Text - ohne TTY."""
    out = bytearray()
    i = 0
    while i + 8 <= len(raw) and raw[i] in (0, 1, 2) and raw[i + 1:i + 4] == b"\x00\x00\x00":
        size = int.from_bytes(raw[i + 4:i + 8], "big")
        out += raw[i + 8:i + 8 + size]
        i += 8 + size
    if i == 0:
        return raw.decode("utf-8", "replace")       # TTY-Container: kein Kopf
    return out.decode("utf-8", "replace")


async def logs(name: str, tail: int = 200) -> str:
    if not _NAME.match(name or ""):
        raise DockerError("Unzulässiger Containername.")
    tail = max(10, min(int(tail), 2000))
    response = await _get(f"/containers/{name}/logs",
                          params={"stdout": "1", "stderr": "1", "tail": str(tail)}, timeout=30.0)
    return _demux(response.content)


async def startup_logs(name: str, seconds: int = 30) -> str:
    """Protokoll der ersten Sekunden nach dem letzten Start des Containers."""
    if not _NAME.match(name or ""):
        raise DockerError("Unzulässiger Containername.")
    try:
        state = (await _get(f"/containers/{name}/json")).json().get("State") or {}
        # Docker liefert Nanosekunden - auf ganze Sekunden gekuerzt.
        started = datetime.strptime(str(state.get("StartedAt") or "")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError as exc:
        raise DockerError("Startzeit nicht lesbar.") from exc
    since = int(started.replace(tzinfo=timezone.utc).timestamp())
    if since <= 0:
        raise DockerError("Der Container lief noch nie.")
    response = await _get(f"/containers/{name}/logs", timeout=30.0,
                          params={"stdout": "1", "stderr": "1", "since": str(since),
                                  "until": str(since + seconds)})
    return _demux(response.content)


async def lifecycle(name: str, action: str) -> None:
    """start / stop / restart - mehr laesst der Proxy ohnehin nicht zu."""
    if action not in ("start", "stop", "restart"):
        raise DockerError(f"Unbekannte Aktion '{action}'.")
    if not _NAME.match(name or ""):
        raise DockerError("Unzulässiger Containername.")
    try:
        async with _client(timeout=120.0) as client:
            response = await client.post(f"/containers/{name}/{action}")
    except httpx.HTTPError as exc:
        raise DockerError(f"Docker nicht erreichbar: {exc}") from exc
    if response.status_code not in (204, 304):
        detail = ""
        try:
            detail = (response.json() or {}).get("message", "")
        except ValueError:
            pass
        raise DockerError(f"'{action}' fehlgeschlagen (HTTP {response.status_code}) {detail}".strip())
