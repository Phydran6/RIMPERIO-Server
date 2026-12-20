# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: Tests - Terminal ueber SSH (Schluessel nur im Speicher, Pruefung
#               des Server-Schluessels, Haertung mit Probe und Rueckfall)
# ==============================================================================
import asyncio
import re
import unittest
from unittest import mock

from app import hostd, hostterm, shell

# Dieselbe Regel wie im Host-Helfer (agent/internal/hostd/terminal.go, reSSHKey).
RE_KEY = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/]{60,80}={0,2}( [A-Za-z0-9._@-]{0,60})?$")


def run(coro):
    return asyncio.run(coro)


class KeyTest(unittest.TestCase):
    def test_new_key_matches_hostd_rule(self):
        pkey, public = hostterm.new_key()
        self.assertRegex(public, RE_KEY)
        self.assertEqual(pkey.get_name(), "ssh-ed25519")
        self.assertEqual(public.split()[1], pkey.get_base64())
        # Jede Sitzung bekommt einen eigenen Schluessel.
        self.assertNotEqual(public, hostterm.new_key()[1])

    def test_pinned_policy(self):
        import paramiko
        pkey, public = hostterm.new_key()
        policy = hostterm._pinned_policy([public, "ssh-rsa AAAAB3"])
        policy.missing_host_key(None, "h", pkey)        # bekannt: kein Fehler
        other, _ = hostterm.new_key()
        with self.assertRaises(paramiko.SSHException):
            policy.missing_host_key(None, "h", other)
        with self.assertRaises(paramiko.SSHException):
            hostterm._pinned_policy([]).missing_host_key(None, "h", pkey)

    def test_target(self):
        self.assertEqual(hostterm._target({"host": "host-gateway", "port": 22}),
                         (hostterm.HOST_GATEWAY, 22))
        self.assertEqual(hostterm._target({"host": "192.168.1.5", "port": 2222}), ("192.168.1.5", 2222))


class StatusTest(unittest.TestCase):
    def setUp(self):
        hostterm.forget_status()

    def test_without_hostd(self):
        with mock.patch.object(hostd, "available", return_value=False):
            info = run(hostterm.status())
        self.assertFalse(info["available"])
        self.assertIn("Host-Helfer", info["problem"])

    def test_old_hostd(self):
        with mock.patch.object(hostd, "available", return_value=True), \
                mock.patch.object(hostd, "call", side_effect=hostd.HostdError('unbekannte Aktion: "terminal.status"')):
            info = run(hostterm.status())
        self.assertIn("älter", info["problem"])

    def test_availability_ssh(self):
        status = {"available": True, "problem": "",
                  "account": {"user": "anna", "sudo": "password", "password": "set"},
                  "sshd": {"password_authentication": "yes", "permit_root_login": "no"},
                  "totp": {"enabled": True, "module": True}}
        with mock.patch.object(shell, "_host_shell_possible", return_value=False), \
                mock.patch.object(hostterm, "status", mock.AsyncMock(return_value=status)):
            av = run(shell.availability())
        self.assertTrue(av["available"])
        self.assertEqual(av["mode"], "ssh")
        self.assertIn("anna", av["warning"])
        self.assertIn("Code", av["warning"])
        self.assertEqual(av["terminal"]["user"], "anna")

    def test_availability_problem(self):
        status = {"available": False, "problem": "anna ist in der Gruppe docker"}
        with mock.patch.object(shell, "_host_shell_possible", return_value=False), \
                mock.patch.object(hostterm, "status", mock.AsyncMock(return_value=status)):
            av = run(shell.availability())
        self.assertFalse(av["available"])
        self.assertIn("Gruppe docker", av["reason"])

    def test_disabled(self):
        with mock.patch.object(shell, "ENABLED", False):
            self.assertFalse(run(shell.availability())["available"])
            with self.assertRaises(PermissionError):
                run(shell.open_session("admin"))


class HardenTest(unittest.TestCase):
    def setUp(self):
        hostterm.forget_status()

    def test_no_change_when_probe_fails_before(self):
        call = mock.AsyncMock()
        with mock.patch.object(hostterm, "probe", mock.AsyncMock(return_value=(False, "kaputt"))), \
                mock.patch.object(hostd, "call", call):
            with self.assertRaises(hostterm.TerminalError):
                run(hostterm.harden("strict", "admin"))
        call.assert_not_called()

    def test_rollback_when_probe_fails_after(self):
        call = mock.AsyncMock(return_value={})
        probe = mock.AsyncMock(side_effect=[(True, "anna"), (False, "abgelehnt")])
        with mock.patch.object(hostterm, "probe", probe), mock.patch.object(hostd, "call", call):
            with self.assertRaises(hostterm.TerminalError) as ctx:
                run(hostterm.harden("strict", "admin", confirm=True))
        self.assertIn("zurückgenommen", str(ctx.exception))
        modes = [c.kwargs.get("mode") for c in call.call_args_list]
        self.assertEqual(modes, ["strict", "default"])
        self.assertTrue(call.call_args_list[0].kwargs.get("confirm"))

    def test_default_without_probe(self):
        call = mock.AsyncMock(return_value={"sshd": {}})
        probe = mock.AsyncMock()
        with mock.patch.object(hostterm, "probe", probe), mock.patch.object(hostd, "call", call):
            run(hostterm.harden("default", "admin"))
        probe.assert_not_called()

    def test_bad_mode(self):
        with self.assertRaises(hostterm.TerminalError):
            run(hostterm.harden("aus", "admin"))


class SshChannelTest(unittest.TestCase):
    def test_read_states(self):
        chan = mock.Mock()
        chan.recv_ready.return_value = True
        chan.recv.return_value = b"hallo"
        conn = hostterm.SshChannel(mock.Mock(), chan, "anna")
        self.assertEqual(conn.read(10), b"hallo")
        chan.recv_ready.return_value = False
        chan.recv_stderr_ready.return_value = False
        chan.closed = False
        chan.exit_status_ready.return_value = False
        chan.eof_received = False
        self.assertEqual(conn.read(10), b"")
        chan.exit_status_ready.return_value = True
        self.assertIsNone(conn.read(10))


if __name__ == "__main__":
    unittest.main()
