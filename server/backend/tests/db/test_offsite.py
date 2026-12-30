# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.30.23.00.00
# Beschreibung: RIMPERIO - Sicherungen der Handys an einem Backup-Ort statt auf dem Server: hinbringen, lesen, löschen, Platz
# ==============================================================================
import unittest
import zipfile
from collections import namedtuple
from pathlib import Path
from unittest import mock

from test_app_backup import APP, WA, sha
from test_media_backup import CAT, MediaCase, jpeg

GB = 1024 ** 3
Disk = namedtuple("Disk", "total used free")


class Place:
    """Ein Ort im Speicher, mit derselben Schnittstelle wie ``backupjobs.Store``."""
    cloud = None

    def __init__(self):
        self.files, self.broken = {}, ""

    def put(self, local, sub, name):
        if self.broken:
            raise RuntimeError(self.broken)
        self.files[sub, name] = Path(local).read_bytes()

    def get(self, sub, name, local):
        if self.broken:
            raise RuntimeError(self.broken)
        Path(local).write_bytes(self.files[sub, name])

    def delete(self, sub, name):
        if self.broken:
            raise RuntimeError(self.broken)
        self.files.pop((sub, name), None)


class TestOffsite(MediaCase):
    async def asyncSetUp(self):
        from app import backupjobs
        from app.mdm import offsite
        from app.models import BackupTarget
        await super().asyncSetUp()
        self.place = Place()
        for left in (offsite._states, offsite._stores, offsite._folders):
            left.clear()

        async def store_for(db, target):
            return self.place
        for patch in (mock.patch.object(backupjobs, "store_for", store_for), mock.patch.object(offsite, "PART", 1000), mock.patch.object(offsite, "CHUNK", 300)):
            patch.start()
            self.addCleanup(patch.stop)
        async with self.session() as db:
            db.add_all([BackupTarget(name="Meine Cloud", kind="onedrive"), BackupTarget(name="Fremd", kind="s3", tenant_id=self.tenant_id),
                        BackupTarget(name="Alt", kind="local")])
            await db.commit()

    async def work(self):
        from app.mdm import offsite
        async with self.session() as db:
            more = await offsite.run(db)
            await offsite._purge(db)
        return more

    async def retry(self):
        from app.mdm import offsite
        for state in offsite._states.values():
            state.retry = 0
        return await self.work()

    async def file(self, media_id, status=200):
        out = await self.http.get(f"/api/mdm/media/{media_id}/file", headers={"Authorization": f"Bearer {self.tokens['chef']}"})
        self.assertEqual(out.status_code, status, out.text[:300])
        return out

    async def test_only_a_fitting_place(self):
        await self.ready(mode="home")
        for wrong in (2, 3, 99):
            await self.api("PUT", "/org", {"settings": {"backup_target": wrong}}, status=400)
        await self.api("PUT", "/org", {"settings": {"backup_target": 1}})
        out = await self.http.delete("/api/backups/targets/1", headers={"Authorization": f"Bearer {self.tokens['chef']}"})
        self.assertEqual(out.status_code, 409, out.text)

    async def test_without_place_nothing_moves(self):
        phone, _ = await self.mother()
        await self.shot(phone, CAT, b"katze")
        await self.work()
        self.assertEqual((self.files(), self.place.files), ({sha(b"katze")}, {}))

    async def test_moves_and_comes_back(self):
        phone, device_id = await self.mother(backup_target=1)
        raw = jpeg() + b"x" * 5000
        await phone.save(WA, APP, data=b"zip1")
        await self.shot(phone, CAT, raw)
        await self.work()
        self.assertEqual(self.files(), set())
        self.assertGreater(len(self.place.files), 8)                # die Bilddatei liegt in mehreren Stücken
        self.assertFalse([n for (_, n), v in self.place.files.items() if sha(raw)[:8] in n or b"xxxx" in v])
        place = (await self.api("GET", "/backups"))["place"]
        self.assertEqual((place["name"], place["away"], place["waiting"], place["error"]), ("Meine Cloud", 4, 0, ""))
        # Für das Handy ist alles noch da: Nichts geht noch einmal hinaus.
        self.assertEqual((await phone.raw("GET", "/marks")).json(), {WA: "m1"})
        self.assertEqual((await self.call(phone, "GET", "/state")).json(), [[CAT, len(raw), 1000]])
        self.assertFalse((await self.shot(phone, "DCIM/kopie.jpg", raw))["missing"])
        # Zurück
        rows = await self.backups(device_id)
        self.assertTrue(rows[0]["complete"])
        got = await phone.raw("GET", f"/{rows[0]['id']}/files/{sha(APP['base.apk'])}")
        self.assertEqual(got.content, APP["base.apk"])
        page = await self.media(device_id, deleted=False)
        out = await self.file(page["rows"][0]["id"])
        self.assertEqual((out.content, out.headers["content-length"]), (raw, str(len(raw))))
        thumb = await self.http.get(f"/api/mdm/media/{page['rows'][0]['id']}/thumb", headers={"Authorization": f"Bearer {self.tokens['chef']}"})
        self.assertEqual(thumb.status_code, 200)
        self.assertEqual(self.files(), set())
        # Umstellen auf den Server: Was fort ist, bleibt dort und lesbar.
        await self.api("PUT", "/org", {"settings": {"backup_target": 0}})
        self.assertEqual((await self.file(page["rows"][0]["id"])).content, raw)
        # Löschen räumt auch dort auf, aber nur, was sonst niemand braucht.
        await self.api("DELETE", f"/devices/{device_id}/media")
        await self.work()
        self.assertTrue(self.place.files)
        await self.api("DELETE", f"/backups/{rows[0]['id']}")
        await self.work()
        self.assertEqual(self.place.files, {})

    async def test_damaged_and_swapped(self):
        phone, device_id = await self.mother(backup_target=1)
        await self.shot(phone, CAT, b"a" * 1500)
        await self.work()
        media_id = (await self.media(device_id, deleted=False))["rows"][0]["id"]
        one, two = sorted(self.place.files)
        good = dict(self.place.files)
        self.place.files[one], self.place.files[two] = good[two], good[one]
        await self.file(media_id, 502)
        self.place.files = {one: good[one][:-3], two: good[two]}
        await self.file(media_id, 502)
        self.place.files = good
        self.assertEqual((await self.file(media_id)).content, b"a" * 1500)

    async def test_broken_place_keeps_everything_here(self):
        phone, device_id = await self.mother(backup_target=1)
        self.place.broken = "der Speicher ist voll."
        await self.shot(phone, CAT, b"katze")
        await self.work()
        self.assertEqual(self.files(), {sha(b"katze")})
        self.assertIn("ist voll", (await self.api("GET", "/backups"))["place"]["error"])
        self.assertEqual((await self.file((await self.media(device_id, deleted=False))["rows"][0]["id"])).content, b"katze")
        with mock.patch("shutil.disk_usage", return_value=Disk(50 * GB, 0, int(1.3 * GB))):
            self.assertIn("nimmt gerade nichts an", (await self.shot(phone, "DCIM/b.jpg", b"b", status=507))["error"])
        self.place.broken = ""
        await self.retry()
        self.assertEqual((self.files(), len(self.place.files)), (set(), 1))
        # Nicht zu löschen heißt: später noch einmal.
        self.place.broken = "weg"
        await self.api("DELETE", f"/devices/{device_id}/media")
        with self.assertRaises(RuntimeError):
            await self.work()
        self.assertEqual(len(self.place.files), 1)
        self.place.broken = ""
        await self.work()
        self.assertEqual(self.place.files, {})

    async def test_little_space_is_enough(self):
        """Der Fall vom Handy: noch 1,3 GB frei. Auf dem Server allein geht nichts mehr, mit Ablageort schon."""
        phone, _ = await self.mother()
        with mock.patch("shutil.disk_usage", return_value=Disk(50 * GB, 0, int(1.3 * GB))):
            self.assertIn("zu wenig Speicher", (await self.shot(phone, CAT, b"katze", status=507))["error"])
            await self.api("PUT", "/org", {"settings": {"backup_target": 1}})
            await self.shot(phone, CAT, b"katze")
            await self.work()
        self.assertEqual((self.files(), len(self.place.files)), (set(), 1))

    async def test_upload_waits_for_room(self):
        from app.mdm import appbackup, offsite
        await self.ready(mode="home", backup_target=1)
        state = offsite._states[None] = offsite._State()
        with mock.patch("shutil.disk_usage", return_value=Disk(50 * GB, 0, GB // 2)):
            with self.assertRaises(appbackup.BackupError):          # nichts wartet, also wird auch nichts frei
                await offsite.room(None, 1000)
        state.waiting = GB
        pauses = []

        async def drain(_):                                         # was fortgeht, macht Platz
            pauses.append(state.waiting)
            state.waiting -= GB // 2
        disk = lambda _: Disk(50 * GB, 0, GB // 2 + GB - state.waiting)
        with mock.patch("shutil.disk_usage", side_effect=disk), mock.patch("asyncio.sleep", drain):
            await offsite.room(None, 1000)
        self.assertEqual(pauses, [GB, GB // 2])

    async def test_backlog_is_limited(self):
        """Ist das Handy schneller als der Ort, wartet es - die Platte füllt sich nicht mit seinen Dateien."""
        import asyncio
        from app.mdm import appbackup, offsite
        await self.ready(mode="home", backup_target=1)
        state = offsite._states[None] = offsite._State()
        roomy, tight = Disk(500 * GB, 0, 300 * GB), Disk(50 * GB, 0, 3 * GB)
        with mock.patch("shutil.disk_usage", return_value=roomy):
            await offsite.room(None, 4 * GB)                        # allein darf jede
            state.waiting = 2 * GB - 100
            await offsite.room(None, 100)
            state.error = "voll"
            with self.assertRaises(appbackup.BackupError):
                await offsite.room(None, 101)
            state.error, passed = "", []

            async def drain(_):
                passed.append(state.waiting)
                state.waiting -= GB
            with mock.patch("asyncio.sleep", drain):
                async with offsite.passing(None, GB):               # wartet, bis genug fort ist
                    self.assertEqual((len(passed), state.incoming), (1, GB))
            self.assertEqual((state.incoming, state.waiting), (0, 2 * GB - 100))
        state.waiting, state.incoming = 0, 200 * 1024 ** 2          # wenig frei: nur ein kleiner Stau
        with mock.patch("shutil.disk_usage", return_value=tight):
            self.assertEqual(offsite.limit(state), offsite.PIECE)
            self.assertTrue(offsite._jam(state, 100 * 1024 ** 2))
            self.assertFalse(offsite._jam(state, 10 * 1024 ** 2))
        with self.assertRaises(ValueError):                         # Abbruch: zählt nicht als wartend
            state.incoming = 0
            async with offsite.passing(None, 5):
                raise ValueError
        self.assertEqual((state.incoming, state.waiting), (0, 0))

    async def test_broken_place_does_not_fill_the_server(self):
        from app.mdm import offsite
        phone, _ = await self.mother(backup_target=1)
        self.place.broken = "der Speicher ist voll."
        await self.shot(phone, CAT, b"katze")
        self.assertEqual(offsite._states.get(None) and offsite._states[None].waiting or 0, 0)
        await self.work()
        state = offsite._states[None]
        with mock.patch("shutil.disk_usage", return_value=Disk(500 * GB, 0, 300 * GB)):
            await self.shot(phone, "DCIM/b.jpg", b"b")              # noch wartet wenig
            self.assertEqual(state.waiting, 6)
            state.waiting = 2 * GB
            self.assertIn("wartet schon genug", (await self.shot(phone, "DCIM/c.jpg", b"c", status=507))["error"])
        self.place.broken = ""
        await self.retry()
        self.assertEqual((self.files(), state.waiting), (set(), 0))

    async def test_whole_device_as_job(self):
        """Die zweite Kopie enthält auch, was nicht mehr hier liegt - und beim Packen zieht nichts um."""
        from app.mdm import export, offsite
        from app.models import MdmDevice
        phone, device_id = await self.mother(backup_target=1)
        await phone.save(WA, APP, data=b"zip1")
        await self.shot(phone, CAT, b"katze" * 500)
        await self.work()
        await self.shot(phone, "DCIM/neu.jpg", b"neu")
        target = Path(self.folder.name) / "alles.zip"
        with mock.patch.object(export, "_refresh", mock.AsyncMock(return_value=True)):
            async with self.session() as db:
                out = await export.create(db, await db.get(MdmDevice, device_id), target, media=True, log=lambda _: None)
        self.assertEqual((out["apps"], out["media"], out["lost"]), (1, 2, 0))
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(archive.read(f"bilder/{CAT}"), b"katze" * 500)
            self.assertEqual(archive.read("bilder/DCIM/neu.jpg"), b"neu")
        async with self.session() as db:
            self.place.broken = "weg"               # dann lieber gar keine Kopie als eine leere
            with self.assertRaises(export.ExportError), mock.patch.object(export, "_refresh", mock.AsyncMock(return_value=True)):
                await export.create(db, await db.get(MdmDevice, device_id), target, media=True, log=lambda _: None)
            self.place.broken = ""
        with offsite.hold():
            await self.work()
            self.assertEqual(self.files(), {sha(b"neu")})
        await self.work()
        self.assertEqual(self.files(), set())

    async def test_daily_cleanup(self):
        from datetime import datetime, timedelta
        from sqlalchemy import update
        from app.mdm import engine
        from app.models import MdmBlob
        phone, _ = await self.mother(backup_target=1)
        await self.shot(phone, CAT, b"katze")
        await self.work()
        async with self.session() as db:
            db.add(MdmBlob(name="f" * 64, target_id=1, folder="Handys/t0/2026-01", object="verwaist", size=1, parts=1))
            await db.execute(update(MdmBlob).values(created_at=datetime.utcnow() - timedelta(days=5)))
            await db.commit()
        self.place.files["Handys/t0/2026-01", "verwaist.0001"] = b"x"
        async with self.session() as db:
            await engine.cleanup(db)
        await self.work()
        self.assertEqual(len(self.place.files), 1)
        self.assertNotIn(("Handys/t0/2026-01", "verwaist.0001"), self.place.files)

    async def test_real_store(self):
        """Dasselbe über ``backupjobs.Store`` statt über den Ort im Speicher."""
        from app import backupjobs
        from app.models import BackupTarget
        folder = Path(self.folder.name) / "ort"
        self.place = backupjobs.Store(BackupTarget(name="Ordner", kind="local", path=str(folder), options={}), None)
        phone, device_id = await self.mother(backup_target=1)
        await self.shot(phone, CAT, b"katze" * 700)
        await self.work()
        self.assertEqual((self.files(), len([p for p in folder.rglob("*") if p.is_file()])), (set(), 4))
        self.assertEqual((await self.file((await self.media(device_id, deleted=False))["rows"][0]["id"])).content, b"katze" * 700)
        await self.api("DELETE", f"/devices/{device_id}/media")
        await self.work()
        self.assertEqual([p for p in folder.rglob("*") if p.is_file()], [])

    async def test_loop(self):
        import asyncio
        from app.mdm import offsite
        phone, _ = await self.mother(backup_target=1)
        await self.shot(phone, CAT, b"katze")
        task = asyncio.create_task(offsite.loop())
        try:
            for _ in range(100):
                if not self.files():
                    break
                await asyncio.sleep(0.05)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual((self.files(), len(self.place.files)), (set(), 1))

    async def test_personal_data(self):
        from app.mdm import databackup
        from app.models import MdmDevice, MdmOrg
        from sqlalchemy import select
        phone, device_id = await self.mother(backup_target=1, backup_data=["settings"])

        async def once(raw):
            yield raw
        raw = b'{"values": {"a": 1}}' * 100
        async with self.session() as db:
            device, org = await db.get(MdmDevice, device_id), (await db.execute(select(MdmOrg))).scalars().first()
            await databackup.keep(db, device, org, "settings", once(raw), sha256=sha(raw), size=len(raw), count=1)
        self.assertEqual(len(self.files()), 1)
        await self.work()
        self.assertEqual(self.files(), set())
        async with self.session() as db:
            device, org = await db.get(MdmDevice, device_id), (await db.execute(select(MdmOrg))).scalars().first()
            row = (await databackup.newest(db, device))["settings"]
            found, secret = await databackup.content(db, row, device, org)
            self.assertEqual(b"".join(databackup.read(found, secret)), raw)


if __name__ == "__main__":
    unittest.main()
