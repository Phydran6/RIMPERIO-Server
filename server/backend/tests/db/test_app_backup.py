# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.09.00.00
# Beschreibung: RIMPERIO - Family und Enterprise: Bereiche, App-Sicherungen, Wiederherstellen
# ==============================================================================
import hashlib
import shutil
import unittest

from base import MdmCase
from test_android import AndroidCase
from test_family import FamilyMixin

APP = {"base.apk": b"basis" * 100, "split_config.de.apk": b"deutsch" * 50}
WA = "com.whatsapp"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


class BackupCase(FamilyMixin, AndroidCase):
    async def asyncSetUp(self):
        from app.mdm import appbackup
        await super().asyncSetUp()
        shutil.rmtree(appbackup.DATA_DIR, ignore_errors=True)

    async def father(self, **settings):
        await self.ready(mode="home", **settings)
        return await self.device(agent_version="1.4.0")

    async def backups(self, device_id):
        return (await self.api("GET", f"/devices/{device_id}/backups"))["rows"]

    def files(self):
        from app.mdm import appbackup
        return {p.name for p in appbackup.DATA_DIR.glob("*/*/*")}


class TestBackup(BackupCase):
    async def test_only_family(self):
        await self.ready(mode="company")
        phone, device_id = await self.device(agent_version="1.4.0")
        self.assertNotIn("app_backup", phone.policy)
        self.assertNotIn("backup", phone.policy)
        self.assertIn("ausgeschaltet", (await phone.save(WA, APP, status=409))["error"])
        await self.api("POST", f"/devices/{device_id}/backups/run", status=409)

    async def test_personal_and_work_stay_out(self):
        await self.ready(mode="company")
        work, _ = await self.device(mode="work", agent_version="1.4.0")               # ein Arbeitsprofil von früher
        phone, device_id = await self.father()
        self.assertIn("app_backup", phone.policy)
        self.assertTrue(phone.policy["backup"])                     # Googles Sicherung freigeschaltet
        await self.api("PUT", f"/devices/{device_id}", {"ownership": "personal"})
        await phone.checkin()
        self.assertNotIn("app_backup", phone.policy)
        await work.checkin()
        self.assertNotIn("app_backup", work.policy)

    async def test_save_dedupe_and_prune(self):
        phone, device_id = await self.father(backup_keep=2)
        self.assertEqual(await phone.save(WA, APP, data=b"zip1", permissions=["android.permission.CAMERA", "x;y"]), 3)
        self.assertEqual((await phone.raw("GET", "/marks")).json(), {WA: "m1"})
        self.assertEqual(await phone.save(WA, APP, data=b"zip2", mark="m2"), 1)       # die App selbst liegt schon da
        await phone.save(WA, APP, data=b"zip3", mark="m3")
        rows = await self.backups(device_id)
        self.assertEqual((len(rows), rows[0]["files"], rows[0]["complete"]), (2, 2, True))
        self.assertNotIn(sha(b"zip1"), self.files())
        self.assertIn(sha(APP["base.apk"]), self.files())
        await self.api("DELETE", f"/backups/{rows[0]['id']}")
        self.assertIn(sha(APP["base.apk"]), self.files())
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": (await self.api("GET", f"/devices/{device_id}"))["display_name"]})
        self.assertFalse(self.files() & {sha(APP["base.apk"]), sha(b"zip2"), sha(b"zip3")})

    async def test_bad_uploads(self):
        phone, _ = await self.father(backup_quota_gb=1)
        await phone.raw("PUT", f"/files/{sha(b'fremd')}", 409, content=b"fremd")
        out = (await phone.raw("POST", "", json={"package": WA, "apks": [{"name": "base.apk", "size": 5, "sha256": sha(b"echt!")}]})).json()
        for wrong in (b"falsch", b"kurz", b"fals!"):
            await phone.raw("PUT", f"/files/{sha(b'echt!')}", 409, content=wrong)
        self.assertNotIn(sha(b"echt!"), self.files())
        await phone.raw("POST", f"/{out['id']}/done", 409)
        for apks in ([], [{"name": "../x.apk", "size": 1, "sha256": sha(b"")}], [{"name": "base.apk", "size": 0, "sha256": sha(b"")}]):
            await phone.raw("POST", "", 409, json={"package": WA, "apks": apks})
        big = {"name": "base.apk", "size": 2 * 1024 ** 3, "sha256": "a" * 64}
        self.assertIn("voll", (await phone.raw("POST", "", 409, json={"package": WA, "apks": [big]})).json()["error"])

    async def test_restore_by_admin(self):
        phone, device_id = await self.father(backup_self=False)
        await phone.save(WA, APP, data=b"zip", permissions=["android.permission.CAMERA"])
        row = (await self.backups(device_id))[0]
        await phone.raw("GET", f"/{row['id']}", 409)                # ohne Auftrag nichts zu holen
        await phone.raw("GET", "/list", 409)
        await self.api("POST", f"/backups/{row['id']}/restore", {"app": False, "permissions": False}, status=409)
        await self.api("POST", f"/backups/{row['id']}/restore", {"files": True})
        await self.api("POST", f"/backups/{row['id']}/restore", {"files": True}, status=409)      # läuft schon
        from app.mdm import android
        async with self.session() as db:
            device, org = await android.identify(db, f"Bearer {phone.token}")
            command = (await android._next(db, device, org))[0]
            self.assertEqual(command["values"], {"backup_id": row["id"], "package": WA, "name": "whatsapp", "version": "1.0", "app": True,
                                                 "permissions": True, "files": True, "replace": False})
            await db.commit()
        found = (await phone.raw("GET", f"/{row['id']}")).json()
        self.assertEqual([p["name"] for p in found["apks"]], list(APP))
        self.assertEqual((await phone.raw("GET", f"/{row['id']}/files/{sha(b'zip')}")).content, b"zip")
        await phone.raw("GET", f"/{row['id']}/files/{'b' * 64}", 404)
        phone.results = [{"uuid": command["uuid"], "error": "", "result": {"text": "App installiert"}}]
        await phone.checkin()
        await phone.raw("GET", f"/{row['id']}", 409)                # Auftrag erledigt, Tür wieder zu
        self.assertIn("„whatsapp“ ist wiederhergestellt.", [e["message"] for e in (await self.api("GET", f"/devices/{device_id}/history"))["events"]])

    async def test_self_service_and_new_phone(self):
        phone, device_id = await self.father()
        await phone.save(WA, APP)
        row = (await phone.raw("GET", "/list")).json()[0]
        self.assertEqual((await phone.raw("GET", f"/{row['id']}")).json()["package"], WA)
        await phone.raw("POST", "/report", json={"restored": {"name": "WhatsApp", "error": ""}})
        await phone.raw("POST", "/report", json={"saved": 1, "access": False, "failed": [{"package": "a.b", "text": "zu groß"}]})
        state = await self.api("GET", f"/devices/{device_id}/backups")
        self.assertIn("Dateizugriff", state["problem"])
        self.assertEqual(state["last"]["failed"][0]["text"], "zu groß")
        other, other_id = await self.device(agent_version="1.4.0")
        await other.raw("GET", f"/{row['id']}", 409)                # fremdes Gerät
        await self.api("POST", f"/backups/{row['id']}/restore", {"device_id": other_id})
        self.assertEqual((await other.raw("GET", f"/{row['id']}")).json()["version"], "1.0")
        old, old_id = await self.device(agent_version="1.3.0")
        await self.api("POST", f"/backups/{row['id']}/restore", {"device_id": old_id}, status=409)
        # Mandanten sehen nichts voneinander, Gäste gar nichts
        await self.api("GET", f"/devices/{device_id}/backups", user="kunde", status=404)
        await self.api("POST", f"/backups/{row['id']}/restore", {}, user="kunde", status=404)
        await self.api("GET", "/backups", user="gast", status=403)
        self.assertEqual((await self.api("GET", "/backups", user="kunde"))["devices"], [])

    async def test_folders(self):
        await self.ready(mode="home")
        out = await self.api("PUT", "/org", {"settings": {"backup_folders": {"org.signal": ["/Signal/", "Documents/Signal"]}}})
        self.assertEqual(out["settings"]["backup_folders"], {"org.signal": ["Signal", "Documents/Signal"]})
        for bad in ({"org.signal": ["../x"]}, {"org.signal": ["Android/data/org.signal"]}, {"org.signal": ["Android"]}, {"kein paket": ["a"]}):
            await self.api("PUT", "/org", {"settings": {"backup_folders": bad}}, status=400)

    async def test_cleanup(self):
        import os
        from datetime import datetime, timedelta
        from sqlalchemy import update
        from app.mdm import appbackup
        from app.models import MdmAppBackup
        phone, _ = await self.father()
        await phone.save(WA, APP)
        await phone.raw("POST", "", json={"package": "a.b", "apks": [{"name": "base.apk", "size": 5, "sha256": sha(b"halb!")}]})
        await phone.raw("PUT", f"/files/{sha(b'halb!')}", content=b"halb!")
        async with self.session() as db:
            await db.execute(update(MdmAppBackup).values(created_at=datetime.utcnow() - timedelta(days=3)))
            for path in appbackup.DATA_DIR.glob("*/*/*"):
                os.utime(path, (1, 1))
            await appbackup.cleanup(db)
            await db.commit()
        self.assertEqual(self.files(), {sha(c) for c in APP.values()})


class TestAreas(BackupCase):
    async def test_child_by_invitation(self):
        phone, _ = await self.father()
        mia = await self.child("Mia")
        out = await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner", "child_id": mia})
        from simandroid import SimAndroid
        kid = SimAndroid(self.http, agent_version="1.4.0")
        await kid.enroll(out["token"])
        await kid.checkin()
        self.assertEqual(kid.policy["family"]["name"], "Mia")
        self.assertFalse(kid.policy["app_backup"]["self"])           # auf Kindergeräten nur die Eltern
        await kid.save(WA, APP)
        await kid.raw("GET", "/list", 409)
        self.assertEqual([d["child"]["name"] for d in await self.api("GET", "/devices", params={"area": "child"})], ["Mia"])
        self.assertEqual([d["serial"] for d in await self.api("GET", "/devices", params={"area": "family"})], [phone.serial])
        self.assertTrue(all(d["child"] is None for d in await self.api("GET", "/devices", user="gast")))
        await self.api("POST", "/enrollments", {"platform": "android", "channel": "work", "child_id": mia}, status=400)
        await self.api("POST", "/enrollments", {"platform": "android", "channel": "owner", "child_id": 999}, status=400)

    async def test_switch(self):
        phone, device_id = await self.father()
        mia = await self.child("Mia")
        await phone.save(WA, APP)
        out = await self.api("PUT", "/org", {"settings": {"mode": "company"}}, status=409)
        self.assertIn("Kinder", out["detail"])
        await self.family("DELETE", f"/children/{mia}")
        await self.api("PUT", "/org", {"settings": {"mode": "company"}}, status=409)
        await self.api("DELETE", f"/backups/{(await self.backups(device_id))[0]['id']}")
        await self.api("PUT", "/org", {"settings": {"mode": "company"}})
        await phone.checkin()
        self.assertNotIn("app_backup", phone.policy)
        await self.family("POST", "/children", {"name": "Ben"}, status=409)


class TestApple(FamilyMixin, MdmCase):
    async def test_child_by_invitation(self):
        await self.ready()
        mia = await self.child("Mia")
        await self.phone(invite={"child_id": mia})
        self.assertEqual([d["child"]["name"] for d in await self.api("GET", "/devices")], ["Mia"])


if __name__ == "__main__":
    unittest.main()
