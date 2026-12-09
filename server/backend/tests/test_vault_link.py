# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.08.23.45.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Vaultwarden-Eintraege auflisten und zuordnen,
#               TOTP-Schluessel lesen (app/vault.py) - ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import secrets
import time
import unittest

from app import vault


def _cipher(key: bytes, cid: str, name: str, user: str, uri: str = "", totp: str = "", deleted: bool = False,
            ctype: int = 1, folder: str = "") -> dict:
    return {"id": cid, "type": ctype, "organizationId": None, "folderId": folder or None,
            "deletedDate": "2026-12-01T00:00:00Z" if deleted else None,
            "name": vault.enc_text(name, key), "revisionDate": "2026-12-08T20:00:00Z",
            "login": {"username": vault.enc_text(user, key), "password": vault.enc_text("pw", key),
                      "totp": vault.enc_text(totp, key) if totp else None,
                      "uris": [{"uri": vault.enc_text(uri, key)}] if uri else None}}


class VaultList(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.key = secrets.token_bytes(64)
        vault._SESSION.clear()
        vault._SESSION.token, vault._SESSION.expires = "x", time.time() + 600
        vault._SESSION.user_key = self.key
        k = self.key
        self.data = {"folders": [{"id": "f1", "name": vault.enc_text("Netzwerk", k)}],
                     "profile": {"organizations": []},
                     "ciphers": [_cipher(k, "c1", "FRITZ!Box Homelab", "Philipp", "http://fritz.box",
                                         "JBSWY3DPEHPK3PXP", folder="f1"),
                                 _cipher(k, "c2", "Synology", "admin", "https://nas.local:5001"),
                                 _cipher(k, "c3", "Alt", "x", deleted=True),
                                 _cipher(k, "c4", "Notiz", "", ctype=2)]}
        self._orig = vault._sync

        async def fake_sync(cfg):
            return self.data

        vault._sync = fake_sync

    async def asyncTearDown(self):
        vault._sync = self._orig
        vault._SESSION.clear()

    async def test_lists_logins_without_secrets(self):
        items = await vault.vault_list({})
        self.assertEqual([i["id"] for i in items], ["c1", "c2"])
        box = items[0]
        self.assertEqual(box["name"], "FRITZ!Box Homelab")
        self.assertEqual(box["username"], "Philipp")
        self.assertEqual(box["folder"], "Netzwerk")
        self.assertTrue(box["has_totp"])
        self.assertTrue(box["has_password"])
        self.assertNotIn("password", box)
        self.assertNotIn("totp", box)
        self.assertFalse(items[1]["has_totp"])

    async def test_search(self):
        self.assertEqual([i["id"] for i in await vault.vault_list({}, "fritz")], ["c1"])
        self.assertEqual([i["id"] for i in await vault.vault_list({}, "nas.local")], ["c2"])
        self.assertEqual([i["id"] for i in await vault.vault_list({}, "netzwerk")], ["c1"])
        self.assertEqual(await vault.vault_list({}, "gibtsnicht"), [])


class Totp(unittest.TestCase):
    def test_formats(self):
        import pyotp
        want = pyotp.TOTP("JBSWY3DPEHPK3PXP").now()
        self.assertEqual(vault.totp_now("JBSWY3DPEHPK3PXP"), want)
        self.assertEqual(vault.totp_now("jbsw y3dp ehpk 3pxp"), want)
        self.assertEqual(vault.totp_now("otpauth://totp/FRITZ!Box:Philipp?secret=JBSWY3DPEHPK3PXP&issuer=FRITZ!Box"),
                         want)
        # Aussteller in Name und Parameter verschieden - das Geheimnis reicht
        self.assertEqual(vault.totp_now("otpauth://totp/A:b?secret=JBSWY3DPEHPK3PXP&issuer=B"), want)

    def test_unreadable(self):
        for bad in ("", "kein base32!", "otpauth://totp/x?issuer=y"):
            with self.assertRaises(vault.VaultError):
                vault.totp_for(bad)


class Schema(unittest.TestCase):
    def test_linked_column(self):
        from app.models import StoredSecret
        self.assertIn("linked", StoredSecret.__table__.columns)
        self.assertTrue(all("IF NOT EXISTS" in sql for sql in vault.SCHEMA_SQL))


if __name__ == "__main__":
    unittest.main()
