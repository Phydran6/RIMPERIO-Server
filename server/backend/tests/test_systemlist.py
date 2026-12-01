# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Systemliste erkennen und pruefen
# ==============================================================================
"""Systemliste ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest

from app import patchmgmt as pm
from app import systemlist
from app.models import Agent


def agent(platform="linux") -> Agent:
    return Agent(id=1, agent_uid="u1", hostname="web01", platform=platform)


HEALTH = {"running": ["nginx.service", "ssh.service", "apt-daily.service"],
          "auto_stopped": [], "failed": [], "containers": ["app", "db"], "containers_bad": []}


def run(coro):
    return asyncio.run(coro)


class DetectTests(unittest.TestCase):
    def test_systems_from_health_lists_services_and_containers(self):
        out = systemlist.systems_from(HEALTH, None, False, pm.IGNORED_SERVICES)
        names = {(e["kind"], e["name"]) for e in out}
        self.assertIn(("service", "nginx.service"), names)
        self.assertIn(("container", "db"), names)
        # Dienste, die rund um Updates kommen und gehen, nicht aufnehmen
        self.assertNotIn(("service", "apt-daily.service"), names)

    def test_running_proxmox_guests_are_systems(self):
        guests = [{"vmid": 101, "name": "dc01", "node": "pve1", "type": "qemu", "status": "running"},
                  {"vmid": 102, "name": "old", "node": "pve1", "type": "lxc", "status": "stopped"}]
        out = systemlist.systems_from({}, guests, False)
        self.assertEqual([e["name"] for e in out], ["qemu/101"])


class CheckTests(unittest.TestCase):
    systems = [{"kind": "service", "name": "nginx.service", "label": "nginx.service"},
               {"kind": "container", "name": "db", "label": "db"}]

    def test_all_running_is_ok(self):
        self.assertEqual(run(systemlist.check(None, agent(), HEALTH, self.systems)), [])

    def test_missing_service_and_container_are_problems(self):
        after = {**HEALTH, "running": ["ssh.service"], "containers": ["app"]}
        problems = run(systemlist.check(None, agent(), after, self.systems))
        self.assertEqual(len(problems), 2)
        self.assertIn("nginx.service", problems[0] + problems[1])

    def test_unhealthy_container_is_a_problem(self):
        after = {**HEALTH, "containers_bad": ["db"]}
        problems = run(systemlist.check(None, agent(), after, self.systems))
        self.assertEqual(problems, ["Container ungesund: db"])

    def test_no_health_means_not_verified(self):
        self.assertEqual(len(run(systemlist.check(None, agent(), None, self.systems))), 1)

    def test_windows_manual_services_may_stop(self):
        systems = [{"kind": "service", "name": "Appinfo"}, {"kind": "service", "name": "MSSQLSERVER"}]
        after = {"running": [], "auto_stopped": ["MSSQLSERVER"], "containers": []}
        problems = run(systemlist.check(None, agent("windows"), after, systems))
        self.assertEqual(problems, ["Dienste laufen nicht: MSSQLSERVER"])


class PolicyTests(unittest.TestCase):
    def test_confirmation_and_check_are_on_by_default(self):
        s = pm.effective_settings(None)
        self.assertTrue(systemlist.required(s))
        self.assertTrue(s["systems"]["check_before_delete"])

    def test_policy_can_switch_off(self):
        s = pm.validate_settings({"systems": {"require_confirmation": False}})
        self.assertFalse(systemlist.required(s))
        self.assertTrue(s["systems"]["check_before_delete"])


if __name__ == "__main__":
    unittest.main()
