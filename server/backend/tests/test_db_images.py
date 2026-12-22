# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: pgvector gilt ueberall als Datenbank-Image
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import re
import unittest

from app import dbmigrate, nasplan, patchmgmt


class DatabaseImages(unittest.TestCase):
    def test_pgvector(self):
        for image in ("pgvector/pgvector:pg17", "docker.io/pgvector/pgvector@sha256:abc", "pgvector/pgvector"):
            self.assertEqual(dbmigrate.engine_for_image(image), "postgres", image)
            self.assertTrue(re.search(patchmgmt._RX_DB_IMAGE, image), image)
            self.assertTrue(nasplan._RX_CRITICAL_IMAGE.search(image), image)
        self.assertIsNone(dbmigrate.engine_for_image("example/pgvector-ui:1"))

    def test_stored_default_rule_is_lifted(self):
        old = {"name": "Datenbank-Container", "value": patchmgmt._RX_DB_IMAGE_OLD, "tier": "critical"}
        self.assertNotIn("pgvector", old["value"])
        self.assertEqual(patchmgmt.normalize_rule(old)["value"], patchmgmt._RX_DB_IMAGE)
        self.assertEqual(patchmgmt.normalize_rule({**old, "value": "(eigene)"})["value"], "(eigene)")


if __name__ == "__main__":
    unittest.main()
