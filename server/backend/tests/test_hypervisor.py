# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Hypervisor-Überwachung (app/hypervisor.py,
#               app/hvpve.py) - Auswertung, Alarme, Proxmox-Abfrage gegen ein
#               nachgebautes Proxmox, ohne Netz und ohne Datenbank
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from datetime import datetime, timedelta
from urllib.parse import unquote

import httpx

from app import hvpve, hypervisor as hv, main, pve, rmm, tenancy  # noqa: F401 (main: Modelle/Router laden)
from app.models import HvState, PveHost

NOW = datetime(2026, 12, 15, 12, 0, 0)
ST = hv.clean_settings({})


def pve_report(**kw):
    r = {"platform": "proxmox", "name": "pve", "cluster": "lab", "quorate": True,
         "nodes": [{"name": "pve1", "state": "online", "cpu": 10, "cpus": 8, "mem": 10, "maxmem": 100},
                   {"name": "pve2", "state": "online", "cpu": 20, "cpus": 8, "mem": 50, "maxmem": 100}],
         "guests": [{"id": "101", "vmid": 101, "name": "web", "node": "pve1", "type": "vm", "state": "running",
                     "raw_state": "running", "checkpoints": []},
                    {"id": "102", "vmid": 102, "name": "db", "node": "pve2", "type": "lxc", "state": "running",
                     "raw_state": "running", "checkpoints": []}],
         "storages": [{"name": "local", "node": "pve1", "state": "ok", "used": 10, "total": 100},
                      {"name": "nfs", "node": "pve1", "shared": True, "state": "ok", "used": 10, "total": 100}],
         "disks": [], "pools": [], "replication": [], "backups": {}}
    r.update(kw)
    return r


class SettingsTest(unittest.TestCase):
    def test_limits_and_order(self):
        st = hv.clean_settings({"interval": 5, "storage_warn": 90, "storage_crit": 80, "guest_down": 0,
                                "checkpoint_days": "x"})
        self.assertEqual(st["interval"], 60)
        self.assertEqual(st["storage_crit"], 91)
        self.assertFalse(st["guest_down"])
        self.assertEqual(st["checkpoint_days"], 7)

    def test_parse_time(self):
        self.assertEqual(hv._parse_time("2026-12-15T10:00:00.1234567Z"), datetime(2026, 12, 15, 10, 0, 0, 123456))
        self.assertEqual(hv._parse_time("2026-12-15T12:00:00+02:00"), datetime(2026, 12, 15, 10, 0, 0))
        self.assertEqual(hv._parse_time("2026-12-15T12:00:00.1234567+01:00"), datetime(2026, 12, 15, 11, 0, 0, 123456))
        self.assertEqual(hv._parse_time(0), datetime(1970, 1, 1))
        self.assertIsNone(hv._parse_time("Mist"))


class EvaluateTest(unittest.TestCase):
    def test_all_fine(self):
        findings, known, uncovered = hv.evaluate(pve_report(), None, ST, now=NOW)
        self.assertEqual(findings, {})
        self.assertEqual(known["running"], ["101", "102"])
        self.assertEqual(uncovered, [])

    def test_node_offline_quorum_and_uncovered(self):
        r = pve_report(quorate=False)
        r["nodes"][1]["state"] = "offline"
        findings, _, uncovered = hv.evaluate(r, None, ST, now=NOW)
        self.assertEqual(findings["node:pve2"][0], "critical")
        self.assertEqual(findings["quorum"][0], "critical")
        self.assertIn("disk:pve2:", uncovered)

    def test_guest_down_only_after_running(self):
        _, known, _ = hv.evaluate(pve_report(), None, ST, now=NOW)
        r = pve_report()
        r["guests"][0].update(state="stopped", raw_state="stopped")
        findings, known2, _ = hv.evaluate(r, known, ST, now=NOW)
        sev, text, extra = findings["guest:101:down"]
        self.assertEqual(sev, "warning")
        self.assertIn("VM web (101) läuft nicht mehr", text)
        self.assertEqual(extra["guest"], "101")
        # bleibt, solange der Gast aus ist
        findings, known3, _ = hv.evaluate(r, known2, ST, now=NOW + timedelta(minutes=5))
        self.assertIn("guest:101:down", findings)
        # läuft wieder: weg
        findings, known4, _ = hv.evaluate(pve_report(), known3, ST, now=NOW)
        self.assertNotIn("guest:101:down", findings)
        self.assertEqual(known4["down"], {})
        # war nie an: kein Alarm
        findings, _, _ = hv.evaluate(r, None, ST, now=NOW)
        self.assertNotIn("guest:101:down", findings)
        # abgeschaltet in den Einstellungen
        findings, _, _ = hv.evaluate(r, known, {**ST, "guest_down": False}, now=NOW)
        self.assertNotIn("guest:101:down", findings)

    def test_deleted_guest_is_forgotten(self):
        _, known, _ = hv.evaluate(pve_report(), None, ST, now=NOW)
        r = pve_report()
        r["guests"] = r["guests"][1:]
        findings, known2, _ = hv.evaluate(r, known, ST, now=NOW)
        self.assertEqual(findings, {})
        self.assertNotIn("101", known2["running"])

    def test_storage_thresholds_and_states(self):
        r = pve_report()
        r["storages"][0].update(used=90)
        r["storages"][1].update(used=97)
        r["storages"].append({"name": "ceph", "node": "pve2", "state": "unknown", "used": 0, "total": 0})
        findings, _, _ = hv.evaluate(r, None, ST, now=NOW)
        self.assertEqual(findings["storage:pve1/local"][0], "warning")
        self.assertEqual(findings["storage:nfs"][0], "critical")
        self.assertIn("97 %", findings["storage:nfs"][1])
        self.assertEqual(findings["storage:pve2/ceph"][0], "warning")
        self.assertIn("nicht erreichbar", findings["storage:pve2/ceph"][1])

    def test_snapshot_age_ha_disks_pools_repl_backup_cert(self):
        r = pve_report()
        r["guests"][0]["checkpoints"] = [{"name": "vor-update", "created": "2026-12-01T00:00:00Z"}]
        r["guests"][1]["ha"] = "error"
        r["nodes"][0]["cert_expires"] = "2026-12-20T00:00:00Z"
        r["nodes"][1]["cert_expires"] = "2026-12-01T00:00:00Z"
        r["disks"] = [{"node": "pve1", "dev": "/dev/sda", "model": "Samsung", "health": "FAILED"},
                      {"node": "pve1", "dev": "/dev/sdb", "model": "SSD", "health": "PASSED", "wearout": 5},
                      {"node": "pve1", "dev": "/dev/sdc", "health": "PASSED", "wearout": 80}]
        r["pools"] = [{"node": "pve2", "name": "rpool", "health": "DEGRADED"}, {"node": "pve1", "name": "ok", "health": "ONLINE"}]
        r["replication"] = [{"id": "101-0", "source": "pve1", "target": "pve2", "fail_count": 4, "error": "no space"}]
        r["backups"] = {"pve1": {"ok": False, "status": "job errors", "end": "2026-12-15T02:00:00Z"},
                        "pve2": {"ok": True, "status": "OK"}}
        findings, _, _ = hv.evaluate(r, None, ST, now=NOW)
        self.assertIn("14 Tage alt", findings["guest:101:checkpoint"][1])
        self.assertEqual(findings["guest:102:ha"][0], "critical")
        self.assertEqual(findings["cert:pve1"][0], "warning")
        self.assertEqual(findings["cert:pve2"][0], "critical")
        self.assertEqual(findings["disk:pve1:/dev/sda"][0], "critical")
        self.assertEqual(findings["disk:pve1:/dev/sdb"][0], "warning")
        self.assertNotIn("disk:pve1:/dev/sdc", findings)
        self.assertEqual(findings["pool:pve2:rpool"][0], "critical")
        self.assertNotIn("pool:pve1:ok", findings)
        self.assertEqual(findings["repl:pve1:101-0"][0], "critical")
        self.assertIn("no space", findings["repl:pve1:101-0"][1])
        self.assertEqual(findings["backup:pve1"][0], "warning")
        self.assertNotIn("backup:pve2", findings)
        self.assertEqual(findings["node:pve2:mem"][0] if "node:pve2:mem" in findings else None, None)

    def test_hyperv(self):
        r = {"platform": "hyperv", "name": "HV01", "service": "running", "cluster": "HVCL",
             "nodes": [{"name": "HV01", "state": "online", "local": True, "mem": 96, "maxmem": 100},
                       {"name": "HV02", "state": "offline"}],
             "guests": [{"id": "g1", "name": "dc01", "type": "vm", "state": "running", "heartbeat": "lost",
                         "replication": {"state": "Replicating", "health": "critical"}, "checkpoints": []},
                        {"id": "g2", "name": "sql", "type": "vm", "state": "critical", "raw_state": "OffCritical",
                         "checkpoints": []}],
             "storages": [{"name": "C:", "type": "volume", "state": "ok", "used": 99, "total": 100, "vms": False},
                          {"name": "D: (VMs)", "node": "HV01", "type": "volume", "state": "ok", "used": 99,
                           "total": 100, "vms": True},
                          {"name": "Cluster Disk 1", "node": "HV01", "type": "csv", "shared": True,
                           "state": "offline", "used": 0, "total": 100}]}
        findings, _, _ = hv.evaluate(r, None, ST, reporter="HV01", now=NOW)
        self.assertEqual(findings["node:HV02"][0], "critical")
        self.assertEqual(findings["node:HV01:mem"][0], "warning")
        self.assertIn("Takt-Signal verloren", findings["guest:g1:heartbeat"][1])
        self.assertEqual(findings["guest:g1:repl"][0], "critical")
        self.assertEqual(findings["guest:g2:state"][0], "critical")
        self.assertNotIn("storage:HV01/C:", findings)            # Systemplatte: Sache der Agent-Schwellen
        self.assertEqual(findings["storage:HV01/D: (VMs)"][0], "critical")
        self.assertEqual(findings["storage:Cluster Disk 1"][0], "critical")
        # Ein anderer Knoten meldet den Ausfall nicht doppelt
        r["nodes"].insert(0, {"name": "HV00", "state": "online"})
        findings, _, _ = hv.evaluate(r, None, ST, reporter="HV01", now=NOW)
        self.assertNotIn("node:HV02", findings)
        r["service"] = "stopped"
        findings, _, _ = hv.evaluate(r, None, ST, reporter="HV01", now=NOW)
        self.assertEqual(findings["service"][0], "critical")
        self.assertIn("Prüfpunkt", hv.evaluate(
            {**r, "guests": [{"id": "g1", "name": "a", "state": "running",
                              "checkpoints": [{"name": "x", "created": "2026-11-01T00:00:00Z"}]}]},
            None, ST, now=NOW)[0]["guest:g1:checkpoint"][1])


class AlertKeysTest(unittest.TestCase):
    def test_prefix_forget_and_category(self):
        agent_state = HvState(source="agent:7", agent_id=7, platform="hyperv",
                              known={"down": {"g1": "2026-12-15T10:00:00"}, "running": []})
        pve_state = HvState(source="pve:3", pve_host_id=3, platform="proxmox", known={})
        self.assertEqual(hv.alert_prefix(agent_state), "hv:")
        self.assertEqual(hv.alert_prefix(pve_state), "hv:pve3:")
        self.assertFalse(hv.forget(agent_state, "hv:guest:g1:heartbeat"))
        self.assertTrue(hv.forget(agent_state, "hv:guest:g1:down"))
        self.assertEqual(agent_state.known["down"], {})
        self.assertEqual(rmm.alert_category("hv:pve3:node:pve1", None), "hypervisor")
        self.assertEqual(rmm._event("hv:guest:x:down"), "rmm_hypervisor")

    def test_samples(self):
        r = pve_report()
        r["guests"][0]["netin_bps"] = 1000.0
        rows = hv.samples_for(1, r, NOW)
        objs = {s.obj: s for s in rows}
        self.assertIn("node:pve1", objs)
        self.assertEqual(objs["guest:101"].netin, 1000.0)
        self.assertIn("storage:pve1/local", objs)
        self.assertIn("storage:/nfs", objs)

    def test_tenant_registered(self):
        tenancy.install()
        self.assertIn(HvState, tenancy._strict)
        self.assertTrue(tenancy.tenant_path_allowed("/api/hypervisors/pve:3", "GET"))
        self.assertFalse(tenancy.tenant_path_allowed("/api/hypervisors/settings", "PUT"))
        self.assertFalse(tenancy.tenant_path_allowed("/api/hypervisors/pve:3/refresh", "POST"))


class ShapeTest(unittest.TestCase):
    def test_guest_rates(self):
        prev = {"state": "running", "counters": {"netin": 1000, "netout": 500, "diskread": 0, "diskwrite": 100}}
        row = {"vmid": 101, "name": "web", "node": "pve1", "type": "qemu", "status": "running", "cpu": 0.25,
               "maxcpu": 4, "mem": 5, "maxmem": 10, "netin": 4000, "netout": 400, "diskread": 300, "diskwrite": 100}
        g = hvpve.shape_guest(row, prev, 300.0)
        self.assertEqual(g["cpu"], 25.0)
        self.assertEqual(g["netin_bps"], 10.0)
        self.assertNotIn("netout_bps", g)            # Zähler kleiner: Gast neu gestartet
        self.assertEqual(g["diskread_bps"], 1.0)
        self.assertEqual(g["diskwrite_bps"], 0.0)
        stopped = hvpve.shape_guest({**row, "status": "stopped"}, prev, 300.0)
        self.assertEqual((stopped["state"], stopped["cpu"], stopped["mem"]), ("stopped", 0.0, 0))
        self.assertNotIn("netin_bps", stopped)

    def test_shared_storage_once(self):
        rows = [{"type": "storage", "storage": "nfs", "node": "pve1", "shared": 1, "status": "unknown"},
                {"type": "storage", "storage": "nfs", "node": "pve2", "shared": 1, "status": "available",
                 "disk": 5, "maxdisk": 10},
                {"type": "storage", "storage": "local", "node": "pve1", "status": "available"},
                {"type": "storage", "storage": "local", "node": "pve2", "status": "available"}]
        out = hvpve.shape_storages(rows, {"pve2"})
        nfs = [s for s in out if s["name"] == "nfs"]
        self.assertEqual(len(nfs), 1)
        self.assertEqual((nfs[0]["node"], nfs[0]["state"]), ("pve2", "ok"))
        self.assertEqual(len([s for s in out if s["name"] == "local"]), 2)

    def test_backups_keep_older_and_follow_newer(self):
        tasks = [{"type": "vzdump", "node": "pve1", "endtime": 100, "status": "OK"},
                 {"type": "vzdump", "node": "pve1", "endtime": 200, "status": "job errors", "upid": "U"},
                 {"type": "vzdump", "node": "pve2", "endtime": 150, "status": "WARNINGS: 1"},
                 {"type": "qmstart", "node": "pve2", "endtime": 300, "status": "OK"}]
        b = hvpve.backups_from_tasks(tasks, {"pve3": {"ok": True, "end": "x"}})
        self.assertFalse(b["pve1"]["ok"])
        self.assertTrue(b["pve2"]["ok"])
        self.assertIn("pve3", b)
        later = hvpve.backups_from_tasks([{"type": "vzdump", "node": "pve1", "endtime": 400, "status": "OK"}], b)
        self.assertTrue(later["pve1"]["ok"])

    def test_cert_expiry_prefers_proxy_cert(self):
        certs = [{"filename": "pve-root-ca.pem", "notafter": 1}, {"filename": "pve-ssl.pem", "notafter": 1000},
                 {"filename": "pveproxy-ssl.pem", "notafter": 2000}]
        self.assertEqual(hvpve.cert_expiry(certs), "1970-01-01T00:33:20Z")
        self.assertIsNone(hvpve.cert_expiry([]))


class FakePve:
    def __init__(self, answers):
        self.answers, self.calls, self.params = answers, [], {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path.split("/api2/json", 1)[1])
        self.calls.append(path)
        self.params[path] = dict(request.url.params)
        data = self.answers.get(path)
        if isinstance(data, Exception):
            return httpx.Response(403, json={"message": str(data)})
        return httpx.Response(200, json={"data": data})


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakePve({
            "/cluster/resources": [
                {"type": "node", "node": "pve1", "status": "online", "cpu": 0.1, "maxcpu": 8, "mem": 1, "maxmem": 2},
                {"type": "node", "node": "pve2", "status": "offline"},
                {"type": "qemu", "vmid": 101, "name": "web", "node": "pve1", "status": "running", "cpu": 0.5,
                 "maxcpu": 2, "mem": 1, "maxmem": 2, "netin": 10},
                {"type": "qemu", "vmid": 900, "name": "tpl", "node": "pve1", "status": "stopped", "template": 1},
                {"type": "storage", "storage": "local", "node": "pve1", "status": "available", "disk": 1, "maxdisk": 4}],
            "/version": {"version": "8.3.0"},
            "/cluster/status": [{"type": "cluster", "name": "lab", "quorate": 1}],
            "/cluster/ha/status/current": [{"type": "service", "sid": "vm:101", "state": "started", "node": "pve1"}],
            "/cluster/tasks": [{"type": "vzdump", "node": "pve1", "endtime": 1700000000, "status": "OK"}],
            "/cluster/backup-info/not-backed-up": [{"vmid": 101}],
            "/nodes/pve1/status": {"cpu": 0.2, "wait": 0.01, "memory": {"used": 3, "total": 4},
                                   "pveversion": "pve-manager/8.3.0", "kversion": "Linux 6.8"},
            "/nodes/pve1/disks/list": [{"devpath": "/dev/sda", "health": "PASSED", "wearout": 97}],
            "/nodes/pve1/disks/zfs": PermissionError("Sys.Audit fehlt"),
            "/nodes/pve1/certificates/info": [{"filename": "pve-ssl.pem", "notafter": 1800000000}],
            "/nodes/pve1/replication": [],
            "/nodes/pve1/qemu/101/snapshot": [{"name": "current"}, {"name": "s1", "snaptime": 1700000000}],
        })
        pve.PveClient.transport = httpx.MockTransport(self.fake)

    def tearDown(self):
        pve.PveClient.transport = None

    def host(self):
        return PveHost(id=3, name="pve", url="https://pve:8006", auth_type="token", token_id="root@pam!rimperio",
                       secret="x", verify_tls=False, enabled=True)

    def test_collect(self):
        r = asyncio.run(hvpve.collect(self.host()))
        self.assertEqual((r["platform"], r["cluster"], r["quorate"], r["version"]), ("proxmox", "lab", True, "8.3.0"))
        n1, n2 = r["nodes"]
        self.assertEqual((n1["state"], n1["cpu"], n1["mem"], n1["maxmem"]), ("online", 20.0, 3, 4))
        self.assertEqual(n1["cert_expires"], "2027-01-15T08:00:00Z")
        self.assertEqual(n2["state"], "offline")
        self.assertNotIn("/nodes/pve2/status", self.fake.calls)       # offline: nicht gefragt
        guests = {g["id"]: g for g in r["guests"]}
        self.assertEqual(guests["101"]["checkpoints"], [{"name": "s1", "created": "2023-11-14T22:13:20Z", "kind": ""}])
        self.assertFalse(guests["101"]["backup"])
        self.assertTrue(guests["900"]["template"])
        self.assertTrue(r["backups"]["pve1"]["ok"])
        self.assertEqual(r["ha"][0]["sid"], "vm:101")
        self.assertEqual(r["disks"][0]["wearout"], 97.0)
        self.assertTrue(any("disks/zfs" in e for e in r["errors"]))
        self.assertIsNotNone(r["snap_at"])
        findings, _, uncovered = hv.evaluate(r, None, ST)
        self.assertIn("node:pve2", findings)
        self.assertIn("disk:pve2:", uncovered)
        # Zweiter Lauf direkt danach: Snapshots aus dem letzten Bericht
        self.fake.calls.clear()
        r2 = asyncio.run(hvpve.collect(self.host(), r))
        self.assertNotIn("/nodes/pve1/qemu/101/snapshot", self.fake.calls)
        self.assertEqual(r2["guests"][0]["checkpoints"][0]["name"], "s1")

    def test_smart_is_skipped_unless_enabled(self):
        # Sonst ruft Proxmox smartctl für jede Platte auf - USB-Adapter hängen sich daran auf
        r = asyncio.run(hvpve.collect(self.host()))
        self.assertEqual(self.fake.params["/nodes/pve1/disks/list"], {"skipsmart": "1"})
        self.assertIs(r["smart"], False)
        self.assertIn("disk:", hv.evaluate(r, None, ST)[2])           # alter Alarm: keine Entwarnung
        r = asyncio.run(hvpve.collect(self.host(), smart=True))
        self.assertEqual(self.fake.params["/nodes/pve1/disks/list"], {"skipsmart": "0"})
        self.assertNotIn("disk:", hv.evaluate(r, None, ST)[2])
        self.assertIs(hv.clean_settings({})["pve_smart"], False)

    def test_skipped_smart_values_raise_nothing(self):
        # So antwortet Proxmox mit skipsmart=1
        self.fake.answers["/nodes/pve1/disks/list"] = [{"devpath": "/dev/sda", "health": "UNKNOWN", "wearout": "N/A"}]
        r = asyncio.run(hvpve.collect(self.host()))
        self.assertIsNone(r["disks"][0]["wearout"])
        self.assertFalse([k for k in hv.evaluate(r, None, ST)[0] if k.startswith("disk:")])

    def test_unreachable_raises(self):
        self.fake.answers["/cluster/resources"] = PermissionError("kein Recht")
        with self.assertRaises(pve.PveError):
            asyncio.run(hvpve.collect(self.host()))


if __name__ == "__main__":
    unittest.main()
