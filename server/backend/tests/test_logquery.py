# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Log-Abfragen, Sperrregeln, Aufbewahrung je Stufe
#               (ohne Datenbank)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from sqlalchemy.dialects import postgresql

from app import diskguard, logexplain, loghandling, logquery
from app.models import LogRule
from app.routes.logs import LogFilter

NONE = dict.fromkeys(("hostname", "level", "source", "search", "start_date", "end_date", "min_severity",
                      "category", "facility", "device_type"))


def sql(condition) -> str:
    return str(condition.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def known(*values):
    return mock.patch.object(logquery, "values", mock.AsyncMock(return_value=list(values)))


class Levels(unittest.TestCase):
    def test_spellings(self):
        self.assertEqual(logquery.canonical(" WARN "), "warning")
        self.assertEqual(logquery.canonical("audit"), "audit")
        self.assertEqual(logquery.canonical(""), "")
        self.assertEqual(logquery.same_level("err"), ["error", "err"])

    def test_every_level_has_a_retention_group(self):
        grouped = [name for names in loghandling.LEVEL_GROUPS.values() for name in names]
        self.assertEqual(sorted(grouped), sorted(logquery.SEVERITY))
        self.assertEqual(set(loghandling.LEVEL_GROUPS), set(loghandling.DEFAULT_TIERS))


class Conditions(unittest.TestCase):
    def test_uses_the_spellings_in_the_table(self):
        with known("INFO", "err", "Error"):
            condition = asyncio.run(logquery.column_equals(None, "level", "error", "err"))
        self.assertIn("logs.level IN ('err', 'Error')", sql(condition))

    def test_underscore_is_no_wildcard(self):
        with known("srv_1", "srvx1"):
            condition = asyncio.run(logquery.column_contains(None, "hostname", "v_1"))
        self.assertIn("IN ('srv_1')", sql(condition))

    def test_too_many_values_falls_back(self):
        with known("a", "b"), mock.patch.object(logquery, "MAX_VALUES", 1):
            condition = asyncio.run(logquery.column_equals(None, "source", "A"))
        self.assertIn("lower(logs.source) IN ('a')", sql(condition))

    def test_only_known_columns(self):
        with self.assertRaises(ValueError):
            asyncio.run(logquery.values(None, "message; DROP TABLE logs"))


class TimeRange(unittest.TestCase):
    def test_zone_becomes_naive_utc(self):
        """Die Oberflaeche schickt "...Z" - die Spalte hat keine Zeitzone (frueher Fehler 500)."""
        start = datetime(2026, 12, 25, 8, tzinfo=timezone(timedelta(hours=1)))
        found = LogFilter(**{**NONE, "start_date": start}, hostname_exact=False)
        self.assertEqual(found.start_date, datetime(2026, 12, 25, 7))
        self.assertTrue(found.active())


class Rules(unittest.TestCase):
    def test_like_finds_whatever_the_template_matches(self):
        for message in ("Connection from 10.0.0.1 port 22 closed", "Task #5: 100%_x C:\\temp 0x1f",
                        "a  b\tc 2026-12-25T10:00:00Z", "y" * 295 + " 10.1.1.1 rest", "7 8 9"):
            like = loghandling.template_to_like(logexplain.template(message))
            regex = "".join(".*" if token == "%" else re.escape(token[-1])
                            for token in re.findall(r"\\.|.", like, re.S))
            self.assertRegex(message, re.compile(f"^{regex}$", re.S))

    def test_template_does_not_take_its_neighbours(self):
        rule = LogRule(match="template", pattern="Connection from <ip> closed", levels=["info"])
        self.assertTrue(loghandling.rule_matches(rule, "h", "s", "info", "Connection from 10.0.0.1 closed"))
        self.assertFalse(loghandling.rule_matches(rule, "h", "s", "info", "Connection from user root closed"))

    def test_broken_regex_matches_nothing(self):
        self.assertFalse(loghandling.rule_matches(LogRule(match="regex", pattern="("), "h", "s", "info", "("))


class Retention(unittest.TestCase):
    def run_twice(self, count):
        seen = []

        async def delete(db, cutoff, levels=None, since=None):
            seen.append((cutoff, since))
            return count

        async def go():
            for _ in range(2):
                await loghandling.enforce_tiers(None, 30)

        with mock.patch.object(loghandling, "load_tiers", mock.AsyncMock(return_value={"info": 7, "error": 180})), \
                mock.patch.object(diskguard, "delete_older_than", delete), \
                mock.patch.object(loghandling, "_tiers_full_at", None), \
                mock.patch.dict(loghandling._tiers_done, clear=True):
            asyncio.run(go())
        return seen

    def test_second_run_starts_where_the_first_ended(self):
        first, second = self.run_twice(5)
        self.assertIsNone(first[1])
        self.assertEqual(second[1], first[0])

    def test_unfinished_run_is_repeated(self):
        self.assertIsNone(self.run_twice(diskguard.BATCH_SIZE * diskguard.MAX_BATCHES)[1][1])


if __name__ == "__main__":
    unittest.main()
