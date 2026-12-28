# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.09.00.00
# Beschreibung: RIMPERIO - Der bei der Installation gezeigte Backup-Schluessel gilt vom ersten Start an
# ==============================================================================
import os
from unittest import mock

import base
from base import MdmCase

SHOWN = "Aus-der-Installation-0123456789ab"


class TestInitialKey(MdmCase):
    """Bis 0.86.0 kam die Uebernahme vor der Tabelle; danach entstand still ein anderer Schluessel."""

    def env(self, value):
        return mock.patch.dict(os.environ, {"RIMPERIO_BACKUP_KEY_INITIAL": value})

    async def key(self, create=False):
        from app import backupjobs, vault
        async with self.session() as db:
            sid = await backupjobs.default_key(db, create=create)
            return (await vault.get(db, sid))["password"] if sid else None

    async def test_first_start_without_the_table(self):
        """Frische Datenbank: stored_secrets gibt es erst nach backupjobs.ensure_schema()."""
        from sqlalchemy import text
        from app import background, main
        from app.database import engine
        self.addCleanup(setattr, base, "_created", False)   # der naechste Test baut die Datenbank neu auf
        async with engine.begin() as conn:
            await conn.execute(text("DROP TABLE stored_secrets CASCADE"))

        def spawn(coro):
            coro.close()                                    # nur die Schritte beim Start, keine Dauerlaeufer

        with self.env(SHOWN), mock.patch.object(background, "spawn", spawn):
            for step in main.app.router.on_startup:
                if step.__name__ == "start_background_tasks":
                    await step()
        self.assertEqual(await self.key(), SHOWN)

    async def test_first_use_takes_the_shown_key(self):
        with self.env(SHOWN):
            self.assertEqual(await self.key(create=True), SHOWN)

    async def test_existing_key_stays(self):
        from app import main
        with self.env(""):
            before = await self.key(create=True)
        with self.env(SHOWN):
            await main.adopt_initial_backup_key()
            self.assertEqual(await self.key(create=True), before)

    async def test_without_a_usable_value(self):
        from app import main
        for value in ("", "zu-kurz"):
            with self.subTest(value), self.env(value):
                await main.adopt_initial_backup_key()
        self.assertIsNone(await self.key())
        with self.env("zu-kurz"):
            self.assertGreater(len(await self.key(create=True)), 40)
