# ---------------------------------------------------------------------------
# Datei:        server/iso/tests/test_iso.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.21.57.51
# Beschreibung: Tests fuer die Teile des Appliance-ISO, die ohne VM laufen:
#               Plattenauswahl und Speicherlayout (early.py), Eingabepruefung
#               und Code-Sperre des Web-Assistenten (webwizard.py),
#               Auswahl der Module (RMM, MDM, LogM),
#               daemon.json aus user-data (userns-remap ab Werk),
#               Sicherungen vom Datentraeger uebernehmen (restore_find.py).
#
#   python3 -m unittest discover -s server/iso/tests
# ---------------------------------------------------------------------------
"""Tests fuer server/iso (nur Standardbibliothek)."""

import contextlib
import hashlib
import io
import json
import math
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "autoinstall"))
sys.path.insert(0, os.path.join(HERE, "..", "appliance"))
sys.dont_write_bytecode = True

import early  # noqa: E402
import restore_find  # noqa: E402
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


class DiskErrorTest(unittest.TestCase):
    """Passen die Platten nicht, steht der Grund auf dem Bildschirm."""
    GOOD = [(32 * GB, "/dev/sda"), (64 * GB, "/dev/sdb")]

    def test_gruende(self):
        for found, text in (([], "gefunden: 0"), (self.GOOD[:1], "gefunden: 1"),
                            ([(20 * GB, "/dev/sda"), (64 * GB, "/dev/sdb")], "/dev/sda hat 20 GB"),
                            ([(32 * GB, "/dev/sda"), (32 * GB, "/dev/sdb")], "/dev/sdb hat 32 GB")):
            with self.assertRaisesRegex(early.DiskError, text):
                early.choose(found)
        self.assertEqual(early.choose(self.GOOD), tuple(self.GOOD))

    def test_bildschirm(self):
        text = early.error_screen("Grund.", self.GOOD[:1])
        for part in ("Grund.", "/dev/sda 32 GB", "erneut pruefen", "mindestens 30 GB", "mindestens 40 GB"):
            self.assertIn(part, text)
        text.encode("ascii")
        self.assertLess(text.count("\n"), 25)
        self.assertLessEqual(max(map(len, text.split("\n"))), 80)

    def test_interaktiv_wird_erneut_geprueft(self):
        with mock.patch.object(early, "disks", side_effect=[self.GOOD[:1], self.GOOD]), \
                mock.patch.object(early, "ask_again") as ask, mock.patch.object(early, "say"), \
                mock.patch.object(early.subprocess, "run") as run:
            self.assertEqual(early.select_disks(True), tuple(self.GOOD))
        ask.assert_called_once()
        run.assert_called_once_with(["chvt", "1"], check=False)

    def test_unbeaufsichtigt_bricht_ab(self):
        with mock.patch.object(early, "disks", return_value=self.GOOD[:1]), \
                mock.patch.object(early, "ask_again") as ask, mock.patch.object(early, "say"), \
                self.assertRaises(SystemExit):
            early.select_disks(False)
        ask.assert_not_called()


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
            cfg = early.storage("/dev/vda", early.MIN_SYS_GB * GB, "/dev/vdb", 40 * GB, efi)
            ids = self.ids(cfg)
            first = early.GIB if efi else early.MIB
            self.assertLess(ids["lv-root"]["size"] + first + 2 * early.GIB, early.MIN_SYS_GB * GB)
            self.assertLess(ids["lv-data"]["size"], 40 * GB)
            self.assertEqual(ids["lv-root"]["size"] % (4 * early.MIB), 0)
            # Was der Installer annimmt, muss auch der Erststart annehmen: er misst
            # / mit "df -BG" (GiB, aufgerundet; ext4 braucht rund 2 % fuer sich).
            with open(os.path.join(HERE, "..", "appliance", "rimperio-appliance.sh"), encoding="utf-8") as fh:
                need = int(re.search(r"^MIN_SYS_GB=(\d+)$", fh.read(), re.M).group(1))
            self.assertGreaterEqual(math.ceil(ids["lv-root"]["size"] * 0.98 / early.GIB), need)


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
                "ufw": "off", "cluster": "none", "modules": "rmm"}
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

    def test_module(self):
        """Eines, zwei oder alle - aber nie keines."""
        for chosen, want in ((["mdm"], "mdm"), (["logs", "rmm"], "rmm,logs"),
                             (["rmm", "mdm", "logs"], "rmm,mdm,logs")):
            answers, errors = webwizard.validate({**self.form(), "modules": chosen})
            self.assertEqual(errors, [])
            self.assertEqual(answers["modules"], want)
        for chosen in ([], ["crm"], ["rmm", "mdm\nufw=on"]):
            _, errors = webwizard.validate({**self.form(), "modules": chosen})
            self.assertTrue(any("Module" in e for e in errors), chosen)
        # Knoten 2 uebernimmt die Auswahl von Knoten 1.
        answers, errors = webwizard.validate({**self.form(cluster="join"), "modules": []})
        self.assertEqual(errors, [])
        self.assertNotIn("modules", answers)

    def test_module_im_formular(self):
        handler = webwizard.Handler.__new__(webwizard.Handler)
        page = handler._main_page("csrf", values={"cluster": "none"}).decode()
        self.assertEqual(page.count('name="modules"'), 3)
        self.assertEqual(page.count(" checked"), 3)
        # Nach einem Eingabefehler bleibt die Auswahl stehen.
        page = handler._main_page("csrf", ["x"], {"cluster": "none", "modules": "mdm"}).decode()
        self.assertEqual(page.count(" checked"), 1)
        self.assertNotIn('name="modules"', handler._main_page("csrf", values={"cluster": "join"}).decode())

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


class ApplianceModulesTest(unittest.TestCase):
    """rimperio-appliance.sh: Module fragen, pruefen, Firewall danach oeffnen."""

    def run_sh(self, script, stdin=""):
        path = os.path.join(HERE, "..", "appliance", "rimperio-appliance.sh")
        with open(path, encoding="utf-8") as fh:
            source = fh.read().split('case "${1:-}" in\n    firstboot)')[0]
        with tempfile.TemporaryDirectory() as tmp:
            lib = os.path.join(tmp, "lib.sh")
            with open(lib, "w", encoding="utf-8") as fh:
                fh.write(source)
            return subprocess.run(
                ["bash", "-c", f'source "$0"; STATE="{tmp}"; LOG="{tmp}/log"; touch "$STATE/os-password-set"; {script}', lib],
                input=stdin, capture_output=True, text=True, timeout=30)

    ANSWERS = 'A[fqdn]=n1.firma.local; A[timezone]=UTC; A[ntp]=ntp.ubuntu.com; '

    def test_frage(self):
        for typed, want in (("\n", "rmm,mdm,logs"), ("2\n", "mdm"), ("1 3\n", "rmm,logs"), ("x\n3\n", "logs")):
            self.assertEqual(self.run_sh("ask_modules", typed).stdout, want)

    @unittest.skipUnless(os.path.exists("/usr/share/zoneinfo/UTC"), "braucht tzdata")
    def test_pruefung(self):
        for value, want in (("", "rmm,mdm,logs"), ("mdm", "mdm"), ("rmm,logs", "rmm,logs")):
            done = self.run_sh(self.ANSWERS + f'A[modules]="{value}"; validate_answers && echo "${{A[modules]}}"')
            self.assertEqual(done.stdout.strip(), want, done.stderr)
        for value in ("crm", "rmm;reboot", "rmm,", "$(id)"):
            done = self.run_sh(self.ANSWERS + f"A[modules]='{value}'; validate_answers")
            self.assertNotEqual(done.returncode, 0, value)

    def test_firewall(self):
        stub = 'ufw() { echo "ufw $*" >> "$STATE/ufw"; }; A[ufw]=on; '
        show = '; apply_firewall >/dev/null; cat "$STATE/ufw"'
        self.assertIn("allow 514/udp", self.run_sh(stub + "A[modules]=rmm,logs" + show).stdout)
        without = self.run_sh(stub + "A[modules]=rmm,mdm" + show).stdout
        self.assertIn("allow 443/tcp", without)
        self.assertNotIn("514", without)


class DockerDaemonConfigTest(unittest.TestCase):
    """user-data schreibt /etc/docker/daemon.json - als gueltiges JSON mit
    eigenem Datenordner und userns-remap (Stufe 2 des Sicherheitsumbaus)."""

    def test_daemon_json(self):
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


class RestoreTest(unittest.TestCase):
    """Sicherungen vom Datentraeger uebernehmen - ohne Einbinden, in Ordnern."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.src, self.vol = os.path.join(tmp.name, "quelle"), os.path.join(tmp.name, "vol")
        os.mkdir(self.src)
        os.mkdir(self.vol)

    # --- Dateien bauen -------------------------------------------------------
    def put(self, path, data):
        full = os.path.join(self.src, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as fh:
            fh.write(data)

    @staticmethod
    def rimpbak(content="rimperio-backup", created="2026-12-01T02:30:00", blocks=3, job="Server"):
        """Aufbau wie RIMPBAK1; der Inhalt ist Fuellung - hier wird nichts entschluesselt."""
        head = json.dumps({"content": content, "created": created, "job": job, "iter": 1, "salt": "", "nonce": ""}).encode()
        body = b"".join(struct.pack(">I", 1000) + bytes([i]) * 1000 for i in range(blocks))
        return b"RIMPBAK1" + struct.pack(">I", len(head)) + head + body

    @staticmethod
    def zip(inner="payload.bin", name="rimperio-backup-20261201-023000.zip", created="2026-12-01T02:30:00+00:00"):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", json.dumps({"name": name, "created_at": created, "payload_sha256": "x"}))
            z.writestr(inner, b"inhalt")
        return out.getvalue()

    def run_find(self, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = restore_find.run(self.vol, [self.src], reserve=0, **kw)
        return rc, out.getvalue()

    def have(self, *names):
        found = sorted(os.path.relpath(os.path.join(d, f), self.vol) for d, _, fs in os.walk(self.vol) for f in fs)
        self.assertEqual(found, sorted(names))

    # --- der Weg des Assistenten ---------------------------------------------
    def test_shell_findet_sicherung_aus_auftrag(self):
        """apply_restore_source mit Attrappen fuer mount und docker. Bis 0.90: nichts gefunden."""
        self.put("rimperio/0001-Server/Server-20261201-023000.zip.rimpbak", self.rimpbak())
        rc, out, calls = self.shell()
        self.assertEqual(rc, 0, out)
        self.have("eingang/Server-20261201-023000.zip.rimpbak")
        self.assertIn("noch verschlossen", out)
        self.assertEqual([c.split()[0] for c in calls], ["mount", "umount"])
        self.assertIn("ro,", calls[0])

    def test_shell_ohne_treffer_wird_ausgehaengt(self):
        self.put("Bilder/urlaub.jpg", b"x")
        rc, out, calls = self.shell()
        self.assertEqual(rc, 1)
        self.assertIn("FEHLER", out)
        self.assertEqual([c.split()[0] for c in calls], ["mount", "umount"])
        self.have()

    def test_shell_ohne_volume_wird_ausgehaengt(self):
        rc, out, calls = self.shell(volume="")
        self.assertEqual((rc, [c.split()[0] for c in calls]), (1, ["mount", "umount"]), out)

    def test_shell_usb_alle_datentraeger_je_einmal(self):
        """Der erste Stick traegt oft das ISO selbst; die Sicherung liegt auf dem zweiten."""
        for name in ("sda", "sda1", "sdb"):
            open(os.path.join(self.root, name), "w").close()
        by_id = os.path.join(self.root, "by-id")
        os.mkdir(by_id)
        for link, dev in (("usb-iso-0:0", "sda"), ("usb-iso-0:0-part1", "sda1"), ("usb-platte-0:0", "sdb")):
            os.symlink(os.path.join(self.root, dev), os.path.join(by_id, link))
        os.mkdir(self.src + "-2")
        with open(self.src + "-2/a.zip.rimpbak", "wb") as fh:
            fh.write(self.rimpbak())
        rc, out, calls = self.shell(source="usb")
        self.assertEqual(rc, 0, out)
        self.have("eingang/a.zip.rimpbak")
        self.assertEqual([os.path.basename(c.split()[-2]) for c in calls if c.startswith("mount")], ["sda1", "sda", "sdb"])

    def test_dieselbe_datei_zweimal(self):
        self.put("a/x.zip.rimpbak", self.rimpbak())
        self.put("b/x.zip.rimpbak", self.rimpbak())
        self.assertEqual(self.run_find()[0], 0)
        self.have("eingang/x.zip.rimpbak")

    def shell(self, volume=None, source="nfs"):
        script = os.path.join(HERE, "..", "appliance", "rimperio-appliance.sh")
        with open(script, encoding="utf-8") as fh:
            text = fh.read()
        funcs = ""
        for name in ("restore_cleanup", "apply_restore_source"):
            if f"\n{name}() {{" in text:
                start = text.index(f"\n{name}() {{")
                funcs += text[start:text.index("\n}\n", start) + 3]
        code = f"""
            set -o pipefail; umask 077
            STATE={self.root}; LOG={self.root}/log; RESTORE_MNT={self.src}; USB_DEVS={self.root}/by-id; declare -A A=([restore_source]={source} [restore_path]=nas:/x)
            RESTORE_FIND={os.path.join(HERE, "..", "appliance", "restore_find.py")}
            say() {{ printf '%s\\n' "$*"; }}; die() {{ say "FEHLER: $*"; exit 1; }}
            mount() {{ echo "mount $*" >> {self.root}/calls; }}
            umount() {{ echo "umount $*" >> {self.root}/calls; }}
            mountpoint() {{ [ -f {self.root}/calls ] && ! grep -q ^umount {self.root}/calls; }}
            apt-get() {{ :; }}
            docker() {{ [ "$2" = ls ] && echo x_backup_data || echo "{self.vol if volume is None else volume}"; }}
            {funcs}
            trap 'rc=$?; declare -F restore_cleanup >/dev/null && restore_cleanup; exit $rc' EXIT
            apply_restore_source"""
        done = subprocess.run(["bash", "-c", code], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30,
                              env={**os.environ, "RIMPERIO_RESTORE_RESERVE": "0"})
        with open(os.path.join(self.root, "calls"), encoding="utf-8") as fh:
            return done.returncode, done.stdout, fh.read().splitlines()

    # --- Suche und Auswahl ---------------------------------------------------
    def test_zip_wie_bisher(self):
        self.put("rimperio-backup-20261201-023000.zip", self.zip())
        self.assertEqual(self.run_find()[0], 0)
        self.have("rimperio-backup-20261201-023000.zip")

    def test_zip_aus_auftrag_unter_seinem_namen(self):
        self.put("a/b/c/d/Server-taeglich.zip", self.zip())
        self.assertEqual(self.run_find()[0], 0)
        self.have("rimperio-backup-20261201-023000.zip")

    def test_offene_zip_kommt_in_den_eingang(self):
        self.put("rimperio-backup-20200101-000000.zip", self.zip(inner="payload.zip"))
        self.assertEqual(self.run_find()[0], 0)
        self.have("eingang/rimperio-backup-20200101-000000.zip")

    def test_tiefe(self):
        self.put("1/2/3/4/5/x.zip.rimpbak", self.rimpbak())
        self.assertEqual(self.run_find()[0], 1)
        self.have()

    def parts(self, count, size=700):
        data = self.rimpbak(blocks=6)
        cut = [data[i:i + size] for i in range(0, len(data), size)]
        self.assertGreater(len(cut), 3)
        for i, piece in enumerate(cut[:count], 1):
            self.put(f"r/x.zip.rimpbak.part{i:03d}", piece)
        return data, len(cut)

    def test_teile_vollstaendig(self):
        data, _ = self.parts(None)
        self.assertEqual(self.run_find()[0], 0)
        self.have("eingang/x.zip.rimpbak")
        with open(os.path.join(self.vol, "eingang", "x.zip.rimpbak"), "rb") as fh:
            self.assertEqual(fh.read(), data)

    def test_tausend_teile_in_der_richtigen_reihenfolge(self):
        """part999 -> part1000: nach Nummer, nicht nach Alphabet."""
        data, n = self.parts(None, size=6)
        self.assertGreater(n, 1000)
        self.assertEqual(self.run_find()[0], 0)
        with open(os.path.join(self.vol, "eingang", "x.zip.rimpbak"), "rb") as fh:
            self.assertEqual(fh.read(), data)

    def test_teil_fehlt(self):
        self.parts(None)
        os.unlink(os.path.join(self.src, "r/x.zip.rimpbak.part002"))
        rc, out = self.run_find()
        self.assertEqual(rc, 1)
        self.assertIn("x.zip.rimpbak: Teil 2 fehlt", out)
        self.have()

    def test_erster_oder_letzter_teil_fehlt(self):
        _, n = self.parts(None)
        os.unlink(os.path.join(self.src, f"r/x.zip.rimpbak.part{n:03d}"))
        rc, out = self.run_find()
        self.assertEqual(rc, 1)
        self.assertIn("unvollstaendig", out)
        os.unlink(os.path.join(self.src, "r/x.zip.rimpbak.part001"))
        self.assertIn("Teil 1 fehlt", self.run_find()[1])
        self.have()

    def test_nur_fremde(self):
        self.put("r/box.export.rimpbak", self.rimpbak("fritzbox-export", job="FRITZ!Box"))
        self.put("r/pc.tar.gz.rimpbak", self.rimpbak("tar.gz"))
        self.put("r/fotos.zip", self.foreign_zip())
        self.put("r/leer.zip.rimpbak", b"")
        self.put("r/kopf.zip.rimpbak", b"RIMPBAK1" + struct.pack(">I", 2 ** 31) + b"x")
        rc, out = self.run_find()
        self.assertEqual(rc, 1)
        self.have()
        for text in ("Keine Sicherung von RIMPERIO", "vier Ordner tief", "*.zip.rimpbak", "box.export.rimpbak: FRITZ!Box",
                     "pc.tar.gz.rimpbak: Ordner auf einem Rechner"):
            self.assertIn(text, out)
        self.assertNotIn("fotos.zip", out)       # fremde ZIP sind Alltag, keine Meldung wert

    @staticmethod
    def foreign_zip():
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", '{"name": "App"}')
        return out.getvalue()

    def test_neueste_fuenf_ueber_alle_arten(self):
        for day in range(1, 8):
            self.put(f"r/s{day}.zip.rimpbak", self.rimpbak(created=f"2026-12-0{day}T02:30:00"))
        self.put("rimperio-backup-20261208-000000.zip",
                 self.zip(name="rimperio-backup-20261208-000000.zip", created="2026-12-08T00:00:00+00:00"))
        rc, out = self.run_find()
        self.assertEqual(rc, 0)
        self.have("rimperio-backup-20261208-000000.zip", *(f"eingang/s{d}.zip.rimpbak" for d in (4, 5, 6, 7)))
        self.assertIn("3 aeltere", out)

    def test_beschaedigte_neueste_verdraengt_keine(self):
        self.put("neu.zip.rimpbak", self.rimpbak(created="2026-12-09T00:00:00")[:-5])
        self.put("alt.zip.rimpbak", self.rimpbak())
        self.assertEqual(self.run_find(keep=1)[0], 0)
        self.have("eingang/alt.zip.rimpbak")

    def test_platz(self):
        self.put("a.zip.rimpbak", self.rimpbak())
        rc, out = self.run_find(free=lambda _: 1000)
        self.assertEqual(rc, 1)
        self.assertIn("zu wenig freier Platz", out)
        self.have()

    def test_zu_gross_fuer_die_oberflaeche(self):
        self.put("a.zip.rimpbak", self.rimpbak())
        rc, out = self.run_find(limit=1000)
        self.assertEqual(rc, 1)
        self.assertIn("groesser als", out)

    def test_nichts_ueberschreiben_und_rechte(self):
        with open(os.path.join(self.vol, "rimperio-backup-20261201-023000.zip"), "wb") as fh:
            fh.write(b"schon da")
        self.put("rimperio-backup-20261201-023000.zip", self.zip())
        self.put("a.zip.rimpbak", self.rimpbak())
        self.put("ordner/a.zip.rimpbak", self.rimpbak(created="2026-11-01T00:00:00"))
        os.symlink("/etc/passwd", os.path.join(self.src, "link.zip.rimpbak"))
        self.assertEqual(self.run_find()[0], 0)
        self.have("rimperio-backup-20261201-023000.zip", "eingang/a.zip.rimpbak", "eingang/2-a.zip.rimpbak")
        with open(os.path.join(self.vol, "rimperio-backup-20261201-023000.zip"), "rb") as fh:
            self.assertEqual(fh.read(), b"schon da")
        inbox = os.path.join(self.vol, "eingang")
        self.assertEqual(stat.S_IMODE(os.stat(inbox).st_mode), 0o700)
        self.assertEqual({stat.S_IMODE(os.stat(os.path.join(inbox, f)).st_mode) for f in os.listdir(inbox)}, {0o600})

    def test_dateiname_kann_die_konsole_nicht_steuern(self):
        self.put("\x1b[2Jbox.export.rimpbak", self.rimpbak("fritzbox-export"))
        self.assertNotIn("\x1b", self.run_find()[1])


if __name__ == "__main__":
    unittest.main()
