# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.26.17.00.00
# Beschreibung: RIMPERIO - Tests: Container-Updates, altes Image nur mit den
#               Daten von vorher zurueck (echte Datenbank)
# ==============================================================================
import json
from datetime import datetime

from sqlalchemy import select

from base import MdmCase

NEW, OLD = "0.73.0", "0.72.0"


class TestContainerBackup(MdmCase):
    async def _agent(self, db, version):
        from app.models import Agent
        agent = Agent(hostname=f"docker-{version}", ip_address="10.0.0.9", platform="linux", agent_uid=f"uid-{version}",
                      agent_version=version)
        db.add(agent)
        await db.flush()
        return agent

    async def _run(self, version, *, data=None, decided_by=""):
        """Ein Lauf mit einem Container, kurz vor der Installation. Gibt Lauf und Auftrag zurueck."""
        from app import patchmgmt as pm
        from app.models import PatchItem
        async with self.session() as db:
            agent = await self._agent(db, version)
            item = PatchItem(agent_id=agent.id, kind="docker", key="vaultwarden", platform="docker", status="approved",
                             title="vaultwarden", version_from="1.37.5", version_to="1.38.0", tier="critical",
                             urgency="soon", data=data or {}, decided_by=decided_by)
            db.add(item)
            await db.flush()
            settings = pm.effective_settings(None)
            settings["snapshot"]["enabled"] = settings["verify"]["enabled"] = False
            run = await pm.start_run(db, agent, [item], settings, None, "manual", "chef")
            for _ in range(2):                              # Sicherung aus, Gesundheitsbild anfordern
                await pm.advance(db, run)
            await self._answer(db, run.commands["baseline"], {})
            await pm.advance(db, run)
            await db.commit()
            return run.id, item.id, json.loads((await self._cmd(db, run.commands["docker"])).command)

    async def _cmd(self, db, cid):
        from app.models import Command
        return await db.get(Command, cid)

    async def _answer(self, db, cid, result):
        cmd = await self._cmd(db, cid)
        cmd.status, cmd.stdout, cmd.finished_at = "done", json.dumps(result), datetime.utcnow()
        await db.flush()

    async def _result(self, run_id, item_id, **outcome):
        """Der Agent antwortet; der Lauf geht bis zum Ende."""
        from app import patchmgmt as pm
        from app.models import Command, Notification, PatchItem, PatchRun
        async with self.session() as db:
            run = await db.get(PatchRun, run_id)
            await self._answer(db, run.commands["docker"], {"results": [{"name": "vaultwarden", **outcome}]})
            for _ in range(2):
                await pm.advance(db, run)
            await db.commit()
            released = [json.loads(c.command) for c in (await db.execute(select(Command).where(
                Command.kind == "docker_release"))).scalars()]
            notes = [(n.level, n.title + " " + n.body) for n in (await db.execute(select(Notification))).scalars()]
            return run, await db.get(PatchItem, item_id), released, notes

    async def test_only_capable_agents_roll_back(self):
        _, _, payload = await self._run(OLD)
        self.assertIs(payload["rollback"], False)
        _, _, payload = await self._run(NEW)
        self.assertIs(payload["rollback"], True)
        self.assertEqual((payload["backup_max_mb"], payload["no_backup_ok"], payload["managed"]), (2048, [], True))

    async def test_success_releases_backup(self):
        run_id, item_id, _ = await self._run(NEW)
        run, item, released, _ = await self._result(run_id, item_id, status="updated", backup="vaultwarden/1")
        self.assertEqual((run.status, item.status), ("succeeded", "installed"))
        self.assertEqual(released, [{"backups": ["vaultwarden/1"], "days": 3}])

    async def test_failure_keeps_backup_and_alarms(self):
        run_id, item_id, _ = await self._run(NEW)
        run, item, released, notes = await self._result(run_id, item_id, status="unclear", backup="vaultwarden/1",
                                                        message="Healthcheck nach 900 s noch nicht grün")
        self.assertEqual((run.status, item.status, released), ("failed", "failed", []))
        self.assertTrue(any(level == "critical" and "Healthcheck nach 900 s" in text for level, text in notes), notes)

    async def test_no_backup_needs_approval_first(self):
        from app import patchmgmt as pm
        from app.models import PatchItem
        run_id, item_id, _ = await self._run(NEW, decided_by="chef")
        run, item, _, notes = await self._result(run_id, item_id, status="needs_approval", message="5000 MB Daten")
        self.assertEqual((run.status, item.status, item.decided_by), ("succeeded", "needs_approval", ""))
        self.assertIn("5000 MB Daten", item.reason)
        self.assertTrue(any("Freigabe" in text for _, text in notes), notes)
        async with self.session() as db:
            # Neu einstufen und ein weiterer Scan aendern daran nichts.
            item = await db.get(PatchItem, item_id)
            pm.decide_status(item, {**pm.effective_settings(None), "ai": {"mode": "off"}}, datetime.utcnow())
            self.assertEqual(item.status, "needs_approval")
            await pm._upsert(db, await db.get(pm.Agent, item.agent_id), "docker", "vaultwarden",
                             {"version_to": "1.38.0", "data": {}}, {("docker", "vaultwarden"): item}, datetime.utcnow())
            self.assertIn("no_backup", item.data)
            await pm._upsert(db, await db.get(pm.Agent, item.agent_id), "docker", "vaultwarden",
                             {"version_to": "1.39.0", "data": {}}, {("docker", "vaultwarden"): item}, datetime.utcnow())
            self.assertNotIn("no_backup", item.data)

    async def test_approval_is_passed_on(self):
        _, _, payload = await self._run(NEW, data={"no_backup": "zu groß"}, decided_by="chef")
        self.assertEqual(payload["no_backup_ok"], ["vaultwarden"])

    async def _migration(self, version, path="minor"):
        from app import dbmigrate
        from app.models import DbMigration
        db = self.session()
        agent = await self._agent(db, version)
        m = DbMigration(agent_id=agent.id, container="pg", engine="postgres", image="postgres:16", status="approved",
                        plan={"path": path, "backup_path": "/bk"}, report={}, commands={}, log=[], created_by="chef")
        db.add(m)
        await db.flush()
        await dbmigrate._start_execution(db, m, agent)
        return db, agent, m

    async def test_db_update_is_not_backed_up_twice(self):
        from app import dbmigrate
        db, agent, m = await self._migration(NEW)
        self.assertEqual((m.status, set(m.commands)), ("updating", {"update"}))
        payload = json.loads((await self._cmd(db, m.commands["update"])).command)
        self.assertEqual((payload["rollback"], payload["backup_max_mb"]), (True, -1))
        # Daten nicht sicherbar: dann doch der Abzug, und kein Zurueck.
        await self._answer(db, m.commands["update"], {"results": [{"name": "pg", "status": "needs_approval", "message": "NAS"}]})
        await dbmigrate.advance(db, m)
        self.assertEqual(m.status, "final_backup")
        cmd = await self._cmd(db, m.commands["final_backup"])
        cmd.status, cmd.stdout = "done", "@@DUMP=/bk/final.sql\n@@DUMPSIZE=5\n"
        await dbmigrate.advance(db, m)
        self.assertEqual(m.status, "updating")
        self.assertIs(json.loads((await self._cmd(db, m.commands["update"])).command)["rollback"], False)
        await self._answer(db, m.commands["update"], {"results": [
            {"name": "pg", "status": "failed", "message": "unhealthy", "backup": "pg/1"}]})
        await dbmigrate.advance(db, m)
        self.assertEqual(m.status, "failed")
        self.assertIn("nichts automatisch zurückgesetzt", m.error)
        self.assertIn("/bk/final.sql", m.error)
        await db.close()

    async def test_db_update_with_old_agent(self):
        from app import dbmigrate
        db, agent, m = await self._migration(OLD)
        self.assertEqual(m.status, "final_backup")
        await dbmigrate._queue_docker_update(db, m, agent)
        payload = json.loads((await self._cmd(db, m.commands["update"])).command)
        self.assertEqual((payload["rollback"], payload["cleanup"]), (False, False))
        await db.close()
