# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.21.05.00
# Beschreibung: RIMPERIO - Mobilgeräte: ganzer Ablauf mit einem simulierten Android-Gerät
# ==============================================================================
import asyncio
import json
import unittest

from base import BASE, MdmCase, sim  # noqa: F401
from simandroid import SimAndroid, apk

ALL = [{"target": "all"}]
ADDON = apk("de.phytech.rimperio.sms", "1.0.0", 10000, "RIMPERIO SMS", "Phytech")


class AndroidCase(MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app.mdm import agentapk
        for file in agentapk.DATA_DIR.glob("*.apk"):
            file.unlink()

    async def ready(self, **settings):
        await self.api("PUT", "/org", {"name": "Beispiel GmbH", "server_url": BASE, "settings": {"mode": "company", **settings}})
        await self.api("POST", "/android-agent/upload", raw=apk("de.phytech.rimperio.mdm", "1.0.0", 100, "RIMPERIO", "Phytech"))

    async def device(self, *, invite=None, mode="owner", user="chef", **more):
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": mode, "max_uses": 1, **(invite or {})}, user=user)
        phone = SimAndroid(self.http, mode=mode, **more)
        device_id = (await phone.enroll(out["token"]))["device_id"]
        await phone.checkin()
        return phone, device_id

    async def policy(self, content, *, name="Test", assign=ALL, status=200):
        out = await self.api("POST", "/profiles", {"name": name, "platform": "android", "content": content}, status=status)
        if status == 200 and assign:
            await self.api("PUT", f"/assignments/profile/{out['id']}", assign)
        return out


class TestEnroll(AndroidCase):
    async def test_owner_by_qr(self):
        await self.api("PUT", "/org", {"name": "Beispiel GmbH", "server_url": BASE, "settings": {"mode": "company"}})
        from app.mdm import agentapk
        old, agentapk.API = agentapk.API, "http://127.0.0.1:9"       # GitHub nicht erreichbar
        try:
            out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner"}, status=409)
        finally:
            agentapk.API = old
        self.assertIn("Verwaltungs-App", out["detail"])
        await self.api("POST", "/android-agent/upload", raw=apk("com.example.falsch"), status=400)
        await self.ready()
        self.assertEqual((await self.api("GET", "/android-agent"))["version"], "1.0.0")
        await self.api("POST", "/android-agent/upload", raw=apk("de.phytech.rimperio.mdm", signer="Fremd"), status=400)
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner", "user_name": "Ada", "max_uses": 1,
                                                      "options": {"wifi_ssid": "Büro", "wifi_password": "sehr-geheim"}})
        self.assertTrue(out["provisioning_qr"].startswith("data:image/png"))
        self.assertIn("dpm set-device-owner", out["adb"][1])
        self.assertNotIn("sehr-geheim", json.dumps(await self.api("GET", "/enrollments")))
        page = await self.http.get(out["url"], headers={"User-Agent": "Mozilla/5.0 (Linux; Android 16; Pixel 10)"})
        self.assertIn("sechsmal", page.text)
        self.assertEqual((await self.http.get("/api/mdm/android/agent.apk")).status_code, 200)
        wrong = SimAndroid(self.http, mode="work")
        self.assertIn("vollständig", (await wrong.enroll(out["token"], 403))["error"])
        phone = SimAndroid(self.http)
        device_id = (await phone.enroll(out["token"]))["device_id"]
        await SimAndroid(self.http).enroll(out["token"], 403)        # Einladung ist verbraucht
        await phone.checkin(apps=True)
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((found["model"], found["user_name"], found["supervised"], found["battery"]), ("Google Pixel 10", "Ada", True, 80))
        self.assertEqual(found["status"], "enrolled")

    async def test_work_profile_on_own_phone(self):
        await self.ready()
        phone, device_id = await self.device(mode="work", invite={"user_name": "Bo"})
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((found["ownership"], found["imei"], found["supervised"]), ("personal", "", False))
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "wipe", "confirm": found["display_name"]}, status=400)
        response = await self.http.post("/api/mdm/android/gone", headers={"Authorization": f"Bearer {phone.token}"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "unenrolled")
        await phone.checkin()
        self.assertTrue(phone.released)

    async def test_progress_is_visible_before_the_device_exists(self):
        await self.ready()
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "work", "max_uses": 1})

        async def state():
            return (await self.api("GET", "/enrollments"))[0]["progress"]

        async def report(step, status=200, code=out["token"], **more):
            answer = await self.http.post("/api/mdm/android/progress", json={"code": code, "step": step, **more})
            self.assertEqual(answer.status_code, status, answer.text)
            return answer.json()
        self.assertEqual((await state())["step"], "waiting")
        await self.http.get(out["url"], headers={"User-Agent": "Mailvorschau"})
        self.assertEqual((await state())["step"], "waiting")
        phone_browser = {"User-Agent": "Mozilla/5.0 (Linux; Android 16; SM-S931B)"}
        await self.http.get(out["url"], headers=phone_browser)
        self.assertEqual((await state())["step"], "opened")
        info = {"manufacturer": "samsung", "model": "SM-S931B", "os_version": "16"}
        self.assertEqual((await report("blocked", text="Es gibt schon ein Arbeitsprofil", info=info))["org"], "Beispiel GmbH")
        await self.http.get(out["url"], headers=phone_browser)      # noch einmal geöffnet: der Grund bleibt stehen
        now = await state()
        self.assertEqual((now["step"], now["level"], now["device"]), ("blocked", "error", "Samsung SM-S931B · Android 16"))
        self.assertIn("schon ein", now["text"])
        await report("done", 400)
        await report("app", 403, code="FALSCH")
        await SimAndroid(self.http, mode="owner").enroll(out["token"], 403)
        now = await state()
        self.assertEqual(now["step"], "failed")
        self.assertIn("Arbeitsprofil", now["text"])
        await SimAndroid(self.http, mode="work").enroll(out["token"])
        self.assertEqual((await state())["step"], "done")
        await SimAndroid(self.http, mode="work").enroll(out["token"], 403)   # verbraucht - ändert nichts mehr
        await report("failed", 403)
        self.assertEqual((await state())["step"], "done")

    async def test_without_a_work_profile(self):
        """Die App läuft im privaten Bereich: Apps und Bestand ja, alles was Verwaltungsrechte braucht nein."""
        await self.ready(mode="home", location="always")
        invite = {"platform": "android", "channel": "app", "ownership": "company", "max_uses": 1}
        out = await self.api("POST", "/enrollments", invite)
        page = (await self.http.get(out["url"], headers={"User-Agent": "Mozilla/5.0 (Linux; Android 16; Pixel 10)"})).text
        self.assertIn("Es entsteht kein Arbeitsprofil", page)
        self.assertIn("rimperio-mdm://enroll?", page)
        old = await self.http.post("/api/mdm/android/progress", json={"code": out["token"], "step": "app"})
        self.assertEqual(old.status_code, 403)                      # ältere App: legte sonst ein Arbeitsprofil an
        self.assertIn("zu alt", (await self.api("GET", "/enrollments"))[0]["progress"]["text"])
        new = await self.http.post("/api/mdm/android/progress", json={"code": out["token"], "step": "app", "can": ["app"]})
        self.assertEqual((new.json()["channel"], new.json()["ownership"], new.json()["mode"]), ("app", "company", "home"))
        await SimAndroid(self.http, mode="work").enroll(out["token"], 403)
        await self.policy([{"type": "android.restrictions", "values": {"allowCamera": False}}])
        phone = SimAndroid(self.http, mode="app", agent_version="1.5.0")
        device_id = (await phone.enroll(out["token"]))["device_id"]
        phone.apps = {"org.privat": {"name": "Privat", "version": "1", "version_code": "1"}}
        await phone.checkin(apps=True)
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((found["channel_label"], found["ownership"], found["supervised"]), ("Android ohne Arbeitsprofil", "company", False))
        self.assertEqual(phone.policy["restrictions"], [])
        self.assertIn("app_backup", phone.policy)
        self.assertNotIn("backup", phone.policy)
        rows = await self.api("GET", f"/devices/{device_id}/apps")
        self.assertEqual([(r["identifier"], r["control"]["limited"]) for r in rows], [("org.privat", True)])
        await self.api("PUT", f"/devices/{device_id}/apps/org.privat", {"intent": "", "lock": "on", "keep": False}, status=400)
        await self.api("PUT", f"/devices/{device_id}/apps/org.privat", {"intent": "remove", "lock": "", "keep": False})
        await phone.checkin()
        self.assertEqual([(a["package"], a["intent"]) for a in phone.policy["apps"]], [("org.privat", "remove")])
        for kind in ("wipe", "lost_on", "restart", "clear_passcode"):
            await self.api("POST", f"/devices/{device_id}/commands", {"kind": kind, "confirm": found["display_name"]}, status=400)
        for kind in ("locate", "lock", "lost_sound"):
            await self.api("POST", f"/devices/{device_id}/commands", {"kind": kind})
        await phone.checkin()
        self.assertEqual({c["kind"] for c in phone.seen}, {"locate", "lock", "lost_sound"})
        await self.api("PUT", f"/devices/{device_id}", {"ownership": "personal"})
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "locate"}, status=400)
        await self.api("POST", "/enrollments", {**invite, "child_id": 1}, status=400)

    async def test_family_never_gets_a_work_profile(self):
        """Egal, wer danach fragt: eine ältere App, eine alte Einladung oder ein Gerät, das schon eines angelegt hat."""
        browser = {"User-Agent": "Mozilla/5.0 (Linux; Android 16; Pixel 10)"}
        await self.api("PUT", "/org", {"name": "Familie Muster", "server_url": BASE})
        await self.api("POST", "/android-agent/upload", raw=apk("de.phytech.rimperio.mdm", "1.0.0", 100, "RIMPERIO", "Phytech"))
        wanted = {"platform": "android", "channel": "work", "ownership": "personal", "max_uses": 1}
        out = await self.api("POST", "/enrollments", wanted, status=400)         # noch nichts gewählt: erst fragen
        self.assertIn("nur bei Enterprise", out["detail"])
        self.assertNotIn("work", [k["channel"] for k in (await self.api("GET", "/enrollments/options"))["kinds"]])

        await self.api("PUT", "/org", {"settings": {"mode": "company"}})
        old = await self.api("POST", "/enrollments", wanted)
        self.assertEqual(old["channel"], "work")
        self.assertIn("richtet ein Arbeitsprofil ein", (await self.http.get(old["url"], headers=browser)).text)
        answer = await self.http.post("/api/mdm/android/progress", json={"code": old["token"], "step": "app", "can": ["app"]})
        self.assertEqual((answer.json()["channel"], answer.json()["mode"]), ("work", "company"))

        await self.api("PUT", "/org", {"settings": {"mode": "home"}})
        new = await self.api("POST", "/enrollments", wanted)
        self.assertEqual((new["channel"], new["channel_label"], new["ownership"]), ("app", "Android ohne Arbeitsprofil", "company"))
        self.assertEqual({r["channel"] for r in await self.api("GET", "/enrollments")}, {"app"})
        for invite in (old, new):
            page = (await self.http.get(invite["url"], headers=browser)).text
            self.assertIn("Es entsteht kein Arbeitsprofil", page)
            self.assertNotIn("richtet ein Arbeitsprofil ein", page)
            told = {"code": invite["token"], "step": "app"}
            self.assertEqual((await self.http.post("/api/mdm/android/progress", json=told)).status_code, 403)
            answer = await self.http.post("/api/mdm/android/progress", json={**told, "can": ["app"]})
            self.assertEqual((answer.json()["channel"], answer.json()["mode"], answer.json()["ownership"]), ("app", "home", "company"))
            await SimAndroid(self.http, mode="work").enroll(invite["token"], 403)
            phone = SimAndroid(self.http, mode="app")
            device_id = (await phone.enroll(invite["token"]))["device_id"]
            await phone.checkin()
            self.assertIn("app_backup", phone.policy)                            # gehört zum Haushalt, darf also alles
            self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["ownership"], "company")

    async def test_options_say_what_can_be_added(self):
        await self.ready()
        self.assertEqual([k["key"] for k in (await self.api("GET", "/enrollments/options"))["kinds"]],
                         ["own", "person", "private", "owner", "work", "app"])
        await self.api("PUT", "/org", {"name": "Familie Muster", "settings": {"mode": "home"}})
        out = await self.api("GET", "/enrollments/options")
        self.assertEqual((out["mode"], out["chosen"], out["address"], out["name"], out["mail"]), ("home", True, BASE, "Familie Muster", False))
        self.assertEqual([(k["key"], k["channel"], k["child"], k["best"]) for k in out["kinds"]],
                         [("app", "app", False, True), ("owner", "owner", True, False), ("own", "device", True, False)])
        self.assertEqual([bool(k["blocked"]) for k in out["kinds"]], [False, False, True])     # Apple: noch kein Push-Zertifikat
        await self.api("GET", "/enrollments/options", user="gast", status=403)

    async def test_invitation_by_mail_and_again(self):
        from unittest import mock
        from app import mail
        from app.mdm import invites
        await self.ready(mode="home")
        invite = {"platform": "android", "channel": "app", "user_name": "Anna", "user_email": "anna@example.com", "max_uses": 1, "send_mail": True}
        out = await self.api("POST", "/enrollments", invite)
        self.assertEqual((out["mailed"], "noch nicht eingerichtet" in out["mail_error"]), (False, True))
        with mock.patch.object(invites, "mail_config", return_value={"mode": "relay"}), \
                mock.patch.object(mail, "send", mock.AsyncMock()) as send:
            out = await self.api("POST", "/enrollments", invite)
            self.assertTrue(out["mailed"], out)
            _, to, subject, text = send.await_args.args
            self.assertEqual((to, subject), (["anna@example.com"], "Dein Handy bei Beispiel GmbH anmelden"))
            for part in ("Hallo Anna,", out["url"], "kein Arbeitsprofil", "nur für ein Gerät"):
                self.assertIn(part, text)
            self.assertTrue(out["progress"]["mailed"])
            # Adresse vertippt: neuer Link an die richtige, der alte gilt nicht mehr
            again = await self.api("POST", f"/enrollments/{out['id']}/resend", {"user_email": "anna@example.org", "send_mail": True})
            self.assertEqual((again["id"], again["user_email"], again["mailed"]), (out["id"], "anna@example.org", True))
            self.assertEqual(send.await_args.args[1], ["anna@example.org"])
            send.side_effect = RuntimeError("Postfach voll")
            self.assertIn("Postfach voll", (await self.api("POST", f"/enrollments/{out['id']}/resend", {"send_mail": True}))["mail_error"])
        self.assertEqual((await self.http.get(out["url"])).status_code, 404)
        last = await self.api("POST", f"/enrollments/{out['id']}/resend", {"days": 1})
        self.assertFalse(last["mailed"])
        await self.http.get(last["url"], headers={"User-Agent": "Mozilla/5.0 (Linux; Android 16; Pixel 10)"})
        self.assertEqual((await self.api("GET", "/enrollments"))[0]["progress"]["step"], "opened")
        await SimAndroid(self.http, mode="app").enroll(last["token"])
        used = await self.api("POST", f"/enrollments/{out['id']}/resend", {}, status=409)
        self.assertIn("schon benutzt", used["detail"])
        self.assertFalse((await self.api("GET", "/enrollments"))[0]["renewable"])
        for channel, part in (("owner", "sechsmal"), ("work", "Arbeitsprofil")):
            await self.api("PUT", "/org", {"settings": {"mode": "company" if channel == "work" else "home"}})
            with mock.patch.object(invites, "mail_config", return_value={"mode": "relay"}), \
                    mock.patch.object(mail, "send", mock.AsyncMock()) as send:
                await self.api("POST", "/enrollments", {**invite, "channel": channel})
                self.assertIn(part, send.await_args.args[3])

    async def test_new_phone_scans_the_code_from_the_page(self):
        await self.ready(mode="home")
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner", "max_uses": 1})
        for agent in ("Mozilla/5.0 (Windows NT 10.0)", "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X)",
                      "Mozilla/5.0 (Linux; Android 16; Pixel 10)"):
            page = await self.http.get(out["url"], headers={"User-Agent": agent})
            self.assertIn('src="data:image/png;base64,', page.text)
            self.assertIn("img-src data:", page.headers["content-security-policy"])

    async def test_from_work_profile_to_the_private_area(self):
        """Family: Ein Handy steckt noch in einem Arbeitsprofil. Umstellen, danach räumt sich das Profil selbst weg."""
        from unittest import mock
        from app.mdm import alerting
        await self.ready()
        old, old_id = await self.device(mode="work", invite={"user_name": "Bo", "user_email": "bo@example.com"})
        group = await self.api("POST", "/groups", {"name": "Eltern", "kind": "static"})
        await self.api("PUT", f"/devices/{old_id}", {"note": "Hülle blau", "group_ids": [group["id"]]})
        self.assertEqual((await self.api("GET", f"/devices/{old_id}"))["convert"], "")
        self.assertNotIn("obsolete", old.policy)
        await self.api("PUT", "/org", {"settings": {"mode": "home"}})
        self.assertIn("Arbeitsprofil", (await self.api("GET", f"/devices/{old_id}"))["convert"])
        await old.checkin()
        self.assertTrue(old.policy["obsolete"])
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "user_name": "Bo", "replaces": old_id, "max_uses": 5})
        self.assertEqual((out["replaces"], out["max_uses"]), (old_id, 1))
        phone = SimAndroid(self.http, mode="app")
        new_id = (await phone.enroll(out["token"]))["device_id"]
        new = await self.api("GET", f"/devices/{new_id}")
        self.assertEqual((new["note"], [g["name"] for g in new["groups"]], new["convert"]), ("Hülle blau", ["Eltern"], ""))
        with mock.patch.object(alerting, "inform", mock.AsyncMock()) as inform:
            await old.checkin()
            inform.assert_not_awaited()                             # gewollt - also keine Meldung „nicht mehr verwaltet“
        self.assertEqual([c["kind"] for c in old.seen], ["unenroll"])
        self.assertEqual((await self.api("GET", f"/devices/{old_id}"))["status"], "unenrolled")
        await self.api("POST", "/enrollments", {"platform": "android", "channel": "app", "replaces": 999}, status=404)

    async def test_phone_moves_out_of_the_work_profile_by_itself(self):
        await self.ready()
        old, old_id = await self.device(mode="work", invite={"user_name": "Bo"})
        self.assertIn("Firma", (await old.post("move", {}, 403)).json()["error"])            # Enterprise: bleibt
        await self.api("PUT", "/org", {"settings": {"mode": "home"}})
        first = (await old.post("move")).json()
        out = (await old.post("move")).json()
        self.assertTrue(out["link"].startswith("rimperio-mdm://enroll?s="), out)
        code = out["url"].rsplit("/", 1)[1]
        self.assertIn("Es entsteht kein Arbeitsprofil", (await self.http.get(out["url"], headers={"User-Agent": "Android 16"})).text)
        self.assertEqual((await self.http.get(first["url"])).status_code, 410)               # der frühere Versuch gilt nicht mehr
        phone = SimAndroid(self.http, mode="app")
        new = await self.api("GET", f"/devices/{(await phone.enroll(code))['device_id']}")
        self.assertEqual((new["channel"], new["user_name"], new["ownership"]), ("app", "Bo", "company"))
        await old.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{old_id}"))["status"], "unenrolled")
        await phone.post("move", {}, 403)

    async def test_rename(self):
        await self.ready(mode="home")
        _, device_id = await self.device(mode="app")
        out = await self.api("PUT", f"/devices/{device_id}", {"name": " Annas Handy "})
        self.assertEqual((out["name"], out["display_name"]), ("Annas Handy", "Annas Handy"))
        await self.api("PUT", f"/devices/{device_id}", {"name": ""})                 # leer: Name bleibt
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["name"], "Annas Handy")

    async def test_addon_for_sms(self):
        """Die Zusatz-App: aus demselben Release oder von Hand, aber nur mit derselben Unterschrift wie die Verwaltungs-App."""
        self.assertIn("zuerst die Verwaltungs-App", (await self.api("POST", "/android-agent/upload", raw=ADDON, status=400))["detail"])
        await self.ready()
        self.assertEqual((await self.api("GET", "/android-agent"))["sms"], {})
        self.assertIn("anders unterschrieben", (await self.api("POST", "/android-agent/upload", raw=apk("de.phytech.rimperio.sms"), status=400))["detail"])
        out = await self.api("POST", "/android-agent/upload", raw=ADDON)
        self.assertEqual((out["version"], out["sms"]["version"]), ("1.0.0", "1.0.0"))
        await self.api("POST", "/android-agent/upload", raw=apk("de.phytech.rimperio.mdm", "1.1.0", 110, "RIMPERIO", "Phytech"))
        out = await self.api("GET", "/android-agent")
        self.assertEqual((out["version"], out["sms"]["version"]), ("1.1.0", "1.0.0"))           # Die eine räumt die andere nicht weg.
        self.assertEqual((await self.http.get("/api/mdm/android/sms.apk")).content, ADDON)
        for raw in (ADDON, apk("de.phytech.rimperio.mdm", signer="Phytech")):                   # keine Firmen-Apps
            self.assertIn("verteilt RIMPERIO selbst", (await self.api("POST", "/apps/upload", raw=raw, params={"filename": "x.apk"}, status=400))["detail"])

    async def test_both_apps_from_github(self):
        import hashlib
        from unittest import mock
        import httpx
        from app.mdm import agentapk, engine
        files = {"rimperio-mdm-1.2.0.apk": apk("de.phytech.rimperio.mdm", "1.2.0", 120, "RIMPERIO", "Phytech"), "RIMPERIO-1.0.apk": b"egal"}
        client = httpx.AsyncClient

        def answer(request):
            name = request.url.path.rsplit("/", 1)[-1]
            if name in files:
                return httpx.Response(200, content=files[name])
            assets = [{"name": n, "digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "browser_download_url": f"https://example.com/{n}"} for n, raw in files.items()]
            return httpx.Response(200, json=[{"draft": True, "assets": [{"name": "rimperio-mdm-9.9.9.apk"}]}, {"assets": assets}])

        def patched(**more):
            return client(transport=httpx.MockTransport(answer), **more)

        await self.api("PUT", "/org", {"name": "Beispiel GmbH", "server_url": BASE, "settings": {"mode": "company"}})
        with mock.patch.object(agentapk.httpx, "AsyncClient", patched), mock.patch.object(engine, "touch") as touch:
            out = await self.api("POST", "/android-agent/refresh")
            self.assertEqual((out["version"], out["error"]), ("1.2.0", ""))                     # älteres Release ohne Zusatz-App
            self.assertIn("noch keine", out["sms"]["error"])
            await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner", "max_uses": 1})
            files["rimperio-sms-1.0.0.apk"] = apk("de.phytech.rimperio.sms", "1.0.0", 10000, "RIMPERIO SMS", "Fremd")
            for times in (0, 1, 1):
                async with self.session() as db:
                    await engine._android_agent(db)
                self.assertEqual(touch.call_count, times)
                if not times:
                    self.assertIn("anders unterschrieben", (await self.api("GET", "/android-agent"))["sms"]["error"])
                files["rimperio-sms-1.0.0.apk"] = ADDON
            out = await self.api("GET", "/android-agent")
            self.assertEqual((out["version"], out["sms"]["version"], out["sms"]["error"]), ("1.2.0", "1.0.0", ""))
            # Eigene Releases der Apps: Die höchste Version zählt, auch wenn ein Release mit einer älteren davor steht.
            files["rimperio-mdm-1.10.0.apk"] = apk("de.phytech.rimperio.mdm", "1.10.0", 1100, "RIMPERIO", "Phytech")
            files["rimperio-mdm-1.9.0.apk"] = apk("de.phytech.rimperio.mdm", "1.9.0", 1090, "RIMPERIO", "Phytech")
            self.assertEqual((await self.api("POST", "/android-agent/refresh"))["version"], "1.10.0")

    async def test_new_agent_also_for_invited_devices(self):
        from unittest import mock
        from app.mdm import agentapk, engine
        await self.ready()
        with mock.patch.object(agentapk, "refresh", mock.AsyncMock(return_value={})) as refresh:
            async with self.session() as db:
                await engine._android_agent(db)
            refresh.assert_not_awaited()
            await self.api("POST", "/enrollments", {"platform": "android", "channel": "work", "max_uses": 1})
            async with self.session() as db:
                await engine._android_agent(db)
            refresh.assert_awaited_once()

    async def test_foreign_tokens(self):
        await self.ready()
        for token in ("", "x" * 60):
            response = await self.http.post("/api/mdm/android/checkin", json={}, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(response.status_code, 401)
        phone, device_id = await self.device()
        self.assertEqual((await self.http.get("/api/mdm/android/apps/1/apk", headers={"Authorization": f"Bearer {phone.token}"})).status_code, 404)
        # Gelöscht in RIMPERIO: Das Gerät erfährt es und räumt sich selbst auf.
        found = await self.api("GET", f"/devices/{device_id}")
        await self.api("PUT", "/org", {"settings": {"approval": False}})
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": found["display_name"]})
        await phone.checkin()
        self.assertTrue(phone.released)

    async def test_again_after_reset(self):
        await self.ready()
        first, device_id = await self.device(serial="R5CT1234567")
        second, again = await self.device(serial="R5CT1234567")
        self.assertEqual(device_id, again)
        await first.checkin()
        self.assertTrue(first.released)
        self.assertFalse(second.released)


class TestPolicy(AndroidCase):
    async def test_templates_fit(self):
        await self.ready()
        known = await self.api("GET", "/templates")
        for template in [t for t in known if t["platform"] == "android" and not t.get("needs")]:
            await self.api("POST", f"/templates/{template['key']}", {"assign_all": True})
        phone, device_id = await self.device()
        self.assertEqual(phone.policy["passcode"]["complexity"], "medium")          # die strengere gewinnt
        self.assertIn("no_debugging_features", phone.policy["restrictions"])
        self.assertIn("ensure_verify_apps", phone.policy["restrictions"])
        self.assertNotIn("no_cross_profile_copy_paste", phone.policy["restrictions"])  # nur im Arbeitsprofil
        self.assertEqual(phone.policy["updates"]["type"], "windowed")
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual({p["status"] for p in found["policies"]}, {"installed"}, found["policies"])

    async def test_backup_is_switched_on(self):
        await self.ready()
        phone, device_id = await self.device()
        await self.policy([{"type": "android.restrictions", "values": {"allowBackup": True, "allowCamera": False}}])
        await phone.checkin()
        self.assertTrue(phone.policy["backup"])
        phone.fail["backup"] = "kein Sicherungsdienst"
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["policies"][0]["status"], "partial")

    async def test_change_report_and_removal(self):
        await self.ready()
        phone, device_id = await self.device(os_version="12")
        wifi = {"type": "android.wifi", "values": {"SSID": "Büro", "Security": "wpa", "Password": "sehr-geheim"}}
        limits = {"type": "android.restrictions", "values": {"allowCamera": False, "allowNfc": False, "allowTethering": True}}
        out = await self.policy([wifi, limits])
        self.assertNotIn("sehr-geheim", json.dumps(out))
        phone.fail["off:camera"] = "geht hier nicht"
        await phone.checkin()
        self.assertEqual(phone.policy["wifi"][0]["password"], "sehr-geheim")
        self.assertEqual((phone.policy["off"], phone.policy["restrictions"]), (["camera"], []))
        row = (await self.api("GET", f"/devices/{device_id}"))["policies"][0]
        self.assertEqual(row["status"], "partial")
        self.assertIn("geht hier nicht", row["errors"][0])
        self.assertIn("NFC (braucht Android 15)", json.dumps(row, ensure_ascii=False))
        phone.fail.clear()
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "sync"})
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["policies"][0]["status"], "installed")
        self.assertFalse(await self.idle(phone))
        await self.api("DELETE", f"/profiles/{out['id']}")
        await phone.checkin()
        self.assertNotIn("wifi", phone.policy)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["policies"], [])

    async def idle(self, phone):
        from app.mdm import android
        async with self.session() as db:
            device, _ = await android.identify(db, f"Bearer {phone.token}")
            return await android.has_work(db, device)

    async def test_bad_input_is_named(self):
        await self.ready()
        out = await self.policy([{"type": "android.wifi", "values": {"SSID": "x", "Security": "wpa", "Password": "kurz"}}], status=400)
        self.assertIn("mindestens 8", str(out))
        out = await self.policy([{"type": "android.kiosk", "values": {"ScreenOn": True}}], status=400)
        self.assertIn("Kiosk", str(out))
        await self.policy([{"type": "com.apple.wifi.managed", "values": {}}], status=400)

    async def test_own_certificate(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        await self.ready()
        phone, device_id = await self.device(invite={"user_email": "ada@example.com"})
        await self.policy([{"id": "c0ffee01", "type": "android.device-cert", "values": {"CommonName": "{{device.serial}}", "UPN": "{{user.email}}"}},
                           {"type": "android.wifi", "values": {"SSID": "Büro", "Security": "eap", "EapMethod": "tls", "ClientCert": "c0ffee01"}}])
        await phone.checkin()
        order = phone.policy["certs"][0]
        self.assertEqual(phone.policy["wifi"][0]["eap"]["cert"], order["id"])
        key = ec.generate_private_key(ec.SECP256R1())
        csr = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, hashes.SHA256()) \
            .public_bytes(serialization.Encoding.PEM).decode()
        chain = (await phone.post("certificate", {"section": order["issue"], "csr": csr})).json()["chain"]
        cert = x509.load_pem_x509_certificate(chain[0].encode())
        self.assertIn(phone.serial, cert.subject.rfc4514_string())
        await phone.post("certificate", {"section": "99/c0ffee01", "csr": csr}, 404)
        await phone.post("certificate", {"section": order["issue"], "csr": "Unsinn"}, 400)

    async def test_wait_answers_at_once(self):
        await self.ready()
        phone, device_id = await self.device()
        await phone.checkin()
        waiting = asyncio.create_task(phone.post("wait"))
        await asyncio.sleep(0.5)
        self.assertFalse(waiting.done())
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "message", "values": {"message": "Hallo"}})
        answer = await asyncio.wait_for(waiting, 5)
        self.assertTrue(answer.json()["work"])
        self.assertEqual(await phone.checkin(), ["message"])


class TestAppsAndCommands(AndroidCase):
    async def test_own_app(self):
        await self.ready()
        phone, device_id = await self.device()
        await self.api("POST", "/apps/upload", raw=b"Unsinn", params={"filename": "x.apk"}, status=400)
        app = await self.api("POST", "/apps/upload", raw=apk(), params={"filename": "Lager.apk"})
        self.assertEqual((app["platform"], app["name"], app["version"]), ("android", "Lager", "1.0"))
        await self.api("PUT", f"/apps/{app['id']}", {"platform": "android", "config": {"server": "https://x", "token": {"$plain": "streng"}}})
        await self.api("PUT", f"/assignments/app/{app['id']}", ALL)
        await phone.checkin()
        self.assertEqual(phone.apps["com.example.lager"]["config"], {"server": "https://x", "token": "streng"})
        self.assertEqual((await self.api("GET", f"/devices/{device_id}/apps"))[0]["status"], "installed")
        await self.api("POST", "/apps/upload", raw=apk(version="2.0", code=2, signer="Fremd"), params={"filename": "Lager.apk"}, status=409)
        await self.api("POST", "/apps/upload", raw=apk(version="2.0", code=2), params={"filename": "Lager.apk"})
        await phone.checkin()
        self.assertEqual(phone.apps["com.example.lager"]["version"], "2.0")
        await self.api("PUT", f"/assignments/app/{app['id']}", [{"target": "all", "intent": "remove"}])
        await phone.checkin()
        self.assertEqual(phone.apps, {})
        self.assertFalse((await self.api("GET", f"/devices/{device_id}/apps"))[0]["installed"])

    async def test_shop(self):
        await self.ready()
        phone, device_id = await self.device()
        app = await self.api("POST", "/apps", {"platform": "android", "name": "Firefox",
                                               "store_id": "https://play.google.com/store/apps/details?id=org.mozilla.firefox"})
        self.assertEqual(app["identifier"], "org.mozilla.firefox")
        await self.api("PUT", f"/assignments/app/{app['id']}", [{"target": "all", "intent": "available"}])
        await phone.checkin()
        self.assertEqual(phone.policy["apps"], [])
        shop = (await self.http.get("/api/mdm/android/shop", headers={"Authorization": f"Bearer {phone.token}"})).json()
        self.assertEqual([(a["name"], a["required"]) for a in shop], [("Firefox", False)])
        await phone.post(f"shop/{app['id']}")
        await phone.checkin()
        self.assertEqual(phone.states["org.mozilla.firefox"]["state"], "prompting")
        await phone.post("shop/4711", status=404)

    async def test_commands(self):
        await self.ready()
        phone, device_id = await self.device()
        path = f"/devices/{device_id}/commands"
        await self.api("POST", path, {"kind": "locate"}, status=400)                # nur im Verloren-Modus
        await self.api("POST", path, {"kind": "lost_on", "values": {"message": "Bitte melden"}})
        self.assertEqual(await phone.checkin(), ["lost_on"])
        await self.api("POST", path, {"kind": "locate"})
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["location"]["lat"], 52.5)
        await self.api("POST", path, {"kind": "lost_off"})
        await phone.checkin()
        self.assertIsNone((await self.api("GET", f"/devices/{device_id}"))["location"])
        await self.api("POST", path, {"kind": "clear_passcode", "values": {"passcode": "471147"}})
        await phone.checkin()
        self.assertEqual(phone.seen[-1]["values"]["passcode"], "471147")
        self.assertNotIn("471147", json.dumps(await self.api("GET", f"/devices/{device_id}/history")))
        await self.api("POST", path, {"kind": "logs"})
        await phone.checkin()
        await self.api("POST", path, {"kind": "shutdown"}, status=400)               # gibt es auf Android nicht
        # Zurücksetzen: erst die zweite Person
        name = (await self.api("GET", f"/devices/{device_id}"))["display_name"]
        command = await self.api("POST", path, {"kind": "wipe", "confirm": name})
        self.assertEqual(await phone.checkin(), [])
        await self.api("POST", f"/approvals/{command['id']}/approve", user="zweite")
        self.assertEqual(await phone.checkin(), ["wipe"])
        self.assertTrue(phone.released)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "wiped")

    async def test_result_before_wipe(self):
        """Die App meldet „erledigt“ und löscht erst dann - auf diese Zwischenmeldung gibt es keine neuen Aufträge."""
        await self.ready()
        await self.api("PUT", "/org", {"settings": {"approval": False}})
        phone, device_id = await self.device()
        path = f"/devices/{device_id}/commands"
        await self.api("POST", path, {"kind": "wipe", "confirm": (await self.api("GET", f"/devices/{device_id}"))["display_name"]})
        out = (await phone.post("checkin", {"results": []})).json()
        self.assertEqual([c["kind"] for c in out["commands"]], ["wipe"])
        out = (await phone.post("checkin", {"partial": True, "results": [{"uuid": out["commands"][0]["uuid"], "error": ""}]})).json()
        self.assertFalse(out.get("commands"))
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "wiped")

    async def test_partial_brings_no_orders(self):
        await self.ready()
        phone, device_id = await self.device()
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "message", "values": {"message": "Hallo"}})
        self.assertEqual((await phone.post("checkin", {"partial": True, "results": []})).json(), {"commands": []})
        self.assertEqual(await phone.checkin(), ["message"])

    async def test_rules(self):
        await self.ready()
        phone, device_id = await self.device(os_version="13")
        rule = await self.api("POST", "/compliance", {"name": "Standard", "platform": "any", "rules": {
            "passcode": True, "encryption": True, "min_os_android": "14.0", "no_root": True, "security_patch_days": 60},
            "actions": [{"do": "alert", "after_hours": 0}]})
        await self.api("PUT", f"/assignments/compliance/{rule['id']}", ALL)
        await phone.checkin()
        found = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual(found["compliance"], "violation")
        self.assertEqual([r["rule"] for r in found["compliance_detail"] if r["state"] == "violation"], ["min_os_android"])
        phone.info["os_version"] = "14"
        await phone.checkin()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["compliance"], "ok")

    async def test_ca_for_the_homelab(self):
        from app.mdm import pki
        await self.ready()
        async with self.session() as db:
            from app.mdm import org as orgs
            cert, _ = await pki.ensure_ca(db, await orgs.ensure(db, None))
        pem = pki.pem(cert) if hasattr(pki, "pem") else cert.public_bytes(__import__("cryptography").hazmat.primitives.serialization.Encoding.PEM).decode()
        await self.api("PUT", "/org", {"settings": {"tls_ca": pem if isinstance(pem, str) else pem.decode()}})
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner"})
        self.assertIn(pki.fingerprint(cert), out["adb"][2])
        raw = await self.http.get(f"/api/mdm/enroll/{out['token']}/ca")
        self.assertEqual(pki.fingerprint(pki.load_cert(raw.content)), pki.fingerprint(cert))
        self.assertEqual((await self.http.get("/api/mdm/enroll/AAAA/ca")).status_code, 404)


if __name__ == "__main__":
    unittest.main()
