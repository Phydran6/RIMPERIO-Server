# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: RDP-App des Handys durch den Agent-Tunnel
# ==============================================================================
"""RDP aus der App: python -m unittest discover -s tests (in server/backend).

Nachgestellt wird der ganze Weg ohne Datenbank: die App haengt am WebSocket
``/api/remote/sessions/{id}/tcp``, der Agent an ``/api/rmm/agent/tunnel/{id}``.
Bytes muessen in beide Richtungen unveraendert ankommen - auch die, die die
RDP-App schickt, bevor der Agent da ist.
"""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import remote
from app.routes import mobile
from app.routes import remote as remote_routes

AGENT_ID = 7


class _Scalar:
    def scalar_one_or_none(self):
        return AGENT_ID


class _FakeDB:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _stmt):
        return _Scalar()


async def _admin(token, purpose=None):
    return SimpleNamespace(username="admin") if token == "ok" and purpose == "console" else None


class TcpTunnel(unittest.TestCase):
    def setUp(self):
        remote.SESSIONS.clear()
        app = FastAPI()
        app.include_router(remote_routes.router)
        app.include_router(remote_routes.agent_router)
        # Ein gemeinsamer Event-Loop fuer App- und Agent-Verbindung (wie im Server).
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        patches = [mock.patch.object(remote_routes, "admin_from_token", _admin),
                   mock.patch.object(remote_routes, "async_session", lambda: _FakeDB())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _agent(self, sid):
        return self.client.websocket_connect(f"/api/rmm/agent/tunnel/{sid}",
                                             headers={"Authorization": "Bearer agent-token"})

    def test_bytes_both_ways(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok") as app_ws:
            # X.224-Anfrage der RDP-App kommt, bevor der Agent da ist
            app_ws.send_bytes(b"\x03\x00\x00\x13hello")
            with self._agent(s.id) as agent_ws:
                agent_ws.send_text(json.dumps({"type": "ready"}))
                self.assertEqual(app_ws.receive_json()["type"], "ready")
                self.assertEqual(agent_ws.receive_bytes(), b"\x03\x00\x00\x13hello")
                agent_ws.send_bytes(b"\x03\x00\x00\x0bworld")
                self.assertEqual(app_ws.receive_bytes(), b"\x03\x00\x00\x0bworld")
                app_ws.send_text(json.dumps({"type": "close"}))
                self.assertEqual(json.loads(agent_ws.receive_text()), {"type": "close"})
        self.assertTrue(s.closed.is_set())

    def test_agent_error_reaches_app(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok") as app_ws:
            with self._agent(s.id) as agent_ws:
                agent_ws.send_text(json.dumps({"type": "error", "message": "Port 3389 antwortet nicht"}))
                msg = app_ws.receive_json()
                self.assertEqual(msg["type"], "error")
                self.assertIn("3389", msg["message"])

    def test_wrong_ticket(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=falsch") as app_ws:
            self.assertEqual(app_ws.receive_json()["type"], "error")
            with self.assertRaises(WebSocketDisconnect):
                app_ws.receive_bytes()

    def test_other_admin(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "jemand-anders", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok") as app_ws:
            self.assertEqual(app_ws.receive_json()["type"], "error")

    def test_browser_session_not_raw(self):
        """Eine Guacamole-Sitzung (mit Zugangsdaten) laesst sich nicht roh abgreifen."""
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", {"password": "geheim"})
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok") as app_ws:
            self.assertEqual(app_ws.receive_json()["type"], "error")

    def test_raw_session_not_via_guac(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/guac?token=ok") as ws:
            self.assertIn("error", ws.receive_text())

    def test_only_one_app_connection(self):
        s = remote.create("rdp", AGENT_ID, "PC1", "admin", raw=True)
        with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok"):
            with self.client.websocket_connect(f"/api/remote/sessions/{s.id}/tcp?token=ok") as second:
                self.assertEqual(second.receive_json()["type"], "error")


class OpenTunnel(unittest.TestCase):
    def test_queues_tcp_command_for_3389(self):
        remote.SESSIONS.clear()
        added = []
        db = SimpleNamespace(add=added.append, commit=mock.AsyncMock())
        agent = SimpleNamespace(id=AGENT_ID, hostname="PC1")
        with mock.patch.object(remote_routes.agentwake, "notify") as notify:
            s = asyncio.run(remote_routes.open_tunnel(db, agent, "admin", "rdp", raw=True, actor_suffix=" (App)"))
        self.assertTrue(s.raw)
        self.assertEqual(s.params, {})                       # keine Zugangsdaten beim Server
        cmd = added[0]
        self.assertEqual(cmd.kind, "tunnel")
        self.assertEqual(json.loads(cmd.command)["kind"], "tcp")
        self.assertEqual(json.loads(cmd.command)["port"], 3389)
        self.assertEqual(json.loads(cmd.command)["session"], s.id)
        self.assertEqual(cmd.created_by, "admin (App)")
        notify.assert_called_once_with(AGENT_ID)


class RdpUri(unittest.TestCase):
    def test_format_for_microsoft_apps(self):
        self.assertEqual(mobile.rdp_uri("127.0.0.1", 13389), "rdp://full%20address=s:127.0.0.1:13389")
        self.assertEqual(mobile.rdp_uri("10.0.0.5", 3389, "FIRMA\\max"),
                         "rdp://full%20address=s:10.0.0.5:3389&username=s:FIRMA%5Cmax")

    def test_rdp_file(self):
        text = mobile.rdp_file("127.0.0.1", 13389, "max")
        self.assertIn("full address:s:127.0.0.1:13389\r\n", text)
        self.assertIn("username:s:max\r\n", text)


if __name__ == "__main__":
    unittest.main()
