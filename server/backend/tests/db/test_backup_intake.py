# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.00.00
# Beschreibung: RIMPERIO - Sicherungen annehmen: .rimpbak und ZIP, nie Klartext unter /backups
# ==============================================================================
import asyncio
import io
import json
import os
import stat
import struct
import zipfile
from pathlib import Path
from unittest import mock

import base
from base import MdmCase

OLD_KEY = "Schluessel-des-alten-Servers-0123456789"
MARK = "Marke-im-Klartext"


class IntakeCase(MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import backup, backupjobs
        self.dir = Path(self.folder.name) / "backups"
        self.dir.mkdir()
        self.work = Path(self.folder.name) / "work"
        for target, name, value in ((backup, "BACKUP_DIR", self.dir), (backupjobs, "WORK_DIR", self.work)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.head = {"Authorization": f"Bearer {self.tokens['chef']}"}

    async def upload(self, raw, name="sicherung.zip.rimpbak", password="", status=200):
        r = await self.http.post("/api/backup/upload", headers=self.head, files={"file": (name, raw)},
                                 data={"passphrase": password} if password else {})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def listed(self):
        r = await self.http.get("/api/backup", headers=self.head)
        return r.json()["backups"]

    async def restore(self, name, password="", status=200):
        r = await self.http.post("/api/backup/restore", headers=self.head,
                                 json={"name": name, "passphrase": password, "confirm": "RESTORE", "backup": {"create": False}})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def mark(self, value=MARK):
        """Ein Wert in den Einstellungen, an dem man Klartext und Zurückspielen erkennt."""
        from sqlalchemy import select
        from app.models import Setting
        async with self.session() as db:
            row = (await db.execute(select(Setting).where(Setting.key == "marke"))).scalar_one_or_none()
            if row:
                row.value = {"v": value}
            else:
                db.add(Setting(key="marke", value={"v": value}))
            await db.commit()

    async def marked(self):
        from sqlalchemy import select
        from app.models import Setting
        async with self.session() as db:
            return (await db.execute(select(Setting.value).where(Setting.key == "marke"))).scalar_one()["v"]

    async def open_zip(self):
        """Das Innere einer .rimpbak: RIMPERIO-Sicherung mit offenem payload.zip."""
        from app import backup
        await self.mark()
        async with self.session() as db:
            made = await backup.create_backup(db, scopes=["settings"], outer_encrypted=True)
        path = self.dir / made["name"]
        raw = path.read_bytes()
        path.unlink()
        return raw

    def rimpbak(self, plain, key=OLD_KEY, content="rimperio-backup", job="Server täglich"):
        from app.backupjobs import Encryptor
        out = io.BytesIO()
        enc = Encryptor(out, key, {"content": content, "job": job, "name": "x"})
        enc.write(plain)
        enc.close()
        return out.getvalue()

    def assertSealed(self, count=1):
        """Nirgends unter /backups ein offener Inhalt und keine Zwischendatei."""
        files = [p for p in self.dir.rglob("*") if p.is_file()]
        self.assertEqual(len(files), count, files)
        for path in files:
            with zipfile.ZipFile(path) as z:
                self.assertEqual(sorted(z.namelist()), ["manifest.json", "payload.bin"], path)
        self.assertEqual(list(self.work.iterdir()) if self.work.exists() else [], [])


class TestUpload(IntakeCase):
    async def test_other_server_with_its_key(self):
        """Neuer Server, anderer Schlüssel: geht mit dem alten, danach mit dem eigenen versiegelt."""
        raw = self.rimpbak(await self.open_zip())
        self.assertIn("anderen Schlüssel", (await self.upload(raw, status=409))["detail"])
        self.assertSealed(0)
        out = await self.upload(raw, password=OLD_KEY)
        self.assertEqual((out["encrypted"], out["key_hint"], out["open"]), (True, "backup_key", False))
        self.assertSealed()
        await self.mark("inzwischen geändert")
        await self.restore(out["name"])
        self.assertEqual(await self.marked(), MARK)

    async def test_own_key_without_asking(self):
        from app import backup
        async with self.session() as db:
            key = await backup.server_key(db, create=True)
        await self.upload(self.rimpbak(await self.open_zip(), key=key), name="ohne-endung")
        self.assertSealed()

    async def test_wrong_password(self):
        raw = self.rimpbak(await self.open_zip())
        self.assertIn("passt nicht", (await self.upload(raw, password="falsch-falsch", status=409))["detail"])
        self.assertSealed(0)

    async def test_foreign_backups(self):
        for content, label in (("fritzbox-export", "FRITZ!Box"), ("tar.gz", "Ordner auf einem Rechner"),
                               ("synology-dss", "NAS"), ("vma.zst", "Proxmox")):
            with self.subTest(content):
                detail = (await self.upload(self.rimpbak(b"x" * 100, content=content, job="Büro"), status=400))["detail"]
                self.assertIn("„Büro“", detail)
                self.assertIn(label, detail)
                self.assertIn("kein RIMPERIO-Backup", detail)
        self.assertSealed(0)

    async def test_damaged(self):
        plain = await self.open_zip()
        raw = self.rimpbak(plain + b"\0" * 3 * 2**20)
        flipped = bytearray(raw)
        flipped[-100] ^= 1
        head = len(b"RIMPBAK1")
        cases = {"abgeschnitten": raw[:-50], "nur Kopf": raw[:200], "verändert": bytes(flipped), "angehängt": raw + b"x",
                 "Kopf riesig": raw[:head] + struct.pack(">I", 2**31) + raw[head + 4:],
                 "Kopf kaputt": b"RIMPBAK1" + struct.pack(">I", 2) + b"{]", "Runden": self.rounds(raw, 2**40)}
        for name, data in cases.items():
            with self.subTest(name):
                await self.upload(data, password=OLD_KEY, status=400)
        # Schon der erste Block: nicht von einem falschen Passwort zu unterscheiden.
        await self.upload(raw[:2000], password=OLD_KEY, status=409)
        for data in (b"", b"Hallo", b"PK\x03\x04kaputt", plain[:-30]):
            await self.upload(data, name="x.zip", status=400)
        self.assertSealed(0)

    def rounds(self, raw, value):
        (n,) = struct.unpack(">I", raw[8:12])
        head = json.dumps({**json.loads(raw[12:12 + n]), "iter": value}).encode()
        return raw[:8] + struct.pack(">I", len(head)) + head + raw[12 + n:]

    async def test_old_open_zip(self):
        plain = await self.open_zip()
        self.assertIn("payload.zip", zipfile.ZipFile(io.BytesIO(plain)).namelist())
        out = await self.upload(plain, name="alt.zip")
        self.assertSealed()
        await self.mark("anders")
        await self.restore(out["name"])
        self.assertEqual(await self.marked(), MARK)

    async def test_open_zip_with_wrong_checksum(self):
        src = zipfile.ZipFile(io.BytesIO(await self.open_zip()))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", json.dumps({**json.loads(src.read("manifest.json")), "payload_sha256": "0" * 64}))
            z.writestr("payload.zip", src.read("payload.zip"))
        self.assertIn("Prüfsumme", (await self.upload(out.getvalue(), status=400))["detail"])
        self.assertSealed(0)

    async def test_own_password_stays(self):
        from app import backup
        await self.mark()
        async with self.session() as db:
            made = await backup.create_backup(db, scopes=["settings"], passphrase="eigenes-passwort")
        raw = (self.dir / made["name"]).read_bytes()
        (self.dir / made["name"]).unlink()
        out = await self.upload(raw, name="eigen.zip")
        self.assertEqual((self.dir / out["name"]).read_bytes(), raw)
        self.assertIn("Passwort erforderlich", (await self.restore(out["name"], status=400))["detail"])
        await self.restore(out["name"], password="eigenes-passwort")

    async def test_server_key_of_another_server(self):
        """ZIP eines Auftrags ohne „Verschlüsseln“: Hinweis backup_key, aber der des alten Servers."""
        from app import backup
        await self.mark()
        async with self.session() as db:
            await backup.server_key(db, create=True)
            made = await backup.create_backup(db, scopes=["settings"], passphrase=OLD_KEY, key_hint="backup_key")
        self.assertIn("dieses Servers passt nicht", (await self.restore(made["name"], status=400))["detail"])
        await self.restore(made["name"], password=OLD_KEY)

    async def test_twice_gets_its_own_name(self):
        plain = await self.open_zip()
        first, second = await self.upload(plain), await self.upload(plain)
        self.assertNotEqual(first["name"], second["name"])
        self.assertEqual({b["name"] for b in await self.listed()}, {first["name"], second["name"]})
        self.assertEqual((await self.http.delete(f"/api/backup/{second['name']}", headers=self.head)).status_code, 200)
        self.assertEqual([b["name"] for b in await self.listed()], [first["name"]])

    async def test_size_limit_counts_the_content_too(self):
        from app import backupintake
        bomb = io.BytesIO()
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", "{}")
            z.writestr("payload.zip", b"\0" * 5 * 2**20)
        big = self.rimpbak(b"\0" * 2 * 2**20)
        async with self.session() as db:
            for data, limit in ((big, 2**20), (bomb.getvalue(), 2**20)):
                with self.assertRaises(backupintake.TooLarge):
                    await backupintake.take(db, io.BytesIO(data), passphrase=OLD_KEY, limit=limit)
        self.assertSealed(0)

    async def test_plaintext_is_private_and_short_lived(self):
        from app import backupintake
        raw, seen = self.rimpbak(await self.open_zip()), []
        real = backupintake._store_zip

        def spy(src, key, limit):
            seen.extend((p.name, stat.S_IMODE(p.stat().st_mode)) for p in self.dir.iterdir())
            return real(src, key, limit)

        old = os.umask(0)
        self.addCleanup(os.umask, old)
        with mock.patch.object(backupintake, "_store_zip", spy):
            await self.upload(raw, password=OLD_KEY)
        self.assertEqual([m for _, m in seen], [0o600])
        self.assertSealed()
        # Rest eines abgebrochenen Laufs: der nächste Start räumt ihn weg, Sicherungen bleiben.
        (self.dir / f"{backupintake.TEMP_PREFIX}rest").write_text(MARK)
        self.assertEqual(backupintake.clean_temp(), 1)
        self.assertSealed()

    async def test_only_admins(self):
        for user, status in (("gast", 403), ("kunde", 403)):
            r = await self.http.post("/api/backup/upload", files={"file": ("x", b"x")},
                                     headers={"Authorization": f"Bearer {self.tokens[user]}"})
            self.assertEqual(r.status_code, status, user)


class TestSeal(IntakeCase):
    async def test_old_open_backup(self):
        """Altbestand: in der Liste kenntlich, auf Knopfdruck versiegelt, sonst unberührt."""
        name = "rimperio-backup-20250101-120000.zip"
        (self.dir / name).write_bytes(await self.open_zip())
        self.assertEqual([(b["name"], b["open"]) for b in await self.listed()], [(name, True)])
        r = await self.http.post(f"/api/backup/{name}/seal", headers=self.head)
        self.assertEqual((r.status_code, r.json()["open"], r.json()["name"]), (200, False, name), r.text)
        self.assertSealed()
        await self.mark("anders")
        await self.restore(name)
        self.assertEqual(await self.marked(), MARK)
        self.assertEqual((await self.http.post(f"/api/backup/{name}/seal", headers=self.head)).status_code, 400)
        self.assertEqual((await self.http.post("/api/backup/rimperio-backup-20250101-120001.zip/seal",
                                               headers=self.head)).status_code, 404)

    async def test_sealed_like_encrypt_bytes(self):
        """Stückweise versiegelt, am Stück geöffnet: dasselbe Format wie bisher, auch über mehrere Blöcke."""
        from app import backup, backupintake
        payload = os.urandom(3 * 2**20 + 17)
        src = io.BytesIO()
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("manifest.json", json.dumps({"scopes": []}))
            z.writestr("payload.zip", payload)
        async with self.session() as db:
            out = await backupintake.take(db, src)
            key = await backup.server_key(db)
        with zipfile.ZipFile(self.dir / out["name"]) as z:
            sealed = z.read("payload.bin")
        self.assertEqual(backup.decrypt_bytes(sealed, key, out["encryption"]), payload)
        self.assertEqual(out["payload_bytes"], len(sealed))


class TestInbox(IntakeCase):
    """Vom Assistenten des ISO gefunden (restore_find.py), noch verschlossen."""

    async def put(self, name, raw):
        inbox = self.dir / "eingang"
        inbox.mkdir(exist_ok=True)
        (inbox / name).write_bytes(raw)

    async def overview(self):
        return (await self.http.get("/api/backup/overview", headers=self.head)).json()

    async def take(self, name, password="", status=200):
        r = await self.http.post(f"/api/backup/waiting/{name}/take", headers=self.head, json={"passphrase": password})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def test_find_then_open_with_the_old_key(self):
        """Der ganze Weg ab ISO: finden, listen, mit dem alten Schlüssel öffnen, zurückspielen."""
        import subprocess
        import sys
        usb = Path(self.folder.name) / "usb/rimperio/0001-Server"
        usb.mkdir(parents=True)
        raw = self.rimpbak(await self.open_zip())
        for i in range(1, 4):
            size = len(raw) // 3 + 1
            (usb / f"Server.zip.rimpbak.part00{i}").write_bytes(raw[(i - 1) * size:i * size])
        script = Path(__file__).parents[4] / "server/iso/appliance/restore_find.py"
        found = subprocess.run([sys.executable, "-I", str(script), str(self.dir), str(usb.parents[1])], capture_output=True,
                               text=True, env={**os.environ, "RIMPERIO_RESTORE_RESERVE": "0"})
        self.assertEqual(found.returncode, 0, found.stdout + found.stderr)
        view = await self.overview()
        self.assertEqual(view["backups"], [])
        self.assertEqual([(w["name"], w["job"], w["locked"], w["error"]) for w in view["waiting"]],
                         [("Server.zip.rimpbak", "Server täglich", True, None)])
        self.assertEqual(view["storage"]["backup_bytes"], len(raw))
        self.assertIn("anderen Schlüssel", (await self.take("Server.zip.rimpbak", status=409))["detail"])
        self.assertEqual(len((await self.overview())["waiting"]), 1)
        out = await self.take("Server.zip.rimpbak", OLD_KEY)
        self.assertSealed()                                         # der Eingang ist leer
        await self.mark("anders")
        await self.restore(out["name"])
        self.assertEqual(await self.marked(), MARK)

    async def test_names_from_outside(self):
        (self.dir / "geheim.txt").write_text(MARK)
        await self.put("x.zip.rimpbak", b"kaputt")
        (self.dir / "eingang/link").symlink_to(self.dir / "geheim.txt")
        for name in ("..%2Fgeheim.txt", "link", ".annahme", "gibtsnicht"):
            await self.take(name, status=404)
            r = await self.http.delete(f"/api/backup/waiting/{name}", headers=self.head)
            self.assertEqual(r.status_code, 404, name)
        self.assertTrue((self.dir / "geheim.txt").exists())
        (item,) = (await self.overview())["waiting"]
        self.assertIn("Nicht lesbar", item["error"])
        self.assertEqual((await self.http.delete("/api/backup/waiting/x.zip.rimpbak", headers=self.head)).status_code, 200)
        self.assertEqual((await self.overview())["waiting"], [])
        r = await self.http.post("/api/backup/waiting/x/take", json={}, headers={"Authorization": f"Bearer {self.tokens['gast']}"})
        self.assertEqual(r.status_code, 403)

    async def test_open_ones_do_not_wait(self):
        """Offener Inhalt braucht keinen Schlüssel: spätestens nach einem Tag versiegelt."""
        from app import backupintake
        await self.put("alt.zip", await self.open_zip())
        await self.put("zu.zip.rimpbak", self.rimpbak(b"x"))
        async with self.session() as db:
            self.assertEqual(await backupintake.seal_waiting(db), 1)
        self.assertEqual([w["name"] for w in (await self.overview())["waiting"]], ["zu.zip.rimpbak"])
        (self.dir / "eingang/zu.zip.rimpbak").unlink()
        self.assertSealed()


class TestJob(IntakeCase):
    async def run_job(self, encrypt=True):
        from app import backupjobs as bj
        from app.models import BackupJob, BackupTarget
        await self.mark()
        async with self.session() as db:
            target = BackupTarget(name="Ort", kind="local", path=str(Path(self.folder.name) / "ort"), enabled=True)
            db.add(target)
            await db.flush()
            job = BackupJob(name="Server täglich", kind="rimperio", source={"scopes": ["settings"]}, target_id=target.id,
                            target_ids=[target.id], encrypt=encrypt, schedule={"type": "manual"}, enabled=True)
            db.add(job)
            await db.commit()
            job_id = job.id
        p = mock.patch.object(bj, "_usable", lambda t: t)
        p.start()
        self.addCleanup(p.stop)
        run_id = await bj.start(job_id, "chef")
        await asyncio.wait_for(bj._active[job_id], 30)
        return run_id

    async def test_prepare_restore_leaves_no_plaintext(self):
        """*Zurückspielen …* im Verlauf: bis 0.89 lag danach payload.zip offen in /backups."""
        for encrypt in (True, False):
            with self.subTest(encrypt=encrypt):
                run_id = await self.run_job(encrypt)
                r = await self.http.post(f"/api/backups/runs/{run_id}/to-restore", headers=self.head)
                self.assertEqual(r.status_code, 200, r.text)
                self.assertSealed()
                await self.mark("anders")
                await self.restore(r.json()["name"])
                self.assertEqual(await self.marked(), MARK)
                for path in self.dir.iterdir():
                    path.unlink()

    async def test_scheduled_file_to_the_browser(self):
        """Datei vom Ort nehmen und hochladen: kein Umweg mehr über rimperio-decrypt.py."""
        await self.run_job()
        (path,) = (Path(self.folder.name) / "ort").rglob("*.zip.rimpbak")
        await self.upload(path.read_bytes(), name=path.name)
        self.assertSealed()

    async def test_after_moving_the_first_key_still_opens(self):
        """Nach dem Zurückspielen gilt der Schlüssel des alten Servers - was vorher entstand, braucht den ersten."""
        from app import backup
        with mock.patch.dict(os.environ, {"RIMPERIO_BACKUP_KEY_INITIAL": "Schluessel-der-Installation-01"}):
            await self.mark("vorher")
            async with self.session() as db:
                made = await backup.create_backup(db, scopes=["settings"])
            with mock.patch.object(backup, "server_key", mock.AsyncMock(return_value=OLD_KEY)):
                await self.mark("anders")
                await self.restore(made["name"])
        self.assertEqual(await self.marked(), "vorher")


if __name__ == "__main__":
    base.unittest.main()
