"""Systemcheck "Container-Isolation": userns-remap aus /proc/self/uid_map."""

import asyncio
import os
import tempfile
import unittest
from unittest import mock

from app import diagnostics as d


class UidMapTests(unittest.TestCase):
    def _map(self, text):
        with tempfile.NamedTemporaryFile("w", delete=False) as handle:
            handle.write(text)
        self.addCleanup(os.unlink, handle.name)
        return d._uid_map(handle.name)

    def test_remapped(self):
        self.assertEqual(self._map("         0     165536      65536\n"), 165536)

    def test_not_remapped(self):
        self.assertEqual(self._map("         0          0 4294967295\n"), 0)

    def test_unreadable(self):
        self.assertIsNone(d._uid_map("/nonexistent/uid_map"))


class CheckTests(unittest.TestCase):
    def test_states(self):
        with mock.patch.object(d, "_uid_map", return_value=165536):
            check = asyncio.run(d.check_userns())
        self.assertEqual((check.status, check.values["base"]), ("ok", 165536))
        self.assertIn("175556", check.detail)
        with mock.patch.object(d, "_uid_map", return_value=0):
            check = asyncio.run(d.check_userns())
        self.assertEqual(check.status, "info")
        self.assertIn("rimperio-userns.sh enable", check.hint)
        with mock.patch.object(d, "_uid_map", return_value=None):
            self.assertEqual(asyncio.run(d.check_userns()).status, "skip")

    def test_registered(self):
        self.assertIn(d.check_userns, d.ALL_CHECKS)


if __name__ == "__main__":
    unittest.main()
