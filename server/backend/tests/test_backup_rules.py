# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Regeln fuer Sicherungen laut ISO- und
#               Cluster-Konzept (gleiche Hauptversion, nie auf einen aelteren
#               Server, nicht erzwingbar, immer verschluesselt)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app import backup


class VersionRuleTest(unittest.TestCase):
    def level(self, b, s):
        return backup.compare_versions(b, s)["level"]

    def test_gleiche_hauptversion_aelter_erlaubt(self):
        self.assertEqual(self.level("2.1.0", "2.4.3"), "info")
        self.assertEqual(self.level("2.4.3", "2.4.3"), "ok")

    def test_neuer_gesperrt(self):
        self.assertEqual(self.level("2.4.0", "2.1.0"), "blocking")
        self.assertEqual(self.level("2.1.1", "2.1.0"), "blocking")

    def test_andere_hauptversion_gesperrt(self):
        self.assertEqual(self.level("1.9.0", "2.0.0"), "blocking")
        self.assertEqual(self.level("3.0.0", "2.9.9"), "blocking")

    def test_alte_zeitstempel_gelten_als_aelter(self):
        self.assertEqual(self.level("2026.11.21.10.00.00", "0.26.0"), "info")

    def test_unlesbar_nur_warnung(self):
        self.assertEqual(self.level("", "0.26.0"), "warn")


class RestoreBlockedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(backup, "BACKUP_DIR", Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def _write(self, version):
        name = "rimperio-backup-20261212-120000.zip"
        with zipfile.ZipFile(Path(self.tmp.name) / name, "w") as z:
            z.writestr("manifest.json", json.dumps({"server_version": version, "format_version": 1}))
            z.writestr("payload.zip", b"")
        return name

    def test_erzwingen_hilft_nicht(self):
        name = self._write("9.0.0")
        with mock.patch.object(backup.settings, "app_version", "0.26.0"):
            with self.assertRaises(ValueError) as cm:
                asyncio.run(backup.restore_backup(None, name, force_version_mismatch=True))
        self.assertIn("Hauptversion", str(cm.exception))


class AlwaysEncryptedTest(unittest.TestCase):
    def test_ohne_passwort_nimmt_server_schluessel(self):
        """Ohne Passwort fragt create_backup den Backup-Schluessel des Servers."""
        calls = []

        async def key(session, create=False):
            calls.append(create)
            return ""                      # nicht lesbar -> klare Fehlermeldung

        with mock.patch.object(backup, "_server_backup_key", key):
            with self.assertRaises(ValueError) as cm:
                asyncio.run(backup.create_backup(None, scopes=["logs"]))
        self.assertEqual(calls, [True])
        self.assertIn("verschlüsselt", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
