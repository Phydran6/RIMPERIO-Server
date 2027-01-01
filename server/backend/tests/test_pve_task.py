# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2027.01.01.04.00.00
# Beschreibung: RIMPERIO - Tests: Proxmox-Tasks mitlesen (Protokoll, Fortschritt, Aussetzer, eigentlicher Fehler),
#               Wahl des Speichers, Protokoll bei mehreren Orten, Fortschritt beim Ablegen
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from app import backupjobs as bj
from app import live, livesources, pve, pvetask
from app.models import BackupTarget, PveHost

UPID = "UPID:pve1:002BA175:043ADCF6:6B3713B6:vzdump:109:root@pam!rimperio:"
START = ["INFO: starting new backup job: vzdump 109 --storage local --mode snapshot",
         "INFO: Starting Backup of VM 109 (qemu)",
         "INFO:  12% (3.9 GiB of 32.0 GiB) in 9s, read: 443.0 MiB/s, write: 401.1 MiB/s"]
FULL = START + ["zstd: error 70 : Write error : cannot write block : No space left on device",
                "ERROR: vma_queue_write: write error - Broken pipe",
                "INFO: aborting backup job",
                "ERROR: Backup of VM 109 failed - vma_queue_write: write error - Broken pipe",
                "INFO: Backup job finished with errors",
                "TASK ERROR: job errors"]


def host():
    return PveHost(id=1, name="pve", url="https://pve:8006", auth_type="token", token_id="root@pam!rimperio",
                   secret="x", verify_tls=False, enabled=True)


class FakeTask:
    """Spielt einen Task ab: je Blick auf den Status ein Stand (Zeilen, Endstatus)."""

    def __init__(self, *stages):
        self.stages, self.at, self.log_calls = list(stages), -1, []

    def __call__(self, request):
        if request.url.path.endswith("/status"):
            self.at = min(self.at + 1, len(self.stages) - 1)
            if self.stages[self.at] is None:
                return httpx.Response(596, json={"message": "weg"})
            end = self.stages[self.at][1]
            return httpx.Response(200, json={"data": {"status": "stopped", "exitstatus": end} if end else {"status": "running"}})
        lines = self.stages[self.at][0]
        start, limit = int(request.url.params["start"]), int(request.url.params["limit"])
        self.log_calls.append(start)
        rows = [{"n": i + 1, "t": t} for i, t in enumerate(lines)][start:start + limit]
        return httpx.Response(200, json={"data": rows or ([] if lines else [{"n": 1, "t": "no content"}])})


class FollowTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, pve.PveClient, "transport", None)
        for name in ("POLL", "RETRY"):
            p = mock.patch.object(pvetask, name, 0)
            p.start()
            self.addCleanup(p.stop)

    def go(self, *stages, **more):
        self.fake, self.said, self.ticks = FakeTask(*stages), [], []
        pve.PveClient.transport = httpx.MockTransport(self.fake)
        return asyncio.run(pvetask.follow(host(), "pve1", UPID, lambda t, lv: self.said.append((lv, t)),
                                          lambda d, t: self.ticks.append((d, t)), **more))

    def test_zeilen_kommen_waehrend_er_laeuft_und_nur_einmal(self):
        out = self.go(([], ""), (START[:2], ""), (START, ""), (FULL, "job errors"))
        self.assertEqual([t for _, t in self.said], FULL)
        self.assertEqual(self.fake.log_calls, [0, 0, 2, 3])
        self.assertEqual(self.ticks[-1], (int(3.9 * 2**30), 32 * 2**30))
        self.assertEqual(self.said[-1][0], "error")
        self.assertFalse(out["ok"])
        self.assertIn("vma_queue_write: write error - Broken pipe", out["reason"])
        self.assertIn("No space left on device", out["reason"])
        self.assertIn("kein Platz mehr", out["reason"])

    def test_langes_protokoll_in_seiten(self):
        out = self.go(([f"Zeile {i}" for i in range(1200)], "OK"))
        self.assertTrue(out["ok"])
        self.assertEqual(len(self.said), 1200)

    def test_proxmox_kurz_weg(self):
        out = self.go((START, ""), None, None, (START, "OK"))
        self.assertTrue(out["ok"])
        self.assertEqual([t for lv, t in self.said if lv in ("warning", "info")][-1], "Proxmox antwortet wieder.")
        self.assertEqual(sum(1 for lv, _ in self.said if lv == "warning"), 1)

    def test_proxmox_bleibt_weg(self):
        with mock.patch.object(pvetask, "OUTAGE", -1), self.assertRaises(pve.PveError):
            self.go(None)

    def test_fertig_mit_hinweisen(self):
        self.assertTrue(self.go((START, "WARNINGS: 1"))["ok"])

    def test_wartezeit_vorbei(self):
        self.assertFalse(self.go((START, ""), timeout=0)["done"])

    def test_nachtraeglich_erklaeren(self):
        pve.PveClient.transport = httpx.MockTransport(FakeTask((FULL, "job errors")))
        pve.PveClient.transport.handler.at = 0
        self.assertIn("kein Platz", asyncio.run(pvetask.explain(host(), "pve1", UPID, "job errors")))
        pve.PveClient.transport = httpx.MockTransport(lambda r: httpx.Response(403, json={}))
        self.assertEqual(asyncio.run(pvetask.explain(host(), "pve1", UPID, "job errors")), "job errors")


class ReasonTest(unittest.TestCase):
    def test_gruende(self):
        for line, hint in (("ERROR: Backup of VM 109 failed - VM is locked (backup)", "gesperrt"),
                           ("ERROR: Backup of VM 109 failed - unable to create new backup: only 3 backups allowed", "keine weitere"),
                           ("TASK ERROR: could not get storage information for 'nas': storage 'nas' is not online", "nicht erreichbar"),
                           ("ERROR: Backup of VM 109 failed - job failed with err -5 - Input/output error", "SMART"),
                           ("ERROR: Backup of VM 109 failed - etwas Neues", "etwas Neues")):
            self.assertIn(hint, pvetask.reason([line], "job errors"))

    def test_ohne_protokoll(self):
        self.assertEqual(pvetask.reason([], "job errors"), "job errors")


class StorageTest(unittest.TestCase):
    def size(self, kind, cfg):
        self.addCleanup(setattr, pve.PveClient, "transport", None)
        pve.PveClient.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": cfg}))
        return asyncio.run(pvetask.guest_size(host(), "pve1", kind, 109))

    def test_groesse(self):
        self.assertEqual(self.size("qemu", {"scsi0": "lvm:vm-109-disk-0,iothread=1,size=100G", "scsi1": "x:y,backup=0,size=1T",
                                            "ide2": "local:iso/a.iso,media=cdrom,size=4G", "name": "docker2", "unused0": "x:z"}), 100 * 2**30)
        self.assertEqual(self.size("lxc", {"rootfs": "x:y,size=8G", "mp0": "x:z,mp=/a,size=500G", "mp1": "x:w,mp=/b,backup=1,size=2G"}), 10 * 2**30)
        self.assertIsNone(self.size("lxc", {}))

    def test_wahl(self):
        small, big = {"storage": "local", "avail": 10}, {"storage": "nas", "avail": 1000}
        self.assertEqual(pvetask.choose([big, small], 5), small)
        self.assertEqual(pvetask.choose([big, small], 500), big)
        self.assertEqual(pvetask.choose([big, small], None), small)
        self.assertEqual(pvetask.choose([small], 500), small)


class SeveralTargetsTest(unittest.TestCase):
    def test_jeder_ort_bekommt_protokoll_und_fehler_einmal(self):
        lead, other = (SimpleNamespace(id=i, log=[], status="running", error="") for i in (1, 2))
        bj._log(lead, "vzdump gestartet")
        bj._fail([lead, other], lead, "voll")
        for r in (lead, other):
            self.assertEqual([x["text"] for x in r.log], ["vzdump gestartet", "Fehler: voll"])
            self.assertEqual((r.status, r.error, r.log[-1]["level"]), ("error", "voll", "error"))

    def test_wartender_ort_zeigt_das_protokoll_des_ersten(self):
        self.addCleanup(live.reset)
        live.reset()
        lead = SimpleNamespace(id=1, log=[])
        bj._log(lead, "INFO: 12%")
        live.flow("backup", 1, 5, 10, "gelesen")
        other = SimpleNamespace(id=2, batch_id=1, status="running", log=[], detail={}, error=None, started_at=datetime.utcnow(), finished_at=None)
        view = livesources._backup(other, SimpleNamespace(id=3, kind="pve", name="x", source={"host_id": 1}))
        self.assertEqual((view["last"], view["percent"]), ("INFO: 12%", 50))


class SendTest(unittest.TestCase):
    def test_fortschritt_beim_ablegen(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a"
            src.write_bytes(b"x" * (3 * bj.CHUNK + 5))
            store = bj.Store(BackupTarget(name="Ort", kind="local", path=f"{tmp}/ziel", options={}), None)
            seen = []
            store.on_sent = seen.append
            store.put(src, "sub", "a")
            self.assertEqual((Path(tmp) / "ziel/sub/a").read_bytes(), src.read_bytes())
        self.assertEqual(seen[-1], 3 * bj.CHUNK + 5)
        self.assertEqual(seen, sorted(seen))

    def test_tempo(self):
        self.addCleanup(live.reset)
        with mock.patch.object(live.time, "monotonic", side_effect=[100, 102, 104, 104]):
            live.flow("backup", 7, 0, 100)
            live.flow("backup", 7, 20, 100)
            live.flow("backup", 7, 40, 100)
            self.assertEqual(live.flowing("backup", 7)["rate"], 10)
        live.still("backup", 7)
        self.assertIsNone(live.flowing("backup", 7))


if __name__ == "__main__":
    unittest.main()
