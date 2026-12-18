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
from typing import Any, Dict, List, Optional, Tuple

import yaml

from . import containers, hostexec, stacks

logger = logging.getLogger("rimperio.container_config")

OVERRIDE_NAME = "docker-compose.override.yml"
MAX_BYTES = 64 * 1024
KEEP_BACKUPS = 20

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
# Datei auf dem Host
# =============================================================================
def _paths() -> Dict[str, str]:
    base = hostexec.host_paths()
    return {
        "install_dir": base["install_dir"],
        "file": f"{base['install_dir']}/{OVERRIDE_NAME}",
        "candidate": f"{base['state_dir']}/compose-override.candidate.yml",
        "backups": f"{base['state_dir']}/compose-overrides",
    }


def _service(component: str) -> str:
    if component not in EDITABLE:
        raise ConfigError(f"Die Einstellungen von '{component}' lassen sich hier nicht bearbeiten."
                          + (" Er wird aus dem Quellcode gebaut." if component in containers.SERVICE_BY_COMPONENT else ""))
    return containers.SERVICE_BY_COMPONENT[component]


def _require_host() -> None:
    if not hostexec.nsenter_available():
        raise RuntimeError("Kein Zugriff auf den Host – die Compose-Dateien sind von hier aus "
                           "nicht erreichbar (Backend ohne privileged/pid:host).")


async def _read_file() -> Tuple[Optional[str], dict]:
    """(Rohtext oder None, gelesenes Dokument)."""
    raw = await hostexec.read_host_file(_paths()["file"])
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


async def _file_args(candidate: str = "", without_override: bool = False) -> List[str]:
    """Die -f-Liste, mit der Compose arbeitet - wahlweise mit dem Kandidaten
    an Stelle der Anpassungsdatei (oder ganz ohne sie)."""
    env = await stacks.read_env()
    files = [f for f in await stacks.compose_files(env) if f != OVERRIDE_NAME]
    if candidate:
        files.append(candidate)
    elif not without_override and await hostexec.read_host_file(_paths()["file"]) is not None:
        files.append(OVERRIDE_NAME)
    args: List[str] = []
    for f in files:
        args += ["-f", f]
    return args


async def _compose(args: List[str], timeout: float = 120.0, merge_stderr: bool = True) -> hostexec.HostResult:
    """docker compose im Installationsordner. Fuer JSON-Ausgaben `merge_stderr=False`:
    Compose schreibt Warnungen (z. B. bei --no-interpolate) nach stderr."""
    install_dir = _paths()["install_dir"]
    quoted = " ".join("'" + a.replace("'", "'\\''") + "'" for a in args)
    tail = " 2>&1" if merge_stderr else ""
    return await hostexec.run_host(["sh", "-c", f"cd '{install_dir}' && docker compose {quoted}{tail}"],
                                   timeout=timeout)


def _profile(service: str) -> List[str]:
    return ["--profile", service] if service in containers.PROFILED else []


async def _effective(service: str) -> Tuple[str, str]:
    """Die wirksame Einstellung des Dienstes (Grundeinstellung + Anpassung) als YAML."""
    result = await _compose([*await _file_args(), *_profile(service), "config", "--no-interpolate",
                             "--format", "json", service], timeout=60.0, merge_stderr=False)
    if not result.ok:
        return "", (result.stderr or result.stdout or result.error or "").strip()[-1500:]
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return "", "Compose hat keine lesbare Antwort geliefert."
    section = ((data.get("services") or {}).get(service)) or {}
    return dump(mask_secrets(section)), ""


async def _ensure_listed(listed: bool) -> None:
    """Steht COMPOSE_FILE in der .env, muss die Anpassungsdatei dort auftauchen
    (bzw. wieder verschwinden, wenn es sie nicht mehr gibt)."""
    env = await stacks.read_env()
    if not env.get("COMPOSE_FILE", "").strip():
        return                                  # Compose findet die Datei von selbst
    files = [f for f in await stacks.compose_files(env) if f != OVERRIDE_NAME]
    if listed:
        files.append(OVERRIDE_NAME)
    if ":".join(files) != env.get("COMPOSE_FILE", ""):
        if not await stacks.write_env_values({"COMPOSE_FILE": ":".join(files)}):
            raise RuntimeError("Die .env auf dem Host konnte nicht geschrieben werden.")


async def _write(text: Optional[str]) -> None:
    """Schreibt die Anpassungsdatei (None = entfernen) und haelt COMPOSE_FILE passend."""
    paths = _paths()
    if text is None:
        await _ensure_listed(False)
        await hostexec.run_host(["rm", "-f", paths["file"]], timeout=15.0)
        return
    result = await hostexec.write_host_file(paths["file"], text, mode="0600")
    if not result.ok:
        raise RuntimeError(f"{OVERRIDE_NAME} konnte nicht geschrieben werden: "
                           f"{(result.stderr or result.error or '').strip()[:500]}")
    await _ensure_listed(True)


async def _backup(raw: Optional[str]) -> str:
    """Legt den bisherigen Stand ab (nur die letzten KEEP_BACKUPS bleiben)."""
    if raw is None:
        return ""
    paths = _paths()
    target = f"{paths['backups']}/{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000:03d}.yml"
    if not (await hostexec.write_host_file(target, raw, mode="0600")).ok:
        raise RuntimeError("Der bisherige Stand konnte nicht gesichert werden – nichts geändert.")
    await hostexec.run_host(
        ["sh", "-c", f"cd '{paths['backups']}' && ls -1t *.yml 2>/dev/null | tail -n +{KEEP_BACKUPS + 1} "
                     "| xargs -r rm -f --"], timeout=15.0)
    return target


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
    und den Abschnitt. Geschrieben wird nur der Kandidat unter data/.
    """
    service = _service(component)
    _require_host()
    section = parse_section(text, service)
    _, doc = await _read_file()
    new_doc = merge_document(doc, service, section)
    new_text = _header(new_doc) if new_doc else ""
    paths = _paths()
    if new_text:
        written = await hostexec.write_host_file(paths["candidate"], new_text, mode="0600")
        if not written.ok:
            raise RuntimeError("Prüfdatei konnte nicht angelegt werden.")
    try:
        # Faellt die Datei ganz weg, wird der Stand ohne sie geprueft.
        files = await _file_args(candidate=paths["candidate"] if new_text else "", without_override=not new_text)
        result = await _compose([*files, *_profile(service), "config", "--quiet"], timeout=60.0)
    finally:
        if new_text:
            await hostexec.run_host(["rm", "-f", paths["candidate"]], timeout=15.0)
    if not result.ok:
        detail = (result.stdout or result.stderr or result.error or "").strip()
        detail = detail.replace(paths["candidate"], OVERRIDE_NAME)
        raise ConfigError(f"Compose lehnt die Einstellung ab: {detail[-1500:]}")
    return new_text, section


async def _state(service: str) -> Tuple[str, str]:
    """(Status, Gesundheit) des Containers - leer, wenn es ihn nicht gibt."""
    result = await _compose([*await _file_args(), *_profile(service), "ps", "-a", "--format", "json", service],
                            timeout=30.0, merge_stderr=False)
    text = (result.stdout or "").strip()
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


async def _recreate(service: str) -> hostexec.HostResult:
    return await _compose([*await _file_args(), *_profile(service), "up", "-d", "--no-deps", service],
                          timeout=600.0)


async def apply(component: str, previous: Optional[str]) -> dict:
    """Container mit der neuen Einstellung erzeugen; geht es schief, alter Stand zurueck."""
    service = _service(component)
    up = await _recreate(service)
    output = (up.stdout or up.stderr or "").strip()
    ok, why = (True, "") if up.ok else (False, output[-1500:] or "docker compose up ist fehlgeschlagen.")
    if ok:
        ok, why = await wait_healthy(service)
    if ok:
        return {"message": f"{service} läuft mit der neuen Einstellung.", "output": output[-4000:]}

    logger.warning("Neue Einstellung für %s greift nicht (%s) - nehme sie zurück", service, why)
    await _write(previous)
    back = await _recreate(service)
    if back.ok:
        raise RuntimeError(f"Die neue Einstellung ließ {service} nicht sauber starten ({why}). "
                           "Der alte Stand ist zurück und läuft wieder.")
    raise RuntimeError(f"Die neue Einstellung ließ {service} nicht sauber starten ({why}), und auch "
                       "der alte Stand ließ sich nicht wieder starten: "
                       f"{(back.stdout or back.stderr or '').strip()[-800:]}")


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
    backup = await _backup(raw)
    await _write(new_text or None)
    logger.warning("Compose-Anpassung für %s gespeichert (%s)", service,
                   "Abschnitt gesetzt" if section else "Abschnitt entfernt")
    return {"component": component, "service": service, "changed": True, "previous": raw,
            "customized": bool(section), "backup": backup}
