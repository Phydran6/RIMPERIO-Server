# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.17.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Proxmox-Login im Tresor (app/pve.py) - bei
#               jeder Verbindung live aus Vaultwarden gelesen, Token/Passwort
#               aus dem Benutzer abgeleitet, Altbestand wandert in den Tresor,
#               kein Klartext mehr in pve_hosts; Vorschlag fuer Proxmox
#               (app/routes/vault.py) - ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import unittest
from unittest import mock

import httpx

from app import pve, vault
from app.models import PveHost
from app.routes import vault as vault_routes


def _host(**kw) -> PveHost:
    base = dict(id=1, name="pve1", url="https://pve1.lan:8006", auth_type="token",
                token_id="root@pam!rimperio", username="", secret="", secret_id=None, verify_tls=False)
    base.update(kw)
    return PveHost(**base)


class _Session:
    """Ersatz fuer database.async_session(): `async with` liefert ein Objekt."""

    def __init__(self, db=None):
        self.db = db or object()

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *exc):
        return False


class LoginFor(unittest.IsolatedAsyncioTestCase):
    async def test_without_vault_uses_host_fields(self):
        self.assertEqual(await pve.login_for(_host(secret="s1")), ("token", "root@pam!rimperio", "s1"))
        h = _host(auth_type="password", token_id="", username="root@pam", secret="pw")
        self.assertEqual(await pve.login_for(h), ("password", "root@pam", "pw"))

    async def test_reads_vault_live_every_time(self):
        entries = [{"username": "root@pam!rimperio", "password": "alt"},
                   {"username": "root@pam!rimperio", "password": "neu"}]
        get = mock.AsyncMock(side_effect=entries)
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            h = _host(secret_id=7)
            self.assertEqual(await pve.login_for(h), ("token", "root@pam!rimperio", "alt"))
            self.assertEqual(await pve.login_for(h), ("token", "root@pam!rimperio", "neu"))
        self.assertEqual(get.await_count, 2)
        self.assertEqual(get.await_args.args[1], 7)

    async def test_user_in_entry_decides_auth(self):
        get = mock.AsyncMock(return_value={"username": "admin@pve", "password": "pw"})
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            self.assertEqual(await pve.login_for(_host(secret_id=3)), ("password", "admin@pve", "pw"))
        get = mock.AsyncMock(return_value={"username": "", "password": "tok"})
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            self.assertEqual(await pve.login_for(_host(secret_id=3)), ("token", "root@pam!rimperio", "tok"))

    async def test_vault_error_becomes_pve_error(self):
        get = mock.AsyncMock(side_effect=vault.VaultError("gesperrt"))
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            with self.assertRaises(pve.PveError) as ctx:
                await pve.login_for(_host(secret_id=3))
        self.assertIn("Tresor", str(ctx.exception))


class ClientUsesVault(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.seen = []

        def fake(request: httpx.Request) -> httpx.Response:
            self.seen.append(request)
            if request.url.path.endswith("/access/ticket"):
                return httpx.Response(200, json={"data": {"ticket": "T1", "CSRFPreventionToken": "C"}})
            return httpx.Response(200, json={"data": {"version": "8.3"}})

        pve.PveClient.transport = httpx.MockTransport(fake)

    async def asyncTearDown(self):
        pve.PveClient.transport = None

    async def test_token_header_from_vault(self):
        get = mock.AsyncMock(return_value={"username": "root@pam!rimperio", "password": "geheim"})
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            async with pve.PveClient(_host(secret_id=5)) as c:
                await c.get("/version")
                self.assertEqual(c.auth_headers(), {"Authorization": "PVEAPIToken=root@pam!rimperio=geheim"})
        self.assertEqual(self.seen[0].headers["Authorization"], "PVEAPIToken=root@pam!rimperio=geheim")

    async def test_password_login_from_vault(self):
        get = mock.AsyncMock(return_value={"username": "root@pam", "password": "pw"})
        with mock.patch("app.database.async_session", lambda: _Session()), mock.patch.object(vault, "get", get):
            async with pve.PveClient(_host(secret_id=5)) as c:
                self.assertEqual(c.auth_kind, "password")
                self.assertEqual(c.auth_headers(), {"Cookie": "PVEAuthCookie=T1"})
        self.assertIn(b"username=root%40pam", self.seen[0].content)


class StoreLogin(unittest.IsolatedAsyncioTestCase):
    async def test_moves_secret_into_vault(self):
        db = mock.AsyncMock()
        put = mock.AsyncMock(return_value=mock.Mock(id=11))
        h = _host(secret="klartext")
        with mock.patch.object(vault, "put", put):
            await pve.store_login(db, h, "root@pam!rimperio", "klartext")
        kw = put.await_args.kwargs
        self.assertEqual((kw["kind"], kw["username"], kw["password"]), ("pve", "root@pam!rimperio", "klartext"))
        self.assertEqual(kw["uri"], "https://pve1.lan:8006")
        self.assertEqual((h.secret_id, h.secret), (11, ""))          # nur noch die Referenz
        db.commit.assert_awaited()

    async def test_switch_to_password_login(self):
        h = _host(secret_id=4)
        with mock.patch.object(vault, "put", mock.AsyncMock(return_value=mock.Mock(id=4))) as put:
            await pve.store_login(mock.AsyncMock(), h, "admin@pve", None)
        self.assertIsNone(put.await_args.kwargs["password"])          # None = Passwort unveraendert
        self.assertEqual((h.auth_type, h.username, h.token_id), ("password", "admin@pve", ""))

    async def test_vault_error_rolls_back_and_keeps_host(self):
        db = mock.AsyncMock()
        h = _host(secret="klartext")
        with mock.patch.object(vault, "put", mock.AsyncMock(side_effect=vault.VaultError("gesperrt"))):
            with self.assertRaises(vault.VaultError):
                await pve.store_login(db, h, "root@pam!rimperio", "klartext")
        db.rollback.assert_awaited()
        db.commit.assert_not_awaited()
        self.assertEqual((h.secret, h.secret_id), ("klartext", None))


class MoveLogins(unittest.IsolatedAsyncioTestCase):
    def _db(self, hosts):
        db = mock.AsyncMock()
        result = mock.Mock()
        result.scalars.return_value = iter([h.id for h in hosts if h.secret])
        db.execute.return_value = result
        db.get.side_effect = lambda model, hid: next(h for h in hosts if h.id == hid)
        return db

    async def test_moves_legacy_and_keeps_failed(self):
        a = _host(id=1, name="a", secret="s-a")
        b = _host(id=2, name="b", auth_type="password", token_id="", username="root@pam", secret="s-b")
        c = _host(id=3, name="c", secret_id=9)
        db = self._db([a, b, c])
        calls = []

        async def fake_put(_db, **kw):
            calls.append(kw)
            if kw["name"] == "Proxmox b":
                raise vault.VaultError("nicht erreichbar")
            return mock.Mock(id=20)

        with mock.patch("app.database.async_session", lambda: _Session(db)), \
                mock.patch.object(vault, "paused", mock.AsyncMock(return_value=False)), \
                mock.patch.object(vault, "put", fake_put):
            out = await pve.move_logins_to_vault()
        self.assertEqual(out["moved"], 1)
        self.assertEqual([f["host"] for f in out["failed"]], ["b"])
        self.assertEqual((a.secret, a.secret_id), ("", 20))
        self.assertEqual(b.secret, "s-b")                             # naechstes Mal wieder
        self.assertEqual([k["username"] for k in calls], ["root@pam!rimperio", "root@pam"])

    async def test_paused_vault_waits(self):
        with mock.patch("app.database.async_session", lambda: _Session(mock.AsyncMock())), \
                mock.patch.object(vault, "paused", mock.AsyncMock(return_value=True)), \
                mock.patch.object(vault, "put", mock.AsyncMock()) as put:
            out = await pve.move_logins_to_vault()
        self.assertTrue(out["paused"])
        put.assert_not_awaited()


class PublicHost(unittest.TestCase):
    def test_no_secret_and_vault_flag(self):
        out = pve.public_host(_host(secret_id=4))
        self.assertTrue(out["secret_set"])
        self.assertTrue(out["secret_in_vault"])
        self.assertNotIn("secret", out)
        self.assertFalse(pve.public_host(_host(secret="x"))["secret_in_vault"])


class SystemsApi(unittest.TestCase):
    def test_pve_is_a_system(self):
        self.assertIn("pve", vault_routes.SYSTEMS)
        self.assertIs(vault_routes.SYSTEMS["pve"][0], PveHost)

    def test_host_for_suggestion_from_url(self):
        self.assertEqual(vault_routes._host_of(_host(url="https://10.0.0.5:8006")), "10.0.0.5")
        self.assertEqual(vault_routes._host_of(_host(url="pve1.lan:8006")), "pve1.lan")

    def test_legacy_login_only_for_pve_with_plain_secret(self):
        self.assertEqual(vault_routes._legacy_login("pve", _host(secret="s")),
                         {"username": "root@pam!rimperio", "password": "s"})
        self.assertEqual(vault_routes._legacy_login("pve", _host(secret_id=3)), {})


if __name__ == "__main__":
    unittest.main()
