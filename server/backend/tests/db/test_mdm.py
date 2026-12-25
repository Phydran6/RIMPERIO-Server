# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.08.00.00
# Beschreibung: RIMPERIO - Mobilgeräte: ein simuliertes iPhone durchläuft alles
# ==============================================================================
import io
import json
import plistlib
import zipfile
from datetime import datetime, timedelta
from unittest import mock

from sqlalchemy import select, update

from base import BASE, MdmCase, sim

ALL = [{"target": "all"}]
RESTRICT, WIFI, CODE = "com.apple.applicationaccess", "com.apple.wifi.managed", "com.apple.mobiledevice.passwordpolicy"


def section(kind, values, **more):
    return {"type": kind, "values": values, **more}


def ipa(identifier="com.example.intern", version="1.0"):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("Payload/App.app/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": identifier, "CFBundleName": "Intern", "CFBundleShortVersionString": version,
            "CFBundleVersion": version, "MinimumOSVersion": "16.0"}))
    return out.getvalue()


class Helpers(MdmCase):
    async def policy(self, *content, assign=ALL, user="chef", **more):
        out = await self.api("POST", "/profiles", {"name": more.pop("name", "Test"), "content": list(content), **more}, user=user)
        if assign:
            await self.api("PUT", f"/assignments/profile/{out['id']}", assign, user=user)
        return out

    async def state(self, device_id, name="Test"):
        rows = (await self.api("GET", f"/devices/{device_id}"))["policies"]
        return next((r for r in rows if r["name"] == name), None)

    async def change(self, model, device_id=None, **values):
        """Direkt in der Datenbank drehen (z. B. die Zeit)."""
        async with self.session() as db:
            query = update(model).values(**values)
            if device_id is not None:
                query = query.where(getattr(model, "device_id", getattr(model, "id")) == device_id)
            await db.execute(query)
            await db.commit()

    async def task(self, name):
        from app.mdm import engine
        async with self.session() as db:
            await getattr(engine, name)(db)
        await self.settle()


class TestEnrollment(Helpers):
    async def test_from_invitation_to_managed(self):
        await self.ready()
        phone, device_id = await self.phone(invite={"user_name": "Kim Muster", "user_email": "kim@example.com"})
        self.assertIn("DeviceInformation", [c["RequestType"] for c in phone.log])
        device = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((device["status"], device["os_version"], device["user_name"]), ("enrolled", "26.1", "Kim Muster"))
        self.assertEqual(device["battery"], 81)
        self.assertTrue(phone.token_ddm, "deklarative Verwaltung muss laufen")
        view = await self.api("GET", "/overview")
        self.assertEqual(view["devices"]["total"], 1)
        self.assertEqual(await phone.poll(), [], "ohne Änderung gibt es nichts zu tun")

    async def test_invitation_counts_devices(self):
        await self.ready()
        out = await self.api("POST", "/enrollments", {"max_uses": 1})
        first, second = (await self.http.get(out["url"] + "/profile")), (await self.http.get(out["url"] + "/profile"))
        await sim.SimPhone(self.http, serial="A").enroll(first.content)
        with self.assertRaises(AssertionError):                     # zweites Gerät mit vorher geladenem Profil
            await sim.SimPhone(self.http, serial="B").enroll(second.content)
        self.assertEqual((await self.http.get(out["url"])).status_code, 410)
        with self.assertRaises(PermissionError):                    # Einmal-Kennwort gilt einmal
            await sim.SimPhone(self.http, serial="C").enroll(first.content)

    async def test_strangers_are_turned_away(self):
        await self.ready()
        phone, _ = await self.phone()
        for headers in ({}, {"Mdm-Signature": "xx"}):
            self.assertEqual((await self.http.put("/api/mdm/apple/connect", content=b"x", headers=headers)).status_code, 400)
        cert, phone.key = sim.make_cert(sim.name("Fremd"))
        phone.cert = cert
        response = await phone.checkin("TokenUpdate", Topic="x", Token=b"1", PushMagic="m")
        self.assertEqual(response.status_code, 400)

    async def test_device_cannot_speak_for_another(self):
        await self.ready()
        first, _ = await self.phone(serial="A")
        second, _ = await self.phone(serial="B")
        first.udid = second.udid
        self.assertEqual((await first.checkin("CheckOut")).status_code, 400)
        self.assertEqual({d["status"] for d in await self.api("GET", "/devices")}, {"enrolled"})

    async def test_enroll_again_after_reset(self):
        await self.ready()
        await self.policy(section(RESTRICT, {"allowCamera": False}))
        phone, device_id = await self.phone()
        again, same = await self.phone()                            # gleiche Seriennummer
        self.assertEqual(device_id, same)
        self.assertEqual(len(again.profiles), 1)
        self.assertEqual((await phone.checkin("TokenUpdate", Topic=phone.mdm["Topic"], Token=b"1", PushMagic="m")).status_code,
                         200, "das alte Zertifikat bleibt bis zum Ablauf ansprechbar")

    async def test_private_iphone_with_account(self):
        await self.ready()
        out = await self.api("POST", "/enrollments", {"channel": "user", "user_email": "kim@example.com", "user_name": "Kim"})
        found = await self.http.get("/.well-known/com.apple.remotemanagement", params={"user-identifier": "kim@example.com"})
        server = found.json()["Servers"][0]
        self.assertEqual(server["Version"], "mdm-byod")
        asked = await self.http.post(server["BaseURL"], content=b"")
        self.assertEqual(asked.status_code, 401)
        page = asked.headers["www-authenticate"].split('url="')[1].rstrip('"')
        self.assertIn("<form", (await self.http.get(page)).text)
        wrong = await self.http.post(page, data={"account": "kim@example.com", "code": "FALSCH"})
        self.assertEqual(wrong.status_code, 403)
        right = await self.http.post(page, data={"account": "kim@example.com", "code": out["token"]})
        self.assertEqual(right.status_code, 308)
        bearer = right.headers["location"].split("access-token=")[1]
        raw = await self.http.post(server["BaseURL"], headers={"Authorization": f"Bearer {bearer}"})
        phone = sim.SimPhone(self.http)
        phone.enrollment_id = "BYOD-1"
        await phone.enroll(raw.content)
        self.assertEqual(phone.mdm["EnrollmentMode"], "BYOD")
        await phone.poll()
        device = (await self.api("GET", "/devices"))[0]
        self.assertEqual((device["channel"], device["ownership"], device["serial"]), ("user", "personal", ""))
        wipe = await self.api("POST", f"/devices/{device['id']}/commands", {"kind": "wipe", "confirm": device["name"]}, status=400)
        self.assertIn("privaten", wipe["detail"])

    async def test_leaving(self):
        await self.ready()
        phone, device_id = await self.phone()
        self.assertEqual((await phone.checkin("CheckOut")).status_code, 200)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "unenrolled")

    async def test_deleted_device_lets_go(self):
        await self.ready(approval=False)
        phone, device_id = await self.phone()
        await self.api("DELETE", f"/devices/{device_id}", status=409)
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": "Simuliertes iPhone"})
        self.assertTrue(phone.managed)
        await phone.poll()
        self.assertFalse(phone.managed, "403 entlässt das iPhone aus der Verwaltung")

    async def test_certificate_renewal(self):
        from app.models import MdmCertificate
        await self.ready()
        phone, device_id = await self.phone()
        await self.change(MdmCertificate, device_id, not_after=datetime.utcnow() + timedelta(days=20))
        await self.task("_certificates")
        self.assertIn("InstallProfile", await phone.poll())
        self.assertTrue(phone.renewed)
        response = await phone.send_token()
        self.assertEqual(response.status_code, 200)
        await phone.poll()
        self.assertFalse(any(c["renew"] for c in (await self.api("GET", f"/devices/{device_id}"))["certificates"]
                             if c["purpose"] == "identity" and c["not_after"][:4] > str(datetime.utcnow().year + 1)))
        await self.task("_certificates")
        self.assertNotIn("InstallProfile", await phone.poll(), "nicht zweimal erneuern")


class TestPolicies(Helpers):
    async def test_life_of_a_policy(self):
        await self.ready()
        phone, device_id = await self.phone()
        pushes = len(self.apple.pushes)
        policy = await self.policy(section(WIFI, {"SSID_STR": "Firma", "EncryptionType": "WPA2", "Password": "geheim-123"}),
                                   section(RESTRICT, {"allowCamera": False}))
        self.assertGreater(len(self.apple.pushes), pushes, "die Zuweisung weckt das Gerät")
        self.assertEqual(self.apple.pushes[-1][2], {"mdm": phone.magic})
        self.assertEqual((await self.state(device_id))["status"], "pending")
        self.assertIn("InstallProfile", await phone.poll())
        self.assertEqual((await self.state(device_id))["status"], "installed")
        parts = {p["PayloadType"]: p for p in list(phone.profiles.values())[0]["PayloadContent"]}
        self.assertEqual(parts[WIFI]["Password"], "geheim-123")
        self.assertIs(parts[RESTRICT]["allowCamera"], False)
        # Das Kennwort verlässt den Server nur zum Gerät.
        shown = await self.api("GET", f"/profiles/{policy['id']}")
        self.assertNotIn("geheim-123", json.dumps(shown))
        # Unverändert speichern ändert nichts am Kennwort.
        body = {"name": "Test", "content": shown["content"], "version": shown["version"]}
        body["content"][1]["values"]["allowCamera"] = True
        saved = await self.api("PUT", f"/profiles/{policy['id']}", body)
        self.assertEqual(saved["version"], shown["version"] + 1)
        await self.api("PUT", f"/profiles/{policy['id']}", body, status=409)
        await phone.poll()
        parts = {p["PayloadType"]: p for p in list(phone.profiles.values())[0]["PayloadContent"]}
        self.assertEqual((parts[WIFI]["Password"], parts[RESTRICT]["allowCamera"]), ("geheim-123", True))
        await self.api("DELETE", f"/profiles/{policy['id']}")
        self.assertIn("RemoveProfile", await phone.poll())
        self.assertEqual(phone.profiles, {})
        self.assertIsNone(await self.state(device_id))

    async def test_locked_phone_says_not_now(self):
        await self.ready()
        phone, device_id = await self.phone()
        phone.locked = True
        await self.policy(section(RESTRICT, {"allowCamera": False}))
        self.assertEqual(await phone.poll(), ["InstallProfile"])
        phone.locked = False
        await phone.poll()
        self.assertEqual((await self.state(device_id))["status"], "installed")

    async def test_failure_is_explained_and_not_repeated(self):
        await self.ready()
        phone, device_id = await self.phone()
        phone.reject["InstallProfile"] = "Das Profil ist kaputt"
        await self.policy(section(RESTRICT, {"allowCamera": False}))
        await phone.poll()
        row = await self.state(device_id)
        self.assertEqual(row["status"], "failed")
        self.assertIn("Das Profil ist kaputt", row["errors"][0])
        await self.task("_reconcile_all")
        self.assertEqual(await phone.poll(), [])
        phone.reject.clear()
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "sync"})
        await phone.poll()
        self.assertEqual((await self.state(device_id))["status"], "installed")

    async def test_supervised_settings_are_skipped_with_reason(self):
        await self.ready()
        phone, device_id = await self.phone()
        await self.policy(section("com.apple.app.lock", {"App": {"Identifier": "com.example.kiosk"}}))
        await phone.poll()
        row = await self.state(device_id)
        self.assertEqual(row["status"], "skipped")
        self.assertIn("betreut", json.dumps(row["skipped"], ensure_ascii=False))

    async def test_declarative_sections(self):
        await self.ready()
        phone, device_id = await self.phone()
        policy = await self.policy(section("com.apple.configuration.passcode.settings", {"RequirePasscode": True, "MinimumLength": 8}))
        await phone.poll()
        kinds = {d["Type"]: d for _, d in phone.declarations.values()}
        self.assertEqual(kinds["com.apple.configuration.passcode.settings"]["Payload"]["MinimumLength"], 8)
        self.assertEqual((await self.state(device_id))["status"], "installed")
        phone.states["com.apple.configuration.passcode.settings"] = {
            "active": False, "valid": "invalid", "reasons": [{"code": "Error.X", "description": "passt nicht"}]}
        await phone.report()
        row = await self.state(device_id)
        self.assertEqual(row["status"], "failed", row)
        self.assertIn("passt nicht", row["errors"][0])
        await self.api("DELETE", f"/profiles/{policy['id']}")
        await phone.poll()
        self.assertNotIn("com.apple.configuration.passcode.settings", {d["Type"] for _, d in phone.declarations.values()})

    async def test_groups_and_exceptions(self):
        await self.ready()
        phone, device_id = await self.phone()
        group = await self.api("POST", "/groups", {"name": "iPhones", "kind": "dynamic", "rule": {
            "match": "all", "rules": [{"field": "platform", "op": "eq", "value": "ios"}]}})
        self.assertEqual(group["members"], 1)
        hand = await self.api("POST", "/groups", {"name": "Ausnahme", "device_ids": []})
        await self.policy(section(RESTRICT, {"allowCamera": False}), assign=[
            {"target": "group", "target_id": group["id"]}, {"target": "group", "target_id": hand["id"], "mode": "exclude"}])
        await phone.poll()
        self.assertEqual(len(phone.profiles), 1)
        await self.api("PUT", f"/groups/{hand['id']}", {"name": "Ausnahme", "device_ids": [device_id]})
        await phone.poll()
        self.assertEqual(phone.profiles, {})
        await self.api("DELETE", f"/groups/{hand['id']}", status=409)

    async def test_templates(self):
        from app.mdm import templates
        await self.ready()
        for template in templates.TEMPLATES:
            await self.api("POST", f"/templates/{template['key']}", {"assign_all": True}, status=400 if template.get("needs") else 200)
        phone, device_id = await self.phone()
        self.assertGreaterEqual(len(phone.profiles), 3)
        self.assertEqual(len(await self.api("GET", "/groups")), 4)
        self.assertEqual({r["status"] for r in (await self.api("GET", f"/devices/{device_id}"))["policies"]}, {"installed"})


class TestApps(Helpers):
    async def test_own_app(self):
        await self.ready()
        phone, device_id = await self.phone()
        raw = ipa()
        app = await self.api("POST", "/apps/upload", raw=raw, params={"filename": "Intern.ipa"})
        await self.api("PUT", f"/apps/{app['id']}", {"config": {"server": "https://x", "token": {"$plain": "streng-geheim"},
                                                               "wer": "{{user.email}}"}})
        await self.api("PUT", f"/assignments/app/{app['id']}", ALL)
        self.assertIn("InstallApplication", await phone.poll())
        self.assertEqual(phone.package, raw)
        self.assertEqual(phone.apps["com.example.intern"]["config"]["token"], "streng-geheim")
        self.assertNotIn("streng-geheim", json.dumps(await self.api("GET", f"/apps/{app['id']}")))
        await self.task("_watch_apps")
        await phone.poll()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}/apps"))[0]["status"], "installed")
        # Neue Fassung
        await self.api("POST", "/apps/upload", raw=ipa(version="2.0"), params={"filename": "Intern.ipa", "app_id": app["id"]})
        self.assertIn("InstallApplication", await phone.poll())
        await self.api("POST", "/apps/upload", raw=ipa("com.example.andere"), params={"filename": "x.ipa", "app_id": app["id"]}, status=400)
        await self.api("PUT", f"/assignments/app/{app['id']}", [{"target": "all", "intent": "remove"}])
        self.assertIn("RemoveApplication", await phone.poll())
        self.assertEqual(phone.apps, {})

    async def test_licensed_app(self):
        """App-Lizenzen aus Apple Business: kaufen, zuweisen, installieren, zurückholen."""
        import base64
        from app.mdm import engine, vpp
        await self.ready()
        phone, device_id = await self.phone()
        calls = []

        async def call(token, method, path, *, params=None, body=None):
            calls.append((method, path, body))
            if path == "/client/config":
                return {"countryISO2ACode": "DE", "locationName": "Zentrale", "tokenExpirationDate": "2027-12-01T00:00:00+0000"}
            if path == "/assets":
                return {"assets": [{"adamId": "310633997", "pricingParam": "STDQ", "productType": "App", "deviceAssignable": True,
                                    "supportedPlatforms": ["iOS"], "totalCount": 5, "assignedCount": 0, "availableCount": 5}]}
            if path == "/status":
                return {"eventStatus": "COMPLETE"}
            return {"eventId": "1"}

        async def lookup(ids, country="de"):
            return [{"store_id": i, "name": "WhatsApp", "identifier": "net.whatsapp.WhatsApp", "publisher": "x", "version": "1",
                     "icon_url": "", "min_os": "15.0"} for i in ids]

        async def nap(seconds):
            return None

        token = base64.b64encode(json.dumps({"token": "abc", "expDate": "2027-12-01T00:00:00+0000", "orgName": "X"}).encode())
        with mock.patch.object(vpp, "_call", call), mock.patch.object(vpp.apps, "store_lookup", lookup), \
                mock.patch.object(vpp, "asyncio", mock.Mock(sleep=nap)):
            link = await self.api("POST", "/connections", {"kind": "vpp"})
            link = await self.api("POST", f"/connections/{link['id']}/token", raw=token)
            self.assertEqual((link["status"], link["used_by"]), ("ok", "RIMPERIO"))
            app = (await self.api("GET", "/apps"))[0]
            self.assertEqual(app["licenses"]["available"], 5)
            await self.api("PUT", f"/assignments/app/{app['id']}", ALL)
            if engine._licenses:
                await engine._licenses
            await self.settle()
            self.assertIn("/assets/associate", [c[1] for c in calls])
            self.assertIn("InstallApplication", await phone.poll())
            order = next(c for c in phone.log if c["RequestType"] == "InstallApplication")
            self.assertEqual((order["iTunesStoreID"], order["Options"]), (310633997, {"PurchaseMethod": 1}))
            self.assertEqual((await self.api("GET", "/apps"))[0]["licenses"]["available"], 4)
            async with self.session() as db:
                from app.models import MdmDevice
                self.assertEqual(await vpp.release(db, await db.get(MdmDevice, device_id)), 1)


class TestCommands(Helpers):
    async def test_wipe_needs_name_and_second_person(self):
        await self.ready()
        phone, device_id = await self.phone()
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "wipe"}, status=409)
        order = await self.api("POST", f"/devices/{device_id}/commands", {"kind": "wipe", "confirm": "Simuliertes iPhone"})
        self.assertEqual(order["status"], "approval")
        await phone.poll()
        self.assertFalse(phone.erased)
        self.assertEqual((await self.api("GET", "/overview"))["approvals"], 1)
        await self.api("POST", f"/approvals/{order['id']}/approve", status=409)
        await self.api("POST", f"/approvals/{order['id']}/approve", user="gast", status=403)
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": "Simuliertes iPhone"}, status=409)
        await self.api("POST", f"/approvals/{order['id']}/approve", user="zweite")
        await phone.poll()
        self.assertTrue(phone.erased)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "wiped")

    async def test_rejected_approval(self):
        await self.ready()
        phone, device_id = await self.phone()
        order = await self.api("POST", f"/devices/{device_id}/commands", {"kind": "unenroll", "confirm": "Simuliertes iPhone"})
        await self.api("POST", f"/approvals/{order['id']}/reject", user="zweite")
        await phone.poll()
        self.assertTrue(phone.managed)

    async def test_home_wipes_without_approval(self):
        await self.ready(mode="home")
        phone, device_id = await self.phone()
        order = await self.api("POST", f"/devices/{device_id}/commands", {"kind": "unenroll", "confirm": "Simuliertes iPhone"})
        self.assertEqual(order["status"], "queued")
        await phone.poll()
        self.assertFalse(phone.managed)
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["status"], "unenrolled")

    async def test_lost_mode_and_location(self):
        from app.models import MdmDevice
        await self.ready()
        phone, device_id = await self.phone(supervised=True)
        self.assertTrue((await self.api("GET", f"/devices/{device_id}"))["supervised"])
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "locate"}, status=400)
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "lost_on", "values": {"phone": "030 123"}})
        self.assertEqual(await phone.poll(), ["EnableLostMode", "DeviceLocation"])
        device = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((device["lost_mode"], device["location"]["lat"]), (True, 52.520008))
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "lost_off"})
        await phone.poll()
        self.assertIsNone((await self.api("GET", f"/devices/{device_id}"))["location"])
        self.assertIsNotNone(MdmDevice)

    async def test_bulk_and_cancel(self):
        await self.ready()
        phone, device_id = await self.phone()
        await self.api("POST", "/commands", {"device_ids": [device_id], "kind": "wipe"}, status=400)
        out = await self.api("POST", "/commands", {"device_ids": [device_id], "kind": "lock", "values": {"message": "Hallo"}})
        self.assertTrue(out[0]["ok"])
        out = await self.api("POST", "/commands", {"device_ids": [device_id], "kind": "restart"})
        self.assertIn("betreutes", out[0]["error"])
        history = await self.api("GET", f"/devices/{device_id}/history")
        order = next(c for c in history["commands"] if c["kind"] == "lock")
        await self.api("DELETE", f"/commands/{order['id']}")
        self.assertEqual(await phone.poll(), [])


class TestRules(Helpers):
    async def test_violation_quarantine_and_back(self):
        from app.models import RmmAlert
        await self.ready()
        await self.policy(section(WIFI, {"SSID_STR": "Firma", "EncryptionType": "WPA2", "Password": "geheim-123"}), name="WLAN")
        await self.policy(section(CODE, {"forcePIN": True}), name="Code", options={"quarantine_keep": True})
        rule = await self.api("POST", "/compliance", {"name": "Code", "rules": {"passcode": True}, "actions": [
            {"do": "alert", "after_hours": 0}, {"do": "quarantine", "after_hours": 0}]})
        await self.api("PUT", f"/assignments/compliance/{rule['id']}", ALL)
        phone, device_id = await self.phone()
        self.assertEqual((await self.api("GET", f"/devices/{device_id}"))["compliance"], "ok")
        self.assertEqual(len(phone.profiles), 2)
        phone.passcode = False
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "refresh"})
        await phone.poll()
        device = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((device["compliance"], device["quarantine"]), ("violation", True))
        self.assertEqual(len(phone.profiles), 1, "nur die Richtlinie mit „bleibt“ ist noch da")
        async with self.session() as db:
            alarm = (await db.execute(select(RmmAlert))).scalars().all()
        self.assertEqual([(a.kind, a.active) for a in alarm], [(f"mdm:{device_id}:compliance:{rule['id']}", True)])
        phone.passcode = True
        await phone.report()
        await phone.poll()
        device = await self.api("GET", f"/devices/{device_id}")
        self.assertEqual((device["compliance"], device["quarantine"], len(phone.profiles)), ("ok", False, 2))

    async def test_forced_update(self):
        from app.mdm import osupdates
        from app.models import Setting
        await self.ready()
        async with self.session() as db:
            db.add(Setting(key=osupdates.SETTING, value={"at": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "versions": [
                {"version": "26.3", "build": "23D1", "products": ["iPhone17,1"]}]}))
            await db.commit()
        plan = await self.api("POST", "/updates", {"name": "Schnell", "config": {"mode": "latest", "days": 3, "time": "21:30"}})
        await self.api("PUT", f"/assignments/update/{plan['id']}", ALL)
        phone, device_id = await self.phone(supervised=True)
        kind = "com.apple.configuration.softwareupdate.enforcement.specific"
        goal = next(d for _, d in phone.declarations.values() if d["Type"] == kind)["Payload"]
        self.assertEqual((goal["TargetOSVersion"], goal["TargetLocalDateTime"][-8:]), ("26.3", "21:30:00"))
        phone.version = "26.3"
        await phone.report()
        await phone.poll()
        self.assertNotIn(kind, {d["Type"] for _, d in phone.declarations.values()})
        self.assertEqual((await self.api("GET", "/updates"))["devices"][0]["newest"], "26.3")

    async def test_offline_and_background_tasks(self):
        from app.mdm import engine, osupdates
        from app.models import MdmDevice, RmmAlert
        await self.ready()
        phone, device_id = await self.phone()
        await self.change(MdmDevice, last_seen_at=datetime.utcnow() - timedelta(days=60), pushed_at=None)

        async def nothing():
            return []
        with mock.patch.object(osupdates, "fetch", nothing):
            for _, task in engine.TASKS:
                await self.task(task.__name__)
        async with self.session() as db:
            kinds = [a.kind for a in (await db.execute(select(RmmAlert).where(RmmAlert.active.is_(True)))).scalars()]
        self.assertEqual(kinds, [f"mdm:{device_id}:offline"])
        await phone.poll()
        await self.task("_offline")
        async with self.session() as db:
            self.assertIsNone((await db.execute(select(RmmAlert).where(RmmAlert.active.is_(True)))).scalar_one_or_none())


class TestAppleBusiness(Helpers):
    async def test_out_of_the_box(self):
        """Gerät aus Apple Business: Token, Einrichtungsprofil, erstes Einschalten."""
        from app.mdm import ade, scep
        await self.ready()
        link = await self.api("POST", "/connections", {"kind": "ade", "name": "Zentrale"})
        pem = await self.api("GET", f"/connections/{link['id']}/key")
        from app.mdm import pki
        token = {"consumer_key": "CK", "consumer_secret": "CS", "access_token": "AT", "access_secret": "AS",
                 "access_token_expiry": "2027-12-01T00:00:00Z"}
        raw = scep._envelope(b"-----BEGIN MESSAGE-----\n" + json.dumps(token).encode() + b"\n-----END MESSAGE-----\n",
                             pki.load_cert(pem), "aes256_cbc")
        calls = []

        async def account(_):
            return {"server_name": "RIMPERIO", "server_uuid": "S1", "org_name": "Beispiel"}

        async def call(db, connection, method, path, body=None, params=None):
            calls.append((path, body))
            if path == "/server/devices":
                return {"devices": [{"serial_number": "C39ADE000001", "model": "iPhone 17", "device_family": "iPhone",
                                     "profile_status": "empty", "color": "BLAU"},
                                    {"serial_number": "MAC1", "device_family": "Mac"}], "cursor": "c1", "more_to_follow": False}
            if path == "/devices/sync":
                return {"devices": [], "cursor": "c2", "more_to_follow": False}
            if path == "/profile":
                return {"profile_uuid": f"P{len(calls)}"}
            return {"devices": {s: "SUCCESS" for s in (body or {}).get("devices") or []}}

        with mock.patch.object(ade, "_account", account), mock.patch.object(ade, "call", call):
            link = await self.api("POST", f"/connections/{link['id']}/token", raw=raw)
            self.assertEqual((link["status"], link["days_left"] > 300), ("ok", True))
            group = await self.api("POST", "/groups", {"name": "Neue"})
            setup = await self.api("POST", "/ade/profiles", {
                "connection_id": link["id"], "name": "Standard", "group_ids": [group["id"]], "is_default": True,
                "settings": {"skip": ["AppleID"], "min_os": "26.1"}})
            self.assertEqual((setup["published"], setup["error"]), (True, ""))
            rows = (await self.api("GET", "/ade"))["devices"]
            self.assertEqual([r["serial"] for r in rows], ["C39ADE000001"], "der Mac gehört nicht hierher")
            await self.api("PUT", "/ade/devices", {"ids": [rows[0]["id"]], "profile_id": setup["id"], "user_name": "Kim"})
            self.assertEqual((await self.api("GET", "/ade"))["devices"][0]["profile_status"], "assigned")
        url = next(b["url"] for p, b in calls if p == "/profile")
        info = {"SERIAL": "C39ADE000001", "UDID": "X", "PRODUCT": "iPhone17,1", "OS_VERSION": "26.0",
                "MDM_CAN_REQUEST_SOFTWARE_UPDATE": True}
        self.assertEqual((await self.http.post(url, content=b"unfug")).status_code, 400)
        with mock.patch.object(ade, "machine_info", lambda raw, verify=True: info):
            old = await self.http.post(url, content=b"x")
            self.assertEqual((old.status_code, old.json()["code"]), (403, "com.apple.softwareupdate.required"))
            info["OS_VERSION"] = "26.1"
            phone = sim.SimPhone(self.http, serial="C39ADE000001", supervised=True)
            await phone.enroll((await self.http.post(url, content=b"x")).content)
        await phone.checkin("TokenUpdate", Topic=phone.mdm["Topic"], Token=phone.token, PushMagic=phone.magic, AwaitingConfiguration=True)
        self.assertEqual((await phone.poll())[-1], "DeviceConfigured", "die Freigabe kommt zuletzt")
        device = (await self.api("GET", "/devices"))[0]
        self.assertEqual((device["channel"], device["supervised"], device["user_name"]), ("ade", True, "Kim"))
        self.assertEqual((await self.api("GET", f"/devices/{device['id']}"))["groups"][0]["name"], "Neue")


class TestTenantsAndRights(Helpers):
    async def test_tenants_do_not_see_each_other(self):
        await self.ready()
        mine = await self.policy(section(RESTRICT, {"allowCamera": False}))
        _, device_id = await self.phone()
        await self.api("PUT", "/org", {"name": "Kunde", "server_url": BASE}, user="kunde")
        self.assertEqual(await self.api("GET", "/devices", user="kunde"), [])
        for path in (f"/devices/{device_id}", f"/profiles/{mine['id']}"):
            await self.api("GET", path, user="kunde", status=404)
        await self.api("POST", f"/devices/{device_id}/commands", {"kind": "lock"}, user="kunde", status=404)
        await self.api("PUT", f"/assignments/profile/{mine['id']}", ALL, user="kunde", status=404)
        await self.api("GET", "/vendor", user="kunde", status=403)
        # Das Push-Zertifikat des Betreibers gilt mit, eigene Geräte bleiben getrennt.
        push = await self.api("GET", "/push", user="kunde")
        self.assertTrue(push["inherited"])
        theirs, their_id = await self.phone(user="kunde", serial="KUNDE1")
        self.assertEqual(theirs.profiles, {}, "Zuweisung an „alle“ meint nur den eigenen Mandanten")
        policy = await self.api("POST", "/profiles", {"name": "Kunde", "content": [section(RESTRICT, {"allowCamera": False})]}, user="kunde")
        await self.api("PUT", f"/assignments/profile/{policy['id']}", [{"target": "device", "target_id": device_id}],
                       user="kunde", status=400)
        await self.api("PUT", f"/assignments/profile/{policy['id']}", ALL, user="kunde")
        await theirs.poll()
        self.assertEqual(len(theirs.profiles), 1)
        self.assertEqual([d["id"] for d in await self.api("GET", "/devices", user="kunde")], [their_id])

    async def test_readers_change_nothing(self):
        """Jede ändernde Adresse und jede mit Geheimnissen verlangt einen Administrator."""
        from app.routes import mdm
        await self.ready()
        checked = 0
        for route in mdm.router.routes:
            for method in route.methods - {"HEAD", "OPTIONS"}:
                needs = {d.call.__name__ for d in route.dependant.dependencies}
                if method != "GET" or any(w in route.path for w in ("/key", "/request", "/vendor")):
                    self.assertTrue(needs & {"get_current_admin", "get_operator_admin"}, f"{method} {route.path}")
                    checked += 1
                else:
                    self.assertTrue(needs & {"get_current_user", "get_current_admin", "get_operator_admin"}, route.path)
        self.assertGreater(checked, 40)
        await self.api("POST", "/groups", {"name": "x"}, user="gast", status=403)
