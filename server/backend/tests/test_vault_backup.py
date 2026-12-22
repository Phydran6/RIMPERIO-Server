# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.13.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: der ganze Tresor in der Sicherung (ab 0.61) -
#               openbao/vault.json über hostd bao.snapshot, Zurückspielen mit
#               den Teilen über bao.restore, danach neu anmelden
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import backup, bao, backupsecrets, dbcreds, hostd, secretbox, vault

BUNDLE = {"v": 1, "kind": "rimperio-openbao-snapshot", "created": "2026-12-23T10:00:00Z", "server": "srv",
          "scheme": "2of3", "threshold": 2, "shares": 3, "ids": ["aaaaaaaa", "bbbbbbbb", "cccccccc"],
          "snapshot": "U05BUA==", "snapshot_sha256": "x", "token_box": "Ym94"}


class FakeSession:
    async def commit(self):
        pass

    async def execute(self, *a, **k):
        raise AssertionError("keine Datenbank im Test")


class VaultBackup(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.result = {"bao.snapshot": dict(BUNDLE)}
        self.fail = {}

        async def call(action, timeout=60.0, **params):
            self.calls.append((action, timeout, params))
            if action in self.fail:
                raise hostd.HostdError(self.fail[action])
            return self.result.get(action)

        async def dump(session, table, sink):
            sink.write(b"")
            return 0

        async def restore_table(session, table, raw, mode):
            self.calls.append(("table", table, None))
            return {"table": table, "inserted": 0, "skipped": 0}

        async def nothing(*a, **k):
            return []

        async def collect(session, scope):
            return {}, []

        self.renewed = []

        async def after():
            self.renewed.append(True)

        for p in (
            mock.patch.object(backup, "BACKUP_DIR", Path(self.tmp.name)),
            mock.patch.object(backup, "_dump_table", dump),
            mock.patch.object(backup, "_restore_table", restore_table),
            mock.patch.object(backup, "_collect_files", lambda specs: []),
            mock.patch.object(backup, "_write_files", lambda files: 0),
            mock.patch.object(backupsecrets, "collect", collect),
            mock.patch.object(backupsecrets, "dangling", nothing),
            mock.patch.object(vault, "reencrypt_all", mock.AsyncMock(return_value={"failed": []})),
            mock.patch.object(secretbox, "reset_cache", lambda: None),
            mock.patch.object(bao, "ADDR", "http://openbao:8200"),
            mock.patch.object(hostd, "call", call),
            mock.patch.object(hostd, "drop_tls", lambda: self.calls.append(("drop_tls", 0, None))),
            mock.patch.object(dbcreds, "after_vault_restore", after),
        ):
            p.start()
            self.addCleanup(p.stop)

    async def _backup(self, scopes=("settings",)):
        return await backup.create_backup(FakeSession(), scopes=list(scopes), passphrase="x" * 16)

    def _entries(self, manifest):
        payload = backup.decrypt_bytes(
            zipfile.ZipFile(Path(self.tmp.name) / manifest["name"]).read("payload.bin"),
            "x" * 16, manifest["encryption"])
        z = zipfile.ZipFile(__import__("io").BytesIO(payload))
        return z, z.namelist()

    async def test_snapshot_included(self):
        m = await self._backup()
        self.assertTrue(m["openbao_vault"]["included"])
        self.assertEqual(m["openbao_vault"]["threshold"], 2)
        self.assertNotIn("token_box", json.dumps(m))          # Manifest ist Klartext
        z, names = self._entries(m)
        self.assertIn(backup.VAULT_ENTRY, names)
        self.assertEqual(json.loads(z.read(backup.VAULT_ENTRY))["token_box"], "Ym94")
        self.assertEqual(self.calls[0][0], "bao.snapshot")

    async def test_without_settings_no_snapshot(self):
        m = await self._backup(("logs",))
        self.assertIsNone(m["openbao_vault"])
        self.assertNotIn("bao.snapshot", [c[0] for c in self.calls])

    async def test_reason_when_missing(self):
        self.fail["bao.snapshot"] = "kein Wiederherstellungsschlüssel eingerichtet"
        m = await self._backup()
        self.assertFalse(m["openbao_vault"]["included"])
        self.assertIn("Wiederherstellungsschlüssel", m["openbao_vault"]["reason"])
        _, names = self._entries(m)
        self.assertNotIn(backup.VAULT_ENTRY, names)
        with mock.patch.object(bao, "ADDR", ""):
            m = await self._backup()
        self.assertEqual(m["openbao_vault"]["reason"], backup.VAULT_OFF)

    async def test_restore_vault_first(self):
        m = await self._backup()
        self.result["bao.restore"] = {"restored": True, "recovery": {"shares": ["neu1", "neu2", "neu3"]}}
        res = await backup.restore_backup(FakeSession(), m["name"], passphrase="x" * 16,
                                          vault_shares=[" teil1 ", "teil2", ""])
        order = [c[0] for c in self.calls]
        self.assertLess(order.index("bao.restore"), order.index("table"))
        _, timeout, params = self.calls[order.index("bao.restore")]
        self.assertEqual(params["keys"], ["teil1", "teil2"])
        self.assertEqual(json.loads(params["bundle"])["kind"], "rimperio-openbao-snapshot")
        self.assertGreaterEqual(timeout, 600)
        self.assertIn("drop_tls", order)
        self.assertEqual(self.renewed, [True])
        self.assertEqual(res["vault"]["recovery"]["shares"], ["neu1", "neu2", "neu3"])

    async def test_restore_without_shares_leaves_vault(self):
        m = await self._backup()
        res = await backup.restore_backup(FakeSession(), m["name"], passphrase="x" * 16)
        self.assertNotIn("bao.restore", [c[0] for c in self.calls])
        self.assertIsNone(res["vault"])

    async def test_wrong_shares_change_nothing(self):
        m = await self._backup()
        self.fail["bao.restore"] = "die Teile passen nicht zu dieser Sicherung"
        with self.assertRaises(ValueError) as err:
            await backup.restore_backup(FakeSession(), m["name"], passphrase="x" * 16, vault_shares=["a", "b"])
        self.assertIn("passen nicht", str(err.exception))
        self.assertNotIn("table", [c[0] for c in self.calls])
        self.assertEqual(self.renewed, [])

    async def test_backup_without_vault(self):
        self.fail["bao.snapshot"] = "im Cluster nicht"
        m = await self._backup()
        with self.assertRaises(ValueError) as err:
            await backup.restore_backup(FakeSession(), m["name"], passphrase="x" * 16, vault_shares=["a"])
        self.assertIn("nicht den ganzen Tresor", str(err.exception))


class AfterVaultRestore(unittest.IsolatedAsyncioTestCase):
    async def test_new_accounts(self):
        steps = []

        async def backend():
            steps.append(("backend", dbcreds._state["lease"]))

        async def syslog():
            steps.append(("syslog", dbcreds._state["syslog_lease"]))
            raise RuntimeError("weg")

        with mock.patch.object(dbcreds, "active", lambda: True), \
                mock.patch.object(dbcreds, "refresh_backend", backend), \
                mock.patch.object(dbcreds, "refresh_syslog", syslog), \
                mock.patch.dict(dbcreds._state, {"lease": "alt", "syslog_lease": "alt", "error": ""}):
            await dbcreds.after_vault_restore()
            self.assertEqual(steps, [("backend", ""), ("syslog", "")])
            self.assertIn("Syslog", dbcreds._state["error"])


if __name__ == "__main__":
    unittest.main()
