# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: SSH-Härtung über den Agent (Angaben, Skript,
#               Auswertung, Fristen, Fehlermeldungen)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import base64
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app import sshharden as sh

CA = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIG5RnkGDFKfuylSbiQMjqDtgnC6Yk5g81T5YTyTUCoGt"
NOW = datetime(2026, 12, 22, 12, 0, 0)

STATUS_OUT = """@@sshd=yes
@@rimperio_server=no
@@include=yes
@@hardened=strict
@@ca=%s
@@password_authentication=no
@@kbd_interactive=no
@@permit_root_login=no
@@trusted_user_ca_keys=/etc/ssh/rimperio_agent_ca.pub
@@key_accounts=alice,bob
@@root_keys=no
@@rollback_pending=yes
""" % CA


def agent(platform="linux", state=None, inventory=None):
    return SimpleNamespace(platform=platform, hostname="srv1", agent_uid="u-srv1",
                           extra_data={"ssh_harden": state} if state else {}, inventory=inventory or {})


def cmd(status, code=None, out="", err=""):
    return SimpleNamespace(status=status, exit_code=code, stdout=out, stderr=err)


def state(op="apply", status="queued", **kw):
    return {"job": {"op": op, "level": "strict", "status": status, "command_id": 7,
                    "started_at": "2026-12-22T11:59:00Z", **kw}}


class ArgsTest(unittest.TestCase):
    def test_apply_with_ca(self):
        args = sh.helper_args("apply", "strict", CA, force=True)
        self.assertEqual(args[:3], ["ssh-harden", "apply", "strict"])
        self.assertEqual(base64.b64decode(args[4]).decode(), CA)
        self.assertEqual(args[-1], "--confirm")

    def test_rejects(self):
        for bad in (("apply", "all", ""), ("apply", "strict", "ssh-rsa AAAAB3Nza x"),
                    ("apply", "strict", CA + "; reboot"), ("purge", "", "")):
            with self.assertRaises(sh.HardenError):
                sh.helper_args(*bad)

    def test_simple_ops(self):
        self.assertEqual(sh.helper_args("status"), ["ssh-harden", "status"])
        self.assertEqual(sh.helper_args("revert", "strict", CA, True), ["ssh-harden", "revert"])

    def test_script_quotes_and_parses(self):
        text = sh.script(sh.helper_args("apply", "keys", CA))
        self.assertIn("exec sudo -n \"$H\" 'ssh-harden' 'apply' 'keys' '--ca' '", text)
        self.assertIn("cmd_ssh_harden", text)
        if shutil.which("sh"):
            res = subprocess.run(["sh", "-n"], input=text, text=True, capture_output=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_supported(self):
        self.assertIsNone(sh.supported(agent()))
        self.assertIsNotNone(sh.supported(agent(platform="windows")))
        self.assertIsNotNone(sh.supported(agent(inventory={"appliance": {"packaged": True}})))


class ParseTest(unittest.TestCase):
    def test_parse(self):
        v = sh.parse("Hinweis\n@@result=applied\n@@offered=publickey\n" + STATUS_OUT + "@@BAD KEY=x\n")
        self.assertEqual(v["result"], "applied")
        self.assertEqual(v["ca"], CA)
        self.assertEqual(v["key_accounts"], "alice,bob")
        self.assertNotIn("BAD KEY", v)

    def test_errors(self):
        self.assertIn("älter als 0.55", sh._error(cmd("done", 4, err="@@FAIL=Das Hilfsskript ist älter als 0.55 …")))
        self.assertIn("sudo", sh._error(cmd("done", 1, err="sudo: a password is required")))
        self.assertEqual(sh._error(cmd("done", 2, err="rimperio-helper: kein sshd auf diesem Rechner")),
                         "kein sshd auf diesem Rechner")


class AdvanceTest(unittest.TestCase):
    def test_apply_with_rollback_needs_confirmation(self):
        out = "@@result=applied\n@@offered=publickey\n" + STATUS_OUT
        new = sh.advance(state(), cmd("done", 0, out), NOW)
        self.assertEqual(new["job"]["status"], "testing")
        self.assertEqual(new["job"]["offered"], "publickey")
        self.assertEqual(new["report"]["permit_root_login"], "no")
        self.assertEqual(new["job"]["rollback_at"], "2026-12-22T12:10:00Z")
        # Frist vorbei, keine Bestätigung: der Rechner hat zurückgenommen.
        later = sh.advance(new, None, NOW + timedelta(minutes=11))
        self.assertEqual(later["job"]["status"], "rolled_back")

    def test_apply_without_timer_is_final(self):
        out = "@@result=applied\n" + STATUS_OUT.replace("rollback_pending=yes", "rollback_pending=no")
        self.assertEqual(sh.advance(state(), cmd("done", 0, out), NOW)["job"]["status"], "hardened")

    def test_need_confirm(self):
        new = sh.advance(state(), cmd("done", 3, "@@need_confirm=Kein Konto hat einen SSH-Schlüssel"), NOW)
        self.assertEqual(new["job"]["status"], "need_confirm")
        self.assertIn("Kein Konto", new["job"]["error"])

    def test_failed(self):
        new = sh.advance(state(), cmd("done", 2, err="rimperio-helper: Probe fehlgeschlagen (sshd bietet: password)"), NOW)
        self.assertEqual(new["job"]["status"], "failed")
        self.assertIn("Probe fehlgeschlagen", new["job"]["error"])
        self.assertEqual(sh.advance(state(), cmd("timeout", None), NOW)["job"]["status"], "failed")

    def test_confirm_and_expired(self):
        ok = sh.advance(state("confirm"), cmd("done", 0, "@@result=confirmed\n" + STATUS_OUT), NOW)
        self.assertEqual(ok["job"]["status"], "hardened")
        late = sh.advance(state("confirm"), cmd("done", 0, "@@result=expired\n"), NOW)
        self.assertEqual(late["job"]["status"], "rolled_back")

    def test_revert_and_status(self):
        self.assertEqual(sh.advance(state("revert"), cmd("done", 0, "@@result=reverted\n"), NOW)["job"]["status"],
                         "reverted")
        s = sh.advance(state("status"), cmd("done", 0, STATUS_OUT), NOW)
        self.assertEqual(s["job"]["status"], "done")
        self.assertEqual(s["report_at"], "2026-12-22T12:00:00Z")

    def test_pending_and_running(self):
        self.assertEqual(sh.advance(state(), cmd("pending"), NOW)["job"]["status"], "queued")
        self.assertEqual(sh.advance(state(), cmd("running"), NOW)["job"]["status"], "running")
        old = sh.advance(state(), cmd("pending"), NOW + timedelta(hours=1))
        self.assertEqual(old["job"]["status"], "failed")
        self.assertEqual(sh.advance(state(), None, NOW)["job"]["status"], "failed")

    def test_finished_job_untouched(self):
        s = state(status="hardened")
        self.assertEqual(sh.advance(s, None, NOW), s)


class ViewTest(unittest.TestCase):
    def test_view(self):
        st = sh.advance(state(), cmd("done", 0, "@@result=applied\n" + STATUS_OUT), NOW)
        v = sh.view(agent(state=st), st, CA)
        self.assertTrue(v["supported"])
        self.assertTrue(v["ca_trusted"])
        self.assertEqual(v["job"]["label"], sh.STATUS_LABEL["testing"])
        self.assertEqual(v["rollback_minutes"], 10)
        self.assertFalse(sh.view(agent(state=st), st, "")["ca_trusted"])
        empty = sh.view(agent(platform="windows"))
        self.assertFalse(empty["supported"])
        self.assertIsNone(empty["job"])


if __name__ == "__main__":
    unittest.main()
