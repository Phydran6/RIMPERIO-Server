# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: RAID-Auswertung und quittierbare Alarme
# ==============================================================================
"""RAID-Bericht → Alarme, Quittieren, Erinnerungen - ohne Datenbank."""

import unittest
from datetime import datetime, timedelta

from app import raid, rmm
from app.models import Agent, RmmAlert


def report(*arrays, sources=None, unmonitored=None):
    return {"arrays": list(arrays), "sources": sources if sources is not None else
            sorted({a["source"] for a in arrays}), "unmonitored": unmonitored or []}


def arr(name, state, source="mdadm", **kw):
    return {"source": source, "name": name, "state": state, "level": kw.pop("level", "raid1"), **kw}


class EvaluateTest(unittest.TestCase):
    def test_ok_raises_nothing(self):
        findings, known, covered = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "checking")), None)
        self.assertEqual(findings, {})
        self.assertEqual(set(known), {"raid:mdadm:md0", "raid:mdadm:md1"})
        self.assertEqual(covered, {"raid:mdadm:md0", "raid:mdadm:md1"})

    def test_degraded_and_failed_are_critical(self):
        r = report(arr("md0", "degraded", members=[{"name": "sdb1", "state": "failed"}]),
                   arr("c0/v0", "failed", source="perccli", controller="PERC H730P", raw="OfLn"))
        findings, _, _ = raid.evaluate("srv", r, None)
        sev, text, extra = findings["raid:mdadm:md0"]
        self.assertEqual(sev, "critical")
        self.assertIn("eingeschränkt", text)
        self.assertIn("sdb1 defekt", text)
        self.assertEqual(extra["array"]["name"], "md0")
        sev, text, _ = findings["raid:perccli:c0/v0"]
        self.assertEqual(sev, "critical")
        self.assertIn("AUSGEFALLEN", text)
        self.assertIn("PERC H730P", text)

    def test_rebuilding_is_warning_with_progress(self):
        findings, _, _ = raid.evaluate("srv", report(arr("tank", "rebuilding", source="zfs", progress=41.7)), None)
        sev, text, _ = findings["raid:zfs:tank"]
        self.assertEqual(sev, "warning")
        self.assertIn("42 %", text)

    def test_vanished_array_is_critical_only_if_source_was_read(self):
        _, known, _ = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "ok")), None)
        prev = {"known": known}
        findings, known2, covered = raid.evaluate("srv", report(arr("md0", "ok")), prev)
        self.assertEqual(findings["raid:mdadm:md1"][0], "critical")
        self.assertIn("nicht mehr gefunden", findings["raid:mdadm:md1"][1])
        self.assertIn("raid:mdadm:md1", known2)
        self.assertIn("raid:mdadm:md1", covered)
        # Quelle diesmal nicht gelesen (z. B. Hilfsskript fehlte): kein Alarm, keine Entwarnung
        findings, _, covered = raid.evaluate("srv", report(sources=[]), prev)
        self.assertEqual(findings, {})
        self.assertNotIn("raid:mdadm:md0", covered)

    def test_unmonitored_controller_warns(self):
        r = report(sources=["mdadm"], unmonitored=[{"controller": "HPE Smart Array (hpsa)",
                                                    "hint": "Werkzeug ssacli nicht gefunden"}])
        findings, _, _ = raid.evaluate("srv", r, None)
        sev, text, _ = findings["raid-gap:HPE Smart Array (hpsa)"]
        self.assertEqual(sev, "warning")
        self.assertIn("nicht überwacht", text)

    def test_long_names_fit_kind_column(self):
        key = raid.array_key(arr("x" * 300, "ok"))
        self.assertLessEqual(len(key), 128)

    def test_summary_and_forget(self):
        self.assertEqual(raid.summary(report(arr("a", "ok"), arr("b", "rebuilding")))["state"], "rebuilding")
        self.assertIsNone(raid.summary(report())["state"])
        _, known, _ = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "ok")), None)
        agent = Agent(hostname="srv", raid={"report": report(arr("md0", "ok")), "known": known})
        self.assertFalse(raid.forget(agent, "raid:mdadm:md0"))   # noch da: nicht vergessen
        self.assertTrue(raid.forget(agent, "raid:mdadm:md1"))
        self.assertNotIn("raid:mdadm:md1", agent.raid["known"])
        info = raid.public(agent)
        self.assertEqual(info["missing"], [])


class AckTest(unittest.TestCase):
    def test_open_semantics(self):
        now = datetime.utcnow()
        active = RmmAlert(kind="cpu", severity="warning", active=True)
        self.assertTrue(rmm.is_open(active))
        gone_warn = RmmAlert(kind="cpu", severity="warning", active=False, resolved_at=now)
        self.assertFalse(rmm.is_open(gone_warn))
        # Kritisch, von selbst erledigt, nie quittiert: bleibt offen
        gone_crit = RmmAlert(kind="raid:mdadm:md0", severity="critical", active=False, resolved_at=now)
        self.assertTrue(rmm.is_open(gone_crit))
        rmm.acknowledge(gone_crit, "anna", "  Platte getauscht  ")
        self.assertFalse(rmm.is_open(gone_crit))
        self.assertEqual(gone_crit.acknowledged_by, "anna")
        self.assertEqual(gone_crit.ack_note, "Platte getauscht")

    def test_reminder(self):
        now = datetime.utcnow()
        a = RmmAlert(kind="raid:zfs:tank", severity="critical", active=True,
                     created_at=now - timedelta(hours=13), notified_at=now - timedelta(hours=13))
        self.assertTrue(rmm.reminder_due(a, 12, now))
        self.assertFalse(rmm.reminder_due(a, 0, now))           # abgeschaltet
        a.notified_at = now - timedelta(hours=1)
        self.assertFalse(rmm.reminder_due(a, 12, now))
        a.notified_at = now - timedelta(hours=13)
        rmm.acknowledge(a, "anna")
        self.assertFalse(rmm.reminder_due(a, 12, now))           # quittiert: Ruhe
        w = RmmAlert(kind="cpu", severity="warning", active=True, created_at=now - timedelta(days=2))
        self.assertFalse(rmm.reminder_due(w, 12, now))           # nur kritische

    def test_categories(self):
        self.assertEqual(rmm.alert_category("raid:mdadm:md0"), "raid")
        self.assertEqual(rmm.alert_category("raid-gap:PERC"), "raid")
        self.assertEqual(rmm.alert_category("check:4"), "check")
        self.assertEqual(rmm.alert_category("disk"), "threshold")
        self.assertEqual(rmm.alert_category("offline"), "offline")
        self.assertEqual(rmm.alert_category("snmp:3:down", None), "snmp")
        self.assertEqual(rmm._event("raid:zfs:tank"), "rmm_raid")
        self.assertIn("remind_hours", rmm.DEFAULT_THRESHOLDS)


if __name__ == "__main__":
    unittest.main()
