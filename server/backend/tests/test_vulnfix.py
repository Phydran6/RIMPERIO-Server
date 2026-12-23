# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Schwachstellen automatisch beheben (Ablauf,
#               Nachprüfung, Fehlversuche, Neustart im Fenster, offline danach,
#               Lücken über das Patchmanagement, Alarme nur wenn nötig)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import patchmgmt, rmm, vulnfix, vulns
from app.models import Agent, Command

NOW = datetime(2026, 12, 17, 12, 0, 0)
CFG = dict(vulns.DEFAULT_CONFIG)


class FakeDB:
    def __init__(self):
        self.cmds = {}

    def add(self, obj):
        if isinstance(obj, Command):
            obj.id = len(self.cmds) + 1
            obj.status = obj.status or "pending"
            obj.created_at = NOW
            self.cmds[obj.id] = obj

    async def flush(self):
        pass

    async def get(self, model, key):
        return self.cmds.get(key) if model is Command else None


def go(coro):
    return asyncio.run(coro)


def win_agent(checks, seen=NOW, **kw):
    return Agent(id=1, agent_uid="a1", hostname="pc1", platform="windows", rmm_last_seen=seen,
                 vulns={"config": {"checks": checks, "at": rmm.iso(kw.pop("conf_at", NOW - timedelta(hours=1)))},
                        **kw.pop("vulns", {})}, **kw)


SMB = {"key": "smb1", "title": "SMBv1 abgeschaltet", "severity": "high", "ok": False}
BITLOCKER = {"key": "bitlocker", "title": "BitLocker", "severity": "medium", "ok": False}
REBOOT = {"key": "reboot", "title": "Kein Neustart ausstehend", "severity": "medium", "ok": False}


class Runner:
    """process_agent ohne Datenbank: Alarme und Patch-Stand gemockt."""

    def __init__(self):
        self.db = FakeDB()
        self.alerts = mock.AsyncMock()
        self.patches = {}

    def tick(self, agent, now=NOW, settings=None, busy=False, policy=True, cfg=None):
        settings = settings or patchmgmt.effective_settings(None)
        with mock.patch.object(vulns, "apply_all_alerts", self.alerts), \
                mock.patch.object(vulnfix, "_inventory_pending", mock.AsyncMock(return_value=False)), \
                mock.patch.object(vulnfix, "_patch_states", mock.AsyncMock(return_value=self.patches)), \
                mock.patch.object(vulnfix.agentwake, "notify"), \
                mock.patch.object(vulnfix.rmm, "record"), \
                mock.patch.object(vulnfix.rmm, "is_online",
                                  lambda a, s: bool(a.rmm_last_seen) and now - a.rmm_last_seen <= timedelta(seconds=s)):
            return go(vulnfix.process_agent(self.db, agent, cfg or CFG, settings, now, busy, policy))

    def last(self, kind=None):
        cmds = [c for c in self.db.cmds.values() if kind is None or c.kind == kind]
        return cmds[-1] if cmds else None


class PlanTest(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(vulnfix.plan("windows", "smb1")[0], "auto")
        self.assertEqual(vulnfix.plan("windows", "bitlocker")[0], "manual")
        self.assertEqual(vulnfix.plan("linux", "ssh_root")[0], "manual")
        self.assertEqual(vulnfix.plan("linux", "reboot")[0], "auto")
        self.assertEqual(vulnfix.plan("windows", "unbekannt")[0], "manual")
        self.assertEqual(vulnfix.plan("windows", "smb1", {"autofix": False})[0], "off")
        self.assertEqual(vulnfix.plan("windows", "smb1", {"autofix_skip": ["smb1"]})[0], "off")
        self.assertEqual(vulnfix.valid_skip(["smb1", "Böse;", "firewall", "smb1"]), ["firewall", "smb1"])

    def test_script_reports(self):
        s = vulnfix.script_for(vulnfix.AUTO[("windows", "smb1")])
        self.assertIn("Set-SmbServerConfiguration", s)
        self.assertIn("@@OK", s)
        self.assertIn("@@FAIL=", s)


class FixFlowTest(unittest.TestCase):
    def test_fix_verify_done(self):
        r = Runner()
        agent = win_agent([SMB])
        fix = r.tick(agent)
        st = fix["checks"]["smb1"]
        self.assertEqual(st["status"], "running")
        cmd = r.last("shell")
        self.assertEqual((cmd.shell, cmd.created_by), ("powershell", "vulnfix"))
        # Agent meldet Erfolg → Nachprüfung, frische Inventur
        cmd.status, cmd.exit_code, cmd.finished_at = "done", 0, NOW + timedelta(minutes=1)
        fix = r.tick(agent, NOW + timedelta(minutes=2))
        self.assertEqual(fix["checks"]["smb1"]["status"], "verify")
        self.assertIsNotNone(r.last("software_inventory"))
        # Frische Inventur ohne Mangel → behoben
        agent.vulns = {**agent.vulns, "config": {"checks": [], "at": rmm.iso(NOW + timedelta(minutes=3))}}
        fix = r.tick(agent, NOW + timedelta(minutes=4))
        self.assertEqual(fix["checks"]["smb1"]["status"], "done")
        self.assertEqual(agent.vulns["summary"]["fixed"], 1)
        self.assertEqual(agent.vulns["summary"]["needs_you"], 0)

    def test_failure_retries_then_gives_up(self):
        r = Runner()
        agent = win_agent([SMB])
        now = NOW
        for attempt in range(vulnfix.MAX_ATTEMPTS):
            agent.rmm_last_seen = now
            fix = r.tick(agent, now)
            self.assertEqual(fix["checks"]["smb1"]["status"], "running", attempt)
            cmd = r.last("shell")
            cmd.status, cmd.exit_code, cmd.stdout = "error", 1, "@@FAIL=Zugriff verweigert"
            now += timedelta(minutes=1)
            fix = r.tick(agent, now)
            st = fix["checks"]["smb1"]
            self.assertEqual(st["error"], "Zugriff verweigert")
            if attempt < vulnfix.MAX_ATTEMPTS - 1:
                self.assertEqual(st["status"], "retry")
                # vor Ablauf der Wartezeit kein neuer Versuch
                n = len(r.db.cmds)
                r.tick(agent, now + timedelta(minutes=5))
                self.assertEqual(len(r.db.cmds), n)
                now += vulnfix.RETRY + timedelta(minutes=1)
        self.assertEqual(st["status"], "failed")
        self.assertEqual(agent.vulns["summary"]["fix_failed"], 1)
        n = len(r.db.cmds)
        agent.rmm_last_seen = now + timedelta(hours=10)
        r.tick(agent, now + timedelta(hours=10))
        self.assertEqual(len(r.db.cmds), n)                 # aufgegeben: kein weiterer Versuch

    def test_still_failing_after_fix(self):
        r = Runner()
        agent = win_agent([SMB])
        r.tick(agent)
        cmd = r.last("shell")
        cmd.status, cmd.exit_code, cmd.finished_at = "done", 0, NOW + timedelta(minutes=1)
        r.tick(agent, NOW + timedelta(minutes=2))
        agent.vulns = {**agent.vulns, "config": {"checks": [SMB], "at": rmm.iso(NOW + timedelta(minutes=3))}}
        fix = r.tick(agent, NOW + timedelta(minutes=4))
        self.assertEqual(fix["checks"]["smb1"]["status"], "retry")
        self.assertIn("weiterhin", fix["checks"]["smb1"]["error"])

    def test_manual_and_offline_and_busy(self):
        r = Runner()
        fix = r.tick(win_agent([BITLOCKER]))
        self.assertEqual(fix["checks"]["bitlocker"]["status"], "manual")
        self.assertFalse(r.db.cmds)
        # offline: nichts einreihen, warten
        fix = r.tick(win_agent([SMB], seen=NOW - timedelta(hours=1)))
        self.assertEqual(fix["checks"]["smb1"]["status"], "pending")
        self.assertFalse(r.db.cmds)
        # Patch-Lauf aktiv: warten
        fix = r.tick(win_agent([SMB]), busy=True)
        self.assertEqual(fix["checks"]["smb1"]["status"], "pending")
        self.assertFalse(r.db.cmds)
        # abgeschaltet
        fix = r.tick(win_agent([SMB]), cfg={**CFG, "autofix_skip": ["smb1"]})
        self.assertEqual(fix["checks"]["smb1"]["status"], "off")
        self.assertFalse(r.db.cmds)


class RebootTest(unittest.TestCase):
    def settings(self, start):
        s = patchmgmt.effective_settings(None)
        s["timezone"] = "UTC"
        s["window"] = {"enabled": True, "days": list(range(7)), "start": start, "duration_minutes": 120}
        return s

    def test_only_in_window_then_offline_alarm(self):
        r = Runner()
        agent = win_agent([REBOOT])
        fix = r.tick(agent, settings=self.settings("02:00"))
        self.assertEqual(fix["checks"]["reboot"]["status"], "pending")
        self.assertIn("Wartungsfenster", fix["checks"]["reboot"]["note"])
        self.assertFalse(r.db.cmds)
        fix = r.tick(agent, settings=self.settings("11:30"))
        self.assertEqual(fix["checks"]["reboot"]["status"], "running")
        cmd = r.last("reboot")
        self.assertIsNotNone(cmd)
        self.assertTrue(agent.maintenance_until > NOW)
        cmd.status, cmd.exit_code, cmd.finished_at = "done", 0, NOW
        r.tick(agent, NOW + timedelta(minutes=1), settings=self.settings("11:30"))
        # kommt nicht zurück → Alarm-Zustand
        fix = r.tick(agent, NOW + timedelta(minutes=50), settings=self.settings("11:30"))
        self.assertTrue(fix["offline"]["reboot"])
        self.assertTrue(agent.vulns["summary"]["offline_after_fix"])
        f = vulns.alert_findings(None, agent.vulns["config"], fix, "windows", CFG)
        self.assertEqual(f["vuln:fix:offline"][0], "critical")
        # wieder da, Neustart erledigt
        agent.rmm_last_seen = NOW + timedelta(minutes=55)
        agent.boot_time = NOW + timedelta(minutes=53)
        agent.vulns = {**agent.vulns, "config": {"checks": [], "at": rmm.iso(NOW + timedelta(minutes=54))}}
        fix = r.tick(agent, NOW + timedelta(minutes=56), settings=self.settings("11:30"))
        self.assertIsNone(fix["offline"])
        self.assertEqual(fix["checks"]["reboot"]["status"], "done")

    def test_never_reboot_is_manual(self):
        r = Runner()
        s = self.settings("11:30")
        s["reboot"] = "never"
        fix = r.tick(win_agent([REBOOT]), settings=s)
        self.assertEqual(fix["checks"]["reboot"]["status"], "manual")
        self.assertFalse(r.db.cmds)


class CveTest(unittest.TestCase):
    ITEMS = [{"id": "CVE-1", "package": "openssl", "binaries": ["libssl3"], "severity": "critical", "kev": True},
             {"id": "CVE-2", "package": "curl", "severity": "critical", "kev": False},
             {"id": "CVE-3", "package": "zlib", "severity": "high", "kev": False}]

    def test_plan(self):
        states, esc, seen = vulnfix.cve_plan(self.ITEMS, {}, {}, NOW)
        self.assertEqual(esc, [])                            # frisch: erst einmal patchen lassen
        self.assertEqual(states["openssl|CVE-1"]["state"], "waiting")
        later = NOW + timedelta(hours=13)
        states, esc, _ = vulnfix.cve_plan(self.ITEMS, {}, seen, later)
        self.assertEqual(esc, ["openssl|CVE-1"])             # KEV nach 12 h
        states, esc, _ = vulnfix.cve_plan(self.ITEMS, {}, seen, NOW + timedelta(hours=49))
        self.assertEqual(esc, ["openssl|CVE-1", "curl|CVE-2"])
        # fehlgeschlagenes Update: sofort melden; abgelehntes: nie
        states, esc, _ = vulnfix.cve_plan(self.ITEMS, {"libssl3": {"status": "failed", "error": "dpkg"},
                                                       "curl": {"status": "rejected"}}, seen, NOW)
        self.assertEqual(esc, ["openssl|CVE-1"])
        self.assertIn("dpkg", states["openssl|CVE-1"]["note"])
        self.assertEqual(states["curl|CVE-2"]["state"], "declined")
        states, _, _ = vulnfix.cve_plan(self.ITEMS, {"zlib": {"status": "needs_approval"}}, seen, NOW)
        self.assertEqual(states["zlib|CVE-3"]["state"], "approval")

    def test_kernel(self):
        it = {"id": "CVE-9", "package": "linux", "binaries": ["linux-image-7.0.0-22-generic"], "kernel": True,
              "severity": "critical", "kev": False}

        def state(patches, item=it, now=NOW, seen=None):
            states, esc, _ = vulnfix.cve_plan([item], patches, seen or {}, now)
            return states["linux|CVE-9"], esc
        self.assertEqual(state({"linux-image-generic": {"status": "auto"}})[0]["state"], "patching")
        self.assertEqual(state({"linux-generic-hwe-24.04": {"status": "needs_approval"}})[0]["state"], "approval")
        # ein früher erledigtes Kernel-Update zählt nicht als installiert
        self.assertEqual(state({"linux-image-generic": {"status": "installed"}})[0]["state"], "waiting")
        self.assertEqual(state({"linux-firmware": {"status": "auto"}})[0]["state"], "waiting")
        ready = {**it, "kernel_ready": "7.0.0-25.25"}
        st, esc = state({"linux-image-generic": {"status": "installed"}}, ready)
        self.assertEqual((st["state"], esc), ("reboot", []))
        self.assertIn("7.0.0-25.25", st["note"])
        _, esc = state({}, ready, NOW + timedelta(hours=49), {"linux|CVE-9": rmm.iso(NOW)})
        self.assertEqual(esc, ["linux|CVE-9"])               # Neustart bleibt aus: melden

    def test_patch_states_rpm_arch(self):
        st = vulnfix.patch_states([("openssl-libs.x86_64", "installed", None), ("openssl-libs.i686", "failed", "x"),
                                   ("kernel.x86_64", "auto", None), ("python3.12", "auto", None)])
        self.assertEqual(set(st), {"openssl-libs", "kernel", "python3.12"})
        self.assertEqual(st["openssl-libs"]["status"], "failed")

    def test_alerts_only_when_escalated(self):
        cve = {"items": self.ITEMS}
        cfg = {"checks": [SMB, BITLOCKER, dict(BITLOCKER, key="secure_boot", severity="high")],
               "eol": {"name": "Windows 10", "until": "2025-10-14", "ended": True}}
        fix = {"checks": {}, "escalated": ["curl|CVE-2"], "cves": {"curl|CVE-2": {"note": "Seit 50 h offen."}}}
        f = vulns.alert_findings(cve, cfg, fix, "windows", CFG)
        # SMBv1 wird automatisch behoben, BitLocker (mittel) ist nur Hinweis
        self.assertEqual(set(f), {"vuln:critical", "vuln:eol", "vuln:cfg:secure_boot"})
        self.assertIn("braucht dich", f["vuln:cfg:secure_boot"][1])
        self.assertIn("50 h", f["vuln:critical"][1])
        fix["checks"]["smb1"] = {"status": "failed", "error": "Zugriff verweigert"}
        f = vulns.alert_findings(cve, cfg, fix, "windows", CFG)
        self.assertIn("fehlgeschlagen", f["vuln:cfg:smb1"][1])
        # Behebung aus: alles wie früher
        f = vulns.alert_findings(cve, cfg, fix, "windows", {**CFG, "autofix": False})
        self.assertEqual(set(f), {"vuln:kev", "vuln:critical", "vuln:eol", "vuln:cfg:smb1", "vuln:cfg:secure_boot"})

    def test_scan_queued_for_waiting(self):
        r = Runner()
        agent = Agent(id=2, agent_uid="l1", hostname="srv", platform="linux", rmm_last_seen=NOW,
                      vulns={"cve": {"items": self.ITEMS}, "config": {"checks": []}})
        scan = mock.AsyncMock(return_value=[1])
        with mock.patch.object(patchmgmt, "queue_scan", scan):
            fix = r.tick(agent)
            r.tick(agent, NOW + timedelta(hours=1))
        self.assertEqual(scan.call_count, 1)                 # höchstens alle 6 h
        self.assertEqual(len(fix["cves"]), 3)
        pub = vulns.public(agent)
        self.assertEqual(pub["cve"]["items"][0]["fix"]["state"], "waiting")


if __name__ == "__main__":
    unittest.main()
