# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.23.10.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Wiederherstellungsschluessel ablegen
#               (app/recoveryshares.py: openssl-Format, Backup-Ort, GitHub,
#               rclone) und Entsperr-Seite bei versiegeltem OpenBao
#               (app/sealed.py) - ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import base64
import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from app import hostd, recoveryshares as rs, sealed

SHARE = base64.b64encode(bytes(range(33))).decode()
SID = hashlib.sha256(bytes(range(33))).hexdigest()[:8]
META = {"server": "rimperio.example", "scheme": "2 von 3", "threshold": 2}


class Format(unittest.TestCase):
    def test_share_id_matches_hostd(self):
        grouped = " ".join(SHARE[i:i + 4] for i in range(0, len(SHARE), 4))
        self.assertEqual(rs.share_id(grouped), SID)
        self.assertEqual(rs.share_id(SHARE.replace("A", "A-", 1)), SID)
        for bad in ("kein teil", base64.b64encode(b"zu kurz").decode()):
            with self.assertRaises(rs.ShareError):
                rs.share_id(bad)

    def test_text_names_everything_needed(self):
        name, data = rs.payload(SHARE, SID, META)
        text = data.decode()
        self.assertEqual(name, f"rimperio.example-openbao-teil-{SID}.txt")
        self.assertIn(SID, text)
        self.assertIn("bao-unseal", text)
        self.assertEqual(rs.normalize(text.split("\n\n")[1]), SHARE)

    def test_encrypt_roundtrip_and_wrong_passphrase(self):
        name, blob = rs.payload(SHARE, SID, META, "richtig-langes-passwort")
        self.assertTrue(name.endswith(".txt.enc"))
        self.assertNotIn(SHARE[:12].encode(), blob)
        self.assertIn(SHARE[:4], rs.decrypt(blob, "richtig-langes-passwort"))
        with self.assertRaises(Exception):
            rs.decrypt(blob, "falsches-passwort-xx")
        with self.assertRaises(rs.ShareError):
            rs.encrypt("x", "kurz")

    @unittest.skipUnless(shutil.which("openssl"), "openssl fehlt")
    def test_openssl_decrypts_it(self):
        _, blob = rs.payload(SHARE, SID, META, "richtig-langes-passwort")
        out = subprocess.run(["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-md", "sha256",
                              "-a", "-pass", "pass:richtig-langes-passwort"], input=blob, capture_output=True, check=True)
        self.assertIn(SID, out.stdout.decode())

    def test_rclone_config_denylist(self):
        for bad in ("[x]\ntype = local\n", "[x]\ntype = sftp\nssh = sh -c 'id'\n",
                    "[x]\ntype = s3\npassword_command = cat /etc/passwd\n", "[x]\ntype = alias\nremote = /\n"):
            with self.assertRaises(rs.ShareError):
                rs.check_rclone_config(bad)
        rs.check_rclone_config("[box]\ntype = webdav\nurl = https://dav.example\nuser = a\npass = b\n")


class FakeStore:
    def __init__(self, root: Path, corrupt: bool = False):
        self.root, self.corrupt = root, corrupt

    def put(self, local, sub, name):
        (self.root / sub).mkdir(parents=True, exist_ok=True)
        data = Path(local).read_bytes()
        (self.root / sub / name).write_bytes(data + (b"x" if self.corrupt else b""))

    def get(self, sub, name, local):
        shutil.copy(self.root / sub / name, local)

    def describe(self, sub, name):
        return f"NAS › {sub}/{name}"


class Target:
    def __init__(self, kind="smb", enabled=True):
        self.kind, self.enabled, self.name = kind, enabled, "NAS"


class FakeDB:
    def __init__(self, target):
        self.target = target

    async def get(self, model, tid):
        return self.target


class Places(unittest.IsolatedAsyncioTestCase):
    async def test_backup_target_written_and_read_back(self):
        from app import backupjobs
        with tempfile.TemporaryDirectory() as d:
            store = FakeStore(Path(d))
            with mock.patch.object(backupjobs, "store_for", mock.AsyncMock(return_value=store)):
                place = await rs.to_target(FakeDB(Target()), 1, SHARE, SID, META)
                self.assertIn(f"rimperio-recovery/rimperio.example-openbao-teil-{SID}.txt", place)
                self.assertTrue((Path(d) / "rimperio-recovery" / f"rimperio.example-openbao-teil-{SID}.txt").exists())
                store.corrupt = True
                with self.assertRaises(rs.ShareError):
                    await rs.to_target(FakeDB(Target()), 1, SHARE, SID, META)

    async def test_backup_target_not_on_server_itself(self):
        with self.assertRaises(rs.ShareError):
            await rs.to_target(FakeDB(Target(kind="local")), 1, SHARE, SID, META)
        with self.assertRaises(rs.ShareError):
            await rs.to_target(FakeDB(None), 1, SHARE, SID, META)

    async def test_github_private_encrypted_read_back(self):
        files = {}
        seen = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen.append((req.method, req.url.path, req.headers.get("authorization")))
            if req.url.path == "/repos/me/safe":
                return httpx.Response(200, json={"private": True, "permissions": {"push": True}})
            if req.url.path == "/repos/me/open":
                return httpx.Response(200, json={"private": False, "permissions": {"push": True}})
            path = req.url.path.split("/contents/", 1)[1]
            if req.method == "PUT":
                files[path] = base64.b64decode(json.loads(req.content)["content"])
                return httpx.Response(201, json={})
            if path not in files:
                return httpx.Response(404, json={})
            if req.headers.get("accept") == "application/vnd.github.raw":
                return httpx.Response(200, content=files[path])
            return httpx.Response(200, json={"sha": "abc"})

        t = httpx.MockTransport(handler)
        place = await rs.to_github("me/safe", "ghp_x", SHARE, SID, META, "richtig-langes-passwort", transport=t)
        self.assertIn("verschlüsselt", place)
        blob = next(iter(files.values()))
        self.assertNotIn(SHARE[:12].encode(), blob)
        self.assertIn(SID, rs.decrypt(blob, "richtig-langes-passwort"))
        self.assertEqual(seen[0][2], "Bearer ghp_x")
        with self.assertRaises(rs.ShareError) as cm:
            await rs.to_github("me/open", "ghp_x", SHARE, SID, META, "richtig-langes-passwort", transport=t)
        self.assertIn("öffentlich", str(cm.exception))
        with self.assertRaises(rs.ShareError):
            await rs.to_github("me/safe", "ghp_x", SHARE, SID, META, "", transport=t)
        with self.assertRaises(rs.ShareError):
            await rs.to_github("nur-ein-name", "ghp_x", SHARE, SID, META, "richtig-langes-passwort", transport=t)

    async def test_rclone_copy_and_cat_with_fake(self):
        with tempfile.TemporaryDirectory() as d:
            remote = Path(d) / "remote"
            fake = Path(d) / "rclone"
            # copyto <quelle> <remote:pfad> | cat <remote:pfad>; Konfiguration muss 0600 sein.
            fake.write_text(f"""#!/bin/sh
conf="$2"; shift 2
[ "$(stat -c %a "$conf")" = 600 ] || {{ echo "conf nicht 0600" >&2; exit 3; }}
case "$1" in
  copyto) p="{remote}/${{3#*:}}"; mkdir -p "$(dirname "$p")"; cp "$2" "$p";;
  cat) cat "{remote}/${{2#*:}}";;
  *) exit 2;;
esac
""")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            with mock.patch.object(rs, "RCLONE_BIN", str(fake)):
                place = await rs.to_rclone("[box]\ntype = webdav\n", "box:tresor", SHARE, SID, META)
                self.assertEqual(place, f"rclone › box:tresor/rimperio.example-openbao-teil-{SID}.txt")
                self.assertTrue((remote / "tresor" / f"rimperio.example-openbao-teil-{SID}.txt").exists())
                with self.assertRaises(rs.ShareError):
                    await rs.to_rclone("[box]\ntype = webdav\n", "kein ziel", SHARE, SID, META)
            with mock.patch.object(rs, "RCLONE_BIN", str(Path(d) / "fehlt")):
                with self.assertRaises(rs.ShareError):
                    await rs.to_rclone("[box]\ntype = webdav\n", "box:x", SHARE, SID, META)


class PlaceRoute(unittest.IsolatedAsyncioTestCase):
    class Req:
        headers = {"host": "rimperio.example"}

    class Admin:
        username = "admin"

    async def _call(self, ids, **body):
        from app.routes import vault as v
        calls = []

        async def call(action, timeout=None, **kw):
            calls.append((action, kw))
            if action == "bao.status":
                return {"recovery": {"configured": True, "scheme": "2of3", "threshold": 2, "ids": ids}}
            return {"configured": True, "stored": {kw["id"]: kw["place"]}}

        with mock.patch.object(v.hostd, "call", call), mock.patch.object(v.journal, "fire") as fire:
            out = await v.openbao_recovery_place.__wrapped__(request=self.Req(), data=v.BaoPlaceIn(share=SHARE, **body),
                                                             db=None, user=self.Admin())
        return out, calls, fire

    async def test_manual_place_is_marked_without_share(self):
        out, calls, fire = await self._call([SID], kind="manual", place="Ausdruck im Tresor Büro")
        self.assertEqual(out["place"], "selbst: Ausdruck im Tresor Büro")
        self.assertEqual(calls[-1], ("bao.recovery.mark", {"id": SID, "place": "selbst: Ausdruck im Tresor Büro"}))
        self.assertNotIn(SHARE, str(calls) + str(fire.call_args))

    async def test_foreign_share_refused_before_upload(self):
        from fastapi import HTTPException
        with mock.patch.object(rs, "to_github", mock.AsyncMock()) as gh:
            with self.assertRaises(HTTPException) as cm:
                await self._call(["00000000"], kind="github", repo="me/safe", token="t", passphrase="x" * 12)
        self.assertEqual(cm.exception.status_code, 422)
        gh.assert_not_called()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SealedPage(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        sealed._tries.clear()
        sealed._state["unsealed"] = False
        sealed.wake = asyncio.Event()
        self.port = _free_port()
        self._p = [mock.patch.object(sealed, "PORT", self.port), mock.patch.object(sealed, "HOST", "127.0.0.1")]
        for p in self._p:
            p.start()

    async def asyncTearDown(self):
        await sealed.stop()
        for p in self._p:
            p.stop()

    async def test_serves_only_unseal_then_frees_port(self):
        calls = []

        async def call(action, timeout=None, **kw):
            calls.append((action, kw))
            if action == "bao.status":
                return {"sealed": True, "recovery": {"configured": True, "threshold": 2}}
            if action == "bao.unseal":
                if len(kw["keys"]) < 2:
                    raise hostd.HostdError("es braucht 2 Teile, angegeben: 1")
                return {"sealed": False, "rebound": True}
            raise AssertionError(action)

        with mock.patch.object(sealed.hostd, "call", call):
            await sealed.start()
            self.assertTrue(sealed.running())
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}") as c:
                self.assertEqual((await c.get("/api/health")).status_code, 503)
                st = (await c.get("/api/sealed")).json()
                self.assertEqual((st["sealed"], st["threshold"]), (True, 2))
                self.assertEqual((await c.post("/api/auth/login", json={})).status_code, 503)
                r = await c.post("/api/sealed/unseal", json={"keys": ["a" * 44]})
                self.assertEqual(r.status_code, 422)
                self.assertIn("braucht 2", r.json()["detail"])
                self.assertFalse(sealed.wake.is_set())
                r = await c.post("/api/sealed/unseal", json={"keys": [" a" * 22, "b" * 44]})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertTrue(r.json()["rebound"])
                self.assertTrue(sealed.wake.is_set())
                self.assertEqual((await c.post("/api/sealed/unseal", json={"keys": "x"})).status_code, 422)
        self.assertEqual([a for a, _ in calls].count("bao.unseal"), 2)
        await sealed.stop()
        self.assertFalse(sealed.running())
        with socket.socket() as s:                                  # Port wieder frei
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))

    async def test_rate_limit(self):
        with mock.patch.object(sealed.hostd, "call", mock.AsyncMock(side_effect=hostd.HostdError("nein"))):
            await sealed.start()
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}") as c:
                codes = [(await c.post("/api/sealed/unseal", json={"keys": ["a" * 44]})).status_code for _ in range(12)]
        self.assertEqual(codes[:10], [422] * 10)
        self.assertEqual(codes[10:], [429, 429])

    async def test_prepare_starts_page_when_host_cannot_unseal(self):
        from app import bao, dbcreds
        err = bao.BaoError("Host-Helfer: Entsperr-Teile nicht lesbar - mit dem Wiederherstellungsschlüssel entsperren")
        attempts = {"n": 0}

        async def load_jwt():
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise err
            sealed.wake.set()       # wie nach dem Entsperren

        start, stop = mock.AsyncMock(), mock.AsyncMock()
        with mock.patch.object(dbcreds, "active", return_value=True), \
                mock.patch.object(dbcreds, "_load_jwt", load_jwt), \
                mock.patch.object(dbcreds, "_issue", mock.AsyncMock(return_value={"user": "u", "until": 0})), \
                mock.patch.object(dbcreds, "_set_backend"), \
                mock.patch.object(sealed, "start", start), mock.patch.object(sealed, "stop", stop):
            await asyncio.wait_for(dbcreds.prepare(), timeout=10)
        start.assert_awaited_once()
        stop.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
