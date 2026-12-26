"""Der Server erkennt das Rückspielen der Daten an der Agent-Version: Sie muss die sein, die es wirklich mitbringt."""

import pathlib
import re
import unittest

from app import containerbackup

CHANGELOG = pathlib.Path(__file__).resolve().parents[3] / "docs/changelog/agents.md"


class MinAgentTests(unittest.TestCase):
    def test_min_agent_is_the_release_with_docker_release(self):
        sections = re.split(r"^## ", CHANGELOG.read_text(encoding="utf-8"), flags=re.M)
        first = [s.split(" ")[0] for s in sections if "Auftrag `docker_release`" in s]
        self.assertEqual(first, [containerbackup.MIN_AGENT])


if __name__ == "__main__":
    unittest.main()
