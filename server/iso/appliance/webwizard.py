# ---------------------------------------------------------------------------
# Datei:        server/iso/appliance/webwizard.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.28.21.00.00
# Beschreibung: Web-Assistent der RIMPERIO-Appliance (Port 8443).
#
#   Nur Python-Standardbibliothek - auf dem frisch installierten System ist
#   noch nichts anderes da. Der Assistent fragt dasselbe wie die Konsole und
#   ruft dasselbe Backend auf (rimperio-appliance apply), aendert also selbst
#   nichts am System.
#
#   Erste Frage ist die Betriebsart: Einzelserver (Standalone), Knoten 1
#   eines neuen Clusters oder Knoten 2 (Beitritt). Erst danach kommen
#   Hostname, Zeit, Passwort, die Module (RMM, MDM, LogM) usw.
#
#   Schutz:
#     * HTTPS mit selbst signiertem Zertifikat (beim Erststart erzeugt).
#     * Einmalcode aus /etc/issue (nur auf der Konsole sichtbar); verglichen
#       wird nur der SHA-256-Wert, in konstanter Zeit.
#     * Nach 5 Fehlversuchen 5 Minuten Sperre, nach 30 bleibt der Assistent
#       gesperrt (Neustart des Dienstes oder Konsole).
#     * Sitzung als Zufallswert im Cookie (HttpOnly, Secure, SameSite=Strict),
#       jedes Formular traegt zusaetzlich ein CSRF-Token.
#     * Strenge Kopfzeilen (CSP ohne Skripte, kein Framing, kein Cache).
#   Nach "Abschliessen" beendet sich der Dienst; Port 8443 ist dann zu.
# ---------------------------------------------------------------------------
"""RIMPERIO-Appliance: Einrichtung im Browser."""

import hashlib
import hmac
import html
import os
import re
import secrets
import ssl
import subprocess
import tempfile
import threading
import time
import zoneinfo
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

STATE = os.environ.get("RIMPERIO_APPLIANCE_STATE", "/etc/rimperio-appliance")
TOOL = os.environ.get("RIMPERIO_APPLIANCE_TOOL", "/usr/local/sbin/rimperio-appliance")
LOG = "/var/log/rimperio-appliance.log"
PORT = int(os.environ.get("RIMPERIO_WIZARD_PORT", "8443"))
SESSION_TTL = 2 * 3600
CODE_TTL = 24 * 3600      # wie rimperio-appliance: danach zeigt die Konsole einen neuen Code
MAX_BODY = 16 * 1024

FQDN_RE = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
NTP_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
PATH_RE = {"smb": re.compile(r"^//[A-Za-z0-9._-]+/[A-Za-z0-9._/$-]+$"),
           "nfs": re.compile(r"^[A-Za-z0-9._-]+:/[A-Za-z0-9._/-]+$")}

_lock = threading.Lock()
_sessions = {}            # token -> (ablauf, csrf)
_fails = {"count": 0, "total": 0, "until": 0.0}


BETRIEB = {
    "none": "Einzelserver (Standalone)",
    "create": "Cluster – Knoten 1 (neuen Cluster anlegen)",
    "join": "Cluster – Knoten 2 (einem Cluster beitreten)",
}


# Module: mindestens eines. Beim Beitritt gilt die Auswahl von Knoten 1.
MODULE = {
    "rmm": "RMM – Rechner und Netz: Agents, Alarme, Updates, Fernzugriff, SNMP, Proxmox, NAS, FRITZ!Box",
    "mdm": "MDM – Handys und Tablets, Kindersicherung",
    "logs": "LogM – Logmanagement: Syslog-Empfang, Logs der Rechner",
}


def _read(name, default=""):
    try:
        with open(os.path.join(STATE, name), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return default


def _exists(name):
    return os.path.exists(os.path.join(STATE, name))


def _mode():
    return _read("install-mode", "deploy") or "deploy"


def check_code(code):
    """Einmalcode pruefen - mit Sperre nach Fehlversuchen."""
    expected = _read("setup-code.sha256")
    now = time.time()
    try:
        if now - os.path.getmtime(os.path.join(STATE, "setup-code.sha256")) > CODE_TTL:
            return False, "Der Einmalcode ist abgelaufen - den neuen Code zeigt die Konsole der VM."
    except OSError:
        return False, "Kein Einmalcode vorhanden - bitte auf der Konsole weitermachen."
    with _lock:
        if _fails["total"] >= 30:
            return False, "Zu viele Fehlversuche - der Assistent ist gesperrt. Bitte auf der Konsole weitermachen."
        if now < _fails["until"]:
            return False, f"Gesperrt - noch {int(_fails['until'] - now)} s."
        given = (code or "").strip().upper().replace(" ", "")
        if len(given) == 8:
            given = given[:4] + "-" + given[4:]
        digest = hashlib.sha256(given.encode()).hexdigest()
        if expected and hmac.compare_digest(digest, expected):
            _fails["count"] = 0
            return True, ""
        _fails["count"] += 1
        _fails["total"] += 1
        if _fails["count"] >= 5:
            _fails["count"] = 0
            _fails["until"] = now + 300
        return False, "Der Code stimmt nicht."


def new_session():
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with _lock:
        _sessions[token] = (time.time() + SESSION_TTL, csrf)
    return token, csrf


def session_of(headers):
    cookie = SimpleCookie(headers.get("Cookie", ""))
    morsel = cookie.get("rw")
    if not morsel:
        return None
    with _lock:
        entry = _sessions.get(morsel.value)
        if not entry or entry[0] < time.time():
            _sessions.pop(morsel.value, None)
            return None
        return morsel.value, entry[1]


def validate(form):
    """Dieselben Regeln wie rimperio-appliance (dort wird noch einmal geprueft)."""
    def one(key, default=""):
        return (form.get(key) or [default])[0].strip()

    answers, errors = {}, []
    fqdn = one("fqdn").lower()
    if not FQDN_RE.match(fqdn) or len(fqdn) > 253:
        errors.append("Hostname: vollständiger Name, z. B. rimperio-n1.firma.local")
    tz = one("timezone", "Europe/Berlin")
    if tz not in zoneinfo.available_timezones():
        errors.append("Unbekannte Zeitzone.")
    ntp = " ".join(one("ntp").split())
    if not ntp or not all(NTP_RE.match(s) for s in ntp.split()):
        errors.append("Mindestens ein gültiger NTP-Server ist Pflicht.")
    pw, pw2 = one("os_password"), one("os_password2")
    if pw != pw2:
        errors.append("Die Passwörter stimmen nicht überein.")
    elif len(pw) < 20 or not re.search(r"[A-Za-z]", pw) or not re.search(r"[0-9]", pw) \
            or not pw.isprintable():
        errors.append("Passwort: mindestens 20 Zeichen, Buchstaben und Ziffern.")
    ufw = one("ufw", "off")
    cluster = one("cluster")
    if ufw not in ("on", "off"):
        errors.append("Ungültige Auswahl.")
    if cluster not in BETRIEB:
        errors.append("Bitte zuerst die Betriebsart wählen: Einzelserver oder Cluster.")
    answers.update(fqdn=fqdn, timezone=tz, ntp=ntp, os_password=pw, ufw=ufw, cluster=cluster)
    if cluster != "join":
        chosen = form.get("modules") or []
        if not chosen or any(m not in MODULE for m in chosen):
            errors.append("Module: mindestens eines wählen (RMM, MDM, LogM).")
        answers["modules"] = ",".join(m for m in MODULE if m in chosen)
    if _mode() == "restore":
        src = one("restore_source", "upload")
        if src not in ("usb", "smb", "nfs", "upload"):
            errors.append("Ungültige Quelle der Sicherung.")
        answers["restore_source"] = src
        if src in PATH_RE:
            path = one("restore_path")
            if not PATH_RE[src].match(path):
                errors.append("Pfad der Sicherung ungültig.")
            answers["restore_path"] = path
            if src == "smb":
                answers["restore_user"] = one("restore_user")
                answers["restore_pass"] = one("restore_pass")
    for key, value in answers.items():
        if "\n" in value or "\r" in value:
            errors.append(f"Ungültiges Zeichen in {key}.")
    return answers, errors


def start_apply(answers):
    fd, path = tempfile.mkstemp(prefix="answers.", dir=STATE)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        for key, value in answers.items():
            fh.write(f"{key}={value}\n")
    os.chmod(path, 0o600)
    # Eigene Unit: die Installation laeuft weiter, auch wenn der Assistent neu startet.
    subprocess.run(["systemd-run", "--unit", f"rimperio-apply-{int(time.time())}", "--collect",
                    TOOL, "apply", path], check=False, capture_output=True, timeout=30)


PAGE = """<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{refresh}
<title>RIMPERIO Einrichtung</title><style>
body{{font-family:system-ui,sans-serif;background:#0f172a;color:#e2e8f0;margin:0}}
main{{max-width:42rem;margin:2rem auto;padding:1.5rem;background:#1e293b;border-radius:.75rem}}
h1{{font-size:1.4rem;margin-top:0}} label{{display:block;margin:.8rem 0 .2rem;color:#94a3b8}}
input,select{{width:100%;padding:.5rem;border-radius:.4rem;border:1px solid #334155;background:#0f172a;color:#e2e8f0;box-sizing:border-box}}
.mod{{display:flex;gap:.6rem;align-items:flex-start;color:#e2e8f0;margin:.4rem 0}} .mod input{{width:auto;margin-top:.25rem}}
button{{margin-top:1.2rem;padding:.6rem 1.2rem;border:0;border-radius:.4rem;background:#2563eb;color:#fff;font-size:1rem}}
.err{{background:#7f1d1d;padding:.6rem;border-radius:.4rem}} .hint{{color:#94a3b8;font-size:.85rem}}
pre{{background:#0f172a;padding:.8rem;border-radius:.4rem;white-space:pre-wrap;font-size:.8rem}}
a{{color:#60a5fa}}</style></head><body><main><h1>RIMPERIO Einrichtung</h1>{body}</main></body></html>"""


def page(body, refresh=0):
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return PAGE.format(body=body, refresh=meta).encode()


def esc(value):
    return html.escape(str(value), quote=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "rimperio-wizard"
    sys_version = ""

    def log_message(self, fmt, *args):            # keine Codes/Passwoerter im Journal
        pass

    def _send(self, status, body, ctype="text/html; charset=utf-8", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Strict-Transport-Security", "max-age=600")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                         "frame-ancestors 'none'; base-uri 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, where="/", cookie=None):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def _form(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return None
        return parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        sess = session_of(self.headers)
        if self.path == "/zugang.txt" and sess:
            data = _read("zugang.txt")
            if not data:
                return self._send(404, page("<p>Die Zugangsdaten wurden schon gelöscht.</p>"))
            return self._send(200, (data + "\n").encode(), "text/plain; charset=utf-8",
                              {"Content-Disposition": 'attachment; filename="rimperio-zugang.txt"'})
        url = urlsplit(self.path)
        if url.path != "/":
            return self._send(404, page("<p>Nicht gefunden.</p>"))
        betrieb = (parse_qs(url.query).get("betrieb") or [""])[0]
        if _exists("finished"):
            return self._send(200, page("<p>Die Einrichtung ist abgeschlossen. "
                                        "RIMPERIO ist jetzt unter seiner eigenen Adresse erreichbar.</p>"))
        if not sess:
            return self._send(200, self._login_page())
        if betrieb not in BETRIEB:
            betrieb = ""
        return self._send(200, self._main_page(sess[1], values={"cluster": betrieb} if betrieb else None))

    def _betrieb_page(self, err=""):
        """Erste Frage: Einzelserver oder Cluster - erst danach geht es weiter."""
        buttons = "".join(
            f'<button name="betrieb" value="{key}" style="display:block;width:100%;text-align:left">'
            f'{esc(label)}</button>' for key, label in BETRIEB.items())
        return page(f"""{err}<p><strong>Schritt 1:</strong> Wie soll dieser Server betrieben werden?</p>
<form method="get" action="/">{buttons}</form>
<p class="hint">Einzelserver: RIMPERIO läuft allein auf dieser VM. Cluster: genau zwei Knoten
mit automatischer Übernahme – zuerst Knoten 1 einrichten, dann Knoten 2 mit dem Beitrittsblock
von Knoten 1. Ein Einzelserver lässt sich später noch zum Cluster erweitern.</p>""")

    def _login_page(self, error=""):
        err = f'<p class="err">{esc(error)}</p>' if error else ""
        return page(f"""{err}<form method="post" action="/login">
<label for="code">Einmalcode (steht auf der Konsole der VM)</label>
<input id="code" name="code" autocomplete="off" autofocus placeholder="XXXX-XXXX">
<button>Weiter</button></form>""")

    def _main_page(self, csrf, errors=None, values=None):
        state = _read("apply-state")
        if state == "running":
            tail = ""
            try:
                with open(LOG, encoding="utf-8", errors="replace") as fh:
                    tail = "".join(fh.readlines()[-25:])
            except OSError:
                pass
            return page(f"<p>Die Einrichtung läuft - das dauert einige Minuten.</p><pre>{esc(tail)}</pre>",
                        refresh=5)
        if state == "done" or _exists("done"):
            creds = _read("zugang.txt")
            return page(f"""<p>Fertig. Die folgenden Zugangsdaten werden <strong>nur jetzt</strong> angezeigt.</p>
<pre>{esc(creds or 'bereits gelöscht')}</pre>
<p><a href="/zugang.txt">Als Datei herunterladen</a></p>
<form method="post" action="/finish"><input type="hidden" name="csrf" value="{esc(csrf)}">
<button>Notiert - Zugangsdaten löschen und Assistent beenden</button></form>""")
        values = values or {}
        betrieb = values.get("cluster", "")
        err = "".join(f'<p class="err">{esc(e)}</p>' for e in (errors or []))
        cluster_hint = "" if betrieb == "none" else (
            '<p class="hint">Cluster: Anlegen und Beitreten folgen nach der Installation auf der '
            'Konsole (<code>rimperio-cluster init</code> / <code>join</code>) – der Beitrittsblock '
            'gehört nicht in den Browser.</p>')
        if _exists("check-failed"):
            err += f'<p class="err">Mindestanforderungen nicht erfüllt:<br>{esc(_read("check-failed"))}</p>'
        if state.startswith("failed"):
            tail = ""
            try:
                with open(LOG, encoding="utf-8", errors="replace") as fh:
                    tail = "".join(fh.readlines()[-20:])
            except OSError:
                pass
            err += (f'<p class="err">Letzter Versuch fehlgeschlagen: {esc(_last_error())}<br>'
                    f'Eingaben prüfen und erneut „Einrichten“ - Protokoll:</p><pre>{esc(tail)}</pre>')
        if betrieb not in BETRIEB:
            return self._betrieb_page(err)
        if betrieb == "join":
            module = '<p class="hint">Module (RMM, MDM, LogM): wie auf Knoten 1.</p>'
        else:
            on = values["modules"].split(",") if "modules" in values else list(MODULE)
            module = "<label>Module – eines, zwei oder alle (später unter Einstellungen → Module änderbar)</label>" + "".join(
                f'<label class="mod"><input type="checkbox" name="modules" value="{key}"'
                f'{" checked" if key in on else ""}><span>{esc(text)}</span></label>' for key, text in MODULE.items())
        restore = ""
        if _mode() == "restore":
            restore = f"""<label>Sicherung holen von</label><select name="restore_source">
<option value="upload">später im Browser hochladen</option><option value="usb">USB-Datenträger</option>
<option value="smb">SMB-Freigabe</option><option value="nfs">NFS-Export</option></select>
<p>Gesucht wird bis vier Ordner tief, auch nach <code>.rimpbak</code> aus Backup-Aufträgen. Den Backup-Schlüssel des alten
Servers fragt RIMPERIO erst nach der Einrichtung ab.</p>
<label>Pfad (SMB //server/freigabe/ordner, NFS server:/export/ordner)</label>
<input name="restore_path" value="{esc(values.get('restore_path', ''))}">
<label>SMB-Benutzer</label><input name="restore_user" autocomplete="off">
<label>SMB-Passwort</label><input name="restore_pass" type="password" autocomplete="off">"""
        return page(f"""{err}<form method="post" action="/apply">
<input type="hidden" name="csrf" value="{esc(csrf)}">
<input type="hidden" name="cluster" value="{esc(betrieb)}">
<p><strong>Betriebsart:</strong> {esc(BETRIEB[betrieb])} – <a href="/">ändern</a></p>
{module}
<label>Hostname (vollständig, z. B. rimperio-n1.firma.local)</label>
<input name="fqdn" required value="{esc(values.get('fqdn', ''))}">
<label>Zeitzone</label><input name="timezone" value="{esc(values.get('timezone', 'Europe/Berlin'))}">
<label>NTP-Server (Pflicht, mehrere mit Leerzeichen)</label>
<input name="ntp" required value="{esc(values.get('ntp', 'ntp.ubuntu.com'))}">
<label>Passwort für das Konto „rimperio“ (SSH/Konsole, mind. 20 Zeichen)</label>
<input name="os_password" type="password" autocomplete="new-password" required>
<label>Passwort wiederholen</label>
<input name="os_password2" type="password" autocomplete="new-password" required>
<label>Firewall (UFW)</label><select name="ufw"><option value="off">aus (Standard)</option>
<option value="on">an (SSH, HTTP/HTTPS, Cluster, mit LogM auch Syslog)</option></select>
{cluster_hint}
{restore}
<p class="hint">Benachrichtigungen (E-Mail, Teams, Telegram …) richtest du danach in RIMPERIO ein.</p>
<button>Einrichten</button></form>""")

    # ---------------------------------------------------------------- POST
    def do_POST(self):
        form = self._form()
        if form is None:
            return self._send(413, page("<p>Zu groß.</p>"))
        if self.path == "/login":
            ok, msg = check_code((form.get("code") or [""])[0])
            if not ok:
                return self._send(403, self._login_page(msg))
            token, _ = new_session()
            return self._redirect("/", f"rw={token}; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age={SESSION_TTL}")
        sess = session_of(self.headers)
        if not sess or not hmac.compare_digest((form.get("csrf") or [""])[0], sess[1]):
            return self._redirect("/")
        if self.path == "/apply":
            if _read("apply-state") == "running" or _exists("done"):
                return self._redirect("/")
            answers, errors = validate(form)
            if errors:
                answers.pop("os_password", None)
                answers.pop("restore_pass", None)
                return self._send(400, self._main_page(sess[1], errors, answers))
            start_apply(answers)
            time.sleep(1)
            return self._redirect("/")
        if self.path == "/finish":
            subprocess.run([TOOL, "finish"], check=False, capture_output=True, timeout=60)
            with _lock:
                _sessions.clear()
            return self._send(200, page("<p>Abgeschlossen. Der Assistent ist beendet, Port 8443 wird geschlossen.</p>"))
        return self._send(404, page("<p>Nicht gefunden.</p>"))


def _last_error():
    try:
        with open(LOG, encoding="utf-8", errors="replace") as fh:
            lines = [ln for ln in fh.readlines()[-50:] if "FEHLER:" in ln]
        return lines[-1].split("FEHLER:", 1)[1].strip() if lines else ""
    except OSError:
        return ""


def main():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(os.path.join(STATE, "wizard.crt"), os.path.join(STATE, "wizard.key"))
    httpd = ThreadingHTTPServer(("", PORT), Handler)
    httpd.daemon_threads = True
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
