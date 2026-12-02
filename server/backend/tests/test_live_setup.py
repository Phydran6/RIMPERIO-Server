# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Einrichtungs-Skript der Live-Sitzung (TightVNC)
# ==============================================================================
"""Live-Sitzung vorbereiten: python -m unittest discover -s tests (in server/backend).

Ohne Windows laesst sich das PowerShell-Skript nicht ausfuehren; geprueft wird,
dass es vollstaendig eingesetzt ist und keinen Weg mehr enthaelt, auf dem es
stumm haengen oder ohne Grund scheitern kann.
"""

import re
import unittest
from unittest import mock

from app import remote


class LiveSetupScript(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(remote, "vnc_password", return_value="Ab3dE6gH"):
            self.script = remote.live_setup_script("agent-1")

    def test_placeholders_filled(self):
        self.assertNotIn("__PW", self.script)
        self.assertIn("$pw = 'Ab3dE6gH'", self.script)
        m = re.search(r"\[byte\[\]\]\(([0-9,]+)\)", self.script)
        self.assertIsNotNone(m)
        self.assertEqual(len(m.group(1).split(",")), 8)

    def test_no_control_interface_call(self):
        # "tvnserver -controlservice" zeigt bei Fehlern ein Fenster, das als
        # SYSTEM niemand wegklickt - das Skript hing dann ohne Meldung.
        code = "\n".join(l for l in self.script.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotIn("-controlservice", code)
        self.assertIn("Stop-Service -Name tvnserver", code)

    def test_errors_are_reported(self):
        self.assertIn('Write-Output "FEHLER: ', self.script)
        self.assertIn("exit 1", self.script)
        self.assertIn("/l*v", self.script)                     # MSI-Protokoll fuer die Fehlermeldung
        self.assertIn("$ProgressPreference = 'SilentlyContinue'", self.script)
        self.assertNotRegex(self.script, r"\$args\s*=")          # $args ist eine automatische Variable
        self.assertTrue(self.script.rstrip().endswith("}"))
        self.assertIn("'LIVE_READY'", self.script)

    def test_braces_balanced(self):
        code = re.sub(r"'[^'\n]*'", "''", self.script)          # Klammern in Strings zaehlen nicht
        code = re.sub(r'"[^"\n]*"', '""', code)
        self.assertEqual(code.count("{"), code.count("}"))
        self.assertEqual(code.count("("), code.count(")"))


if __name__ == "__main__":
    unittest.main()
