# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Proxmox-VM/-Container an einen Ort sichern
#               (vzdump, Upload vom Knoten, Groessenpruefung, Aufraeumen in Proxmox)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import hashlib
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from app import backupjobs as bj
from app import pve, pvetask, pveterm
from app.routes import backupjobs as routes


class FakeDb:
    def __init__(self, objs=None):
        self.objs = objs or {}
        self.commits = 0

    async def get(self, model, key):
        return self.objs.get((model.__name__, key))

    async def commit(self):
        self.commits += 1

    async def refresh(self, obj):
        return None


def pve_job(target_id=5, **src):
    source = {"host_id": 1, "node": "pve1", "vmid": 100, "guest_type": "qemu", **src}
    return SimpleNamespace(id=3, name="VM 100", kind="pve", source=source, target_id=target_id, encrypt=True)


def new_run():
    return SimpleNamespace(id=42, log=[], detail={}, status="running", file_name="", location="",
                           upload_token_hash="", started_at=datetime.utcnow())


HOST = SimpleNamespace(id=1, name="pve", url="https://10.0.0.5:8006", default_storage="")
ITEM = {"volid": "local:backup/vzdump-qemu-100-2026_12_15-02_30_00.vma.zst", "size": 123456, "ctime": 1}
PATH = "/var/lib/vz/dump/vzdump-qemu-100-2026_12_15-02_30_00.vma.zst"


class OffsiteTest(unittest.TestCase):
    def test_ohne_ort_bleibt_es_in_proxmox(self):
        self.assertFalse(bj.pve_offsite(pve_job(target_id=None)))
        self.assertTrue(bj.pve_offsite(pve_job()))
        self.assertFalse(bj.pve_offsite(SimpleNamespace(kind="files", target_id=5)))

    def test_regeln_der_api(self):
        mk = lambda **kw: routes.JobIn(name="x", kind="pve", source={}, **kw)  # noqa: E731
        self.assertFalse(routes._keeps(mk()))
        self.assertTrue(routes._keeps(mk(target_id=5)))
        self.assertFalse(routes._keeps(routes.JobIn(name="x", kind="nas_task", target_id=5)))
        self.assertTrue(routes._keeps(routes.JobIn(name="x", kind="files", target_id=5)))

    def test_aufbewahrung_nur_mit_ort(self):
        self.assertEqual(asyncio.run(bj.prune(FakeDb(), pve_job(target_id=None))), 0)


class UploadCommandTest(unittest.TestCase):
    def test_befehl(self):
        cmd = bj.pve_upload_command(42, "/var/lib/vz/dump/a b.vma.zst", "https://rim.example/", "tok", False)
        self.assertIn("setsid nohup sh -c", cmd)
        self.assertIn("/tmp/rimperio-upload-42.rc", cmd)
        self.assertIn("https://rim.example/api/backup-upload/42", cmd)
        self.assertIn("X-Upload-Token: tok", cmd)
        self.assertNotIn(" -k ", cmd)
        self.assertIn("a b.vma.zst", cmd)

    def test_zertifikat_ungeprueft(self):
        self.assertIn(" -k ", bj.pve_upload_command(1, "/x", "https://10.0.0.2", "t", True))

    def test_hinweise(self):
        self.assertIn("Zertifikat", bj.curl_hint("60"))
        self.assertIn("erreicht", bj.curl_hint("7"))
        self.assertEqual(bj.curl_hint("99"), "")


class RunPveTest(unittest.TestCase):
    def _go(self, job, terminal, storages=None, task=None, need=None):
        run = new_run()
        db = FakeDb({("PveHost", 1): HOST})
        with mock.patch.object(bj, "_target", mock.AsyncMock()), \
                mock.patch.object(bj, "_pve_server", mock.AsyncMock(return_value=("https://rim.example", False))), \
                mock.patch.object(pve, "file_storages", mock.AsyncMock(return_value=storages or [{"storage": "local"}])), \
                mock.patch.object(pve, "vzdump", mock.AsyncMock(return_value="UPID:pve1:1:2:3:vzdump:100:root@pam:")), \
                mock.patch.object(pvetask, "guest_size", mock.AsyncMock(return_value=need)), \
                mock.patch.object(pvetask, "follow", mock.AsyncMock(return_value=task or {"done": True, "ok": True})), \
                mock.patch.object(pve, "find_backup_item", mock.AsyncMock(return_value=ITEM)), \
                mock.patch.object(pveterm, "run_on_node", mock.AsyncMock(side_effect=terminal)) as term:
            asyncio.run(bj._run_pve(db, job, run))
        return run, term

    def test_uebertraegt_an_den_ort(self):
        run, term = self._go(pve_job(), [{"ok": True, "output": PATH}, {"ok": True, "output": "gestartet"}])
        self.assertEqual(run.status, "waiting")
        self.assertTrue(run.upload_token_hash)
        self.assertEqual(run.detail["upload_name"], PATH.rsplit("/", 1)[1])
        self.assertEqual(run.detail["upload_ext"], "vma.zst")
        self.assertEqual(run.detail["pve"]["size"], 123456)
        self.assertEqual(run.detail["pve"]["storage"], "local")        # automatisch gewaehlt
        self.assertFalse(run.detail["pve"]["keep"])
        start = term.call_args_list[1].args[2]
        self.assertIn(PATH, start)
        self.assertIn("/api/backup-upload/42", start)

    def test_pbs_speicher_geht_nicht(self):
        with self.assertRaises(bj.BackupError) as ctx:
            self._go(pve_job(storage="pbs"), [], storages=[{"storage": "local"}])
        self.assertIn("Datei-Speicher", str(ctx.exception))

    def test_grund_statt_job_errors(self):
        with self.assertRaises(bj.BackupError) as ctx:
            self._go(pve_job(), [], task={"done": True, "ok": False, "exitstatus": "job errors", "reason": "VM is locked"})
        self.assertEqual(str(ctx.exception), "vzdump: VM is locked")

    def test_groesserer_speicher_wenn_local_zu_klein_ist(self):
        run, _ = self._go(pve_job(), [{"ok": True, "output": PATH}, {"ok": True, "output": "gestartet"}], need=10**12,
                          storages=[{"storage": "local", "avail": 10**10}, {"storage": "nas", "avail": 10**13}])
        self.assertEqual(run.detail["pve"]["storage"], "nas")
        self.assertIn("zu wenig Platz", run.log[1]["text"])

    def test_pfad_nicht_ermittelt(self):
        with self.assertRaises(bj.BackupError):
            self._go(pve_job(), [{"ok": False, "output": "403 Forbidden"}])

    def test_upload_nicht_gestartet(self):
        with self.assertRaises(bj.BackupError):
            self._go(pve_job(), [{"ok": True, "output": PATH}, {"ok": False, "output": "curl fehlt auf dem Knoten"}])


class WaitingTest(unittest.TestCase):
    def setUp(self):
        bj._pve_checked.clear()

    def _run(self):
        r = new_run()
        r.status = "waiting"
        r.detail = {"pve": {"host_id": 1, "node": "pve1", "volid": ITEM["volid"], "storage": "local"}}
        return r

    def test_curl_fehler_wird_gemeldet(self):
        db = FakeDb({("PveHost", 1): HOST})
        with mock.patch.object(pveterm, "run_on_node",
                               mock.AsyncMock(return_value={"ok": True, "output": "60\n---\ncurl: (60) SSL"})):
            reason = asyncio.run(bj._pve_upload_failed(db, self._run()))
        self.assertIn("curl 60", reason)
        self.assertIn("Zertifikat", reason)

    def test_laeuft_noch(self):
        db = FakeDb({("PveHost", 1): HOST})
        with mock.patch.object(pveterm, "run_on_node", mock.AsyncMock(return_value={"ok": True, "output": "\n---\n"})):
            self.assertIsNone(asyncio.run(bj._pve_upload_failed(db, self._run())))

    def test_hoechstens_alle_fuenf_minuten(self):
        db = FakeDb({("PveHost", 1): HOST})
        bj._pve_checked[42] = datetime.utcnow() - timedelta(minutes=1)
        with mock.patch.object(pveterm, "run_on_node", mock.AsyncMock()) as term:
            self.assertIsNone(asyncio.run(bj._pve_upload_failed(db, self._run())))
        term.assert_not_called()


class CleanupTest(unittest.TestCase):
    def _go(self, status, keep=False):
        run = new_run()
        run.status = status
        run.detail = {"pve": {"host_id": 1, "node": "pve1", "volid": ITEM["volid"], "storage": "local", "keep": keep}}
        with mock.patch.object(pve, "delete_volume", mock.AsyncMock(return_value="UPID")) as dele:
            asyncio.run(bj._pve_cleanup(FakeDb({("PveHost", 1): HOST}), pve_job(), run))
        return run, dele

    def test_am_ort_angekommen_loescht_kopie(self):
        run, dele = self._go("done")
        dele.assert_awaited_once_with(HOST, "pve1", "local", ITEM["volid"])

    def test_behalten(self):
        _, dele = self._go("done", keep=True)
        dele.assert_not_called()

    def test_fehler_laesst_kopie_in_proxmox(self):
        run, dele = self._go("error")
        dele.assert_not_called()
        self.assertIn("bleibt in Proxmox", run.log[-1]["text"])


class ReceiveTest(unittest.TestCase):
    def _go(self, data: bytes, size: int):
        run = new_run()
        run.status = "waiting"
        run.detail = {"pve": {"size": size}, "upload_name": "vzdump-qemu-100-x.vma.zst", "upload_ext": "vma.zst"}
        job = pve_job()
        job.encrypt = False
        db = FakeDb({("BackupJob", 3): job})
        seen = {}

        async def deliver(db, job, run, target, tmp, name, plain, content, now):
            seen.update(name=name, content=content, plain=plain)

        async def chunks():
            yield data
        with mock.patch.object(bj, "_target", mock.AsyncMock()), mock.patch.object(bj, "_deliver", deliver), \
                mock.patch.object(bj, "_finish", mock.AsyncMock()):
            run.job_id = 3
            try:
                asyncio.run(bj.receive_upload(db, run, chunks()))
            except bj.BackupError as exc:
                seen["error"] = str(exc)
        return run, seen

    def test_name_und_inhalt_aus_proxmox(self):
        data = b"x" * 100
        run, seen = self._go(data, len(data))
        self.assertEqual(seen["name"], "vzdump-qemu-100-x.vma.zst")
        self.assertEqual(seen["content"], "vma.zst")
        self.assertEqual(run.status, "done")

    def test_unvollstaendig(self):
        run, seen = self._go(b"x" * 100, 5000)
        self.assertIn("Unvollständig", seen["error"])
        self.assertEqual(run.status, "error")


class TokenTest(unittest.TestCase):
    def test_schluessel_passt_zum_upload(self):
        run, term = RunPveTest()._go(pve_job(), [{"ok": True, "output": PATH}, {"ok": True, "output": "gestartet"}])
        cmd = term.call_args_list[1].args[2]
        token = cmd.split("X-Upload-Token: ", 1)[1].split("'", 1)[0]
        self.assertEqual(hashlib.sha256(token.encode()).hexdigest(), run.upload_token_hash)


if __name__ == "__main__":
    unittest.main()
