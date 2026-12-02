# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Dienste-Status (app/status.py)
# ==============================================================================
"""Dienste-Status ohne Datenbank und ohne Docker-Netz."""

import asyncio
import unittest
from datetime import datetime, timedelta
from unittest import mock

from fastapi.testclient import TestClient

from app import main, status, watchdog


def _probe(pid, state, critical=True):
    async def run():
        return status.Probe(pid, pid, "Kern", state, critical=critical)
    run.__name__ = f"probe_{pid}"
    return run


class CollectTest(unittest.TestCase):
    def setUp(self):
        status._cache = None
        status._cache_until = 0.0

    def run_with(self, probes):
        with mock.patch.object(status, "PROBES", probes):
            return asyncio.run(status.collect(force=True))

    def test_alles_ok(self):
        result = self.run_with([_probe("a", "ok"), _probe("b", "ok")])
        self.assertEqual(result["overall"], "ok")
        self.assertEqual(result["counts"]["ok"], 2)
        self.assertEqual([s["id"] for s in result["services"]], ["a", "b"])

    def test_kritischer_ausfall_ist_rot(self):
        result = self.run_with([_probe("a", "ok"), _probe("db", "fail")])
        self.assertEqual(result["overall"], "fail")

    def test_unkritischer_ausfall_ist_gelb(self):
        result = self.run_with([_probe("a", "ok"), _probe("guacd", "fail", critical=False)])
        self.assertEqual(result["overall"], "warn")

    def test_haengende_probe_bremst_nicht(self):
        async def slow():
            await asyncio.sleep(60)
        slow.__name__ = "probe_slow"
        with mock.patch.object(status, "PROBE_TIMEOUT", 0.05):
            result = self.run_with([_probe("a", "ok"), slow])
        self.assertLess(result["duration_ms"], 5000)
        slow_result = result["services"][1]
        self.assertEqual(slow_result["status"], "fail")
        self.assertEqual(slow_result["id"], "slow")

    def test_zwischenspeicher(self):
        calls = []

        async def counting():
            calls.append(1)
            return status.Probe("c", "c", "Kern", "ok")
        counting.__name__ = "probe_c"
        with mock.patch.object(status, "PROBES", [counting]):
            asyncio.run(status.collect())
            asyncio.run(status.collect())
            self.assertEqual(len(calls), 1)
            asyncio.run(status.collect(force=True))
            self.assertEqual(len(calls), 2)


class IngestProbeTest(unittest.TestCase):
    def setUp(self):
        self.saved = dict(watchdog._state)

    def tearDown(self):
        watchdog._state.clear()
        watchdog._state.update(self.saved)

    def test_ungeprueft(self):
        watchdog._state.update(checked_at=None)
        self.assertEqual(asyncio.run(status.probe_ingest()).status, "warn")

    def test_sammelt(self):
        now = datetime.utcnow()
        watchdog._state.update(checked_at=now, database=True, last_log_at=now - timedelta(seconds=20),
                               silent=False, ingest_blocked=False, floods={})
        probe = asyncio.run(status.probe_ingest())
        self.assertEqual(probe.status, "ok")
        self.assertIn("vor", probe.summary)

    def test_datenbank_weg(self):
        watchdog._state.update(checked_at=datetime.utcnow(), database=False,
                               ingest_blocked=False, silent=False, floods={})
        self.assertEqual(asyncio.run(status.probe_ingest()).status, "fail")

    def test_hintergrund_haengt(self):
        watchdog._state.update(checked_at=datetime.utcnow() - timedelta(hours=1))
        self.assertEqual(asyncio.run(status.probe_workers()).status, "fail")


class EndpointTest(unittest.TestCase):
    def test_nur_angemeldet(self):
        client = TestClient(main.app)
        self.assertEqual(client.get("/api/health/services").status_code, 401)


if __name__ == "__main__":
    unittest.main()
