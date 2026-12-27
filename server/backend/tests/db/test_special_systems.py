# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.15.30.00
# Beschreibung: RIMPERIO - Tests mit Datenbank: Raspberry Pis (nur Logs, Fernwartung, ohne Agent)
# ==============================================================================
"""Aufruf wie in base.py beschrieben."""

import unittest
from datetime import datetime
from unittest import mock

from base import MdmCase

PI = "2c:cf:67:00:00:%02x"


class SpecialSystems(MdmCase):
    async def call(self, method, path, body=None, user="chef", status=200):
        r = await self.http.request(method, path, json=body,
                                    headers={"Authorization": f"Bearer {self.tokens[user]}"})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import discovery
        from app.models import Agent, DiscoveredDevice, PatchItem
        nets = mock.patch.object(discovery, "host_networks",
                                 mock.AsyncMock(return_value=discovery.HostNetworks()))
        nets.start()
        self.addCleanup(nets.stop)
        now = datetime.utcnow()
        async with self.session() as db:
            def device(n, name, **kw):
                d = DiscoveredDevice(ip_address=f"192.0.2.{n}", mac_address=PI % n, hostname=name, kind="linux",
                                     os_guess="Raspberry Pi · Debian 13", open_ports=[22, 53], details={}, **kw)
                db.add(d)
                return d
            self.devices = {"log": device(4, "pi.hole"), "rmm": device(5, "pi5"), "neu": device(6, "pi6"),
                            "fremd": device(7, "pi7")}
            device(8, "pi8", ignored=True)
            # Der Log-Agent kennt keine MAC-Adresse: nur die IP verbindet beide.
            self.log = Agent(hostname="pihole", ip_address="192.0.2.4", device_type="linux_agent", last_seen=now)
            self.rmm = Agent(hostname="pi5", ip_address="192.0.2.5", agent_uid="pi5", platform="linux", arch="arm64",
                             last_seen=now, rmm_last_seen=now, last_cpu=12.0, extra_data={"reboot_pending": True},
                             inventory={"macs": [PI % 5], "hardware": {"model": "Raspberry Pi 5", "board": True}})
            # Ein PC hat inzwischen die IP, unter der die Suche einen Pi sah.
            pc = Agent(hostname="pc", ip_address="192.0.2.7", agent_uid="pc", platform="linux", arch="amd64",
                       last_seen=now, rmm_last_seen=now, inventory={"macs": ["00:11:22:33:44:55"]})
            db.add_all([self.log, self.rmm, pc])
            await db.flush()
            for key, status in (("a", "auto"), ("b", "needs_approval"), ("c", "failed"), ("d", "installed")):
                db.add(PatchItem(agent_id=self.rmm.id, kind="package", key=key, title=key, platform="linux",
                                 status=status))
            await db.commit()
            self.ids = {k: d.id for k, d in self.devices.items()}
            self.log_id = self.log.id

    async def test_every_pi_in_exactly_one_list(self):
        data = await self.call("GET", "/api/nas/special")
        self.assertEqual([a["hostname"] for a in data["agents"]], ["pi5"])
        self.assertEqual([(d["hostname"], d["ip"], d["ssh"], d["device_id"]) for d in data["log_only"]],
                         [("pihole", "192.0.2.4", True, self.ids["log"])])
        self.assertEqual([d["hostname"] for d in data["discovered"]], ["pi6", "pi7"])
        pi = data["agents"][0]
        self.assertEqual((pi["open_patches"], pi["cpu"]), (2, 12.0))
        p = pi["patches"]
        self.assertEqual((p["planned"], p["needs_approval"], p["failed"]), (1, 1, 1))
        self.assertTrue(p["reboot_pending"])
        self.assertTrue(p["systems_unconfirmed"])
        self.assertFalse(p["running"])

    async def test_logs_only_can_be_upgraded(self):
        items = {d["id"]: d for d in (await self.call("GET", "/api/discovery/devices"))["items"]}
        log, rmm = items[self.ids["log"]], items[self.ids["rmm"]]
        self.assertEqual((log["status"], log["method"], log["agent"]["rmm"]), ("delivering", "agent_linux", False))
        self.assertEqual((rmm["status"], rmm["method"], rmm["agent"]["agent_uid"]), ("delivering", "none", "pi5"))

    async def test_upgrade_keeps_device_behind_proxy(self):
        """Die Einladung gilt dem vorhandenen Geraet, auch wenn die Anmeldung von einer anderen Adresse kommt."""
        from app import onboard
        from app.models import Agent
        with mock.patch("app.public_url.site_url", return_value="https://rmm.example.de"):
            async with self.session() as db:
                _, _, secret, _ = await onboard._prepare(db, self.ids["log"], "chef")
        r = await self.http.post("/api/rmm/agent/enroll", json={
            "enroll_secret": secret, "hostname": "pihole", "platform": "linux", "os": "Debian 13", "arch": "arm64",
            "version": "0.76.0", "local_ip": "192.0.2.4"})
        self.assertEqual(r.status_code, 200, r.text)
        async with self.session() as db:
            agent = await db.get(Agent, self.log_id)
            self.assertEqual(agent.agent_uid, r.json()["agent_uid"])
        data = await self.call("GET", "/api/nas/special")
        self.assertEqual([a["hostname"] for a in data["agents"]], ["pi5", "pihole"])
        self.assertEqual(data["log_only"], [])


if __name__ == "__main__":
    unittest.main()
