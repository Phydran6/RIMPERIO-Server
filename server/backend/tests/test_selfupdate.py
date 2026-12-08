"""Autopilot: Einordnung von Releases und Wartungsfenster (ohne Datenbank)."""

import unittest
from datetime import datetime

from app import selfupdate as s


class SelfUpdateTest(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(s.classify("0.3.0", {"tag": "v0.3.1"})["level"], "patch")
        self.assertFalse(s.classify("0.3.0", {"tag": "v0.4.0", "notes": "Neu: X"})["needs_approval"])
        self.assertTrue(s.classify("0.3.0", {"tag": "v1.0.0"})["needs_approval"])
        self.assertTrue(s.classify("0.3.0", {"tag": "v0.3.1", "notes": "[Freigabe] Umbau"})["needs_approval"])
        self.assertTrue(s.classify("0.3.0", {"tag": "v0.3.1", "notes": "behebt CVE-2026-0001"})["security"])

    def test_window(self):
        w = {"days": list(range(7)), "start": "03:00", "end": "05:00", "tz": "Europe/Berlin"}
        self.assertTrue(s.in_window(w, datetime(2026, 11, 28, 2, 30)))     # 03:30 Berlin
        self.assertFalse(s.in_window(w, datetime(2026, 11, 28, 12, 0)))
        night = {**w, "start": "22:00", "end": "02:00"}
        self.assertTrue(s.in_window(night, datetime(2026, 11, 28, 23, 30)))  # 00:30 Berlin

    def test_reminder_due(self):
        cfg = {"daily_reminder": True, "reminder_time": "09:00", "window": {"tz": "Europe/Berlin"}}
        morning = datetime(2026, 11, 30, 7, 30)                              # 08:30 Berlin
        later = datetime(2026, 11, 30, 8, 15)                                # 09:15 Berlin
        self.assertIsNone(s.reminder_due(cfg, None, morning))
        self.assertEqual(s.reminder_due(cfg, None, later), "2026-11-30")
        self.assertEqual(s.reminder_due(cfg, "2026-11-29", later), "2026-11-30")
        self.assertIsNone(s.reminder_due(cfg, "2026-11-30", later))          # heute schon erinnert
        self.assertIsNone(s.reminder_due({**cfg, "daily_reminder": False}, None, later))
        # Tageswechsel zaehlt in der Zeitzone des Fensters: 08:30 UTC = 09:30 Berlin
        self.assertEqual(s.reminder_due(cfg, "2026-11-30", datetime(2026, 12, 1, 8, 30)), "2026-12-01")
        self.assertIsNone(s.reminder_due(cfg, "2026-11-30", datetime(2026, 11, 30, 23, 30)))  # 00:30, zu frueh

    def test_base_image_from_last_stage(self):
        df = "FROM node:24-alpine AS builder\nRUN x\nFROM --platform=linux/amd64 nginx:alpine\n"
        self.assertEqual(s._FROM.findall(df)[-1], "nginx:alpine")

    def test_due(self):
        self.assertTrue(s._due(None, 6))
        self.assertFalse(s._due(datetime.utcnow().isoformat() + "Z", 6))
        self.assertTrue(s._due("2020-01-01T00:00:00Z", 6))

    def test_new_security_defaults(self):
        for k in ("host_security", "host_reboot", "images_now", "base_images"):
            self.assertTrue(s.DEFAULT[k], k)


if __name__ == "__main__":
    unittest.main()
