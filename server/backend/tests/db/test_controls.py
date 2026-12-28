# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.19.01.00
# Beschreibung: RIMPERIO - Mobilgeräte: Einstellungen eines Android-Handys aus der Ferne ändern
# ==============================================================================
import asyncio
import json
from datetime import datetime, timedelta
import unittest

from base import sim  # noqa: F401
from test_android import AndroidCase

HOME = {"mode": "home"}
NOTHING = {"write": False, "dnd": False, "secure": False, "battery": True, "notify": True, "lock": False, "install": True,
           "files": False, "usage": False, "location": False}


class ControlsCase(AndroidCase):
    async def phone(self, *, access=None, mode="app", org=HOME, **more):
        await self.ready(**org)
        phone, device_id = await self.device(mode=mode, agent_version="1.9.0", **more)
        phone.controls = {"raw": {"system/screen_off_timeout": "30000", "system/font_scale": "1.0", "global/private_dns_mode": None},
                          "own": {"brightness": 40, "volume_ring": 60, "dnd": "off"}, "access": {**NOTHING, **(access or {})},
                          "choices": {"ringtone": [["content://media/internal/audio/media/7", "Morgentau"]]}}
        await phone.checkin()
        return phone, device_id

    async def item(self, device_id, key):
        found = await self.api("GET", f"/devices/{device_id}/controls")
        return next(i for g in found["groups"] for i in g["items"] if i["key"] == key)

    async def put(self, device_id, status=200, clear=(), user="chef", **values):
        body = {"set": {k: v if isinstance(v, dict) else {"value": v} for k, v in values.items()}, "clear": list(clear)}
        return await self.api("PUT", f"/devices/{device_id}/controls", body, status=status, user=user)


class TestControls(ControlsCase):
    async def test_shows_what_the_phone_says(self):
        await self.ready(**HOME)
        phone, device_id = await self.device(mode="app", agent_version="1.8.0")
        found = await self.api("GET", f"/devices/{device_id}/controls")
        self.assertFalse(found["supported"])
        self.assertIn("zu alt (1.8.0)", found["reason"])
        phone.info["agent_version"] = "1.9.0"
        phone.controls = {"raw": {"system/screen_off_timeout": "30000", "system/accelerometer_rotation": None, "secure/fremd": "x"},
                          "own": {"brightness": 40, "erfunden": 1, "bluetooth": None},
                          "access": NOTHING, "choices": {}}
        await phone.checkin()
        found = await self.api("GET", f"/devices/{device_id}/controls")
        self.assertTrue(found["supported"])
        items = {i["key"]: i for g in found["groups"] for i in g["items"]}
        self.assertEqual((items["screen_timeout"]["value"], items["screen_timeout"]["text"]), ("30000", "30 Sekunden"))
        self.assertEqual((items["brightness"]["value"], items["brightness"]["text"], items["brightness"]["missing"]), ("40", "40 %", "write"))
        self.assertEqual((items["volume_ring"]["missing"], items["private_dns"]["missing"]), ("", "secure"))
        self.assertEqual(items["touch_sounds"]["value"], "")         # nicht gemeldet: unbekannt, nicht „Ein“
        self.assertEqual((items["bluetooth"]["possible"], items["bluetooth"]["reason"]), (False, "gibt es auf diesem Handy nicht"))
        self.assertNotIn("vibrate_on_ring", items)                   # gab es nur bis Android 12
        self.assertFalse(items["wifi"]["possible"])                  # Android 16 ohne volle Verwaltung
        self.assertNotIn("bans", [g["key"] for g in found["groups"]])
        self.assertEqual((found["access"]["level"], found["access"]["on_phone"]), ("basic", True))
        self.assertIn("pm grant de.phytech.rimperio.mdm", found["access"]["commands"]["secure"])
        self.assertNotIn("fremd", json.dumps(phone.policy["controls"]["read"]))

    async def test_change_reaches_the_phone_at_once(self):
        phone, device_id = await self.phone(access={"write": True})
        waiting = asyncio.create_task(phone.post("wait"))
        await asyncio.sleep(0.3)
        out = await self.put(device_id, screen_timeout="120000", brightness=55, volume_ring=20, ringtone="content://media/internal/audio/media/7")
        self.assertEqual(out["waiting"], 4)
        self.assertTrue((await asyncio.wait_for(waiting, 10)).json()["work"])
        await phone.checkin()
        steps = {s["key"]: s for s in phone.policy["controls"]["set"]}
        self.assertEqual(steps["screen_timeout"]["write"], [["system", "screen_off_timeout", "120000"]])
        self.assertEqual((steps["brightness"]["value"], steps["brightness"]["hold"], steps["ringtone"]["text"]), ("55", False, "Morgentau"))
        found = await self.item(device_id, "screen_timeout")
        self.assertEqual((found["value"], found["state"], found["wanted"]["text"], found["wanted"]["by"]), ("120000", "ok", "2 Minuten", "chef"))
        self.assertEqual((await self.item(device_id, "brightness"))["value"], "55")
        history = json.dumps(await self.api("GET", f"/devices/{device_id}/history"), ensure_ascii=False)
        self.assertIn("Bildschirm aus nach: 2 Minuten", history)

    async def test_new_stamp_only_when_something_was_set(self):
        phone, device_id = await self.phone(access={"write": True})
        await self.put(device_id, rotation="on")
        await phone.checkin()
        first = phone.policy["controls"]["set"][0]["stamp"]
        await phone.checkin()
        self.assertEqual(phone.policy["controls"]["set"][0]["stamp"], first)
        await self.put(device_id, rotation={"value": "on", "hold": True})
        await phone.checkin()
        step = phone.policy["controls"]["set"][0]
        self.assertNotEqual(step["stamp"], first)
        self.assertTrue(step["hold"])
        await self.put(device_id, clear=["rotation"])
        await phone.checkin()
        self.assertEqual(phone.policy["controls"]["set"], [])
        found = await self.item(device_id, "rotation")
        self.assertEqual((found["wanted"], found["state"], found["value"]), (None, "", "on"))     # bleibt, wie es ist

    async def test_opening_the_page_asks_the_phone(self):
        from app import agentwake
        from app.database import async_session
        from app.mdm import android
        from app.models import MdmDevice, MdmDeviceControl
        phone, device_id = await self.phone(access={"write": True})

        async def look(ask="true"):
            return await self.api("GET", f"/devices/{device_id}/controls?ask={ask}")

        async def work():
            async with async_session() as db:
                return await android.has_work(db, await db.get(MdmDevice, device_id))

        self.assertFalse((await look())["asked"])                    # gerade erst gemeldet
        async with async_session() as db:
            (await db.get(MdmDeviceControl, device_id)).seen_at = datetime.utcnow() - timedelta(minutes=5)
            await db.commit()
        self.assertFalse(await work())
        self.assertFalse((await look("false"))["asked"])
        self.assertFalse(await work())
        agentwake._last_wait.clear()
        self.assertFalse((await look())["asked"])                    # nicht verbunden: Der alte Stand gilt weiter
        self.assertTrue(await work())
        agentwake.mark_waiting(android.wait_id(device_id))
        self.assertTrue((await look())["asked"])
        phone.controls["own"]["brightness"] = 75                     # die Person hat umgestellt
        await phone.checkin()
        self.assertEqual((await self.item(device_id, "brightness"))["value"], "75")
        self.assertFalse(await work())

    async def test_newer_wish_replaces_a_contradicting_one(self):
        phone, device_id = await self.phone(access={"write": True, "dnd": True, "secure": True})

        async def left(**values):
            await self.put(device_id, **values)
            await phone.checkin()
            return {s["key"] for s in phone.policy["controls"]["set"]}

        self.assertEqual(await left(brightness=30), {"brightness"})
        self.assertEqual(await left(brightness_auto="off"), {"brightness", "brightness_auto"})      # passt zusammen
        self.assertEqual(await left(brightness_auto="on"), {"brightness_auto"})
        self.assertEqual(await left(volume_ring=20, volume_media=10), {"brightness_auto", "volume_ring", "volume_media"})
        self.assertEqual(await left(ringer="vibrate"), {"brightness_auto", "volume_media", "ringer"})
        self.assertEqual(await left(dnd="priority"), {"brightness_auto", "volume_media", "dnd"})
        history = json.dumps(await self.api("GET", f"/devices/{device_id}/history"), ensure_ascii=False)
        self.assertIn("Klingelmodus: keine Vorgabe mehr", history)

    async def test_missing_grant_is_said_and_made_up_for(self):
        phone, device_id = await self.phone()
        await self.put(device_id, font_scale="1.3", private_dns="family.adguard-dns.com")
        self.assertEqual((await self.item(device_id, "font_scale"))["state"], "grant")
        await phone.checkin()
        found = await self.item(device_id, "font_scale")
        self.assertEqual((found["state"], found["value"]), ("grant", "1.0"))
        self.assertIn("Systemeinstellungen ändern", found["error"])
        self.assertIn("erweiterte Freigabe", (await self.item(device_id, "private_dns"))["error"])
        phone.controls["access"].update(write=True, secure=True)
        await phone.checkin()
        self.assertEqual((await self.item(device_id, "font_scale"))["value"], "1.3")
        found = await self.item(device_id, "private_dns")
        self.assertEqual((found["value"], found["state"], found["text"]), ("family.adguard-dns.com", "ok", "Jugendschutz und Werbung (AdGuard)"))
        self.assertEqual((await self.api("GET", f"/devices/{device_id}/controls"))["access"]["level"], "secure")

    async def test_error_from_the_phone(self):
        phone, device_id = await self.phone(access={"write": True})
        phone.fail["control:rotation"] = "Android lehnt das ab"
        await self.put(device_id, rotation="on")
        await phone.checkin()
        found = await self.item(device_id, "rotation")
        self.assertEqual((found["state"], found["error"]), ("error", "Android lehnt das ab"))

    async def test_wrong_values(self):
        phone, device_id = await self.phone(access={"write": True, "secure": True})
        for key, value, text in (("brightness", 140, "0 bis 100"), ("brightness", "hell", "0 bis 100"), ("rotation", "vielleicht", "Ein oder Aus"),
                                 ("screen_timeout", "7", "geht hier nicht"), ("private_dns", "kein host", "geht hier nicht"),
                                 ("ringtone", "content://fremd", "kennt das Handy nicht"), ("gibtsnicht", "1", "gibt es nicht"),
                                 ("wifi", "off", "volle"), ("device_name", "", "fehlt"),
                                 ("raw:secure/enabled_accessibility_services", "x", "nur am Handy selbst"),
                                 ("raw:secure/default_input_method", "x", "nur am Handy selbst"), ("raw:andere/name", "x", "nur am Handy selbst")):
            out = await self.put(device_id, 400, **{key: value})
            self.assertIn(text, out["detail"], key)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}/controls"))["waiting"], 0)
        await self.put(device_id, 403, user="gast", rotation="on")
        await self.api("GET", f"/devices/{device_id}/controls", user="gast")

    async def test_any_other_value(self):
        phone, device_id = await self.phone(access={"secure": True})
        await phone.post("checkin", {"info": phone.info, "can": ["details"], "policy": phone.policy["token"], "details": [
            {"title": "Einstellungen: sicher (secure)", "rows": [["sleep_timeout", "1"], ["enabled_accessibility_services", "x"]]},
            {"title": "Akku", "rows": [["Stand", "80 %"]]}]})
        found = await self.api("GET", f"/devices/{device_id}/controls/raw")
        self.assertEqual([(r["name"], r["locked"]) for r in found["rows"]], [("sleep_timeout", False), ("enabled_accessibility_services", True)])
        await self.put(device_id, **{"raw:secure/sleep_timeout": "90"})
        await phone.checkin()
        self.assertEqual(phone.policy["controls"]["set"][0]["write"], [["secure", "sleep_timeout", "90"]])
        found = await self.item(device_id, "raw:secure/sleep_timeout")
        self.assertEqual((found["value"], found["state"], found["title"]), ("90", "ok", "sleep_timeout (secure)"))

    async def test_copy_to_the_family(self):
        first, first_id = await self.phone(access={"write": True, "secure": True})
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "max_uses": 1})
        from simandroid import SimAndroid
        second = SimAndroid(self.http, mode="app", agent_version="1.9.0", os_version="11")
        second_id = (await second.enroll(out["token"]))["device_id"]
        second.controls = {"raw": {}, "own": {}, "access": {**NOTHING, "write": True, "secure": True},
                           "choices": {"alarm_sound": [["content://media/internal/audio/media/7", "Hahn"]]}}
        await second.checkin()
        await self.put(first_id, private_dns={"value": "dns.quad9.net", "hold": True}, bold_text="on", brightness=30,
                       ringtone="content://media/internal/audio/media/7")
        out = await self.api("POST", f"/devices/{first_id}/controls/copy", {"device_ids": [first_id, second_id]})
        self.assertEqual([(r["device_id"], r["copied"], sorted(r["left"])) for r in out], [(second_id, 2, ["Fettschrift", "Klingelton"])])
        await second.checkin()
        self.assertEqual({s["key"]: s["hold"] for s in second.policy["controls"]["set"]}, {"private_dns": True, "brightness": False})
        # Klingeltöne haben auf jedem Handy eine andere Nummer: Es zählt der Name.
        second.controls["choices"]["ringtone"] = [["content://media/internal/audio/media/7", "Glocke"], ["content://media/internal/audio/media/19", "Morgentau"]]
        await second.checkin()
        out = await self.api("POST", f"/devices/{first_id}/controls/copy", {"device_ids": [second_id]})
        self.assertEqual((out[0]["copied"], out[0]["left"]), (3, ["Fettschrift"]))
        await second.checkin()
        self.assertEqual(second.controls["own"]["ringtone"], "content://media/internal/audio/media/19")

    def test_catalog_keeps_to_its_own_rules(self):
        from app.mdm import controls
        for control in controls.known().values():
            for name in control.names:
                self.assertIsNone(controls.FORBIDDEN.search(name.partition("/")[2]), f"{control.key}: {name} lehnt das Handy ab")
            self.assertTrue(set(control.needs) <= {"free", "write", "dnd", "secure", "owner"}, control.key)
            if control.kind == "choice" and not control.phone:
                self.assertTrue(control.options, control.key)
            if control.default and control.options:
                self.assertIn(control.default, {o.value for o in control.options}, control.key)
        for pair in controls.RIVALS:
            for key, values in pair:
                known = {o.value for o in controls.known()[key].options}
                self.assertTrue(set(values) <= known, key)

    async def test_old_android_has_its_own_switch(self):
        phone, device_id = await self.phone(access={"write": True}, os_version="11")
        found = await self.api("GET", f"/devices/{device_id}/controls")
        items = {i["key"]: i for g in found["groups"] for i in g["items"]}
        self.assertTrue(items["vibrate_on_ring"]["possible"])
        self.assertEqual(items["vibrate"]["reason"], "braucht Android 13")
        self.assertFalse(found["access"]["on_phone"])                # ohne WLAN-Debugging hilft nur ein PC

    async def test_not_on_private_or_apple_devices(self):
        await self.ready()                                                       # Enterprise
        phone, device_id = await self.device(mode="work", agent_version="1.9.0")
        found = await self.api("GET", f"/devices/{device_id}/controls")
        self.assertEqual((found["supported"], found["groups"]), (False, []))
        self.assertIn("gehört der Person", found["reason"])
        self.assertNotIn("controls", phone.policy)
        await self.put(device_id, 400, rotation="on")

    async def test_survives_backup_table_list(self):
        from app import backup
        from app.models import MDM_TABLES
        self.assertIn("mdm_device_controls", {t.name for t in MDM_TABLES})
        self.assertIn("mdm_device_controls", {t for g in backup.TABLE_GROUPS.values() for t in g} if hasattr(backup, "TABLE_GROUPS") else
                      open(backup.__file__).read())


class TestOwner(ControlsCase):
    async def test_bans_for_one_device(self):
        phone, device_id = await self.phone(mode="owner", org={"mode": "home"})
        await self.put(device_id, **{"ban:allowCamera": "off", "wifi": "on", "passcode": "medium"})
        await phone.checkin()
        self.assertEqual(phone.policy["passcode"]["complexity"], "medium")
        named = json.dumps([phone.policy.get("off"), phone.policy.get("restrictions")]).lower()
        self.assertIn("camera", named)
        found = await self.item(device_id, "ban:allowCamera")
        self.assertEqual((found["value"], found["state"], found["holdable"], found["text"]), ("off", "ok", False, "Verboten"))
        self.assertEqual([s["key"] for s in phone.policy["controls"]["set"]], ["wifi"])
        await self.put(device_id, **{"ban:allowCamera": "on"})
        await phone.checkin()
        self.assertIsNone((await self.item(device_id, "ban:allowCamera"))["wanted"])
        self.assertNotIn("camera", json.dumps([phone.policy.get("off"), phone.policy.get("restrictions")]).lower())

    async def test_becomes_fully_managed_without_reset(self):
        phone, device_id = await self.phone(access={"write": True})
        await self.put(device_id, rotation="on")
        await phone.checkin()
        phone.mode = "owner"
        await phone.checkin()
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((found["channel"], found["supervised"], found["status"]), ("owner", True, "enrolled"))
        found = await self.api("GET", f"/devices/{device_id}/controls")
        self.assertEqual(found["access"]["level"], "owner")
        self.assertIn("bans", [g["key"] for g in found["groups"]])
        self.assertEqual((await self.item(device_id, "rotation"))["value"], "on")
        history = json.dumps(await self.api("GET", f"/devices/{device_id}/history"), ensure_ascii=False)
        self.assertIn("Jetzt vollständig verwaltet", history)

    async def test_same_phone_keeps_its_entry(self):
        phone, device_id = await self.phone(access={"write": True})
        await self.put(device_id, rotation="on", font_scale={"value": "1.3", "hold": True})
        phone.mode = "owner"
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["channel"], "owner")
        await self.http.post("/api/mdm/android/gone", headers={"Authorization": f"Bearer {phone.token}"})
        phone.mode, phone.policy, phone.done = "app", {}, {}
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "max_uses": 1})
        self.assertEqual((await phone.enroll(out["token"]))["device_id"], device_id)
        await phone.checkin()
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((found["channel"], found["supervised"], found["status"]), ("app", False, "enrolled"))
        self.assertEqual([s["key"] for s in phone.policy["controls"]["set"]], ["font_scale"])        # nur Festgehaltenes gilt weiter
        self.assertEqual(len(await self.api("GET", "/devices")), 1)

    async def test_already_fully_managed_phone_may_use_the_family_link(self):
        await self.ready(**HOME)
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "max_uses": 1})
        from simandroid import SimAndroid
        phone = SimAndroid(self.http, mode="owner", agent_version="1.9.0")
        device_id = (await phone.enroll(out["token"]))["device_id"]
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["channel"], "owner")
        await self.ready(mode="company")
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "ownership": "personal", "max_uses": 1})
        self.assertIn("gehört", (await SimAndroid(self.http, mode="owner").enroll(out["token"], 403))["error"])

    async def test_bans_from_a_policy_are_shown(self):
        phone, device_id = await self.phone(mode="owner")
        await self.policy([{"type": "android.restrictions", "values": {"allowCamera": False, "allowNfc": True}},
                           {"type": "android.passcode", "values": {"Complexity": "high"}}])
        await phone.checkin()
        found = await self.item(device_id, "ban:allowCamera")
        self.assertEqual((found["value"], found["possible"], found["wanted"]), ("off", False, None))
        self.assertIn("Richtlinie", found["reason"])
        self.assertTrue((await self.item(device_id, "ban:allowNfc"))["possible"])
        await self.put(device_id, passcode="low")
        await phone.checkin()
        self.assertEqual((await self.item(device_id, "passcode"))["value"], "high")      # die strengere Vorgabe gilt
        self.assertEqual(phone.policy["passcode"]["complexity"], "high")

    async def test_google_backup_stays_on_in_the_family(self):
        phone, device_id = await self.phone(mode="owner")
        self.assertTrue(phone.policy["backup"])
        self.assertEqual((await self.item(device_id, "ban:allowBackup"))["value"], "on")
        await self.put(device_id, **{"ban:allowBackup": "off"})
        await phone.checkin()
        self.assertNotIn("backup", phone.policy)
        self.assertIn("backup_service", phone.policy["off"])
        await self.ready(mode="company")
        phone, device_id = await self.device(mode="owner", agent_version="1.9.0")
        phone.controls = {"raw": {}, "own": {}, "access": NOTHING, "choices": {}}
        await phone.checkin()
        self.assertNotIn("backup", phone.policy)
        self.assertEqual((await self.item(device_id, "ban:allowBackup"))["value"], "off")
        await self.put(device_id, **{"ban:allowBackup": "on"})
        await phone.checkin()
        self.assertTrue(phone.policy["backup"])

    async def test_private_phone_never_becomes_fully_managed(self):
        await self.ready(mode="company")
        phone, device_id = await self.device(mode="work", agent_version="1.9.0")
        phone.mode = "owner"
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["channel"], "work")


if __name__ == "__main__":
    unittest.main()
