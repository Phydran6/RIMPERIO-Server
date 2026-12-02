# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: API-Dokumentation nur fuer Administratoren
# ==============================================================================
"""Swagger, ReDoc und openapi.json ohne Datenbank pruefen.

Der Schutz war schon einmal eingebaut und ist bei einer Zusammenfuehrung
verloren gegangen - danach war /api/docs wieder fuer jeden offen. Diese Tests
halten fest, dass das nicht noch einmal unbemerkt passiert.

Ablauf: Die Oberflaeche holt ein Ticket (Zweck api-docs, nur einmal gueltig)
und oeffnet /api/docs?token=...; dort wird es gegen ein Doku-Cookie getauscht,
mit dem Swagger/ReDoc das Schema nachladen. Die API-Referenz in der Oberflaeche
holt das Schema mit dem normalen Admin-Login (Bearer).
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from app import auth, main


def _admin():
    return SimpleNamespace(username="admin", password_hash="x", role="admin", tenant_id=None)


class ApiDocsTest(unittest.TestCase):
    def setUp(self):
        # Ohne "with": die Start-Ereignisse (Datenbank, Caddy, ...) laufen nicht.
        self.client = TestClient(main.app)

    def test_standard_ist_admin(self):
        self.assertEqual(main.API_DOCS_MODE, "admin")

    def test_ohne_anmeldung_zu(self):
        for path in ("/api/docs", "/api/redoc", "/api/openapi.json"):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, path)
        self.assertNotIn("paths", self.client.get("/api/openapi.json").text)

    def test_falsches_ticket_zu(self):
        with mock.patch.object(auth, "admin_from_token", mock.AsyncMock(return_value=None)):
            self.assertEqual(self.client.get("/api/docs?token=x").status_code, 401)
            self.assertEqual(self.client.get("/api/redoc?token=x").status_code, 401)
            r = self.client.get("/api/openapi.json", headers={"Authorization": "Bearer x"})
            self.assertEqual(r.status_code, 401)

    def test_ticket_oeffnet_swagger_und_redoc(self):
        with mock.patch.object(auth, "admin_from_token", mock.AsyncMock(return_value=_admin())) as check:
            r = self.client.get("/api/docs?token=abc")
            self.assertEqual(r.status_code, 200)
            check.assert_awaited_with("abc", purpose="api-docs")
            # Das Ticket steht nicht in der Seite - das Schema kommt ueber das Cookie.
            self.assertNotIn("token=abc", r.text)
            self.assertIn(auth.DOCS_COOKIE, r.cookies)

            r = self.client.get("/api/redoc?token=abc")
            self.assertEqual(r.status_code, 200)

            r = self.client.get("/api/openapi.json")
            self.assertEqual(r.status_code, 200)
            check.assert_awaited_with(mock.ANY, purpose=auth.DOCS_SESSION_PURPOSE)
            self.assertEqual(r.headers.get("cache-control"), "no-store")

    def test_schema_mit_admin_login(self):
        """Die API-Referenz in der Oberflaeche holt das Schema mit dem normalen Login."""
        with mock.patch.object(auth, "admin_from_token", mock.AsyncMock(return_value=_admin())) as check:
            r = self.client.get("/api/openapi.json", headers={"Authorization": "Bearer sitzung"})
        self.assertEqual(r.status_code, 200)
        check.assert_awaited_with("sitzung")          # ohne purpose: Sitzungs-Token
        schema = r.json()
        self.assertEqual(schema["info"]["title"], "RIMPERIO API")
        self.assertIn("/api/health", schema["paths"])
        self.assertIn("/api/health/services", schema["paths"])
        # Interne Wege tauchen nicht in der Referenz auf.
        for hidden in ("/api/docs", "/api/redoc", "/api/openapi.json", "/api", "/api/docs-mode"):
            self.assertNotIn(hidden, schema["paths"])

    def test_docs_mode(self):
        self.assertEqual(self.client.get("/api/docs-mode").json(), {"mode": "admin"})


if __name__ == "__main__":
    unittest.main()
