# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Warte-Anfrage eines beendeten Agents nimmt
#               keine Aufträge mehr an (app/agentwake.py, routes/rmm.py: wait)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from app import agentwake
from app.routes import rmm as routes

AGENT = 987654


class _Request:
    def __init__(self, gone: bool = False):
        self.gone = gone

    async def is_disconnected(self) -> bool:
        return self.gone


class _Db:
    async def commit(self) -> None:
        pass


class AgentWait(unittest.TestCase):
    def setUp(self):
        self.pending = []
        self.agent = SimpleNamespace(id=AGENT)
        for patch in (mock.patch.object(routes, "_claim_pending", self._claim),
                      mock.patch.object(routes, "WAIT_SECONDS", 0.6),
                      mock.patch.object(routes, "WAIT_RECHECK", 0.05)):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(agentwake.forget, AGENT)

    async def _claim(self, db, agent_id, *, live=False):
        out, self.pending = self.pending, []
        return out

    def _wait(self, request=None):
        return asyncio.create_task(routes.wait(request or _Request(), None, self.agent, _Db()))

    def _queue(self):
        self.pending = [{"id": 1, "kind": "patch_scan"}]
        agentwake.notify(AGENT)

    def test_newest_request_gets_the_command(self):
        async def main():
            old = self._wait()
            await asyncio.sleep(0.02)
            new = self._wait()
            await asyncio.sleep(0.02)
            self._queue()
            self.assertEqual([c["id"] for c in (await new)["commands"]], [1])
            self.assertFalse(old.done())          # kein sofortiges Ablösen im Kreis
            self.assertEqual((await old)["commands"], [])
        asyncio.run(main())

    def test_restart_checkin_retires_the_old_request(self):
        async def main():
            old = self._wait()
            await asyncio.sleep(0.02)
            agentwake.begin_wait(AGENT)           # erster Check-in nach dem Neustart
            self._queue()
            self.assertEqual((await old)["commands"], [])
            self.assertEqual(len(self.pending), 1)
        asyncio.run(main())

    def test_closed_connection_takes_nothing(self):
        async def main():
            request = _Request()
            old = self._wait(request)
            await asyncio.sleep(0.02)
            request.gone = True
            self._queue()
            self.assertEqual((await old)["commands"], [])
            self.assertEqual(len(self.pending), 1)
        asyncio.run(main())

    def test_single_request_is_delivered_at_once(self):
        async def main():
            task = self._wait()
            await asyncio.sleep(0.02)
            self._queue()
            self.assertEqual(len((await asyncio.wait_for(task, 0.3))["commands"]), 1)
        asyncio.run(main())


if __name__ == "__main__":
    unittest.main()
