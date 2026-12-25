# ---------------------------------------------------------------------------
# Datei:        server/backend/tests/test_lognoise.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.07.03.46
# Beschreibung: Der Rauschfilter fuer Logs (app/lognoise.py, lognoise.json):
#               jede Regel greift bei ihren Beispielzeilen, alles Wichtige
#               bleibt, Warnungen und Fehler sowieso. Dieselben Beispiele
#               prueft der Agent (agent/internal/core/lognoise_test.go).
# ---------------------------------------------------------------------------
import json
import re
import unittest
from pathlib import Path

from app import logexplain, lognoise

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SAMPLES = json.loads((HERE / "lognoise_samples.json").read_text(encoding="utf-8"))
FIELDS = {"id", "group", "label", "hint", "example", "programs", "source", "contains", "message", "except", "levels",
          "action", "uptime_max", "channel", "channel_except", "providers", "events", "events_except"}


def check(noise, line, **change):
    line = {**line, **change}
    return noise.check(line["source"], line["level"], line["message"], line.get("event_id"), line.get("uptime"))


def describe(line):
    return f"{line['source']} | {line['message'][:100]}"


class RuleFileTest(unittest.TestCase):
    def setUp(self):
        self.noise = lognoise.load()
        self.doc = self.noise.doc

    def test_copies_are_current(self):
        """Syslog-Empfaenger und Agent tragen Kopien - sonst entscheiden sie anders."""
        app = ROOT / "server/backend/app"
        for source, copy in ((app / "lognoise.json", ROOT / "server/syslog/lognoise.json"),
                             (app / "lognoise.py", ROOT / "server/syslog/lognoise.py"),
                             (app / "lognoise.json", ROOT / "agent/internal/core/lognoise.json")):
            self.assertEqual(source.read_bytes(), copy.read_bytes(),
                             f"{copy} veraltet: bash scripts/lognoise.sh sync")

    def test_rules_are_complete(self):
        ids = [r["id"] for r in self.doc["rules"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("strict", ids)
        for r in self.doc["rules"]:
            with self.subTest(r["id"]):
                self.assertRegex(r["id"], r"^[a-z0-9.-]{3,40}$")
                self.assertLessEqual(set(r), FIELDS, "unbekanntes Feld")
                self.assertIn(r["group"], self.doc["groups"])
                self.assertTrue(r["label"] and r["example"])
                self.assertTrue(("programs" in r) != ("channel" in r), "entweder Programm oder Windows-Kanal")
                self.assertIn(r.get("levels", "low"), ("low", "any", "debug"))
                self.assertIn(r.get("action", "drop"), ("drop", "info"))
                self.assertIsInstance(r.get("contains", []), list)
                if "programs" in r:
                    # Eine Regel fuer ganze Programme darf Warnungen nie pauschal treffen.
                    self.assertTrue(r.get("levels") != "any" or r.get("message"))
                    self.assertEqual([p.lower() for p in r["programs"]], r["programs"])

    def test_patterns_work_in_go_too(self):
        """RE2 kennt weder Vorausschauen noch Rueckbezuege; (?i) steht nur ganz vorn oder als Gruppe."""
        patterns = [self.doc["trouble"]]
        for r in self.doc["rules"] + self.doc["important"]:
            patterns += [r[k] for k in ("message", "except", "source", "channel", "channel_except") if k in r]
        for p in patterns:
            re.compile(p, re.ASCII)
            self.assertNotRegex(p, r"\(\?[=!<]|\\[1-9]|\(\?P=|[*+?}]\+", p)

    def test_every_rule_has_a_sample(self):
        self.assertEqual(self.noise.ids, {s["rule"] for s in SAMPLES["noise"]})


class DecisionTest(unittest.TestCase):
    def setUp(self):
        self.noise = lognoise.load()

    def test_noise_is_recognised(self):
        for line in SAMPLES["noise"]:
            rule = check(self.noise, line)
            self.assertEqual(line["rule"], rule and rule.id, describe(line))

    def test_important_lines_stay(self):
        for line in SAMPLES["keep"]:
            rule = check(self.noise, line)
            self.assertIsNone(rule, f"{rule and rule.id}: {describe(line)}")

    def test_strict_keeps_only_what_matters(self):
        self.noise.configure("strict")
        for line in SAMPLES["keep"]:
            rule = check(self.noise, line)
            stays = line.get("strict") or line["level"] not in lognoise.LOW_LEVELS
            self.assertEqual(bool(stays), rule is None, describe(line))
        for line in SAMPLES["noise"]:
            self.assertIsNotNone(check(self.noise, line), describe(line))

    def test_warnings_and_errors_stay(self):
        """Nur Regeln, die es ausdruecklich sagen, duerfen ab Warnung greifen."""
        for level in ("warning", "error", "critical"):
            for line in SAMPLES["noise"]:
                rule = check(self.noise, line, level=level)
                self.assertTrue(rule is None or rule.levels == "any", describe(line))

    def test_whole_programs_keep_problems(self):
        for text in ("Failed to open runtime journal: No space left on device", "database is corrupted", "request timed out"):
            self.assertIsNone(self.noise.check("systemd-journald", "info", text), text)
            self.assertIsNone(self.noise.check("tailscaled", "info", text), text)
            self.assertIsNone(self.noise.check("irgendwas", "debug", text), text)

    def test_settings(self):
        line = ("cron.service/CRON", "info", "(root) CMD (true)")
        self.assertEqual("cron", self.noise.check(*line).id)
        self.noise.configure("standard", ["cron", "gibt-es-nicht"])
        self.assertIsNone(self.noise.check(*line))
        self.assertEqual({"cron"}, self.noise.keep)
        self.noise.configure("strict", ["cron"])
        self.assertIsNone(self.noise.check(*line), "ausgenommen gilt auch in der strengen Stufe")
        self.noise.configure("off")
        self.assertIsNone(self.noise.check(*line))
        self.noise.configure("unbekannt")
        self.assertEqual("standard", self.noise.mode)

    def test_kernel_clock(self):
        """Beim Hochfahren schreibt der Kernel rund tausend Zeilen - spaeter ist jede neu."""
        usb = "usb 1-1: new high-speed USB device number 2 using xhci_hcd"
        self.assertEqual("kernel.boot", self.noise.check("kernel", "info", f"[   12.345678] {usb}").id)
        self.assertEqual("kernel.boot", self.noise.check("kernel", "info", usb, uptime=12).id)
        self.assertIsNone(self.noise.check("kernel", "info", f"[ 4711.345678] {usb}"))
        self.assertIsNone(self.noise.check("kernel", "info", usb), "Laufzeit unbekannt: behalten")

    def test_downgrade_only_where_it_changes_something(self):
        scan = "error: kex_exchange_identification: Connection closed by remote host"
        self.assertFalse(self.noise.check("sshd", "error", scan).drop)
        self.assertFalse(self.noise.check("sshd", "notice", scan).drop)
        self.assertIsNone(self.noise.check("sshd", "info", scan))

    def test_odd_input(self):
        for args in ((None, None, None), ("", "", ""), ("kernel", "info", "["), ("a/b/", "INFO", "x" * 100_000),
                     ("Security/", "info", "", 4624)):
            self.noise.check(*args)
        for i in range(2 * self.noise.MAX_SOURCES):                 # staendig neue Programmnamen
            self.noise.check(f"prog-{i}", "info", "x")
        self.assertLessEqual(len(self.noise._known), self.noise.MAX_SOURCES)


class ExplainTest(unittest.TestCase):
    """Die Erklaerungen (logexplain) duerfen dem Filter nicht widersprechen."""

    def test_filtered_lines_are_not_called_important(self):
        for line in SAMPLES["noise"]:
            found = logexplain.explain(line["message"], app=line["source"], event_id=line.get("event_id")) or {}
            self.assertFalse(found.get("hint") and found.get("category") == "security", describe(line))

    def test_event_number_counts_only_with_its_provider(self):
        def title(app, eid, text="x"):
            return (logexplain.explain(text, app=app, event_id=eid) or {}).get("title", "")
        self.assertIn("ohne sauberes Herunterfahren", title("System/Microsoft-Windows-Kernel-Power", 41))
        self.assertEqual("", title("Microsoft-Windows-WindowsUpdateClient/Operational/Microsoft-Windows-WindowsUpdateClient", 41))
        self.assertEqual("", title("Microsoft-Windows-GroupPolicy/Operational/Microsoft-Windows-GroupPolicy", 8004))
        self.assertIn("Fehlerbericht", title("Application/Windows Error Reporting", 1001))
        self.assertIn("Bluescreen", title("System/Microsoft-Windows-WER-SystemErrorReporting", 1001))
        self.assertIn("fehlgeschlagen", title("Security/Microsoft-Windows-Security-Auditing", 4625))
        self.assertIn("fehlgeschlagen", title("", 4625), "ohne Quelle gilt die Nummer allein")

    def test_every_event_has_a_provider(self):
        self.assertEqual(set(logexplain.WINDOWS_EVENTS), set(logexplain._EVENT_SOURCES))

    def test_category_from_unit_and_program(self):
        for app, category in (("ssh.service/sshd", "auth"), ("sshd", "auth"), ("postfix/smtpd", "mail"), ("docker.service/dockerd", "container"),
                              ("init.scope/systemd", "system"), ("cron.service/CRON", "schedule"), ("meinprogramm", None), ("", None)):
            self.assertEqual(category, logexplain.category_for_app(app), app)


if __name__ == "__main__":
    unittest.main()
