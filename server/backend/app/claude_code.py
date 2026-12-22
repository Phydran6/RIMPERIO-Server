# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - KI-Weg "Claude-Abo": das offizielle Claude Code (CLI)
#               im Backend, angemeldet mit dem eigenen Pro/Max-Abo statt API-Guthaben;
#               Anmelde-Assistent (claude setup-token im Pseudo-Terminal) und
#               Nutzungslimit des Abos (rate_limit_event aus stream-json)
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

**Anmelde-Assistent** (`LoginSession`): statt am eigenen Rechner ein Terminal
zu oeffnen, startet RIMPERIO `claude setup-token` selbst - unveraendert, in
einem Pseudo-Terminal. Den Anmeldelink, den Claude Code ausgibt, oeffnet man im
Browser; angemeldet wird bei Anthropic (claude.ai). Den Code, den Anthropic
danach zeigt, gibt RIMPERIO an Claude Code weiter, wie man ihn sonst ins
Terminal einfuegen wuerde. Claude Code gibt das Token aus, RIMPERIO speichert es.

**Nutzungslimit:** Claude Code meldet bei jeder Anfrage den Stand des Abo-Limits
(`rate_limit_event`: allowed / allowed_warning / rejected, Auslastung, Zeitpunkt
des Zuruecksetzens). Der letzte Stand liegt in `STATE`; ist das Limit erreicht,
lehnt RIMPERIO weitere Anfragen bis zum Zuruecksetzen sofort ab (`LimitReached`)
- genau wie die Claude-App.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import background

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
# Abo-Token in der Ausgabe von `claude setup-token`.
_TOKEN = re.compile(r"sk-ant-oat\d{2}-[A-Za-z0-9_\-]{20,}")
# Steuerzeichen des Terminals (Farben, Cursor, Hyperlinks).
_ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]")
# „You've hit your session limit · resets 3:45pm“ (Text, falls kein Ereignis kam)
_LIMIT_TEXT = re.compile(r"hit your (\w+) limit(?:\s*·\s*resets\s+([^\n.]+))?", re.I)


class LimitReached(RuntimeError):
    """Das Nutzungslimit des Abos ist erreicht - bis `resets_at` (UTC, epoch) geht nichts."""

    def __init__(self, message: str, resets_at: Optional[float] = None, kind: str = ""):
        super().__init__(message)
        self.resets_at = resets_at
        self.kind = kind


# Letzter bekannter Stand des Abos - von jeder Anfrage aktualisiert, von
# ai.py in der Datenbank gesichert (fuer Anzeige und nach einem Neustart).
STATE: Dict[str, Any] = {"status": "", "utilization": None, "resets_at": None, "kind": "",
                         "updated_at": None, "auth_error": ""}
# Wird nach jeder Aenderung von STATE aufgerufen (ai.py setzt ihn).
on_state: Optional[Callable[[Dict[str, Any]], Any]] = None


def _epoch(value: Any) -> Optional[float]:
    """resetsAt kommt als Zahl - Sekunden oder Millisekunden."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v / 1000.0 if v > 1e11 else v


def _utilization(value: Any) -> Optional[float]:
    """Auslastung in Prozent (0-100); Claude Code liefert 0-1 oder 0-100."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v * 100 if v <= 1.0 else v, 1)


def reset_text(resets_at: Optional[float], tz: str = "") -> str:
    """„um 15:45 Uhr“ bzw. „am Mo., 22.12. um 00:00 Uhr“ in der Zeitzone des Servers."""
    if not resets_at:
        return ""
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(tz or os.environ.get("TZ") or "Europe/Berlin")
    except Exception:                                               # defensiv
        zone = timezone.utc
    when = datetime.fromtimestamp(resets_at, tz=timezone.utc).astimezone(zone)
    now = datetime.now(tz=zone)
    if when.date() == now.date():
        return f"um {when:%H:%M} Uhr"
    days = ["Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa.", "So."]
    return f"am {days[when.weekday()]}, {when:%d.%m.} um {when:%H:%M} Uhr"


def limit_message(resets_at: Optional[float], kind: str = "") -> str:
    what = {"weekly": "Wochenlimit", "seven_day": "Wochenlimit", "opus": "Opus-Limit",
            "sonnet": "Sonnet-Limit"}.get((kind or "").lower(), "Nutzungslimit")
    when = reset_text(resets_at)
    tail = f" Wieder verfügbar {when}." if when else " Es setzt sich nach einigen Stunden zurück."
    return f"Dein Claude-{what} ist erreicht.{tail}"


def blocked() -> Optional[LimitReached]:
    """Limit erreicht und noch nicht zurueckgesetzt? Dann gar nicht erst fragen."""
    if STATE.get("status") == "rejected":
        reset = STATE.get("resets_at")
        if reset and reset > time.time():
            return LimitReached(limit_message(reset, STATE.get("kind", "")), reset, STATE.get("kind", ""))
    return None


def _set_state(**changes: Any) -> None:
    STATE.update(changes)
    STATE["updated_at"] = time.time()
    if on_state:
        try:
            result = on_state(dict(STATE))
            if asyncio.iscoroutine(result):
                background.spawn(result)
        except Exception as exc:                                    # defensiv
            logger.debug("Abo-Stand nicht gesichert: %s", exc)


def _track(info: dict) -> None:
    """rate_limit_event -> STATE."""
    status = str(info.get("status") or "")
    if not status:
        return
    _set_state(status=status, utilization=_utilization(info.get("utilization")),
               resets_at=_epoch(info.get("resetsAt") if "resetsAt" in info else info.get("resets_at")),
               kind=str(info.get("rateLimitType") or info.get("kind") or ""), auth_error="")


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
        hint = " Das Nutzungslimit des Claude-Abos ist erreicht – es setzt sich nach einigen Stunden zurück."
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

    limit = blocked()
    if limit:
        raise limit

    args = [cli, "-p", "--output-format", "stream-json", "--verbose",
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
    rate: Optional[dict] = None
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "rate_limit_event" and isinstance(event.get("rate_limit_info"), dict):
            rate = event["rate_limit_info"]
        elif event.get("type") == "result":
            data = event
    if rate:
        _track(rate)
    if not isinstance(data, dict):
        detail = (err.decode("utf-8", "replace").strip() or raw or "keine Ausgabe")[-400:]
        raise RuntimeError(f"Claude Code ist fehlgeschlagen (Code {proc.returncode}): {detail}")
    if data.get("is_error") or proc.returncode not in (0, None):
        _raise_for(data, rate)

    answer = str(data.get("result") or "").strip()
    used = list((data.get("modelUsage") or {}).keys())
    sources: List[dict] = []
    if web_search:
        for url in _URL.findall(answer):
            url = url.rstrip(".,;:")
            if url not in [s["url"] for s in sources]:
                sources.append({"title": "", "url": url})
    if not rate and STATE.get("status") == "rejected":
        _set_state(status="allowed")                 # ging wieder - Limit ist zurueckgesetzt
    if STATE.get("auth_error"):
        _set_state(auth_error="")
    return {"answer": answer, "model": used[0] if used else model, "usage": data.get("usage") or {},
            "sources": sources[:20], "rate_limit": public_state()}


def _raise_for(data: dict, rate: Optional[dict]) -> None:
    """Fehler eines Laufs: Limit erreicht -> LimitReached, Anmeldung -> merken, sonst Text."""
    text = str(data.get("result") or "")
    match = _LIMIT_TEXT.search(text)
    if (rate and rate.get("status") == "rejected") or match or data.get("api_error_status") == 429:
        kind = (match.group(1) if match else "") or STATE.get("kind", "")
        reset = STATE.get("resets_at") if rate else None
        if not reset or reset < time.time():
            reset = None
        _set_state(status="rejected", kind=kind, resets_at=reset)
        raise LimitReached(limit_message(reset, kind) + (
            "" if reset or not (match and match.group(2)) else f" (Claude: zurückgesetzt {match.group(2).strip()})"),
            reset, kind)
    message = _error_text(data)
    if data.get("api_error_status") in (401, 403) or "authenticat" in str(data.get("api_error_type") or ""):
        _set_state(auth_error=message)
    raise RuntimeError(message)


def public_state() -> Dict[str, Any]:
    """Stand des Abo-Limits fuer Oberflaeche und App."""
    reset = STATE.get("resets_at")
    status = STATE.get("status") or ""
    if status == "rejected" and reset and reset <= time.time():
        status = "allowed"                           # Zeit ist um - wieder frei
    return {
        "status": status or "unknown",
        "limited": status == "rejected",
        "warning": status == "allowed_warning",
        "utilization": STATE.get("utilization"),
        "resets_at": (datetime.fromtimestamp(reset, tz=timezone.utc).isoformat() if reset else None),
        "resets_text": reset_text(reset) if reset else "",
        "kind": STATE.get("kind") or "",
        "message": limit_message(reset, STATE.get("kind", "")) if status == "rejected" else "",
        "updated_at": (datetime.fromtimestamp(STATE["updated_at"], tz=timezone.utc).isoformat()
                       if STATE.get("updated_at") else None),
        "auth_error": STATE.get("auth_error") or "",
    }


def restore_state(saved: Optional[dict]) -> None:
    """Stand aus der Datenbank (nach einem Neustart)."""
    if isinstance(saved, dict):
        for key in STATE:
            if key in saved:
                STATE[key] = saved[key]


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


# =============================================================================
# Anmelde-Assistent: `claude setup-token` im Pseudo-Terminal
# =============================================================================
LOGIN_TTL = 15 * 60                # so lange wartet eine angefangene Anmeldung
_LOGINS: Dict[str, "LoginSession"] = {}


def _clean(raw: bytes) -> str:
    """Ausgabe des Terminals als Text: Cursor-Spruenge werden zu Leerzeichen."""
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"\x1b\[\d*[CG]", " ", text)
    text = _ANSI.sub("", text).replace("\r", "")
    return re.sub(r"[ \t]+", " ", text)


class LoginSession:
    """Eine Anmeldung: Claude Code zeigt den Link, wartet auf den Code, gibt das Token aus."""

    def __init__(self) -> None:
        self.id = uuid.uuid4().hex
        self.created = time.time()
        self.url = ""
        self.buf = b""
        self.pid: Optional[int] = None
        self.fd: Optional[int] = None
        self.home = ""

    # -- Terminal ---------------------------------------------------------------
    def _spawn(self, cli: str) -> None:
        import fcntl
        import pty
        import struct
        import termios
        self.home = tempfile.mkdtemp(prefix="rimperio-claude-login-")
        env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": self.home,
            "LANG": "C.UTF-8",
            "TERM": "dumb",
            # Kein Browser auf dem Server: Claude Code zeigt dann den Link.
            "BROWSER": "/bin/false",
            "DISABLE_AUTOUPDATER": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        }
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
                    "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS"):
            if os.environ.get(key):
                env[key] = os.environ[key]
        pid, fd = pty.fork()
        if pid == 0:                                                 # Kindprozess
            try:
                os.chdir(self.home)
                os.execve(cli, [cli, "setup-token"], env)
            finally:
                os._exit(127)
        # Breit genug, dass Link und Token nicht umbrechen.
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 1000, 0, 0))
        self.pid, self.fd = pid, fd

    def _read(self, seconds: float, until: Callable[[], bool]) -> None:
        import select
        end = time.time() + seconds
        while time.time() < end and self.fd is not None:
            ready, _, _ = select.select([self.fd], [], [], 0.3)
            if ready:
                try:
                    chunk = os.read(self.fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                self.buf += chunk
                if until():
                    return
            elif not self._alive():
                break

    def _alive(self) -> bool:
        if self.pid is None:
            return False
        try:
            done, _ = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return False
        return done == 0

    def _find_url(self) -> str:
        link = re.search(rb"\x1b\]8;[^;]*;(https://[^\x07\x1b]+)", self.buf)
        if link:
            return link.group(1).decode("utf-8", "replace")
        plain = re.search(r"https://claude\.(?:ai|com)/\S+", _clean(self.buf))
        return plain.group(0) if plain else ""

    def close(self) -> None:
        if self.pid:
            try:
                os.kill(self.pid, 9)
                os.waitpid(self.pid, 0)
            except (OSError, ChildProcessError):
                pass
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.pid = self.fd = None
        if self.home:
            shutil.rmtree(self.home, ignore_errors=True)
            self.home = ""

    # -- Ablauf -----------------------------------------------------------------
    def start_blocking(self, cli: str) -> str:
        self._spawn(cli)
        self._read(45, lambda: bool(self._find_url()) and b"Paste" in self.buf)
        self.url = self._find_url()
        if not self.url:
            tail = _clean(self.buf).strip()[-300:]
            self.close()
            raise RuntimeError("Claude Code hat keinen Anmeldelink ausgegeben"
                               + (f": {tail}" if tail else " – keine Verbindung zu claude.ai?"))
        return self.url

    def _submit(self, code: str) -> None:
        """Code eintippen und mit Enter absenden - in zwei getrennten Schritten.

        Kommen Code und Enter in einem Stueck an, haelt Claude Code beides fuer
        eingefuegten Text: das Enter landet im Eingabefeld, und nichts passiert.
        Deshalb erst warten, bis der Code angezeigt wird, dann Enter allein."""
        assert self.fd is not None
        before = len(self.buf)
        os.write(self.fd, code.encode("utf-8"))
        self._read(10, lambda: len(self.buf) > before)
        self._read(0.6, lambda: False)                # Anzeige fertig zeichnen lassen
        for _ in range(3):
            before = len(self.buf)
            os.write(self.fd, b"\r")
            self._read(5, lambda: len(self.buf) > before)
            if len(self.buf) > before or not self._alive():
                return                                # Claude Code reagiert

    def finish_blocking(self, code: str) -> str:
        if self.fd is None:
            raise RuntimeError("Diese Anmeldung ist abgelaufen – bitte neu starten.")
        start = len(self.buf)
        self._submit(code.strip())

        def done() -> bool:
            text = _clean(self.buf[start:])
            return bool(_TOKEN.search(text)) or "OAuth error" in text or "Press Enter to retry" in text
        if not done():
            self._read(90, done)
        # Das Token kann in mehreren Stuecken kommen - kurz nachlesen.
        self._read(1.5, lambda: False)
        text = _clean(self.buf[start:])
        token = _TOKEN.search(text)
        self.close()
        if token:
            return token.group(0)
        if "OAuth error" in text or "retry" in text:
            raise ValueError("Der Code wurde nicht angenommen. Er muss vollständig kopiert und innerhalb weniger "
                             "Minuten eingefügt werden – Anmeldung bitte neu starten.")
        raise RuntimeError("Claude Code hat kein Token ausgegeben: " + (text.strip()[-300:] or "keine Ausgabe"))


def _sweep_logins() -> None:
    for key, session in list(_LOGINS.items()):
        if time.time() - session.created > LOGIN_TTL:
            session.close()
            _LOGINS.pop(key, None)


async def login_start() -> dict:
    """Startet `claude setup-token` und liefert den Anmeldelink."""
    _sweep_logins()
    cli = find_cli()
    if not cli:
        raise RuntimeError("Claude Code ist im Backend nicht installiert – RIMPERIO aktualisieren.")
    # Nur eine Anmeldung zur Zeit; eine alte wird beendet.
    for key, old in list(_LOGINS.items()):
        old.close()
        _LOGINS.pop(key, None)
    session = LoginSession()
    url = await asyncio.to_thread(session.start_blocking, cli)
    _LOGINS[session.id] = session
    return {"login_id": session.id, "url": url, "expires_in": LOGIN_TTL}


async def login_finish(login_id: str, code: str) -> str:
    """Gibt den Code an Claude Code weiter und liefert das Token."""
    _sweep_logins()
    session = _LOGINS.pop(login_id or "", None)
    if not session:
        raise ValueError("Diese Anmeldung ist abgelaufen oder unbekannt – bitte neu starten.")
    if not (code or "").strip():
        session.close()
        raise ValueError("Bitte den Code von der Claude-Seite einfügen.")
    try:
        return await asyncio.to_thread(session.finish_blocking, code)
    finally:
        session.close()


def login_cancel(login_id: str) -> None:
    session = _LOGINS.pop(login_id or "", None)
    if session:
        session.close()
