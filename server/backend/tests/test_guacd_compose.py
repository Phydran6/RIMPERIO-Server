# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: guacd in docker-compose.yml braucht ein
#               beschreibbares Home, sonst scheitert jede RDP-Verbindung
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend).

guacd laeuft schreibgeschuetzt (``read_only: true``). FreeRDP legt beim
Verbinden ``~/.config/freerdp`` an; geht das nicht, bricht jede RDP-Verbindung
mit "Security negotiation failed" (769) ab - im Browser bleibt RDP dann
unbenutzbar. Der Test liest die Compose-Datei als Text (ohne YAML-Paket)."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def service_block(text: str, name: str) -> str:
    """Zeilen eines Dienstes unter ``services:`` (Einrueckung 2)."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.rstrip() == f"  {name}:")
    out = []
    for line in lines[start + 1:]:
        if re.match(r"^ {0,2}\S", line):                 # naechster Dienst / Abschnitt
            break
        out.append(line)
    return "\n".join(out)


class GuacdComposeTest(unittest.TestCase):
    def setUp(self):
        self.block = service_block((ROOT / "docker-compose.yml").read_text(encoding="utf-8"), "guacd")

    def test_home_writable_when_read_only(self):
        if not re.search(r"^\s+read_only:\s*true\b", self.block, re.M):
            self.skipTest("guacd nicht schreibgeschuetzt")
        tmpfs = re.findall(r"^\s+-\s+(/home/guacd)(?::(\S+))?\s*$", self.block, re.M)
        self.assertTrue(tmpfs, "guacd ist read_only, hat aber kein tmpfs fuer /home/guacd - "
                               "FreeRDP kann ~/.config/freerdp nicht anlegen, RDP scheitert (769).")
        opts = tmpfs[0][1]
        # Das Image laeuft als guacd (uid 1000); das tmpfs muss ihm gehoeren
        # oder fuer alle beschreibbar sein.
        self.assertTrue("uid=1000" in opts or "mode=1777" in opts or not opts,
                        f"tmpfs /home/guacd nicht fuer uid 1000 beschreibbar: {opts}")


if __name__ == "__main__":
    unittest.main()
