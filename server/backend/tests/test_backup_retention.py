# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Aufbewahrung von Sicherungen (Generationen,
#               Hoechstalter, Speichergrenze, freier Platz) ohne Datenbank
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from app import retention

NOW = datetime(2026, 12, 20, 12, 0, 0)
GB = 1024 ** 3


def daily(days: int, size: float = GB) -> list:
    """Eine Sicherung je Tag um 02:30 UTC, die neueste heute."""
    base = NOW.replace(hour=2, minute=30)
    return [{"id": i, "at": base - timedelta(days=i), "size": size} for i in range(days)]


def ids(entries: list) -> list:
    return [e["id"] for e in entries]


class Generations(unittest.TestCase):
    def test_simple_keep_last(self):
        res = retention.plan(daily(20), {"keep_last": 14}, now=NOW)
        self.assertEqual(ids(res["keep"]), list(range(14)))
        self.assertEqual(len(res["delete"]), 6)

    def test_smart_year_of_dailies(self):
        res = retention.plan(daily(400), retention.SMART_DEFAULT, now=NOW)
        kept = res["keep"]
        # 7 Tage + 4 Wochen + 12 Monate, ueberlappend - weit unter 400.
        self.assertLessEqual(len(kept), 3 + 7 + 4 + 12)
        self.assertGreaterEqual(len(kept), 18)
        self.assertEqual(ids(kept)[:7], list(range(7)))
        oldest = min(e["at"] for e in kept)
        self.assertLess(oldest, NOW - timedelta(days=300))       # ein Jahr Rueckblick
        self.assertEqual(len(kept) + len(res["delete"]), 400)

    def test_newest_per_period(self):
        # Zwei Sicherungen am selben Tag: die spaetere bleibt fuer "Tag".
        items = [{"id": "a", "at": NOW - timedelta(hours=1), "size": 1},
                 {"id": "b", "at": NOW - timedelta(hours=3), "size": 1},
                 {"id": "c", "at": NOW - timedelta(days=1), "size": 1}]
        res = retention.plan(items, {"daily": 2}, now=NOW)
        self.assertEqual(ids(res["keep"]), ["a", "c"])
        self.assertEqual(ids(res["delete"]), ["b"])

    def test_keep_days(self):
        res = retention.plan(daily(30), {"keep_last": 1, "keep_days": 10}, now=NOW)
        self.assertEqual(len(res["keep"]), 10)


class HardLimits(unittest.TestCase):
    def test_max_days_beats_generations(self):
        res = retention.plan(daily(400), {**retention.SMART_DEFAULT, "max_days": 90}, now=NOW)
        self.assertTrue(all(e["at"] >= NOW - timedelta(days=90) for e in res["keep"]))
        self.assertTrue(any("älter als 90 Tage" in e["reasons"][0] for e in res["delete"]))

    def test_newest_survives_everything(self):
        # Auftrag laeuft seit einem halben Jahr nicht mehr: die letzte Sicherung bleibt.
        items = [{"id": i, "at": NOW - timedelta(days=180 + i), "size": 50 * GB} for i in range(5)]
        res = retention.plan(items, {"keep_last": 3, "max_days": 30, "max_gb": 10}, now=NOW)
        self.assertEqual(ids(res["keep"]), [0])

    def test_size_cap(self):
        res = retention.plan(daily(20, size=2 * GB), {"keep_last": 20, "max_gb": 9}, now=NOW)
        self.assertEqual(ids(res["keep"]), [0, 1, 2, 3])
        self.assertLessEqual(res["keep_bytes"], 9 * GB)

    def test_min_free(self):
        items = daily(10, size=10 * GB)
        # 1000 GB Platte, 50 GB frei, 10 % verlangt: 50 GB muessen weg -> die 5 aeltesten.
        res = retention.plan(items, {"keep_last": 10, "min_free_pct": 10}, now=NOW,
                             free_bytes=50 * GB, total_bytes=1000 * GB)
        self.assertEqual(ids(res["keep"]), [0, 1, 2, 3, 4])

    def test_empty(self):
        res = retention.plan([], retention.SMART_DEFAULT, now=NOW)
        self.assertEqual(res["keep"], [])
        self.assertEqual(res["delete"], [])


class Policy(unittest.TestCase):
    def test_clean_clamps_and_drops(self):
        pol = retention.clean({"daily": -3, "weekly": "4", "monthly": 9999, "max_gb": "1.5", "foo": 1})
        self.assertEqual(pol["daily"], 0)
        self.assertEqual(pol["weekly"], 4)
        self.assertEqual(pol["monthly"], 240)
        self.assertEqual(pol["max_gb"], 1.5)
        self.assertNotIn("foo", pol)

    def test_rule_and_describe(self):
        self.assertFalse(retention.has_rule(retention.clean({})))
        self.assertTrue(retention.has_rule({"weekly": 2}))
        text = retention.describe(retention.clean({**retention.SMART_DEFAULT, "max_gb": 50}))
        self.assertIn("7 Tage", text)
        self.assertIn("12 Monate", text)
        self.assertIn("max. 50 GB", text)
        self.assertEqual(retention.upper_bound(retention.SMART_DEFAULT), 26)

    def test_presets_valid(self):
        for p in retention.PRESETS:
            self.assertEqual(retention.clean(p["policy"]), retention.clean(retention.clean(p["policy"])))
            self.assertTrue(retention.has_rule(p["policy"]))


class LocalFiles(unittest.TestCase):
    def test_local_prune(self):
        from app import backup
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = backup.BACKUP_DIR
            backup.BACKUP_DIR = Path(tmp)
            try:
                for i in range(12):
                    stamp = (NOW - timedelta(days=i)).strftime("%Y%m%d-%H%M%S")
                    (Path(tmp) / f"rimperio-backup-{stamp}-abc{i:03d}.zip").write_bytes(b"x" * 10)
                (Path(tmp) / "andere-datei.zip").write_bytes(b"x")
                self.assertEqual(backup.prune_policy({"keep_last": 4}), 8)
                left = sorted(p.name for p in Path(tmp).glob("rimperio-backup-*.zip"))
                self.assertEqual(len(left), 4)
                self.assertIn(NOW.strftime("%Y%m%d"), left[-1])
                self.assertTrue((Path(tmp) / "andere-datei.zip").exists())
            finally:
                backup.BACKUP_DIR = old_dir

    def test_default_uses_env(self):
        from app import backup
        old = os.environ.get("RIMPERIO_KEEP_BACKUPS")
        os.environ["RIMPERIO_KEEP_BACKUPS"] = "7"
        try:
            pol = backup.default_retention()
            self.assertEqual(pol["keep_last"], 7)
            self.assertTrue(retention.is_smart(pol))
            self.assertEqual(pol["min_free_pct"], 10)
        finally:
            if old is None:
                os.environ.pop("RIMPERIO_KEEP_BACKUPS", None)
            else:
                os.environ["RIMPERIO_KEEP_BACKUPS"] = old


class JobApply(unittest.IsolatedAsyncioTestCase):
    """Wie ein Auftrag zu seiner Aufbewahrung kommt (routes/backupjobs._apply_job)."""

    def _data(self, **kw):
        from app.routes import backupjobs as rt
        return rt.JobIn(name="Box", kind="fritz_config", source={"fritz_id": 1}, target_id=2, encrypt=False, **kw)

    async def test_new_without_rule_gets_smart(self):
        from app.models import BackupJob
        from app.routes import backupjobs as rt
        job = BackupJob()
        await rt._apply_job(None, job, self._data(), new=True)
        self.assertEqual(job.retention["monthly"], 12)
        self.assertEqual(job.keep_last, retention.SMART_DEFAULT["keep_last"])

    async def test_old_app_keeps_simple(self):
        from app.models import BackupJob
        from app.routes import backupjobs as rt
        job = BackupJob()
        await rt._apply_job(None, job, self._data(keep_last=14, keep_days=0), new=True)
        self.assertEqual(job.keep_last, 14)
        self.assertFalse(retention.is_smart(job.retention or {}))

    async def test_update_without_retention_keeps_it(self):
        from app.models import BackupJob
        from app.routes import backupjobs as rt
        job = BackupJob(retention={"daily": 5, "weekly": 2, "max_gb": 20})
        await rt._apply_job(None, job, self._data(keep_last=4))
        self.assertEqual(job.retention, {"daily": 5, "weekly": 2, "max_gb": 20})
        self.assertEqual(job.keep_last, 4)

    async def test_update_with_retention(self):
        from app import backupjobs as bj
        from app.models import BackupJob
        from app.routes import backupjobs as rt
        job = BackupJob(retention={"daily": 5})
        await rt._apply_job(None, job, self._data(keep_last=2, retention={"weekly": 8, "max_days": 400, "x": 1}))
        pol = bj.policy_for(job)
        self.assertEqual((pol["daily"], pol["weekly"], pol["max_days"], pol["keep_last"]), (0, 8, 400, 2))
        self.assertNotIn("x", job.retention)


if __name__ == "__main__":
    unittest.main()
