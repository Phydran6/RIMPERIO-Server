# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.13.32.11
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Geheimnisse in Einstellungen und Zugaenge in
#               OpenBao (app/secretstore.py, app/vault.py, app/bao.py) - mit
#               nachgebautem OpenBao, ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import json
import os
import unittest
from unittest import mock

from app import bao, secretbox, secretstore, vault
from app.models import StoredSecret


class FakeKV:
    """Ersetzt bao.usable/kv_* durch einen Speicher im Arbeitsspeicher."""

    def __init__(self, up: bool = True):
        self.data = {}
        self.up = up
        self.read_fails = False

    async def usable(self):
        return self.up

    async def kv_get(self, path):
        if not self.up or self.read_fails:
            raise bao.BaoError("weg")
        return json.loads(json.dumps(self.data[path])) if path in self.data else None

    async def kv_put(self, path, data):
        if not self.up:
            raise bao.BaoError("weg")
        self.data[path] = json.loads(json.dumps(data))

    async def kv_delete(self, path):
        if not self.up:
            raise bao.BaoError("weg")
        self.data.pop(path, None)

    def patch(self):
        return mock.patch.multiple(bao, usable=self.usable, kv_get=self.kv_get, kv_put=self.kv_put,
                                   kv_delete=self.kv_delete)


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY": "t" * 40, "RIMPERIO_SECRET_KEY_FILE": ""})
        self._env.start()
        secretbox.reset_cache()

    def tearDown(self):
        self._env.stop()
        secretbox.reset_cache()


class SecretFields(_Base):
    async def test_without_openbao_secretbox(self):
        kv = FakeKV(up=False)
        with kv.patch():
            stored = await secretstore.hide("mail_config", {"smtp_password": "geheim", "smtp_host": "h"})
            self.assertTrue(stored["smtp_password"].startswith("sb1:"))
            self.assertEqual(stored["smtp_host"], "h")
            self.assertNotIn("geheim", json.dumps(stored))
            clear = await secretstore.reveal("mail_config", stored)
        self.assertEqual(clear["smtp_password"], "geheim")

    async def test_openbao_only_reference_in_db(self):
        kv = FakeKV()
        cfg = {"channels": {"telegram": {"bot_token": "123:abc", "chat_id": "9"}, "webhook": {"secret": ""}}}
        with kv.patch():
            stored = await secretstore.hide("alert_config", cfg)
            self.assertEqual(stored["channels"]["telegram"]["bot_token"], secretstore.MARK)
            self.assertEqual(stored["channels"]["webhook"]["secret"], "")
            self.assertEqual(stored["channels"]["telegram"]["chat_id"], "9")
            self.assertEqual(kv.data["config/alert_config"], {"channels.telegram.bot_token": "123:abc"})
            clear = await secretstore.reveal("alert_config", stored)
        self.assertEqual(clear["channels"]["telegram"]["bot_token"], "123:abc")
        self.assertEqual(cfg["channels"]["telegram"]["bot_token"], "123:abc", "Eingabe nicht veraendern")

    async def test_clearing_all_removes_entry(self):
        kv = FakeKV()
        with kv.patch():
            await secretstore.hide("sso_config", {"client_secret": "x"})
            await secretstore.hide("sso_config", {"client_secret": ""})
        self.assertNotIn("config/sso_config", kv.data)

    async def test_outage_does_not_delete_secret(self):
        """Laden waehrend eines Ausfalls, dann speichern: das Geheimnis bleibt."""
        kv = FakeKV()
        with kv.patch():
            stored = await secretstore.hide("mail_config", {"smtp_password": "pw", "relay_password": "r"})
            kv.up = False
            clear = await secretstore.reveal("mail_config", stored)
            self.assertEqual(clear["smtp_password"], secretstore.UNREADABLE)
            clear["smtp_host"] = "neu"
            again = await secretstore.hide("mail_config", clear)
            self.assertEqual(again["smtp_password"], secretstore.MARK)
            self.assertEqual(again["relay_password"], secretstore.MARK)
            self.assertEqual(kv.data["config/mail_config"], {"smtp_password": "pw", "relay_password": "r"})
            # OpenBao wieder da: geaenderte Felder neu, unlesbare behalten den alten Wert.
            kv.up = True
            clear["relay_password"] = "neu"
            await secretstore.hide("mail_config", clear)
        self.assertEqual(kv.data["config/mail_config"], {"smtp_password": "pw", "relay_password": "neu"})

    async def test_migrate_plain_then_openbao(self):
        rows = [StoredSecretRow("mail_config", {"smtp_password": "klar", "smtp_host": "h"}),
                StoredSecretRow("ldap", {"bind_password": ""}),
                StoredSecretRow("unbekannt", {"password": "bleibt"})]
        db = FakeDB(settings=rows)
        kv = FakeKV(up=False)
        with kv.patch():
            moved = await secretstore.migrate(db)
            self.assertEqual(moved, {"mail_config": ["smtp_password"]})
            self.assertTrue(rows[0].value["smtp_password"].startswith("sb1:"))
            kv.up = True
            moved = await secretstore.migrate(db)
            self.assertEqual(rows[0].value["smtp_password"], secretstore.MARK)
            self.assertEqual(kv.data["config/mail_config"], {"smtp_password": "klar"})
            self.assertEqual(await secretstore.migrate(db), {}, "zweiter Lauf tut nichts")
            report = await secretstore.report(db)
        self.assertEqual(report, {"mail_config": {"smtp_password": "openbao"}})
        self.assertEqual(rows[2].value["password"], "bleibt")

    async def test_mirror_file_never_plain(self):
        # Leer- und Satzzeichen kommen im Chiffrat (Base64) nie vor; "pw" stand
        # dort in gut einem von hundert Läufen zufällig.
        password = "kennwort: streng geheim!"
        cfg = {"smtp_password": password, "smtp_host": "h"}
        sealed = secretstore.seal_local("mail_config", cfg)
        self.assertNotIn(password, json.dumps(sealed))
        self.assertEqual(secretstore.open_local("mail_config", sealed)["smtp_password"], password)
        self.assertEqual(secretstore.seal_local("mail_config", {"smtp_password": secretstore.UNREADABLE})
                         ["smtp_password"], "")

    async def test_every_known_setting_has_fields(self):
        for key, fields in secretstore.FIELDS.items():
            self.assertTrue(fields, key)

    async def test_list_entries_by_id(self):
        """Weitere KIs: Schluessel und Header je Verbindung, Loeschen nimmt sie mit."""
        kv = FakeKV()
        cfg = {"provider": "openai", "api_key": "sk-haupt", "webhook_header": "",
               "connections": [{"id": "k1", "provider": "ollama", "api_key": "sk-eins",
                                "webhook_header": "X-Auth: eins"},
                               {"id": "k2", "provider": "openrouter", "api_key": "sk-zwei",
                                "webhook_header": ""}]}
        with kv.patch():
            stored = await secretstore.hide("ai_config", cfg)
            dump = json.dumps(stored)
            for secret in ("sk-haupt", "sk-eins", "X-Auth: eins", "sk-zwei"):
                self.assertNotIn(secret, dump)
            self.assertEqual(stored["connections"][0]["api_key"], secretstore.MARK)
            self.assertEqual(stored["connections"][1]["webhook_header"], "")
            self.assertEqual(stored["connections"][0]["provider"], "ollama")
            self.assertEqual(secretstore.summary(stored, "ai_config")["connections[k2].api_key"], "openbao")
            clear = await secretstore.reveal("ai_config", stored)
            self.assertEqual(clear, cfg)
            # Verbindung k1 weg: ihr Schluessel verschwindet auch aus OpenBao.
            clear["connections"] = clear["connections"][1:]
            await secretstore.hide("ai_config", clear)
            self.assertNotIn("connections[k1].api_key", kv.data["config/ai_config"])
            self.assertEqual(kv.data["config/ai_config"]["connections[k2].api_key"], "sk-zwei")
        kv.up = False
        with kv.patch():
            local = await secretstore.hide("ai_config", cfg)
            self.assertTrue(local["connections"][0]["api_key"].startswith("sb1:"))
            self.assertEqual((await secretstore.reveal("ai_config", local))["connections"][0]["api_key"], "sk-eins")


class VaultLoginNotWithPlaceholder(_Base):
    async def test_unreadable_master_password(self):
        cfg = {"url": "https://v.example", "email": "a@b", "master_password": secretstore.UNREADABLE}
        with self.assertRaises(vault.VaultError) as ctx:
            await vault._login(cfg)
        self.assertIn("OpenBao", str(ctx.exception))


class StoredSecrets(_Base):
    async def asyncSetUp(self):
        self._cfg = mock.patch.object(vault, "load_config", mock.AsyncMock(return_value={}))
        self._cfg.start()

    async def asyncTearDown(self):
        self._cfg.stop()

    async def test_put_get_remove_in_openbao(self):
        kv, db = FakeKV(), FakeDB()
        with kv.patch():
            row = await vault.put(db, secret_id=None, kind="nas", name="NAS", username="admin", password="pw",
                                  uri="https://nas")
            self.assertEqual(row.backend, "openbao")
            self.assertEqual((row.data, row.username, row.uri), ("", "", ""))
            self.assertEqual(kv.data[f"secrets/{row.id}"]["password"], "pw")
            got = await vault.get(db, row.id)
            self.assertEqual((got["username"], got["password"], got["uri"]), ("admin", "pw", "https://nas"))
            await vault.put(db, secret_id=row.id, kind="nas", name="NAS", username="admin", password=None)
            self.assertEqual((await vault.get(db, row.id))["password"], "pw", "None = unveraendert")
            await vault.set_field(db, row.id, "did", "x1")
            self.assertEqual(kv.data[f"secrets/{row.id}"]["fields"], {"did": "x1"})
            await vault.remove(db, row.id)
        self.assertNotIn(f"secrets/{row.id}", kv.data)

    async def test_outage_falls_back_then_migrates(self):
        kv, db = FakeKV(up=False), FakeDB()
        with kv.patch():
            row = await vault.put(db, secret_id=None, kind="nas", name="NAS", username="u", password="pw")
            self.assertEqual(row.backend, "local")
            self.assertTrue(row.data.startswith("sb1:"))
            kv.up = True
            self.assertEqual(await vault.migrate_to_bao(db), 1)
            self.assertEqual((row.backend, row.data, row.username), ("openbao", "", ""))
            self.assertEqual((await vault.get(db, row.id))["password"], "pw")

    async def test_openbao_down_on_read(self):
        kv, db = FakeKV(), FakeDB()
        with kv.patch():
            row = await vault.put(db, secret_id=None, kind="nas", name="NAS", password="pw")
            kv.read_fails = True
            with self.assertRaises(vault.VaultError):
                await vault.get(db, row.id)


class BaoClient(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        bao.forget()

    async def asyncTearDown(self):
        bao.forget()

    async def test_disabled_without_addr(self):
        with mock.patch.object(bao, "ADDR", ""):
            self.assertFalse(bao.enabled())
            self.assertFalse(await bao.usable())
            with self.assertRaises(bao.BaoError):
                await bao.login()

    async def test_login_unwraps_once_and_relogin_on_403(self):
        calls = []

        class Resp:
            def __init__(self, code, body):
                self.status_code, self._body = code, body

            def json(self):
                return self._body

        async def raw(method, path, token="", json=None):
            calls.append((method, path, token))
            if path == "sys/wrapping/unwrap":
                return Resp(200, {"data": {"secret_id": "sid"}})
            if path == "auth/approle/login":
                assert json == {"role_id": "rid", "secret_id": "sid"}
                return Resp(200, {"auth": {"client_token": f"tok{len([c for c in calls if c[1] == path])}"}})
            if token == "tok1":
                return Resp(403, {"errors": ["permission denied"]})
            return Resp(200, {"data": {"data": {"a": "b"}}})

        hostd_call = mock.AsyncMock(return_value={"role_id": "rid", "wrapped_secret_id": "wrap"})
        with mock.patch.object(bao, "ADDR", "http://openbao:8200"), mock.patch.object(bao, "_raw", raw), \
                mock.patch.object(bao.hostd, "call", hostd_call):
            self.assertEqual(await bao.kv_get("x"), {"a": "b"})
        self.assertEqual(hostd_call.await_count, 2, "nach 403 einmal neu anmelden")
        self.assertIn(("POST", "sys/wrapping/unwrap", "wrap"), calls)
        self.assertEqual(bao._state["token"], "tok2")


# ---------------------------------------------------------------- Hilfen

class StoredSecretRow:
    """Eine Zeile der Tabelle settings."""

    def __init__(self, key, value):
        self.key, self.value = key, value


class _Result:
    def __init__(self, items):
        self._items = items

    def scalars(self):
        return self

    def all(self):
        return list(self._items)

    def __iter__(self):
        return iter(self._items)

    def scalar_one_or_none(self):
        return self._items[0] if self._items else None


class FakeDB:
    def __init__(self, settings=()):
        self.settings = list(settings)
        self.rows = {}
        self._next = 1

    async def execute(self, stmt):
        table = stmt.column_descriptions[0].get("entity") if hasattr(stmt, "column_descriptions") else None
        if table is StoredSecret:
            return _Result([r for r in self.rows.values() if r.backend == "local"])
        known = set(secretstore.FIELDS)
        return _Result([r for r in self.settings if r.key in known])

    async def get(self, model, ident):
        return self.rows.get(ident)

    def add(self, row):
        if getattr(row, "id", None) is None:
            row.id = self._next
            self._next += 1
        self.rows[row.id] = row

    async def flush(self):
        pass

    async def commit(self):
        pass

    async def refresh(self, row):
        pass

    async def delete(self, row):
        self.rows.pop(row.id, None)


if __name__ == "__main__":
    unittest.main()
