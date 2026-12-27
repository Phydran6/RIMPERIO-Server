# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Meldungen kommen auch nach einem Fehlschlag an
# ==============================================================================
"""Nachversuche bei Mail/Telegram/Webhook - ohne Netz und Datenbank."""

import asyncio
import unittest
from unittest import mock

from app import alerts
from app.routes.alerts import ConfigRequest


class RetryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = alerts._defaults()
        self.config["channels"]["mail"]["enabled"] = True
        self.config["channels"]["telegram"]["enabled"] = True
        self.mail = mock.AsyncMock()
        self.telegram = mock.AsyncMock()
        self.app = mock.AsyncMock()
        for p in (mock.patch.object(alerts, "current", lambda: self.config),
                  mock.patch.object(alerts, "_send_mail", self.mail),
                  mock.patch.object(alerts, "_send_telegram", self.telegram),
                  mock.patch.object(alerts, "_to_app", self.app),
                  mock.patch.object(alerts, "RETRY_DELAYS", (0.01, 0.01, 0.01, 0.01)),
                  mock.patch.dict(alerts._last_sent, clear=True),
                  mock.patch.dict(alerts._retries, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    async def send(self, text="md0 eingeschränkt"):
        return await alerts.dispatch("rmm_raid", "RIMPERIO: imperio", text, level="critical", key="k")

    async def finish(self):
        await asyncio.gather(*alerts._retries.values(), return_exceptions=True)

    def warnings(self):
        return [c for c in self.app.await_args_list if c.args[1] == "delivery_failed"]

    async def test_only_failed_channel_is_retried(self):
        self.mail.side_effect = [RuntimeError("Microsoft drosselt"), None]
        self.assertEqual((await self.send())["mail"], "Microsoft drosselt")
        await self.finish()
        self.assertEqual(self.mail.await_count, 2)
        self.assertEqual(self.telegram.await_count, 1)
        self.assertIn("md0 eingeschränkt", self.mail.await_args.args[2])
        self.assertEqual(self.warnings(), [])
        self.assertEqual(alerts._retries, {})

    async def test_gives_up_and_tells_the_app(self):
        self.mail.side_effect = RuntimeError("Geheimnis abgelaufen")
        await self.send()
        await self.finish()
        self.assertEqual(self.mail.await_count, 5)
        [call] = self.warnings()
        self.assertIn("per Mail", call.args[2])
        self.assertIn("Geheimnis abgelaufen", call.args[3])
        self.assertTrue(call.args[0]["app"]["events"]["delivery_failed"])

    async def test_all_clear_stops_the_retry(self):
        self.mail.side_effect = RuntimeError("weg")
        await self.send()
        alerts.forget("k")
        await asyncio.sleep(0.08)
        self.assertEqual(self.mail.await_count, 1)

    async def test_newer_alert_replaces_the_old_one(self):
        self.mail.side_effect = [RuntimeError("weg"), RuntimeError("weg"), None]
        await self.send("eine Platte")
        alerts.forget("k")
        await self.send("zwei Platten")
        await self.finish()
        self.assertEqual(self.mail.await_count, 3)
        self.assertIn("zwei Platten", self.mail.await_args.args[2])

    async def test_switched_off_meanwhile(self):
        self.mail.side_effect = RuntimeError("weg")
        await self.send()
        self.config["channels"]["mail"]["enabled"] = False
        await self.finish()
        self.assertEqual(self.mail.await_count, 1)


class ConfigRequestTest(unittest.TestCase):
    def test_app_choice_reaches_save_config(self):
        body = {"app": {"enabled": True, "events": {"rmm_raid": False}}}
        self.assertEqual(ConfigRequest(**body).model_dump(exclude_none=True), body)


if __name__ == "__main__":
    unittest.main()
