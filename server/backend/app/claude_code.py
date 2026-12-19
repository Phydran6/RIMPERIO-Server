# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - KI-Weg "Claude-Abo": das offizielle Claude Code (CLI)
#               im Backend, angemeldet mit dem eigenen Pro/Max-Abo statt API-Guthaben
# ==============================================================================
"""
Claude ueber das eigene Abo (Pro, Max, Team) statt ueber API-Guthaben.

Die Anthropic-API rechnet jede Anfrage ueber Guthaben in der Console ab - ein
Claude-Abo gilt dort nicht. Das Abo gilt aber fuer Claude Code. Deshalb ruft
dieser Weg nicht die API selbst auf, sondern startet das offizielle, unveraenderte
Claude Code im Kopflos-Modus (`claude -p`). Angemeldet wird es mit einem
langlebigen Token, das der Besitzer des Abos auf einem eigenen Rechner mit
`claude setup-token` erzeugt (Anthropics eigener Anmeldeablauf im Browser) und
hier einfuegt. Claude Code liest es aus `CLAUDE_CODE_OAUTH_TOKEN`.

Was das heisst:

* Kein Guthaben noetig. Jede Anfrage zaehlt gegen die Nutzungslimits des Abos,
  wie eine Nachricht in der Claude-App.
* Nur fuer das eigene Abo und die eigene Nutzung - Anthropic erlaubt nicht, ein
  Abo fuer andere bereitzustellen. Wer RIMPERIO fuer Kunden betreibt, nimmt
  einen API-Schluessel.
* Claude Code bekommt **keine Werkzeuge** (kein Bash, keine Dateien, kein MCP):
  der Backend-Container steuert den Host, eine KI mit Shell darin waere ein
  Generalschluessel. Einzige Ausnahme ist die Websuche, wenn eine Funktion sie
  ausdruecklich anfordert (Patchmanagement).
* Claude Code laeuft mit eigenem, leerem HOME und leerem Arbeitsordner, damit
  keine fremden Einstellungen, Hooks oder CLAUDE.md-Dateien mitspielen, und
  ohne die Umgebung des Backends (keine Datenbank-Passwoerter, kein JWT_SECRET).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from typing import Any, Dict, List, Optional

logger = logging.getLogger("rimperio.claude_code")

# Wo Claude Code liegen kann: aus dem apt-Paket (Dockerfile), oder eine
# Installation im Datenvolume / per Umgebungsvariable.
_CANDIDATES = ("/usr/bin/claude", "/usr/local/bin/claude", "/app/data/claude-code/bin/claude")
_HOME = os.environ.get("RIMPERIO_CLAUDE_HOME", "/app/data/claude-code/home")

# Mehr als zwei gleichzeitige Laeufe bringen nichts ausser Speicherverbrauch -
# und das Abo hat ohnehin ein Limit.
_LOCK = asyncio.Semaphore(2)

# Abo-Token aus `claude setup-token` beginnen so; API-Schluessel mit sk-ant-api.
TOKEN_PREFIX = "sk-ant-oat"

# Fuer die Auswahlliste. Die Kurznamen nimmt Claude Code selbst und folgt damit
# immer dem neuesten Modell der Reihe; welche das Abo bietet, haengt vom Plan ab.
MODELS: List[dict] = [
    {"id": "sonnet", "label": "Claude Sonnet (neuestes) – schont das Abo-Limit"},
    {"id": "opus", "label": "Claude Opus (neuestes) – gründlicher, verbraucht mehr vom Limit"},
    {"id": "haiku", "label": "Claude Haiku (neuestes) – am schnellsten"},
    {"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5"},
    {"id": "claude-opus-5-5", "label": "Claude Opus 5.5"},
    {"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5"},
]

_URL = re.compile(r"https?://[^\s)\]>\"'`]+")


def find_cli() -> Optional[str]:
    """Pfad zu `claude` - oder None, wenn Claude Code nicht installiert ist."""
    explicit = os.environ.get("RIMPERIO_CLAUDE_BIN", "").strip()
    if explicit and os.access(explicit, os.X_OK):
        return explicit
    found = shutil.which("claude")
    if found:
        return found
    for path in _CANDIDATES:
        if os.access(path, os.X_OK):
            return path
    return None


def check_token(token: str) -> Optional[str]:
    """Fehlermeldung, wenn das Eingefuegte offensichtlich kein Abo-Token ist."""
    t = (token or "").strip()
    if t.startswith("sk-ant-api"):
        return ("Das ist ein API-Schlüssel aus der Anthropic Console – der braucht Guthaben. Für das Abo "
                "das Token aus „claude setup-token“ einfügen (beginnt mit sk-ant-oat…), oder den Weg "
                "„Claude (Anthropic) — direkt“ wählen.")
    if t.startswith("sk-or-") or (t.startswith("sk-") and not t.startswith("sk-ant-")):
        return "Das ist kein Claude-Token. Bitte das Token aus „claude setup-token“ einfügen (sk-ant-oat…)."
    return None


def _env(token: str) -> Dict[str, str]:
    """Eine schlanke Umgebung - bewusst ohne die Geheimnisse des Backends."""
    try:
        os.makedirs(_HOME, mode=0o700, exist_ok=True)
    except OSError:
        pass
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": _HOME,
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "CLAUDE_CODE_OAUTH_TOKEN": token,
        # Das Paket aktualisiert das Image; im Container selbst nichts nachladen.
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    # Ein Proxy des Servers gilt auch fuer Claude Code.
    for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
                "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def flatten(messages: List[dict]) -> str:
    """Ein Gespraech in mehreren Runden als eine Eingabe.

    `claude -p` nimmt eine Nachricht; die frueheren Runden gehen als Verlauf
    davor mit, die letzte (mit dem Lagebericht) ist die Frage."""
    if not messages:
        return ""
    *earlier, last = messages
    if not earlier:
        return str(last.get("content") or "")
    lines = ["Bisheriger Verlauf des Gesprächs:"]
    for m in earlier:
        who = "Assistent" if m.get("role") == "assistant" else "Benutzer"
        lines.append(f"\n[{who}]\n{m.get('content') or ''}")
    lines.append("\n---\nAktuelle Nachricht des Benutzers:\n")
    lines.append(str(last.get("content") or ""))
    return "\n".join(lines)


def _error_text(data: dict) -> str:
    """Was Claude Code meldet - mit einem Hinweis, was zu tun ist."""
    status = data.get("api_error_status")
    kind = str(data.get("api_error_type") or "")
    text = str(data.get("result") or "").strip().rstrip(".") or "ohne nähere Angabe"
    low = text.lower()
    hint = ""
    if status in (401, 403) or "authentication" in kind or "authenticate" in low or "login" in low:
        hint = (" Das Token stimmt nicht oder ist abgelaufen (es gilt ein Jahr). Auf einem Rechner mit "
                "Claude Code „claude setup-token“ ausführen und das neue Token hier einfügen.")
    elif status == 429 or "limit" in low:
        hint = (" Das Nutzungslimit des Claude-Abos ist erreicht – es setzt sich nach einigen Stunden "
                "zurück. Bis dahin ein kleineres Modell (sonnet, haiku) wählen oder warten.")
    elif "model" in kind or "model" in low:
        hint = " Dieses Modell gibt es im Abo nicht – „sonnet“ oder „opus“ wählen."
    return f"Claude (Abo) meldet: {text}.{hint}"


async def run(token: str, model: str, system: str, prompt: str, *, web_search: bool = False,
              timeout: float = 240.0) -> dict:
    """Eine Anfrage an Claude Code. Liefert answer, model, usage, sources."""
    token = (token or "").strip()
    if not token:
        raise ValueError("Für „Claude-Abo“ fehlt das Token aus „claude setup-token“.")
    cli = find_cli()
    if not cli:
        raise RuntimeError(
            "Claude Code ist im Backend nicht installiert. Es kommt mit dem Backend-Image; schlug der "
            "Download beim letzten Update fehl (keine Verbindung zu downloads.claude.ai), RIMPERIO erneut "
            "aktualisieren oder das Backend neu bauen (docker compose build backend).")

    args = [cli, "-p", "--output-format", "json",
            "--model", (model or "sonnet").strip(),
            "--system-prompt", system or "",
            "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence",
            "--permission-mode", "dontAsk"]
    if web_search:
        args += ["--tools", "WebSearch", "--allowedTools", "WebSearch", "--max-turns", "12"]
    else:
        args += ["--tools", "", "--max-turns", "1"]

    async with _LOCK:
        workdir = tempfile.mkdtemp(prefix="rimperio-claude-")
        try:
            proc = await asyncio.create_subprocess_exec(
                *args, cwd=workdir, env=_env(token),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(proc.communicate(prompt.encode("utf-8")), timeout=timeout)
            except asyncio.TimeoutError as exc:
                proc.kill()
                await proc.wait()
                raise RuntimeError(f"Claude (Abo) hat nicht innerhalb von {timeout:.0f} Sekunden geantwortet.") from exc
            except asyncio.CancelledError:
                # Von aussen abgebrochen (Obergrenze im Analyse-Chat): Prozess nicht verwaisen lassen.
                proc.kill()
                raise
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    raw = out.decode("utf-8", "replace").strip()
    data: Any = None
    try:
        data = json.loads(raw.splitlines()[-1]) if raw else None
    except (ValueError, IndexError):
        data = None
    if not isinstance(data, dict):
        detail = (err.decode("utf-8", "replace").strip() or raw or "keine Ausgabe")[-400:]
        raise RuntimeError(f"Claude Code ist fehlgeschlagen (Code {proc.returncode}): {detail}")
    if data.get("is_error") or proc.returncode not in (0, None):
        raise RuntimeError(_error_text(data))

    answer = str(data.get("result") or "").strip()
    used = list((data.get("modelUsage") or {}).keys())
    sources: List[dict] = []
    if web_search:
        for url in _URL.findall(answer):
            url = url.rstrip(".,;:")
            if url not in [s["url"] for s in sources]:
                sources.append({"title": "", "url": url})
    return {"answer": answer, "model": used[0] if used else model, "usage": data.get("usage") or {},
            "sources": sources[:20]}


async def version() -> str:
    """Version von Claude Code (fuer den Test) - leer, wenn nicht installiert."""
    cli = find_cli()
    if not cli:
        return ""
    try:
        proc = await asyncio.create_subprocess_exec(
            cli, "--version", env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": _HOME,
                                   "DISABLE_AUTOUPDATER": "1"},
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
        return out.decode("utf-8", "replace").strip()
    except (OSError, asyncio.TimeoutError):
        return ""
