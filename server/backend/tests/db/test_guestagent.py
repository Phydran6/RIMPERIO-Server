# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.26.12.00.00
# Beschreibung: RIMPERIO - Tests mit Datenbank: QEMU-Gastagent (Automatik, API)
# ==============================================================================
"""Aufruf wie in base.py beschrieben."""

import unittest
from datetime import datetime

from base import MdmCase


class GuestAgentFlow(MdmCase):
    async def call(self, method, path, body=None, user="chef", status=200):
        r = await self.http.request(method, path, json=body,
                                    headers={"Authorization": f"Bearer {self.tokens[user]}"})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app.models import Agent, PveHost, PveLink
        async with self.session() as db:
            host = PveHost(name="pve", url="https://192.0.2.1:8006", token_id="a@pam!t", secret="x", guests=[
                {"vmid": 101, "type": "qemu", "node": "pve", "qga": False}])
            db.add(host)
            rows = {}
            for name, vendor, version, seen in (
                    ("vm-qemu", "QEMU", "0.73.0", True), ("vm-linked", "Eigen", "0.73.0", True),
                    ("ct-linked", "QEMU", "0.73.0", True), ("blech", "Dell Inc.", "0.73.0", True),
                    ("vm-alt", "QEMU", "0.72.0", True), ("vm-aus", "QEMU", "0.73.0", False)):
                rows[name] = Agent(hostname=name, agent_uid=name, platform="linux", agent_version=version,
                                   rmm_last_seen=datetime.utcnow() if seen else datetime(2026, 1, 1),
                                   inventory={"specs": {"manufacturer": vendor}}, extra_data={"bleibt": 1})
                db.add(rows[name])
            await db.flush()
            db.add(PveLink(agent_id=rows["vm-linked"].id, host_id=host.id, node="pve", vmid=101, guest_type="qemu",
                           matched_by="mac"))
            db.add(PveLink(agent_id=rows["ct-linked"].id, host_id=host.id, node="pve", vmid=102, guest_type="lxc"))
            await db.commit()

    def proxmox(self, status=200):
        """Vorgetäuschtes Proxmox; liefert die Liste der Änderungen."""
        import httpx
        from urllib.parse import parse_qs
        from app import pve
        puts = []

        def answer(request):
            path = request.url.path
            if path.endswith("/cluster/resources"):
                return httpx.Response(200, json={"data": [{"vmid": 101, "node": "pve2"}]})
            if request.method == "PUT":
                puts.append((path, parse_qs(request.content.decode())))
                return httpx.Response(status, json={"data": None, "message": "Permission check failed"})
            return httpx.Response(200, json={"data": {"agent": "enabled=0,type=virtio", "digest": "abc"}})
        pve.PveClient.transport = httpx.MockTransport(answer)
        self.addCleanup(setattr, pve.PveClient, "transport", None)
        return puts

    async def commands(self):
        from sqlalchemy import select
        from app.models import Agent, Command
        async with self.session() as db:
            return {h: c for c, h in (await db.execute(
                select(Command, Agent.hostname).join(Agent, Agent.id == Command.agent_id))).all()}

    async def test_automatic(self):
        from app import guestagent
        from app.models import Agent, Command
        self.assertEqual(await guestagent.tick(), 2)
        cmds = await self.commands()
        self.assertEqual(set(cmds), {"vm-qemu", "vm-linked"})
        self.assertIn("--linked", cmds["vm-linked"].command)
        self.assertNotIn("--linked", cmds["vm-qemu"].command)
        self.assertEqual(await guestagent.tick(), 0)            # nichts doppelt
        async with self.session() as db:
            for name in cmds:
                c = await db.get(Command, cmds[name].id)
                c.status, c.exit_code, c.stdout = "done", 0, "@@channel=no\n@@active=no\n@@result=installed\n"
            await db.commit()
        puts = self.proxmox()
        await self.call("PUT", "/api/guest-agent/config", {"vm_option": False})
        self.assertEqual(await guestagent.tick(), 0)            # fertig bleibt fertig
        self.assertEqual(puts, [])
        out = await self.call("GET", "/api/rmm/agents/vm-linked")
        self.assertEqual(out["guest_agent"]["status"], "done")
        self.assertEqual(out["guest_agent"]["hint"], guestagent.OPTION_HINT)
        await self.call("PUT", "/api/guest-agent/config", {"vm_option": True})
        await guestagent.tick()
        await guestagent.tick()                                 # nur einmal, am jetzigen Knoten
        self.assertEqual(puts, [("/api2/json/nodes/pve2/qemu/101/config",
                                 {"agent": ["enabled=1,type=virtio"], "digest": ["abc"]})])
        out = await self.call("GET", "/api/rmm/agents/vm-linked")
        self.assertEqual(out["guest_agent"]["hint"], guestagent.RESTART_HINT)
        self.assertIsNone((await self.call("GET", "/api/rmm/agents/blech"))["guest_agent"])
        self.assertIsNone((await self.call("GET", "/api/rmm/agents/ct-linked"))["guest_agent"])
        async with self.session() as db:
            self.assertEqual((await db.get(Agent, cmds["vm-qemu"].agent_id)).extra_data["bleibt"], 1)

    async def test_option_denied(self):
        from sqlalchemy import select
        from app import guestagent
        from app.models import Agent
        async with self.session() as db:
            a = (await db.execute(select(Agent).where(Agent.agent_uid == "vm-linked"))).scalar_one()
            a.extra_data = {"guest_agent": {"status": "done", "active": False, "channel": False}}
            await db.commit()
        puts = self.proxmox(status=403)
        await guestagent.tick()
        await guestagent.tick()                                 # erst morgen wieder
        self.assertEqual(len(puts), 1)
        out = await self.call("GET", "/api/rmm/agents/vm-linked")
        self.assertIn("fehlende Berechtigung", out["guest_agent"]["hint"])

    async def test_switch_and_by_hand(self):
        from app import guestagent
        self.assertEqual(await self.call("GET", "/api/guest-agent/config"), {"auto": True, "vm_option": True})
        await self.call("PUT", "/api/guest-agent/config", {"auto": False}, user="gast", status=403)
        await self.call("PUT", "/api/guest-agent/config", {"auto": False}, user="kunde", status=403)
        await self.call("PUT", "/api/guest-agent/config", {"auto": False})
        self.assertEqual(await guestagent.tick(), 0)
        out = await self.call("POST", "/api/guest-agent/agents/vm-qemu", status=202)
        self.assertEqual(out["status"], "queued")
        await self.call("POST", "/api/guest-agent/agents/vm-qemu", status=422)
        await self.call("POST", "/api/guest-agent/agents/blech", status=422)
        await self.call("POST", "/api/guest-agent/agents/vm-alt", status=422)
        self.assertEqual(set(await self.commands()), {"vm-qemu"})


if __name__ == "__main__":
    unittest.main()
