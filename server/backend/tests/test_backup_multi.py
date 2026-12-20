# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: ein Geraet auf mehrere Orte sichern (ein Auftrag
#               je System mit mehreren Orten, je Ort ein Lauf, Aufbewahrung je Ort,
#               Zusammenfuehren, gemeinsame Abfrage je Geraet, alle vor dem Update)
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


class CreateTest(unittest.TestCase):
    """POST /api/backups/jobs: ein Auftrag je System, mit beliebig vielen Orten."""

    def _create(self, data, kept=None):
        from app.routes import backupjobs as rt
        added = []

        class DB:
            def add(self, obj):
                obj.id = 5
                added.append(obj)

            async def commit(self):
                pass

            async def refresh(self, obj):
                pass

            async def get(self, model, pk):
                return SimpleNamespace(id=pk, name="vorhanden", target_id=1, target_ids=[1, 4])

        async def apply(db, j, data, new=False):
            j.name, j.kind = data.name, data.kind
            bj.set_targets(j, rt._wanted_targets(data))

        async def out(db, jobs):
            return [{"name": j.name, "target_ids": bj.job_target_ids(j), "target_id": j.target_id} for j in jobs]
        with mock.patch.object(rt, "_validate_job", mock.AsyncMock()) as val, \
                mock.patch.object(rt, "_apply_job", apply), mock.patch.object(rt, "_jobs_out", out), \
                mock.patch.object(rt.bj, "merge_duplicates", mock.AsyncMock(return_value=kept or [])), \
                mock.patch.object(rt.journal, "fire"):
            res = asyncio.run(rt.create_job(data, db=DB(), user=SimpleNamespace(username="admin")))
        return res, added, val

    def test_ein_auftrag_mehrere_orte(self):
        from app.routes import backupjobs as rt
        data = rt.JobIn(name="FRITZ!Box", kind="fritz_config", source={"fritz_id": 7}, target_ids=[1, 2, 3, 2])
        res, added, val = self._create(data)
        self.assertEqual(len(added), 1)
        self.assertEqual(res, {"name": "FRITZ!Box", "target_ids": [1, 2, 3], "target_id": 1})
        self.assertEqual(val.await_count, 1)

    def test_ein_ort_wie_bisher(self):
        from app.routes import backupjobs as rt
        data = rt.JobIn(name="Box", kind="fritz_config", source={"fritz_id": 7}, target_id=4)
        res, _, _ = self._create(data)
        self.assertEqual(res, {"name": "Box", "target_ids": [4], "target_id": 4})

    def test_gleicher_auftrag_bekommt_den_ort_dazu(self):
        from app.routes import backupjobs as rt
        data = rt.JobIn(name="Box → S3", kind="fritz_config", source={"fritz_id": 7}, target_id=4)
        res, _, _ = self._create(data, kept=[2])
        self.assertTrue(res["merged"])
        self.assertEqual(res["name"], "vorhanden")


class WantedTargetsTest(unittest.TestCase):
    """Welche Orte ein Auftrag nach dem Speichern hat - auch mit älteren Apps (nur target_id)."""

    def setUp(self):
        from app.routes import backupjobs as rt
        self.rt = rt
        self.job = SimpleNamespace(target_id=1, target_ids=[1, 2, 3])

    def data(self, **kw):
        return self.rt.JobIn(name="Box", kind="fritz_config", source={"fritz_id": 7}, **kw)

    def test_neue_liste(self):
        self.assertEqual(self.rt._wanted_targets(self.data(target_ids=[3, 1]), self.job), [3, 1])

    def test_alte_app_aendert_nichts_an_den_orten(self):
        self.assertEqual(self.rt._wanted_targets(self.data(target_id=1), self.job), [1, 2, 3])

    def test_alte_app_tauscht_den_ersten_ort(self):
        self.assertEqual(self.rt._wanted_targets(self.data(target_id=9), self.job), [9, 2, 3])

    def test_hyper_backup_ohne_ort(self):
        d = self.rt.JobIn(name="HB", kind="nas_task", source={"nas_id": 1, "task_id": 2}, target_ids=[1])
        self.assertEqual(self.rt._wanted_targets(d), [])

    def test_alter_auftrag_nur_target_id(self):
        self.assertEqual(bj.job_target_ids(SimpleNamespace(target_id=4, target_ids=None)), [4])
        self.assertEqual(bj.job_target_ids(SimpleNamespace(target_id=None, target_ids=[])), [])


def target(tid, kind="smb", part=False):
    opts = {"part_mb": 64} if part else {}
    return SimpleNamespace(id=tid, name=f"Ort{tid}", kind="hidrive" if part else kind, enabled=True, options=opts,
                           last_error=None, last_ok_at=None, host="", port=None, share="s", path="p")


def brun(rid, tid, status="running"):
    return SimpleNamespace(id=rid, batch_id=1, target_id=tid, status=status, log=[], detail={}, error=None,
                           command_id=None)


class DeliverAllTest(unittest.TestCase):
    """Einmal holen, an jedem Ort ablegen - ein Ort-Fehler stoppt die anderen nicht."""

    def go(self, targets, fail=()):
        import tempfile
        from pathlib import Path
        tmpdir = Path(tempfile.mkdtemp())
        tmp = tmpdir / "datei.rimpbak"
        tmp.write_bytes(b"daten")
        runs = [brun(10 + i, t.id) for i, t in enumerate(targets)]
        by_id = {t.id: t for t in targets}
        seen = []

        class DB:
            async def get(self, model, pk):
                return by_id.get(pk)

            async def commit(self):
                pass

        async def deliver(db, job, run, t, path, name, plain, content, now):
            seen.append((t.id, now, path.read_bytes()))
            if t.id in fail:
                raise OSError("Ort nicht erreichbar")
            run.location = f"{t.name}/{name}"
        jb = SimpleNamespace(id=1, name="Box", target_ids=[t.id for t in targets], target_id=targets[0].id)
        with mock.patch.object(bj, "_deliver", deliver), mock.patch.object(bj, "WORK_DIR", tmpdir):
            try:
                asyncio.run(bj._deliver_all(DB(), jb, runs[0], runs, tmp, "datei.rimpbak", 5, "x", now=True))
                err = None
            except bj.BackupError as exc:
                err = exc
        return runs, seen, err

    def test_alle_orte_bekommen_dieselbe_datei(self):
        runs, seen, err = self.go([target(1), target(2), target(3)])
        self.assertIsNone(err)
        self.assertEqual([s[0] for s in seen], [1, 2, 3])
        self.assertTrue(all(s[2] == b"daten" for s in seen))
        self.assertEqual([r.status for r in runs], ["running"] * 3)

    def test_ein_ort_scheitert(self):
        runs, _, err = self.go([target(1), target(2)], fail=(1,))
        self.assertIsNone(err)
        self.assertEqual(runs[0].status, "error")
        self.assertIn("nicht erreichbar", runs[0].error)
        self.assertEqual(runs[1].status, "running")

    def test_alle_scheitern(self):
        _, _, err = self.go([target(1), target(2)], fail=(1, 2))
        self.assertIsInstance(err, bj.BackupError)

    def test_teil_uebertragung_zuletzt_und_im_hintergrund(self):
        _, seen, _ = self.go([target(1, part=True), target(2)])
        self.assertEqual([(s[0], s[1]) for s in seen], [(2, True), (1, False)])

    def test_protokoll_und_quelle_fuer_alle(self):
        import tempfile
        from pathlib import Path
        lead, other = brun(10, 1), brun(11, 2)
        lead.log = [{"at": "x", "text": "Konfiguration geholt"}]
        lead.detail = {"fritz_id": 7, "staged": "/x"}
        bj._share(lead, [lead, other])
        self.assertEqual(other.log[0]["text"], "Konfiguration geholt")
        self.assertEqual(other.detail, {"fritz_id": 7})
        self.assertIsNotNone(Path(tempfile.gettempdir()))


class BatchStatusTest(unittest.TestCase):
    def test_stand(self):
        s = lambda *st: bj.batch_status([SimpleNamespace(status=x) for x in st])   # noqa: E731
        self.assertEqual(s("done", "done"), "done")
        self.assertEqual(s("done", "error"), "error")
        self.assertEqual(s("done", "paused"), "paused")
        self.assertEqual(s("done", "waiting"), "running")


class RetentionPerTargetTest(unittest.TestCase):
    """Die Aufbewahrung gilt je Ort - die neueste Sicherung je Ort bleibt immer."""

    def test_je_ort(self):
        from datetime import datetime, timedelta
        now = datetime.utcnow()
        rows = []
        for i in range(4):
            for tid in (1, 2):
                rows.append(SimpleNamespace(id=len(rows) + 1, target_id=tid, detail={}, status="done",
                                            started_at=now - timedelta(days=i), size_bytes=10, file_name="f",
                                            location="x"))

        class DB:
            async def execute(self, q):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))
        jb = SimpleNamespace(id=1, keep_last=2, keep_days=0, retention={}, schedule={})
        plan = asyncio.run(bj.retention_plan(DB(), jb))
        kept = sorted((r["target_id"], r["id"]) for r in plan["keep"])
        self.assertEqual(kept, [(1, 1), (1, 3), (2, 2), (2, 4)])
        self.assertEqual(len(plan["delete"]), 4)
        only = asyncio.run(bj.retention_plan(DB(), jb, target_id=2))
        self.assertEqual({r["target_id"] for r in only["keep"] + only["delete"]}, {2})


class MergeKeyTest(unittest.TestCase):
    """Welche Aufträge dasselbe System sichern und welche verlustfrei zusammengehen."""

    def jb(self, **kw):
        base = dict(id=1, tenant_id=None, kind="fritz_config", source={"fritz_id": 7}, encrypt=True,
                    key_secret_id=None, schedule={"type": "daily", "time": "02:30", "days": [6]}, keep_last=14,
                    keep_days=0, retention={}, max_age_hours=0, enabled=True, target_id=1, target_ids=[1])
        base.update(kw)
        return SimpleNamespace(**base)

    def test_gleiches_system(self):
        self.assertEqual(bj.system_key(self.jb()), bj.system_key(self.jb(target_id=2)))
        self.assertNotEqual(bj.system_key(self.jb()), bj.system_key(self.jb(source={"fritz_id": 8})))
        self.assertNotEqual(bj.system_key(self.jb()), bj.system_key(self.jb(tenant_id=3)))
        self.assertIsNone(bj.system_key(self.jb(kind="nas_task", source={"nas_id": 1, "task_id": 2})))

    def test_wochentage_zaehlen_nur_woechentlich(self):
        self.assertEqual(bj.settings_key(self.jb()), bj.settings_key(self.jb(schedule={"type": "daily", "time": "02:30"})))

    def test_andere_einstellung_nicht_automatisch(self):
        self.assertNotEqual(bj.settings_key(self.jb()), bj.settings_key(self.jb(keep_last=7)))
        self.assertNotEqual(bj.settings_key(self.jb()), bj.settings_key(self.jb(schedule={"type": "daily", "time": "03:00"})))

    def test_name_ohne_ort(self):
        self.assertEqual(bj.base_name("Eltern → Rimperio"), "Eltern")
        self.assertEqual(bj.base_name("FRITZ!Box – Konfiguration → HiDrive"), "FRITZ!Box – Konfiguration")
        self.assertEqual(bj.base_name("Eltern"), "Eltern")


class PublicJobTest(unittest.TestCase):
    def test_orte_mit_letztem_lauf(self):
        from datetime import datetime
        jb = SimpleNamespace(id=1, name="Box", kind="fritz_config", source={"fritz_id": 7}, tenant_id=None,
                             target_id=1, target_ids=[1, 2], encrypt=True, key_secret_id=None, schedule={},
                             keep_last=14, keep_days=0, retention={}, max_age_hours=0, enabled=True, note="",
                             last_run_at=None, last_ok_at=None, last_status="", next_run_at=None, created_by="",
                             created_at=datetime.utcnow())
        r = SimpleNamespace(id=9, status="done", started_at=datetime.utcnow(), size_bytes=5, error=None, detail={})
        out = bj.public_job(jb, [target(1), target(2)], target_runs={1: r})
        self.assertEqual(out["target_ids"], [1, 2])
        self.assertEqual([t["name"] for t in out["targets"]], ["Ort1", "Ort2"])
        self.assertEqual(out["targets"][0]["last_run"]["status"], "done")
        self.assertIsNone(out["targets"][1]["last_run"])
        self.assertEqual(out["target"]["id"], 1)


if __name__ == "__main__":
    unittest.main()
