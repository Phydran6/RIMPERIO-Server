# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Hardware-Zustand und Asset-Liste
# ==============================================================================
"""Hardware-Bericht → Alarme, Entwarnung nur bei gelesener Quelle - ohne Datenbank."""

import unittest

from app import hwhealth, rmm
from app.models import Agent


def ev(kind, key, sev="warning", title="Problem", **kw):
    return {"kind": kind, "key": key, "severity": sev, "title": title, **kw}


class HwHealthTest(unittest.TestCase):
    def test_alert_kind_stable_and_short(self):
        self.assertEqual(hwhealth.alert_kind(ev("disk", "disk:S3Z1")), "hw:disk:disk:S3Z1")
        long_key = "pnp:" + "PCI\\VEN_8086&DEV_1234&SUBSYS_" * 10
        k = hwhealth.alert_kind(ev("driver", long_key))
        self.assertLessEqual(len(k), 128)
        self.assertEqual(k, hwhealth.alert_kind(ev("driver", long_key)))
        self.assertTrue(k.startswith("hw:driver:pnp:"))
        self.assertNotEqual(k, hwhealth.alert_kind(ev("driver", long_key + "x")))

    def test_evaluate(self):
        rep = {"events": [ev("memory", "edac:ue:mc0", "critical", "RAM kaputt", detail="DIMM A1"),
                          ev("disk", "disk:X", "info", "Sektoren"), {"kind": "x"}]}
        f = hwhealth.evaluate(rep)
        self.assertEqual(set(f), {"hw:memory:edac:ue:mc0", "hw:disk:disk:X"})
        self.assertEqual(f["hw:memory:edac:ue:mc0"][0], "critical")
        self.assertIn("DIMM A1", f["hw:memory:edac:ue:mc0"][1])
        self.assertEqual(f["hw:disk:disk:X"][0], "warning")

    def test_covered_only_by_read_source(self):
        self.assertTrue(hwhealth.covered_by("hw:disk:disk:X", {"smart"}))
        self.assertFalse(hwhealth.covered_by("hw:disk:disk:X", {"kernel-log"}))
        self.assertTrue(hwhealth.covered_by("hw:disk:klog:disk:x:sdb", {"kernel-log"}))
        self.assertTrue(hwhealth.covered_by("hw:driver:pnp:PCI\\X", {"eventlog", "pnp"}))
        self.assertFalse(hwhealth.covered_by("hw:crash:bugcheck", {"pnp"}))
        self.assertFalse(hwhealth.covered_by("hw:other:unbekannt", {"smart", "eventlog"}))

    def test_summary(self):
        self.assertIsNone(hwhealth.summary(None)["state"])
        s = hwhealth.summary({"events": [ev("disk", "a"), ev("memory", "b", "critical")],
                              "disks": [{"health": "ok"}, {"health": "failed"}]})
        self.assertEqual((s["state"], s["critical"], s["disks_bad"]), ("critical", 1, 1))
        self.assertEqual(hwhealth.summary({"events": [], "disks": []})["state"], "ok")

    def test_event_and_category(self):
        self.assertEqual(rmm._event("hw:disk:disk:X"), "rmm_hardware")
        self.assertEqual(rmm.alert_category("hw:disk:disk:X"), "hardware")

    def test_fleet_row(self):
        a = Agent(agent_uid="u1", hostname="srv1", site=None, platform="linux", os="Debian 12",
                  inventory={"cpu_model": "x", "mem_total_mb": 8192, "specs": {
                      "manufacturer": "Dell Inc.", "model": "R640", "serial": "ABC",
                      "cpus": [{"name": "Xeon", "cores": 16}, {"name": "Xeon", "cores": 16}],
                      "memory_mb": 65536, "memory": [{"size_mb": 32768}, {"size_mb": 32768}],
                      "disks": [{"model": "SSD", "size_gb": 480.1}],
                      "os": {"name": "Debian 12", "build": ""}, "bios": {"vendor": "Dell", "version": "2.17"},
                      "security": {"tpm": "2.0", "encryption": ["luks: root"]}}},
                  hwhealth={"summary": {"state": "warning"}})
        r = hwhealth.fleet_row(a)
        self.assertEqual((r["serial"], r["cpu"], r["cores"], r["memory_gb"]), ("ABC", "2× Xeon", 32, 64.0))
        self.assertEqual((r["memory_modules"], r["site"], r["health"]), (2, "Standard", "warning"))
        self.assertIn("SSD 480 GB", r["disks"])
        empty = hwhealth.fleet_row(Agent(agent_uid="u2", hostname="h", inventory=None))
        self.assertFalse(empty["has_specs"])


if __name__ == "__main__":
    unittest.main()
