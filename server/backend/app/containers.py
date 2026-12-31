# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Container: wer gehoert wem, und was ist zu aktualisieren
# ==============================================================================
"""
Die Container dieses Servers - und die eine Frage, die dabei wirklich zaehlt:
**wie aktualisiert man das Ding?**

Darauf gibt es genau zwei Antworten, und jeder Container hier gehoert in eine
der beiden Schubladen:

* ``source``  - **RIMPERIO-eigen.** Der Container wird aus diesem Quellcode
  gebaut (``rimperio-app-backend``, ``-frontend``, ``-syslog``). Es gibt kein
  fertiges Image irgendwo, also auch nichts zu ziehen. Aktualisiert wird er
  ueber *RIMPERIO-Server -> Updates*: neuer Stand von GitHub, Container neu bauen.

* ``image``   - **Fremd.** PostgreSQL, Caddy, n8n, Portainer, Open WebUI,
  Postfix. Ganz normale Images aus einer Registry, die regelmaessig
  ein Update bekommen wie ueberall sonst auch. Aktualisiert wird hier, auf
  dieser Seite: neueres Image holen, Container neu erzeugen.

Frueher hiessen alle Container ``rimperio-*``, und damit sah es so aus, als
gehoerte PostgreSQL irgendwie zu RIMPERIO. Tut es nicht. Deshalb tragen sie
jetzt ``rimperio-app-*`` bzw. ``rimperio-ext-*`` und zusaetzlich Labels
(``de.rimperio.origin``, ``de.rimperio.update``), an denen dieses Modul sich
orientiert. Ein Container ohne Labels - etwa aus einer aelteren Installation -
wird ueber eine Namensliste zugeordnet, damit auch der alte Bestand richtig
einsortiert erscheint.

**Update-Pruefung ohne fremde Hilfe.** Dieses Modul fragt die Registry direkt:
es holt den Abdruck (Digest), den die Registry fuer den benutzten Tag fuehrt,
und vergleicht ihn mit dem Abdruck des lokal vorhandenen Images. Kein
Herunterladen, kein Austauschen - nur nachsehen. Damit braucht es fuer die
Frage "steht ein Update an?" keinen Zusatzdienst.

**Versionen statt Abdruecken.** Ein Abdruck sagt "es gibt etwas Neues",
aber nicht was. Deshalb fragt die Pruefung zusaetzlich, welche Version
laeuft (bei Open WebUI und Portainer der Dienst selbst, sonst das Label
``org.opencontainers.image.version``) und welche zuletzt erschienen ist
(GitHub-Releases der Quelle, samt Notizen) - so wie Open WebUI es in seiner
eigenen Oberflaeche anzeigt.

**Von selbst aktualisiert dieses Modul nichts.** Eingespielt wird auf Klick
oder vom Autopiloten (app/selfupdate.py), und jedes Einspielen landet im
Systemtagebuch. Ein Klick startet einen Auftrag im Hintergrund
(``start_update``): Sicherung, Image holen, Container neu erzeugen. Das Image
von Open WebUI ist mehrere GB gross - darauf soll weder der Browser noch die
App warten muessen.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from . import dockerapi, hostd, live

logger = logging.getLogger("rimperio.containers")

# Wie lange das Ergebnis einer Registry-Abfrage gilt. Registries moegen es
# nicht, im Minutentakt gefragt zu werden - und die Antwort aendert sich selten.
_CHECK_TTL = 3600.0
# Nur die Antwort der Registry (Abdruck des Tags) - der lokale Stand wird
# bei jeder Pruefung frisch gelesen.
_check_cache: Dict[str, Tuple[float, dict]] = {}

# Zuordnung fuer Container ohne Labels (Installationen vor dieser Fassung).
LEGACY_MAP: Dict[str, dict] = {
    "rimperio-backend":    {"origin": "rimperio", "update": "source", "component": "backend"},
    "rimperio-frontend":   {"origin": "rimperio", "update": "source", "component": "frontend"},
    "rimperio-syslog":     {"origin": "rimperio", "update": "source", "component": "syslog"},
    "rimperio-postgres":   {"origin": "upstream", "update": "image", "component": "postgres"},
    "rimperio-caddy":      {"origin": "upstream", "update": "image", "component": "caddy"},
    "rimperio-n8n":        {"origin": "upstream", "update": "image", "component": "n8n"},
    "rimperio-portainer":  {"origin": "upstream", "update": "image", "component": "portainer"},
    "rimperio-postfix":    {"origin": "upstream", "update": "image", "component": "postfix"},
    "rimperio-watchtower": {"origin": "upstream", "update": "image", "component": "watchtower"},
}

# Klartext fuer die Oberflaeche.
ROLE_HINTS: Dict[str, str] = {
    "backend": "API, Oberflächen-Logik, Patchmanagement, Terminal",
    "frontend": "Die Weboberfläche",
    "syslog": "Nimmt Syslog auf Port 514 entgegen (UDP und TCP)",
    "postgres": "Datenbank — hier liegen alle Logs",
    "caddy": "Reverse Proxy und TLS-Zertifikate",
    "n8n": "Automatisierung: Workflows, Benachrichtigungen",
    "portainer": "Container-Oberfläche im Browser",
    "postfix": "Mailversand",
    "docker-proxy": "Docker nur lesend (plus Start/Stopp) für das Backend",
    "openwebui": "KI-Oberfläche, auch für lokale Modelle",
    "tugtainer": "Abgelöst durch den Autopiloten — kann entfernt werden",
    "watchtower": "Abgelöst durch den Autopiloten — kann entfernt werden",
}

# Welcher Compose-Dienst gehoert zu welchem Container? Fuer `docker compose`.
SERVICE_BY_COMPONENT: Dict[str, str] = {
    "backend": "backend", "frontend": "frontend", "syslog": "syslog",
    "postgres": "postgres", "caddy": "caddy", "n8n": "n8n",
    "portainer": "portainer", "postfix": "postfix",
    "openwebui": "openwebui", "guacd": "guacd",
    "docker-proxy": "docker-proxy",
}

# Deren Compose-Einstellungen lassen sich ueber app/container_config.py anpassen:
# nur fremde Dienste, nie die aus dem Quellcode gebauten.
CONFIGURABLE = ("postgres", "caddy", "n8n", "portainer", "postfix", "openwebui", "guacd")

# Diese Dienste liegen hinter einem Compose-Profil - ohne `--profile` tut sich
# nichts.
PROFILED = {"portainer", "postfix", "n8n", "openwebui", "tugtainer", "watchtower"}

# Offizielle Images, die ihre Version in einer Umgebungsvariable tragen - das
# OCI-Label fehlt dort, und ohne das stuende "Version unbekannt" da.
ENV_VERSIONS: Dict[str, str] = {"postgres": "PG_VERSION", "caddy": "CADDY_VERSION"}

# Images ohne eigene Versionsnummer ("nightly"), die aber die Version ihres
# Unterbaus nennen: Anzeigename und Variable. Nur Zusatzangabe - mit den Releases
# der Quelle ist sie nicht vergleichbar.
BASE_VERSIONS: Dict[str, Tuple[str, str]] = {"docker-proxy": ("HAProxy", "HAPROXY_VERSION")}

# Dienste, die ihre Version nur beim Start ins Protokoll schreiben - das Image
# von guacd traegt weder Label noch Variable.
LOG_VERSIONS: Dict[str, "re.Pattern[str]"] = {
    "guacd": re.compile(r"\(guacd\) version (\d+(?:\.\d+)+)"),
}

# Wo der Dienst selbst sagt, welche Version laeuft (im Netz des Stacks).
# Das Image-Label hilft bei mitlaufenden Tags wie Open WebUI ":main" nicht -
# dort steht nur "main".
VERSION_PROBES: Dict[str, Tuple[str, str]] = {
    "openwebui": ("http://openwebui:8080/api/version", "version"),
    "portainer": ("http://portainer:9000/api/status", "Version"),
}

# GitHub-Repository der Quelle, falls das Image es nicht selbst verraet.
KNOWN_REPOS: Dict[str, str] = {
    "openwebui": "open-webui/open-webui",
    "portainer": "portainer/portainer",
    "n8n": "n8n-io/n8n",
    "caddy": "caddyserver/caddy",
}

# Tags, die immer der neuesten Version folgen. Nur dann ist "neueste Version
# bei GitHub" auch die, die ein Update bringen wuerde. Bei ":lts" oder ":16"
# waere der Vergleich irrefuehrend.
TRACKING_TAGS = {"latest", "main", "stable", "release", "ollama", "cuda"}


# =============================================================================
# Bestand aufnehmen
# =============================================================================
async def _docker_available() -> bool:
    """Docker ist nur noch lesend ueber den Socket Proxy erreichbar."""
    return await dockerapi.available()


async def _ps_rows() -> List[dict]:
    try:
        return await dockerapi.ps(all_containers=True)
    except dockerapi.DockerError as exc:
        logger.debug("Container-Liste nicht lesbar: %s", exc)
        return []


def _classify(name: str, labels: Dict[str, str]) -> dict:
    """Wem gehoert dieser Container, und wie wird er aktualisiert?"""
    origin = (labels.get("de.rimperio.origin") or "").strip()
    update = (labels.get("de.rimperio.update") or "").strip()
    component = (labels.get("de.rimperio.component") or "").strip()

    if not origin:
        legacy = LEGACY_MAP.get(name)
        if legacy:
            origin, update, component = legacy["origin"], legacy["update"], legacy["component"]

    if not component:
        # Aus dem Namen ableiten: rimperio-app-backend -> backend
        component = re.sub(r"^rimperio(-[a-z0-9-]+?)?-(app|ext)-", "", name) or name

    if not origin:
        # Weder Label noch bekannter Name: gehoert nicht zu RIMPERIO.
        origin, update = "foreign", "image"

    return {"origin": origin, "update": update or "image", "component": component}


async def inventory(include_foreign: bool = True) -> dict:
    """Alle Container - einsortiert nach Herkunft."""
    if not await _docker_available():
        return {
            "available": False,
            "reason": ("Docker ist nicht erreichbar. Die Container-Übersicht liest über den "
                       "Docker Socket Proxy (Dienst docker-proxy) - läuft er? "
                       "Auf der Kommandozeile geht es weiterhin: 'docker ps'."),
            "containers": [],
        }

    rows = await _ps_rows()
    items: List[dict] = []

    for row in rows:
        name = (row.get("Names") or "").split(",")[0].strip()
        if not name:
            continue

        labels: Dict[str, str] = dict(row.get("LabelMap") or {})
        for pair in ([] if labels else (row.get("Labels") or "").split(",")):
            if "=" in pair:
                key, _, value = pair.partition("=")
                labels[key.strip()] = value.strip()

        kind = _classify(name, labels)
        is_ours = kind["origin"] in ("rimperio", "upstream")
        if not is_ours and not include_foreign:
            continue

        state = (row.get("State") or "").lower()
        items.append({
            "name": name,
            "image": row.get("Image") or "",
            "state": state,
            "status": row.get("Status") or "",
            "running": state == "running",
            "created": row.get("CreatedAt") or "",
            "ports": row.get("Ports") or "",
            "origin": kind["origin"],
            "update_path": kind["update"],
            "component": kind["component"],
            "service": SERVICE_BY_COMPONENT.get(kind["component"], ""),
            "profile": kind["component"] if kind["component"] in PROFILED else "",
            "role": (labels.get("de.rimperio.role")
                     or ROLE_HINTS.get(kind["component"], "")),
            "critical": labels.get("de.rimperio.critical") == "true",
            "stack": labels.get("de.rimperio.stack") or ("core" if is_ours else ""),
            "version_label": _version_from_label(labels),
            "can_configure": kind["origin"] == "upstream" and kind["component"] in CONFIGURABLE,
            "source_repo": _source_repo(row.get("Image") or "", labels, kind["component"]),
            # Wird erst durch check_updates() gefuellt.
            "update": None,
            "version": None,
        })

    order = {"rimperio": 0, "upstream": 1, "foreign": 2}
    items.sort(key=lambda item: (order.get(item["origin"], 9), item["name"]))

    own = [i for i in items if i["origin"] == "rimperio"]
    upstream = [i for i in items if i["origin"] == "upstream"]
    foreign = [i for i in items if i["origin"] == "foreign"]

    return {
        "available": True,
        "containers": items,
        "groups": [
            {
                "key": "rimperio",
                "title": "RIMPERIO selbst",
                "explain": ("Aus dem Quellcode dieses Projekts gebaut. Es gibt kein "
                            "fertiges Image — aktualisiert wird über RIMPERIO-Server → Updates."),
                "update_hint": "RIMPERIO-Server → Updates",
                "items": own,
            },
            {
                "key": "upstream",
                "title": "Fremde Dienste, die RIMPERIO benutzt",
                "explain": ("Ganz normale Images (PostgreSQL, Caddy, …). Sie gehören "
                            "nicht zu RIMPERIO und brauchen ihre eigenen, regelmäßigen "
                            "Updates — die laufen hier."),
                "update_hint": "Hier auf dieser Seite",
                "items": upstream,
            },
            {
                "key": "foreign",
                "title": "Andere Container auf diesem Server",
                "explain": ("Läuft auf demselben Docker, gehört aber nicht zu RIMPERIO. "
                            "Nur zur Information — angefasst wird hier nichts."),
                "update_hint": "",
                "items": foreign,
            },
        ],
        "counts": {"rimperio": len(own), "upstream": len(upstream), "foreign": len(foreign)},
        "jobs": jobs(),
    }


# =============================================================================
# Update-Pruefung: die Registry fragen, nichts herunterladen
# =============================================================================
def parse_image(reference: str) -> Optional[dict]:
    """Zerlegt 'ghcr.io/foo/bar:1' in Registry, Repository und Tag."""
    reference = (reference or "").strip()
    if not reference or reference.startswith("sha256:"):
        return None

    # Ein Abdruck statt eines Tags: dann ist der Stand festgenagelt, da gibt es
    # nichts zu pruefen.
    if "@" in reference:
        reference = reference.split("@", 1)[0]

    remainder, _, tag = reference.rpartition(":")
    if not remainder or "/" in tag:
        remainder, tag = reference, "latest"

    parts = remainder.split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, repository = parts[0], "/".join(parts[1:])
    else:
        registry, repository = "registry-1.docker.io", remainder
        if "/" not in repository:
            # Offizielle Images liegen unter library/.
            repository = f"library/{repository}"

    if registry in ("docker.io", "index.docker.io"):
        registry = "registry-1.docker.io"

    return {"registry": registry, "repository": repository, "tag": tag,
            "reference": f"{remainder}:{tag}"}


async def _registry_token(client: httpx.AsyncClient, registry: str, repository: str) -> str:
    """Holt einen Lesezugriff-Token. Oeffentliche Images brauchen keine Anmeldung."""
    if registry == "registry-1.docker.io":
        url = ("https://auth.docker.io/token?service=registry.docker.io"
               f"&scope=repository:{repository}:pull")
    elif registry == "ghcr.io":
        url = f"https://ghcr.io/token?scope=repository:{repository}:pull"
    else:
        # Andere Registries: erst ohne Token versuchen. Verlangt sie einen,
        # steht im 401 ein WWW-Authenticate - dem folgen wir unten.
        return ""
    try:
        response = await client.get(url, timeout=12.0)
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token") or ""
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Kein Registry-Token für %s/%s: %s", registry, repository, exc)
    return ""


_ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


async def _manifest_request(image: str, method: str) -> Tuple[Optional[httpx.Response], str]:
    """HEAD oder GET auf das Manifest eines Tags. Gibt (Antwort, Fehler)."""
    parsed = parse_image(image)
    if not parsed:
        return None, "Das Image ist auf einen festen Abdruck genagelt — da ändert sich nichts."
    if parsed["registry"] in ("localhost", "localhost:5000") or parsed["reference"].endswith(":local"):
        return None, "Selbst gebautes Image — es gibt keine Registry, die man fragen könnte."

    url = (f"https://{parsed['registry']}/v2/{parsed['repository']}"
           f"/manifests/{parsed['tag']}")
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            headers = {"Accept": _ACCEPT}
            token = await _registry_token(client, parsed["registry"], parsed["repository"])
            if token:
                headers["Authorization"] = f"Bearer {token}"

            response = await client.request(method, url, headers=headers)
            if response.status_code == 401 and not token:
                # Registry verlangt doch einen Token und sagt im Kopf, woher.
                challenge = response.headers.get("www-authenticate", "")
                realm = re.search(r'realm="([^"]+)"', challenge)
                service = re.search(r'service="([^"]+)"', challenge)
                if realm:
                    token_url = realm.group(1)
                    params = {"scope": f"repository:{parsed['repository']}:pull"}
                    if service:
                        params["service"] = service.group(1)
                    token_response = await client.get(token_url, params=params, timeout=12.0)
                    if token_response.status_code == 200:
                        token = (token_response.json().get("token")
                                 or token_response.json().get("access_token") or "")
                        headers["Authorization"] = f"Bearer {token}"
                        response = await client.request(method, url, headers=headers)

            if response.status_code == 404:
                return None, f"Die Registry kennt '{parsed['reference']}' nicht."
            if response.status_code >= 400:
                return None, (f"Die Registry hat mit HTTP {response.status_code} geantwortet "
                              f"(evtl. ein privates Image, dafür braucht es eine Anmeldung).")
            if method == "HEAD" and not response.headers.get("docker-content-digest"):
                # Manche Registries liefern den Abdruck nur bei GET mit.
                response = await client.get(url, headers=headers)
            return response, ""
    except httpx.HTTPError as exc:
        return None, f"Registry nicht erreichbar: {exc}"
    except Exception as exc:                                        # defensiv
        return None, f"Prüfung fehlgeschlagen: {exc}"


async def remote_digest(image: str) -> Tuple[str, str]:
    """Welchen Abdruck fuehrt die Registry fuer diesen Tag? Gibt (Digest, Fehler)."""
    response, error = await _manifest_request(image, "HEAD")
    if response is None:
        return "", error
    digest = response.headers.get("docker-content-digest", "")
    return digest, "" if digest else "Die Registry nennt keinen Abdruck."


async def remote_platform_digests(image: str) -> List[str]:
    """Die Abdruecke der einzelnen Plattform-Manifeste im Index des Tags.

    Lokal steht je nach Docker-Version, Spiegel-Registry oder Art des Holens
    mal der Abdruck des Index, mal der des Manifests fuer diese Plattform.
    Beides ist derselbe, aktuelle Stand.
    """
    response, _ = await _manifest_request(image, "GET")
    if response is None:
        return []
    try:
        data = response.json()
    except ValueError:
        return []
    return [str(m.get("digest")) for m in (data.get("manifests") or [])
            if isinstance(m, dict) and m.get("digest")]


async def local_digests(image: str) -> List[str]:
    """Welche Abdruecke traegt das lokal vorhandene Image?

    RepoDigests (Abdruck, unter dem es geholt wurde) und - beim containerd-
    Image-Speicher - den Abdruck, unter dem Docker es fuehrt (Descriptor).
    """
    return await dockerapi.image_digests(image)


async def _remote(image: str, force: bool) -> Tuple[dict, bool]:
    """Registry-Antwort, zwischengespeichert (1 h). Gibt (Eintrag, aus dem Speicher?)."""
    cached = _check_cache.get(image)
    if cached and not force and time.time() - cached[0] < _CHECK_TTL:
        return cached[1], True
    digest, error = await remote_digest(image)
    entry = {"digest": digest, "error": error, "checked_at": time.time(), "platforms": None}
    _check_cache[image] = (time.time(), entry)
    return entry, False


async def check_image(image: str, force: bool = False) -> dict:
    """Steht fuer dieses Image ein Update an?

    Zwischengespeichert wird nur die Antwort der Registry - die zu fragen ist
    teuer und gedrosselt. Den lokalen Stand liest jede Pruefung frisch: sonst
    meldet die Seite nach einem Update (oder einem `docker compose pull` auf dem
    Host) noch bis zu einer Stunde "neueres Image liegt bereit", wenn eine
    Pruefung gerade waehrend des Holens lief und ihr altes Ergebnis ablegte.
    """
    parsed = parse_image(image)
    outcome = {
        "image": image,
        "reference": (parsed or {}).get("reference", image),
        "checked_at": time.time(),
        "update_available": False,
        "local_digest": "",
        "remote_digest": "",
        "error": "",
        "cached": False,
    }

    if image.endswith(":local"):
        outcome["error"] = ("Dieses Image wird hier gebaut — eine Registry gibt es dafür "
                            "nicht. Updates laufen über RIMPERIO-Server → Updates.")
        return outcome

    remote, cached = await _remote(image, force)
    outcome["cached"] = cached
    outcome["checked_at"] = remote["checked_at"]
    if remote["error"]:
        outcome["error"] = remote["error"]
        return outcome

    locals_ = await local_digests(image)
    outcome["remote_digest"] = remote["digest"]
    outcome["local_digest"] = locals_[0] if locals_ else ""

    if not locals_:
        outcome["error"] = ("Das lokale Image trägt keinen Abdruck (typisch für selbst "
                            "gebaute Images) — ein Vergleich ist nicht möglich.")
        return outcome
    if remote["digest"] in locals_:
        return outcome

    # Steht lokal der Abdruck eines Plattform-Manifests aus demselben Index,
    # ist es ebenfalls der aktuelle Stand.
    if remote["platforms"] is None:
        remote["platforms"] = await remote_platform_digests(image)
    outcome["update_available"] = not set(remote["platforms"]) & set(locals_)
    return outcome


# =============================================================================
# Versionen: was laeuft, was ist erschienen
# =============================================================================
_VERSION_RE = re.compile(r"v?(\d+(?:\.\d+){1,3})")
_RELEASE_TTL = 6 * 3600.0
_RELEASE_ERROR_TTL = 1800.0
_release_cache: Dict[str, Tuple[float, dict]] = {}
_PROBE_TTL = 300.0
_probe_cache: Dict[str, Tuple[float, str]] = {}


def clean_version(value: str) -> str:
    """'v0.6.32', 'n8n@1.2.3', '2.27.1-alpine' -> '0.6.32', '1.2.3', '2.27.1'."""
    match = _VERSION_RE.search(value or "")
    return match.group(1) if match else ""


def version_tuple(value: str) -> Tuple[int, ...]:
    version = clean_version(value)
    return tuple(int(part) for part in version.split(".")) if version else ()


def is_newer(latest: str, installed: str) -> bool:
    """Ist `latest` wirklich neuer als `installed`? Unbekannt -> nein."""
    a, b = version_tuple(latest), version_tuple(installed)
    if not a or not b:
        return False
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def _version_from_label(labels: Dict[str, str]) -> str:
    """Das OCI-Label, aber nur, wenn es nach einer Version aussieht ("main" nicht)."""
    raw = (labels.get("org.opencontainers.image.version") or "").strip()
    return clean_version(raw) if re.match(r"^v?\d", raw) else ""


def _source_repo(image: str, labels: Dict[str, str], component: str) -> str:
    source = labels.get("org.opencontainers.image.source", "")
    match = re.match(r"https?://github\.com/([^/]+/[^/#?]+)", source or "")
    if match:
        return match.group(1).removesuffix(".git")
    if component in KNOWN_REPOS:
        return KNOWN_REPOS[component]
    match = re.match(r"ghcr\.io/([^/:@]+/[^/:@]+)", image or "")
    return match.group(1) if match else ""


def tracks_latest(image: str, latest: str) -> bool:
    """Folgt der benutzte Tag der neuesten Version (dann ist der Vergleich fair)?"""
    parsed = parse_image(image) or {}
    tag = (parsed.get("tag") or "").lower()
    if tag in TRACKING_TAGS:
        return True
    # ":1" oder ":2.27" folgt allem, was mit 1. bzw. 2.27. anfaengt.
    prefix = re.match(r"^v?(\d+(?:\.\d+)*)", tag)
    return bool(prefix and clean_version(latest).startswith(prefix.group(1) + "."))


async def probe_version(component: str) -> str:
    """Fragt den laufenden Dienst nach seiner Version. Leer, wenn er es nicht sagt."""
    probe = VERSION_PROBES.get(component)
    if not probe:
        return ""
    cached = _probe_cache.get(component)
    if cached and time.time() - cached[0] < _PROBE_TTL:
        return cached[1]
    url, key = probe
    version = ""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            response = await client.get(url)
            if response.status_code == 200:
                version = clean_version(str((response.json() or {}).get(key) or ""))
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        logger.debug("Version von %s nicht lesbar: %s", component, exc)
    _probe_cache[component] = (time.time(), version)
    return version


def _github_headers() -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "RIMPERIO-Container-Updates"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def latest_release(repo: str, force: bool = False) -> dict:
    """Die neueste Veroeffentlichung eines GitHub-Repositorys (ohne Vorabversionen)."""
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo or ""):
        return {"error": "Keine Quelle bekannt."}
    cached = _release_cache.get(repo)
    if cached and not force:
        ttl = _RELEASE_ERROR_TTL if cached[1].get("error") else _RELEASE_TTL
        if time.time() - cached[0] < ttl:
            return cached[1]
    info: dict
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            response = await client.get(f"https://api.github.com/repos/{repo}/releases/latest",
                                        headers=_github_headers())
        if response.status_code == 200:
            data = response.json()
            info = {
                "repo": repo,
                "tag": data.get("tag_name") or "",
                "version": clean_version(data.get("tag_name") or data.get("name") or ""),
                "name": data.get("name") or data.get("tag_name") or "",
                "url": data.get("html_url") or f"https://github.com/{repo}/releases",
                "published_at": data.get("published_at") or "",
                "notes": (data.get("body") or "").strip()[:4000],
            }
        elif response.status_code == 404:
            info = {"repo": repo, "error": "Das Projekt veröffentlicht keine Releases auf GitHub."}
        elif response.status_code in (403, 429):
            info = {"repo": repo, "error": ("GitHub hat die Anfrage abgelehnt (Limit). Mit GITHUB_TOKEN "
                                            "in der .env entfällt das.")}
        else:
            info = {"repo": repo, "error": f"GitHub antwortet mit HTTP {response.status_code}."}
    except (httpx.HTTPError, ValueError) as exc:
        info = {"repo": repo, "error": f"GitHub nicht erreichbar: {exc}"}
    _release_cache[repo] = (time.time(), info)
    return info


async def env_version(image: str, variable: str) -> str:
    """Version aus der Umgebung des lokalen Images (PG_VERSION=17.2 -> '17.2')."""
    if not image or not variable:
        return ""
    return _env_version(await dockerapi.image_inspect(image), variable)


def _env_version(inspected: dict, variable: str) -> str:
    for entry in (inspected.get("Config") or {}).get("Env") or []:
        name, _, value = str(entry).partition("=")
        if name == variable:
            return clean_version(value)
    return ""


def _build_date(inspected: dict) -> str:
    """Wann das Image gebaut wurde. Leer bei Platzhaltern (Jahr 1, 1970)."""
    created = str(inspected.get("Created") or "")
    return created if re.match(r"^20\d\d-", created) else ""


async def log_version(component: str, name: str) -> str:
    """Version aus der Startmeldung im Protokoll. Leer, wenn sie dort nicht steht."""
    pattern = LOG_VERSIONS.get(component)
    if not pattern or not name:
        return ""
    cached = _probe_cache.get(component)
    if cached and time.time() - cached[0] < _PROBE_TTL:
        return cached[1]
    version = ""
    try:
        match = pattern.search(await dockerapi.startup_logs(name))
        version = match.group(1) if match else ""
    except dockerapi.DockerError as exc:
        logger.debug("Startmeldung von %s nicht lesbar: %s", component, exc)
    _probe_cache[component] = (time.time(), version)
    return version


async def version_info(item: dict, force: bool = False) -> dict:
    """Welche Version laeuft, welche ist erschienen, und lohnt sich der Schritt?"""
    component = item.get("component") or ""
    installed = await probe_version(component) or item.get("version_label") or ""
    if not installed and component in ENV_VERSIONS:
        installed = await env_version(item.get("image") or "", ENV_VERSIONS[component])
    if not installed:
        installed = await log_version(component, item.get("name") or "")
    inspected = await dockerapi.image_inspect(item["image"]) if item.get("image") else {}
    base_name, base_variable = BASE_VERSIONS.get(component, ("", ""))
    base = _env_version(inspected, base_variable) if base_variable else ""
    repo = item.get("source_repo") or ""
    release = await latest_release(repo, force=force) if repo else {}
    latest = release.get("version") or ""
    comparable = bool(latest) and tracks_latest(item.get("image") or "", latest)
    return {
        "installed": installed,
        # Fuer Images ohne Versionsnummer: Baudatum und Version des Unterbaus.
        "build_date": _build_date(inspected),
        "base": f"{base_name} {base}" if base else "",
        "latest": latest if comparable else "",
        "newest_upstream": latest,
        "newer": comparable and is_newer(latest, installed),
        "release_url": release.get("url") or (f"https://github.com/{repo}/releases" if repo else ""),
        "release_name": release.get("name") or "",
        "published_at": release.get("published_at") or "",
        "notes": (release.get("notes") or "") if comparable else "",
        "repo": repo,
        "error": release.get("error") or "",
    }


async def check_updates(force: bool = False, include_foreign: bool = False) -> dict:
    """Prueft alle Container, deren Update ueber ein Image laeuft."""
    data = await inventory(include_foreign=include_foreign)
    if not data.get("available"):
        return data

    targets = [item for item in data["containers"]
               if item["update_path"] == "image" and item["image"]]

    # Nebenlaeufig, aber gebremst: fuenf gleichzeitige Abfragen reichen und
    # bringen keine Registry gegen uns auf.
    gate = asyncio.Semaphore(5)

    async def one(item: dict) -> None:
        async with gate:
            item["update"] = await check_image(item["image"], force=force)
            if item["origin"] == "upstream":
                item["version"] = await version_info(item, force=force)

    await asyncio.gather(*(one(item) for item in targets), return_exceptions=True)

    # Ein Update steht an, wenn die Registry einen neuen Abdruck hat. Die
    # Versionsnummern erklaeren es nur - Holen bringt erst etwas, wenn die
    # Registry das neue Image auch ausliefert.
    pending = [item["name"] for item in targets
               if (item.get("update") or {}).get("update_available")]
    data["updates_pending"] = pending
    data["checked_at"] = time.time()
    data["summary"] = (
        f"{len(pending)} von {len(targets)} fremden Images haben ein Update."
        if targets else "Es gibt keine fremden Images zu prüfen."
    )
    return data


# =============================================================================
# Einspielen - immer auf Ansage, nie von selbst
# =============================================================================
async def compose_run(op: str, service: str, *, recreate: bool = False,
                      no_deps: bool = False, timeout: float = 900.0) -> Tuple[bool, str]:
    """Ein fester docker-compose-Befehl ueber den Host-Helfer: (ok, Ausgabe)."""
    try:
        result = await hostd.call("compose.run", timeout=timeout, op=op, service=service,
                                  recreate=recreate, no_deps=no_deps)
    except hostd.HostdError as exc:
        return False, str(exc)
    return hostd.cmd_ok(result), hostd.cmd_output(result)


async def _wait_for_docker(seconds: int = 30) -> bool:
    """Wartet, bis Docker ueber den (gerade neu erzeugten) Proxy wieder antwortet."""
    for _ in range(seconds):
        if await dockerapi.available(max_age=0):
            return True
        await asyncio.sleep(1)
    return False


async def pull_and_recreate(component: str) -> dict:
    """Holt ein neueres Image und erzeugt genau diesen einen Container neu.

    Bewusst nur dieser eine: ein `docker compose up -d` ueber den ganzen Stack
    wuerde nebenbei auch alles andere anfassen, und das will niemand, der
    gerade nur PostgreSQL aktualisieren wollte.
    """
    service = SERVICE_BY_COMPONENT.get(component)
    if not service:
        raise ValueError(f"Unbekannter Container '{component}'.")
    if not hostd.available():
        raise RuntimeError(hostd.UNAVAILABLE)

    pull_ok, pull_out = await compose_run("pull", service, timeout=900.0)
    if not pull_ok:
        raise RuntimeError(f"Das Image konnte nicht geholt werden: {pull_out[-1500:]}")
    live.say("Image ist da. Der Container wird neu erzeugt …")

    up_ok, up_out = await compose_run("up", service, timeout=600.0)
    if not up_ok:
        raise RuntimeError(f"Der Container ließ sich nicht neu erzeugen: {up_out[-1500:]}")

    if component == "docker-proxy" and not await _wait_for_docker():
        raise RuntimeError("Der Docker Socket Proxy antwortet nach dem Update nicht. Auf dem Server "
                           "'docker compose logs docker-proxy' ansehen.")

    # Der lokale Abdruck wird bei jeder Pruefung frisch gelesen (check_image);
    # die Antwort der Registry bleibt richtig.

    return {
        "component": component,
        "service": service,
        "output": (pull_out + "\n" + up_out).strip()[-4000:],
        "message": f"{component} läuft jetzt mit dem neueren Image.",
    }


async def lifecycle(component: str, action: str) -> dict:
    """start / stop / restart fuer einen einzelnen Container."""
    if action not in ("start", "stop", "restart"):
        raise ValueError(f"Unbekannte Aktion '{action}'.")
    service = SERVICE_BY_COMPONENT.get(component)
    if not service:
        raise ValueError(f"Unbekannter Container '{component}'.")
    if component == "backend" and action in ("stop", "restart"):
        # Das Backend ist genau der Prozess, der diesen Aufruf gerade bearbeitet.
        raise ValueError("Das Backend kann sich nicht selbst stoppen. Dafür gibt es "
                         "den Neustart unter RIMPERIO-Server → Neustart.")

    if component == "docker-proxy" and action == "stop":
        # Ohne ihn sieht das Backend keinen Container mehr - auch diesen nicht.
        raise ValueError("Der Docker-Proxy lässt sich hier nicht stoppen: ohne ihn sieht RIMPERIO "
                         "keine Container mehr. Ein Neustart geht.")

    ok, output = await compose_run(action, service, timeout=180.0)
    output = output[-2000:]
    if not ok:
        raise RuntimeError(f"'{action}' ist fehlgeschlagen: {output}")
    return {"component": component, "action": action, "output": output}


async def logs(name: str, lines: int = 200) -> List[str]:
    """Die letzten Protokollzeilen eines Containers - fuer die Fehlersuche."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,120}", name or ""):
        raise ValueError("Unzulässiger Containername.")
    try:
        text = await dockerapi.logs(name, tail=lines)
    except dockerapi.DockerError:
        return []
    return [line.rstrip() for line in text.splitlines() if line.strip()][-lines:]


async def prune_images() -> dict:
    """Raeumt Images weg, die kein Container mehr benutzt.

    Nach mehreren Updates liegen die alten Staende sonst als Karteileichen
    herum und fressen genau den Platz, den der Plattenwaechter gerade
    freigeraeumt hat.
    """
    try:
        result = await hostd.call("docker.image_prune", timeout=600.0)
    except hostd.HostdError as exc:
        raise RuntimeError(str(exc)) from exc
    output = hostd.cmd_output(result)
    reclaimed = ""
    match = re.search(r"Total reclaimed space:\s*(.+)", output)
    if match:
        reclaimed = match.group(1).strip()
    return {"output": output[-2000:], "reclaimed": reclaimed,
            "message": (f"{reclaimed} freigegeben." if reclaimed
                        else "Es gab nichts wegzuräumen.")}


# =============================================================================
# Auftraege: Einspielen im Hintergrund
# =============================================================================
# Ein Auftrag je Container, nur im Speicher. Startet das Backend neu, ist der
# Zustand weg - der Container selbst ist dann aber laengst fertig oder nicht
# angefasst, und das Systemtagebuch weiss Bescheid.
_jobs: Dict[str, dict] = {}
_tasks: set = set()
_JOB_KEEP_SECONDS = 6 * 3600.0


def jobs() -> List[dict]:
    """Laufende und kuerzlich beendete Auftraege, neueste zuerst."""
    now = time.time()
    for key in [k for k, j in _jobs.items()
                if j["status"] != "running" and now - (j.get("finished_at") or now) > _JOB_KEEP_SECONDS]:
        _jobs.pop(key, None)
    return sorted((dict(j) for j in _jobs.values()), key=lambda j: j["started_at"], reverse=True)


def job(component: str) -> Optional[dict]:
    current = _jobs.get(component)
    return dict(current) if current else None


def start_update(component: str, *, actor: str,
                 prepare: Optional[Callable[[], Awaitable[dict]]] = None,
                 on_finish: Optional[Callable[[dict], Awaitable[Any]]] = None) -> dict:
    """Startet das Einspielen im Hintergrund und kehrt sofort zurueck.

    `prepare` laeuft zuerst (die Sicherung); wirft es, wird nichts angefasst.
    `on_finish` bekommt den fertigen Auftrag (Tagebuch, Meldung).
    """
    return start_job(
        component, kind="update", actor=actor,
        step="pull",
        message=("Neues Image wird geholt – bei großen Images (Open WebUI) "
                 "kann das einige Minuten dauern …"),
        work=lambda: pull_and_recreate(component),
        prepare=prepare, on_finish=on_finish)


def start_job(component: str, *, kind: str, actor: str, step: str, message: str,
              work: Callable[[], Awaitable[dict]],
              prepare: Optional[Callable[[], Awaitable[dict]]] = None,
              on_finish: Optional[Callable[[dict], Awaitable[Any]]] = None) -> dict:
    """Ein Auftrag je Container im Hintergrund: Update (`kind="update"`) oder
    geaenderte Einstellungen anwenden (`kind="config"`, app/container_config.py).

    Je Container laeuft hoechstens einer - ein Update mitten in eine
    Konfigurationsaenderung hinein (oder umgekehrt) gaebe einen Stand, den
    hinterher niemand mehr erklaeren kann.
    """
    if component not in SERVICE_BY_COMPONENT:
        raise ValueError(f"Unbekannter Container '{component}'.")
    current = _jobs.get(component)
    if current and current["status"] == "running":
        what = "Update" if current.get("kind", "update") == "update" else "Änderung"
        raise ValueError(f"Für '{component}' läuft schon ein {what} (seit "
                         f"{time.strftime('%H:%M', time.localtime(current['started_at']))}).")

    state = {
        "component": component,
        "kind": kind,
        "status": "running",
        "step": "backup" if prepare else step,
        "message": "Sicherung wird angelegt …" if prepare else message,
        "started_at": time.time(),
        "finished_at": None,
        "actor": actor,
        "output": "",
        "log": [],
        "pre_backup": None,
    }
    _jobs[component] = state

    def write(text: str) -> None:
        state["log"].append({"at": live.iso(datetime.utcnow()), "text": text})

    async def run() -> None:
        with live.into(write):
            await steps()

    async def steps() -> None:
        write(state["message"])
        try:
            if prepare:
                state["pre_backup"] = await prepare()
                state["step"] = step
                state["message"] = message
                write(message)
            result = await work()
            state.update(status="done", step="done", message=result["message"],
                         output=result.get("output", ""))
        except Exception as exc:                                    # Auftrag darf nie haengen bleiben
            detail = getattr(exc, "detail", None) or str(exc)
            state.update(status="failed", step="failed", message=str(detail)[:2000])
            state["log"].append({"at": live.iso(datetime.utcnow()), "level": "error", "text": state["message"]})
        finally:
            state["finished_at"] = time.time()
            _probe_cache.pop(component, None)
            if on_finish:
                try:
                    await on_finish(dict(state))
                except Exception as exc:                            # defensiv
                    logger.warning("Nacharbeit zum Auftrag (%s) für %s fehlgeschlagen: %s",
                                   kind, component, exc)

    task = asyncio.get_running_loop().create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return dict(state)
