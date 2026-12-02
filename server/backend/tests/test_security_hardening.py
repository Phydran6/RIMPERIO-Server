# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Haertung (Tickets, API-Doku, Branding)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.testclient import TestClient
from jose import jwt

from app import auth, tenancy
from app.main import app


def _payload(token: str) -> dict:
    return jwt.decode(token, auth.settings.jwt_secret, algorithms=[auth.settings.jwt_algorithm])


class Tickets(unittest.TestCase):
    def test_ticket_is_single_use(self):
        user = SimpleNamespace(username="admin", password_hash="x")
        payload = _payload(auth.create_ticket(user, "shell"))
        self.assertTrue(payload.get("jti"))
        self.assertTrue(auth._consume_ticket(payload))
        self.assertFalse(auth._consume_ticket(payload))

    def test_tickets_differ(self):
        user = SimpleNamespace(username="admin", password_hash="x")
        a = _payload(auth.create_ticket(user, "shell"))["jti"]
        b = _payload(auth.create_ticket(user, "shell"))["jti"]
        self.assertNotEqual(a, b)


class ApiDocs(unittest.TestCase):
    def test_docs_and_schema_need_login(self):
        client = TestClient(app)
        for path in ("/api/docs", "/api/redoc", "/api/openapi.json"):
            self.assertEqual(client.get(path).status_code, 401, path)
        self.assertEqual(client.get("/api/docs?token=kaputt").status_code, 401)


class Branding(unittest.TestCase):
    def test_tenants_may_read_but_not_write(self):
        self.assertTrue(tenancy.tenant_path_allowed("/api/branding/config", "GET"))
        self.assertTrue(tenancy.tenant_path_allowed("/api/branding/assets/logo_20260101_000000.png", "GET"))
        for path in ("/api/branding/config", "/api/branding/upload/logo", "/api/branding/reset"):
            for method in ("PUT", "POST", "DELETE"):
                self.assertFalse(tenancy.tenant_path_allowed(path, method), (path, method))

    def test_operator_admin_dependency(self):
        operator = SimpleNamespace(role="admin", tenant_id=None)
        tenant_admin = SimpleNamespace(role="admin", tenant_id=3)
        self.assertIs(asyncio.run(auth.get_operator_admin(operator)), operator)
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(auth.get_operator_admin(tenant_admin))
        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
