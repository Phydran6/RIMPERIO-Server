# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.06.40.00
# Beschreibung: RIMPERIO - Bilder sichern und zurückholen, ganzes Gerät als Backup-Auftrag und zurück
# ==============================================================================
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from test_app_backup import APP, WA, BackupCase, sha

CAT = "DCIM/Camera/katze.jpg"


def jpeg(color="red"):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (800, 600), color).save(out, "JPEG")
    return out.getvalue()


class MediaCase(BackupCase):
    async def mother(self, **settings):
        await self.ready(mode="home", **{"backup_media": True, **settings})
        return await self.device(agent_version="1.5.0")

    async def call(self, phone, method, path, status=200, **more):
        out = await self.http.request(method, f"/api/mdm/android/media{path}", headers={"Authorization": f"Bearer {phone.token}"}, **more)
        self.assertEqual(out.status_code, status, f"{path}: {out.text[:300]}")
        return out

    async def shot(self, phone, path, raw, modified=1000, status=200):
        out = (await self.call(phone, "POST", "", status, json={"path": path, "size": len(raw), "modified": modified, "sha256": sha(raw)})).json()
        if status == 200 and out["missing"]:
            await self.call(phone, "PUT", f"/files/{sha(raw)}", content=raw)
        return out

    async def media(self, device_id, deleted=True, **more):
        return await self.api("GET", f"/devices/{device_id}/media", params={"deleted": deleted, **more})

    async def next_command(self, phone):
        from app.mdm import android
        async with self.session() as db:
            device, org = await android.identify(db, f"Bearer {phone.token}")
            out = await android._next(db, device, org)
            await db.commit()
        return out


class TestMedia(MediaCase):
    async def test_off_by_default(self):
        phone, _ = await self.father()
        self.assertNotIn("media", phone.policy["app_backup"])
        await self.call(phone, "GET", "/state", 409)
        await self.shot(phone, CAT, b"katze", status=409)

    async def test_deleted_picture_comes_back(self):
        phone, device_id = await self.mother()
        self.assertEqual(phone.policy["app_backup"]["media"], ["DCIM", "Pictures", "Movies"])
        raw = jpeg()
        await self.shot(phone, CAT, raw)
        self.assertEqual((await self.call(phone, "GET", "/state")).json(), [[CAT, len(raw), 1000]])
        self.assertEqual((await self.media(device_id))["total"], 0)
        await self.call(phone, "POST", "/gone", json={"paths": [CAT, "DCIM/gibtsnicht.jpg"]})
        self.assertEqual((await self.call(phone, "GET", "/state")).json(), [])
        page = await self.media(device_id)
        row = page["rows"][0]
        self.assertEqual((page["total"], page["present"], page["deleted"], row["name"], row["replaced"]), (1, 0, 1, "katze.jpg", False))
        thumb = await self.http.get(f"/api/mdm/media/{row['id']}/thumb", headers={"Authorization": f"Bearer {self.tokens['chef']}"})
        self.assertTrue(thumb.content.startswith(b"\xff\xd8") and len(thumb.content) < 5000)

        await self.api("POST", f"/devices/{device_id}/media/restore", {"ids": [row["id"]]})
        command = (await self.next_command(phone))[0]
        self.assertEqual((command["kind"], command["values"]), ("file_restore", {"ids": [row["id"]]}))
        item = (await self.call(phone, "GET", f"/{row['id']}")).json()
        self.assertEqual((item["path"], item["sha256"]), (CAT, sha(raw)))
        self.assertEqual((await self.call(phone, "GET", f"/{row['id']}/file")).content, raw)
        phone.results = [{"uuid": command["uuid"], "error": "", "result": {"text": "1 Datei"}}]
        await phone.checkin()
        self.assertIn("Dateien zurückgeholt: 1 Datei", [e["message"] for e in (await self.api("GET", f"/devices/{device_id}/history"))["events"]])
        # Wieder am Gerät: derselbe Eintrag gilt wieder, nichts geht doppelt hoch
        self.assertFalse((await self.shot(phone, CAT, raw))["missing"])
        self.assertEqual([(await self.media(device_id, deleted=d))["total"] for d in (True, False)], [0, 1])

    async def test_edited_picture_keeps_the_old_one(self):
        phone, device_id = await self.mother()
        await self.shot(phone, CAT, b"alt")
        out = (await self.call(phone, "POST", "", json={"path": CAT, "size": 3, "modified": 5, "sha256": sha(b"neu")})).json()
        self.assertTrue(out["missing"])
        self.assertEqual((await self.media(device_id))["total"], 0)      # erst wenn die neue Fassung wirklich da ist
        await self.call(phone, "PUT", f"/files/{sha(b'neu')}", content=b"neu")
        self.assertTrue((await self.media(device_id))["rows"][0]["replaced"])

    async def test_who_may(self):
        phone, device_id = await self.mother()
        await self.shot(phone, CAT, b"katze")
        await self.call(phone, "POST", "/gone", json={"paths": [CAT]})
        row = (await self.call(phone, "GET", "/list")).json()["rows"][0]
        other, other_id = await self.device(agent_version="1.5.0")
        await self.call(other, "GET", f"/{row['id']}", 409)
        await self.api("GET", f"/devices/{device_id}/media", user="gast", status=403)
        await self.api("GET", f"/devices/{device_id}/media", user="kunde", status=404)
        await self.api("GET", f"/media/{row['id']}/file", user="kunde", status=404)
        await self.api("POST", f"/devices/{device_id}/media/restore", {"ids": [row["id"]]}, user="kunde", status=404)
        await self.api("POST", f"/devices/{device_id}/media/restore", {"ids": [row["id"], 999]}, status=404)
        await self.api("POST", f"/devices/{device_id}/media/restore", {"ids": [row["id"]], "device_id": other_id})
        self.assertEqual((await self.call(other, "GET", f"/{row['id']}/file")).content, b"katze")
        old, old_id = await self.device(agent_version="1.4.0")
        await self.api("POST", f"/devices/{device_id}/media/restore", {"ids": [row["id"]], "device_id": old_id}, status=409)
        await self.api("PUT", "/org", {"settings": {"backup_self": False}})
        await self.call(phone, "GET", "/list", 409)
        await self.call(phone, "GET", f"/{row['id']}/file", 409)

    async def test_bad_input_and_quota(self):
        phone, _ = await self.mother(backup_media_gb=1)
        for path in ("../x.jpg", "DCIM/../../x.jpg", "/DCIM/x.jpg", "Download/x.jpg", "DCIM", "DCIM/a\nb.jpg", ""):
            await self.shot(phone, path, b"x", status=409)
        await self.call(phone, "PUT", f"/files/{sha(b'fremd')}", 409, content=b"fremd")
        out = await self.call(phone, "POST", "", 507, json={"path": CAT, "size": 2 * 1024 ** 3, "modified": 1, "sha256": "a" * 64})
        self.assertIn("voll", out.json()["error"])
        for bad in ([], ["../x"], ["Android/data"], "DCIM"):
            await self.api("PUT", "/org", {"settings": {"backup_media_folders": bad}}, status=400)

    async def test_cleanup_and_shared_files(self):
        from sqlalchemy import update
        from app.mdm import appbackup, mediabackup
        from app.models import MdmMedia
        phone, device_id = await self.mother(backup_media_days=30)
        await phone.save(WA, APP)
        for path, raw in (("DCIM/a.jpg", b"a"), ("DCIM/b.jpg", b"b"), ("DCIM/kopie.jpg", b"b"), ("DCIM/base.jpg", APP["base.apk"])):
            await self.shot(phone, path, raw)
        await self.call(phone, "POST", "/gone", json={"paths": ["DCIM/a.jpg", "DCIM/b.jpg", "DCIM/base.jpg"]})
        for days, left in ((29, 3), (31, 0)):
            async with self.session() as db:
                await db.execute(update(MdmMedia).where(MdmMedia.deleted_at.is_not(None)).values(deleted_at=datetime.utcnow() - timedelta(days=days)))
                await mediabackup.cleanup(db)
                await appbackup.cleanup(db)
                await db.commit()
            self.assertEqual((await self.media(device_id))["total"], left)
        self.assertEqual(self.files(), {sha(b"b"), *(sha(c) for c in APP.values())})
        await self.api("PUT", "/org", {"settings": {"mode": "company"}}, status=409)
        await self.api("DELETE", f"/devices/{device_id}/media")
        self.assertEqual(self.files(), {sha(c) for c in APP.values()})
        await self.shot(phone, CAT, b"katze")
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": (await self.api("GET", f"/devices/{device_id}"))["display_name"]})
        self.assertEqual(self.files(), set())


class WholeDevice(MediaCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app.mdm import export
        self.wait, export.FRESH_WAIT = export.FRESH_WAIT, 0
        self.temp = tempfile.TemporaryDirectory()
        self.zip = Path(self.temp.name) / "geraet.zip"

    async def asyncTearDown(self):
        from app.mdm import export
        export.FRESH_WAIT = self.wait
        self.temp.cleanup()
        await super().asyncTearDown()

    async def pack(self, device_id, media=True):
        from app.mdm import export
        from app.models import MdmDevice
        log = []
        async with self.session() as db:
            detail = await export.create(db, await db.get(MdmDevice, device_id), self.zip, media=media, log=log.append)
        return detail, log


class TestWholeDevice(WholeDevice):
    async def test_there_and_back(self):
        from app.mdm import export
        from app.models import MdmDevice
        phone, device_id = await self.mother()
        await phone.save(WA, APP, data=b"zip", permissions=["android.permission.CAMERA"])
        await self.shot(phone, CAT, b"katze")
        await self.shot(phone, "DCIM/weg.jpg", b"weg")
        await self.call(phone, "POST", "/gone", json={"paths": ["DCIM/weg.jpg"]})
        detail, log = await self.pack(device_id)
        self.assertEqual((detail["apps"], detail["media"], detail["lost"], detail["fresh"]), (1, 1, 0, False))
        self.assertNotIn("whatsapp", json.dumps([detail, log]).lower())           # Läufe sieht jeder Angemeldete
        with zipfile.ZipFile(self.zip) as archive:
            self.assertEqual(set(archive.namelist()), {"manifest.json", "geraet.json", f"bilder/{CAT}",
                                                       *(f"apps/{WA}/{n}" for n in (*APP, "dateien.zip"))})
            self.assertEqual(archive.read(f"bilder/{CAT}"), b"katze")
            self.assertNotIn("location", json.loads(archive.read("geraet.json"))["device"])

        # Server und Handy weg: neues Gerät, leere Ablage
        await self.api("DELETE", f"/devices/{device_id}", params={"confirm": (await self.api("GET", f"/devices/{device_id}"))["display_name"]})
        self.assertEqual(self.files(), set())
        fresh, new_id = await self.device(agent_version="1.5.0")
        for text in ("1 Apps, 1 Bilder", "0 Apps, 0 Bilder"):                     # zweimal schadet nicht
            async with self.session() as db:
                self.assertIn(text, await export.bring_back(db, await db.get(MdmDevice, new_id), self.zip))
        row = (await self.backups(new_id))[0]
        self.assertEqual((row["package"], row["complete"], row["files"]), (WA, True, 2))
        picture = (await self.media(new_id))["rows"][0]
        await self.api("POST", f"/devices/{new_id}/media/restore", {"ids": [picture["id"]]})
        self.assertEqual((await self.call(fresh, "GET", f"/{picture['id']}/file")).content, b"katze")

    async def test_damaged_and_foreign_files(self):
        from app.mdm import export
        from app.models import MdmDevice
        phone, device_id = await self.mother()
        part = {"size": 3, "sha256": sha(b"gut")}
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"format": export.FORMAT, "version": 1, "apps": [
                {"package": "../x", "apks": []}, {"package": "a.b", "apks": [{"name": "base.apk", **part}]}],
                "media": [{"path": "../../x", **part}, {"path": CAT, **part}]}))
            archive.writestr(f"bilder/{CAT}", b"bad")
        async with self.session() as db:
            self.assertIn("4 Einträge waren beschädigt", await export.bring_back(db, await db.get(MdmDevice, device_id), self.zip))
        self.assertEqual(self.files(), set())
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("x", "y")
        async with self.session() as db:
            with self.assertRaises(export.ExportError):
                await export.bring_back(db, await db.get(MdmDevice, device_id), self.zip)

    async def test_nothing_saved_is_no_success(self):
        from app.mdm import export
        _, device_id = await self.mother()
        with self.assertRaises(export.ExportError):
            await self.pack(device_id)

    async def test_company_phone_gives_facts_only(self):
        await self.ready(mode="company")
        _, device_id = await self.device(agent_version="1.5.0")
        detail, log = await self.pack(device_id)
        self.assertEqual((detail["apps"], detail["media"]), (0, 0))
        self.assertTrue(any("Family" in line for line in log))

    async def test_job_to_two_places(self):
        """Der ganze Weg: Auftrag anlegen, laufen lassen, an zwei Orten dieselbe verschlüsselte Datei, zurück auf den Server."""
        import asyncio
        from unittest import mock
        from sqlalchemy import update
        from app import backupjobs as bj
        from app.mdm import export
        from app.models import BackupTarget
        phone, device_id = await self.mother()
        await phone.save(WA, APP)
        await self.shot(phone, CAT, b"katze")
        async with self.session() as db:
            db.add_all([BackupTarget(name=n, kind="local", path=str(Path(self.temp.name) / n), enabled=True) for n in ("NAS", "Cloud")])
            await db.commit()
        head = {"Authorization": f"Bearer {self.tokens['chef']}"}
        body = {"name": "Handy", "kind": "mdm_device", "source": {"device_id": device_id}, "target_ids": [1, 2], "schedule": {"type": "manual"}}
        # „local“ ist für neue Aufträge gesperrt; hier steht es für einen echten Ort.
        async with self.session() as db:
            await db.execute(update(BackupTarget).values(kind="smb", host="nas", share="x"))
            await db.commit()
        self.assertEqual((await self.http.post("/api/backups/jobs", headers=head, json={**body, "encrypt": False})).status_code, 422)
        with mock.patch.object(bj.vault, "put", mock.AsyncMock(side_effect=AssertionError)), \
                mock.patch.object(bj, "default_key", mock.AsyncMock(return_value=None)):
            made = await self.http.post("/api/backups/jobs", headers=head, json=body)
        self.assertEqual(made.status_code, 201, made.text)
        job = made.json()
        self.assertEqual((job["source"], job["encrypt"]), ({"device_id": device_id, "media": True}, True))
        async with self.session() as db:
            await db.execute(update(BackupTarget).values(kind="local"))
            await db.commit()
        with mock.patch.object(bj, "passphrase_for", mock.AsyncMock(return_value="geheim")), \
                mock.patch.object(bj, "_usable", lambda target: target), \
                mock.patch.object(bj, "WORK_DIR", Path(self.temp.name) / "work"):
            run_id = await bj.start(job["id"], "chef")
            await asyncio.wait_for(bj._active[job["id"]], 30)
            state = await self.api("GET", f"/devices/{device_id}/jobs")
            self.assertEqual([r["status"] for r in state["runs"]], ["done", "done"], state["runs"])
            self.assertTrue(all(r["encrypted"] and r["file_name"].endswith(".zip.rimpbak") for r in state["runs"]))
            self.assertEqual({p["key"]: p["ok"] for p in state["parts"]}, {"device": True, "apps": True, "media": True, "data": False, "inside": False})
            await self.api("DELETE", f"/devices/{device_id}/media")
            out = await self.http.post(f"/api/backups/runs/{run_id}/to-device", headers=head, json={})
            self.assertEqual(out.status_code, 202, out.text)
            await asyncio.wait_for(asyncio.gather(*export._tasks), 30)
        self.assertEqual((await self.media(device_id))["total"], 1)
        self.assertEqual(list((Path(self.temp.name) / "work").iterdir()), [])
        self.assertIn("0 Apps, 1 Bilder", " ".join(e["message"] for e in (await self.api("GET", f"/devices/{device_id}/history"))["events"]))


if __name__ == "__main__":
    unittest.main()
