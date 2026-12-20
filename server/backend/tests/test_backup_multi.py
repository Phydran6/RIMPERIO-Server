# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: ein Geraet auf mehrere Orte sichern (mehrere
#               Auftraege, gemeinsame Abfrage je Geraet, alle vor dem Update)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from app import backupjobs as bj


def job(kind="fritz_config", **src):
    return SimpleNamespace(id=1, name="Box", kind=kind, source=src or {"fritz_id": 7}, target_id=1, enabled=True)


def run(trigger="schedule"):
    return SimpleNamespace(id=1, trigger=trigger, log=[], detail={})


class SourceKeyTest(unittest.TestCase):
    def test_geraete(self):
        self.assertEqual(bj.source_key(job()), "fritz:7")
        self.assertEqual(bj.source_key(job("nas_config", nas_id=3)), "nas:3")
        self.assertIsNone(bj.source_key(job("files", agent_uid="x")))
        self.assertIsNone(bj.source_key(job("rimperio")))


class SharedFetchTest(unittest.TestCase):
    def setUp(self):
        bj._source_cache.clear()
        bj._source_locks.clear()

    def test_zeitplan_fragt_das_geraet_nur_einmal(self):
        calls = []

        async def fetch():
            calls.append(1)
            await asyncio.sleep(0.05)
            return b"export"

        async def go():
            runs = [run(), run(), run()]
            out = await asyncio.gather(*(bj._from_source(job(), r, fetch) for r in runs))
            return out, runs
        out, runs = asyncio.run(go())
        self.assertEqual(out, [b"export"] * 3)
        self.assertEqual(len(calls), 1)
        self.assertIn("übernommen", runs[1].log[-1]["text"])

    def test_jetzt_sichern_holt_frisch(self):
        calls = []

        async def fetch():
            calls.append(1)
            return b"neu"
        asyncio.run(bj._from_source(job(), run(), fetch))
        asyncio.run(bj._from_source(job(), run("manual"), fetch))
        self.assertEqual(len(calls), 2)

    def test_andere_box_eigene_abfrage(self):
        calls = []

        async def fetch():
            calls.append(1)
            return b"x"
        asyncio.run(bj._from_source(job(), run(), fetch))
        asyncio.run(bj._from_source(job(fritz_id=8), run(), fetch))
        self.assertEqual(len(calls), 2)

    def test_alte_abfrage_verfaellt(self):
        from datetime import datetime, timedelta
        bj._source_cache["fritz:7"] = (datetime.utcnow() - timedelta(seconds=bj.SOURCE_REUSE_SECONDS + 5), b"alt")

        async def fetch():
            return b"neu"
        self.assertEqual(asyncio.run(bj._from_source(job(), run(), fetch)), b"neu")


class BeforeUpdateTest(unittest.TestCase):
    """Vor dem FRITZ!OS-Update laufen alle Auftraege der Box, einer muss klappen."""

    def go(self, outcomes):
        jobs = [SimpleNamespace(id=i, name=f"Box → Ort{i}", kind="fritz_config", source={"fritz_id": 7},
                                target_id=i, enabled=True) for i in range(1, len(outcomes) + 1)]
        jobs.append(SimpleNamespace(id=99, name="andere Box", kind="fritz_config", source={"fritz_id": 8},
                                    target_id=1, enabled=True))
        runs = {}
        started = []

        async def start(job_id, actor, trigger="manual"):
            started.append(job_id)
            status, loc = outcomes[job_id - 1]
            runs[job_id] = SimpleNamespace(status=status, location=loc, error="kaputt" if status == "error" else None)
            return job_id

        class DB:
            async def execute(self, q):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: jobs))

            async def get(self, model, rid):
                return runs[rid]

            async def refresh(self, obj):
                pass
        with mock.patch.object(bj, "start", start):
            try:
                res = asyncio.run(bj.run_fritz_config_before_update(DB(), SimpleNamespace(id=7)))
            except bj.BackupError as exc:
                res = exc
        return res, started

    def test_alle_ziele(self):
        res, started = self.go([("done", "NAS: a"), ("done", "HiDrive: b")])
        self.assertEqual(started, [1, 2])
        self.assertIn("NAS: a", res)
        self.assertIn("HiDrive: b", res)

    def test_einer_reicht(self):
        res, _ = self.go([("error", None), ("done", "HiDrive: b")])
        self.assertIn("HiDrive: b", res)
        self.assertIn("nicht überall", res)

    def test_keiner_klappt(self):
        res, _ = self.go([("error", None), ("paused", None)])
        self.assertIsInstance(res, bj.BackupError)
        self.assertIn("nächsten Fenster", str(res))


class CreateManyTest(unittest.TestCase):
    """POST /api/backups/jobs mit target_ids: ein Auftrag je Ort."""

    def test_ein_auftrag_je_ort(self):
        from app.routes import backupjobs as rt
        added = []

        class DB:
            async def get(self, model, pk):
                return SimpleNamespace(id=pk, name={1: "NAS", 2: "HiDrive", 3: "S3"}[pk])

            def add(self, obj):
                added.append(obj)

            async def commit(self):
                pass

            async def refresh(self, obj):
                pass

        async def apply(db, j, data, new=False):
            j.name, j.target_id, j.kind = data.name, data.target_id, data.kind

        async def out(db, jobs):
            return [{"name": j.name, "target_id": j.target_id} for j in jobs]
        data = rt.JobIn(name="FRITZ!Box", kind="fritz_config", source={"fritz_id": 7}, target_ids=[1, 2, 3, 2])
        with mock.patch.object(rt, "_validate_job", mock.AsyncMock()) as val, \
                mock.patch.object(rt, "_apply_job", apply), mock.patch.object(rt, "_jobs_out", out), \
                mock.patch.object(rt.journal, "fire"):
            res = asyncio.run(rt.create_job(data, db=DB(), user=SimpleNamespace(username="admin")))
        self.assertEqual([r["name"] for r in res], ["FRITZ!Box → NAS", "FRITZ!Box → HiDrive", "FRITZ!Box → S3"])
        self.assertEqual([r["target_id"] for r in res], [1, 2, 3])
        self.assertEqual(val.await_count, 3)

    def test_ein_ort_wie_bisher(self):
        from app.routes import backupjobs as rt

        class DB:
            def add(self, obj):
                pass

            async def commit(self):
                pass

            async def refresh(self, obj):
                pass

        async def apply(db, j, data, new=False):
            j.name, j.target_id, j.kind = data.name, data.target_id, data.kind

        async def out(db, jobs):
            return [{"name": j.name, "target_id": j.target_id} for j in jobs]
        data = rt.JobIn(name="Box", kind="fritz_config", source={"fritz_id": 7}, target_id=4)
        with mock.patch.object(rt, "_validate_job", mock.AsyncMock()), mock.patch.object(rt, "_apply_job", apply), \
                mock.patch.object(rt, "_jobs_out", out), mock.patch.object(rt.journal, "fire"):
            res = asyncio.run(rt.create_job(data, db=DB(), user=SimpleNamespace(username="admin")))
        self.assertEqual(res, {"name": "Box", "target_id": 4})


if __name__ == "__main__":
    unittest.main()
