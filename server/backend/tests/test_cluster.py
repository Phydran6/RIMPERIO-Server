# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Cluster (app/cluster.py, routes/cluster.py)
# ==============================================================================
"""Cluster ohne Datenbank, ohne Docker und ohne zweiten Knoten."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import alerts, caddy_admin, cluster, main
from app.routes import caddy as caddy_routes

TRUSTED = ["192.168.10.11/32", "192.168.10.12/32"]


class TransformTest(unittest.TestCase):
    def transform(self, text):
        return cluster.transform_caddyfile(caddy_admin._enforce_admin(text), TRUSTED)

    def test_api_zum_leader_annahme_lokal(self):
        out = self.transform(caddy_routes.DEFAULT_CADDYFILE)
        self.assertIn("reverse_proxy backend:8000 cluster-peer:18000 {", out)
        self.assertIn("health_uri /api/cluster/leader", out)
        self.assertIn("lb_policy first", out)
        local = out.index("reverse_proxy @rimperio_cluster_local backend:8000")
        leader = out.index("reverse_proxy backend:8000 cluster-peer:18000")
        self.assertLess(local, leader)
        for path in ("/api/agents/ingest", "/api/health", "/api/cluster/leader"):
            self.assertIn(path, out[out.index("@rimperio_cluster_local path"):local])
        # Kopfzeilen fuer die echte Client-IP bleiben an BEIDEN Wegen.
        self.assertEqual(out.count("header_up X-Rimperio-Client-IP {client_ip}"), 2)

    def test_pruefport_nur_lebenszeichen(self):
        out = self.transform(caddy_routes.DEFAULT_CADDYFILE)
        site = out[out.index(f"http://:{cluster.CHECK_PORT}"):]
        self.assertIn("path /api/health /api/cluster/leader", site)
        self.assertIn("respond 404", site)

    def test_proxy_protocol_nur_fuer_knoten(self):
        out = self.transform(caddy_routes.DEFAULT_CADDYFILE)
        self.assertIn("proxy_protocol {", out)
        self.assertIn("allow 192.168.10.11/32 192.168.10.12/32", out)
        self.assertLess(out.index("proxy_protocol"), out.index("(rimperio_routes)"))

    def test_bestehender_servers_block_wird_ergaenzt(self):
        external = caddy_routes._build_template("rmm.example.de", "external",
                                                trusted_proxies=["10.0.0.0/8"])
        out = self.transform(external)
        glob = out[:out.index("(rimperio_routes)")]
        self.assertEqual(glob.count("servers {"), 1)
        self.assertIn("trusted_proxies static 10.0.0.0/8", glob)
        self.assertEqual(glob.count("{"), glob.count("}"))

    def test_idempotent(self):
        for text in (caddy_routes.DEFAULT_CADDYFILE,
                     caddy_routes._build_template("rmm.example.de", "internal",
                                                  extra_hosts=["192.168.10.10"])):
            once = self.transform(text)
            self.assertEqual(once, self.transform(once))

    def test_ohne_cluster_unveraendert(self):
        with mock.patch.object(cluster, "ENABLED", False):
            out = caddy_admin.enforce_admin(caddy_routes.DEFAULT_CADDYFILE)
        self.assertNotIn("cluster-peer", out)
        self.assertNotIn("proxy_protocol", out)

    def test_mit_cluster_in_enforce_admin(self):
        with mock.patch.object(cluster, "ENABLED", True), \
                mock.patch.object(cluster, "trusted_sources", return_value=TRUSTED):
            out = caddy_admin.enforce_admin(caddy_routes.DEFAULT_CADDYFILE)
        self.assertIn("cluster-peer:18000", out)


class StateTest(unittest.TestCase):
    def test_vertraute_quellen(self):
        state = {"node": {"lan_ip": "192.168.10.11"}, "peer": {"lan_ip": "192.168.10.12"},
                 "vip": "192.168.10.10"}
        with mock.patch.object(cluster, "_default_gateways", return_value=["172.18.0.1", "kaputt"]):
            self.assertEqual(cluster.trusted_sources(state),
                             ["192.168.10.11/32", "192.168.10.12/32", "192.168.10.10/32", "172.18.0.1/32"])

    def test_vertraute_quellen_lassen_unsinn_weg(self):
        state = {"node": {"lan_ip": "1.2.3.4 } respond"}, "peer": {}, "vip": "x"}
        with mock.patch.object(cluster, "_default_gateways", return_value=[]):
            self.assertEqual(cluster.trusted_sources(state), [])

    def test_state_lesen(self):
        with tempfile.TemporaryDirectory() as folder:
            with mock.patch.object(cluster, "STATE_DIR", folder):
                cluster._state_cache.update(mtime=None, data={})
                self.assertEqual(cluster.read_state(), {})
                with open(os.path.join(folder, "state.json"), "w") as handle:
                    json.dump({"updated": time.time(), "mode": "active-passive"}, handle)
                self.assertEqual(cluster.read_state()["mode"], "active-passive")
                self.assertLess(cluster.state_age(), 5)


class RequestTest(unittest.TestCase):
    def test_nur_feste_bitten(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "requests"))
            with mock.patch.object(cluster, "STATE_DIR", folder):
                cluster.write_request("sync-now")
                cluster.write_request("sync-mode", "manual")
                with self.assertRaises(ValueError):
                    cluster.write_request("rejoin")
                with self.assertRaises(ValueError):
                    cluster.write_request("sync-mode", "auto; reboot")
            files = sorted(os.listdir(os.path.join(folder, "requests")))
            self.assertEqual(files, ["sync-mode.req", "sync-now.req"])
            with open(os.path.join(folder, "requests", "sync-mode.req")) as handle:
                self.assertEqual(handle.read(), "sync-mode manual\n")

    def test_failback_und_rollierendes_update(self):
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "requests"))
            with mock.patch.object(cluster, "STATE_DIR", folder):
                cluster.write_request("failback", "now")
                cluster.write_request("rolling-update", "v0.26.0")
                cluster.write_request("rolling-update", "0123456789abcdef0123456789abcdef01234567")
                for bad in ("main", "--upload-pack=x", "v1.2", "0.26.0; reboot", ""):
                    with self.assertRaises(ValueError):
                        cluster.write_request("rolling-update", bad)
                with self.assertRaises(ValueError):
                    cluster.write_request("failback", "maybe")
                with self.assertRaises(ValueError):
                    cluster.write_request("sync-now", "x")
            with open(os.path.join(folder, "requests", "rolling-update.req")) as handle:
                self.assertEqual(handle.read(), "rolling-update 0123456789abcdef0123456789abcdef01234567\n")


class AgentEndpointTest(unittest.TestCase):
    def test_lan_im_gleichen_netz(self):
        state = {"net_mode": "vip", "node": {"id": 1, "lan_ip": "10.0.0.11", "public_ip": "10.0.0.11"},
                 "peer": {"lan_ip": "10.0.0.12", "configured": True}}
        with mock.patch.object(cluster, "ENABLED", True):
            self.assertEqual(cluster.agent_endpoints(state), ["10.0.0.11", "10.0.0.12"])

    def test_oeffentlich_bei_standorten_knoten1_zuerst(self):
        state = {"net_mode": "dns", "node": {"id": 2, "lan_ip": "192.168.1.5", "public_ip": "203.0.113.20"},
                 "peer": {"lan_ip": "10.0.0.11", "public_ip": "198.51.100.10", "configured": True}}
        with mock.patch.object(cluster, "ENABLED", True):
            self.assertEqual(cluster.agent_endpoints(state), ["198.51.100.10", "203.0.113.20"])

    def test_ohne_partner_und_unsinn(self):
        state = {"node": {"id": 1, "lan_ip": "10.0.0.11"}, "peer": {"lan_ip": "x; y", "configured": False}}
        with mock.patch.object(cluster, "ENABLED", True):
            self.assertEqual(cluster.agent_endpoints(state), ["10.0.0.11"])
        self.assertEqual(cluster.agent_endpoints(state), [])     # ohne Cluster nichts


class UpdateInClusterTest(unittest.TestCase):
    def test_update_wird_rollierend(self):
        from app import updater
        with tempfile.TemporaryDirectory() as folder:
            os.mkdir(os.path.join(folder, "requests"))
            with mock.patch.object(cluster, "ENABLED", True), mock.patch.object(cluster, "STATE_DIR", folder):
                result = asyncio.run(updater.start_run("apply", ref="v0.26.0"))
                self.assertTrue(result["started"])
                with open(os.path.join(folder, "requests", "rolling-update.req")) as handle:
                    self.assertEqual(handle.read(), "rolling-update v0.26.0\n")
                result = asyncio.run(updater.start_run("apply", ref="main"))
                self.assertFalse(result["started"])
                result = asyncio.run(updater.start_run("rollback", backup_name="x"))
                self.assertFalse(result["started"])


class LeaderTest(unittest.TestCase):
    def setUp(self):
        cluster._leader_cache.update(at=0.0, value=False, error="")

    def test_ohne_cluster_immer_leader(self):
        with mock.patch.object(cluster, "ENABLED", False):
            self.assertTrue(asyncio.run(cluster.is_leader()))

    def test_standby_ist_kein_leader(self):
        async def standby():
            return False
        with mock.patch.object(cluster, "ENABLED", True), \
                mock.patch.object(cluster, "_query_local_primary", standby):
            self.assertFalse(asyncio.run(cluster.is_leader()))

    def test_datenbank_weg_ist_kein_leader(self):
        async def down():
            raise OSError("connection refused")
        with mock.patch.object(cluster, "ENABLED", True), \
                mock.patch.object(cluster, "_query_local_primary", down):
            self.assertFalse(asyncio.run(cluster.is_leader()))
            self.assertIn("refused", cluster._leader_cache["error"])

    def test_endpunkt(self):
        client = TestClient(main.app)
        async def primary():
            return True
        with mock.patch.object(cluster, "ENABLED", True), \
                mock.patch.object(cluster, "_query_local_primary", primary):
            response = client.get("/api/cluster/leader")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"leader": True})
        cluster._leader_cache.update(at=0.0)
        with mock.patch.object(cluster, "ENABLED", True), \
                mock.patch.object(cluster, "_query_local_primary", mock.AsyncMock(return_value=False)):
            response = client.get("/api/cluster/leader")
            self.assertEqual(response.status_code, 503)

    def test_status_nur_fuer_admins(self):
        client = TestClient(main.app)
        self.assertIn(client.get("/api/cluster/status").status_code, (401, 403))
        self.assertIn(client.post("/api/cluster/sync").status_code, (401, 403))


class WatchTest(unittest.TestCase):
    def setUp(self):
        cluster._watch_state.update(started=False, since=None, not_leader=0)

    def test_aufgaben_nur_als_leader_und_neustart_bei_rueckstufung(self):
        results = iter([False, False, True, True, False, False, False])
        started = []

        async def fake_leader():
            return next(results)

        async def start():
            started.append(1)

        killed = []
        with mock.patch.object(cluster, "is_leader", fake_leader), \
                mock.patch.object(cluster, "WATCH_INTERVAL", 0), \
                mock.patch.object(cluster, "_notify_takeover", mock.AsyncMock()), \
                mock.patch.object(cluster.os, "kill", lambda pid, sig: killed.append(sig)):
            asyncio.run(asyncio.wait_for(cluster.leader_watch(start), 5))
        self.assertEqual(started, [1])
        self.assertEqual(len(killed), 1)


class EventTest(unittest.TestCase):
    def test_meldung_ist_bekannt(self):
        self.assertIn("cluster_failover", alerts.EVENTS)
        self.assertTrue(alerts.EVENTS["cluster_failover"]["default"])
        self.assertEqual(alerts._APP_CATEGORY["cluster_failover"], "system")


class _FakeResult:
    def __init__(self, row):
        self.row = row

    def scalar_one_or_none(self):
        return self.row


class _FakeSession:
    store = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, _query):
        return _FakeResult(self.store.get("row"))

    def add(self, row):
        self.store["row"] = row

    async def commit(self):
        pass


class TakeoverNotifyTest(unittest.TestCase):
    """Uebernimmt der Backup-Knoten, kommt GENAU EINE Meldung."""

    def setUp(self):
        _FakeSession.store = {}
        self.sent = []

        async def dispatch(event, title, text, **kwargs):
            self.sent.append((event, kwargs.get("key")))
            return {}

        self.patches = [
            mock.patch("app.database.async_session", _FakeSession),
            mock.patch.object(alerts, "dispatch", dispatch),
            mock.patch("app.journal.write", mock.AsyncMock()),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in self.patches:
            patch.stop()

    @staticmethod
    def state(takeover_id, node="rmm-b", kind=None):
        takeover = {"id": takeover_id, "at": 1, "node": node, "from": "rmm-a",
                    "reason": "Partner ausgefallen"}
        if kind:
            takeover["kind"] = kind
        return {"node": {"name": node if kind == "failback" else "rmm-b"}, "takeover": takeover}

    def test_einmal_je_uebernahme(self):
        for _ in range(5):                      # Waechter schaut alle 3 s - und nach Neustarts
            asyncio.run(cluster._notify_takeover(self.state("t1")))
        self.assertEqual(self.sent, [("cluster_failover", "cluster_failover:t1")])

    def test_flattern_meldet_nicht_staendig(self):
        asyncio.run(cluster._notify_takeover(self.state("t1")))
        asyncio.run(cluster._notify_takeover(self.state("t2")))   # 2. Wechsel kurz danach
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(_FakeSession.store["row"].value["suppressed"], 1)

    def test_nach_ruhezeit_wieder(self):
        asyncio.run(cluster._notify_takeover(self.state("t1")))
        _FakeSession.store["row"].value = dict(_FakeSession.store["row"].value,
                                               sent={"takeover": time.time() - cluster.NOTIFY_COOLDOWN - 1})
        asyncio.run(cluster._notify_takeover(self.state("t2")))
        self.assertEqual(len(self.sent), 2)

    def test_rueckkehr_zu_knoten1_wird_eigens_gemeldet(self):
        asyncio.run(cluster._notify_takeover(self.state("t1")))                       # Backup uebernimmt
        asyncio.run(cluster._notify_takeover(self.state("f1", node="rmm-a", kind="failback")))
        asyncio.run(cluster._notify_takeover(self.state("f1", node="rmm-a", kind="failback")))
        self.assertEqual(self.sent, [("cluster_failover", "cluster_failover:t1"),
                                     ("cluster_failover", "cluster_failover:f1")])

    def test_altes_format_wird_weitergelesen(self):
        _FakeSession.store["row"] = mock.Mock(value={"id": "alt", "sent_at": time.time(), "suppressed": 0})
        asyncio.run(cluster._notify_takeover(self.state("t9")))
        self.assertEqual(self.sent, [])                          # Ruhezeit aus dem alten Format gilt

    def test_meldet_nur_der_uebernehmende_knoten(self):
        asyncio.run(cluster._notify_takeover(self.state("t1", node="rmm-a")))
        asyncio.run(cluster._notify_takeover({"node": {"name": "rmm-b"}, "takeover": None}))
        self.assertEqual(self.sent, [])



class LocalLoginTest(unittest.TestCase):
    """Leader-Frage gegen die eigene Datenbank: mit Konto aus OpenBao, wenn
    die Datenbank-Konten von dort kommen (ab 0.58 auch im Cluster)."""

    def test_ohne_openbao_aus_der_url(self):
        from app import dbcreds
        with mock.patch.object(dbcreds, "active", return_value=False):
            self.assertEqual(cluster._local_login(), {})

    def test_mit_openbao_kurzlebiges_konto(self):
        from app import dbcreds
        with mock.patch.object(dbcreds, "active", return_value=True), \
                mock.patch.object(dbcreds, "credentials", return_value=("v-backend-x", "pw")):
            self.assertEqual(cluster._local_login(), {"user": "v-backend-x", "password": "pw"})

    def test_konto_fehlt_noch(self):
        from app import dbcreds
        with mock.patch.object(dbcreds, "active", return_value=True), \
                mock.patch.object(dbcreds, "credentials", return_value=None):
            with self.assertRaises(RuntimeError):
                cluster._local_login()

    def test_abfrage_nutzt_das_konto(self):
        seen = {}

        class _Conn:
            async def fetchval(self, _sql):
                return False

            async def close(self):
                pass

        async def connect(**kw):
            seen.update(kw)
            return _Conn()

        import asyncpg
        with mock.patch.object(asyncpg, "connect", connect), \
                mock.patch.object(cluster, "_local_login", return_value={"user": "v-b", "password": "p"}):
            self.assertTrue(asyncio.run(cluster._query_local_primary()))
        self.assertEqual((seen["user"], seen["password"]), ("v-b", "p"))


if __name__ == "__main__":
    unittest.main()
