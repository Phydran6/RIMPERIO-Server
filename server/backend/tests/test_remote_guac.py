# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Fernzugriff ueber Guacamole (app/remote.py,
#               app/routes/remote.py) - ohne guacd, ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import remote
from app.routes import remote as routes


class _Admin:
    username = "admin"


async def _admin(token, purpose=None):
    return _Admin()


class GuacdDecodeTest(unittest.TestCase):
    def test_umlaut_split_between_packets(self):
        """Ein UTF-8-Zeichen, das auf zwei Pakete verteilt ankommt, bleibt heil."""
        async def run():
            reader = asyncio.StreamReader()
            data = remote.encode("name", "Büro-Server").encode()
            cut = data.index("ü".encode()) + 1                      # mitten im ü
            reader.feed_data(data[:cut])
            reader.feed_data(data[cut:])
            reader.feed_eof()
            g = remote.GuacdConnection(reader, writer=None)
            return await g.read_instruction(timeout=1)
        self.assertEqual(asyncio.run(run()), ["name", "Büro-Server"])


class GuacKeepaliveTest(unittest.TestCase):
    """Guacamole-JS gibt nach 15 s Stille auf. Solange der Agent noch nicht da
    ist, muss der Browser regelmaessig etwas hoeren - und danach die Meldung."""

    def setUp(self):
        self.saved = (routes.admin_from_token, remote.wait_agent, remote.KEEPALIVE)
        routes.admin_from_token = _admin
        remote.KEEPALIVE = 0.05

        async def slow_agent(s, timeout=40.0):
            await asyncio.sleep(0.3)
            raise RuntimeError("Der Rechner hat sich nicht gemeldet.")
        remote.wait_agent = slow_agent
        app = FastAPI()
        app.include_router(routes.router)
        self.client = TestClient(app)

    def tearDown(self):
        routes.admin_from_token, remote.wait_agent, remote.KEEPALIVE = self.saved
        remote.SESSIONS.clear()

    def test_nop_while_waiting_then_error(self):
        s = remote.create("rdp", 1, "srv", "admin", {"username": "a", "password": "b"})
        got = []
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/guac?token=x",
                                           subprotocols=["guacamole"]) as ws:
            while True:
                text = ws.receive_text()
                got.append(text)
                if not text.startswith("3.nop;"):
                    break
        self.assertGreaterEqual(sum(t == "3.nop;" for t in got), 2)
        self.assertTrue(got[-1].startswith("5.error,"))
        self.assertIn("nicht gemeldet", got[-1])
        # Tunnel zum Rechner wird geschlossen, Sitzung ist erledigt
        self.assertTrue(s.closed.is_set())
        self.assertEqual(s.to_agent.get_nowait(), ("ctl", {"type": "close"}))


if __name__ == "__main__":
    unittest.main()
