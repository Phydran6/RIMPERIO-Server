# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.22.30.00
# Beschreibung: RIMPERIO - Familie: ganzer Ablauf mit iPhone, Android, PC und FRITZ!Box
# ==============================================================================
import asyncio
import contextlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_android import AndroidCase
from base import MdmCase

ALWAYS_OPEN = {"from": "00:00", "to": "24:00", "limit": None, "off": False}
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def week(**more):
    return {day: {**ALWAYS_OPEN, **more} for day in DAYS}


class FamilyMixin:
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.api("PUT", "/org", {"settings": {"mode": "home"}})       # Kinder gibt es nur im Family-Betrieb

    async def ready(self, **settings):
        await super().ready(**{"mode": "home", **settings})

    async def family(self, method, path="", body=None, *, user="chef", status=200):
        response = await self.http.request(method, f"/api/family{path}", json=body, headers={"Authorization": f"Bearer {self.tokens[user]}"})
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text[:800]}")
        await self.quiet()
        return response.json()

    async def quiet(self):
        """Warten, bis FRITZ!Box und Mobilgeräte bedient sind."""
        from app.family import engine
        await asyncio.sleep(0)
        for _ in range(200):
            if not engine._fritz_running:
                break
            await asyncio.sleep(0.01)
        await self.settle()

    async def child(self, name="Mia", *, user="chef", rules=None, **more):
        out = await self.family("POST", "/children", {"name": name, **more}, user=user)
        return (await self.family("PUT", f"/children/{out['id']}/rules", {"rules": {"days": week(), **(rules or {})}}, user=user))["id"]

    async def user_id(self, name):
        from sqlalchemy import select
        from app.models import User
        async with self.session() as db:
            return (await db.execute(select(User.id).where(User.username == name))).scalar_one()

    async def add(self, *rows):
        async with self.session() as db:
            db.add_all(rows)
            await db.commit()
            return [r.id for r in rows]

    def day(self):
        from app.family import plan
        return plan.today("Europe/Berlin", datetime.now(timezone.utc)).isoformat()


class TestParents(FamilyMixin, MdmCase):
    async def test_who_may_what(self):
        guest = await self.user_id("gast")
        mia, ben = await self.child("Mia", guardians=[guest]), await self.child("Ben")
        self.assertEqual([c["name"] for c in (await self.family("GET", user="gast"))["children"]], ["Mia"])
        self.assertEqual((await self.family("GET", user="kunde"))["children"], [])
        for user in ("gast", "kunde"):
            for method, path, body in (("GET", "", None), ("PUT", "/rules", {"rules": {}}), ("POST", "/action", {"do": "pause"}),
                                       ("GET", "/usage", None), ("GET", "/apps", None), ("GET", "/events", None)):
                await self.family(method, f"/children/{ben}{path}", body, user=user, status=404)
        # Eltern steuern, verwalten aber nicht
        out = await self.family("POST", f"/children/{mia}/action", {"do": "pause"}, user="gast")
        self.assertEqual((out["now"]["mode"], out["now"]["reason"]), ("blocked", "pause"))
        await self.family("PUT", f"/children/{mia}/rules", {"rules": {"web": "off"}}, user="gast")
        await self.family("DELETE", f"/children/{mia}", user="gast", status=403)
        await self.family("PUT", f"/children/{mia}", {"name": "X"}, user="gast", status=403)
        await self.family("GET", "/options", user="gast", status=403)
        # „Essen ist fertig“ trifft nur die eigenen
        await self.family("POST", "/action", {"do": "resume"}, user="gast")
        await self.family("POST", "/action", {"do": "pause", "minutes": 30}, user="gast")
        modes = {c["name"]: c["now"]["mode"] for c in (await self.family("GET"))["children"]}
        self.assertEqual(modes, {"Mia": "blocked", "Ben": "open"})
        await self.family("POST", "/children", {"name": "Y", "guardians": [999]}, status=400)
        await self.family("POST", "/children", {"name": "Y", "timezone": "Mond/Krater"}, status=400)

    async def test_ask_for_more(self):
        guest = await self.user_id("gast")
        mia = await self.child(guardians=[guest], rules={"days": week(limit=60)})
        ben = await self.child("Ben")
        from app.models import FamilyChild
        async with self.session() as db:
            token, other = (await db.get(FamilyChild, mia)).ask_token, (await db.get(FamilyChild, ben)).ask_token
        self.assertEqual((await self.http.get("/api/family/ask/falsch")).status_code, 404)
        page = await self.http.get(f"/api/family/ask/{token}")
        self.assertIn("Noch 60 Minuten", page.text)
        self.assertNotIn("<script", page.text)
        for _ in range(2):                              # zweimal tippen ist eine Frage
            page = await self.http.post(f"/api/family/ask/{token}", data={"minutes": 30, "note": "<b>Film</b>"})
            self.assertEqual(page.status_code, 200, page.text)
        self.assertIn("Deine Eltern haben eine Nachricht", page.text)
        await self.http.post(f"/api/family/ask/{other}", data={"minutes": 15})
        self.assertEqual((await self.http.post(f"/api/family/ask/{token}", data={"minutes": 9999})).status_code, 422)
        found = await self.family("GET", "/requests", user="gast")
        self.assertEqual([r["child"] for r in found], ["Mia"])
        head = {"Authorization": f"Bearer {self.tokens['gast']}"}
        for path in ("/api/notifications", "/api/app/notifications"):
            seen = (await self.http.get(path, headers=head)).json()
            self.assertEqual((len(seen["items"]), seen["unread"]), (1, 1), path)
            self.assertEqual(seen["items"][0]["target"]["kind"], "family")
        out = await self.family("POST", f"/requests/{found[0]['id']}", {"approve": True, "minutes": 45}, user="gast")
        self.assertEqual(out["status"], "approved")
        await self.family("POST", f"/requests/{found[0]['id']}", {"approve": False}, status=409)
        self.assertEqual((await self.family("GET", f"/children/{mia}"))["limit"], 105)
        self.assertIn("Ja: 45 Minuten", (await self.http.get(f"/api/family/ask/{token}")).text)
        self.assertTrue((await self.http.get("/api/notifications", headers=head)).json()["items"][0]["resolved"])

    async def test_rules_fit_the_catalog(self):
        """Jeder Baustein, den die Regeln erzeugen, besteht dieselbe Prüfung wie von Hand angelegte."""
        from app.family import plan, policies
        from app.mdm import catalog
        base = {"always": ["com.duolingo.app", "Code.exe"], "learning": ["de.anton.app"], "blocked": ["com.zhiliaoapp.musically", "steam.exe"],
                "sites_allowed": ["wikipedia.org"], "sites_blocked": ["example.com"], "dns": "family.adguard-dns.com", "age": 9}
        for web in plan.WEB:
            for store in plan.STORE:
                rules = plan.clean_rules({**base, "web": web, "store": store})
                parts = policies.android(rules) + [s for m in ("open", "learning", "blocked") for s in policies.apple(rules, m, "https://x.de/a")]
                for part in parts:
                    self.assertEqual(catalog.check(part["type"], part["values"]), part["values"], part["type"])
                self.assertNotIn(".exe", json.dumps(parts))


class TestApple(FamilyMixin, MdmCase):
    async def test_iphone_switches(self):
        await self.ready()
        phone, device = await self.phone(supervised=True)
        mia = await self.child(rules={"always": ["com.spotify.client"], "learning": ["de.anton.app"], "blocked": ["com.zhiliaoapp.musically"]})
        out = await self.family("POST", f"/children/{mia}/devices", {"kind": "mdm", "id": device})
        self.assertEqual((out["devices"][0]["kind"], out["devices"][0]["problem"]), ("mdm", ""))

        async def limits():
            await phone.poll()
            for profile in phone.profiles.values():
                for part in profile["PayloadContent"]:
                    if part["PayloadType"] == "com.apple.applicationaccess":
                        return part
            return {}
        found = await limits()
        self.assertEqual(found["blockedAppBundleIDs"], ["com.zhiliaoapp.musically"])
        self.assertNotIn("allowListedAppBundleIDs", found)
        await self.family("POST", f"/children/{mia}/action", {"do": "pause"})
        found = await limits()
        self.assertIn("com.apple.mobilephone", found["allowListedAppBundleIDs"])
        self.assertIn("com.spotify.client", found["allowListedAppBundleIDs"])
        self.assertNotIn("de.anton.app", found["allowListedAppBundleIDs"])
        await self.family("POST", f"/children/{mia}/action", {"do": "learning", "minutes": 60})
        self.assertIn("de.anton.app", (await limits())["allowListedAppBundleIDs"])
        # Richtlinie gehört der Familie
        self.assertEqual(await self.api("GET", "/profiles"), [])
        from app.models import FamilyChild
        async with self.session() as db:
            profile = (await db.get(FamilyChild, mia)).profiles["apple"]
        await self.api("DELETE", f"/profiles/{profile}", status=409)
        await self.api("PUT", f"/assignments/profile/{profile}", [], status=409)
        # Uhrzeit: der Server schaltet um
        await self.family("POST", f"/children/{mia}/action", {"do": "resume"})
        self.assertNotIn("allowListedAppBundleIDs", await limits())
        from app.family import engine
        later = datetime.now(timezone.utc) + timedelta(days=1)
        await self.family("PUT", f"/children/{mia}/rules", {"rules": {"days": week(off=True)}})
        await self.family("POST", f"/children/{mia}/action", {"do": "free", "minutes": 60})
        self.assertNotIn("allowListedAppBundleIDs", await limits())
        with mock.patch.object(engine, "now_utc", lambda: later):
            await engine.tick()
            await self.quiet()
        self.assertIn("allowListedAppBundleIDs", await limits())
        # Entfernen räumt auf
        await self.family("DELETE", f"/children/{mia}")
        self.assertEqual(await limits(), {})

    async def test_unsupervised_is_told(self):
        await self.ready()
        _, device = await self.phone()
        mia = await self.child()
        out = await self.family("POST", f"/children/{mia}/devices", {"kind": "mdm", "id": device})
        self.assertIn("Nicht betreut", out["devices"][0]["problem"])
        ben = await self.child("Ben")
        await self.family("POST", f"/children/{ben}/devices", {"kind": "mdm", "id": device}, status=409)


class TestAndroid(FamilyMixin, AndroidCase):
    async def test_plan_usage_and_new_apps(self):
        await self.ready(company_apps=False)
        phone, device = await self.device()
        phone.apps = {"de.anton.app": {"name": "Anton", "version": "1", "version_code": "1"}}
        mia = await self.child(rules={"days": week(limit=60), "learning": ["de.anton.app"], "app_limits": {"com.game": 20}})
        await phone.checkin()
        self.assertNotIn("family", phone.policy)
        out = await self.family("POST", f"/children/{mia}/devices", {"kind": "mdm", "id": device})
        self.assertIn("1.1.0", out["devices"][0]["problem"])
        phone.family = {"usage": [], "usage_access": False}
        await phone.checkin(apps=True)
        family = phone.policy["family"]
        self.assertEqual((family["name"], family["learning"], family["limits"], family["other"]), ("Mia", ["de.anton.app"], {"com.game": 20}, 0))
        self.assertEqual(family["plan"]["days"][0]["limit"], 60)
        self.assertEqual(family["known"], ["de.anton.app"])
        self.assertIn("/api/family/ask/", family["ask"])
        # Minuten, auch von anderen Geräten
        phone.family = {"usage": [{"day": self.day(), "minutes": 25, "apps": {"com.game": 20, "de.anton.app": 5}}], "usage_access": True}
        await phone.checkin()
        from app.models import Agent, FamilyDevice, FamilyUsage
        agent, = await self.add(Agent(hostname="PC-Mia", agent_uid="a1", platform="windows", rmm_token_hash="x"))
        await self.family("POST", f"/children/{mia}/devices", {"kind": "pc", "id": agent, "user": "Mia"})
        async with self.session() as db:
            from sqlalchemy import select
            link = (await db.execute(select(FamilyDevice).where(FamilyDevice.kind == "pc"))).scalar_one()
            db.add(FamilyUsage(child_id=mia, device_id=link.id, day=self.day(), minutes=30, apps={}))
            await db.commit()
        from app.family import engine
        await engine.tick()
        await self.quiet()
        await phone.checkin()
        self.assertEqual(phone.policy["family"]["other"], 30)
        phone.family["usage"][0]["minutes"] = 31
        await phone.checkin()
        found = await self.family("GET", f"/children/{mia}")
        self.assertEqual((found["used"], found["now"]["reason"]), (61, "limit"))
        usage = await self.family("GET", f"/children/{mia}/usage")
        self.assertEqual((usage["days"][-1]["minutes"], usage["apps"][0]), (61, {"id": "com.game", "name": "com.game", "minutes": 20}))
        # Neue App: gesperrt, bis jemand zustimmt
        phone.apps["com.chat"] = {"name": "Chat", "version": "1", "version_code": "1"}
        await phone.checkin(apps=True)
        await phone.checkin(apps=True)
        waiting = await self.family("GET", "/requests")
        self.assertEqual([w["data"]["app"] for w in waiting], ["com.chat"])
        self.assertNotIn("com.chat", phone.policy["family"]["known"])
        await self.family("POST", f"/requests/{waiting[0]['id']}", {"approve": False})
        await phone.checkin(apps=True)
        self.assertEqual(await self.family("GET", "/requests"), [])
        await self.family("POST", f"/requests/{waiting[0]['id']}", {"approve": True})       # doch noch erlauben
        await phone.checkin()
        self.assertIn("com.chat", phone.policy["family"]["known"])
        # „Mehr Zeit?“ direkt aus der App
        for minutes, status in ((15, 200), (15, 200), (0, 400), ("viel", 400)):
            await phone.post("family/ask", {"minutes": minutes}, status)
        self.assertEqual([w["text"] for w in await self.family("GET", "/requests")], ["Mia möchte 15 Minuten mehr."])
        link = next(d for d in found["devices"] if d["kind"] == "mdm")
        await self.family("DELETE", f"/children/{mia}/devices/{link['id']}")
        await phone.checkin()
        self.assertNotIn("family", phone.policy)
        await phone.post("family/ask", {"minutes": 15}, 400)

    async def test_quiet_when_nothing_changes(self):
        await self.ready()
        phone, device = await self.device()
        mia = await self.child()
        await self.family("POST", f"/children/{mia}/devices", {"kind": "mdm", "id": device})
        phone.family = {"usage": [{"day": self.day(), "minutes": 5}], "usage_access": True}
        await phone.checkin(apps=True)
        token = phone.policy["token"]
        for minutes in (6, 7, 30):                      # eigene Minuten ändern den Plan nicht
            phone.family = {"usage": [{"day": self.day(), "minutes": minutes}], "usage_access": True}
            await phone.checkin()
        self.assertEqual(phone.policy["token"], token)
        for bad in ("x", {"usage": 5}, {"usage": [1, {"day": "gestern"}, {"day": self.day(), "minutes": "viel"}]}):
            phone.family = bad
            await phone.checkin()
        self.assertEqual((await self.family("GET", f"/children/{mia}"))["used"], 30)


class TestComputer(FamilyMixin, MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import rmm
        from app.models import Agent
        self.agent, = await self.add(Agent(hostname="WOHNZIMMER", agent_uid="pc1", platform="windows", rmm_token_hash=rmm.hash_token("geheim")))

    async def report(self, path="checkin", **body):
        response = await self.http.post(f"/api/rmm/agent/{path}", json=body, headers={"Authorization": "Bearer geheim"})
        self.assertEqual(response.status_code, 200, response.text[:800])
        await self.quiet()
        return response.json()

    async def test_plan_for_a_user(self):
        self.assertNotIn("family", await self.report())
        self.assertEqual((await self.report(family={"users": ["Mia", "Papa"]}))["family"], {"users": []})
        await self.report("inventory", os="Windows 11")
        pc = (await self.family("GET", "/options"))["pc"]
        self.assertEqual(pc, [{"id": self.agent, "name": "WOHNZIMMER", "users": ["Mia", "Papa"], "ready": True}])
        mia = await self.child(rules={"blocked": ["steam.exe"], "days": week(limit=30)})
        await self.family("POST", f"/children/{mia}/devices", {"kind": "pc", "id": self.agent}, status=400)
        await self.family("POST", f"/children/{mia}/devices", {"kind": "pc", "id": self.agent, "user": "Mia"})
        got = await asyncio.wait_for(self.report("wait", caps=[]), 5)       # Plan kommt sofort
        self.assertEqual([u["user"] for u in got["family"]["users"]], ["Mia"])
        got = await self.report(family={"users": ["Mia", "Papa"], "usage": [
            {"user": "MIA", "day": self.day(), "minutes": 30, "apps": {"minecraft.exe": 28}}, {"user": "Papa", "day": self.day(), "minutes": 300}],
            "errors": {"mia": "Hilfsskript zu alt"}})
        self.assertEqual(got["family"]["users"][0]["blocked"], ["steam.exe"])
        found = await self.family("GET", f"/children/{mia}")
        self.assertEqual((found["used"], found["now"]["reason"], found["devices"][0]["name"]), (30, "limit", "WOHNZIMMER · Mia"))
        self.assertEqual(found["devices"][0]["problem"], "Hilfsskript zu alt")
        await self.family("POST", f"/children/{mia}/action", {"do": "extra", "minutes": 15})
        got = await asyncio.wait_for(self.report("wait", caps=[]), 5)
        self.assertEqual(got["family"]["users"][0]["plan"]["days"][0]["limit"], 45)
        await self.family("DELETE", f"/children/{mia}")
        got = await asyncio.wait_for(self.report("wait", caps=[]), 5)
        self.assertEqual(got["family"], {"users": []})
        async with self.session() as db:                # gelöschter Rechner macht nichts kaputt
            from app.models import Agent
            ben = await self.child("Ben")
            await self.family("POST", f"/children/{ben}/devices", {"kind": "pc", "id": self.agent, "user": "Ben"})
            await db.delete(await db.get(Agent, self.agent))
            await db.commit()
        self.assertIn("nicht mehr", (await self.family("GET", f"/children/{ben}"))["devices"][0]["problem"])


class FakeBox:
    def __init__(self):
        self.blocked, self.down = {}, False

    async def soap(self, service, action, args=None, **_):
        assert (service, action) == ("urn:dslforum-org:service:X_AVM-DE_HostFilter:1", "DisallowWANAccessByIP")
        self.blocked[args["NewIPv4Address"]] = bool(args["NewDisallow"])
        return {}


class TestFritz(FamilyMixin, MdmCase):
    async def test_internet_off(self):
        from app import fritzprobe
        from app.family import engine
        from app.models import FritzDevice
        box = FakeBox()

        @contextlib.asynccontextmanager
        async def opened(db, dev, cred=None):
            if box.down:
                raise fritzprobe.FritzError("Keine Antwort")
            yield box
        host = {"name": "Switch", "ip": "192.168.178.30", "mac": "aa:bb:cc:dd:ee:ff", "active": True}
        fritz, = await self.add(FritzDevice(name="Zuhause", state={"hosts": [host]}))
        with mock.patch.object(fritzprobe, "opened", opened):
            mia = await self.child()
            self.assertEqual((await self.family("GET", "/options"))["fritz"][0]["name"], "Switch")
            await self.family("POST", f"/children/{mia}/devices", {"kind": "fritz", "id": fritz, "mac": "11:22:33:44:55:66"}, status=400)
            await self.family("POST", f"/children/{mia}/devices", {"kind": "fritz", "id": fritz, "mac": "AA-BB-CC-DD-EE-FF"})
            await self.family("POST", f"/children/{mia}/action", {"do": "pause"})
            self.assertEqual(box.blocked, {"192.168.178.30": True})
            self.assertTrue((await self.family("GET", f"/children/{mia}"))["devices"][0]["blocked"])
            # Neue Adresse: alte freigeben, neue sperren
            async with self.session() as db:
                (await db.get(FritzDevice, fritz)).state = {"hosts": [{**host, "ip": "192.168.178.31"}]}
                await db.commit()
            with mock.patch.object(engine, "FRITZ_RETRY", timedelta(0)):
                await engine.tick()
                await self.quiet()
            self.assertEqual(box.blocked, {"192.168.178.30": False, "192.168.178.31": True})
            # Box weg: Fehler zeigen, nicht stillschweigend vergessen
            box.down = True
            await self.family("POST", f"/children/{mia}/action", {"do": "resume"})
            device = (await self.family("GET", f"/children/{mia}"))["devices"][0]
            self.assertEqual((device["blocked"], device["problem"]), (True, "Keine Antwort"))
            await self.family("DELETE", f"/children/{mia}", status=409)
            box.down = False
            await self.family("DELETE", f"/children/{mia}")
            self.assertFalse(box.blocked["192.168.178.31"])


class TestUpkeep(FamilyMixin, MdmCase):
    async def test_backup_and_cleanup(self):
        from app import backup
        from app.family import engine
        from app.models import FAMILY_TABLES, FamilyEvent
        self.assertLessEqual({t.name for t in FAMILY_TABLES}, set(backup.SCOPES["mdm"]["tables"]))
        mia = await self.child()
        old = datetime.utcnow() - timedelta(hours=13)
        await self.add(FamilyEvent(child_id=mia, kind="time", status="open", text="alt", created_at=old),
                       FamilyEvent(child_id=mia, kind="action", status="info", text="uralt", created_at=old - timedelta(days=200)))
        async with self.session() as db:
            await engine._expire(db)
        texts = {e["text"]: e["status"] for e in await self.family("GET", f"/children/{mia}/events")}
        self.assertEqual(texts.get("alt"), "expired")
        self.assertNotIn("uralt", texts)


if __name__ == "__main__":
    unittest.main()
