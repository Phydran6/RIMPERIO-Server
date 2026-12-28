# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.23.55.00
# Beschreibung: RIMPERIO - Kontakte, Kalender, Einstellungen ... sichern, alle Dateien, Umzug auf ein anderes Handy
# ==============================================================================
import gzip
import json
import unittest
import zipfile
from datetime import datetime, timedelta

from test_app_backup import APP, WA, sha
from test_controls import NOTHING
from test_media_backup import CAT, MediaCase, WholeDevice

ALL = ["contacts", "calendar", "calls", "sms", "wallpaper", "settings"]
OK = {"contacts": "ok", "calendar": "ok", "calls": "ok", "sms": "ok", "wallpaper": "ok", "media": "ok"}


def contacts(*names):
    rows = [{"account": "", "groups": ["Familie"], "rows": [{"kind": "vnd.android.cursor.item/name", "data1": n},
                                                            {"kind": "vnd.android.cursor.item/phone_v2", "data1": "0170 1", "data2": "2"}]} for n in names]
    return gzip.compress(json.dumps({"format": "rimperio-kontakte", "version": 1, "contacts": rows}).encode(), mtime=0)


def messages(*texts):
    rows = [{"at": 1_780_000_000_000 + n, "number": "0170 1", "type": 1, "text": t} for n, t in enumerate(texts)]
    return gzip.compress(json.dumps({"format": "rimperio-sms", "version": 1, "messages": rows}).encode(), mtime=0)


class DataCase(MediaCase):
    """Die Prüfungen gelten für alle Arten, auch für pausierte (dazu: TestSmsPaused)."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        from app.mdm import databackup
        patch = mock.patch.dict(databackup.PAUSED, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    async def mum(self, *, saves=OK, invite=None, **settings):
        """Handy der Mutter: volle Verwaltung, Family, alles erlaubt."""
        await self.ready(mode="home", **{"backup_data": ALL, **settings})
        return await self.phone(saves=saves, invite=invite)

    async def phone(self, *, saves=OK, invite=None, version="1.10.0", mode="owner", user="chef"):
        phone, device_id = await self.device(agent_version=version, mode=mode, user=user, invite=invite if invite is not None else {"user_name": "Anna"})
        phone.saves = saves
        await phone.checkin()
        return phone, device_id

    async def kind(self, device_id, key):
        return next(k for k in (await self.api("GET", f"/devices/{device_id}/data"))["kinds"] if k["key"] == key)

    async def history(self, device_id):
        return [e["message"] for e in (await self.api("GET", f"/devices/{device_id}/history"))["events"]]


class TestData(DataCase):
    async def test_off_by_default(self):
        phone, device_id = await self.mum(backup_data=[])
        self.assertNotIn("data", phone.policy["app_backup"])
        self.assertIn("nicht gesichert", (await phone.keep("contacts", contacts("Oma"), status=409))["error"])
        self.assertEqual((await self.kind(device_id, "contacts"))["state"], "disabled")
        await self.api("PUT", "/org", {"settings": {"backup_data": ["mms"]}}, status=400)

    async def test_company_and_old_agents_stay_out(self):
        await self.ready(mode="company", backup_data=ALL)
        phone, device_id = await self.phone()
        self.assertNotIn("app_backup", phone.policy)
        await phone.keep("contacts", contacts("Oma"), status=409)
        phone, device_id = await self.mum()
        phone.info["agent_version"] = "1.9.0"
        await phone.checkin()
        await phone.keep("contacts", contacts("Oma"), status=409)
        self.assertIn("ab 1.10.0", (await self.kind(device_id, "contacts"))["error"])

    async def test_contacts_there_and_back(self):
        phone, device_id = await self.mum(saves={**OK, "contacts": "grant"}, backup_self=False)
        self.assertEqual(phone.policy["app_backup"]["data"], ["contacts", "calendar", "calls", "wallpaper"])
        found = await self.kind(device_id, "contacts")
        self.assertEqual((found["state"], found["versions"]), ("grant", []))
        self.assertIn("Ansehen und entscheiden", found["error"])
        phone.saves = OK
        await phone.checkin()
        self.assertEqual((await self.kind(device_id, "contacts"))["state"], "waiting")
        raw = contacts("Oma", "Opa")
        self.assertTrue(await phone.keep("contacts", raw, count=2))
        self.assertFalse(await phone.keep("contacts", raw, count=2))            # unverändert: nichts geht noch einmal hoch
        found = await self.kind(device_id, "contacts")
        self.assertEqual((found["state"], [v["text"] for v in found["versions"]]), ("ok", ["2 Kontakte"]))

        # Auf der Platte steht nichts Lesbares, auch kein Name, der den Inhalt verrät
        from app.mdm import appbackup
        stored = [p for p in appbackup.DATA_DIR.glob("*/*/*")]
        self.assertEqual(len(stored), 1)
        self.assertNotIn(sha(raw), stored[0].name)
        self.assertTrue(stored[0].read_bytes().startswith(b"RIMPBAK1"))

        version = found["versions"][0]["id"]
        await phone.call("GET", f"data/{version}", 409)                         # ohne Auftrag nichts zu holen
        out = await self.api("POST", f"/data/{version}/restore", {})
        self.assertIn("was fehlt", out["text"])
        self.assertIn("läuft schon", (await self.api("POST", f"/data/{version}/restore", {}, status=409))["detail"])
        command = (await self.next_command(phone))[0]
        self.assertEqual((command["kind"], command["values"]), ("data_restore", {"backup_id": version, "kind": "contacts", "name": "Kontakte"}))
        item = (await phone.call("GET", f"data/{version}")).json()
        self.assertEqual((item["kind"], item["sha256"], item["size"]), ("contacts", sha(raw), len(raw)))
        body = await phone.call("GET", f"data/{version}/content")
        self.assertEqual((body.content, body.headers["content-length"]), (raw, str(len(raw))))
        phone.results = [{"uuid": command["uuid"], "error": "", "result": {"text": "2 neu, 0 schon da"}}]
        await phone.checkin()
        self.assertIn("Kontakte: 2 neu, 0 schon da", await self.history(device_id))
        await phone.call("GET", f"data/{version}/content", 409)
        self.assertNotIn("Oma", json.dumps(await self.api("GET", f"/devices/{device_id}/data")))

    async def test_only_for_the_same_person(self):
        phone, device_id = await self.mum()
        await phone.keep("contacts", contacts("Oma"))
        version = (await self.kind(device_id, "contacts"))["versions"][0]["id"]
        other, other_id = await self.phone(invite={"user_name": "Ben"})
        self.assertIn("derselben Person", (await self.api("POST", f"/data/{version}/restore", {"device_id": other_id}, status=409))["detail"])
        await other.call("GET", f"data/{version}", 409)
        await self.api("PUT", f"/devices/{other_id}", {"user_name": "anna"})
        await self.api("POST", f"/data/{version}/restore", {"device_id": other_id})
        await other.call("GET", f"data/{version}/content")
        for user, status in (("gast", 403), ("kunde", 404)):
            await self.api("GET", f"/devices/{device_id}/data", user=user, status=status)
            await self.api("POST", f"/data/{version}/restore", {}, user=user, status=status)
            await self.api("DELETE", f"/data/{version}", user=user, status=status)
            await self.api("DELETE", f"/devices/{device_id}/data", params={"kind": "contacts"}, user=user, status=status)
            await self.api("GET", f"/devices/{device_id}/transfer", params={"to": other_id}, user=user, status=status)
            await self.api("POST", f"/devices/{device_id}/transfer", {"device_id": other_id, "apps": True}, user=user, status=status)

    async def test_restore_needs_the_phones_consent(self):
        phone, device_id = await self.mum()
        await phone.keep("calls", b"x")
        version = (await self.kind(device_id, "calls"))["versions"][0]["id"]
        for state, text in (("off", "ausgeschaltet"), ("grant", "nicht erlaubt")):
            phone.saves = {**OK, "calls": state}
            await phone.checkin()
            self.assertIn(text, (await self.api("POST", f"/data/{version}/restore", {}, status=409))["detail"])

    async def test_old_states_get_fewer(self):
        from sqlalchemy import select
        from app.mdm import engine
        from app.models import MdmDataBackup
        phone, device_id = await self.mum()
        for day in range(40, -1, -1):
            await phone.keep("calls", b"Stand %d" % day)
            async with self.session() as db:
                row = (await db.execute(select(MdmDataBackup).order_by(MdmDataBackup.id.desc()).limit(1))).scalar_one()
                row.created_at = datetime.utcnow() - timedelta(days=day)
                await db.commit()
        await phone.keep("calls", b"neu")
        rows = (await self.kind(device_id, "calls"))["versions"]
        self.assertTrue(8 <= len(rows) <= 14, len(rows))
        self.assertEqual(rows, sorted(rows, key=lambda r: r["created_at"], reverse=True))
        self.assertEqual(len(self.files()), len(rows))
        # Abgebrochene Übertragungen verschwinden, der Rest bleibt
        await phone.call("POST", "data", json={"kind": "calls", "size": 3, "sha256": sha(b"weg"), "count": 1})
        async with self.session() as db:
            row = (await db.execute(select(MdmDataBackup).where(MdmDataBackup.status == "uploading"))).scalar_one()
            row.created_at = datetime.utcnow() - timedelta(days=9)
            await db.commit()
        async with self.session() as db:
            await engine.cleanup(db)
            await db.commit()
            self.assertEqual(len(list((await db.execute(select(MdmDataBackup.id))).scalars())), len(rows))

    async def test_bad_uploads(self):
        phone, _ = await self.mum()
        out = (await phone.call("POST", "data", json={"kind": "contacts", "size": 5, "sha256": sha(b"echt!"), "count": 1})).json()
        for wrong in (b"falsch", b"kurz", b"fals!"):
            await phone.call("PUT", f"data/{out['id']}/content", 409, content=wrong)
        self.assertEqual(self.files(), set())
        await phone.call("PUT", f"data/{out['id']}/content", content=b"echt!")
        await phone.call("PUT", f"data/{out['id']}/content", 409, content=b"echt!")      # schon fertig
        for bad in ({"kind": "settings"}, {"kind": "mms"}, {"kind": "contacts", "size": 0}, {"kind": "contacts", "sha256": "x"}):
            await phone.call("POST", "data", 409, json={"size": 5, "sha256": sha(b"echt!"), "count": 1, **bad})

    async def test_person_may_delete(self):
        phone, device_id = await self.mum(backup_media=True)
        await phone.keep("contacts", contacts("Oma"))
        await phone.keep("calls", b"Anrufe")
        self.assertEqual({r["kind"] for r in (await phone.call("GET", "data")).json()}, {"contacts", "calls"})
        phone.saves = {**OK, "contacts": "off"}
        await phone.checkin()
        self.assertEqual((await self.kind(device_id, "contacts"))["state"], "off")
        await phone.call("POST", "data/forget", json={"kind": "contacts"})
        self.assertEqual((await self.kind(device_id, "contacts"))["versions"], [])
        self.assertEqual(len((await self.kind(device_id, "calls"))["versions"]), 1)
        self.assertIn("Kontakte: am Handy alle Stände auf dem Server gelöscht.", await self.history(device_id))
        await self.shot(phone, CAT, b"katze")
        await phone.call("POST", "data/forget", json={"kind": "media"})
        self.assertEqual((await self.media(device_id, deleted=False))["total"], 0)
        self.assertEqual(len(self.files()), 1)                                  # die Anrufliste
        self.assertIn("Bilder und Dateien: am Handy alles auf dem Server gelöscht.", await self.history(device_id))
        for bad in ("settings", "mms", ""):
            await phone.call("POST", "data/forget", 409, json={"kind": bad})
        # Kinder räumen nicht weg, was ihre Eltern sichern
        from app.models import FamilyDevice
        await self.add(FamilyDevice(child_id=await self.child("Mia"), kind="mdm", mdm_device_id=device_id))
        for kind in ("calls", "media"):
            await phone.call("POST", "data/forget", 409, json={"kind": kind})
        await phone.call("GET", "data", 409)

    async def test_blocks_the_way_to_enterprise(self):
        phone, device_id = await self.mum()
        await phone.keep("contacts", contacts("Oma"))
        out = await self.api("PUT", "/org", {"settings": {"mode": "company"}}, status=409)
        self.assertIn("Kontakte", out["detail"])
        self.assertTrue((await self.api("GET", f"/devices/{device_id}"))["app_backup"])
        await self.api("DELETE", f"/devices/{device_id}/data", params={"kind": "mms"}, status=404)
        await self.api("DELETE", f"/devices/{device_id}/data", params={"kind": "contacts"})
        self.assertEqual(self.files(), set())
        await self.api("PUT", "/org", {"settings": {"mode": "company"}})

    async def test_overview_and_report(self):
        phone, device_id = await self.mum(backup_media=True)
        await phone.keep("contacts", contacts("Oma"))
        await phone.raw("POST", "/report", json={"saved": 0, "failed": [], "error": "", "data": {
            "contacts": {"count": 1, "error": ""}, "calls": {"count": None, "error": "Kein Zugriff"}, "mms": {"count": 3}}})
        found = await self.kind(device_id, "calls")
        self.assertEqual((found["state"], found["error"]), ("error", "Kein Zugriff"))
        out = await self.api("GET", "/backups")
        self.assertEqual([k["key"] for k in out["kinds"]], ALL)
        row = out["devices"][0]
        self.assertEqual([(d["key"], d["state"], d["text"]) for d in row["data"]],
                         [("contacts", "ok", "ein Kontakt"), ("calendar", "waiting", ""), ("calls", "error", ""), ("sms", "waiting", ""),
                          ("wallpaper", "waiting", ""), ("settings", "waiting", "")])
        self.assertEqual((row["media"]["active"], row["media"]["all"], row["transfer"]), (True, False, None))

        # Gleich nach der Erlaubnis kommt nur dieser Teil. Was der letzte volle Lauf gemeldet hat, bleibt stehen.
        await phone.raw("POST", "/report", json={"saved": 3, "failed": [{"package": WA, "name": "WhatsApp", "text": "zu groß"}], "access": True, "error": ""})
        await phone.raw("POST", "/report", json={"partial": True, "data": {"contacts": {"count": 1, "error": ""}, "calendar": {"count": 0, "error": ""}}})
        found = await self.kind(device_id, "calendar")
        self.assertEqual((found["state"], found["error"]), ("empty", "Auf dem Handy gibt es davon nichts."))
        self.assertEqual((await self.kind(device_id, "calls"))["state"], "waiting")
        last = (await self.api("GET", "/backups"))["devices"][0]["last"]
        self.assertEqual((last["saved"], len(last["failed"]), last["access"]), (3, 1, True))


class TestSms(DataCase):
    """SMS liest die Verwaltungs-App selbst. Zurück gehen sie nur, wenn die Person am Handy mitmacht."""

    async def mum(self, *, version="1.14.0", saves=OK, **settings):
        await self.ready(mode="home", **{"backup_data": ["sms"], **settings})
        return await self.phone(saves=saves, version=version)

    async def test_no_second_app(self):
        phone, device_id = await self.mum()
        self.assertEqual(phone.policy["app_backup"]["data"], ["sms"])
        self.assertNotIn("sms", phone.policy)                                   # Bis 0.87 stand hier eine zweite App zum Installieren.
        self.assertEqual((await self.http.get("/api/mdm/android/sms.apk")).status_code, 404)
        self.assertNotIn("sms", await self.api("GET", "/android-agent"))
        await phone.keep("sms", messages("Hallo", "Bis gleich"), count=2)
        found = await self.kind(device_id, "sms")
        self.assertEqual(([v["text"] for v in found["versions"]], found["attended"]), (["2 SMS"], True))

    async def test_little_things_fit_on_a_full_server(self):
        """Für Apps ist kein Platz mehr, SMS und Kontakte passen noch lange."""
        import shutil
        from unittest import mock
        from app.mdm import appbackup
        phone, device_id = await self.mum()
        usage = shutil.disk_usage("/")
        with mock.patch.object(appbackup.shutil, "disk_usage", return_value=usage._replace(free=3 * 1024 ** 3)):
            self.assertIn("noch 3,0 GB, davon bleiben 5,0 GB", appbackup.full(60 * 1024 ** 2))
            await phone.keep("sms", messages("Hallo"))
            self.assertEqual(len((await self.kind(device_id, "sms"))["versions"]), 1)
        with mock.patch.object(appbackup.shutil, "disk_usage", return_value=usage._replace(free=200 * 1024 ** 2)):
            await phone.keep("sms", messages("Hallo", "Neu"), status=409)

    async def test_older_agents_wait(self):
        phone, device_id = await self.mum(version="1.11.0")          # Diese Fassung las SMS noch über eine zweite App.
        self.assertNotIn("data", phone.policy["app_backup"])
        found = await self.kind(device_id, "sms")
        self.assertEqual(found["state"], "waiting")
        self.assertIn("ab 1.14.0", found["error"])
        await phone.keep("sms", messages("Hallo"), status=409)

    async def test_tablets_have_none(self):
        phone, device_id = await self.mum(saves={})
        await phone.raw("POST", "/report", json={"saved": 0, "failed": [], "error": "", "data": {"sms": {"count": 0, "error": "Dieses Gerät hat keine SMS"}}})
        found = await self.kind(device_id, "sms")
        self.assertEqual((found["state"], found["error"]), ("empty", "Dieses Gerät hat keine SMS"))

    async def test_back_only_with_the_person(self):
        phone, device_id = await self.mum()
        await phone.keep("sms", messages("Alt"))
        await phone.keep("sms", messages("Alt", "Neu"), count=2)
        old = (await self.kind(device_id, "sms"))["versions"][1]
        self.assertEqual(old["text"], "eine SMS")
        phone.saves = {"sms": "off"}                                            # Die Person will gerade nicht sichern, zurück geht es trotzdem.
        await phone.checkin()
        out = await self.api("POST", f"/data/{old['id']}/restore", {})
        self.assertIn("Jetzt zurückholen", out["text"])
        self.assertIn("schon ein Stand geholt", (await self.api("POST", f"/data/{old['id']}/restore", {}, status=409))["detail"])
        self.assertEqual([c["kind"] for c in await phone.checkin()], [])        # kein Befehl, sondern die Seite am Handy
        plan = (await phone.call("GET", "transfer")).json()
        self.assertEqual((phone.policy["transfer"]["uuid"], [d["id"] for d in plan["data"]], plan["apps"], plan["files"]["count"]),
                         (plan["uuid"], [old["id"]], [], 0))
        self.assertEqual((await phone.call("GET", f"data/{old['id']}/content")).content, messages("Alt"))
        await phone.call("POST", "transfer", json={"state": "done", "text": "SMS: 1 neu"})
        self.assertIn("SMS: 1 neu", " ".join(await self.history(device_id)))

    async def test_new_phone(self):
        old, old_id = await self.mum()
        await old.keep("sms", messages("Hallo"))
        version = (await self.kind(old_id, "sms"))["versions"][0]["id"]
        behind, behind_id = await self.phone(version="1.10.0")
        found = (await self.api("GET", f"/devices/{old_id}/transfer", params={"to": behind_id}))["data"][0]
        self.assertEqual((found["kind"], found["possible"]), ("sms", False))
        self.assertIn("ab 1.14.0", found["reason"])
        self.assertIn("SMS: Braucht", (await self.api("POST", f"/devices/{old_id}/transfer", {"device_id": behind_id, "data": ["sms"]}, status=409))["detail"])
        self.assertIn("SMS: Braucht", (await self.api("POST", f"/data/{version}/restore", {"device_id": behind_id}, status=409))["detail"])
        ben, ben_id = await self.phone(version="1.14.0", invite={"user_name": "Ben"})
        self.assertIn("derselben Person", (await self.api("GET", f"/devices/{old_id}/transfer", params={"to": ben_id}))["data"][0]["reason"])
        await self.api("POST", f"/data/{version}/restore", {"device_id": ben_id}, status=409)
        new, new_id = await self.phone(version="1.14.0")
        self.assertEqual((await self.api("GET", f"/devices/{old_id}/transfer", params={"to": new_id}))["data"][0]["reason"], "")
        await self.api("POST", f"/devices/{old_id}/transfer", {"device_id": new_id, "data": ["sms"]})
        self.assertEqual([d["label"] for d in (await new.call("GET", "transfer")).json()["data"]], ["SMS"])


class TestSmsPaused(DataCase):
    """So läuft es gerade: keine SMS sichern, nichts anbieten, Vorhandenes behalten."""

    async def test_paused(self):
        from unittest import mock
        from app.mdm import databackup
        reason = "sichert und überträgt gerade keine SMS"
        await self.ready(mode="home", backup_data=ALL)
        phone, device_id = await self.phone(version="1.14.0")
        await phone.keep("sms", messages("Hallo"))
        version = (await self.kind(device_id, "sms"))["versions"][0]["id"]
        with mock.patch.dict(databackup.PAUSED, {"sms": f"RIMPERIO {reason}."}):
            await phone.checkin()
            self.assertEqual(phone.policy["app_backup"]["data"], ["contacts", "calendar", "calls", "wallpaper"])
            self.assertNotIn("sms", [k["key"] for k in (await self.api("GET", "/backups"))["kinds"]])
            found = await self.kind(device_id, "sms")
            self.assertEqual((found["state"], len(found["versions"])), ("disabled", 1))
            self.assertIn(reason, found["error"])
            await phone.keep("sms", messages("Neu"), status=409)
            self.assertIn(reason, (await self.api("POST", f"/data/{version}/restore", {}, status=409))["detail"])
            self.assertEqual((await self.kind(device_id, "contacts"))["state"], "waiting")
            await self.api("DELETE", f"/data/{version}")
            self.assertEqual((await self.kind(device_id, "sms"))["error"], "")


class TestSettings(DataCase):
    async def steered(self, **access):
        phone, device_id = await self.mum(backup_data=["settings"])
        phone.controls = {"raw": {"system/screen_off_timeout": "30000", "system/font_scale": "1.3", "secure/spell_checker_enabled": "0"},
                          "own": {"brightness": 40, "volume_media": 60, "volume_ring": 0, "dnd": "none",
                                  "ringtone": "content://media/internal/audio/media/7"},
                          "access": {**NOTHING, "write": True, "secure": True, "dnd": True, **access},
                          "choices": {"ringtone": [["content://media/internal/audio/media/7", "Morgentau"]]}}
        await phone.checkin()
        return phone, device_id

    async def report(self, phone):
        await phone.raw("POST", "/report", json={"saved": 0, "failed": [], "error": ""})

    async def test_snapshot_and_back(self):
        phone, device_id = await self.steered()
        await self.report(phone)
        await self.report(phone)
        found = await self.kind(device_id, "settings")
        self.assertEqual((len(found["versions"]), found["state"], found["private"]), (1, "ok", False))
        phone.controls["raw"]["system/font_scale"] = "0.85"
        phone.controls["own"].update(volume_media=10, brightness=90, dnd="off", ringtone="content://media/internal/audio/media/9")
        await phone.checkin()
        await self.report(phone)
        versions = (await self.kind(device_id, "settings"))["versions"]
        self.assertEqual(len(versions), 2)
        out = await self.api("POST", f"/data/{versions[1]['id']}/restore", {})
        self.assertIn("3 Einstellungen werden zurückgestellt", out["text"])
        await phone.checkin()
        steps = {s["key"]: s.get("value") or s["write"][0][2] for s in phone.policy["controls"]["set"]}
        self.assertEqual(steps, {"font_scale": "1.3", "volume_media": "60", "ringtone": "content://media/internal/audio/media/7"})
        self.assertIn("schon so eingestellt", (await self.api("POST", f"/data/{versions[1]['id']}/restore", {}))["text"])

    async def test_missing_grant_and_other_phone(self):
        phone, device_id = await self.steered()
        await self.report(phone)
        version = (await self.kind(device_id, "settings"))["versions"][0]["id"]
        other, other_id = await self.phone(invite={"user_name": "Ben"}, mode="app")
        other.controls = {"raw": {"system/screen_off_timeout": "60000", "system/font_scale": "1.0", "secure/spell_checker_enabled": "1"},
                          "own": {"volume_media": 60, "ringtone": "content://media/internal/audio/media/3"},
                          "access": {**NOTHING, "write": True},
                          "choices": {"ringtone": [["content://media/internal/audio/media/3", "Glocke"], ["content://media/internal/audio/media/21", "Morgentau"]]}}
        await other.checkin()
        out = await self.api("POST", f"/data/{version}/restore", {"device_id": other_id})        # Einstellungen darf jeder haben
        self.assertIn("Für eine weitere fehlt am Handy noch eine Freigabe", out["text"])
        await other.checkin()
        self.assertEqual(other.controls["own"]["ringtone"], "content://media/internal/audio/media/21")      # derselbe Ton, dort andere Nummer


class TestAllFiles(DataCase):
    async def test_everything_in_shared_storage(self):
        phone, device_id = await self.mum(backup_all_files=True)
        self.assertEqual(phone.policy["app_backup"]["media"], [""])
        for path in (CAT, "Download/Rechnung.pdf", "Musik.mp3"):
            await self.shot(phone, path, path.encode())
        for path in ("Android/data/a.b/x", "Android/obb/a.b/x", "../x", "android/DATA/x"):
            await self.shot(phone, path, b"x", status=409)
        for what, names in (("media", {"katze.jpg"}), ("files", {"Musik.mp3", "Rechnung.pdf"}), ("", {"katze.jpg", "Musik.mp3", "Rechnung.pdf"})):
            page = await self.media(device_id, deleted=False, what=what)
            self.assertEqual(({r["name"] for r in page["rows"]}, page["total"]), (names, len(names)), what)
        self.assertTrue(page["all"])
        old, _ = await self.phone(version="1.9.0")
        self.assertNotIn("", old.policy["app_backup"]["media"])

    async def test_phone_says_what_is_missing(self):
        phone, device_id = await self.mum(backup_media=True, saves={**OK, "media": "off"})
        self.assertIn("ausgeschaltet", (await self.media(device_id))["problem"])
        phone.saves = {"media": "part", "contacts": "part"}
        await phone.checkin()
        self.assertIn("nur Bilder und Videos", (await self.media(device_id))["problem"])
        self.assertEqual((await self.kind(device_id, "contacts"))["state"], "waiting")          # „part“ gibt es nur bei Dateien


class TestTransfer(DataCase):
    async def full(self, **settings):
        phone, device_id = await self.mum(**{"backup_media": True, **settings})
        await phone.save(WA, APP, data=b"chats", permissions=["android.permission.CAMERA"])
        await phone.save(WA, APP, data=b"chats2", mark="m2")
        await phone.keep("contacts", contacts("Oma"))
        await phone.keep("calls", b"Anrufe", count=7)
        await self.shot(phone, CAT, b"katze")
        await self.shot(phone, "DCIM/weg.jpg", b"weg")
        await self.call(phone, "POST", "/gone", json={"paths": ["DCIM/weg.jpg"]})
        return phone, device_id

    async def move(self, source, target, status=200, **what):
        return await self.api("POST", f"/devices/{source}/transfer", {"device_id": target, **what}, status=status)

    async def test_everything_on_a_new_phone(self):
        old, old_id = await self.full()
        new, new_id = await self.phone()
        found = await self.api("GET", f"/devices/{old_id}/transfer", params={"to": new_id})
        self.assertEqual((found["reason"], found["same_person"], found["manual"], found["apps"]["count"], found["files"]),
                         ("", True, False, 1, {"count": 1, "size": 5}))
        self.assertEqual([(d["kind"], d["possible"]) for d in found["data"]], [("contacts", True), ("calls", True)])
        out = await self.move(old_id, new_id, apps=True, data=["contacts", "calls"], files=True)
        self.assertIn("Jetzt zurückholen", out["text"][0])
        self.assertIn("schon ein Stand geholt", (await self.move(old_id, new_id, 409, apps=True))["detail"])

        self.assertNotIn("device_restore", await new.checkin())                 # steht im Soll-Zustand, nicht in der Befehlsliste
        self.assertTrue(new.policy["transfer"]["uuid"])
        plan = (await new.call("GET", "transfer")).json()
        self.assertEqual([(a["package"], a["files"]) for a in plan["apps"]], [(WA, True)])
        self.assertEqual([(d["kind"], d["count"]) for d in plan["data"]], [("contacts", 1), ("calls", 7)])
        self.assertEqual((await new.raw("GET", f"/{plan['apps'][0]['id']}")).json()["data"]["sha256"], sha(b"chats2"))
        self.assertEqual((await new.call("GET", f"data/{plan['data'][1]['id']}/content")).content, b"Anrufe")
        files = (await new.call("GET", "transfer/files")).json()
        self.assertEqual([(f["path"], f["sha256"]) for f in files], [(CAT, sha(b"katze"))])
        self.assertEqual((await self.call(new, "GET", f"/{files[0]['id']}/file")).content, b"katze")
        self.assertEqual((await new.call("GET", "transfer/files", params={"after": files[0]["id"]})).json(), [])

        await new.call("POST", "transfer", json={"state": "running", "text": "Kontakte sind da"})
        self.assertEqual((await self.api("GET", f"/devices/{old_id}/transfer", params={"to": new_id}))["running"]["result"]["text"], "Kontakte sind da")
        await new.checkin()
        self.assertIn("transfer", new.policy)                                   # auch nach einem Neustart noch da
        await new.call("POST", "transfer", json={"state": "done", "text": "1 App, 2 Dateien"})
        await new.checkin()
        self.assertNotIn("transfer", new.policy)
        await new.call("GET", "transfer", 409)
        await self.call(new, "GET", f"/{files[0]['id']}/file", 409)
        self.assertIn("1 App, 2 Dateien", " ".join(await self.history(new_id)))

    async def test_limits(self):
        old, old_id = await self.full()
        ben, ben_id = await self.phone(invite={"user_name": "Ben"})
        found = await self.api("GET", f"/devices/{old_id}/transfer", params={"to": ben_id})
        self.assertEqual((found["same_person"], {d["possible"] for d in found["data"]}), (False, {False}))
        self.assertIn("derselben Person", (await self.move(old_id, ben_id, 409, data=["contacts"]))["detail"])
        self.assertIn("auswählen", (await self.move(old_id, ben_id, 409))["detail"])
        await self.move(old_id, ben_id, 409, data=["calendar"])                 # davon gibt es nichts
        await self.move(old_id, ben_id, apps=True)
        plan = (await ben.call("GET", "transfer")).json()
        self.assertEqual((plan["data"], plan["files"]["count"]), ([], 0))
        self.assertEqual((await ben.call("GET", "transfer/files")).json(), [])
        old_agent, old_agent_id = await self.phone(version="1.9.0")
        self.assertIn("ab 1.10.0", (await self.api("GET", f"/devices/{old_id}/transfer", params={"to": old_agent_id}))["reason"])
        await self.move(old_id, old_agent_id, 409, apps=True)

    async def test_cancel(self):
        old, old_id = await self.full()
        new, new_id = await self.phone()
        await self.move(old_id, new_id, apps=True, files=True)
        await new.checkin()
        order = (await self.api("GET", f"/devices/{old_id}/transfer", params={"to": new_id}))["running"]
        await self.api("DELETE", f"/commands/{order['id']}")
        await new.checkin()
        self.assertNotIn("transfer", new.policy)
        await self.move(old_id, new_id, files=True)
        await new.checkin()
        await new.call("POST", "transfer", json={"state": "stopped", "text": ""})
        self.assertIn("am Handy abgebrochen", " ".join(await self.history(new_id)))
        await self.move(old_id, new_id, files=True)                             # geht danach wieder

    async def test_same_phone_after_a_reset(self):
        old, old_id = await self.full(backup_self=False)
        await self.move(old_id, old_id, apps=True, data=["contacts"], files=True)
        await old.checkin()
        self.assertEqual(len((await old.call("GET", "transfer")).json()["apps"]), 1)


class TestExport(DataCase, WholeDevice):
    async def test_data_goes_along(self):
        from app.mdm import export
        from app.models import MdmDevice
        phone, device_id = await self.mum(saves={**OK, "calls": "off"})
        await phone.save(WA, APP)
        await phone.keep("contacts", raw := contacts("Oma"), count=1)
        await phone.keep("calls", b"Anrufe")
        phone.info["agent_version"] = "1.14.0"
        await phone.checkin()
        await phone.keep("sms", messages("Bis <gleich>"))
        detail, log = await self.pack(device_id)
        self.assertEqual((detail["data"], detail["lost"]), (2, 0))
        self.assertIn("Nicht dabei: Kalender – davon gibt es noch keinen Stand.", log)
        with zipfile.ZipFile(self.zip) as archive:
            self.assertEqual({n for n in archive.namelist() if n.startswith("daten/")},
                             {"daten/kontakte.json.gz", "daten/kontakte.vcf", "daten/sms.json.gz", "daten/sms.xml"})
            self.assertIn(b'body="Bis &lt;gleich&gt;"', archive.read("daten/sms.xml"))
            self.assertEqual(archive.read("daten/kontakte.json.gz"), raw)
            self.assertIn(b"FN:Oma\r\nTEL;TYPE=CELL:0170 1", archive.read("daten/kontakte.vcf"))
        old = (await self.kind(device_id, "contacts"))["versions"][0]["created_at"]
        fresh, new_id = await self.phone()
        await fresh.keep("contacts", contacts("Neu"))
        for text in ("0 Bilder und Dateien, Kontakte, SMS.", "0 Bilder und Dateien. Das"):     # zweimal schadet nicht
            async with self.session() as db:
                self.assertIn(text, await export.bring_back(db, await db.get(MdmDevice, new_id), self.zip))
        versions = (await self.kind(new_id, "contacts"))["versions"]
        self.assertEqual((len(versions), versions[1]["created_at"], versions[1]["note"]), (2, old, "Von einem Backup-Ort zurückgeholt"))
        self.assertEqual((await fresh.call("GET", f"data/{versions[1]['id']}/content")).content, raw)

    async def test_damaged_data(self):
        from app.mdm import export
        from app.models import MdmDevice
        _, device_id = await self.mum()
        part = {"size": 3, "sha256": sha(b"gut"), "count": 1, "created_at": "2026-12-01T10:00:00Z"}
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": export.FORMAT, "version": 1, "data": [
                {"kind": "contacts", **part}, {"kind": "calls", **part}, {"kind": "sms", **part}, {"kind": "calendar", **part, "created_at": "nie"}]}))
            archive.writestr("daten/kontakte.json.gz", b"bad")
            archive.writestr("daten/kalender.json.gz", b"gut")
        async with self.session() as db:
            self.assertIn("4 Einträge waren beschädigt", await export.bring_back(db, await db.get(MdmDevice, device_id), self.zip))
        self.assertEqual(self.files(), set())


if __name__ == "__main__":
    unittest.main()
