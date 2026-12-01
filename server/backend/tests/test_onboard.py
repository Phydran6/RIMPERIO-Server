# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Systeme einbinden (Linux per SSH, Windows per WinRM)
# ==============================================================================
"""Einbinden ohne echtes Zielsystem: python -m unittest discover -s tests (in server/backend).

Linux: welcher Installer mit welcher Einladung laeuft. Windows: der Ablauf ueber
WinRM mit nachgebauter PowerShell-Sitzung, die Eingabepruefung und die Bindung
an das bestaetigte Zertifikat gegen einen echten TLS-Server auf 127.0.0.1.
"""

import datetime
import hashlib
import http.server
import json
import ssl
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError

from app import onboard, onboard_win
from app.routes.discovery import WindowsOnboardRequest

SERVER = {"fqdn": "rmm.example.de", "ip_fallback": "", "insecure": False, "has_name": True}
DEVICE = {"ip_address": "192.0.2.10"}


# =============================================================================
# Linux
# =============================================================================
class FakeSsh:
    def __init__(self, missing=()):
        self.commands = []
        self.files = {}
        self.missing = set(missing)

    def run(self, command, *, sudo=False, sudo_password="", timeout=60.0):
        self.commands.append(command)
        if command.startswith("uname"):
            return onboard.CommandResult(0, "Linux", "")
        if command.startswith("cat /etc/os-release"):
            return onboard.CommandResult(0, 'PRETTY_NAME="Debian GNU/Linux 12"', "")
        if command.startswith("command -v"):
            tool = command.split()[2]
            return onboard.CommandResult(1 if tool in self.missing else 0, "", "")
        if command.startswith("hostname"):
            return onboard.CommandResult(0, "web01.example.de", "")
        if command.startswith("systemctl show"):
            return onboard.CommandResult(0, "rimperio", "")
        return onboard.CommandResult(0, "", "")

    def put_file(self, content, remote_path, mode=0o700):
        self.files[remote_path] = content

    def close(self):
        pass


def _fake_source(relative, marker):
    return f"# {marker}\n# {relative}\n"


class LinuxOnboard(unittest.TestCase):
    def _run(self, ssh, **kwargs):
        state = onboard.OnboardState(device_id=1)
        creds = onboard.Credentials("admin", "pw")
        with mock.patch.object(onboard, "_installer_source", _fake_source):
            host = onboard._run_ssh(DEVICE, creds, "SHA256:x", kwargs.pop("enroll", ""), SERVER, state,
                                    factory=lambda *a: ssh, **kwargs)
        return host, state

    def test_with_rmm_only_rimperio_agent(self):
        ssh = FakeSsh(missing={"python3"})      # python3 braucht der RIMPERIO-Agent nicht
        host, state = self._run(ssh, rmm_token="rmm-einladung")
        self.assertEqual(host, "web01.example.de")
        installers = list(ssh.files.values())
        self.assertEqual(len(installers), 1)
        self.assertIn("install-agent.sh", installers[0])
        runs = [c for c in ssh.commands if c.startswith("bash /tmp/rimperio-install-")]
        self.assertEqual(len(runs), 1)
        self.assertIn("--secret rmm-einladung", runs[0])
        self.assertNotIn("install-linux", " ".join(ssh.commands))
        self.assertTrue(any("RIMPERIO-Agent läuft als Dienstkonto" in s["text"] for s in state.steps))

    def test_without_rmm_only_log_agent(self):
        ssh = FakeSsh()
        self._run(ssh, enroll="log-einladung")
        installers = list(ssh.files.values())
        self.assertEqual(len(installers), 1)
        self.assertIn("install-linux.sh", installers[0])
        runs = [c for c in ssh.commands if c.startswith("bash /tmp/rimperio-install-")]
        self.assertIn("--token log-einladung", runs[0])

    def test_without_rmm_needs_python(self):
        with self.assertRaises(onboard.OnboardError):
            self._run(FakeSsh(missing={"python3"}), enroll="log-einladung")


# =============================================================================
# Windows
# =============================================================================
INFO_OK = {"Admin": True, "User": "CORP\\admin", "Computer": "SRV-DC01", "Domain": "corp.local",
           "PartOfDomain": True, "Os": "Microsoft Windows Server 2022 Standard", "Build": "20348",
           "Is64": True, "PsMajor": 5, "Ps": "5.1.20348.2849", "Agent": ""}


class FakeWin:
    def __init__(self, info=None, install=None, service=None, install_errors=()):
        self.info = {**INFO_OK, **(info or {})}
        self.install = install if install is not None else {"Exit": 0, "Output": "Fertig."}
        self.service = service if service is not None else {
            "State": "Running", "Account": "LocalSystem", "StartMode": "Auto"}
        self.install_errors = list(install_errors)
        self.calls = []
        self.closed = False

    def invoke(self, script, params=None, timeout=60.0):
        self.calls.append((script, params))
        if script is onboard_win.INFO_SCRIPT:
            return onboard_win.PsResult(output=[json.dumps(self.info)])
        if script is onboard_win.INSTALL_SCRIPT:
            out = [json.dumps(self.install)] if self.install else []
            return onboard_win.PsResult(output=out, errors=self.install_errors)
        if script is onboard_win.SERVICE_SCRIPT:
            return onboard_win.PsResult(output=[json.dumps(self.service)])
        raise AssertionError("unbekanntes Skript")

    def close(self):
        self.closed = True


class WindowsOnboard(unittest.TestCase):
    def _run(self, win, server=SERVER, site="Büro Nord"):
        state = onboard.OnboardState(device_id=7)
        creds = onboard.Credentials("CORP\\admin", "geheim")
        seen = {}

        def factory(host, port, c, use_tls, fp):
            seen.update(host=host, port=port, user=c.username, tls=use_tls, fp=fp)
            return win

        host = onboard_win._run_winrm(
            DEVICE, creds, port=5986, use_tls=True, cert_sha256="AB:CD", rmm_token="rmm-geheim",
            server=server, site=site, state=state, factory=factory,
            installer_source=lambda: "# install-agent.ps1")
        return host, state, seen

    def test_happy_path(self):
        win = FakeWin()
        host, state, seen = self._run(win)
        self.assertEqual(host, "SRV-DC01")
        self.assertEqual(seen, {"host": "192.0.2.10", "port": 5986, "user": "CORP\\admin",
                                "tls": True, "fp": "AB:CD"})
        script, params = win.calls[1]
        self.assertIs(script, onboard_win.INSTALL_SCRIPT)
        self.assertEqual(params, {"Content": "# install-agent.ps1", "Server": "https://rmm.example.de",
                                  "Secret": "rmm-geheim", "Site": "Büro Nord", "Insecure": False})
        # Die Einladung steht nie im Skripttext und nie in den Schritten.
        self.assertNotIn("rmm-geheim", script)
        self.assertNotIn("rmm-geheim", json.dumps(state.as_dict()))
        self.assertTrue(win.closed)
        texts = [s["text"] for s in state.steps]
        self.assertTrue(any("Windows Server 2022" in t and "corp.local" in t for t in texts))
        self.assertTrue(any("läuft (Konto: LocalSystem" in t for t in texts))
        self.assertTrue(all(s["ok"] for s in state.steps))

    def test_insecure_without_name(self):
        win = FakeWin()
        self._run(win, server={"fqdn": "10.0.0.5", "ip_fallback": "10.0.0.5", "insecure": True,
                               "has_name": False})
        self.assertTrue(win.calls[1][1]["Insecure"])
        self.assertEqual(win.calls[1][1]["Server"], "https://10.0.0.5")

    def test_not_admin(self):
        win = FakeWin(info={"Admin": False, "User": "SRV\\hilfe"})
        with self.assertRaises(onboard.OnboardError) as ctx:
            self._run(win)
        self.assertIn("LocalAccountTokenFilterPolicy", str(ctx.exception))
        self.assertEqual(len(win.calls), 1)          # nichts installiert
        self.assertTrue(win.closed)

    def test_old_powershell(self):
        with self.assertRaises(onboard.OnboardError) as ctx:
            self._run(FakeWin(info={"PsMajor": 2, "Ps": "2.0"}))
        self.assertIn("zu alt", str(ctx.exception))

    def test_32bit(self):
        with self.assertRaises(onboard.OnboardError):
            self._run(FakeWin(info={"Is64": False}))

    def test_installer_fails_masks_secret(self):
        win = FakeWin(install={"Exit": 1, "Output": "Lade Agent ...\nFehler mit rmm-geheim\nEinrichtung schlug fehl (1)."})
        with self.assertRaises(onboard.OnboardError) as ctx:
            self._run(win)
        msg = str(ctx.exception)
        self.assertIn("Exit 1", msg)
        self.assertIn("Einrichtung schlug fehl", msg)
        self.assertNotIn("rmm-geheim", msg)

    def test_installer_not_started(self):
        win = FakeWin(install={}, install_errors=["Zugriff verweigert: rmm-geheim"])
        with self.assertRaises(onboard.OnboardError) as ctx:
            self._run(win)
        self.assertIn("nicht starten", str(ctx.exception))
        self.assertNotIn("rmm-geheim", str(ctx.exception))

    def test_service_not_running(self):
        _, state, _ = self._run(FakeWin(service={"State": "Stopped", "Account": "LocalSystem"}))
        self.assertFalse(state.steps[-1]["ok"])

    def test_existing_agent_is_mentioned(self):
        _, state, _ = self._run(FakeWin(info={"Agent": "Running"}))
        self.assertTrue(any("schon da" in s["text"] for s in state.steps))

    def test_connect_error_is_explained(self):
        def factory(*a):
            raise ConnectionError("Max retries exceeded: Connection refused")
        state = onboard.OnboardState(device_id=7)
        with self.assertRaises(onboard.OnboardError) as ctx:
            onboard_win._run_winrm(DEVICE, onboard.Credentials("a", "b"), port=5985, use_tls=False,
                                   cert_sha256="", rmm_token="x", server=SERVER, site="Standard",
                                   state=state, factory=factory, installer_source=lambda: "x")
        self.assertIn("Enable-PSRemoting", str(ctx.exception))


class WindowsHelpers(unittest.TestCase):
    def test_normalize_fingerprint(self):
        raw = "ab" * 32
        self.assertEqual(onboard_win.normalize_fingerprint(raw), ":".join(["AB"] * 32))
        self.assertEqual(onboard_win.normalize_fingerprint(":".join(["ab"] * 32)), ":".join(["AB"] * 32))
        self.assertEqual(onboard_win.normalize_fingerprint("ab" * 20), "")   # SHA-1 genuegt nicht
        self.assertEqual(onboard_win.normalize_fingerprint("zz" * 32), "")

    def test_site(self):
        self.assertTrue(onboard_win.valid_site("Büro Nord (2. OG)"))
        for bad in ('a"b', "a'b", "a;b", "a$b", "a`b", " x", ""):
            self.assertFalse(onboard_win.valid_site(bad), bad)

    def test_explain(self):
        e = onboard_win.explain_connect_error
        self.assertIn("weicht", e(Exception("Fingerprints did not match. Expected x, got y"), 5986))
        self.assertIn("abgelehnt", e(type("AuthenticationError", (Exception,), {})("ntlm"), 5986))
        self.assertIn("Administrator", e(Exception("Access is denied."), 5985))
        self.assertIn("Firewall", e(Exception("Read timed out"), 5986))

    def test_request_model(self):
        ok = WindowsOnboardRequest(username="CORP\\admin", password="x", cert_sha256="ab" * 32)
        self.assertEqual(ok.site, "Standard")
        self.assertEqual(ok.transport, "https")
        with self.assertRaises(ValidationError):
            WindowsOnboardRequest(username="a", password="x", transport="ftp")
        with self.assertRaises(ValidationError):
            WindowsOnboardRequest(username="a", password="x", site='x"; Remove-Item')

    def test_psresult_json(self):
        self.assertEqual(onboard_win.PsResult(output=["Hallo", '{"a": 1}']).json(), {"a": 1})
        with self.assertRaises(onboard.OnboardError):
            onboard_win.PsResult(output=["kein json"]).json()


# =============================================================================
# Zertifikat: lesen und binden (echter TLS-Server auf 127.0.0.1)
# =============================================================================
def _self_signed(tmp: Path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SRV-DC01")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=30)).sign(key, hashes.SHA256()))
    (tmp / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "k.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                                  serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
    return cert.public_bytes(serialization.Encoding.DER)


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


class CertificatePinning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls.tmp.name)
        cls.der = _self_signed(tmp)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")
        cls.httpd = http.server.HTTPServer(("127.0.0.1", 0), _Ok)
        cls.httpd.socket = ctx.wrap_socket(cls.httpd.socket, server_side=True)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def test_read_certificate(self):
        info = onboard_win.read_certificate("127.0.0.1", self.port)
        self.assertEqual(info["sha256"], onboard_win._colon_hex(hashlib.sha256(self.der).digest()))
        self.assertEqual(info["thumbprint"], hashlib.sha1(self.der).hexdigest().upper())
        self.assertIn("SRV-DC01", info["subject"])
        self.assertTrue(info["self_signed"])

    def _session(self, fingerprint):
        import requests

        class Transport:
            def _build_session(self):
                s = requests.Session()
                s.verify = False
                s.trust_env = False
                return s

        transport = Transport()
        onboard_win.pin_session_builder(transport, fingerprint)
        return transport._build_session()

    def test_pinned_match(self):
        fp = onboard_win._colon_hex(hashlib.sha256(self.der).digest())
        r = self._session(fp).get(f"https://127.0.0.1:{self.port}/", timeout=5)
        self.assertEqual(r.text, "ok")

    def test_pinned_mismatch(self):
        import requests

        with self.assertRaises(requests.exceptions.SSLError) as ctx:
            self._session(":".join(["00"] * 32)).get(f"https://127.0.0.1:{self.port}/", timeout=5)
        self.assertIn("weicht", onboard_win.explain_connect_error(ctx.exception, self.port))


if __name__ == "__main__":
    unittest.main()
