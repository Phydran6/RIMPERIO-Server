# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Live zusehen: Handy-Sicherung, Aufträge an Rechner, Läufe aus der Datenbank, Mandanten
# ==============================================================================
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from test_app_backup import APP, WA, sha
from test_data_backup import DataCase, contacts
from test_media_backup import CAT, jpeg


class LiveCase(DataCase):
    async def asyncSetUp(self):
        from app import live
        await super().asyncSetUp()
        live.reset()

    async def look(self, path="", *, user="chef", status=200, tenant=None, **params):
        headers = {"Authorization": f"Bearer {self.tokens[user]}"}
        if tenant is not None:
            headers["X-Rimperio-Tenant"] = str(tenant)
        # Klemmt eine Quelle, fehlt sie sonst nur still.
        with self.assertNoLogs("rimperio.live", "WARNING"), self.assertNoLogs("rimperio.mdm", "ERROR"):
            out = await self.http.get(f"/api/live{path}", headers=headers, params=params)
        self.assertEqual(out.status_code, status, out.text[:500])
        return out.json()

    async def log(self, run_id, **more):
        return [x["text"] for x in (await self.look(f"/{run_id}", **more))["lines"]]

    async def tell(self, phone, **data):
        return await phone.call("POST", "live", json=data)


class TestPhone(LiveCase):
    async def test_whole_backup(self):
        phone, device_id = await self.mum(backup_media=True)
        await self.api("POST", f"/devices/{device_id}/backups/run")
        waiting = (await self.look(about=f"mdm:{device_id}"))["runs"]
        self.assertEqual([(r["state"], r["step"]) for r in waiting], [("waiting", "Wartet auf das Handy")])

        await phone.keep("contacts", contacts("Oma"), count=312)
        now = await self.look()
        self.assertEqual(now["running"], 1)                         # der wartende Befehl steht nicht noch daneben
        run = now["runs"][0]
        self.assertEqual((run["area"], run["state"], run["about"], run["step"]), ("phone", "running", [f"mdm:{device_id}"], "Kontakte"))

        await phone.raw("GET", "/marks")
        await phone.save(WA, APP, data=b"zip1")
        await self.call(phone, "GET", "/state")
        await self.shot(phone, CAT, jpeg())
        first = await self.look(f"/{run['id']}")
        text = [x["text"] for x in first["lines"]]
        for wanted in ("Kontakte: 312 Kontakte, neuer Stand", f"{CAT} (", "gesichert"):
            self.assertTrue(any(wanted in t for t in text), (wanted, text))
        self.assertNotIn("Oma", str(first))
        self.assertGreater(first["run"]["bytes"], len(jpeg()))
        self.assertTrue(first["reset"])
        self.assertEqual((await self.look(f"/{run['id']}", after=first["after"]))["lines"], [])

        await phone.raw("POST", "/report", json={"saved": 1, "media": 1, "failed": [{"package": "x.y", "name": "Spiel", "text": "zu groß"}], "error": ""})
        more = await self.look(f"/{run['id']}", after=first["after"])
        self.assertFalse(more["reset"])
        self.assertEqual([x["level"] for x in more["lines"]], ["warning", "success"])
        self.assertIn("1 App, 1 Datei neu", more["lines"][-1]["text"])
        self.assertEqual((more["run"]["state"], more["run"]["open"]), ("done", False))

    async def test_phone_tells_more_and_failure_ends_it(self):
        phone, device_id = await self.mum()
        out = await self.tell(phone, what="backup", step="App 3 von 80 wird geprüft: Spiel", done=2, total=80, lines=[{"text": "Es geht los"}])
        self.assertEqual(out.status_code, 200, out.text)
        run = (await self.look())["runs"][0]
        self.assertEqual((run["percent"], run["total"], run["step"]), (2, 80, "App 3 von 80 wird geprüft: Spiel"))
        self.assertIn("Es geht los", await self.log(run["id"]))
        self.assertEqual((await self.tell(phone, what="quatsch", step=5, done="x", total=-1, lines=["a", {"level": "böse", "text": "b\x00c"}])).status_code, 200)
        await phone.raw("POST", "/report", json={"saved": 0, "failed": [], "error": "Kein WLAN mehr"})
        run = (await self.look(f"/{run['id']}"))["run"]
        self.assertEqual((run["state"], run["step"]), ("error", "Kein WLAN mehr"))

    async def test_refused_app_shows_up(self):
        phone, device_id = await self.mum(backup_quota_gb=1)
        await phone.raw("GET", "/marks")
        await phone.raw("POST", "", 409, json={"package": WA, "name": "WhatsApp", "apks": [{"name": "base.apk", "size": 2 * 1024 ** 3, "sha256": "a" * 64}]})
        run = (await self.look())["runs"][0]
        self.assertTrue(any(t.startswith("WhatsApp: Der Platz") for t in await self.log(run["id"])))

    async def test_restore(self):
        phone, device_id = await self.mum()
        await phone.save(WA, APP)
        await phone.raw("POST", "/report", json={"saved": 1, "failed": []})
        backup = (await self.backups(device_id))[0]
        await self.api("POST", f"/backups/{backup['id']}/restore", {})
        self.assertEqual((await phone.raw("GET", f"/{backup['id']}/files/{sha(APP['base.apk'])}")).content, APP["base.apk"])
        run = next(r for r in (await self.look())["runs"] if r["title"] == "Zurückholen")
        self.assertEqual((run["state"], run["bytes"]), ("running", len(APP["base.apk"])))
        self.assertTrue(any("base.apk" in t for t in await self.log(run["id"])))

    async def test_silence_ends_a_run(self):
        from app import live
        phone, _ = await self.mum()
        await phone.raw("GET", "/marks")
        live.every()[0].updated_at -= timedelta(hours=1)
        self.assertEqual((await self.look())["running"], 0)

    async def test_only_admins_and_only_their_own(self):
        phone, _ = await self.mum()
        await phone.raw("GET", "/marks")
        run = (await self.look())["runs"][0]
        await self.look(user="gast", status=403)
        self.assertEqual((await self.look(user="kunde"))["runs"], [])
        await self.look(f"/{run['id']}", user="kunde", status=404)
        from app import tenancy
        tenancy._set_enabled(True)
        self.addCleanup(tenancy._set_enabled, False)
        self.assertEqual((await self.look(tenant=self.tenant_id))["runs"], [])
        self.assertEqual(len((await self.look(tenant="ohne"))["runs"]), 1)


class TestSources(LiveCase):
    async def rows(self):
        from app import tokens
        from app.models import Agent, BackupJob, BackupRun, Command, DbMigration, NasDevice, NasJob, PatchRun
        now = datetime.utcnow()
        async with self.session() as db:
            agent = Agent(hostname="web01", agent_uid="uid-1", platform="linux")
            nas = NasDevice(name="Keller", host="192.0.2.7")
            job = BackupJob(name="Nachts", kind="files", source={"agent_uid": "uid-1"})
            foreign = BackupJob(name="Fremd", kind="rimperio", tenant_id=self.tenant_id)
            db.add_all([agent, nas, job, foreign])
            await db.flush()
            cmd = Command(agent_id=agent.id, shell="sh", command="echo geheim", kind="shell", source="Neustart Dienst", status="running", picked_at=now)
            db.add(cmd)
            await db.flush()
            db.add_all([
                BackupRun(job_id=job.id, status="running", log=[{"at": "2026-12-31T10:00:00Z", "text": "Los"}], detail={"parts_total": 4, "parts_done": [1]}),
                BackupRun(job_id=foreign.id, status="running", log=[]),
                BackupRun(job_id=job.id, status="done", finished_at=now - timedelta(days=2), log=[]),
                NasJob(nas_id=nas.id, kind="dsm_update", status="running", log=[{"at": None, "text": "Lade DSM"}]),
                PatchRun(agent_id=agent.id, status="installing", log=[{"ts": "2026-12-31T10:00:00Z", "level": "warning", "text": "Kein Snapshot"}],
                         commands={"apply": cmd.id}),
                DbMigration(agent_id=agent.id, container="db", status="dryrun", log=[])])
            await db.commit()
            return agent.id, cmd.id, job.id

    async def test_everything_in_one_list(self):
        from app import live
        agent_id, command_id, job_id = await self.rows()
        found = await self.look()
        titles = {(r["area"], r["title"], r["target"]) for r in found["runs"]}
        self.assertEqual(titles, {("backup", "Backup", "Nachts"), ("backup", "Backup", "Fremd"), ("nas", "DSM-Update", "Keller"),
                                  ("patch", "Updates installieren", "web01"), ("database", "Datenbank-Update", "web01: db"),
                                  ("command", "Neustart Dienst", "web01")})
        self.assertEqual({r["target"] for r in (await self.look(user="kunde"))["runs"]}, {"Fremd"})
        self.assertEqual(len((await self.look(about="agent:uid-1"))["runs"]), 4)
        self.assertEqual([r["target"] for r in (await self.look(area="nas"))["runs"]], ["Keller"])
        run = next(r for r in found["runs"] if r["target"] == "Nachts")
        self.assertEqual((run["percent"], run["last"]), (25, "Los"))

        one = await self.look(f"/{run['id']}")
        same = await self.look(f"/{run['id']}", mark=one["mark"])
        self.assertEqual((same["lines"], same["reset"]), ([], False))
        # noch nicht in der Datenbank, aber schon zu sehen
        live.note("backup", int(run["id"].split(":")[1]), [{"text": "Los"}, {"text": "Übertrage"}])
        self.assertEqual(await self.log(run["id"]), ["Los", "Übertrage"])
        for r in found["runs"]:
            self.assertNotIn("geheim", str(await self.look(f"/{r['id']}")))
        for wrong in ("backup:99", "backup:x", "nix:1", "run:0", "container:x", "onboard:9", "pvepatch:1", "discovery:scan", "phone:1"):
            await self.look(f"/{wrong}", status=404)

    async def test_output_while_it_runs(self):
        from app.models import Agent, Command
        from app.routes.rmm import current_agent
        from app import main
        agent_id, command_id, _ = await self.rows()

        async def me():
            async with self.session() as db:
                return await db.get(Agent, agent_id)
        main.app.dependency_overrides[current_agent] = me
        self.addCleanup(main.app.dependency_overrides.clear)

        async def send(offset, text, command=command_id):
            out = await self.http.post("/api/rmm/agent/progress", json=[{"id": command, "offset": offset, "text": text}])
            self.assertEqual(out.status_code, 200, out.text)
            return out.json()["offsets"]
        self.assertEqual(await send(0, "Hole Pakete ä\n"), {str(command_id): 14})
        self.assertEqual(await send(5, "Pakete ä\n50 %\r100 %\n"), {str(command_id): 25})
        self.assertEqual(await send(0, "x", 999), {})
        self.assertEqual(await self.log(f"command:{command_id}"), ["Hole Pakete ä", "100 %"])
        patch = next(r for r in (await self.look())["runs"] if r["area"] == "patch")
        self.assertEqual(await self.log(patch["id"]), ["Kein Snapshot", "Hole Pakete ä", "100 %"])
        out = await self.http.post("/api/rmm/agent/results", json=[{"id": command_id, "status": "error", "exit_code": 3, "stdout": "alles", "stderr": "kaputt"}])
        self.assertEqual(out.status_code, 200, out.text)
        self.assertEqual(await self.log(f"command:{command_id}"), ["alles", "kaputt"])
        self.assertEqual((await self.look(f"/command:{command_id}"))["run"]["state"], "error")
        self.assertEqual(await send(0, "zu spät"), {})

    async def test_server_jobs(self):
        from app import containers, discovery, pvemanage, pvepatch, pveterm
        from app.models import PveHost
        async with self.session() as db:
            host = PveHost(name="pve1", url="https://192.0.2.8:8006")
            db.add(host)
            await db.commit()
            host_id = host.id
        at = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        base = {"host_id": host_id, "host": "pve1", "started_at": at, "finished_at": None, "error": None, "user": "chef"}
        stores = ((pvepatch.RUNS, "a", {**base, "id": "a", "status": "running", "nodes": [{"node": "n1", "status": "done"}, {"node": "n2", "status": "pending"}],
                                        "log": [{"ts": at, "level": "info", "text": "n1 fertig"}]}),
                  (pveterm.JOBS, "b", {**base, "id": "b", "node": "n2", "status": "running", "output": "\x1b[1mUnpacking\x1b[0m\r\n"}),
                  (pvemanage.SNAPSHOT_JOBS, "c", {**base, "id": "c", "node": "n1", "guest_type": "qemu", "vmid": 100, "status": "running",
                                                  "items": [{"name": "alt", "status": "deleted", "error": None}, {"name": "neu", "status": "failed", "error": "belegt"}]}),
                  (containers._jobs, "n8n", {"component": "n8n", "kind": "update", "status": "running", "message": "lädt", "started_at": datetime.now().timestamp(),
                                             "finished_at": None, "output": "", "log": [{"at": at, "text": "lädt"}]}))
        for store, key, job in stores:
            store[key] = job
            self.addCleanup(store.pop, key, None)
        discovery.STATE.__init__(running=True, phase="Ping", done=3, total=10, started_at=at)
        self.addCleanup(discovery.STATE.__init__)
        runs = {r["id"]: r for r in (await self.look())["runs"]}
        self.assertEqual(set(runs), {"pvepatch:a", "snapshots:c", "container:n8n", "discovery:scan"})
        self.assertEqual((runs["pvepatch:a"]["percent"], runs["discovery:scan"]["percent"]), (50, 30))
        self.assertEqual(await self.log("pvepatch:a"), ["n1 fertig", "Unpacking"])
        self.assertEqual(await self.log("pveupgrade:b"), ["Unpacking"])
        self.assertEqual(await self.log("snapshots:c"), ["alt: gelöscht", "neu: nicht gelöscht (belegt)"])
        self.assertEqual(await self.log("container:n8n"), ["lädt"])
        self.assertEqual((await self.look(user="kunde"))["runs"], [])
        for run_id in runs:
            await self.look(f"/{run_id}", user="kunde", status=404)

    async def test_own_backup_can_be_watched(self):
        from app import backup, live
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(backup, "BACKUP_DIR", Path(folder)):
            async with self.session() as db:
                await backup.create_backup(db, scopes=["settings"], passphrase="Ein-langes-Passwort-1")
            self.assertEqual(len(list(Path(folder).glob("*.zip"))), 1)
        run = live.every()[0].public()
        self.assertEqual((run["title"], run["state"]), ("Sicherung von RIMPERIO", "done"))


del LiveCase, DataCase

if __name__ == "__main__":
    unittest.main()
