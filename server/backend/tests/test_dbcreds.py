# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.21.23.10.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: kurzlebige Datenbank-Konten und JWT-Geheimnis
#               aus OpenBao (app/dbcreds.py) - mit nachgebautem OpenBao
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import bao, dbcreds
from app.config import settings


class Resp:
    def __init__(self, code, body=None):
        self.status_code = code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeBao:
    """database/creds/*, sys/leases/renew und KV fuer das JWT-Geheimnis."""

    def __init__(self):
        self.kv = {}
        self.issued = []
        self.renew_ttl = None           # None = Verlaengern scheitert

    async def request(self, method, path, json=None):
        if path.startswith("database/creds/"):
            role = path.rsplit("/", 1)[1]
            n = len(self.issued) + 1
            self.issued.append(role)
            return Resp(200, {"lease_id": f"database/creds/{role}/L{n}", "lease_duration": 3600,
                              "data": {"username": f"v-approle-{role}-{n}", "password": f"pw-{n}"}})
        if path == "sys/leases/renew":
            if self.renew_ttl is None:
                return Resp(400, {"errors": ["lease not found"]})
            return Resp(200, {"lease_id": json["lease_id"], "lease_duration": self.renew_ttl})
        return Resp(404, {"errors": ["unbekannt"]})

    async def kv_get(self, path):
        return self.kv.get(path)

    async def kv_put(self, path, data):
        self.kv[path] = dict(data)

    def patch(self):
        return mock.patch.multiple(bao, request=self.request, kv_get=self.kv_get, kv_put=self.kv_put,
                                   enabled=lambda: True)


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self._p = [mock.patch.object(dbcreds, "SOURCE", "openbao"),
                   mock.patch.object(dbcreds, "CREDS_DIR", d),
                   mock.patch.object(dbcreds, "SYSLOG_FILE", d / "syslog.json"),
                   mock.patch.object(dbcreds, "BACKEND_FILE", d / "priv" / "backend.json"),
                   mock.patch.object(settings, "jwt_secret", ""),
                   mock.patch.object(settings, "db_host", "postgres"),
                   mock.patch.object(settings, "database_url_override", "")]
        for p in self._p:
            p.start()
        dbcreds._state.update(user="", password="", lease="", until=0.0, syslog_lease="",
                              syslog_until=0.0, error="")
        self.fake = FakeBao()

    def tearDown(self):
        for p in self._p:
            p.stop()
        self.tmp.cleanup()


class Prepare(_Base):
    async def test_inactive_without_source(self):
        with mock.patch.object(dbcreds, "SOURCE", ""), self.fake.patch():
            self.assertFalse(dbcreds.active())
            await dbcreds.prepare()
        self.assertIsNone(dbcreds.credentials())
        self.assertEqual(self.fake.issued, [])

    async def test_external_db_stays_on_password(self):
        with mock.patch.object(settings, "db_host", "db.example.com"), self.fake.patch():
            self.assertFalse(dbcreds.active())

    async def test_jwt_from_env_into_openbao_and_credentials(self):
        env_secret = "e" * 64
        with self.fake.patch(), mock.patch.dict(os.environ, {"JWT_SECRET": env_secret}):
            await dbcreds.prepare()
        self.assertEqual(self.fake.kv[dbcreds.JWT_PATH], {"secret": env_secret})
        self.assertEqual(settings.jwt_secret, env_secret)
        self.assertEqual(dbcreds.credentials(), ("v-approle-backend-1", "pw-1"))
        self.assertNotIn("pw-1", json.dumps(dbcreds.status()))

    async def test_jwt_from_openbao_wins(self):
        self.fake.kv[dbcreds.JWT_PATH] = {"secret": "b" * 64}
        with self.fake.patch(), mock.patch.dict(os.environ, {"JWT_SECRET": ""}):
            await dbcreds.prepare()
        self.assertEqual(settings.jwt_secret, "b" * 64)

    async def test_weak_env_jwt_is_replaced(self):
        with self.fake.patch(), mock.patch.dict(os.environ, {"JWT_SECRET": "change-me"}):
            await dbcreds.prepare()
        self.assertEqual(len(settings.jwt_secret), 64)
        self.assertNotEqual(settings.jwt_secret, "change-me")


class SideProcess(_Base):
    async def test_side_process_uses_backend_account(self):
        with self.fake.patch(), mock.patch.dict(os.environ, {"JWT_SECRET": "x" * 64}):
            await dbcreds.prepare()
        self.assertEqual(stat.S_IMODE(dbcreds.BACKEND_FILE.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(dbcreds.BACKEND_FILE.parent.stat().st_mode), 0o700)
        # Neuer Prozess: kein eigener Zustand - liest die Datei.
        dbcreds._state.update(user="", password="")
        self.assertEqual(dbcreds.credentials(), ("v-approle-backend-1", "pw-1"))
        # Abgelaufen: lieber kein Konto als ein totes.
        data = json.loads(dbcreds.BACKEND_FILE.read_text())
        data["until"] = 1
        dbcreds.BACKEND_FILE.write_text(json.dumps(data))
        self.assertIsNone(dbcreds.credentials())


class Refresh(_Base):
    async def test_backend_renew_then_new_account(self):
        with self.fake.patch(), mock.patch.dict(os.environ, {"JWT_SECRET": "x" * 64}):
            await dbcreds.prepare()
            self.fake.renew_ttl = 3600
            await dbcreds.refresh_backend()
            self.assertEqual(dbcreds.credentials()[0], "v-approle-backend-1")
            # Kurz vor max_ttl: OpenBao gibt weniger - neues Konto.
            self.fake.renew_ttl = 60
            await dbcreds.refresh_backend()
        self.assertEqual(dbcreds.credentials()[0], "v-approle-backend-2")

    async def test_syslog_file_in_ram_volume(self):
        with self.fake.patch():
            await dbcreds.refresh_syslog()
            data = json.loads(dbcreds.SYSLOG_FILE.read_text())
            self.assertEqual(data["user"], "v-approle-syslog-1")
            self.assertEqual(stat.S_IMODE(dbcreds.SYSLOG_FILE.stat().st_mode), 0o644)
            # Verlaengern: gleiche Datei, kein neues Konto.
            self.fake.renew_ttl = 24 * 3600
            await dbcreds.refresh_syslog()
            self.assertEqual(json.loads(dbcreds.SYSLOG_FILE.read_text())["user"], "v-approle-syslog-1")
            # Backend neu gestartet (Zustand weg): Konto aus der Datei weiter verlaengern.
            dbcreds._state["syslog_lease"] = ""
            await dbcreds.refresh_syslog()
            self.assertEqual(self.fake.issued, ["syslog"])
            # Verlaengern scheitert: neues Konto, neue Datei.
            self.fake.renew_ttl = None
            await dbcreds.refresh_syslog()
        self.assertEqual(json.loads(dbcreds.SYSLOG_FILE.read_text())["user"], "v-approle-syslog-2")

    async def test_grants_only_what_syslog_needs(self):
        joined = " ".join(dbcreds.GRANTS)
        self.assertIn("agents, logs", joined)
        self.assertNotIn("users", joined)
        self.assertNotIn("ALL", joined)


if __name__ == "__main__":
    unittest.main()
