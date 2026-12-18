# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.18.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Weboberflaeche der FRITZ!Box auf eigener Adresse
#               (eigener Port in Caddy, Adresse fuer die Startseite)
# ==============================================================================
"""
Die Seiten einer FRITZ!Box laufen im Browser des Administrators (siehe
``app/fritzweb.py``). Lagen sie unter der Adresse von RIMPERIO, konnte eine
manipulierte Box mit ihren Skripten die Anmeldung von RIMPERIO aus dem
Browser lesen (``localStorage``) und damit als Administrator handeln.

Deshalb bekommt die Box-Oberflaeche einen **eigenen Port** (im Container
8444, am Host ``FRITZWEB_PORT``). Ein anderer Port ist fuer den Browser eine
andere Herkunft: Die Box-Seiten sehen weder ``localStorage`` noch Seiten von
RIMPERIO, und RIMPERIO erlaubt keine Anfragen von fremder Herkunft (CORS).

* :func:`inject` haengt an jede Caddyfile einen Seitenblock fuer den Port an,
  mit denselben Adressen und Zertifikaten wie die HTTPS-Bloecke (ohne HTTPS:
  reines HTTP). Dort geht nur ``/api/fritzbox/web/…`` ans Backend, alles
  andere ist 404. Caddy setzt dabei ``X-Rimperio-Listener: fritzweb`` - auf
  den normalen Ports ``main``; ein Client kann den Kopf nicht vorgeben.
* Das Backend liefert die Box-Seiten nur mit ``fritzweb`` aus
  (``routes/fritzbox.py``) und auf diesem Port nichts anderes (``main.py``).
* :func:`origin` nennt die Adresse, unter der der Browser die Box oeffnet.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from .config import settings

LISTEN_PORT = 8444
MARK = "# rimperio-fritzweb"
HEADER = "X-Rimperio-Listener"
PATH = "/api/fritzbox/web/"

_CLIENT_IP_LINE = re.compile(r"(?m)^(?P<indent>[ \t]*)header_up X-Rimperio-Client-IP \{client_ip\}[ \t]*$")
# Seitenblock auf oberster Ebene: Adresse(n) "{", eingerueckter Inhalt, "}" am Zeilenanfang.
_SITE = re.compile(r"(?m)^(?P<addr>[^\s{}#(][^{}\n]*?)[ \t]*\{[ \t]*\n(?P<body>(?:[ \t]+[^\n]*\n|[ \t]*\n)*?)\}")
_TLS = re.compile(r"(?m)^[ \t]*(tls[ \t]+[^{}\n]+?)[ \t]*$")


def enabled() -> bool:
    return int(settings.fritzweb_port or 0) > 0


def _host_of(address: str) -> str:
    rest = address.split("://", 1)[-1]
    if rest.startswith("["):
        return rest[:rest.find("]") + 1] if "]" in rest else rest
    return rest.split("/", 1)[0].split(":", 1)[0]


def _has_port(address: str) -> bool:
    rest = address.split("://", 1)[-1].split("/", 1)[0]
    if rest.startswith("["):
        return "]:" in rest
    return ":" in rest


def https_sites(caddyfile: str) -> List[Tuple[List[str], str]]:
    """HTTPS-Bloecke der Oberflaeche: (Adressen ohne Port, tls-Zeile oder "")."""
    sites: List[Tuple[List[str], str]] = []
    for m in _SITE.finditer(caddyfile or ""):
        body = m.group("body")
        if "import rimperio_routes" not in body:
            continue
        addrs = [a for a in re.split(r"[\s,]+", m.group("addr").strip())
                 if a.lower().startswith("https://") and not _has_port(a)]
        if not addrs:
            continue
        tls = _TLS.search(body)
        sites.append((addrs, tls.group(1) if tls else ""))
    return sites


def _proxy(indent: str = "        ") -> str:
    return (f"{indent}reverse_proxy backend:8000 {{\n"
            f"{indent}    header_up X-Rimperio-Edge-Scheme {{http.request.scheme}}\n"
            f"{indent}    header_up X-Rimperio-Outer-Proto {{http.request.header.X-Forwarded-Proto}}\n"
            f"{indent}    header_up X-Rimperio-Peer {{http.request.remote.host}}\n"
            f"{indent}    header_up X-Rimperio-Client-IP {{client_ip}}\n"
            f"{indent}    header_up {HEADER} fritzweb\n"
            f"{indent}}}\n")


def _block(addresses: str, tls: str) -> str:
    tls_line = f"    {tls}\n" if tls else ""
    return (f"{addresses} {{\n"
            f"{tls_line}"
            "    header -Server\n"
            f"    handle {PATH}* {{\n"
            f"{_proxy()}"
            "    }\n"
            "    handle {\n"
            '        respond "Hier gibt es nur die Oberfläche der FRITZ!Box." 404\n'
            "    }\n"
            "}\n")


def inject(caddyfile: str) -> str:
    """Ergaenzt eine Caddyfile um den Seitenblock der Box-Oberflaeche.

    Idempotent (Merker ``MARK``). Kennzeichnet ausserdem die Anfragen der
    normalen Seitenbloecke mit ``X-Rimperio-Listener: main``.
    """
    text = caddyfile or ""
    if MARK in text:
        return text
    text = _CLIENT_IP_LINE.sub(lambda m: f"{m.group(0)}\n{m.group('indent')}header_up {HEADER} main", text)
    if not enabled():
        return text
    sites = https_sites(text)
    blocks = [f"\n{MARK}: Oberfläche der FRITZ!Box auf eigenem Port (app/fritzweb_site.py)\n"]
    if sites:
        for addrs, tls in sites:
            blocks.append(_block(" ".join(f"{a}:{LISTEN_PORT}" for a in addrs), tls))
    else:
        blocks.append(_block(f":{LISTEN_PORT}", ""))
    return text.rstrip("\n") + "\n" + "".join(blocks)


def origin(request_host: str, caddyfile: Optional[str], outer_scheme: str = "") -> Optional[str]:
    """Adresse (Schema, Host, Port) der Box-Oberflaeche fuer diesen Aufruf.

    ``request_host``: Host, unter dem der Browser RIMPERIO gerade anspricht.
    Ohne HTTPS-Block gilt dessen Schema (hinter einem externen Proxy das
    aeussere) - dort muss der Proxy den Port aber selbst weiterreichen, sonst
    ``FRITZWEB_URL`` setzen.
    """
    if not enabled():
        return None
    fixed = (settings.fritzweb_url or "").strip().rstrip("/")
    if fixed:
        return fixed
    port = int(settings.fritzweb_port)
    host = _host_of(request_host or "")
    sites = https_sites(caddyfile or "")
    if sites:
        known = [_host_of(a) for addrs, _ in sites for a in addrs]
        if host.lower() not in (k.lower() for k in known):
            host = known[0]
        return f"https://{host}:{port}"
    scheme = "https" if (outer_scheme or "").lower() == "https" else "http"
    return f"{scheme}://{host or 'localhost'}:{port}"
