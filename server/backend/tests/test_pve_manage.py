# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Proxmox verwalten (app/pvemanage.py) gegen
#               ein nachgebautes Proxmox, ohne Netz und ohne Datenbank
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import json
import unittest
from urllib.parse import parse_qs, unquote

import httpx

from app import main, pve, pvemanage as pm
from app.models import PveHost

UPID = "UPID:pve1:0000ABCD:0012ABCD:65A1B2C3:qmstart:101:root@pam!rimperio:"


class FakePve:
    """Merkt sich jeden Aufruf und antwortet aus einer Tabelle."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path.split("/api2/json", 1)[1])
        form = parse_qs(request.content.decode()) if request.content else {}
        self.calls.append((request.method, path, {k: v[0] for k, v in form.items()},
                           dict(request.url.params)))
        for (method, prefix), data in self.answers.items():
            if method == request.method and path == prefix:
                if isinstance(data, Exception):
                    return httpx.Response(500, json={"message": str(data)})
                return httpx.Response(200, json={"data": data})
        return httpx.Response(200, json={"data": UPID if request.method != "GET" else None})


def host():
    return PveHost(id=1, name="pve", url="https://pve:8006", auth_type="token",
                   token_id="root@pam!rimperio", secret="geheim", verify_tls=False, enabled=True,
                   default_storage="local")


def run(coro):
    return asyncio.run(coro)


class Base(unittest.TestCase):
    answers = {}

    def setUp(self):
        self.fake = FakePve(dict(self.answers))
        pve.PveClient.transport = httpx.MockTransport(self.fake)

    def tearDown(self):
        pve.PveClient.transport = None

    def last(self):
        return self.fake.calls[-1]


class CheckTest(unittest.TestCase):
    def test_pfade_ohne_tricks(self):
        self.assertEqual(pm.guest_path("pve1", "qemu", 101), "/nodes/pve1/qemu/101")
        for bad in ("../access", "pve1/../x", "", "-x"):
            with self.assertRaises(pve.PveError):
                pm.check_node(bad)
        with self.assertRaises(pve.PveError):
            pm.check_type("openvz")
        with self.assertRaises(pve.PveError):
            pm.check_vmid(99)
        with self.assertRaises(pve.PveError):
            pm.check_volid("local:../../etc/passwd")
        self.assertEqual(pm.check_volid("local:backup/vzdump-qemu-101-2026_12_12-10_00_00.vma.zst"),
                         "local:backup/vzdump-qemu-101-2026_12_12-10_00_00.vma.zst")

    def test_snapshot_namen(self):
        self.assertEqual(pm.check_snapshot("vor_update-1"), "vor_update-1")
        for bad in ("1abc", "a b", "current", "a", "x" * 41):
            with self.assertRaises(pve.PveError):
                pm.check_snapshot(bad)

    def test_upid(self):
        self.assertEqual(pm.check_upid(UPID), UPID)
        self.assertEqual(pve.node_of_upid(UPID, ""), "pve1")
        with self.assertRaises(pve.PveError):
            pm.check_upid("UPID:../x")

    def test_config_aenderungen(self):
        data = pm.config_changes("qemu", {"cores": 4, "memory": "8192", "onboot": True,
                                          "tags": ["Web", "prod"], "description": ""})
        self.assertEqual(data["cores"], "4")
        self.assertEqual(data["memory"], "8192")
        self.assertEqual(data["onboot"], "1")
        self.assertEqual(data["tags"], "web;prod")
        self.assertEqual(data["delete"], "description")
        self.assertEqual(pm.config_changes("lxc", {"hostname": "ct-1", "swap": 512}),
                         {"hostname": "ct-1", "swap": "512"})
        for bad in ({"cores": 0}, {"memory": "viel"}, {"name": "a b"}, {"args": "-x"}, {}, {"tags": ["a;b"]}):
            with self.assertRaises(pve.PveError, msg=bad):
                pm.config_changes("qemu", bad)
        with self.assertRaises(pve.PveError):
            pm.config_changes("lxc", {"name": "x"})          # bei Containern heisst es hostname

    def test_config_aufbereitet(self):
        cfg = pm.shape_config("qemu", {
            "name": "web", "cores": 2, "memory": 4096, "onboot": 1, "agent": "1,fstrim_cloned_disks=1",
            "scsi0": "local-lvm:vm-101-disk-0,size=32G", "ide2": "none,media=cdrom",
            "net0": "virtio=BC:24:11:AA:BB:CC,bridge=vmbr0,firewall=1", "tags": "web;prod",
            "args": "-geheim"})
        self.assertTrue(cfg["onboot"])
        self.assertTrue(cfg["agent"])
        self.assertNotIn("args", cfg)
        self.assertEqual(cfg["tags"], ["web", "prod"])
        disks = {d["key"]: d for d in cfg["disks"]}
        self.assertEqual(disks["scsi0"]["size"], "32G")
        self.assertTrue(disks["ide2"]["cdrom"])
        self.assertEqual(cfg["nets"][0]["bridge"], "vmbr0")
        self.assertEqual(cfg["nets"][0]["mac"], "BC:24:11:AA:BB:CC")

    def test_ressourcen(self):
        shaped = pm.shape_resources([
            {"type": "node", "node": "pve1", "status": "online", "cpu": 0.1, "maxcpu": 8, "mem": 1, "maxmem": 2},
            {"type": "qemu", "vmid": 101, "name": "web", "node": "pve1", "status": "running", "tags": "a;b"},
            {"type": "lxc", "vmid": 200, "name": "tpl", "node": "pve1", "status": "stopped", "template": 1},
            {"type": "storage", "storage": "local", "node": "pve1", "content": "iso,backup", "plugintype": "dir"},
        ])
        self.assertEqual([g["vmid"] for g in shaped["guests"]], [101])
        self.assertEqual([g["vmid"] for g in shaped["templates"]], [200])
        self.assertEqual(shaped["guests"][0]["tags"], ["a", "b"])
        self.assertEqual(shaped["storages"][0]["content"], ["iso", "backup"])


class PowerTest(Base):
    def test_start(self):
        self.assertEqual(run(pm.power(host(), "pve1", "qemu", 101, "start")), UPID)
        method, path, _, _ = self.last()
        self.assertEqual((method, path), ("POST", "/nodes/pve1/qemu/101/status/start"))

    def test_stop_braucht_wort(self):
        with self.assertRaises(pve.PveError):
            run(pm.power(host(), "pve1", "qemu", 101, "stop"))
        self.assertEqual(self.fake.calls, [])
        run(pm.power(host(), "pve1", "lxc", 200, "stop", "STOP"))
        self.assertEqual(self.last()[1], "/nodes/pve1/lxc/200/status/stop")

    def test_reset_nur_vm(self):
        with self.assertRaises(pve.PveError):
            run(pm.power(host(), "pve1", "lxc", 200, "reset", "RESET"))

    def test_knoten(self):
        with self.assertRaises(pve.PveError):
            run(pm.node_action(host(), "pve1", "shutdown"))
        run(pm.node_action(host(), "pve1", "shutdown", "SHUTDOWN"))
        self.assertEqual(self.last()[1:3], ("/nodes/pve1/status", {"command": "shutdown"}))
        run(pm.node_action(host(), "pve1", "startall"))
        self.assertEqual(self.last()[1], "/nodes/pve1/startall")


class SnapshotBackupTest(Base):
    answers = {("GET", "/cluster/nextid"): "105",
               ("GET", "/nodes/pve1/qemu/101/status/current"): {"status": "running"}}

    def test_snapshot(self):
        run(pm.snapshot_create(host(), "pve1", "qemu", 101, "vor_test", "Notiz", vmstate=True))
        self.assertEqual(self.last()[2], {"snapname": "vor_test", "description": "Notiz", "vmstate": "1"})
        run(pm.snapshot_rollback(host(), "pve1", "lxc", 200, "vor_test", start=True))
        self.assertEqual(self.last()[1:3], ("/nodes/pve1/lxc/200/snapshot/vor_test/rollback", {"start": "1"}))
        run(pm.snapshot_delete(host(), "pve1", "lxc", 200, "vor_test"))
        self.assertEqual(self.last()[:2], ("DELETE", "/nodes/pve1/lxc/200/snapshot/vor_test"))

    def test_backup_nimmt_standard_speicher(self):
        run(pm.backup_now(host(), "pve1", "qemu", 101))
        _, path, form, _ = self.last()
        self.assertEqual(path, "/nodes/pve1/vzdump")
        self.assertEqual((form["vmid"], form["storage"], form["mode"]), ("101", "local", "snapshot"))
        with self.assertRaises(pve.PveError):
            run(pm.backup_now(host(), "pve1", "qemu", 101, mode="live"))

    def test_restore_neue_id(self):
        out = run(pm.restore(host(), "pve1", "qemu", "local:backup/vzdump-qemu-101.vma.zst"))
        self.assertEqual(out["vmid"], 105)
        _, path, form, _ = self.last()
        self.assertEqual(path, "/nodes/pve1/qemu")
        self.assertEqual(form["archive"], "local:backup/vzdump-qemu-101.vma.zst")
        self.assertNotIn("force", form)
        run(pm.restore(host(), "pve1", "lxc", "local:backup/vzdump-lxc-200.tar.zst", vmid=200, force=True))
        form = self.last()[2]
        self.assertEqual((form["ostemplate"], form["restore"], form["force"]),
                         ("local:backup/vzdump-lxc-200.tar.zst", "1", "1"))

    def test_backup_loeschen(self):
        run(pm.backup_delete(host(), "pve1", "nas:backup/vzdump-qemu-101.vma.zst"))
        self.assertEqual(self.last()[:2], ("DELETE", "/nodes/pve1/storage/nas/content/nas:backup/vzdump-qemu-101.vma.zst"))

    def test_loeschen_nur_gestoppt_und_mit_id(self):
        with self.assertRaises(pve.PveError):
            run(pm.destroy(host(), "pve1", "qemu", 101, "ja"))
        with self.assertRaises(pve.PveError) as ctx:
            run(pm.destroy(host(), "pve1", "qemu", 101, "101"))
        self.assertIn("läuft", str(ctx.exception))
        self.assertFalse(any(c[0] == "DELETE" for c in self.fake.calls))

    def test_loeschen(self):
        self.fake.answers[("GET", "/nodes/pve1/qemu/101/status/current")] = {"status": "stopped"}
        run(pm.destroy(host(), "pve1", "qemu", 101, "101"))
        method, path, _, params = self.last()
        self.assertEqual((method, path), ("DELETE", "/nodes/pve1/qemu/101"))
        self.assertEqual(params.get("purge"), "1")

    def test_migrate_und_clone(self):
        with self.assertRaises(pve.PveError):
            run(pm.migrate(host(), "pve1", "qemu", 101, "pve1"))
        run(pm.migrate(host(), "pve1", "qemu", 101, "pve2"))
        self.assertEqual(self.last()[2], {"target": "pve2", "online": "1", "with-local-disks": "1"})
        run(pm.migrate(host(), "pve1", "lxc", 200, "pve2"))
        self.assertEqual(self.last()[2], {"target": "pve2", "restart": "1"})
        out = run(pm.clone(host(), "pve1", "qemu", 101, name="web-kopie"))
        self.assertEqual(out["vmid"], 105)
        self.assertEqual(self.last()[2], {"newid": "105", "full": "1", "name": "web-kopie"})

    def test_resize(self):
        run(pm.resize_disk(host(), "pve1", "qemu", 101, "scsi0", "+10g"))
        self.assertEqual(self.last()[:3], ("PUT", "/nodes/pve1/qemu/101/resize", {"disk": "scsi0", "size": "+10G"}))
        run(pm.resize_disk(host(), "pve1", "lxc", 200, "rootfs", "64"))
        self.assertEqual(self.last()[2]["size"], "64G")
        for disk, size in (("net0", "+1G"), ("scsi0", "viel"), ("scsi0", "-5G")):
            with self.assertRaises(pve.PveError):
                run(pm.resize_disk(host(), "pve1", "qemu", 101, disk, size))


class DetailTest(Base):
    answers = {
        ("GET", "/nodes/pve1/lxc/200/status/current"): {"status": "running", "name": "ct", "cpu": 0.05,
                                                        "mem": 100, "maxmem": 512, "uptime": 60},
        ("GET", "/nodes/pve1/lxc/200/config"): {"hostname": "ct", "cores": 1, "memory": 512,
                                                "rootfs": "local-lvm:vm-200-disk-0,size=8G"},
        ("GET", "/nodes/pve1/lxc/200/snapshot"): [{"name": "current"}, {"name": "alt", "snaptime": 10},
                                                  {"name": "neu", "snaptime": 20}],
        ("GET", "/nodes/pve1/tasks"): [{"upid": UPID, "node": "pve1", "type": "vzstart", "id": "200",
                                        "starttime": 5, "endtime": 6, "status": "OK"}],
        ("GET", "/nodes"): [{"node": "pve1", "status": "online"}, {"node": "pve2", "status": "online"},
                            {"node": "pve3", "status": "offline"}],
        ("GET", "/nodes/pve1/storage"): [{"storage": "local"}],
        ("GET", "/nodes/pve1/storage/local/content"): [{"volid": "local:backup/a.tar.zst", "ctime": 50,
                                                        "size": 1000}],
        ("GET", "/nodes/pve1/lxc/200/interfaces"): [{"name": "lo", "inet": "127.0.0.1/8"},
                                                    {"name": "eth0", "inet": "10.0.0.20/24"}],
    }

    def test_gast(self):
        d = run(pm.guest_detail(host(), "pve1", "lxc", 200))
        self.assertEqual(d["name"], "ct")
        self.assertEqual([s["name"] for s in d["snapshots"]], ["neu", "alt"])
        self.assertEqual(d["backups"][0]["volid"], "local:backup/a.tar.zst")
        self.assertEqual(d["nodes"], ["pve1", "pve2"])
        self.assertEqual(d["ips"], ["10.0.0.20"])
        self.assertTrue(d["tasks"][0]["ok"])
        self.assertEqual(d["config"]["disks"][0]["key"], "rootfs")

    def test_task(self):
        self.fake.answers[("GET", f"/nodes/pve1/tasks/{UPID}/status")] = {"status": "stopped", "exitstatus": "OK",
                                                                          "type": "qmstart", "starttime": 1}
        self.fake.answers[("GET", f"/nodes/pve1/tasks/{UPID}/log")] = [{"n": 1, "t": "start"}, {"n": 2, "t": "TASK OK"}]
        t = run(pm.task_detail(host(), UPID))
        self.assertTrue(t["ok"])
        self.assertFalse(t["running"])
        self.assertEqual(t["log"], ["start", "TASK OK"])


class RoutesTest(unittest.TestCase):
    def test_wege_registriert(self):
        paths = set(main.app.openapi()["paths"])
        for p in ("/api/pve/manage", "/api/pve/manage/{host_id}/guests/{node}/{guest_type}/{vmid}/power",
                  "/api/pve/manage/{host_id}/restore", "/api/pve/manage/{host_id}/task"):
            self.assertIn(p, paths)

    def test_capability(self):
        from app.routes import mobile
        self.assertIn("pve-manage", mobile.CAPABILITIES)

    def test_mandanten_duerfen(self):
        from app import tenancy
        self.assertTrue(tenancy.tenant_path_allowed("/api/pve/manage", "GET"))
        self.assertTrue(tenancy.tenant_path_allowed("/api/pve/manage/1/guests/pve1/qemu/101/power", "POST"))


if __name__ == "__main__":
    unittest.main()
