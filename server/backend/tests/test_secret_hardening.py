# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Haertung Geheimnis-Speicher (secretbox-Schluessel
#               ausserhalb des Volumes, kein JWT-Rueckfall, Umschluesseln,
#               Sicherung ohne secret.key, Passwortpflicht, fremde Tresor-Eintraege,
#               Entsperren nach dem Neustart)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import backup, secretbox, vault


class _KeyEnv(unittest.TestCase):
    """Jeder Test mit eigenem Datenverzeichnis und frischem Schluessel-Cache."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.data.mkdir()
        self.ext = Path(self.tmp.name) / "secrets" / "secret_key"
        self.ext.parent.mkdir()
        self._patches = [
            mock.patch.object(secretbox, "KEY_FILE", self.data / "secret.key"),
            mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY_FILE": "", "RIMPERIO_SECRET_KEY": "",
                                         "RIMPERIO_SECRETBOX_STRICT": ""}),
        ]
        for p in self._patches:
            p.start()
        secretbox.reset_cache()

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        secretbox.reset_cache()
        self.tmp.cleanup()

    def use_external(self, value: str = "") -> None:
        self.ext.write_text(value or secrets.token_urlsafe(48))
        os.environ["RIMPERIO_SECRET_KEY_FILE"] = str(self.ext)
        secretbox.reset_cache()


class KeySources(_KeyEnv):
    def test_external_file_wins_and_volume_untouched(self):
        self.use_external()
        ct = secretbox.encrypt("master")
        self.assertTrue(ct.startswith(secretbox.PREFIX))
        self.assertEqual(secretbox.decrypt(ct), "master")
        self.assertFalse((self.data / "secret.key").exists(), "kein Schluessel im Volume anlegen")
        self.assertTrue(secretbox.status()["external"])

    def test_missing_external_file_falls_back_to_volume_with_warning(self):
        os.environ["RIMPERIO_SECRET_KEY_FILE"] = str(self.ext)       # Datei fehlt
        with self.assertLogs("rimperio.secretbox", "WARNING"):
            ct = secretbox.encrypt("x")
        self.assertTrue((self.data / "secret.key").exists())
        self.assertEqual(secretbox.status()["source"], "volume")
        self.assertEqual(secretbox.decrypt(ct), "x")

    def test_no_jwt_fallback_when_nothing_writable(self):
        # Datenverzeichnis nicht anlegbar: frueher stilles sha256(JWT_SECRET), jetzt Abbruch.
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("")
        with mock.patch.object(secretbox, "KEY_FILE", blocker / "sub" / "secret.key"):
            secretbox.reset_cache()
            with self.assertRaises(secretbox.SecretBoxError):
                secretbox.encrypt("x")

    def test_switch_to_external_rewraps_legacy(self):
        old = secretbox.encrypt("altes-geheimnis")            # Schluessel im Volume
        self.use_external()                                    # jetzt extern, Volume = Altschluessel
        self.assertEqual(secretbox.decrypt(old), "altes-geheimnis")
        self.assertTrue(secretbox.needs_rewrap(old))
        new = secretbox.rewrap(old)
        self.assertFalse(secretbox.needs_rewrap(new))
        self.assertTrue(secretbox.status()["legacy_file"])
        self.assertTrue(secretbox.retire_legacy_file())
        self.assertFalse((self.data / "secret.key").exists())
        self.assertEqual(secretbox.decrypt(new), "altes-geheimnis")
        with self.assertRaises(secretbox.SecretBoxError):
            secretbox.decrypt(old)                             # Altschluessel ist weg

    def test_retire_refused_while_volume_key_active(self):
        secretbox.encrypt("x")
        with self.assertRaises(secretbox.SecretBoxError):
            secretbox.retire_legacy_file()
        self.assertTrue((self.data / "secret.key").exists())

    def test_old_jwt_values_readable_once(self):
        import hashlib
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from app.config import settings
        import base64
        k = hashlib.sha256(b"rimperio-secretbox|jwt|" + settings.jwt_secret.encode()).digest()
        nonce = secrets.token_bytes(12)
        old = secretbox.PREFIX + base64.b64encode(nonce + AESGCM(k).encrypt(nonce, b"jwt-alt", b"rimperio")).decode()
        self.use_external()
        self.assertEqual(secretbox.decrypt(old), "jwt-alt")
        self.assertTrue(secretbox.needs_rewrap(old))

    def test_plaintext_legacy(self):
        self.use_external()
        self.assertEqual(secretbox.decrypt("klartext"), "klartext")
        self.assertTrue(secretbox.needs_rewrap("klartext"))
        self.assertTrue(secretbox.rewrap("klartext").startswith(secretbox.PREFIX))
        os.environ["RIMPERIO_SECRETBOX_STRICT"] = "true"
        with self.assertRaises(secretbox.SecretBoxError):
            secretbox.decrypt("klartext")

    def test_wrong_key_reports_missing_key(self):
        self.use_external("a" * 40)
        ct = secretbox.encrypt("x")
        self.use_external("b" * 40)
        with self.assertRaises(secretbox.SecretBoxError) as cm:
            secretbox.decrypt(ct)
        self.assertIn("Schlüssel", str(cm.exception))


class BackupRules(unittest.TestCase):
    def test_secret_key_not_in_backup(self):
        for scope, spec in backup.SCOPES.items():
            self.assertNotIn("secret.key", spec.get("files", []), scope)

    def test_sensitive_requires_passphrase(self):
        self.assertTrue(backup.has_sensitive(["nas_backup"]))
        self.assertTrue(backup.has_sensitive(backup.DEFAULT_SCOPES))
        self.assertFalse(backup.has_sensitive(["logs", "branding"]))

        async def run(**kw):
            return await backup.create_backup(None, **kw)
        with self.assertRaises(ValueError) as cm:
            asyncio.run(run(scopes=["users"]))
        self.assertIn("Passwort", str(cm.exception))
        with self.assertRaises(ValueError):
            asyncio.run(run(scopes=["users"], passphrase="kurz"))

    def test_kdf_strength(self):
        from app import backupjobs
        self.assertGreaterEqual(backup.KDF_ITERATIONS, 600_000)
        self.assertGreaterEqual(backupjobs.KDF_ITER, 600_000)
        # alte Sicherungen (210 000 Runden im Manifest) bleiben lesbar
        cipher, params = backup.encrypt_bytes(b"inhalt", "passwort123")
        self.assertEqual(backup.decrypt_bytes(cipher, "passwort123", params), b"inhalt")


class ForeignCiphers(unittest.TestCase):
    def test_personal_folder(self):
        ciphers = [{"id": "1", "folderId": "f"}, {"id": "2", "folderId": None},
                   {"id": "3", "folderId": "f", "organizationId": "o"}, {"id": "4", "folderId": "x", "deletedDate": "z"}]
        self.assertEqual(vault.count_foreign(ciphers, {"folder": "RIMPERIO"}, "f"), 2)

    def test_organization_collection(self):
        ciphers = [{"id": "1", "collectionIds": ["c"]}, {"id": "2", "collectionIds": ["d"]}, {"id": "3"}]
        self.assertEqual(vault.count_foreign(ciphers, {"organization_id": "o", "collection_id": "c"}, None), 2)

    def test_only_rimperio(self):
        self.assertEqual(vault.count_foreign([{"folderId": "f"}], {}, "f"), 0)


class UnlockOnBoot(unittest.TestCase):
    def setUp(self):
        vault.lock()

    def tearDown(self):
        vault.lock()

    def _cfg(self, **kw):
        return {**vault.DEFAULT_CONFIG, "enabled": True, "url": "https://vault.example.de",
                "email": "rimperio@example.de", **kw}

    def test_master_password_never_stored(self):
        stored = vault.storable(self._cfg(unlock_on_boot=True, master_password="geheim", client_secret="cs"))
        self.assertEqual(stored["master_password"], "")
        self.assertEqual(stored["client_secret"], "cs")
        # ohne unlock_on_boot bleibt alles wie bisher (verschluesselt gespeichert)
        self.assertEqual(vault.storable(self._cfg(master_password="geheim"))["master_password"], "geheim")

    def test_locked_until_unlocked(self):
        cfg = vault.apply_ram(self._cfg(unlock_on_boot=True, master_password=""))
        self.assertTrue(vault.is_locked(cfg))
        self.assertTrue(vault.public_config(cfg)["locked"])
        vault.unlock_ram("geheim")
        cfg = vault.apply_ram(self._cfg(unlock_on_boot=True, master_password=""))
        self.assertEqual(cfg["master_password"], "geheim")
        self.assertFalse(vault.is_locked(cfg))
        vault.lock()
        self.assertTrue(vault.is_locked(vault.apply_ram(self._cfg(unlock_on_boot=True))))

    def test_ram_ignores_db_value(self):
        # Stand in der Datenbank noch ein altes Master-Passwort, zaehlt es bei unlock_on_boot nicht.
        cfg = vault.apply_ram(self._cfg(unlock_on_boot=True, master_password="aus-der-db"))
        self.assertTrue(vault.is_locked(cfg))

    def test_not_locked_without_option(self):
        self.assertFalse(vault.is_locked(vault.apply_ram(self._cfg(master_password=""))))

    def test_login_refused_while_locked(self):
        with self.assertRaises(vault.VaultLocked):
            asyncio.run(vault._login(self._cfg(unlock_on_boot=True, master_password="")))

    def test_event_registered(self):
        from app import alerts
        self.assertIn("vault_locked", alerts.EVENTS)


if __name__ == "__main__":
    unittest.main()
