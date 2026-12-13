# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.13.21.30.00
# Beschreibung: RIMPERIO - Tests: 4 GB Arbeitsspeicher (Systemcheck, Zusatzdienste)
# ==============================================================================
import asyncio
import unittest
from collections import namedtuple
from unittest import mock

from app import diagnostics, stacks
from app.config import RAM_RECOMMENDED_MB

Mem = namedtuple("Mem", "total available percent")
GIB = 1024 ** 3


def _check(total_gib: float, percent: float):
    mem = Mem(int(total_gib * GIB), int(total_gib * GIB * (100 - percent) / 100), percent)
    with mock.patch.object(diagnostics.psutil, "virtual_memory", return_value=mem):
        return asyncio.run(diagnostics.check_memory())


class SystemcheckRam(unittest.TestCase):
    def test_recommended_is_4gb(self):
        self.assertEqual(RAM_RECOMMENDED_MB, 4096)

    def test_2gb_warns_even_when_not_full(self):
        c = _check(1.9, 60)
        self.assertEqual(c.status, "warn")
        self.assertIn("4 GB", c.summary)
        self.assertIn("502", c.hint)

    def test_4gb_vm_reporting_less_is_fine(self):
        # Eine VM mit 4 GB meldet etwa 3,8 GB.
        self.assertEqual(_check(3.8, 50).status, "ok")

    def test_full_memory_stays_critical(self):
        self.assertEqual(_check(1.9, 97).status, "fail")
        self.assertEqual(_check(8, 97).status, "fail")

    def test_high_usage_on_big_server_warns(self):
        c = _check(8, 90)
        self.assertEqual(c.status, "warn")
        self.assertIn("Hoch", c.summary)


class ZusatzdiensteRam(unittest.TestCase):
    def _run(self, ram_mb: int, wanted):
        out = mock.Mock(ok=True, stdout=f"{ram_mb}\n---\n100000\n---\n4\n")
        with mock.patch.object(stacks.hostexec, "nsenter_available", return_value=True), \
             mock.patch.object(stacks.hostexec, "run_host", mock.AsyncMock(return_value=out)):
            return asyncio.run(stacks.capacity_check(wanted))

    def test_base_need_is_4gb(self):
        self.assertEqual(self._run(8000, [])["needed"]["ram_mb"], 4096)

    def test_2gb_is_too_little(self):
        res = self._run(1960, [])
        self.assertTrue(any("Arbeitsspeicher" in p for p in res["problems"]))

    def test_4gb_vm_passes(self):
        res = self._run(3900, [])
        self.assertFalse(any("Arbeitsspeicher" in p for p in res["problems"]))


if __name__ == "__main__":
    unittest.main()
