# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.13.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: mTLS zum Host-Helfer (app/hostd.py, ab 0.54)
#               gegen einen nachgebauten Helfer auf einem echten Unix-Socket
#               (TLS oder HTTP am ersten Byte, wie der echte) und eine
#               nachgebaute PKI in OpenBao.
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import datetime
import json
import os
import shutil
import socket
import socketserver
import ssl
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from unittest import mock

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from app import bao, hostd


def _pem(cert) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _key_pem(key) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


class PKI:
    def __init__(self, name="RIMPERIO intern"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        subj = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = datetime.datetime.now(datetime.timezone.utc)
        self.cert = (x509.CertificateBuilder().subject_name(subj).issuer_name(subj)
                     .public_key(self.key.public_key()).serial_number(x509.random_serial_number())
                     .not_valid_before(now - datetime.timedelta(hours=1))
                     .not_valid_after(now + datetime.timedelta(days=365))
                     .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
                     .sign(self.key, hashes.SHA256()))

    def issue(self, cn, usage, hours=24.0):
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.datetime.now(datetime.timezone.utc)
        until = now + datetime.timedelta(hours=hours)
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
                .issuer_name(self.cert.subject).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(until)
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
                .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
                .sign(self.key, hashes.SHA256()))
        return _pem(cert), _key_pem(key), until.timestamp(), format(cert.serial_number, "x")


class FakeHostd:
    """Wie rimperio-hostd: TLS (0x16) oder HTTP auf einem Socket; nach dem
    ersten Zertifikat gilt das Token nicht mehr."""

    def __init__(self, folder, pki, token="t" * 40, mtls=True):
        self.path = os.path.join(folder, "hostd.sock")
        self.pki, self.token, self.mtls = pki, token, mtls
        self.enforced = False
        self.seen = []
        self.folder = folder
        self.use(pki)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._send(200, {"ok": True, "result": {"version": "test", "mtls": fake.mtls}})

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                action = req["action"]
                cn = ""
                if isinstance(self.connection, ssl.SSLSocket):
                    peer = self.connection.getpeercert()
                    if peer:
                        cn = dict(x[0] for x in peer["subject"]).get("commonName", "")
                auth = self.headers.get("Authorization", "")
                fake.seen.append({"action": action, "tls": isinstance(self.connection, ssl.SSLSocket),
                                  "cn": cn, "auth": auth})
                if cn == "rimperio-backend":
                    fake.enforced = True
                    return self._send(200, {"ok": True, "result": {"via": "mtls"}})
                token_ok = auth == f"Bearer {fake.token}"
                if action in hostd.BOOTSTRAP:
                    if token_ok or fake.enforced:
                        return self._send(200, {"ok": True, "result": {"via": "bootstrap"}})
                    return self._send(401, {"error": "nicht berechtigt"})
                if fake.enforced:
                    return self._send(401, {"error": "nicht berechtigt: mTLS nötig (Zertifikat aus OpenBao)"})
                if token_ok:
                    return self._send(200, {"ok": True, "result": {"via": "token"}})
                return self._send(401, {"error": "nicht berechtigt"})

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

            def get_request(self):
                conn, addr = self.socket.accept()
                first = conn.recv(1, socket.MSG_PEEK)
                if first == b"\x16" and fake.mtls:
                    conn = fake.ctx.wrap_socket(conn, server_side=True)
                return conn, addr

        self.server = Server(self.path, Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def use(self, pki):
        """Zertifikat und CA (wie nach dem Zurückspielen des Tresors: andere CA)."""
        self.pki = pki
        cert, key, _, _ = pki.issue("rimperio-hostd", ExtendedKeyUsageOID.SERVER_AUTH, 24 * 30)
        pair = os.path.join(self.folder, "server.pem")
        with open(pair, "w") as fh:
            fh.write(cert + key)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(pair)
        ctx.load_verify_locations(cadata=_pem(pki.cert))
        ctx.verify_mode = ssl.CERT_OPTIONAL
        self.ctx = ctx

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FakePKIBao:
    """bao.request für pki/issue/rimperio-backend."""

    def __init__(self, pki):
        self.pki, self.issued, self.fail = pki, 0, False

    async def request(self, method, path, json=None):
        assert path == "pki/issue/rimperio-backend", path
        assert json["common_name"] == "rimperio-backend"
        if self.fail:
            return httpx.Response(500, json={"errors": ["kaputt"]})
        self.issued += 1
        cert, key, until, serial = self.pki.issue("rimperio-backend", ExtendedKeyUsageOID.CLIENT_AUTH)
        return httpx.Response(200, json={"data": {
            "certificate": cert, "private_key": key, "issuing_ca": _pem(self.pki.cert),
            "expiration": int(until), "serial_number": serial}})


class MTLS(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.pki = PKI()
        token = os.path.join(self.dir, "token")
        with open(token, "w") as fh:
            fh.write("t" * 40)
        self.helper = FakeHostd(self.dir, self.pki)
        self.bao = FakePKIBao(self.pki)
        self.patches = [
            mock.patch.object(hostd, "SOCKET", self.helper.path),
            mock.patch.object(hostd, "TOKEN_FILE", token),
            mock.patch.object(hostd, "TOKEN_FALLBACK", os.path.join(self.dir, "nope")),
            mock.patch.object(hostd, "TLS_FILE", os.path.join(self.dir, "tls", "client.json")),
            mock.patch.object(bao, "ADDR", "http://openbao:8200"),
            mock.patch.object(bao, "request", self.bao.request),
            mock.patch.dict(hostd._tls, {"ctx": None, "until": 0.0, "serial": "", "server": None,
                                         "checked": 0.0, "error": "", "issued": 0,
                                         "failed_at": 0.0}),
        ]
        for p in self.patches:
            p.start()
        self.token = token

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.helper.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    async def test_mtls_then_token_gone(self):
        # Bootstrap: ohne Zertifikat, mit Token.
        self.assertEqual((await hostd.call("bao.login"))["via"], "bootstrap")
        self.assertEqual(self.bao.issued, 0)
        # Alles andere: Zertifikat aus OpenBao, kein Token im Kopf.
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")
        last = self.helper.seen[-1]
        self.assertTrue(last["tls"])
        self.assertEqual(last["cn"], "rimperio-backend")
        self.assertEqual(last["auth"], "")
        self.assertEqual(self.bao.issued, 1)
        # Wiederverwendet, nicht neu ausgestellt.
        await hostd.call("install.info")
        self.assertEqual(self.bao.issued, 1)
        # Token weg (der Helfer löscht die Kopie): Bootstrap geht weiter,
        # der Rest über das Zertifikat.
        os.unlink(self.token)
        self.assertTrue(hostd.available())
        self.assertEqual((await hostd.call("ping"))["via"], "mtls")
        self.assertEqual((await hostd.call("compose.run"))["via"], "mtls")
        st = hostd.tls_status()
        self.assertTrue(st["mtls"])
        self.assertFalse(st["token"])

    async def test_file_shared_and_private(self):
        await hostd.call("install.info")
        path = hostd.TLS_FILE
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
        # Kein loser Schlüssel neben der Datei.
        self.assertEqual(os.listdir(os.path.dirname(path)), ["client.json"])
        # Ein anderer Prozess (leerer Speicher) nimmt die Datei, statt neu zu holen.
        hostd._tls.update(ctx=None, until=0.0)
        await hostd.call("install.info")
        self.assertEqual(self.bao.issued, 1)

    async def test_renews_before_expiry(self):
        await hostd.call("install.info")
        hostd._tls["until"] = time.time() + hostd.RENEW_BEFORE - 60
        os.unlink(hostd.TLS_FILE)
        await hostd.call("install.info")
        self.assertEqual(self.bao.issued, 2)
        # OpenBao weg: das alte gilt, solange es gilt.
        self.bao.fail = True
        hostd._tls["until"] = time.time() + 3600
        os.unlink(hostd.TLS_FILE)
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")

    async def test_old_helper_keeps_token(self):
        self.helper.mtls = False
        self.assertEqual((await hostd.call("install.info"))["via"], "token")
        self.assertEqual(self.bao.issued, 0)
        self.assertEqual(self.helper.seen[-1]["auth"], "Bearer " + "t" * 40)

    async def test_without_openbao_token(self):
        with mock.patch.object(bao, "ADDR", ""):
            self.assertEqual((await hostd.call("install.info"))["via"], "token")
            os.unlink(self.token)
            self.assertFalse(hostd.available())
            with self.assertRaises(hostd.HostdError):
                await hostd.call("install.info")

    async def test_enforced_401_fetches_certificate(self):
        # Der Helfer sagt "nicht mehr" (z. B. Gegenstelle hat vorher nicht
        # gemeldet, mTLS zu können) - dann Zertifikat holen und wiederholen.
        self.helper.enforced = True
        hostd._tls.update(server=False, checked=time.time())
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")
        self.assertEqual(self.bao.issued, 1)

    async def test_failure_not_retried_every_call(self):
        self.bao.fail = True
        self.assertEqual((await hostd.call("install.info"))["via"], "token")
        self.bao.fail = False
        # Innerhalb von RETRY_AFTER kein neuer Versuch - weiter mit Token.
        self.assertEqual((await hostd.call("install.info"))["via"], "token")
        self.assertEqual(self.bao.issued, 0)
        hostd._tls["failed_at"] -= hostd.RETRY_AFTER + 1
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")

    async def test_other_ca_after_vault_restore(self):
        # Tresor aus der Sicherung: der Helfer zeigt ein Zertifikat der alten
        # CA. Der gespeicherte Ausweis passt nicht mehr - verwerfen, neu holen.
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")
        old_serial = hostd._tls["serial"]
        other = PKI("RIMPERIO intern (aus der Sicherung)")
        self.helper.use(other)
        self.bao.pki = other
        self.assertEqual((await hostd.call("install.info"))["via"], "mtls")
        self.assertEqual(self.bao.issued, 2)
        self.assertNotEqual(hostd._tls["serial"], old_serial)
        with open(hostd.TLS_FILE) as fh:
            self.assertEqual(json.load(fh)["serial"], hostd._tls["serial"])
        # Bootstrap ohne gültigen Ausweis: über das Token.
        self.helper.use(PKI("noch eine"))
        self.assertEqual((await hostd.call("bao.login"))["via"], "bootstrap")

    async def test_drop_tls_keeps_newer_file(self):
        await hostd.call("install.info")
        with open(hostd.TLS_FILE) as fh:
            data = json.load(fh)
        data["serial"] = "anderer-prozess"
        with open(hostd.TLS_FILE, "w") as fh:
            json.dump(data, fh)
        hostd.drop_tls()
        self.assertIsNone(hostd._tls["ctx"])
        self.assertTrue(os.path.exists(hostd.TLS_FILE))
        hostd._tls["serial"] = "anderer-prozess"
        hostd.drop_tls()
        self.assertFalse(os.path.exists(hostd.TLS_FILE))

    async def test_no_certificate_clear_error(self):
        self.helper.enforced = True
        self.bao.fail = True
        with self.assertRaises(hostd.HostdError) as err:
            await hostd.call("install.info")
        self.assertIn("nicht berechtigt", str(err.exception))


if __name__ == "__main__":
    unittest.main()
