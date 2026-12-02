# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: ausgeschaltet ist nicht ausgefallen (Offline-Alarm)
# ==============================================================================
"""Offline-Regeln ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest
from datetime import datetime, timedelta

from app import rmm
from app.models import Agent

NOW = datetime.utcnow()
TH = {**rmm.DEFAULT_THRESHOLDS}          # offline_after 300 s, Frist 30 min, Arbeitsplatz 0 h


def agent(os="Microsoft Windows 11 Pro", platform="windows", seen_min=10, bye_min=None,
          reason="shutdown", mode=None) -> Agent:
    seen = NOW - timedelta(minutes=seen_min)
    return Agent(hostname="pc1", os=os, platform=platform, rmm_last_seen=seen,
                 goodbye_at=(NOW - timedelta(minutes=bye_min)) if bye_min is not None else None,
                 goodbye_reason=reason, offline_alert=mode)


class RoleTest(unittest.TestCase):
    def test_roles(self):
        self.assertEqual(rmm.device_role(agent()), "workstation")
        self.assertEqual(rmm.device_role(agent(os="Microsoft Windows Server 2022 Standard")), "server")
        self.assertEqual(rmm.device_role(agent(os="macOS 15", platform="darwin")), "workstation")
        self.assertEqual(rmm.device_role(agent(os="Debian 12", platform="linux")), "server")

    def test_override(self):
        self.assertEqual(rmm.offline_mode(agent(mode="server")), "server")
        self.assertEqual(rmm.offline_mode(agent(mode="auto")), "workstation")
        self.assertEqual(rmm.offline_mode(agent(mode="quatsch")), "workstation")


class WorkstationTest(unittest.TestCase):
    def test_switched_off_never_alarms(self):
        a = agent(seen_min=600, bye_min=599)
        self.assertEqual(rmm.power_state(a, 300), "off")
        self.assertIsNone(rmm.offline_alarm(a, TH, NOW))

    def test_silent_default_no_alarm(self):
        a = agent(seen_min=60 * 24 * 3)
        self.assertEqual(rmm.power_state(a, 300), "offline")
        self.assertIsNone(rmm.offline_alarm(a, TH, NOW))

    def test_silent_with_hours_limit(self):
        th = {**TH, "workstation_offline_hours": 24}
        self.assertIsNone(rmm.offline_alarm(agent(seen_min=60 * 23), th, NOW))
        sev, text = rmm.offline_alarm(agent(seen_min=60 * 25), th, NOW)
        self.assertEqual(sev, "warning")
        self.assertIn("24 h", text)
        # ...aber nicht, wenn er sich abgemeldet hat
        self.assertIsNone(rmm.offline_alarm(agent(seen_min=60 * 25, bye_min=60 * 25), th, NOW))

    def test_online_after_goodbye(self):
        # Wieder eingecheckt nach der Abmeldung: online, nicht mehr "aus"
        a = agent(seen_min=0, bye_min=60)
        self.assertEqual(rmm.power_state(a, 300), "online")
        self.assertFalse(rmm.said_goodbye(a))


class ServerTest(unittest.TestCase):
    OS = "Microsoft Windows Server 2022 Standard"

    def test_silent_alarms_after_offline_after(self):
        self.assertIsNone(rmm.offline_alarm(agent(os=self.OS, seen_min=2), TH, NOW))
        sev, text = rmm.offline_alarm(agent(os=self.OS, seen_min=10), TH, NOW)
        self.assertEqual(sev, "critical")
        self.assertIn("ohne sich abzumelden", text)

    def test_reboot_grace(self):
        self.assertIsNone(rmm.offline_alarm(agent(os=self.OS, seen_min=20, bye_min=20), TH, NOW))
        sev, text = rmm.offline_alarm(agent(os=self.OS, seen_min=40, bye_min=40), TH, NOW)
        self.assertEqual(sev, "critical")
        self.assertIn("nicht zurück", text)

    def test_checkin_overlapping_goodbye_still_counts(self):
        a = agent(os=self.OS, seen_min=10)
        a.goodbye_at = a.rmm_last_seen - timedelta(seconds=10)
        self.assertTrue(rmm.said_goodbye(a))
        a.goodbye_at = a.rmm_last_seen - timedelta(minutes=5)
        self.assertFalse(rmm.said_goodbye(a))

    def test_never(self):
        self.assertIsNone(rmm.offline_alarm(agent(os=self.OS, seen_min=600, mode="never"), TH, NOW))

    def test_workstation_forced_to_server(self):
        self.assertIsNotNone(rmm.offline_alarm(agent(seen_min=10, mode="server"), TH, NOW))


class PublicTest(unittest.TestCase):
    def test_fields(self):
        out = rmm.agent_public(agent(seen_min=600, bye_min=600, reason="sleep"), TH)
        self.assertEqual(out["power_state"], "off")
        self.assertEqual(out["goodbye_reason"], "sleep")
        self.assertTrue(out["offline_expected"])
        self.assertFalse(out["online"])
        srv = rmm.agent_public(agent(os=ServerTest.OS, seen_min=10), 300)
        self.assertFalse(srv["offline_expected"])


if __name__ == "__main__":
    unittest.main()
