# ==============================================================================
# Datei:        server/backend/tests/test_log_ids.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.13.54.01
# Beschreibung: Systempruefung warnt, bevor die 32-Bit-Nummern der Logs ausgehen
# ==============================================================================
import asyncio
import unittest
from unittest import mock

from sqlalchemy.dialects import postgresql

from app import diagnostics
from app.models import Log


class LogIdTests(unittest.TestCase):
    def check(self, kind, last):
        with mock.patch.object(diagnostics, "_get_rows", mock.AsyncMock(return_value=[(kind, last, 3 * 1024 ** 3)])):
            return asyncio.run(diagnostics.check_log_ids())

    def test_levels(self):
        for kind, last, status in (("integer", 0, "ok"), ("integer", 1_000_000_000, "ok"),
                                   ("integer", 1_200_000_000, "warn"), ("integer", 2_000_000_000, "fail"),
                                   ("bigint", 5_000_000_000, "ok")):
            self.assertEqual(self.check(kind, last).status, status, (kind, last))

    def test_hint(self):
        hint = self.check("integer", 1_200_000_000).hint
        self.assertIn(diagnostics.WIDEN_SQL, hint)
        self.assertIn("4 GB", hint)

    def test_new_installations(self):
        self.assertEqual(Log.__table__.c.id.type.compile(postgresql.dialect()), "BIGINT")


if __name__ == "__main__":
    unittest.main()
