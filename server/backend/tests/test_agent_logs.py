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
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from app import loghandling, logingest, lognoise, noisefilter, rmm
from app.routes.pveconsole import NodeInstallIn
from app.routes.rmm import AgentLogsIn
from app.schemas import LogIngestEntry


class LogsForAgent(unittest.TestCase):
    def test_default_on(self):
        agent = SimpleNamespace(extra_data={})
        self.assertEqual(rmm.logs_for_agent(agent, {"enabled": True, "min_level": "warning"}),
                         {"enabled": True, "min_level": "warning", "noise": {"mode": "standard", "keep": []}})

    def test_per_device_off(self):
        agent = SimpleNamespace(extra_data={"agent_logs": "off"})
        self.assertFalse(rmm.logs_for_agent(agent, {"enabled": True, "min_level": "info"})["enabled"])

    def test_global_off(self):
        agent = SimpleNamespace(extra_data=None)
        self.assertFalse(rmm.logs_for_agent(agent, {"enabled": False, "min_level": "info"})["enabled"])


class _DB:
    """Nimmt die Spalten-Arrays der Einfuege-Anweisung an wie die Datenbank."""

    def __init__(self, fail=None, known=()):
        self.rows, self.commits, self.fail, self.known = [], 0, fail, set(known)

    async def execute(self, _stmt, params):
        if self.fail:
            raise self.fail
        names = ("timestamps", "facilities", "levels", "sources", "messages", "extras", "dedup_keys")
        stored = []
        for nr, values in enumerate(zip(*(params[name] for name in names), strict=True), start=1):
            row = dict(zip(("timestamp", "facility", "level", "source", "message", "extra_data", "dedup_key"),
                           values, strict=True), hostname=params["hostname"], agent_id=params["agent_id"])
            row["extra_data"] = json.loads(row["extra_data"])
            if row["dedup_key"] in self.known:
                continue
            self.known.add(row["dedup_key"] or object())
            self.rows.append(row)
            stored.append((nr, 100 + len(self.rows)))
        return SimpleNamespace(all=lambda: stored)

    async def commit(self):
        self.commits += 1


class StoreEvents(unittest.TestCase):
    def setUp(self):
        self.deduper = loghandling.Deduper()

        async def no_refresh(*_a, **_k):
            return []

        for target, name, value in ((loghandling, "refresh_rules", no_refresh),
                                    (loghandling, "check", lambda *a: None),
                                    (loghandling, "ingest_deduper", self.deduper),
                                    (loghandling, "_dedup_cfg_cache", {"enabled": True, "window_seconds": 300})):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_store(self, events, device_type="linux", db=None):
        self.db = db or _DB()
        return asyncio.run(logingest.store_events(self.db, SimpleNamespace(id=7), "imperio", "192.168.179.3",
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
        rows = sorted(self.db.rows, key=lambda r: r["level"])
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
        self.assertEqual(self.db.commits, 1)

    def _info(self, n, ts):
        return LogIngestEntry(level="info", source="dhcp", message=f"Lease {n} erneuert", timestamp=ts)

    def test_similar_lines_are_counted_on_the_first_row(self):
        ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(self.run_store([self._info(n, ts + timedelta(seconds=n)) for n in range(4)]), 1)
        extra = self.db.rows[0]["extra_data"]
        self.assertEqual((extra["repeat"], extra["repeat_last"], extra["repeat_similar"]),
                         (4, "2026-11-29T10:00:03", True))
        self.assertEqual(self.deduper.repeats, {})          # steht schon in der Zeile
        # Naechste Lieferung im Fenster: zaehlt auf die gespeicherte Zeile.
        self.assertEqual(self.run_store([self._info(9, ts + timedelta(seconds=60))]), 0)
        self.assertEqual(self.deduper.repeats, {101: [1, datetime(2026, 11, 29, 10, 1, 0)]})
        # Danach (Zeit des Ereignisses, nicht der Ankunft) ist es eine neue Zeile.
        self.assertEqual(self.run_store([self._info(9, ts + timedelta(seconds=600))]), 1)

    def test_failed_delivery_is_not_remembered(self):
        """Datenbank weg, der Agent schickt noch einmal: nichts gilt als schon gesehen."""
        ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        events = [self._info(1, ts), self._info(2, ts)]
        with self.assertRaises(OSError):
            self.run_store(events, db=_DB(fail=OSError("weg")))
        self.assertEqual((len(self.deduper.recent), self.deduper.repeats), (0, {}))
        self.assertEqual(self.run_store(events), 1)
        self.assertEqual(self.db.rows[0]["extra_data"]["repeat"], 2)

    def test_known_events_are_not_stored_again(self):
        """Die FRITZ!Box liefert immer ihren ganzen Puffer."""
        ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        events = [LogIngestEntry(message=f"Ereignis {n}", timestamp=ts, event_id=n) for n in range(3)]
        db = _DB()
        self.assertEqual(self.run_store(events, "fritzbox", db), 3)
        self.assertEqual(self.run_store(events, "fritzbox", db), 0)

    def test_warnings_stay_single(self):
        ts = datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc)
        events = [LogIngestEntry(level="warning", source="disk", message=f"Platte {n} voll", timestamp=ts)
                  for n in range(3)]
        self.assertEqual(self.run_store(events), 3)


    def _cron(self, n=0, level="info"):
        return LogIngestEntry(level=level, source="cron.service/CRON", message=f"(root) CMD (/usr/bin/job{n})")

    def test_noise_is_left_out_and_counted(self):
        with mock.patch.object(noisefilter, "_pending", {}) as pending:
            failed = LogIngestEntry(level="error", source="cron.service/CRON", message="(root) CMD FAILED")
            self.assertEqual(self.run_store([self._cron(1), self._cron(2), failed]), 1)
            self.assertEqual([r["message"] for r in self.db.rows], ["(root) CMD FAILED"])
            self.assertEqual({key: entry[0] for key, entry in pending.items()}, {(7, "cron"): 2})

    def test_noise_of_a_failed_delivery_counts_once(self):
        """Der Agent schickt dieselbe Lieferung noch einmal."""
        events = [self._cron(), LogIngestEntry(level="error", source="app", message="kaputt")]
        with mock.patch.object(noisefilter, "_pending", {}) as pending:
            with self.assertRaises(OSError):
                self.run_store(events, db=_DB(fail=OSError("weg")))
            self.assertFalse(pending)
            self.run_store(events)
            self.assertEqual(pending[7, "cron"][0], 1)

    def test_downgrade_keeps_the_line(self):
        packet = LogIngestEntry(level="warning", source="kernel", message=(
            "[UFW BLOCK] IN=eth0 OUT= MAC=aa SRC=203.0.113.5 DST=192.168.1.2 LEN=40 PROTO=TCP SPT=4444 DPT=23"))
        self.assertEqual(self.run_store([packet]), 1)
        self.assertEqual(self.db.rows[0]["level"], "info")

    def test_fritzbox_is_never_filtered(self):
        event = LogIngestEntry(level="info", source="CRON", message="(root) CMD (true)", event_id=1,
                               timestamp=datetime(2026, 11, 29, 10, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(self.run_store([event], "fritzbox"), 1)


class NoiseSettings(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name, value in (("FILTER", lognoise.load()), ("_pending", {})):
            patcher = mock.patch.object(noisefilter, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _db(self, saved=None):
        db = mock.AsyncMock()
        db.add = mock.Mock()
        db.execute.return_value = mock.Mock(**{"scalar_one_or_none.return_value": saved})
        return db

    async def _load(self, saved, min_level="info"):
        with mock.patch.object(rmm, "get_log_shipping", mock.AsyncMock(
                return_value={"enabled": True, "min_level": min_level})):
            return await noisefilter.load(self._db(saved))

    async def test_default_without_a_setting(self):
        self.assertEqual(await self._load(None), {"mode": "standard", "keep": [], "forced": []})

    async def test_unknown_values_fall_back(self):
        cfg = await self._load({"mode": "quatsch", "keep": ["cron", "gibt-es-nicht"]})
        self.assertEqual((cfg["mode"], cfg["keep"]), ("standard", ["cron"]))
        self.assertEqual(noisefilter.for_agent(), {"mode": "standard", "keep": ["cron"]})

    async def test_shipping_from_debug_keeps_debug_lines(self):
        cfg = await self._load({"mode": "standard", "keep": []}, min_level="debug")
        self.assertEqual((cfg["keep"], cfg["forced"]), ([], ["debug", "debug.text"]))
        self.assertIsNone(noisefilter.FILTER.check("app", "debug", "Schritt 3 von 4"))
        await self._load({"mode": "standard", "keep": []})
        self.assertIsNotNone(noisefilter.FILTER.check("app", "debug", "Schritt 3 von 4"))

    async def test_save_refuses_nonsense(self):
        with mock.patch.object(rmm, "get_log_shipping", mock.AsyncMock(return_value={"min_level": "info"})):
            for bad in ({"mode": "laut"}, {"keep": ["gibt-es-nicht"]}):
                with self.assertRaises(ValueError):
                    await noisefilter.save(self._db(), **bad)

    def test_numbers_from_the_agent(self):
        noisefilter.reported(3, {"cron": 5, "neue.regel": 2, "x" * 90: 1, "strict": 4,
                                 "session": -1, "sudo": "7", "debug": True, "kernel.boot": 10**12})
        self.assertEqual({key: entry[0] for key, entry in noisefilter._pending.items()},
                         {(3, "cron"): 5, (3, "other"): 3, (3, "strict"): 4})
        noisefilter.reported(3, ["cron"])
        self.assertEqual(noisefilter._pending[3, "cron"][0], 5)

    async def test_counters_wait_for_the_database(self):
        noisefilter.count(3, {"cron": 5})
        db = mock.AsyncMock()
        db.execute.side_effect = OSError("weg")
        with self.assertRaises(OSError):
            await noisefilter.flush(db)
        self.assertEqual(noisefilter._pending[3, "cron"][0], 5)
        db.execute.side_effect = lambda *_: noisefilter.count(3, {"cron": 2})   # kommt waehrenddessen dazu
        self.assertEqual(await noisefilter.flush(db), 1)
        self.assertEqual(noisefilter._pending[3, "cron"][0], 2)


class Repeats(unittest.IsolatedAsyncioTestCase):
    async def test_booked_by_id_and_kept_on_failure(self):
        deduper = loghandling.Deduper()
        early, late = datetime(2026, 1, 1, 10), datetime(2026, 1, 1, 11)
        for log_id, moment in ((5, late), (3, early), (5, early)):
            deduper.add(log_id, 1, moment)
        db = mock.AsyncMock()
        db.execute.side_effect = OSError("weg")
        with self.assertRaises(OSError):
            await loghandling.flush_repeats(db, deduper)
        self.assertEqual(deduper.repeats, {3: [1, early], 5: [2, late]})
        db.execute.side_effect = None
        self.assertEqual(await loghandling.flush_repeats(db, deduper), 2)
        self.assertEqual(db.execute.await_args.args[1],
                         {"ids": [3, 5], "counts": [1, 2], "lasts": [early.isoformat(), late.isoformat()]})
        self.assertEqual(deduper.repeats, {})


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
