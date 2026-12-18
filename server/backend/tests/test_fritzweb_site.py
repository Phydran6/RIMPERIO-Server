# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.18.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Oberflaeche der FRITZ!Box auf eigenem Port
#               (Caddy-Seitenblock, Adresse der Startseite)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest
from unittest import mock

from app import caddy_admin, fritzweb_site
from app.config import settings
from app.routes import caddy


def _built(domain, mode, **kw):
    with mock.patch.object(caddy_admin, "listen_address", return_value="localhost:2999"):
        return caddy_admin.enforce_admin(caddy._build_template(domain, mode, **kw))


class Inject(unittest.TestCase):
    def test_http_mode_gets_plain_port(self):
        text = _built(None, "http")
        self.assertIn(fritzweb_site.MARK, text)
        self.assertIn(":8444 {", text)
        self.assertIn("header_up X-Rimperio-Listener fritzweb", text)
        self.assertIn("header_up X-Rimperio-Listener main", text)
        self.assertIn("handle /api/fritzbox/web/* {", text)
        self.assertIn('respond "Hier gibt es nur die Oberfläche der FRITZ!Box." 404', text)

    def test_https_uses_same_names_and_certificate(self):
        text = _built("rimperio.example.com", "letsencrypt", letsencrypt_email="a@example.com",
                      extra_hosts=["192.168.1.10"])
        self.assertIn("https://rimperio.example.com:8444 {\n    tls a@example.com\n", text)
        self.assertIn("https://192.168.1.10:8444 {\n    tls internal\n", text)
        self.assertNotIn("\n:8444 {", text)

    def test_idempotent(self):
        once = _built("rimperio.example.com", "internal")
        twice = caddy_admin.enforce_admin(once)
        self.assertEqual(twice.count(fritzweb_site.MARK), 1)
        self.assertEqual(twice.count("X-Rimperio-Listener main"), once.count("X-Rimperio-Listener main"))

    def test_old_saved_config_is_marked_too(self):
        old = caddy.DEFAULT_CADDYFILE
        self.assertNotIn("X-Rimperio-Listener", old)
        text = fritzweb_site.inject(old)
        self.assertIn("header_up X-Rimperio-Listener main", text)
        self.assertIn(fritzweb_site.MARK, text)

    def test_port_zero_switches_off(self):
        with mock.patch.object(settings, "fritzweb_port", 0):
            text = fritzweb_site.inject(caddy.DEFAULT_CADDYFILE)
            self.assertNotIn(fritzweb_site.MARK, text)
            self.assertIn("X-Rimperio-Listener main", text)
            self.assertIsNone(fritzweb_site.origin("rimperio.example.com", text))


class Origin(unittest.TestCase):
    def test_https_keeps_host_of_browser(self):
        cf = caddy._build_template("rimperio.example.com", "internal", extra_hosts=["192.168.1.10"])
        self.assertEqual(fritzweb_site.origin("192.168.1.10", cf), "https://192.168.1.10:8444")
        self.assertEqual(fritzweb_site.origin("rimperio.example.com:443", cf), "https://rimperio.example.com:8444")

    def test_unknown_host_falls_back_to_certificate_name(self):
        cf = caddy._build_template("rimperio.example.com", "internal")
        self.assertEqual(fritzweb_site.origin("10.0.0.9", cf), "https://rimperio.example.com:8444")

    def test_http_and_external(self):
        self.assertEqual(fritzweb_site.origin("10.0.0.9:8080", caddy.DEFAULT_CADDYFILE), "http://10.0.0.9:8444")
        cf = caddy._build_template("rimperio.example.com", "external", trusted_proxies=["10.0.0.1"])
        self.assertEqual(fritzweb_site.origin("rimperio.example.com", cf, "https"),
                         "https://rimperio.example.com:8444")

    def test_fixed_url_and_host_port(self):
        with mock.patch.object(settings, "fritzweb_url", "https://fritz.example.com/"):
            self.assertEqual(fritzweb_site.origin("x", caddy.DEFAULT_CADDYFILE), "https://fritz.example.com")
        with mock.patch.object(settings, "fritzweb_port", 9444):
            self.assertEqual(fritzweb_site.origin("10.0.0.9", caddy.DEFAULT_CADDYFILE), "http://10.0.0.9:9444")
            # Caddy lauscht im Container weiter auf 8444 (Docker bildet den Port ab)
            self.assertIn(":8444 {", fritzweb_site.inject(caddy.DEFAULT_CADDYFILE))

    def test_ipv6_host(self):
        self.assertEqual(fritzweb_site.origin("[fd00::5]:80", caddy.DEFAULT_CADDYFILE), "http://[fd00::5]:8444")


if __name__ == "__main__":
    unittest.main()
