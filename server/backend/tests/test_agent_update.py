# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Agent-Update (Zustand, Verfolgung, Vorreiter, Skripte), Meldungsziel
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app import agentupdate as au
from app import notify


def agent(version="0.16.0", platform="linux", host="pc1", os_name="Ubuntu 24.04", job=None, inventory=None):
    return SimpleNamespace(agent_version=version, platform=platform, hostname=host, os=os_name,
                           extra_data={"agent_update": job} if job else {}, inventory=inventory or {},
                           agent_uid="u-" + host)


def cmd(status, code=None, out="", err=""):
    return SimpleNamespace(status=status, exit_code=code, stdout=out, stderr=err)


class ConfigTest(unittest.TestCase):
    def test_defaults_auto_on(self):
        cfg = au.merge_config(None)
        self.assertTrue(cfg["auto"])
        self.assertTrue(cfg["only_changed"])
        self.assertFalse(cfg["window"]["enabled"])

    def test_merge_validates(self):
        cfg = au.merge_config({"auto": False, "batch": 999, "window": {"enabled": True, "start": "25:00",
                                                                       "end": "04:30", "days": [1, 9]}})
        self.assertFalse(cfg["auto"])
        self.assertEqual(cfg["batch"], 50)
        self.assertEqual(cfg["window"]["start"], "22:00")
        self.assertEqual(cfg["window"]["end"], "04:30")
        self.assertEqual(cfg["window"]["days"], [1])


class StatusTest(unittest.TestCase):
    def test_outdated_current_unchanged(self):
        self.assertEqual(au.status_of(agent("0.16.0"), "0.17.0")["status"], "outdated")
        self.assertEqual(au.status_of(agent("0.17.0"), "0.17.0")["status"], "current")
        self.assertEqual(au.status_of(agent("0.18.0"), "0.17.0")["status"], "current")
        s = au.status_of(agent("0.16.0"), "0.17.0", changed=False)
        self.assertEqual(s["status"], "unchanged")
        self.assertTrue(s["can_update"])

    def test_synology_package_unsupported(self):
        a = agent(inventory={"appliance": {"vendor": "synology", "packaged": True}})
        s = au.status_of(a, "0.17.0")
        self.assertEqual(s["status"], "unsupported")
        self.assertFalse(s["can_update"])
        self.assertIsNone(au.supported(agent(platform="windows")))
        self.assertIsNotNone(au.supported(agent(platform="darwin")))

    def test_running_job_wins(self):
        a = agent(job={"target": "0.17.0", "status": "restarting"})
        self.assertEqual(au.status_of(a, "0.17.0")["status"], "restarting")
        # Ein Job zu einer älteren Zielversion zählt nicht mehr.
        b = agent(job={"target": "0.16.5", "status": "failed"})
        self.assertEqual(au.status_of(b, "0.17.0")["status"], "outdated")


class AdvanceTest(unittest.TestCase):
    now = datetime(2026, 12, 8, 12, 0, 0)

    def job(self, status="queued", **kw):
        return {"target": "0.17.0", "status": status, "started_at": "2026-12-08T11:58:00Z", **kw}

    def test_done_when_agent_reports_target(self):
        j = au.advance(self.job("restarting"), None, "0.17.0", self.now)
        self.assertEqual(j["status"], "done")
        # auch wenn der Auftrag selbst nie zurückkam (Neustart war schneller)
        j = au.advance(self.job("running"), cmd("running"), "0.17.0", self.now)
        self.assertEqual(j["status"], "done")

    def test_command_ok_then_restarting(self):
        j = au.advance(self.job(), cmd("done", 0, "@@RESTART=..."), "0.16.0", self.now)
        self.assertEqual(j["status"], "restarting")

    def test_command_failed_takes_fail_text(self):
        j = au.advance(self.job(), cmd("done", 3, err="@@FAIL=Hilfsskript zu alt"), "0.16.0", self.now)
        self.assertEqual(j["status"], "failed")
        self.assertEqual(j["error"], "Hilfsskript zu alt")

    def test_restart_without_new_version_times_out(self):
        j = self.job("restarting", restart_at="2026-12-08T11:30:00Z")
        j = au.advance(j, None, "0.16.0", self.now)
        self.assertEqual(j["status"], "failed")
        self.assertIn("nicht mit 0.17.0 gemeldet", j["error"])

    def test_pending_stays(self):
        j = au.advance(self.job(), cmd("pending"), "0.16.0", self.now)
        self.assertEqual(j["status"], "queued")


class PickTest(unittest.TestCase):
    def test_canary_prefers_workstation_then_batches(self):
        srv = agent(host="a-srv", os_name="Windows Server 2022", platform="windows")
        ws = agent(host="z-pc", os_name="Windows 11 Pro", platform="windows")
        others = [agent(host=f"pc{i}") for i in range(6)]
        first = au.pick([srv, ws] + others, inflight=0, done=0, batch=3)
        self.assertEqual([a.hostname for a in first], ["z-pc"])
        self.assertEqual(au.pick([srv] + others, inflight=1, done=0, batch=3), [])
        self.assertEqual(len(au.pick([srv] + others, inflight=1, done=1, batch=3)), 2)


class ChangesTest(unittest.TestCase):
    def test_only_agent_code_counts(self):
        self.assertFalse(au.agent_files_changed([{"filename": "server/backend/app/main.py"},
                                                 {"filename": "agent/README.md"}]))
        self.assertTrue(au.agent_files_changed([{"filename": "agent/internal/core/runner.go"}]))


class ScriptTest(unittest.TestCase):
    def test_linux_uses_helper_and_falls_back(self):
        s = au.linux_script("0.17.0")
        self.assertIn("agent-update \"$V\"", s)
        self.assertIn("V='0.17.0'", s)
        self.assertIn("/v0.17.0/agent/installer/linux/install-agent.sh", s)
        self.assertIn("@@FAIL=", s)

    def test_windows_requires_checksum_and_signature(self):
        s = au.windows_script("0.17.0")
        self.assertIn("rimperio-agent.msi", s)
        self.assertIn(".sha256", s)
        self.assertIn("Get-AuthenticodeSignature", s)
        self.assertIn("Register-ScheduledTask", s)
        self.assertIn("releases/download/v0.17.0", s)


class NotifyTargetTest(unittest.TestCase):
    def test_targets(self):
        self.assertEqual(notify.target_of("nas", "nas_approve", "/devices/nas/4", {"nas_id": 4})["kind"], "nas")
        t = notify.target_of("patch", "", "/rmm/patches", {"run_id": 9, "agent_uid": "u1", "hostname": "h"})
        self.assertEqual((t["kind"], t["id"], t["agent_uid"]), ("patch_run", 9, "u1"))
        t = notify.target_of("rmm", "", "/rmm/agents/abc-1", {})
        self.assertEqual((t["kind"], t["id"]), ("agent", "abc-1"))
        self.assertEqual(notify.target_of("fritzbox", "", "", {"fritz_id": 2})["kind"], "fritzbox")
        self.assertEqual(notify.target_of("system", "rimperio_update", "", {"version": "0.17.0"})["kind"], "server")
        self.assertIsNone(notify.target_of("system", "", "", {}))


if __name__ == "__main__":
    unittest.main()
