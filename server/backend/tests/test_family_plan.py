# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: Regeln, Plan und Aktionen (ohne Datenbank)
# ==============================================================================
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.family import plan

TZ = "Europe/Berlin"
CASES = json.loads((Path(__file__).parent / "family_cases.json").read_text(encoding="utf-8"))


def at(text):
    """Uhrzeit in Berlin → UTC"""
    return datetime.fromisoformat(text).replace(tzinfo=plan.zone(TZ)).astimezone(timezone.utc)


def rules(**more):
    return plan.clean_rules({"days": {d: {"from": "07:00", "to": "20:00", "limit": 60} for d in plan.DAYS}, **more})


def now_verdict(r, state, when, used=0):
    return plan.verdict(plan.build(r, state, TZ, when), int(when.timestamp()), used)


class TestVerdict(unittest.TestCase):
    def test_shared_cases(self):
        for case in CASES["cases"]:
            with self.subTest(case["name"]):
                got = plan.verdict({**CASES["plan"], **{k: case.get(k, 0) for k in ("pause", "free", "learning")}},
                                   case["now"], case["used"])
                self.assertEqual((got.mode, got.reason, got.until, got.left),
                                 (case["mode"], case["reason"], case["until"], case.get("left")))


class TestPlan(unittest.TestCase):
    def test_clock_change(self):
        """In der Nacht zum 28.03.2027 fehlt eine Stunde - 07:00 bleibt 07:00."""
        built = plan.build(rules(), {}, TZ, at("2027-03-27T12:00"))
        sunday = built["days"][1]
        self.assertEqual(sunday["end"] - sunday["start"], 23 * 3600)
        self.assertEqual(datetime.fromtimestamp(sunday["open"][0][0], plan.zone(TZ)).hour, 7)

    def test_holiday_uses_saturday(self):
        r = plan.clean_rules({"days": {"sat": {"from": "09:00", "to": "22:00", "limit": 180}}})
        built = plan.build(r, {"holiday_until": "2026-12-29"}, TZ, at("2026-12-28T12:00"))     # Montag
        self.assertEqual([d["limit"] for d in built["days"][:3]], [180, 180, None])

    def test_unchanged_plan_within_a_day(self):
        r, state = rules(), {"free": int(at("2026-12-28T09:00").timestamp())}
        plans = [plan.build(r, plan.tidy(state, TZ, at(t)), TZ, at(t)) for t in ("2026-12-28T10:00", "2026-12-28T23:00")]
        self.assertEqual(*plans)


class TestActions(unittest.TestCase):
    def act(self, what, when, state=None, r=None, **more):
        return plan.act(state or {}, what, now=at(when), tz=TZ, rules=r or rules(), **more)

    def test_pause_and_resume(self):
        state = self.act("pause", "2026-12-28T12:00")
        self.assertEqual(now_verdict(rules(), state, at("2026-12-30T12:00")).reason, "pause")
        self.assertEqual(now_verdict(rules(), self.act("resume", "2026-12-28T12:05", state), at("2026-12-28T12:06")).mode, "open")

    def test_extra_after_limit(self):
        state = self.act("extra", "2026-12-28T15:00", minutes=30, used=75)      # 15 Minuten überzogen
        self.assertEqual(now_verdict(rules(), state, at("2026-12-28T15:00"), 75).left, 30)
        self.assertEqual(now_verdict(rules(), state, at("2026-12-29T15:00"), 60).mode, "blocked")   # nur heute

    def test_extra_at_bedtime(self):
        state = self.act("extra", "2026-12-28T20:30", minutes=15, used=60)
        self.assertEqual(now_verdict(rules(), state, at("2026-12-28T20:44"), 60).mode, "open")
        self.assertEqual(now_verdict(rules(), state, at("2026-12-28T20:46"), 60).mode, "blocked")

    def test_extra_without_limit_moves_bedtime(self):
        r = plan.clean_rules({"days": {d: {"from": "07:00", "to": "20:00", "limit": None} for d in plan.DAYS}})
        state = self.act("extra", "2026-12-28T19:00", r=r, minutes=30)
        self.assertEqual(now_verdict(r, state, at("2026-12-28T20:20")).mode, "open")
        self.assertEqual(now_verdict(r, state, at("2026-12-28T20:31")).mode, "blocked")

    def test_bad_input(self):
        for what, more in (("extra", {}), ("free", {}), ("holiday", {"until": "morgen"}), ("tanzen", {}), ("free", {"minutes": 5000})):
            with self.assertRaises(ValueError):
                self.act(what, "2026-12-28T12:00", **more)


class TestRules(unittest.TestCase):
    def test_clean(self):
        r = plan.clean_rules({"sites_blocked": ["https://TikTok.com/", "tiktok.com"], "blocked": ["com.roblox.client", "steam.exe"]})
        self.assertEqual((r["sites_blocked"], r["blocked"]), (["tiktok.com"], ["com.roblox.client", "steam.exe"]))
        again = plan.clean_rules({"age": 9}, r)
        self.assertEqual(again["blocked"], r["blocked"])

    def test_refuses(self):
        for bad in ({"days": {"mon": {"from": "20:00", "to": "07:00"}}}, {"days": {"mon": {"from": "7", "to": "20:00"}}},
                    {"days": {"xyz": {}}}, {"blocked": ["<script>"]}, {"web": "strict"}, {"age": 7}, {"dns": "a b"},
                    {"app_limits": {"a.b": 0}}, {"sites_blocked": ["javascript:alert(1)"]}):
            with self.subTest(bad), self.assertRaises(ValueError):
                plan.clean_rules(bad)


if __name__ == "__main__":
    unittest.main()
