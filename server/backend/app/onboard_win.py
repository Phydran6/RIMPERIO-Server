# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     0.8.0
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Windows-Server per IP einbinden (ueber WinRM).
# ==============================================================================
"""
Einen Windows-Rechner (vor allem Windows Server) ueber seine IP einbinden,
ohne dort von Hand etwas zu tun - das Gegenstueck zu app/onboard.py (Linux/SSH).

Weg: WinRM mit PowerShell Remoting (PSRP, Bibliothek ``pypsrp``), angemeldet
per Negotiate/NTLM mit einem Administratorkonto.

Was passiert
------------
1. **Erreichbarkeit pruefen** (``probe``): WinRM ueber HTTPS (5986) und/oder
   HTTP (5985). Bei HTTPS wird das Zertifikat geholt - noch ohne Anmeldung.
2. **Zertifikat bestaetigen.** Wie beim SSH-Hostschluessel: Der Administrator
   vergleicht den Fingerabdruck (SHA-1 = ``CertificateThumbprint`` aus
   ``winrm enumerate winrm/config/listener``) und bestaetigt. Danach wird
   genau dieses Zertifikat erwartet (SHA-256, ``assert_fingerprint`` von
   urllib3) - ein anderes bricht die Verbindung ab, bevor Zugangsdaten
   fliessen. Selbstsignierte Zertifikate sind damit kein Problem.
   **HTTP (5985)** geht nur mit ausdruecklicher Zustimmung: Der Inhalt ist
   per NTLM verschluesselt, die Gegenstelle aber nicht nachweisbar.
3. **Anmelden und pruefen**: Administrator? PowerShell ab 4? 64-Bit?
4. **RIMPERIO-Agent einrichten**: ``install-agent.ps1`` kommt vom Server (nicht
   aus dem Netz), wird ueber die Sitzung nach ``%TEMP%`` geschrieben und mit
   einer Einladung ausgefuehrt, danach wieder geloescht. Das Programm laedt
   das Zielsystem selbst aus dem GitHub-Release.
5. **Dienst pruefen** (``rimperio-agent`` laeuft?) und **warten**, bis der
   Agent sich anmeldet und Logs aus dem Ereignisprotokoll ankommen.

Zugangsdaten leben wie beim Linux-Weg nur fuer diesen Vorgang (``Credentials``,
am Ende ``wipe()``); Tagebuch und Datenbank sehen sie nie. Die Einladung gilt
eine Stunde fuer genau eine Anmeldung.

Voraussetzungen auf dem Ziel: WinRM an (Windows Server ab 2012: Standard;
sonst ``Enable-PSRemoting -Force``), Firewall offen fuer 5986/5985 vom
RIMPERIO-Server, ein Konto mit Administratorrechten. Lokale Administratoren
ausser dem eingebauten "Administrator" bekommen ueber das Netz nur ein
gefiltertes Token (UAC) - dafuer ``LocalAccountTokenFilterPolicy = 1`` oder
ein Domaenenkonto nehmen.

Testbarkeit: Die PSRP-Aufrufe laufen ueber ``WinSession``; die Tests schieben
eine Attrappe unter.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import logging
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Protocol

from . import journal
from .onboard import (STATES, Credentials, OnboardError, OnboardState, _await_delivery,
                      _fail, _lock_for, _prepare, _rmm_enrolled, is_running)

logger = logging.getLogger("rimperio.onboard.win")

WINRM_HTTPS = 5986
WINRM_HTTP = 5985

# Installer im Host-Installationsverzeichnis und ein Text, der sicher darin steht.
WIN_INSTALLER = ("agent/installer/windows/install-agent.ps1",
                 "Schnelle Einrichtung eines Windows-Agents")
AGENT_SERVICE = "rimperio-agent"
MIN_PS_MAJOR = 4

# Standort: wird als Argument an powershell.exe gereicht - keine Anfuehrungszeichen.
SITE_RE = re.compile(r"^[\w .,()+\-]{1,64}$")
FP_RE = re.compile(r"^([0-9A-Fa-f]{2}:?){32}$")


def valid_site(site: str) -> bool:
    return bool(SITE_RE.match(site or "")) and site.strip() == site


def normalize_fingerprint(value: str) -> str:
    """SHA-256 als "AB:CD:…" (Grossbuchstaben). Leer, wenn es keiner ist."""
    raw = (value or "").strip().replace(" ", "")
    if not FP_RE.match(raw):
        return ""
    raw = raw.replace(":", "").upper()
    return ":".join(raw[i:i + 2] for i in range(0, len(raw), 2))


def _colon_hex(digest: bytes) -> str:
    return ":".join(f"{b:02X}" for b in digest)


# =============================================================================
# Ohne Anmeldung: Ports und Zertifikat
# =============================================================================
def cert_info(der: bytes) -> dict:
    """Fingerabdruecke und Eckdaten eines Zertifikats (DER)."""
    info: Dict[str, Any] = {
        "sha256": _colon_hex(hashlib.sha256(der).digest()),
        # So zeigt Windows den "Fingerabdruck" (Thumbprint) an.
        "thumbprint": hashlib.sha1(der).hexdigest().upper(),
        "subject": "", "issuer": "", "not_after": "", "self_signed": None,
    }
    try:
        from cryptography import x509

        cert = x509.load_der_x509_certificate(der)
        info["subject"] = cert.subject.rfc4514_string()
        info["issuer"] = cert.issuer.rfc4514_string()
        after = getattr(cert, "not_valid_after_utc", None) or cert.not_valid_after
        info["not_after"] = after.strftime("%Y-%m-%d")
        info["self_signed"] = cert.subject == cert.issuer
    except Exception as exc:   # Anzeige ist Beiwerk - der Fingerabdruck zaehlt
        logger.debug("Zertifikat nicht lesbar: %s", exc)
    return info


def read_certificate(host: str, port: int = WINRM_HTTPS, timeout: float = 6.0) -> dict:
    """Holt das TLS-Zertifikat des WinRM-Listeners - ohne Pruefung, ohne Anmeldung."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise OnboardError("Der WinRM-Listener hat kein Zertifikat geschickt.")
    return cert_info(der)


def _port_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(host: str, timeout: float = 4.0) -> dict:
    """Welche WinRM-Wege offen sind; bei HTTPS mit Zertifikat. Blockiert."""
    out: Dict[str, Any] = {"host": host, "https": None, "http": False, "https_error": ""}
    if _port_open(host, WINRM_HTTPS, timeout):
        try:
            out["https"] = read_certificate(host, WINRM_HTTPS, timeout)
        except Exception as exc:
            out["https_error"] = f"Port {WINRM_HTTPS} offen, aber kein TLS: {exc}"
    out["http"] = _port_open(host, WINRM_HTTP, timeout)
    return out


# =============================================================================
# PowerShell-Sitzung
# =============================================================================
@dataclass
class PsResult:
    output: List[Any] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def text(self) -> str:
        return "\n".join(str(o) for o in self.output if o is not None).strip()

    def json(self) -> dict:
        """Das letzte Ausgabeobjekt als JSON (die Skripte enden mit ConvertTo-Json)."""
        for item in reversed(self.output):
            if isinstance(item, str) and item.strip().startswith("{"):
                try:
                    return json.loads(item)
                except ValueError:
                    break
        raise OnboardError("Unerwartete Antwort von PowerShell: "
                           + (self.text[-300:] or "; ".join(self.errors)[-300:] or "leer"))


class WinSession(Protocol):
    def invoke(self, script: str, params: Optional[Dict[str, Any]] = None,
               timeout: float = 60.0) -> PsResult: ...
    def close(self) -> None: ...


def pin_session_builder(transport: Any, sha256: str) -> None:
    """Haengt an pypsrp eine Zertifikatsbindung: nur genau dieses Zertifikat.

    pypsrp baut seine requests-Sitzung selbst; danach wird fuer https:// ein
    Adapter eingesetzt, der urllib3 ``assert_fingerprint`` mitgibt. Passt der
    Fingerabdruck nicht, bricht der TLS-Aufbau ab - vor der Anmeldung.
    """
    import requests

    expected = sha256.replace(":", "").lower()

    class _PinnedAdapter(requests.adapters.HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            kwargs["assert_fingerprint"] = expected
            return super().init_poolmanager(*args, **kwargs)

    original = transport._build_session

    def build():
        session = original()
        # Keine CA-Datei aus der Umgebung (REQUESTS_CA_BUNDLE) - es zaehlt nur der Fingerabdruck.
        session.trust_env = False
        retries = session.get_adapter("https://dummy").max_retries
        session.mount("https://", _PinnedAdapter(max_retries=retries))
        return session

    transport._build_session = build


class PypsrpSession:
    """PSRP ueber WinRM. Alle Methoden blockieren - im Executor nutzen."""

    def __init__(self, host: str, port: int, credentials: Credentials, *,
                 use_tls: bool, cert_sha256: str = "", connect_timeout: int = 15) -> None:
        from pypsrp.powershell import RunspacePool
        from pypsrp.wsman import WSMan

        if use_tls and not cert_sha256:
            raise OnboardError("Ohne bestätigtes Zertifikat keine HTTPS-Verbindung.")
        self._wsman = WSMan(
            host, port=port, ssl=use_tls, username=credentials.username,
            password=credentials.password, auth="negotiate",
            # Pruefung uebernimmt die Bindung an den bestaetigten Fingerabdruck.
            cert_validation=False,
            # Ueber HTTP immer Nachrichtenverschluesselung (NTLM/Kerberos).
            encryption="auto" if use_tls else "always",
            no_proxy=True, connection_timeout=connect_timeout,
            operation_timeout=20, read_timeout=30)
        if use_tls:
            pin_session_builder(self._wsman.transport, cert_sha256)
        self._pool = RunspacePool(self._wsman)
        try:
            self._pool.open()
        except Exception:
            self.close()
            raise

    def invoke(self, script: str, params: Optional[Dict[str, Any]] = None,
               timeout: float = 60.0) -> PsResult:
        from pypsrp.complex_objects import PSInvocationState
        from pypsrp.powershell import PowerShell

        ps = PowerShell(self._pool)
        ps.add_script(script)
        if params:
            ps.add_parameters(params)
        ps.begin_invoke()
        deadline = time.monotonic() + timeout
        while ps.state == PSInvocationState.RUNNING:
            if time.monotonic() > deadline:
                try:
                    ps.stop()
                except Exception:
                    pass
                raise OnboardError(f"Zeitüberschreitung nach {int(timeout)} s auf dem Zielsystem.")
            ps.poll_invoke()
        errors = [str(e) for e in ps.streams.error] if ps.had_errors else []
        return PsResult(output=list(ps.output), errors=errors)

    def close(self) -> None:
        try:
            self._pool.close()
        except Exception:
            pass
        try:
            self._wsman.close()
        except Exception:
            pass


SessionFactory = Callable[[str, int, Credentials, bool, str], WinSession]


def _default_factory(host: str, port: int, creds: Credentials, use_tls: bool,
                     cert_sha256: str) -> WinSession:
    return PypsrpSession(host, port, creds, use_tls=use_tls, cert_sha256=cert_sha256)


def explain_connect_error(exc: Exception, port: int) -> str:
    """Fehler beim Verbinden in eine Meldung mit Abhilfe uebersetzen."""
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    if "fingerprint" in low:
        return ("Das Zertifikat des Zielsystems weicht vom bestätigten ab — Vorgang abgebrochen, "
                "es wurden keine Zugangsdaten gesendet.")
    if "401" in low or "authenticationerror" in low or "logon failure" in low:
        return ("Anmeldung abgelehnt (Benutzer oder Passwort). Domänenkonto als DOMÄNE\\benutzer, "
                "lokales Konto nur mit Namen (z. B. Administrator).")
    if "access is denied" in low or "zugriff verweigert" in low or "accessdenied" in low:
        return ("Zugriff über WinRM verweigert. Das Konto muss Administrator sein. Lokale Administratoren "
                "außer dem eingebauten „Administrator“ brauchen auf dem Ziel "
                "LocalAccountTokenFilterPolicy = 1 — oder ein Domänenkonto nehmen.")
    if "certificate verify failed" in low or "sslerror" in low:
        return f"TLS-Verbindung zu Port {port} fehlgeschlagen: {text[:200]}"
    if "timed out" in low or "timeout" in low:
        return f"Keine Antwort auf Port {port} (Firewall?)."
    if "refused" in low or "connection" in low:
        return (f"WinRM auf Port {port} nicht erreichbar. Auf dem Server „Enable-PSRemoting -Force“ "
                "ausführen und die Firewall für den RIMPERIO-Server öffnen.")
    return f"WinRM-Verbindung fehlgeschlagen: {text[:300]}"


# =============================================================================
# PowerShell-Skripte (laufen auf dem Ziel)
# =============================================================================
INFO_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
try { $os = Get-CimInstance Win32_OperatingSystem; $cs = Get-CimInstance Win32_ComputerSystem }
catch { $os = Get-WmiObject Win32_OperatingSystem; $cs = Get-WmiObject Win32_ComputerSystem }
$svc = Get-Service -Name 'rimperio-agent' -ErrorAction SilentlyContinue
[pscustomobject]@{
    Admin = [bool]$admin
    User = $id.Name
    Computer = $env:COMPUTERNAME
    Domain = [string]$cs.Domain
    PartOfDomain = [bool]$cs.PartOfDomain
    Os = [string]$os.Caption
    Build = [string]$os.BuildNumber
    Is64 = [Environment]::Is64BitOperatingSystem
    PsMajor = $PSVersionTable.PSVersion.Major
    Ps = $PSVersionTable.PSVersion.ToString()
    Agent = $(if ($svc) { [string]$svc.Status } else { '' })
} | ConvertTo-Json -Compress
"""

# Schreibt den Installer nach %TEMP%, fuehrt ihn in einem eigenen powershell.exe
# aus (sauberer Exit-Code, "exit"/"throw" im Installer beenden nicht die
# Sitzung) und loescht ihn wieder - auch im Fehlerfall, denn im Aufruf steht die
# Einladung. Werte kommen als Parameter, nie in den Skripttext.
INSTALL_SCRIPT = r"""
param([string]$Content, [string]$Server, [string]$Secret, [string]$Site, [bool]$Insecure,
      [string]$ExeUrl, [string]$ExeSha256, [string]$TraySha256)
$ErrorActionPreference = 'Stop'
$path = Join-Path $env:TEMP ('rimperio-install-' + [guid]::NewGuid().ToString('N').Substring(0, 12) + '.ps1')
[IO.File]::WriteAllText($path, $Content, (New-Object Text.UTF8Encoding $true))
$code = -1
$out = ''
try {
    $argv = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $path,
              '-Server', $Server, '-Secret', $Secret, '-Site', $Site)
    if ($Insecure) { $argv += '-Insecure' }
    if ($ExeUrl) { $argv += @('-ExeUrl', $ExeUrl, '-ExeSha256', $ExeSha256, '-TraySha256', $TraySha256) }
    # Windows PowerShell 5.1 macht aus stderr bei 2>&1 Fehlerobjekte - mit
    # 'Stop' braeche schon die erste Warnung ab.
    $ErrorActionPreference = 'Continue'
    $out = & "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" @argv 2>&1 | Out-String
    $code = $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
}
[pscustomobject]@{ Exit = $code; Output = $out } | ConvertTo-Json -Compress
"""

SERVICE_SCRIPT = r"""
$s = $null
try { $s = Get-CimInstance Win32_Service -Filter "Name='rimperio-agent'" } catch {
      $s = Get-WmiObject Win32_Service -Filter "Name='rimperio-agent'" }
if ($s) { [pscustomobject]@{ State = [string]$s.State; Account = [string]$s.StartName;
                             StartMode = [string]$s.StartMode } | ConvertTo-Json -Compress }
else { '{}' }
"""


def _mask(text: str, *secrets_: str) -> str:
    for value in secrets_:
        if value:
            text = text.replace(value, "•••")
    return text


# =============================================================================
# Blockierender WinRM-Teil
# =============================================================================
def _run_winrm(device: dict, creds: Credentials, *, port: int, use_tls: bool, cert_sha256: str,
               rmm_token: str, server: dict, site: str, state: OnboardState,
               factory: SessionFactory = _default_factory,
               installer_source: Optional[Callable[[], str]] = None) -> str:
    """Verbindet, prueft, installiert. Gibt den Rechnernamen zurueck (wie der Agent ihn meldet)."""
    host = device["ip_address"]
    session: Optional[WinSession] = None
    try:
        # Vorab lesen: fehlt der Installer, aendert sich auf dem Ziel nichts.
        content = (installer_source or _installer_source)()
        try:
            session = factory(host, port, creds, use_tls, cert_sha256)
        except OnboardError:
            raise
        except Exception as exc:
            raise OnboardError(explain_connect_error(exc, port)) from exc
        state.step(f"Verbunden und angemeldet (WinRM über {'HTTPS' if use_tls else 'HTTP'}, Port {port})")

        info = session.invoke(INFO_SCRIPT, timeout=60).json()
        computer = str(info.get("Computer") or "").strip() or host
        state.agent_hostname = computer
        domain = f" · Domäne {info['Domain']}" if info.get("PartOfDomain") and info.get("Domain") else ""
        state.step(f"Erkannt: {info.get('Os') or 'Windows'} (Build {info.get('Build') or '?'}), "
                   f"{computer}{domain}, PowerShell {info.get('Ps') or '?'}")
        if not info.get("Admin"):
            raise OnboardError(
                f"Das Konto {info.get('User') or creds.username} hat in dieser Sitzung keine "
                "Administratorrechte. Domänen-Administrator oder den eingebauten Administrator nehmen "
                "(andere lokale Administratoren brauchen LocalAccountTokenFilterPolicy = 1).")
        state.step("Administratorrechte bestätigt")
        try:
            ps_major = int(info.get("PsMajor") or 0)
        except (TypeError, ValueError):
            ps_major = 0
        if ps_major < MIN_PS_MAJOR:
            raise OnboardError(f"PowerShell {info.get('Ps') or '?'} ist zu alt — nötig ist mindestens "
                               f"{MIN_PS_MAJOR}.0 (Windows Management Framework 5.1 installieren).")
        if info.get("Is64") is False:
            raise OnboardError("32-Bit-Windows wird nicht unterstützt — den Agent gibt es nur für 64 Bit.")
        if info.get("Agent"):
            state.step(f"Der RIMPERIO-Agent ist schon da (Dienst: {info['Agent']}) — wird neu eingerichtet")

        state.phase = "RIMPERIO-Agent wird eingerichtet (lädt das Programm aus dem GitHub-Release)…"
        result = session.invoke(INSTALL_SCRIPT, {
            "Content": content, "Server": f"https://{server['fqdn']}", "Secret": rmm_token,
            "Site": site, "Insecure": bool(server.get("insecure")),
            **{k.lstrip("-"): v for k, v in (server.get("windows_args") or {}).items()},
        }, timeout=420)
        if not result.ok and not result.output:
            raise OnboardError("Der Installer ließ sich nicht starten:\n"
                               + _mask("\n".join(result.errors)[-1500:], rmm_token))
        outcome = result.json()
        output = _mask(str(outcome.get("Output") or ""), rmm_token)
        if outcome.get("Exit") != 0:
            tail = "\n".join(output.strip().splitlines()[-8:])
            logger.warning("Einbinden (Windows): Installer fehlgeschlagen (Exit %s):\n%s",
                           outcome.get("Exit"), output[-4000:])
            raise OnboardError(f"Der Installer des RIMPERIO-Agents ist fehlgeschlagen "
                               f"(Exit {outcome.get('Exit')}):\n{tail}")
        state.step("RIMPERIO-Agent installiert (C:\\Program Files\\RIMPERIO Agent)")

        svc = session.invoke(SERVICE_SCRIPT, timeout=60).json()
        if svc.get("State") == "Running":
            state.step(f"Dienst „{AGENT_SERVICE}“ läuft (Konto: {svc.get('Account') or '?'}, "
                       f"Start: {svc.get('StartMode') or '?'})")
        else:
            state.step(f"Achtung: Der Dienst „{AGENT_SERVICE}“ läuft nicht "
                       f"({svc.get('State') or 'nicht gefunden'}) — bitte auf dem System prüfen.", ok=False)
        return computer
    finally:
        if session is not None:
            session.close()


def _installer_source() -> str:
    """install-agent.ps1 aus dem Host-Installationsverzeichnis (wie beim Linux-Weg)."""
    from . import onboard

    try:
        return onboard._installer_source(*WIN_INSTALLER)
    except OnboardError:
        raise OnboardError(
            f"Der Windows-Installer ließ sich auf dem Server nicht finden ({WIN_INSTALLER[0]}). "
            "Im gehärteten Betrieb ist das automatische Einbinden nicht möglich — bitte den "
            "Einzeiler von Hand nutzen.")


# =============================================================================
# Ablauf (async)
# =============================================================================
async def start(device_id: int, creds: Credentials, *, port: int, use_tls: bool, cert_sha256: str,
                actor: str, source_ip: str, site: str = "Standard",
                factory: SessionFactory = _default_factory) -> bool:
    """Startet das Einbinden im Hintergrund. False, wenn fuer dieses Geraet schon einer laeuft."""
    from . import onboard

    lock = _lock_for(device_id)
    if lock.locked() or is_running(device_id):
        creds.wipe()
        return False
    STATES[device_id] = OnboardState(device_id=device_id)
    task = asyncio.create_task(_orchestrate(
        device_id, creds, port=port, use_tls=use_tls, cert_sha256=cert_sha256,
        actor=actor, source_ip=source_ip, site=site, factory=factory))
    onboard._tasks.add(task)
    task.add_done_callback(onboard._tasks.discard)
    return True


async def _orchestrate(device_id: int, creds: Credentials, *, port: int, use_tls: bool,
                       cert_sha256: str, actor: str, source_ip: str, site: str,
                       factory: SessionFactory) -> None:
    from .database import async_session

    state = STATES[device_id]
    started = time.monotonic()
    async with _lock_for(device_id):
        try:
            async with async_session() as session:
                device, _, rmm_token, server = await _prepare(
                    session, device_id, actor, with_rmm=True, platform="windows")

            loop = asyncio.get_running_loop()
            hostname = await loop.run_in_executor(None, functools.partial(
                _run_winrm, device, creds, port=port, use_tls=use_tls, cert_sha256=cert_sha256,
                rmm_token=rmm_token, server=server, site=site, state=state, factory=factory))

            state.phase = "Warte, bis der Agent sich meldet…"
            delivering = await _await_delivery(hostname, device["ip_address"])
            rmm_ok = await _rmm_enrolled(hostname)
            state.step("RIMPERIO-Agent angemeldet — erscheint unter Geräte → Rechner" if rmm_ok
                       else "Der Agent ist installiert, aber auf dem Server noch nicht als angemeldet zu sehen.",
                       ok=rmm_ok)
            state.step("Logs aus dem Ereignisprotokoll kommen an" if delivering
                       else "Es kam noch keine Logzeile an — das kann einen Moment dauern.", ok=delivering)
            state.ok = True
            state.step("Eingebunden")

            async with async_session() as session:
                await journal.record(
                    session, category="discovery", event="onboard.ok",
                    message=f"{hostname} ({device['ip_address']}) per WinRM eingebunden (RIMPERIO-Agent).",
                    actor=actor, source_ip=source_ip, target=hostname, ok=True,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    detail={"delivering": delivering, "rmm": rmm_ok, "has_name": server["has_name"],
                            "transport": "https" if use_tls else "http", "port": port,
                            "platform": "windows"})
            logger.info("Einbinden (Windows): %s (%s) fertig - Logs: %s, RMM: %s",
                        hostname, device["ip_address"], delivering, rmm_ok)
        except OnboardError as exc:
            await _fail(state, device_id, actor, source_ip, str(exc))
        except Exception as exc:
            logger.exception("Einbinden (Windows) fehlgeschlagen")
            await _fail(state, device_id, actor, source_ip, f"Unerwarteter Fehler: {exc}")
        finally:
            creds.wipe()
            state.running = False
            state.finished_at = datetime.utcnow().isoformat()
