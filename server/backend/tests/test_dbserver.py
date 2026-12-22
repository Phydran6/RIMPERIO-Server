"""Datenbankserver (app/dbserver.py): Befehle, Auftraege, verpacktes Passwort."""

import base64
import json
import shlex
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import HTTPException

from app import dbserver
from app.routes import dbserver as routes

AGENT = SimpleNamespace(id=7, agent_uid="u1", hostname="db01", platform="linux", rmm_last_seen=datetime.utcnow())
USER = SimpleNamespace(username="admin")


class _Db:
    """Merkt sich den Auftrag; ``answer`` spielt den Agent."""

    def __init__(self, answer=None):
        self.added, self.answer = [], answer

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        pass

    async def execute(self, *_a, **_k):
        return None

    async def refresh(self, row):
        row.id = 42
        row.status = row.status or "pending"
        if self.answer:
            row.status, row.stdout, row.stderr = self.answer(row)


def _argv(command: str) -> list:
    return shlex.split(command.splitlines()[-1])


class DbServerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.busy = mock.AsyncMock(return_value=None)
        for p in (mock.patch.object(dbserver, "active_job", self.busy),
                  mock.patch.object(dbserver.rmm, "get_thresholds", mock.AsyncMock(return_value={"offline_after": 180})),
                  mock.patch.object(routes, "_agent", mock.AsyncMock(return_value=AGENT)),
                  mock.patch.object(routes.journal, "fire")):
            p.start()
            self.addCleanup(p.stop)
        AGENT.rmm_last_seen = datetime.utcnow()

    def test_pruefungen(self):
        self.assertEqual(dbserver.check_nets("192.0.2.10; 198.51.100.7/24"), "192.0.2.10/32,198.51.100.0/24")
        for bad in ("", "x", "2001:db8::/32", "10.0.0.0/33"):
            with self.assertRaises(dbserver.DbServerError):
                dbserver.check_nets(bad)
        for bad in ("", "Wiki", "a b", "-a", "a-", "a\n", "a;b", "x" * 31):
            with self.assertRaises(dbserver.DbServerError):
                dbserver.check_name(bad)
        for bad in ("../x.dump", "a.dump\n", "a.sql"):
            with self.assertRaises(dbserver.DbServerError):
                dbserver.check_file(bad)

    async def test_anlegen(self):
        db = _Db()
        res = await routes.create("u1", routes.CreateIn(name="wiki", allow="192.0.2.10", port=5440,
                                                        description="Text'; rm -rf /\nzwei"), db, USER)
        self.assertEqual((res["id"], res["title"], res["done"]), (42, "Anlegen wiki", False))
        self.assertEqual(_argv(db.added[0].command), [
            "exec", "sudo", "-n", dbserver.BIN, "--json", "create", "wiki", "--allow", "192.0.2.10/32",
            "--port", "5440", "--description", "Text'; rm -rf / zwei"])

    async def test_bestaetigung(self):
        db = _Db()
        for call in (routes.delete("u1", "wiki", routes.ConfirmIn(confirm="wik"), db, USER),
                     routes.restore("u1", "wiki", routes.RestoreIn(confirm="", file="a.dump"), db, USER)):
            with self.assertRaises(HTTPException):
                await call
        self.assertEqual(db.added, [])
        await routes.delete("u1", "wiki", routes.ConfirmIn(confirm="wiki"), db, USER)
        self.assertEqual(_argv(db.added[0].command)[5:], ["delete", "wiki", "--confirm", "wiki"])

    async def test_offline_und_beschaeftigt_reiht_nichts_ein(self):
        db = _Db()
        self.busy.return_value = {"title": "Sicherung wiki"}
        with self.assertRaisesRegex(dbserver.DbServerError, "Sicherung wiki"):
            await dbserver.start(db, AGENT, "admin", "stop", "wiki")
        self.busy.return_value = None
        AGENT.rmm_last_seen = datetime(2020, 1, 1)
        with self.assertRaisesRegex(dbserver.DbServerError, "offline"):
            await dbserver.start(db, AGENT, "admin", "delete", "wiki", "--confirm", "wiki")
        self.assertEqual(db.added, [])

    def _cmd(self, age: int, **kw):
        return SimpleNamespace(**{"id": 1, "source": "Datenbankserver: Löschen wiki", "status": "pending", "timeout": 9999,
                                  "created_at": datetime.utcnow() - timedelta(seconds=age), "created_by": "admin",
                                  "kind": "shell", "shell": "sh", "command": "x", "stdout": "", "stderr": "", **kw})

    async def test_verfallener_auftrag_wird_nicht_zugestellt(self):
        from app.routes import rmm as rmm_routes
        alt, neu, fremd = self._cmd(600), self._cmd(5), self._cmd(600, source="Skript")
        db = mock.Mock()
        db.execute = mock.AsyncMock(return_value=mock.Mock(
            scalars=lambda: mock.Mock(all=lambda: [alt, neu, fremd])))
        self.assertEqual(len(await rmm_routes._claim_pending(db, 7)), 2)
        self.assertEqual((alt.status, neu.status, fremd.status), ("error", "running", "running"))
        self.assertIn("nicht ausgeführt", dbserver.job_public(alt)["message"])

    def test_ergebnis_im_tagebuch(self):
        with mock.patch.object(dbserver.journal, "fire") as fire:
            dbserver.on_results([self._cmd(5, status="done"), self._cmd(5, status="done", timeout=60),
                                 self._cmd(5, status="error", stdout="@@FAIL=Port belegt."),
                                 self._cmd(5, status="done", source="Skript")])
        self.assertEqual([c.kwargs["ok"] for c in fire.call_args_list], [True, False])
        self.assertIn("Port belegt.", fire.call_args_list[1].kwargs["message"])

    async def test_nicht_abgeholt(self):
        with self.assertRaisesRegex(dbserver.DbServerError, "nicht rechtzeitig"):
            await dbserver.ask(_Db(), AGENT, "admin", "Liste", "list", wait=-1)

    async def test_zugang_nur_verpackt(self):
        seen = {}

        def rechner(cmd):
            argv = _argv(cmd.command)
            pub = serialization.load_pem_public_key(base64.b64decode(argv[argv.index("--seal") + 1]))
            sealed = pub.encrypt(b"geheim123", padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                            algorithm=hashes.SHA256(), label=None))
            seen["out"] = json.dumps({"host": "wiki.db.example.com", "port": 5432, "user": "wiki", "database": "wiki",
                                      "password_sealed": base64.b64encode(sealed).decode(), "ca": "PEM"})
            return "done", seen["out"], ""

        res = await dbserver.credentials(_Db(rechner), AGENT, "admin", "wiki")
        self.assertEqual(res["password"], "geheim123")
        self.assertIn("wiki:geheim123@wiki.db.example.com:5432/wiki?sslmode=verify-full", res["url"])
        self.assertNotIn("geheim123", seen["out"])
        self.assertNotIn("password_sealed", res)

    async def test_fehlertexte(self):
        for out, err, want in (("@@FAIL=Port 5432 ist schon belegt.", "FEHLER: …", "Port 5432"),
                               ("", "sudo: a password is required", "--agent-user")):
            with self.assertRaisesRegex(dbserver.DbServerError, want):
                await dbserver.ask(_Db(lambda _c, o=out, e=err: ("error", o, e)), AGENT, "admin", "Liste", "list")


if __name__ == "__main__":
    unittest.main()
