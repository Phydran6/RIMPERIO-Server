# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.21.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: Gerätedaten und Logs mit einem simulierten Android-Gerät
# ==============================================================================
import time
import unittest

from test_android import AndroidCase

SECTIONS = [{"title": "Akku", "rows": [["Temperatur", "28 °C"], ["kaputt"], ["NUL", "a\x00b"]]}, {"title": "Leer", "rows": []}, "Unsinn"]


def line(key, message, source="agent", level="info", ago=0):
    return {"key": key, "message": message, "source": source, "level": level, "at": int((time.time() - ago) * 1000)}


class TestDetails(AndroidCase):
    async def post(self, phone, **body):
        return (await phone.post("checkin", {"info": phone.info, "can": ["details"], "policy": phone.policy["token"], **body})).json()

    async def test_asked_once_and_shown(self):
        await self.ready()
        phone, device_id = await self.device()
        self.assertTrue(phone.policy["report"]["details"])
        self.assertIn("details", (await self.post(phone))["want"])
        out = await self.post(phone, details=SECTIONS, apps=[{"package": "org.beispiel", "name": "Beispiel", "details": {
            "installer": "com.android.vending", "permissions": ["CAMERA"], "fremd": "x"}}])
        self.assertNotIn("details", out.get("want", []))
        found = await self.api("GET", f"/devices/{device_id}/details")
        self.assertEqual(found["sections"], [{"title": "Akku", "rows": [["Temperatur", "28 °C"], ["NUL", "ab"]]}])
        apps = await self.api("GET", f"/devices/{device_id}/apps")
        self.assertEqual(apps[0]["details"], {"installer": "com.android.vending", "permissions": ["CAMERA"]})

    async def test_not_on_personal_devices(self):
        await self.ready(device_logs=True)
        phone, device_id = await self.device(mode="work")
        self.assertEqual((phone.policy["report"]["details"], phone.policy["report"]["logs"]), (False, []))
        self.assertNotIn("details", (await self.post(phone, details=SECTIONS)).get("want", []))
        self.assertEqual(await self.api("GET", f"/devices/{device_id}/details"), {"allowed": False, "sections": [], "at": None})
        self.assertEqual((await phone.post("logs", {"lines": [line("1", "x")]})).json()["stored"], 0)


class TestLogs(AndroidCase):
    async def test_off_by_default(self):
        await self.ready()
        phone, device_id = await self.device()
        self.assertEqual(phone.policy["report"]["logs"], [])
        self.assertEqual((await phone.post("logs", {"lines": [line("1", "x")]})).json()["stored"], 0)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}/logs"))["lines"], [])

    async def test_store_search_and_cleanup(self):
        await self.ready(device_logs=True, logs_days=7)
        phone, device_id = await self.device()
        self.assertEqual(phone.policy["report"]["logs"], ["agent", "security"])
        lines = [line("1", "Gerät gestartet", ago=30), line("2", "Falscher Code", "security", "warning", ago=20),
                 line("3", "100% voll", ago=10), line("4", "beispiel.de", "network"), line("5", "uralt", ago=9 * 86400), "Unsinn"]
        self.assertEqual((await phone.post("logs", {"lines": lines})).json()["stored"], 4)      # Netzwerk ist nicht erlaubt
        self.assertEqual((await phone.post("logs", {"lines": lines})).json()["stored"], 0)      # doppelt geschickt

        async def texts(query=""):
            return [x["message"] for x in (await self.api("GET", f"/devices/{device_id}/logs?{query}"))["lines"]]
        self.assertEqual(await texts(), ["100% voll", "Falscher Code", "Gerät gestartet", "uralt"])
        self.assertEqual(await texts("level=warning"), ["Falscher Code"])
        self.assertEqual(await texts("source=security"), ["Falscher Code"])
        self.assertEqual(await texts("q=0%25"), ["100% voll"])
        first = await self.api("GET", f"/devices/{device_id}/logs?limit=2")
        self.assertTrue(first["more"])
        self.assertEqual(await texts(f"limit=2&before={first['lines'][-1]['id']}"), ["Gerät gestartet", "uralt"])
        from app.mdm import engine
        async with self.session() as db:
            await engine.cleanup(db)
            await db.commit()
        self.assertEqual(len(await texts()), 3)
        other, _ = await self.device()
        self.assertEqual((await other.post("logs", {"lines": [line("1", "anderes Gerät")]})).json()["stored"], 1)
        self.assertEqual(len(await texts()), 3)

    async def test_without_key(self):
        await self.ready(device_logs=True)
        self.assertEqual((await self.http.post("/api/mdm/android/logs", json={"lines": []})).status_code, 401)


if __name__ == "__main__":
    unittest.main()
