# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Snapshots der Patch-Läufe mit Proxmox abgleichen
#               (echte Datenbank, nachgestelltes Proxmox)
# ==============================================================================
import asyncio
import re
from datetime import datetime, timedelta

import httpx

from base import MdmCase


class FakePve:
    """Gäste und Snapshots eines Proxmox-Hosts."""

    def __init__(self):
        self.guests, self.snaps, self.broken = {}, {}, set()

    def add(self, vmid, name, run_id, note=None):
        self.guests[vmid] = f"vm{vmid}"
        self.snaps.setdefault(vmid, {})[name] = f"RIMPERIO vor Patch-Lauf #{run_id}" if note is None else note

    def __call__(self, request):
        path = request.url.path.removeprefix("/api2/json")
        if path == "/cluster/resources":
            return self.ok([{"type": "qemu", "vmid": v, "node": "pve1", "name": n} for v, n in self.guests.items()])
        hit = re.fullmatch(r"/nodes/pve1/qemu/(\d+)/snapshot(?:/(.+))?", path)
        if hit:
            vmid = int(hit[1])
            if vmid in self.broken:
                return httpx.Response(500, json={"message": "kaputt"})
            if request.method == "DELETE":
                self.snaps[vmid].pop(hit[2])
                return self.ok("UPID:pve1:1:2:3:qmdelsnapshot:1:x:")
            return self.ok([{"name": n, "description": d + "\n"} for n, d in self.snaps.get(vmid, {}).items()]
                           + [{"name": "current"}])
        if "/tasks/" in path:
            return self.ok({"status": "stopped", "exitstatus": "OK"})
        return httpx.Response(404, json={})

    @staticmethod
    def ok(data):
        return httpx.Response(200, json={"data": data})


class TestSnapshots(MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import pve, pvemanage, tenancy
        from app.models import PveHost
        self.pve = FakePve()
        pve.PveClient.transport = httpx.MockTransport(self.pve)
        pvemanage.SNAPSHOT_JOBS.clear()
        tenancy._set_enabled(True)
        async with self.session() as db:
            host = PveHost(name="pve", url="https://pve:8006", auth_type="token", token_id="a@pam!x", secret="y",
                           enabled=True)
            db.add(host)
            await db.commit()
            self.host_id = host.id

    async def asyncTearDown(self):
        from app import pve, tenancy
        pve.PveClient.transport = None
        tenancy._set_enabled(False)
        await super().asyncTearDown()

    async def run_for(self, vmid, *, name=None, tenant_id=None, status="succeeded", **snap):
        """Ein Lauf von vor zwei Tagen; ohne `name` ist kein Snapshot vermerkt."""
        from app.models import Agent, PatchRun
        at = datetime.utcnow().replace(microsecond=0) - timedelta(days=2)
        async with self.session() as db:
            agent = Agent(hostname=f"vm{vmid}", ip_address=f"10.0.0.{vmid}", tenant_id=tenant_id)
            db.add(agent)
            await db.flush()
            data = {"host_id": self.host_id, "node": "pve1", "vmid": vmid, "guest_type": "qemu", "mode": "snapshot",
                    "name": name, **snap} if name else {}
            run = PatchRun(agent_id=agent.id, status=status, snapshot=data, settings={}, log=[], created_at=at,
                           started_at=at, finished_at=at + timedelta(minutes=20))
            db.add(run)
            await db.commit()
            return run.id, f"rimperio_{at:%Y%m%d_%H%M%S}"

    async def snapshot(self, run_id):
        from app.models import PatchRun
        async with self.session() as db:
            return (await db.get(PatchRun, run_id)).snapshot

    async def reconcile(self):
        from app import snapsync
        async with self.session() as db:
            return await snapsync.reconcile(db)

    async def call(self, method, path, body=None, *, user="chef", tenant=None, status=200):
        headers = {"Authorization": f"Bearer {self.tokens[user]}"}
        if tenant is not None:
            headers["X-Rimperio-Tenant"] = str(tenant)
        r = await self.http.request(method, f"/api/patching/pve/snapshots{path}", json=body, headers=headers)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    async def test_wrongly_deleted_snapshot_comes_back(self):
        name = "rimperio_20261216_110057"
        rid, _ = await self.run_for(103, name=name, deleted_at="2026-12-19T11:00:00Z", delete_verified=True, keep=True)
        self.pve.add(103, name, rid)
        self.assertEqual((await self.call("GET", ""))[:], [])
        self.assertEqual((await self.call("GET", "/foreign"))["items"][0]["reason"], "pending")
        self.assertEqual(await self.reconcile(), 1)
        snap = await self.snapshot(rid)
        self.assertNotIn("deleted_at", snap)
        self.assertNotIn("delete_verified", snap)
        self.assertEqual(len(await self.call("GET", "")), 1)
        self.assertEqual((await self.call("GET", "/foreign"))["items"], [])
        # ... und der Takt loescht ihn wirklich.
        from app import patchmgmt as pm
        for _ in range(2):
            async with self.session() as db:
                await pm.cleanup_snapshots(db, datetime.utcnow() + timedelta(seconds=5))
        self.assertEqual(self.pve.snaps[103], {})
        self.assertTrue((await self.snapshot(rid))["deleted_at"])
        self.assertEqual(await self.reconcile(), 0)

    async def test_reconnected_host_is_assigned_again(self):
        name = "rimperio_20261216_110057"
        rid, _ = await self.run_for(103, name=name, host_id=999, keep=True)
        self.pve.add(103, name, rid)
        self.assertEqual(await self.reconcile(), 1)
        snap = await self.snapshot(rid)
        self.assertEqual((snap["host_id"], snap["keep"]), (self.host_id, True))     # „behalten“ bleibt
        self.assertEqual(await self.reconcile(), 0)

    async def test_unrecorded_snapshot_is_adopted_only_if_the_time_fits(self):
        rid, name = await self.run_for(103)
        self.pve.add(103, name, rid)
        other, _ = await self.run_for(104)
        self.pve.add(104, "rimperio_20250101_000000", other)       # Lauf-Nummer einer frueheren Installation
        self.assertEqual(await self.reconcile(), 1)
        self.assertEqual((await self.snapshot(rid))["name"], name)
        self.assertEqual(await self.snapshot(other), {})
        self.assertEqual([i["vmid"] for i in (await self.call("GET", "/foreign"))["items"]], [104])

    async def test_active_run_is_left_alone(self):
        rid, name = await self.run_for(103, status="snapshotting")
        self.pve.add(103, name, rid)
        self.assertEqual(await self.reconcile(), 0)
        self.assertEqual(await self.snapshot(rid), {})

    async def test_cancelled_run_gets_a_deadline(self):
        from app import patchmgmt as pm
        name = "rimperio_20261216_110057"
        rid, _ = await self.run_for(103, name=name, status="cancelled")
        async with self.session() as db:
            await pm.cleanup_snapshots(db, datetime.utcnow())
        self.assertTrue((await self.snapshot(rid))["delete_after"])

    async def test_other_tenants_are_named_not_offered(self):
        name = "rimperio_20261216_110057"
        rid, _ = await self.run_for(103, name=name, tenant_id=self.tenant_id)
        self.pve.add(103, name, rid)
        self.assertEqual(await self.call("GET", "", tenant=0), [])
        item = (await self.call("GET", "/foreign", tenant=0))["items"][0]
        self.assertEqual((item["reason"], item["tenant"]), ("tenant", "Kunde"))
        self.assertEqual((await self.call("GET", "/foreign"))["items"], [])         # „alle“: steht in der Liste
        body = {"items": [{"host_id": self.host_id, "vmid": 103, "name": name}]}
        out = await self.call("POST", "/foreign/delete", body, tenant=0)
        self.assertEqual((out["queued"], len(out["errors"])), (0, 1))
        self.assertIn(name, self.pve.snaps[103])

    async def test_orphans_are_deleted_by_hand_only(self):
        from app import pvemanage
        names = ["rimperio_20261216_110057", "rimperio_20261217_191438"]
        for i, n in enumerate(names):
            self.pve.add(103, n, 113 + i)
        self.pve.add(103, "vor_umbau", 0, note="von Hand")
        self.pve.add(103, "rimperio_20261218_000000", 0, note="von Hand")
        self.pve.add(105, "x", 0)
        self.pve.broken.add(105)
        self.assertEqual(await self.reconcile(), 0)
        out = await self.call("GET", "/foreign")
        self.assertEqual([i["name"] for i in out["items"]], names[::-1])
        self.assertEqual(len(out["errors"]), 1)
        body = {"items": [{"host_id": self.host_id, "vmid": 103, "name": n} for n in names + ["vor_umbau"]]}
        await self.call("POST", "/foreign/delete", body, user="gast", status=403)
        out = await self.call("POST", "/foreign/delete", body)
        self.assertEqual((out["queued"], [e["name"] for e in out["errors"]]), (2, ["vor_umbau"]))
        for _ in range(100):
            if all(j["status"] == "done" for j in pvemanage.SNAPSHOT_JOBS.values()):
                break
            await asyncio.sleep(0.05)
        self.assertEqual(sorted(self.pve.snaps[103]), ["rimperio_20261218_000000", "vor_umbau"])
