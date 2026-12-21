# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Hintergrundaufgaben, letzter Admin, SSO-Prüfung
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import gc
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import HTTPException
from pydantic import ValidationError

from app import background, sso
from app.routes import users
from app.schemas import UserCreate, UserUpdate


class Background(unittest.TestCase):
    def test_task_survives_gc_and_is_released(self):
        async def main():
            done = []

            async def work():
                await asyncio.sleep(0.01)
                done.append(True)

            background.spawn(work())
            gc.collect()
            self.assertEqual(len(background._tasks), 1)
            await asyncio.sleep(0.05)
            self.assertEqual(done, [True])
            self.assertEqual(len(background._tasks), 0)
        asyncio.run(main())


class FakeDb:
    def __init__(self, other):
        self.other = other

    async def execute(self, _stmt):
        return SimpleNamespace(first=lambda: self.other)


class LastAdmin(unittest.TestCase):
    def check(self, other, role=None, is_active=None, **user):
        account = SimpleNamespace(**{"id": 1, "role": "admin", "is_active": True, "tenant_id": None, **user})
        asyncio.run(users._keep_one_admin(FakeDb(other), account, role, is_active))

    def test_last_admin_stays(self):
        for change in ({"role": "user"}, {"is_active": False}):
            with self.assertRaises(HTTPException) as ctx:
                self.check(None, **change)
            self.assertEqual(ctx.exception.status_code, 400)

    def test_allowed(self):
        self.check((2,), role="user")                       # es gibt noch einen
        self.check(None, role="admin", is_active=True)      # aendert nichts
        self.check(None, is_active=False, tenant_id=3)      # Mandanten-Admin
        with self.assertRaises(HTTPException):
            self.check(None, role="user", is_active=True)

    def test_role_values(self):
        self.assertEqual(UserUpdate(role="admin").role, "admin")
        self.assertEqual(UserCreate(username="anna", password="Geheim123").role, "user")
        with self.assertRaises(ValidationError):
            UserUpdate(role="Admin")
        with self.assertRaises(ValidationError):
            UserCreate(username="anna", password="Geheim123", role="root")


class SsoConfig(unittest.TestCase):
    def test_generic_needs_discovery_url(self):
        async def stored(_db):
            return {**sso.DEFAULT_CONFIG, "client_id": "x", "client_secret": "y"}

        with mock.patch.object(sso, "load_config", stored):
            with self.assertRaises(ValueError) as ctx:
                asyncio.run(sso.save_config(None, {"provider": "generic", "enabled": True}))
        self.assertIn("Discovery", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
