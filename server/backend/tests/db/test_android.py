# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.20.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: ganzer Ablauf mit einem simulierten Android-Gerät
# ==============================================================================
import asyncio
import json
import unittest

from base import BASE, MdmCase, sim  # noqa: F401
from simandroid import SimAndroid, apk

ALL = [{"target": "all"}]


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
        self.assertEqual((new.json()["channel"], new.json()["ownership"]), ("app", "company"))
        for wrong in ("work", "owner"):
            await SimAndroid(self.http, mode=wrong).enroll(out["token"], 403)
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
        work = await self.api("POST", "/enrollments", {**invite, "channel": "work"})
        await SimAndroid(self.http, mode="app").enroll(work["token"], 403)
        await self.api("POST", "/enrollments", {**invite, "child_id": 1}, status=400)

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
