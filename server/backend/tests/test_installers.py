# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Installer je Mandant (ohne Datenbank)
# ==============================================================================
"""Installer je Mandant: python -m unittest discover -s tests (in server/backend)."""

import unittest
from types import SimpleNamespace

from app import installers, tenancy


class Normalize(unittest.TestCase):
    def test_default_offers_everything(self):
        cfg = installers.normalize(None)
        self.assertEqual(cfg["offered"], installers.IDS)
        self.assertEqual(cfg["site"], "Standard")
        self.assertEqual(cfg["linux_sudo"], "limited")

    def test_operator_gets_everything(self):
        self.assertEqual(installers.for_tenant(None)["offered"], installers.IDS)

    def test_tenant_selection_keeps_catalog_order(self):
        tenant = SimpleNamespace(installers={"offered": ["linux", "windows", "gibtsnicht"],
                                             "site": "Büro Nord", "linux_sudo": "none"})
        cfg = installers.for_tenant(tenant)
        self.assertEqual(cfg["offered"], ["windows", "linux"])
        self.assertEqual(cfg["site"], "Büro Nord")
        self.assertEqual(cfg["linux_sudo"], "none")

    def test_empty_selection_stays_empty(self):
        self.assertEqual(installers.normalize({"offered": []})["offered"], [])

    def test_tenant_without_config(self):
        self.assertEqual(installers.for_tenant(SimpleNamespace(installers=None))["offered"], installers.IDS)

    def test_bad_sudo_falls_back(self):
        self.assertEqual(installers.normalize({"linux_sudo": "root"})["linux_sudo"], "limited")

    def test_site_is_safe_for_commands(self):
        self.assertEqual(installers.clean_site('Kunde"; rm -rf / `x` $(y)'), "Kunde rm -rf  x y")
        self.assertEqual(installers.clean_site("  "), "Standard")
        self.assertEqual(installers.clean_site("x" * 300), "x" * 100)


class Access(unittest.TestCase):
    def test_tenant_admin_reaches_installers(self):
        self.assertTrue(tenancy.tenant_path_allowed("/api/agent-tokens/installers", "GET"))

    def test_tenant_public_carries_installers(self):
        t = SimpleNamespace(id=3, slug="kunde", name="Kunde", is_active=True, contact_name="",
                            contact_email="", note="", alert_emails="", created_at=None,
                            installers={"offered": ["msi"]})
        self.assertEqual(tenancy.public(t)["installers"]["offered"], ["msi"])


if __name__ == "__main__":
    unittest.main()
