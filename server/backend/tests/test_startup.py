# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Start des Backends (Reihenfolge, Schema,
#               Startpasswort, Caddy im Hintergrund)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import auth, main, schema, startpassword
from app.models import User
from app.routes import caddy

INIT_SQL = Path(__file__).resolve().parents[2] / "db" / "init.sql"


def _startup_order() -> list:
    return [handler.__name__ for handler in main.app.router.on_startup]


class StartupOrder(unittest.TestCase):
    """Auf einer frischen Datenbank scheiterte der Tausch von admin/admin, weil
    die mfa_-Spalten erst in einem spaeteren Schritt dazukamen."""

    def test_user_columns_come_before_the_password(self):
        order = _startup_order()
        self.assertLess(order.index("ensure_tenant_schema"), order.index("ensure_user_schema"))
        self.assertLess(order.index("ensure_user_schema"), order.index("replace_default_admin_password"))

    def test_every_model_column_exists_by_then(self):
        table = re.search(r"CREATE TABLE IF NOT EXISTS users \((.*?)\n\);",
                          INIT_SQL.read_text(encoding="utf-8"), re.S).group(1)
        known = {line.split()[0] for line in table.strip().splitlines()}
        known |= {definition.split()[0] for definition in schema.USER_COLUMNS}
        known.add("tenant_id")                       # app/tenancy.py, erster Schritt
        missing = [c.name for c in User.__table__.columns if c.name not in known]
        self.assertEqual(missing, [], "Neue Spalten von User in schema.USER_COLUMNS eintragen")


class FakeConn:
    """Beantwortet die Katalogabfrage und merkt sich alles andere."""

    def __init__(self, columns):
        self.columns, self.statements = columns, []

    async def exec_driver_sql(self, sql):
        if "pg_attribute" in sql:
            return list(self.columns.items())
        self.statements.append(sql)


class SchemaHelper(unittest.TestCase):
    def test_nothing_to_do_means_no_lock(self):
        conn = FakeConn({"id": "integer", "note": "text"})
        self.assertEqual(asyncio.run(schema.add_columns(conn, "agents", ("note TEXT",))), [])
        self.assertEqual(conn.statements, [])

    def test_only_the_missing_column(self):
        conn = FakeConn({"id": "integer", "note": "text"})
        added = asyncio.run(schema.add_columns(conn, "agents", ("note TEXT", "site VARCHAR(128) DEFAULT ''")))
        self.assertEqual(added, ["site"])
        self.assertEqual(conn.statements,
                         ["ALTER TABLE agents ADD COLUMN IF NOT EXISTS site VARCHAR(128) DEFAULT ''"])

    def test_missing_table_is_left_alone(self):
        conn = FakeConn({})
        self.assertEqual(asyncio.run(schema.add_columns(conn, "agents", ("note TEXT",))), [])
        self.assertEqual(conn.statements, [])

    def test_type_only_when_it_differs(self):
        conn = FakeConn({"kind": "character varying(32)"})
        self.assertTrue(asyncio.run(schema.set_type(conn, "rmm_alerts", "kind", "character varying(128)")))
        conn = FakeConn({"kind": "character varying(128)"})
        self.assertFalse(asyncio.run(schema.set_type(conn, "rmm_alerts", "kind", "character varying(128)")))
        self.assertEqual(conn.statements, [])


class FakeSession:
    def __init__(self, user):
        self.user, self.commits = user, 0

    async def execute(self, _statement):
        return SimpleNamespace(scalar_one_or_none=lambda: self.user)

    async def commit(self):
        self.commits += 1


def _admin(password, must_change=False):
    return SimpleNamespace(username="admin", password_hash=auth.get_password_hash(password),
                           must_change_password=must_change)


class StartPassword(unittest.TestCase):
    INITIAL = "aus-der-installation"

    def _run(self, user, initial=INITIAL):
        session = FakeSession(user)
        with mock.patch.dict("os.environ", {"RIMPERIO_ADMIN_INITIAL_PASSWORD": initial}), \
                mock.patch.object(startpassword.logger, "warning"), \
                mock.patch.object(startpassword.logger, "critical") as critical:
            changed = asyncio.run(startpassword.replace_default(session))
        self.assertEqual(session.commits, 1 if changed else 0)
        return changed, critical

    def test_default_becomes_the_start_password(self):
        user = _admin("admin")
        self.assertTrue(self._run(user)[0])
        self.assertFalse(auth.verify_password("admin", user.password_hash))
        self.assertTrue(auth.verify_password(self.INITIAL, user.password_hash))
        self.assertTrue(user.must_change_password)

    def test_without_start_password_one_is_generated(self):
        for initial in ("", "zu-kurz"):
            user = _admin("admin")
            changed, critical = self._run(user, initial)
            self.assertTrue(changed)
            generated = critical.call_args.args[1]
            self.assertTrue(auth.verify_password(generated, user.password_hash))
            self.assertFalse(auth.verify_password("admin", user.password_hash))
            self.assertTrue(user.must_change_password)

    def test_own_password_stays(self):
        user = _admin("mein-eigenes-passwort")
        before = user.password_hash
        self.assertFalse(self._run(user)[0])
        self.assertEqual(user.password_hash, before)
        self.assertFalse(user.must_change_password)

    def test_start_password_still_in_use_must_be_changed(self):
        user = _admin(self.INITIAL)
        self.assertTrue(self._run(user)[0])
        self.assertTrue(user.must_change_password)
        self.assertFalse(self._run(user)[0])          # beim naechsten Start: nichts mehr zu tun


class CaddyBackground(unittest.TestCase):
    """Caddy startet nach dem Backend: darauf warten darf die API nicht aufhalten,
    und der Waechter laeuft auf jeder Installation - nicht nur im Cluster."""

    def test_start_does_not_wait(self):
        started = []

        async def forever():
            started.append(True)
            await asyncio.sleep(3600)

        async def run():
            with mock.patch.object(caddy, "run", forever):
                await asyncio.wait_for(main.apply_saved_caddy_config(), timeout=1)
                await asyncio.sleep(0)

        asyncio.run(run())
        self.assertEqual(started, [True])

    def test_watches_after_loading(self):
        calls = []

        async def load():
            calls.append("load")
            return len(calls) > 1                     # beim ersten Mal ist Caddy noch nicht da

        async def watch():
            calls.append("watch")

        with mock.patch.object(caddy, "ensure_caddy_config_on_startup", load), \
                mock.patch.object(caddy, "watch_caddy", watch), \
                mock.patch.object(caddy.logger, "warning"):
            asyncio.run(caddy.run())
        self.assertEqual(calls, ["load", "load", "watch"])

    def _drift(self, running, saved="example.com {\n}\n", unsaved=None):
        applied = []

        async def apply(text):
            applied.append(text)

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        with mock.patch.object(caddy, "_get_saved_caddyfile", mock.AsyncMock(return_value=saved)), \
                mock.patch.object(caddy, "_get_running_config", mock.AsyncMock(return_value=running)), \
                mock.patch.object(caddy, "_adapt_caddyfile", mock.AsyncMock(return_value={"result": {"apps": 1}})), \
                mock.patch.object(caddy, "_apply_caddyfile", apply), \
                mock.patch.dict(caddy._adapted_cache, {"source": None, "json": None}), \
                mock.patch.dict(caddy._unsaved, {"json": unsaved}), \
                mock.patch.object(caddy.logger, "warning"):
            changed = asyncio.run(caddy.reload_if_drifted(session_factory=Session))
        self.assertEqual(bool(applied), changed)
        return changed

    def test_restarted_caddy_gets_its_config_back(self):
        self.assertTrue(self._drift({"apps": "statisch"}))
        self.assertFalse(self._drift({"apps": 1}))

    def test_trial_config_is_left_alone(self):
        trial = caddy._canonical({"apps": "probe"})
        self.assertFalse(self._drift({"apps": "probe"}, unsaved=trial))
        self.assertTrue(self._drift({"apps": "statisch"}, unsaved=trial))


class Passwords(unittest.IsolatedAsyncioTestCase):
    async def test_the_loop_keeps_running(self):
        hashed = auth.get_password_hash("geheim-und-lang")
        ticks = 0

        async def tick():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.005)

        ticker = asyncio.create_task(tick())
        self.assertTrue(await auth.check_password("geheim-und-lang", hashed))
        self.assertFalse(await auth.check_password("falsch", hashed))
        ticker.cancel()
        self.assertGreater(ticks, 5)                  # in der Schleife waere es bei 1 geblieben


if __name__ == "__main__":
    unittest.main()
