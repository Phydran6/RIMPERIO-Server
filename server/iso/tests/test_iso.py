# ---------------------------------------------------------------------------
# Datei:        server/iso/tests/test_iso.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.20.12.00.00
# Beschreibung: Tests fuer die Teile des Appliance-ISO, die ohne VM laufen:
#               Plattenauswahl und Speicherlayout (early.py), Eingabepruefung
#               und Code-Sperre des Web-Assistenten (webwizard.py),
#               daemon.json aus user-data (userns-remap ab Werk).
#
#   python3 -m unittest discover -s server/iso/tests
# ---------------------------------------------------------------------------
"""Tests fuer server/iso (nur Standardbibliothek)."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "autoinstall"))
sys.path.insert(0, os.path.join(HERE, "..", "appliance"))
sys.dont_write_bytecode = True

import early  # noqa: E402
import webwizard  # noqa: E402

GB = 10 ** 9


def lsblk(*devs):
    return json.dumps({"blockdevices": [
        {"name": n, "size": size, "type": t, "ro": False, "rm": False, "tran": tran}
        for n, size, t, tran in devs]})


class DiskSelectionTest(unittest.TestCase):
    def run_disks(self, raw, media=""):
        def fake(cmd, **_):
            out = raw if cmd[0] == "lsblk" and "-J" in cmd else media
            return mock.Mock(stdout=out, returncode=0)
        with mock.patch.object(early.subprocess, "run", side_effect=fake):
            return early.disks()

    def test_diskette_und_kleines_zaehlen_nicht(self):
        raw = lsblk(("fd0", 4096, "disk", None), ("vda", 32 * GB, "disk", "virtio"),
                    ("vdb", 53 * GB, "disk", "virtio"), ("sr0", 1500 * 10 ** 6, "rom", "sata"),
                    ("sdz", 2 * GB, "disk", "sata"))
        self.assertEqual([d for _, d in self.run_disks(raw)], ["/dev/vda", "/dev/vdb"])

    def test_usb_stick_wird_nie_gewaehlt(self):
        raw = lsblk(("sda", 40 * GB, "disk", "sata"), ("sdb", 64 * GB, "disk", "usb"),
                    ("sdc", 100 * GB, "disk", "sata"))
        self.assertEqual([d for _, d in self.run_disks(raw)], ["/dev/sda", "/dev/sdc"])


class StorageLayoutTest(unittest.TestCase):
    def ids(self, cfg):
        return {a["id"]: a for a in cfg["config"]}

    def test_uefi(self):
        cfg = early.storage("/dev/vda", 32 * GB, "/dev/vdb", 64 * GB, True)
        ids = self.ids(cfg)
        self.assertEqual(ids["f-esp"]["fstype"], "fat32")
        self.assertEqual(ids["f-root"]["fstype"], "ext4")
        self.assertEqual(ids["f-data"]["fstype"], "xfs")
        self.assertEqual(ids["m-data"]["path"], "/srv/rimperio")
        self.assertNotIn("p-bios", ids)
        self.assertTrue(ids["p-esp"]["grub_device"])
        self.assertFalse(ids["disk-sys"]["grub_device"])

    def test_bios(self):
        ids = self.ids(early.storage("/dev/sda", 32 * GB, "/dev/sdb", 64 * GB, False))
        self.assertEqual(ids["p-bios"]["flag"], "bios_grub")
        self.assertTrue(ids["disk-sys"]["grub_device"])
        self.assertNotIn("p-esp", ids)

    def test_lv_passen_auf_die_platte(self):
        for efi in (True, False):
            cfg = early.storage("/dev/vda", 25 * GB, "/dev/vdb", 40 * GB, efi)
            ids = self.ids(cfg)
            first = early.GIB if efi else early.MIB
            self.assertLess(ids["lv-root"]["size"] + first + 2 * early.GIB, 25 * GB)
            self.assertLess(ids["lv-data"]["size"], 40 * GB)
            self.assertEqual(ids["lv-root"]["size"] % (4 * early.MIB), 0)


class WizardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(webwizard, "STATE", self.tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        with open(os.path.join(self.tmp.name, "setup-code.sha256"), "w") as fh:
            fh.write(hashlib.sha256(b"ABCD-2345").hexdigest())
        webwizard._fails.update(count=0, total=0, until=0.0)

    def form(self, **kw):
        base = {"fqdn": "rimperio-n1.firma.local", "timezone": "Europe/Berlin", "ntp": "ntp.ubuntu.com",
                "os_password": "Abcdefghij1234567890xy", "os_password2": "Abcdefghij1234567890xy",
                "ufw": "off", "cluster": "none"}
        base.update(kw)
        return {k: [v] for k, v in base.items()}

    def test_gueltig(self):
        answers, errors = webwizard.validate(self.form())
        self.assertEqual(errors, [])
        self.assertEqual(answers["fqdn"], "rimperio-n1.firma.local")

    def test_ungueltig(self):
        for kw in ({"fqdn": "kein-fqdn"}, {"ntp": ""}, {"os_password": "kurz", "os_password2": "kurz"},
                   {"os_password2": "anders1234567890abcdef"}, {"ufw": "vielleicht"},
                   {"timezone": "Mars/Olympus"}, {"ntp": "ntp;reboot"},
                   {"fqdn": "rimperio.firma.local\nufw=on"}, {"cluster": "join\nfqdn=x"}):
            _, errors = webwizard.validate(self.form(**kw))
            self.assertTrue(errors, kw)

    def test_betriebsart_ist_pflicht(self):
        # Einzelserver und beide Cluster-Rollen sind gueltig ...
        for mode in ("none", "create", "join"):
            answers, errors = webwizard.validate(self.form(cluster=mode))
            self.assertEqual(errors, [], mode)
            self.assertEqual(answers["cluster"], mode)
        # ... ohne Wahl der Betriebsart geht es nicht weiter (kein stiller Standard).
        form = self.form()
        del form["cluster"]
        _, errors = webwizard.validate(form)
        self.assertTrue(any("Betriebsart" in e for e in errors))

    def test_erste_seite_fragt_betriebsart(self):
        handler = webwizard.Handler.__new__(webwizard.Handler)
        first = handler._main_page("csrf").decode()
        self.assertIn("Schritt 1", first)
        self.assertIn("Einzelserver (Standalone)", first)
        self.assertNotIn('name="fqdn"', first)
        second = handler._main_page("csrf", values={"cluster": "none"}).decode()
        self.assertIn('name="fqdn"', second)
        self.assertIn('name="cluster" value="none"', second)
        self.assertNotIn("rimperio-cluster init", second)
        node1 = handler._main_page("csrf", values={"cluster": "create"}).decode()
        self.assertIn("rimperio-cluster init", node1)

    def test_code_und_sperre(self):
        self.assertTrue(webwizard.check_code("abcd2345")[0])
        for _ in range(5):
            self.assertFalse(webwizard.check_code("XXXX-0000")[0])
        ok, msg = webwizard.check_code("ABCD-2345")
        self.assertFalse(ok)
        self.assertIn("Gesperrt", msg)

    def test_code_laeuft_ab(self):
        path = os.path.join(self.tmp.name, "setup-code.sha256")
        old = os.path.getmtime(path) - webwizard.CODE_TTL - 10
        os.utime(path, (old, old))
        ok, msg = webwizard.check_code("ABCD-2345")
        self.assertFalse(ok)
        self.assertIn("abgelaufen", msg)


class DockerDaemonConfigTest(unittest.TestCase):
    """user-data schreibt /etc/docker/daemon.json - als gueltiges JSON mit
    eigenem Datenordner und userns-remap (Stufe 2 des Sicherheitsumbaus)."""

    def test_daemon_json(self):
        import subprocess
        with open(os.path.join(HERE, "..", "autoinstall", "user-data"), encoding="utf-8") as fh:
            text = fh.read()
        line = next(l.strip() for l in text.splitlines() if "daemon.json" in l and "printf" in l)
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "etc", "docker"))
            subprocess.run(["sh", "-c", line.replace("/target", tmp)], check=True)
            with open(os.path.join(tmp, "etc", "docker", "daemon.json"), encoding="utf-8") as fh:
                data = json.load(fh)
        self.assertEqual(data.get("data-root"), "/srv/rimperio/docker")
        self.assertEqual(data.get("userns-remap"), "default")
        self.assertIn("chmod 755 /target/srv/rimperio", text)


if __name__ == "__main__":
    unittest.main()
