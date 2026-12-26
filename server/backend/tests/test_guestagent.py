# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: QEMU-Gastagent (wo er hingehört, Auswertung,
#               Wiederholung, Hinweise)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app import guestagent as ga

NOW = datetime(2026, 12, 26, 12, 0, 0)


def agent(vendor="QEMU", platform="linux", version="0.72.0", job=None, **inv):
    return SimpleNamespace(platform=platform, hostname="vm1", agent_version=version,
                           extra_data={"guest_agent": job} if job else {},
                           inventory={"specs": {"manufacturer": vendor}, **inv})


def cmd(status="done", code=0, out="", err=""):
    return SimpleNamespace(status=status, exit_code=code, stdout=out, stderr=err)


def link(kind="qemu"):
    return SimpleNamespace(guest_type=kind)


class Target(unittest.TestCase):
    def test_where(self):
        self.assertTrue(ga.target(agent(), None))
        self.assertTrue(ga.target(agent(vendor="Eigener Name"), "qemu"))
        self.assertFalse(ga.target(agent(), "lxc"))
        self.assertFalse(ga.target(agent(vendor="Dell Inc."), None))
        self.assertFalse(ga.target(agent(vendor="VMware, Inc."), None))
        self.assertFalse(ga.target(agent(platform="windows"), "qemu"))
        self.assertFalse(ga.target(agent(appliance={"packaged": True}), "qemu"))
        self.assertFalse(ga.target(SimpleNamespace(platform="linux", inventory=None), None))
        a = agent()
        a.inventory["specs"]["virtual"] = "lxc"
        self.assertFalse(ga.target(a, None))

    def test_agent_version(self):
        self.assertTrue(ga.agent_ready(agent()))
        self.assertTrue(ga.agent_ready(agent(version="v1.0.0")))
        self.assertFalse(ga.agent_ready(agent(version="0.71.0")))
        self.assertFalse(ga.agent_ready(agent(version="2026.11.08.17.00.00")))
        self.assertFalse(ga.agent_ready(agent(version=None)))


class Steps(unittest.TestCase):
    job = {"status": "queued", "started_at": "2026-12-26T11:59:00Z"}

    def test_results(self):
        for result, status in (("installed", "done"), ("present", "done"), ("no_channel", "waiting"),
                               ("not_vm", "skipped")):
            new = ga.advance(self.job, cmd(out=f"apt …\n@@channel=yes\n@@active=yes\n@@result={result}\n"), NOW)
            self.assertEqual(new["status"], status, result)
        self.assertTrue(new["active"])

    def test_failures(self):
        new = ga.advance(self.job, cmd("error", 2, err="rimperio-helper: kein unterstützter Paketmanager"), NOW)
        self.assertEqual((new["status"], new["error"]), ("failed", "kein unterstützter Paketmanager"))
        self.assertIn("sudo", ga.advance(self.job, cmd("error", 1, err="sudo: a password is required"), NOW)["error"])
        self.assertEqual(ga.advance(self.job, cmd(out="nichts"), NOW)["status"], "failed")
        self.assertEqual(ga.advance(self.job, None, NOW)["status"], "failed")
        self.assertEqual(ga.advance(self.job, cmd("pending"), NOW)["status"], "queued")
        self.assertEqual(ga.advance(self.job, cmd("pending"), NOW + timedelta(hours=1))["status"], "failed")

    def test_due(self):
        fresh, old = ga._iso(NOW - timedelta(hours=1)), ga._iso(NOW - timedelta(hours=25))
        self.assertTrue(ga.due({}, False, NOW))
        for status in ("queued", "running", "done", "skipped"):
            self.assertFalse(ga.due({"status": status, "finished_at": old}, True, NOW), status)
        self.assertFalse(ga.due({"status": "failed", "attempts": 1, "finished_at": fresh}, True, NOW))
        self.assertTrue(ga.due({"status": "failed", "attempts": 1, "finished_at": old}, True, NOW))
        self.assertFalse(ga.due({"status": "failed", "attempts": 3, "finished_at": old}, True, NOW))
        self.assertFalse(ga.due({"status": "waiting", "finished_at": fresh}, False, NOW))
        self.assertTrue(ga.due({"status": "waiting", "finished_at": fresh, "linked": False}, True, NOW))

    def test_script(self):
        self.assertIn('guest-agent --linked\n', ga.script(True))
        self.assertIn('guest-agent\n', ga.script(False))


class View(unittest.TestCase):
    def test_view(self):
        self.assertIsNone(ga.view(agent(vendor="Dell Inc.")))
        self.assertEqual(ga.view(agent())["status"], "open")
        self.assertEqual(ga.view(agent(version="0.71.0"))["status"], "agent_old")
        done = {"status": "done", "active": False, "channel": False}
        self.assertEqual(ga.view(agent(job=done), link(), False)["hint"], ga.OPTION_HINT)
        self.assertIsNone(ga.view(agent(job={"status": "done", "active": True}), link(), True)["hint"])


if __name__ == "__main__":
    unittest.main()
