# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Compose-Einstellungen der Zusatzdienste anpassen
#               (docker-compose.override.yml im Installationsordner)
# ==============================================================================
"""
Die Compose-Einstellungen der fremden Dienste (PostgreSQL, Caddy, n8n, Portainer,
Open WebUI, Postfix, guacd) aus Weboberflaeche und App anpassen: Umgebung, Ports,
Volumes, Ressourcen-Grenzen, ein anderer Image-Tag.

**Wohin die Aenderung geht.** Nie in ``docker-compose.yml`` oder
``server/deploy/*.yml``. Die gehoeren zum Quellcode und werden beim naechsten
Server-Update ueberschrieben (``git reset --hard`` bzw. Kopie eines frischen
Clones). Stattdessen in ``docker-compose.override.yml`` im Installationsordner:
die Datei steht in ``.gitignore``, beide Update-Wege lassen sie liegen, und
Compose legt sie ueber alles andere. Steht ``COMPOSE_FILE`` in der ``.env``,
liest Compose sie nicht von selbst - dann wird sie dort hinten angehaengt.

**Je Dienst ein Abschnitt.** Bearbeitet wird immer nur der Abschnitt eines
Dienstes (``services.<dienst>``); die uebrigen bleiben, wie sie sind. Compose
fuegt die Anpassung mit der Grundeinstellung zusammen: einzelne Werte ersetzen,
Listen wie ``ports`` werden *ergaenzt*. Wer eine Liste ersetzen will, schreibt
``!override``, wer etwas streichen will, ``!reset`` - beides bleibt beim
Speichern erhalten.

**Erst pruefen, dann schreiben, dann anwenden.** Vor dem Schreiben prueft
``docker compose config`` den neuen Stand mit allen Dateien zusammen. Beim
Anwenden wird genau dieser eine Container neu erzeugt (Auftrag im Hintergrund,
wie beim Update). Laeuft er danach nicht oder meldet er sich als ungesund,
kommt der alte Stand der Datei zurueck und der Container wird erneut erzeugt.
Jeder gespeicherte Stand wird vorher unter ``data/compose-overrides/``
abgelegt.

Die RIMPERIO-eigenen Container (Backend, Oberflaeche, Syslog) sind hier
ausgenommen: das Backend fuehrt diesen Auftrag selbst aus und kann sich nicht
mitten darin neu erzeugen.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, List, Optional, Tuple

import yaml

from . import containers, hostd, hostexec

logger = logging.getLogger("rimperio.container_config")

OVERRIDE_NAME = "docker-compose.override.yml"
MAX_BYTES = 64 * 1024
KEEP_BACKUPS = 20                       # haelt rimperio-hostd (override.write)

# Nur fremde Dienste. Backend, Oberflaeche und Syslog werden aus dem Quellcode
# gebaut und ueber RIMPERIO-Server -> Updates gepflegt.
EDITABLE = ("postgres", "caddy", "n8n", "portainer", "postfix", "openwebui", "guacd")

# Daran haengt RIMPERIO selbst: Container werden ueber ihren Namen gefunden,
# ueber das Profil ein- und ausgeschaltet und ueber die Labels einsortiert.
_FORBIDDEN_KEYS = {
    "container_name": "Der Containername wird von RIMPERIO vergeben – daran hängen Protokoll und Updates.",
    "profiles": "Ein- und ausgeschaltet wird unter System → Zusatzdienste, nicht über das Profil.",
}

_SECRET_KEY = re.compile(r"(PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|PRIVATE)", re.IGNORECASE)

TEMPLATE = """# Anpassungen für {service}. Nur was hier steht, weicht von der Grundeinstellung ab.
# Beispiele (ohne # davor wirksam):
#
# environment:
#   TZ: Europe/Berlin
# mem_limit: 1g
# ports: !override          # !override ersetzt die Liste, statt sie zu ergänzen
#   - "127.0.0.1:5433:5432"
"""


class ConfigError(ValueError):
    """Eingabe oder Datei taugt nicht - die Meldung geht so an die Oberflaeche."""


# =============================================================================
# YAML mit den Compose-Marken !reset und !override
# =============================================================================
class ComposeTag:
    """Ein Wert mit Compose-Marke. Bleibt beim Lesen und Schreiben erhalten."""

    __slots__ = ("tag", "value")

    def __init__(self, tag: str, value: Any) -> None:
        self.tag, self.value = tag, value

    def __eq__(self, other: object) -> bool:
        return isinstance(other, ComposeTag) and (self.tag, self.value) == (other.tag, other.value)

    def __repr__(self) -> str:
        return f"ComposeTag({self.tag!r}, {self.value!r})"


class _Loader(yaml.SafeLoader):
    pass


class _Dumper(yaml.SafeDumper):
    pass


def _construct_tagged(loader: yaml.SafeLoader, node: yaml.Node) -> ComposeTag:
    if isinstance(node, yaml.MappingNode):
        value: Any = loader.construct_mapping(node, deep=True)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        raw = loader.construct_scalar(node)
        value = None if raw in ("", "null", "~") else raw
    return ComposeTag(node.tag, value)


def _represent_tagged(dumper: yaml.SafeDumper, data: ComposeTag) -> yaml.Node:
    if isinstance(data.value, dict):
        return dumper.represent_mapping(data.tag, data.value)
    if isinstance(data.value, (list, tuple)):
        return dumper.represent_sequence(data.tag, list(data.value))
    return dumper.represent_scalar(data.tag, "null" if data.value is None else str(data.value))


for _tag in ("!reset", "!override"):
    _Loader.add_constructor(_tag, _construct_tagged)
_Dumper.add_representer(ComposeTag, _represent_tagged)


def load(text: str) -> Any:
    return yaml.load(text, Loader=_Loader)  # noqa: S506 - _Loader ist ein SafeLoader


def dump(data: Any) -> str:
    if not data:
        return ""
    return yaml.dump(data, Dumper=_Dumper, sort_keys=False, allow_unicode=True,
                     default_flow_style=False, width=120)


def parse_section(text: str, service: str) -> Optional[dict]:
    """Der Text aus dem Editor -> Abschnitt fuer `services.<service>` (None = keine Anpassung).

    Wer aus Gewohnheit ``services:`` oder ``<dienst>:`` davorschreibt, bekommt
    das nicht als Fehler um die Ohren - beides wird ausgepackt.
    """
    if len((text or "").encode("utf-8")) > MAX_BYTES:
        raise ConfigError(f"Zu lang – höchstens {MAX_BYTES // 1024} KB.")
    try:
        data = load(text or "")
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (Zeile {mark.line + 1}, Spalte {mark.column + 1})" if mark else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise ConfigError(f"Kein gültiges YAML{where}: {problem}") from exc
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ConfigError("Erwartet werden Einstellungen der Form 'schlüssel: wert' "
                          "(z. B. 'environment:' oder 'mem_limit: 1g').")
    if set(data) == {"services"} and isinstance(data["services"], dict):
        data = data["services"]
        if set(data) != {service}:
            raise ConfigError(f"Hier geht es nur um '{service}' – andere Dienste "
                              "bitte an deren eigener Stelle bearbeiten.")
    if set(data) == {service} and isinstance(data[service], dict):
        data = data[service]
    for key in data:
        if not isinstance(key, str):
            raise ConfigError(f"Ungültiger Schlüssel: {key!r}")
        if key in _FORBIDDEN_KEYS:
            raise ConfigError(f"'{key}' lässt sich hier nicht ändern. {_FORBIDDEN_KEYS[key]}")
    labels = data.get("labels")
    if isinstance(labels, ComposeTag):
        raise ConfigError("Die Labels lassen sich nicht ersetzen oder streichen – RIMPERIO "
                          "sortiert die Container daran ein. Eigene Labels einfach ergänzen.")
    names = (labels.keys() if isinstance(labels, dict)
             else [str(x).split("=", 1)[0] for x in labels] if isinstance(labels, list) else [])
    if any(str(name).startswith("de.rimperio.") for name in names):
        raise ConfigError("Labels mit 'de.rimperio.' gehören RIMPERIO und lassen sich nicht ändern.")
    return data or None


def merge_document(current: Optional[dict], service: str, section: Optional[dict]) -> dict:
    """Setzt (oder streicht) den Abschnitt eines Dienstes in der ganzen Datei."""
    doc = dict(current or {})
    services = dict(doc.get("services") or {})
    if section:
        services[service] = section
    else:
        services.pop(service, None)
    if services:
        doc["services"] = services
    else:
        doc.pop("services", None)
    return doc


def mask_secrets(value: Any, key: str = "") -> Any:
    """Passwoerter u. ae. in der Anzeige der wirksamen Einstellung verdecken."""
    if isinstance(value, dict):
        return {k: mask_secrets(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_secrets(v, key) for v in value]
    if isinstance(value, str):
        if "=" in value and key == "environment":
            name, _, val = value.partition("=")
            return f"{name}={mask_secrets(val, name)}"
        if key and _SECRET_KEY.search(key) and value and not value.startswith("${"):
            return "••••••"
    return value


# =============================================================================
# Datei auf dem Host - nur ueber die gepruefte Schnittstelle des Host-Helfers
# =============================================================================
# Das Backend sieht den Installationsordner nicht mehr direkt. Lesen, Pruefen
# (dieselben Regeln wie hier plus die Sicherheitsregeln des Helfers: kein
# privileged, kein Host-Pfad ausser unter data/ ...), Sichern und Schreiben
# erledigt rimperio-hostd (agent/internal/hostd).
def _service(component: str) -> str:
    if component not in EDITABLE:
        raise ConfigError(f"Die Einstellungen von '{component}' lassen sich hier nicht bearbeiten."
                          + (" Er wird aus dem Quellcode gebaut." if component in containers.SERVICE_BY_COMPONENT else ""))
    return containers.SERVICE_BY_COMPONENT[component]


def _require_host() -> None:
    if not hostexec.host_available():
        raise RuntimeError(hostd.UNAVAILABLE)


async def _read_file() -> Tuple[Optional[str], dict]:
    """(Rohtext oder None, gelesenes Dokument)."""
    try:
        result = await hostd.call("override.read", timeout=15.0) or {}
    except hostd.HostdError as exc:
        raise RuntimeError(f"{OVERRIDE_NAME} ist nicht lesbar: {exc}") from exc
    raw = result.get("content") if result.get("exists") else None
    if raw is None:
        return None, {}
    try:
        doc = load(raw) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{OVERRIDE_NAME} auf dem Server ist kein gültiges YAML mehr ({exc}). "
                          "Bitte dort von Hand richten.") from exc
    if not isinstance(doc, dict):
        raise ConfigError(f"{OVERRIDE_NAME} auf dem Server hat einen unerwarteten Aufbau.")
    return raw, doc


async def _effective(service: str) -> Tuple[str, str]:
    """Die wirksame Einstellung des Dienstes (Grundeinstellung + Anpassung) als YAML."""
    try:
        result = await hostd.call("override.effective", timeout=60.0, service=service) or {}
    except hostd.HostdError as exc:
        return "", str(exc)
    if not hostd.cmd_ok(result):
        return "", hostd.cmd_output(result)[-1500:]
    try:
        data = json.loads(result.get("stdout") or "{}")
    except json.JSONDecodeError:
        return "", "Compose hat keine lesbare Antwort geliefert."
    section = ((data.get("services") or {}).get(service)) or {}
    return dump(mask_secrets(section)), ""


async def _write(text: Optional[str]) -> dict:
    """Schreibt die Anpassungsdatei (None/leer = entfernen). Der Helfer prueft
    erneut, sichert den alten Stand und haelt COMPOSE_FILE passend."""
    try:
        return await hostd.call("override.write", timeout=120.0, content=text or "") or {}
    except hostd.HostdError as exc:
        raise RuntimeError(f"{OVERRIDE_NAME} konnte nicht geschrieben werden: {exc}") from exc


def _header(doc: dict) -> str:
    return ("# Von RIMPERIO verwaltet (Zusatzdienste → Einstellungen). Bleibt bei Server-Updates\n"
            "# erhalten. Vorige Stände: data/compose-overrides/\n" + dump(doc))


# =============================================================================
# Lesen, pruefen, speichern, anwenden
# =============================================================================
async def read(component: str) -> dict:
    service = _service(component)
    _require_host()
    _, doc = await _read_file()
    section = ((doc.get("services") or {}).get(service)) or None
    effective, error = await _effective(service)
    return {
        "component": component,
        "service": service,
        "file": OVERRIDE_NAME,
        "content": dump(section),
        "customized": bool(section),
        "template": TEMPLATE.format(service=service),
        "effective": effective,
        "effective_error": error,
        "critical": component in ("postgres", "caddy"),
        "hints": [
            "Listen wie ports oder volumes werden ergänzt. Zum Ersetzen '!override' "
            "dahinterschreiben, zum Streichen '!reset []'.",
            "Werte wie ${DB_PASSWORD} kommen aus der .env auf dem Server.",
            "Leer speichern nimmt alle Anpassungen dieses Dienstes zurück.",
        ],
    }


async def check(component: str, text: str) -> Tuple[str, Optional[dict]]:
    """Prueft den neuen Abschnitt zusammen mit allen Compose-Dateien.

    Gibt den kompletten neuen Dateitext zurueck (leer = Datei faellt weg)
    und den Abschnitt. Geschrieben wird nur ein Pruefstand unter data/.
    """
    service = _service(component)
    _require_host()
    section = parse_section(text, service)
    _, doc = await _read_file()
    new_doc = merge_document(doc, service, section)
    new_text = _header(new_doc) if new_doc else ""
    try:
        await hostd.call("override.check", timeout=120.0, content=new_text)
    except hostd.HostdError as exc:
        raise ConfigError(str(exc)) from exc
    return new_text, section


async def _state(service: str) -> Tuple[str, str]:
    """(Status, Gesundheit) des Containers - leer, wenn es ihn nicht gibt."""
    ok, out = await containers.compose_run("ps", service, timeout=30.0)
    text = out.strip() if ok else ""
    rows: List[dict] = []
    try:
        parsed = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
        rows = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError:
        return "", ""
    if not rows:
        return "", ""
    return str(rows[0].get("State") or "").lower(), str(rows[0].get("Health") or "").lower()


async def wait_healthy(service: str, timeout: float = 90.0, settle: float = 8.0) -> Tuple[bool, str]:
    """Laeuft der Container nach dem Neu-Erzeugen - und bleibt er dabei?"""
    deadline = time.monotonic() + timeout
    await asyncio.sleep(settle)
    state, health = "", ""
    while True:
        state, health = await _state(service)
        if state in ("exited", "dead", "restarting") or health == "unhealthy":
            return False, f"Container ist '{health or state}'."
        if state == "running" and health in ("", "healthy"):
            return True, ""
        if time.monotonic() >= deadline:
            return False, f"Container wurde nicht rechtzeitig bereit ({state or 'unbekannt'}/{health or '-'})."
        await asyncio.sleep(3.0)


async def _recreate(service: str) -> Tuple[bool, str]:
    return await containers.compose_run("up", service, no_deps=True, timeout=600.0)


async def apply(component: str, previous: Optional[str]) -> dict:
    """Container mit der neuen Einstellung erzeugen; geht es schief, alter Stand zurueck."""
    service = _service(component)
    up_ok, output = await _recreate(service)
    ok, why = (True, "") if up_ok else (False, output[-1500:] or "docker compose up ist fehlgeschlagen.")
    if ok:
        ok, why = await wait_healthy(service)
    if ok:
        return {"message": f"{service} läuft mit der neuen Einstellung.", "output": output[-4000:]}

    logger.warning("Neue Einstellung für %s greift nicht (%s) - nehme sie zurück", service, why)
    await _write(previous)
    back_ok, back_out = await _recreate(service)
    if back_ok:
        raise RuntimeError(f"Die neue Einstellung ließ {service} nicht sauber starten ({why}). "
                           "Der alte Stand ist zurück und läuft wieder.")
    raise RuntimeError(f"Die neue Einstellung ließ {service} nicht sauber starten ({why}), und auch "
                       "der alte Stand ließ sich nicht wieder starten: "
                       f"{back_out[-800:]}")


async def save(component: str, text: str) -> dict:
    """Prueft, sichert den alten Stand und schreibt die Datei. Angewendet wird getrennt."""
    service = _service(component)
    current = containers.job(component)
    if current and current.get("status") == "running":
        raise ConfigError(f"Für '{component}' läuft gerade ein Auftrag – bitte kurz warten.")
    new_text, section = await check(component, text)
    raw, _ = await _read_file()
    if (raw or "") == new_text:
        return {"component": component, "service": service, "changed": False, "previous": raw,
                "customized": bool(section), "backup": ""}
    written = await _write(new_text or None)
    backup = str(written.get("backup") or "")
    logger.warning("Compose-Anpassung für %s gespeichert (%s)", service,
                   "Abschnitt gesetzt" if section else "Abschnitt entfernt")
    return {"component": component, "service": service, "changed": True, "previous": raw,
            "customized": bool(section), "backup": backup}
