# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - haelt docs/backup/restore.md an der Wirklichkeit:
#               jede Auftragsart hat einen Abschnitt, und eine Ordner-Sicherung,
#               gepackt mit dem echten Skript des Agents, kommt mit den Befehlen
#               aus der Anleitung samt Inhalt, Rechten und Besitzer zurueck.
# ==============================================================================
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import backupjobs as bj

ROOT = Path(__file__).resolve().parents[3]
DOC = ROOT / "docs" / "backup" / "restore.md"
JOBS = ROOT / "docs" / "backup" / "jobs.md"

# Auftragsart -> Ueberschrift in restore.md. Neue Art: hier und dort ergaenzen.
SECTIONS = {
    "rimperio": "RIMPERIO selbst",
    "files": "Ordner von einem Rechner",
    "nas_config": "Synology-Konfiguration (.dss)",
    "nas_task": "Hyper Backup",
    "fritz_config": "FRITZ!Box",
    "pve": "Proxmox-VM oder -Container",
    "mdm_device": "Mobilgerät",
}


def _slug(text: str) -> str:
    """Anker wie im Handbuch (frontend/src/utils/markdown.js) und auf GitHub."""
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", text.lower()).strip())


@unittest.skipUnless(DOC.is_file(), "ohne docs/ (Image)")
class Sections(unittest.TestCase):
    def test_every_kind_has_a_section(self):
        self.assertEqual(set(SECTIONS), set(bj.KINDS))
        heads = re.findall(r"^## (.+)$", DOC.read_text(encoding="utf-8"), re.M)
        for kind, head in SECTIONS.items():
            self.assertIn(head, heads, kind)

    def test_job_table_links_to_the_sections(self):
        links = set(re.findall(r"\(restore\.md#([^)]+)\)", JOBS.read_text(encoding="utf-8")))
        for kind, head in SECTIONS.items():
            self.assertIn(_slug(head), links, kind)


@unittest.skipUnless(DOC.is_file() and shutil.which("tar") and shutil.which("bash"), "ohne docs/ oder tar")
class Folders(unittest.TestCase):
    """Packen wie der Agent, zurueck wie in der Anleitung."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rimperio-restore-"))
        # Besitzer aendern und wiederherstellen geht nur als root (CI: sudo ohne Passwort).
        self.sudo = []
        if os.geteuid() != 0:
            ok = shutil.which("sudo") and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0
            self.sudo = ["sudo", "-n"] if ok else None

    def tearDown(self):
        subprocess.run([*(self.sudo or []), "rm", "-rf", str(self.tmp)], check=False)

    def root(self, *cmd: str) -> str:
        return subprocess.run([*(self.sudo or []), *cmd], check=True, capture_output=True, text=True).stdout

    def snapshot(self, folder: Path) -> str:
        """Name, Rechte, Besitzer, Zeit (Sekunden), Ziel von Verweisen, Inhalt."""
        return self.root("bash", "-c", 'cd "$1" && find . -printf "%p %y %m %U:%G %Ts %l\\n" | sort '
                                       '&& find . -type f -exec sha256sum {} + | sort', "_", str(folder))

    def test_pack_like_the_agent_and_restore_like_the_guide(self):
        if self.sudo is None:
            self.skipTest("braucht root")
        doc = DOC.read_text(encoding="utf-8")
        view, unpack = "tar -tzf DATEI.tar.gz | head", "sudo tar -xzpf DATEI.tar.gz -C /root/restore etc/pihole"
        self.assertIn(view, doc)
        self.assertIn(unpack, doc)

        src = self.tmp / "quelle" / "etc" / "pihole"
        (src / "unter ordner").mkdir(parents=True)
        (src / "pihole.toml").write_text("alt\n")
        (src / "unter ordner" / "grün.conf").write_text("ä\n")
        (src / "verweis").symlink_to("pihole.toml")
        (src / "pihole.toml").chmod(0o640)
        (src / "unter ordner").chmod(0o750)
        self.root("chown", "-R", "54321:54322", str(src))
        before = self.snapshot(src)

        # Das echte Skript; curl legt den Strom nur ab, statt ihn hochzuladen.
        tools = self.tmp / "bin"
        tools.mkdir()
        archive = self.tmp / "ordner.tar.gz"
        (tools / "curl").write_text(f"#!/bin/sh\ncat > '{archive}'\n")
        (tools / "curl").chmod(0o755)
        shell, script = bj._agent_script("linux", 1, "t", [str(src)], [], "https://rimperio.example")
        self.assertEqual(shell, "bash")
        self.root("env", f"PATH={tools}:{os.environ['PATH']}", "bash", "-c", script)

        inside = str(src).lstrip("/")
        names = self.root("tar", "-tzf", str(archive)).splitlines()
        self.assertEqual(names[0], inside + "/")               # ohne fuehrendes "/"
        self.assertFalse([n for n in names if n.startswith("/")])

        target = self.tmp / "restore"
        target.mkdir()
        self.root("tar", "-xzpf", str(archive), "-C", str(target), inside)
        self.assertEqual(self.snapshot(target / inside), before)


if __name__ == "__main__":
    unittest.main()
