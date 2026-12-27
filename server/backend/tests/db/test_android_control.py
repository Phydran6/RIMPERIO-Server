# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.20.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: eine App auf einem Gerät sperren, freigeben, anbieten, entfernen
# ==============================================================================
import unittest

from test_android import AndroidCase

GAME, CHAT = "org.beispiel.spiel", "org.beispiel.chat"


class TestControl(AndroidCase):
    async def start(self):
        await self.ready()
        self.phone, self.id = await self.device()
        self.phone.apps = {GAME: {"name": "Spiel", "version": "1"}, CHAT: {"name": "Chat", "version": "2"},
                           "com.android.camera": {"name": "Kamera", "system": True}, "com.android.settings": {"name": "Einstellungen", "system": True}}
        await self.phone.checkin(apps=True)

    async def put(self, package, status=200, **body):
        out = await self.api("PUT", f"/devices/{self.id}/apps/{package}", body, status=status)
        await self.phone.checkin(apps=True)
        return out

    async def row(self, package):
        return next(a for a in await self.api("GET", f"/devices/{self.id}/apps") if a["identifier"] == package)

    async def test_lock_survives_reinstall(self):
        await self.start()
        await self.put(GAME, lock="on", keep=True)
        self.assertEqual((self.phone.policy["app_rules"]["blocked"], self.phone.policy["app_rules"]["keep"]), ([GAME], [GAME]))
        self.assertEqual((await self.row(GAME))["control"], {"intent": "", "effective": "", "lock": "on", "keep": True, "fixed": False, "limited": False})
        self.phone.apps.pop(GAME)
        await self.phone.checkin(apps=True)
        self.assertFalse((await self.row(GAME))["installed"])
        self.assertEqual(self.phone.policy["app_rules"]["blocked"], [GAME])
        await self.put(GAME)
        self.assertNotIn("app_rules", self.phone.policy)

    async def test_goes_before_policies(self):
        await self.start()
        await self.policy([{"type": "android.apps", "values": {"Mode": "block", "Blocked": [GAME, CHAT]}}])
        await self.put(GAME, lock="allow")
        self.assertEqual(self.phone.policy["app_rules"]["blocked"], [CHAT])
        await self.policy([{"type": "android.apps", "values": {"Mode": "allow", "Allowed": [CHAT]}}], name="Nur diese")
        await self.put(CHAT, lock="on")
        self.assertEqual((self.phone.policy["app_rules"]["allowed"], self.phone.policy["app_rules"]["blocked"]), ([GAME], [CHAT]))

    async def test_adopt_offer_and_remove(self):
        await self.start()
        await self.put(CHAT, intent="required", lock="allow")
        entry = self.phone.policy["apps"][0]
        self.assertEqual((entry["package"], entry["intent"], entry["remove_on_unenroll"]), (CHAT, "required", False))
        catalog = await self.api("GET", "/apps")
        self.assertEqual([(a["name"], a["identifier"]) for a in catalog], [("Chat", CHAT)])
        await self.put(CHAT, intent="available")
        self.assertEqual(self.phone.policy["apps"], [])
        self.assertEqual((await self.row(CHAT))["control"]["intent"], "available")
        await self.put(CHAT, lock="on")                     # sperren löst die Zuweisung
        self.assertEqual((await self.row(CHAT))["control"]["intent"], "")
        await self.put(CHAT, intent="remove")
        self.assertEqual(self.phone.policy["apps"][0]["intent"], "remove")
        self.assertEqual(len(await self.api("GET", "/apps")), 1)

    async def test_lock_beats_assignment_for_all(self):
        await self.start()
        app = await self.api("POST", "/apps", {"platform": "android", "store_id": GAME, "name": "Spiel"})
        await self.api("PUT", f"/assignments/app/{app['id']}", [{"target": "all", "intent": "required"}])
        await self.phone.checkin()
        self.assertEqual((await self.row(GAME))["control"]["effective"], "required")
        await self.put(GAME, lock="on")
        self.assertEqual((self.phone.policy["apps"], self.phone.policy["app_rules"]["blocked"]), ([], [GAME]))

    async def test_only_this_device(self):
        await self.start()
        other, _ = await self.device()
        await self.put(CHAT, intent="required", keep=True)
        await other.checkin()
        self.assertEqual(other.policy["apps"], [])
        self.assertNotIn("app_rules", other.policy)

    async def test_refused(self):
        await self.start()
        self.assertTrue((await self.row("com.android.settings"))["control"]["fixed"])
        await self.put("com.android.settings", 400, lock="on")
        await self.put("de.phytech.rimperio.mdm", 400, intent="remove")
        await self.put("com.android.camera", 400, intent="remove")
        await self.put("unsinn", 400, lock="on")
        await self.put(GAME, 400, lock="on", intent="required")
        await self.put(GAME, 422, lock="vielleicht")

    async def test_device_error_is_shown(self):
        await self.start()
        self.phone.fail["app_rules"] = f"lässt sich nicht sperren: {GAME}"
        await self.put(GAME, lock="on")
        await self.phone.checkin()
        self.assertIn("nicht sperren", (await self.row(GAME))["error"])
        self.assertEqual((await self.row(CHAT))["error"], "")


if __name__ == "__main__":
    unittest.main()
