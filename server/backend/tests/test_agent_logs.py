# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Logs ueber den RIMPERIO-Agent (ohne Datenbank)
# ==============================================================================
"""Logs ueber den Agent: python -m unittest discover -s tests (in server/backend).

Geprueft wird, was der Check-in dem Agent sagt, die gemeinsame Speicherung
(app/logingest.py) mit nachgebildeter Datenbank und die Eingabepruefung fuer
die Installation auf einem Proxmox-Knoten.
"""

import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from app import logingest, rmm
from app.routes.pveconsole import NodeInstallIn
from app.routes.rmm import AgentLogsIn
from app.schemas import LogIngestEntry


class LogsForAgent(unittest.TestCase):
    def test_default_on(self):
        agent = SimpleNamespace(extra_data={})
        self.assertEqual(rmm.logs_for_agent(agent, {"enabled": True, "min_level": "warning"}),
                         {"enabled": True, "min_level": "warning"})

    def test_per_device_off(self):
        agent = SimpleNamespace(extra_data={"agent_logs": "off"})
        self.assertFalse(rmm.logs_for_agent(agent, {"enabled": True, "min_level": "info"})["enabled"])

    def test_global_off(self):
        agent = SimpleNamespace(extra_data=None)
        self.assertFalse(rmm.logs_for_agent(agent, {"enabled": False, "min_level": "info"})["enabled"])


class _Result:
    def __init__(self, n):
        self.n = n

    def scalars(self):
        return self

    def all(self):
        return list(range(self.n))


class _Insert:
    """Ersatz fuer pg_insert(Log): merkt sich die Zeilen."""
    captured = []

    def __init__(self, _model):
        pass

    def values(self, rows):
        _Insert.captured.extend(rows)
        self.rows = rows
        return self

    def on_conflict_do_nothing(self, **_kw):
        return self

    def returning(self, *_a):
        return self


class _DB:
    async def execute(self, stmt):
        return _Result(len(stmt.rows))


class StoreEvents(unittest.TestCase):
    def setUp(self):
        _Insert.captured = []

    def run_store(self, events, device_type="linux"):
        agent = SimpleNamespace(id=7)

        async def no_refresh(*_a, **_k):
            return []

        with mock.patch.object(logingest, "pg_insert", _Insert), \
                mock.patch.object(logingest.loghandling, "refresh_rules", no_refresh), \
                mock.patch.object(logingest.loghandling, "check", lambda *a: None), \
                mock.patch.object(logingest.loghandling.ingest_deduper, "seen", lambda *a: False):
            return asyncio.run(logingest.store_events(_DB(), agent, "imperio", "192.168.179.3",
                                                      device_type, events, via="agent"))

    def test_rows_and_repeats(self):
        ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        events = [
            LogIngestEntry(level="ERROR", source="pvedaemon.service/pvedaemon", message="auth\x00 failure",
                           timestamp=ts, facility=10),
            LogIngestEntry(level="error", source="pvedaemon.service/pvedaemon", message="auth failure",
                           timestamp=ts.replace(second=5), facility=10),
            LogIngestEntry(level="info", source="x" * 150, message="ohne Zeit"),
        ]
        inserted = self.run_store(events)
        self.assertEqual(inserted, 2)                       # Wiederholung zusammengefasst
        rows = sorted(_Insert.captured, key=lambda r: r["level"])
        first = rows[0]
        self.assertEqual(first["level"], "error")
        self.assertEqual(first["message"], "auth failure")  # NUL entfernt
        self.assertEqual(first["extra_data"]["ingested_via"], "agent")
        self.assertEqual(first["extra_data"]["repeat"], 2)
        self.assertEqual(first["hostname"], "imperio")
        self.assertEqual(first["facility"], 10)
        self.assertIsNotNone(first["dedup_key"])
        self.assertIsNone(first["timestamp"].tzinfo)        # naiv/UTC
        info = rows[1]
        self.assertEqual(len(info["source"]), logingest.SOURCE_MAX_LENGTH)
        self.assertIsNone(info["dedup_key"])


class ForeignLogs(unittest.TestCase):
    def test_only_foreign_logs_keep_device(self):
        from sqlalchemy.dialects import postgresql
        from app.routes.rmm import _foreign_logs
        sql = str(_foreign_logs(5).compile(dialect=postgresql.dialect(),
                                           compile_kwargs={"literal_binds": True}))
        self.assertIn("logs.agent_id = 5", sql)
        self.assertIn("ingested_via", sql)
        self.assertIn("!= 'agent'", sql)


class Validation(unittest.TestCase):
    def test_node_install_rejects_shell(self):
        with self.assertRaises(ValidationError):
            NodeInstallIn(secret="rim_abc; rm -rf /")
        with self.assertRaises(ValidationError):
            NodeInstallIn(secret="enr_" + "a" * 64, site="x'; reboot")
        ok = NodeInstallIn(secret="enr_" + "a" * 64, site="Büro 2")
        self.assertEqual(ok.site, "Büro 2")

    def test_agent_logs_limit(self):
        with self.assertRaises(ValidationError):
            AgentLogsIn(events=[{"message": "x"}] * 5001)
        self.assertEqual(len(AgentLogsIn(events=[{"message": "x"}]).events), 1)


if __name__ == "__main__":
    unittest.main()
