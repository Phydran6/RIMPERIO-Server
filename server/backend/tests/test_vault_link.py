# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.10.21.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Vaultwarden-Eintraege auflisten und zuordnen,
#               TOTP-Schluessel lesen, Eintraege mit eigenem Schluessel, immer
#               live lesen, nur verschluesselte Referenz, Vorschlag fuer ein
#               System (app/vault.py) - ohne Datenbank, ohne Netz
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
        # wiederholbar: jede Anweisung darf bei jedem Start laufen
        self.assertTrue(all("IF NOT EXISTS" in sql or "ALTER COLUMN" in sql for sql in vault.SCHEMA_SQL))

    def test_reference_column_holds_ciphertext(self):
        from app.models import StoredSecret
        self.assertGreaterEqual(StoredSecret.__table__.columns["external_id"].type.length, 256)


def _with_item_key(base: bytes, cid: str, name: str, user: str, uri: str = "", totp: str = "") -> dict:
    """Eintrag wie von neueren Bitwarden-Clients: eigener Schluessel im Feld ``key``."""
    own = secrets.token_bytes(64)
    c = _cipher(own, cid, name, user, uri, totp)
    c["key"] = vault.enc_string(own, base)
    return c


class ItemKeys(_VaultData):
    """Bis 0.21.3 fehlten Eintraege mit eigenem Schluessel still in der Auswahl."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.data["ciphers"].append(_with_item_key(self.key, "c5", "Praxis FRITZ!Box", "Backup",
                                                   "http://192.168.10.1", "JBSWY3DPEHPK3PXP"))

    async def test_listed(self):
        stats = {}
        items = await vault.vault_list({}, stats=stats)
        self.assertIn("c5", [i["id"] for i in items])
        self.assertEqual(stats, {"total": 3, "unreadable": 0})
        five = next(i for i in items if i["id"] == "c5")
        self.assertEqual(five["username"], "Backup")
        self.assertTrue(five["has_totp"])

    async def test_decrypt_with_item_key(self):
        c = self.data["ciphers"][-1]
        item = vault._decrypt_cipher(c, vault.item_key(c, self.key))
        self.assertEqual(item["totp"], "JBSWY3DPEHPK3PXP")
        self.assertEqual(item["password"], "pw")

    async def test_find_totp_reads_item_key(self):
        found, _ = await vault.vault_find_totp({}, "Backup", ["192.168.10.1"], [])
        self.assertEqual(found["id"], "c5")

    async def test_unreadable_counted_not_hidden(self):
        bad = _cipher(secrets.token_bytes(64), "c6", "Fremd", "x")
        self.data["ciphers"].append(bad)
        stats = {}
        items = await vault.vault_list({}, stats=stats)
        self.assertNotIn("c6", [i["id"] for i in items])
        self.assertEqual(stats["unreadable"], 1)

    async def test_no_limit(self):
        for n in range(250):
            self.data["ciphers"].append(_cipher(self.key, f"n{n}", f"Eintrag {n:03d}", "u"))
        self.assertEqual(len(await vault.vault_list({})), 253)


class LiveRead(unittest.IsolatedAsyncioTestCase):
    """Jeder Gebrauch liest den Eintrag per HTTPS - ein geaendertes Passwort gilt sofort."""

    async def test_every_get_asks_the_vault(self):
        key = secrets.token_bytes(64)
        vault._SESSION.clear()
        vault._SESSION.token, vault._SESSION.expires, vault._SESSION.user_key = "x", time.time() + 600, key
        pw = ["alt"]
        calls = []

        async def fake_request(cfg, method, path, **kw):
            calls.append(path)
            c = _cipher(key, "c1", "FRITZ!Box", "Backup")
            c["login"]["password"] = vault.enc_text(pw[0], key)
            return c

        orig = vault._request
        vault._request = fake_request
        try:
            self.assertEqual((await vault.vault_get({}, "c1"))["password"], "alt")
            pw[0] = "neu"
            self.assertEqual((await vault.vault_get({}, "c1", fresh=False))["password"], "neu")
        finally:
            vault._request = orig
            vault._SESSION.clear()
        self.assertEqual(len(calls), 2)
        self.assertFalse(hasattr(vault, "CACHE_SECONDS"))


class Reference(unittest.TestCase):
    """In RIMPERIO liegt nur die verschluesselte Referenz auf den Eintrag."""

    def setUp(self):
        # Eigener Testschluessel - die CI hat kein /app/data und keinen Server-Schluessel.
        import os
        from unittest import mock
        from app import secretbox
        self._env = mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY": "t" * 40, "RIMPERIO_SECRET_KEY_FILE": "",
                                                 "RIMPERIO_SECRETBOX_STRICT": ""})
        self._env.start()
        secretbox.reset_cache()

    def tearDown(self):
        from app import secretbox
        self._env.stop()
        secretbox.reset_cache()

    def test_ref_is_encrypted(self):
        from app import secretbox
        from app.models import StoredSecret
        row = StoredSecret(kind="fritzbox", name="FRITZ!Box Homelab", backend="vaultwarden")
        vault._set_ref(row, "0b6f3c1e-1111-2222-3333-444455556666")
        self.assertTrue(secretbox.is_encrypted(row.external_id))
        self.assertNotIn("0b6f3c1e", row.external_id)
        self.assertEqual(vault.ref(row), "0b6f3c1e-1111-2222-3333-444455556666")
        self.assertLessEqual(len(row.external_id), 512)

    def test_legacy_plain_ref_still_readable(self):
        from app.models import StoredSecret
        row = StoredSecret(kind="nas", name="NAS", backend="vaultwarden", external_id="c1")
        self.assertEqual(vault.ref(row), "c1")

    def test_public_secret_shows_plain_ref(self):
        from app.models import StoredSecret
        row = StoredSecret(id=3, kind="nas", name="NAS", backend="vaultwarden", linked=True)
        vault._set_ref(row, "c9")
        self.assertEqual(vault.public_secret(row)["external_id"], "c9")


class Rank(unittest.TestCase):
    ITEMS = [
        {"id": "a", "name": "Fritz!Box User", "username": "Philipp", "uri": "", "has_password": True,
         "has_totp": False},
        {"id": "b", "name": "FRITZ!Box Homelab", "username": "Backup", "uri": "http://192.168.10.1",
         "has_password": True, "has_totp": True},
        {"id": "c", "name": "Videos User", "username": "Videos", "uri": "", "has_password": True,
         "has_totp": False},
    ]

    def test_best_for_fritzbox(self):
        r = vault.rank(self.ITEMS, ["192.168.10.1"], ["Homelab"], ("fritz",), want_totp=True)
        self.assertEqual([i["id"] for i in r], ["b", "a"])
        self.assertIn("Adresse passt", r[0]["why"])
        self.assertIn("mit TOTP", r[0]["why"])

    def test_unrelated_not_suggested(self):
        r = vault.rank(self.ITEMS, ["10.9.9.9"], ["Keller"], ("fritz",))
        self.assertNotIn("c", [i["id"] for i in r])


if __name__ == "__main__":
    unittest.main()
