# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.09.19.30.00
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


class _VaultData(unittest.IsolatedAsyncioTestCase):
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



class VaultList(_VaultData):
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


class FindTotp(_VaultData):
    """TOTP einer Box in einem anderen Eintrag finden (z. B. dem, den bisher n8n benutzt hat)."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        k = self.key
        self.data["ciphers"] += [
            _cipher(k, "c5", "RIMPERIO FRITZ!Box Homelab", "Philipp", "http://192.168.10.1"),
            _cipher(k, "c6", "Router Eltern", "philipp", "https://192.168.178.1/", "GEZDGNBVGY3TQOJQ"),
            _cipher(k, "c7", "Eltern Internet", "Philipp", "", "MFRGGZDFMZTWQ2LK"),
            _cipher(k, "c8", "FRITZ Eltern alt", "Philipp", "", "MFRGGZDFMZTWQ2LK", deleted=True)]

    async def test_by_host(self):
        found, names = await vault.vault_find_totp({}, "Philipp", ["192.168.178.1"], ["Eltern"])
        self.assertEqual(found["id"], "c6")              # Adresse schlaegt Name, Benutzer ohne Gross/klein
        self.assertEqual(found["totp"], "GEZDGNBVGY3TQOJQ")
        self.assertEqual(names, ["Router Eltern"])

    async def test_by_hostname_in_uri(self):
        found, _ = await vault.vault_find_totp({}, "Philipp", ["fritz.box"], [])
        self.assertEqual(found["id"], "c1")

    async def test_by_name_when_no_host_matches(self):
        found, _ = await vault.vault_find_totp({}, "Philipp", ["10.0.0.1"], ["Eltern"])
        self.assertIsNone(found)                         # c6 und c7 heissen beide "...Eltern..."

    async def test_entry_without_totp_and_own_entry_are_skipped(self):
        found, names = await vault.vault_find_totp({}, "Philipp", ["192.168.10.1"], ["Homelab"])
        self.assertEqual(found["id"], "c1")              # c5 (Adresse passt) hat kein TOTP
        found, names = await vault.vault_find_totp({}, "Philipp", ["fritz.box"], ["Homelab"], skip_ids=("c1",))
        self.assertIsNone(found)
        self.assertEqual(names, [])

    async def test_other_user_no_match(self):
        self.assertEqual(await vault.vault_find_totp({}, "admin", ["192.168.178.1"], ["Eltern"]), (None, []))
        self.assertEqual(await vault.vault_find_totp({}, "", ["192.168.178.1"]), (None, []))

    async def test_uri_host(self):
        self.assertEqual(vault._uri_host("https://Fritz.Box:443/login"), "fritz.box")
        self.assertEqual(vault._uri_host("192.168.178.1"), "192.168.178.1")
        self.assertEqual(vault._uri_host("http://[fd00::1]/"), "fd00::1")
        self.assertEqual(vault._uri_host(""), "")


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
