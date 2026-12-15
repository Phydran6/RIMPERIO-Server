# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Sicherungen der Patch-Läufe löschen
#               (erst gelöscht, wenn Proxmox wirklich gelöscht hat; mehrere
#               auf einmal; Snapshots eines Gasts nacheinander)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import patchmgmt as pm, pve, pvemanage
from app.models import PatchRun, PveHost

HOST = PveHost(id=1, name="pve", url="https://pve:8006", auth_type="token", token_id="x", secret="y")
UPID = "UPID:pve1:0000ABCD:0012ABCD:65A1B2C3:qmdelsnapshot:101:root@pam!rimperio:"


class FakeDB:
    def __init__(self, runs=()):
        self.runs = {r.id: r for r in runs}

    async def get(self, model, key):
        if model is PveHost:
            return HOST if key == 1 else None
        if model is PatchRun:
            return self.runs.get(key)
        return None

    async def commit(self):
        pass


def run_with(status="succeeded", **snap):
    base = {"host_id": 1, "node": "pve1", "vmid": 101, "guest_type": "qemu", "mode": "snapshot",
            "name": "rimperio_20261201_010000"}
    base.update(snap)
    return PatchRun(id=7, agent_id=3, status=status, snapshot=base, settings={}, log=[],
                    finished_at=datetime.utcnow() - timedelta(days=5))


def go(coro):
    return asyncio.run(coro)


class DeleteSnapshotTests(unittest.TestCase):
    def test_delete_waits_for_proxmox(self):
        run = run_with()
        with mock.patch.object(pve, "current_node", mock.AsyncMock(return_value="pve1")), \
                mock.patch.object(pve, "snapshot_names", mock.AsyncMock(return_value=[run.snapshot["name"]])), \
                mock.patch.object(pve, "delete_snapshot", mock.AsyncMock(return_value=UPID)):
            go(pm._delete_snapshot(FakeDB(), run, "system"))
        self.assertEqual(run.snapshot["delete_upid"], UPID)
        self.assertNotIn("deleted_at", run.snapshot)

    def test_already_gone_counts_as_deleted(self):
        run = run_with()
        deleter = mock.AsyncMock(return_value=UPID)
        with mock.patch.object(pve, "current_node", mock.AsyncMock(return_value="pve1")), \
                mock.patch.object(pve, "snapshot_names", mock.AsyncMock(return_value=[])), \
                mock.patch.object(pve, "delete_snapshot", deleter):
            go(pm._delete_snapshot(FakeDB(), run, "system"))
        self.assertTrue(run.snapshot.get("deleted_at"))
        deleter.assert_not_called()

    def test_migrated_guest_is_deleted_on_its_new_node(self):
        run = run_with()
        deleter = mock.AsyncMock(return_value=UPID)
        with mock.patch.object(pve, "current_node", mock.AsyncMock(return_value="pve2")), \
                mock.patch.object(pve, "snapshot_names", mock.AsyncMock(return_value=[run.snapshot["name"]])), \
                mock.patch.object(pve, "delete_snapshot", deleter):
            go(pm._delete_snapshot(FakeDB(), run, "system"))
        self.assertEqual(deleter.call_args.args[1]["node"], "pve2")

    def test_removed_guest_counts_as_deleted(self):
        run = run_with()
        deleter = mock.AsyncMock(return_value=UPID)
        with mock.patch.object(pve, "current_node", mock.AsyncMock(return_value=None)), \
                mock.patch.object(pve, "delete_snapshot", deleter):
            go(pm._delete_snapshot(FakeDB(), run, "system"))
        self.assertTrue(run.snapshot.get("deleted_at"))
        deleter.assert_not_called()

    def test_locked_guest_is_retried_later(self):
        run = run_with(delete_upid=UPID, delete_started_at=pm._zulu(datetime.utcnow()))
        with mock.patch.object(pve, "task_status", mock.AsyncMock(
                return_value={"done": True, "ok": False, "exitstatus": "VM is locked (backup)"})), \
                mock.patch.object(pve, "snapshot_names", mock.AsyncMock(return_value=[run.snapshot["name"]])):
            go(pm._confirm_delete(FakeDB([run]), run, datetime.utcnow()))
        snap = run.snapshot
        self.assertNotIn("deleted_at", snap)
        self.assertNotIn("delete_upid", snap)
        self.assertIn("locked", snap["delete_error"])
        self.assertEqual(snap["delete_attempts"], 1)
        self.assertTrue(snap["skip_check"])
        self.assertGreater(datetime.fromisoformat(snap["delete_after"].rstrip("Z")), datetime.utcnow())

    def test_finished_task_and_gone_snapshot_is_deleted(self):
        run = run_with(delete_upid=UPID, delete_started_at=pm._zulu(datetime.utcnow()))
        with mock.patch.object(pve, "task_status", mock.AsyncMock(
                return_value={"done": True, "ok": True, "exitstatus": "OK"})), \
                mock.patch.object(pve, "snapshot_names", mock.AsyncMock(return_value=[])):
            go(pm._confirm_delete(FakeDB([run]), run, datetime.utcnow()))
        self.assertTrue(run.snapshot["deleted_at"])
        self.assertTrue(run.snapshot["delete_verified"])

    def test_running_task_is_awaited(self):
        run = run_with(delete_upid=UPID, delete_started_at=pm._zulu(datetime.utcnow()))
        with mock.patch.object(pve, "task_status", mock.AsyncMock(
                return_value={"done": False, "ok": False, "exitstatus": ""})):
            go(pm._confirm_delete(FakeDB([run]), run, datetime.utcnow()))
        self.assertEqual(run.snapshot["delete_upid"], UPID)
        self.assertNotIn("deleted_at", run.snapshot)

    def test_rollback_refused_while_deleting(self):
        run = run_with(status="failed", delete_upid=UPID)
        with self.assertRaises(ValueError):
            go(pm._rollback(FakeDB([run]), run, "admin"))


class BulkDeleteTests(unittest.TestCase):
    def test_several_runs_are_queued(self):
        a, b = run_with(), run_with()
        b.id = 8
        c = run_with(status="installing")
        c.id = 9
        out = go(pm.delete_snapshots(FakeDB([a, b, c]), [7, 8, 9, 10], "admin", force=True))
        by_id = {r["run_id"]: r for r in out}
        self.assertTrue(by_id[7]["ok"] and by_id[8]["ok"])
        self.assertFalse(by_id[9]["ok"])              # Lauf noch aktiv
        self.assertFalse(by_id[10]["ok"])             # unbekannt
        for r in (a, b):
            self.assertTrue(r.snapshot["skip_check"])
            self.assertFalse(r.snapshot["keep"])
            self.assertEqual(r.snapshot["delete_requested_by"], "admin")

    def test_without_force_systems_are_checked_first(self):
        run = run_with(keep=True)
        go(pm.delete_snapshots(FakeDB([run]), [7], "admin"))
        self.assertFalse(run.snapshot["skip_check"])
        self.assertFalse(run.snapshot["keep"])


class GuestBulkDeleteTests(unittest.TestCase):
    def test_snapshots_are_deleted_one_after_another(self):
        order = []

        async def delete(host, node, gtype, vmid, name):
            order.append(("delete", name))
            if name == "kaputt":
                raise pve.PveError("snapshot 'kaputt' does not exist")
            return UPID

        async def status(host, node, upid):
            order.append(("wait", None))
            return {"done": True, "ok": True, "exitstatus": "OK"}

        async def scenario():
            with mock.patch.object(pvemanage, "snapshot_delete", delete), \
                    mock.patch.object(pve, "task_status", status), \
                    mock.patch("app.patchmgmt.mark_deleted_by_name", mock.AsyncMock()), \
                    mock.patch("app.database.async_session") as sess, \
                    mock.patch("app.journal.write", mock.AsyncMock()):
                sess.return_value.__aenter__ = mock.AsyncMock(return_value=FakeDB())
                sess.return_value.__aexit__ = mock.AsyncMock(return_value=False)
                job = pvemanage.start_snapshot_bulk_delete(HOST, "pve1", "qemu", 101, ["a1", "kaputt", "b2"], "admin")
                with self.assertRaises(pve.PveError):     # zweiter Auftrag fuer denselben Gast
                    pvemanage.start_snapshot_bulk_delete(HOST, "pve1", "qemu", 101, ["c3"], "admin")
                for _ in range(50):
                    await asyncio.sleep(0)
                    if pvemanage.snapshot_job(job["id"])["status"] == "done":
                        break
                return pvemanage.snapshot_job(job["id"])

        job = go(scenario())
        self.assertEqual(job["status"], "done")
        self.assertEqual((job["done"], job["failed"], job["total"]), (2, 1, 3))
        self.assertEqual(order, [("delete", "a1"), ("wait", None), ("delete", "kaputt"),
                                 ("delete", "b2"), ("wait", None)])

    def test_bad_names_are_refused(self):
        with self.assertRaises(pve.PveError):
            pvemanage.start_snapshot_bulk_delete(HOST, "pve1", "qemu", 101, ["../x"], "admin")
        with self.assertRaises(pve.PveError):
            pvemanage.start_snapshot_bulk_delete(HOST, "pve1", "qemu", 101, [], "admin")


if __name__ == "__main__":
    unittest.main()
