# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Live-Protokoll: Läufe, Mitschreiben aus der Tiefe, Zwischenausgaben
# ==============================================================================
import asyncio
import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://x:x@localhost/x")
os.environ.setdefault("JWT_SECRET", "nur-fuer-tests-0123456789abcdef0123456789")

from app import live, livesources  # noqa: E402


class LiveTest(unittest.TestCase):
    def setUp(self):
        live.reset()

    def test_say_goes_to_the_surrounding_run(self):
        live.say("nirgends")
        with live.watch("server", "x", "Erster") as run:
            live.say("innen\x00 \n")
            live.progress(1, 4, "Schritt")
            self.assertEqual(run.public()["percent"], 25)
        self.assertEqual([x["text"] for x in run.lines], ["innen", "Fertig."])
        self.assertEqual(run.public()["state"], "done")

    def test_error_ends_the_run(self):
        with self.assertRaises(ValueError), live.watch("server", "x", "Zweiter") as run:
            raise ValueError("Platte voll")
        self.assertEqual((run.state, run.step, run.lines[-1]["level"]), ("error", "Platte voll", "error"))

    def test_traced_joins_or_starts(self):
        @live.traced("server", "x", "Innen")
        async def work(empty=False):
            live.drop() if empty else live.say("tut etwas")
            return 7
        self.assertEqual(asyncio.run(work()), 7)
        self.assertEqual([r.title for r in live.every()], ["Innen"])
        asyncio.run(work(True))
        self.assertEqual(len(live.every()), 1)
        said = []
        with live.into(said.append):
            asyncio.run(work())
        self.assertEqual((said, len(live.every())), (["tut etwas"], 1))

    def test_again_continues(self):
        a = live.start("phone", "p", "Ort", again=900)
        a.finish()
        self.assertIs(live.start("phone", "p", "Ort", again=900), a)
        self.assertTrue(a.open)
        a.finish()
        a.finished_at -= timedelta(hours=1)
        self.assertIsNot(live.start("phone", "p", "Ort", again=900), a)

    def test_limits(self):
        run = live.start("server", "x", "Viel")
        for n in range(live.LINES + 5):
            run.say(n)
        self.assertEqual((len(run.lines), run.lines[-1]["n"]), (live.LINES, live.LINES + 5))
        for n in range(live.MAX_RUNS + 20):
            live.start("server", "x", str(n)).finish()
        self.assertLessEqual(len(live.every()), live.MAX_RUNS + 1)
        self.assertIn(run, live.every())                            # was läuft, bleibt

    def test_output(self):
        self.assertEqual(live.output(1, 0, "abc"), 3)
        self.assertEqual(live.output(1, 2, "cde"), 5)
        self.assertEqual(live.output(1, 0, "ab"), 5)
        self.assertEqual(live.shown(1), "abcde")
        self.assertEqual(live.output(1, 50, "z"), 51)               # dazwischen ging etwas verloren
        self.assertEqual(live.shown(1), "z")
        live.output(1, 51, "x" * live.MAX_OUTPUT)
        self.assertEqual(live.output(1, 51 + live.MAX_OUTPUT, "!"), 52 + live.MAX_OUTPUT)
        self.assertEqual((len(live.shown(1)), live.shown(1)[-1]), (live.MAX_OUTPUT, "!"))

    def test_text(self):
        self.assertEqual([x["text"] for x in livesources.text_lines("\x1b[32m10 %\r100 %\x1b[0m\nfertig\r\n\n")], ["100 %", "fertig"])
        self.assertEqual([live.size(n) for n in (0, 999, 1500, 84_000_000, 2_500_000_000_000)], ["0 B", "999 B", "1,5 KB", "84,0 MB", "2500 GB"])
        self.assertEqual(live.iso(livesources._when("2026-12-31T12:00:00+01:00")), "2026-12-31T11:00:00Z")

    def test_every_area_has_a_source_name(self):
        for area in ("phone", "backup", "nas", "patch", "database", "proxmox", "command", "network", "logs", "container", "server"):
            self.assertIn(area, livesources.AREAS)


if __name__ == "__main__":
    unittest.main()
