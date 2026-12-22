# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.03.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Geheimnisse aus OpenBao in der Sicherung
#               (app/backupsecrets.py) - Mitnehmen, Zurücklegen in OpenBao oder
#               secretbox, Modus merge, Verweise ins Leere
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import json
import unittest
from unittest import mock

from app import backupsecrets as bs
from app import secretstore, vault
from app.models import StoredSecret
from test_openbao_store import FakeDB, FakeKV, StoredSecretRow, _Base


def secret_row(ident, backend="openbao", name="NAS"):
    row = StoredSecret(kind="nas", name=name, backend=backend, data="", username="", uri="")
    row.id = ident
    return row


class Settings(_Base):
    async def test_roundtrip_to_new_server(self):
        old = FakeKV()
        with old.patch():
            stored = await secretstore.hide("mail_config", {"smtp_password": "geheim", "smtp_host": "h",
                                                            "relay_password": ""})
            exported, bad = await bs.export_settings([StoredSecretRow("mail_config", stored),
                                                      StoredSecretRow("ldap", {"host": "x"})])
        self.assertEqual(bad, [])
        self.assertEqual(exported, {"mail_config": {"smtp_password": "geheim"}})
        # Neuer Server: Zeile aus der Sicherung (nur Verweis), OpenBao leer.
        new = FakeKV()
        row = StoredSecretRow("mail_config", json.loads(json.dumps(stored)))
        with new.patch():
            self.assertEqual(await bs.dangling_settings([row]), ["Einstellung mail_config"])
            done = await bs.import_settings([row], exported, "replace")
            self.assertEqual(done, ["mail_config"])
            self.assertEqual(new.data["config/mail_config"], {"smtp_password": "geheim"})
            self.assertEqual(row.value["smtp_password"], secretstore.MARK)
            self.assertEqual(row.value["smtp_host"], "h")
            self.assertEqual(await bs.dangling_settings([row]), [])

    async def test_restore_without_openbao_uses_secretbox(self):
        row = StoredSecretRow("sso_config", {"client_id": "c", "client_secret": secretstore.MARK})
        kv = FakeKV(up=False)
        with kv.patch():
            await bs.import_settings([row], {"sso_config": {"client_secret": "s3"}}, "replace")
            self.assertTrue(row.value["client_secret"].startswith("sb1:"))
            self.assertEqual((await secretstore.reveal("sso_config", row.value))["client_secret"], "s3")

    async def test_merge_keeps_current(self):
        kv = FakeKV()
        kv.data["config/sso_config"] = {"client_secret": "aktuell"}
        row = StoredSecretRow("sso_config", {"client_secret": secretstore.MARK})
        with kv.patch():
            self.assertEqual(await bs.import_settings([row], {"sso_config": {"client_secret": "alt"}}, "merge"), [])
            self.assertEqual(kv.data["config/sso_config"]["client_secret"], "aktuell")
            await bs.import_settings([row], {"sso_config": {"client_secret": "alt"}}, "replace")
            self.assertEqual(kv.data["config/sso_config"]["client_secret"], "alt")

    async def test_unreadable_is_reported(self):
        kv = FakeKV()
        row = StoredSecretRow("sso_config", {"client_secret": secretstore.MARK})
        with kv.patch():
            out, bad = await bs.export_settings([row])
            self.assertEqual(out, {})
            self.assertIn("fehlt in OpenBao", bad[0])
            kv.read_fails = True
            out, bad = await bs.export_settings([row])
            self.assertIn("weg", bad[0])
            self.assertIn("nicht erreichbar", (await bs.dangling_settings([row]))[0])

    async def test_secretbox_fields_untouched(self):
        kv = FakeKV()
        with kv.patch():
            kv.up = False
            stored = await secretstore.hide("mail_config", {"smtp_password": "a", "relay_password": "b"})
            kv.up = True
            # Gemischt: eines in OpenBao, eines secretbox.
            stored["smtp_password"] = secretstore.MARK
            row = StoredSecretRow("mail_config", stored)
            await bs.import_settings([row], {"mail_config": {"smtp_password": "neu"}}, "replace")
            clear = await secretstore.reveal("mail_config", row.value)
        self.assertEqual((clear["smtp_password"], clear["relay_password"]), ("neu", "b"))


class Secrets(_Base):
    async def asyncSetUp(self):
        self._cfg = mock.patch.object(vault, "load_config", mock.AsyncMock(return_value={}))
        self._cfg.start()

    async def asyncTearDown(self):
        self._cfg.stop()

    async def test_roundtrip(self):
        old, db = FakeKV(), FakeDB()
        with old.patch():
            row = await vault.put(db, secret_id=None, kind="nas", name="NAS", username="admin", password="pw")
            local = secret_row(99, backend="local")
            exported, bad = await bs.export_secrets([row, local])
        self.assertEqual(bad, [])
        self.assertEqual(list(exported), [str(row.id)])
        self.assertEqual(exported[str(row.id)]["password"], "pw")

        new, db2 = FakeKV(), FakeDB()
        restored = secret_row(row.id)
        db2.add(restored)
        with new.patch():
            self.assertEqual(len(await bs.dangling_secrets([restored])), 1)
            self.assertEqual(await bs.import_secrets(db2, [restored], exported, "replace"), [row.id])
            self.assertEqual(restored.backend, "openbao")
            self.assertEqual((await vault.get(db2, row.id))["password"], "pw")
            self.assertEqual(await bs.dangling_secrets([restored]), [])

    async def test_without_openbao_local(self):
        db = FakeDB()
        restored = secret_row(5)
        db.add(restored)
        kv = FakeKV(up=False)
        with kv.patch():
            await bs.import_secrets(db, [restored], {"5": {"username": "u", "password": "pw"}}, "replace")
            self.assertEqual(restored.backend, "local")
            self.assertTrue(restored.data.startswith("sb1:"))
            self.assertEqual((await vault.get(db, 5))["password"], "pw")

    async def test_merge_keeps_current(self):
        kv, db = FakeKV(), FakeDB()
        kv.data["secrets/7"] = {"password": "aktuell"}
        row = secret_row(7)
        db.add(row)
        with kv.patch():
            self.assertEqual(await bs.import_secrets(db, [row], {"7": {"password": "alt"}}, "merge"), [])
        self.assertEqual(kv.data["secrets/7"]["password"], "aktuell")


if __name__ == "__main__":
    unittest.main()
