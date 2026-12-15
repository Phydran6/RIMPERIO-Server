# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Backup-Ort STRATO HiDrive / WebDAV, Ablage in
#               Teilen (parallel, fortsetzbar) und Uebertragungsfenster
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import hashlib
import http.server
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import backupjobs as bj


def target(kind="hidrive", **kw):
    base = dict(id=1, name="HiDrive", kind=kind, host="", port=None, share="", path="rimperio", options={},
                enabled=True, secret_id=None, last_ok_at=None, last_error=None, nas_id=None,
                free_bytes=None)
    base.update(kw)
    return SimpleNamespace(**base)


# =============================================================================
# Kleiner WebDAV-Server (PUT, GET, DELETE, MKCOL, PROPFIND) im Speicher
# =============================================================================
class DavHandler(http.server.BaseHTTPRequestHandler):
    files: dict = {}
    dirs: set = {"/"}
    seen: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=b""):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PROPFIND(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        p = self.path.rstrip("/") or "/"
        if p in self.dirs or p in self.files:
            self._send(207, b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"><d:response><d:propstat><d:prop>'
                            b'<d:quota-available-bytes>123456</d:quota-available-bytes></d:prop></d:propstat>'
                            b'</d:response></d:multistatus>')
        else:
            self._send(404)

    def do_MKCOL(self):
        p = self.path.rstrip("/")
        if p in self.dirs:
            return self._send(405)
        parent = p.rsplit("/", 1)[0] or "/"
        if parent not in self.dirs:
            return self._send(409)
        self.dirs.add(p)
        self._send(201)

    def do_PUT(self):
        self.seen.append({"te": self.headers.get("Transfer-Encoding"), "cl": self.headers.get("Content-Length")})
        n = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(n)
        parent = self.path.rsplit("/", 1)[0] or "/"
        if parent not in self.dirs:
            return self._send(409)
        self.files[self.path] = data
        self._send(201)

    def do_GET(self):
        if self.path not in self.files:
            return self._send(404)
        self._send(200, self.files[self.path])

    def do_DELETE(self):
        if self.files.pop(self.path, None) is None:
            return self._send(404)
        self._send(204)


class DavServer:
    def __enter__(self):
        DavHandler.files, DavHandler.dirs, DavHandler.seen = {}, {"/"}, []
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DavHandler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


# =============================================================================
# HiDrive: Pfade, Wege, Voreinstellungen
# =============================================================================
class HiDriveStoreTest(unittest.TestCase):
    def test_webdav_ist_standard_mit_heimatverzeichnis(self):
        st = bj.Store(target(), {"username": "max", "password": "x"})
        self.assertEqual(st.proto, "webdav")
        self.assertEqual(st.host, "webdav.hidrive.strato.com")
        self.assertEqual(st._remote("0001-job"), "/users/max/rimperio/0001-job")
        self.assertEqual(st.part_bytes, bj.DEFAULT_PART_MB * 2**20)
        self.assertEqual(st.streams, 4)
        self.assertTrue(st.ipv4)
        self.assertEqual(st.describe("0001-job", "a.zip"), "HiDrive (WebDAV): /users/max/rimperio/0001-job/a.zip")

    def test_sftp_und_absoluter_pfad(self):
        st = bj.Store(target(path="/public/backup", options={"protocol": "sftp", "streams": 6, "ipv4": False}),
                      {"username": "max"})
        self.assertEqual((st.proto, st.host, st.port), ("sftp", "sftp.hidrive.strato.com", 22))
        self.assertEqual(st._remote("x"), "/public/backup/x")
        self.assertEqual(st.streams, 6)
        self.assertFalse(st.ipv4)

    def test_webdav_teile_bleiben_unter_4_gb(self):
        st = bj.Store(target(options={"part_mb": "8000"}), {"username": "max"})
        self.assertLessEqual(st.part_bytes, bj.HIDRIVE_PART_BYTES)

    def test_ohne_benutzer_nur_anzeige(self):
        self.assertEqual(bj.public_target(target())["where"], "HiDrive (WebDAV): ~/rimperio")

    def test_s3_vorlage(self):
        p = bj.S3_PRESETS["hidrive"]
        self.assertEqual(p["endpoint"], "https://s3.hidrive.strato.com")
        self.assertTrue(p["path_style"])

    def test_andere_orte_unveraendert(self):
        st = bj.Store(target(kind="sftp", host="nas", path="b"), {"username": "u"})
        self.assertEqual((st.part_bytes, st.streams, st.host), (0, 1, "nas"))
        st = bj.Store(target(kind="sftp", host="nas", options={"window": True}), None)
        self.assertEqual(st.part_bytes, bj.DEFAULT_PART_MB * 2**20)


# =============================================================================
# Uebertragungsfenster
# =============================================================================
class WindowTest(unittest.TestCase):
    WIN = {"start": "22:00", "end": "06:00", "tz": "Europe/Berlin"}

    def test_ueber_mitternacht(self):
        # Dezember: Berlin = UTC+1
        self.assertTrue(bj.window_open(self.WIN, datetime(2026, 12, 14, 22, 0)))     # 23:00
        self.assertTrue(bj.window_open(self.WIN, datetime(2026, 12, 15, 4, 59)))     # 05:59
        self.assertFalse(bj.window_open(self.WIN, datetime(2026, 12, 15, 5, 0)))     # 06:00
        self.assertFalse(bj.window_open(self.WIN, datetime(2026, 12, 15, 11, 0)))    # 12:00
        self.assertTrue(bj.window_open(self.WIN, datetime(2026, 12, 15, 21, 0)))     # 22:00

    def test_fensterende(self):
        self.assertEqual(bj.window_end(self.WIN, datetime(2026, 12, 14, 22, 0)), datetime(2026, 12, 15, 5, 0))
        self.assertEqual(bj.window_end(self.WIN, datetime(2026, 12, 15, 1, 0)), datetime(2026, 12, 15, 5, 0))

    def test_ohne_fenster_immer_offen(self):
        self.assertTrue(bj.window_open(None, datetime.utcnow()))
        self.assertIsNone(bj.window_end(None, datetime.utcnow()))

    def test_fenster_am_ort(self):
        t = target(options={"window": True, "window_start": "23:30", "window_end": "5:15"})
        self.assertEqual(bj.transfer_window(t)["start"], "23:30")
        self.assertEqual(bj.transfer_window(t)["end"], "05:15")
        self.assertIsNone(bj.transfer_window(target()))


# =============================================================================
# WebDAV: Teile hochladen, zusammensetzen, loeschen
# =============================================================================
class WebDavRoundTripTest(unittest.TestCase):
    def test_teile_und_ganze_datei(self):
        with DavServer() as dav, tempfile.TemporaryDirectory() as tmp:
            data = bytes(range(256)) * 10_000                       # 2,5 MB
            src, back = Path(tmp) / "src", Path(tmp) / "back"
            src.write_bytes(data)
            st = bj.Store(target(kind="webdav", host=dav.url + "/dav", path="rimperio",
                                 options={"part_mb": "1"}), {"username": "u", "password": "p"})
            DavHandler.dirs.add("/dav")
            total = -(-len(data) // st.part_bytes)
            self.assertEqual(total, 3)
            st.prepare("0001-job")
            for n in (2, 1, 3):                                     # Reihenfolge egal
                st.put_part(src, "0001-job", "f.rimpbak", n, total, st.part_bytes)
            self.assertIn("/dav/rimperio/0001-job/f.rimpbak.part003", DavHandler.files)
            # Laenge vorab bekannt - kein "chunked" (HiDrive nimmt das nicht zuverlaessig an)
            self.assertTrue(all(s["te"] is None and s["cl"] for s in DavHandler.seen))
            st.get("0001-job", "f.rimpbak", back)
            self.assertEqual(hashlib.sha256(back.read_bytes()).hexdigest(), hashlib.sha256(data).hexdigest())
            st.delete("0001-job", "f.rimpbak")
            self.assertFalse([k for k in DavHandler.files if "f.rimpbak" in k])
            # Verbindungstest: schreiben, lesen, loeschen, freier Platz
            res = st.test()
            self.assertTrue(res["ok"])
            self.assertEqual(res["free_bytes"], 123456)

    def test_falsches_passwort(self):
        class Deny(DavHandler):
            def do_PROPFIND(self):
                self._send(401)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Deny)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            st = bj.Store(target(kind="webdav", host=f"http://127.0.0.1:{srv.server_address[1]}"), {"username": "u"})
            with self.assertRaises(bj.BackupError) as ctx:
                st.prepare("x")
            self.assertIn("Anmeldung abgelehnt", str(ctx.exception))
        finally:
            srv.shutdown()
            srv.server_close()


# =============================================================================
# Fortsetzen ueber mehrere Naechte
# =============================================================================
class FakeStore:
    def __init__(self, fail=False):
        self.part_bytes, self.streams, self.fail, self.sent = 10, 2, fail, []

    def prepare(self, sub):
        pass

    def put_part_retry(self, local, sub, name, n, total, part_bytes):
        if self.fail:
            raise bj.BackupError("HiDrive: Hochladen fehlgeschlagen (HTTP 503).")
        self.sent.append(n)
        return part_bytes

    def describe(self, sub, name):
        return f"HiDrive (WebDAV): /users/max/{sub}/{name}"


class DB:
    async def commit(self):
        pass


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.staged = Path(self.tmp.name) / "1-f.rimpbak"
        self.staged.write_bytes(b"x" * 45)
        bj._target_locks.clear()

    def run_obj(self, done=(), fails=0):
        return SimpleNamespace(id=1, file_name="f.rimpbak", status="running", log=[], location="", size_bytes=45.0,
                               encrypted=True, detail={"staged": str(self.staged), "part_bytes": 10, "parts_total": 5,
                                                       "parts_done": list(done), "sub": "0001-job", "target_id": 1,
                                                       "failed_windows": fails})

    def go(self, run, store, opts=None, open_=True):
        t = target(options={"window": True, **(opts or {})})
        job = SimpleNamespace(id=1, name="Job")
        with mock.patch.object(bj, "window_open", return_value=open_), \
                mock.patch.object(bj, "window_end", return_value=datetime.utcnow() + timedelta(hours=1)):
            asyncio.run(bj._transfer(DB(), job, run, t, store))
        return t

    def test_macht_nur_die_fehlenden_teile(self):
        run, st = self.run_obj(done=[1, 2]), FakeStore()
        self.go(run, st)
        self.assertEqual(sorted(st.sent), [3, 4, 5])
        self.assertEqual(run.status, "running")                     # _execute/_resume setzen "done"
        self.assertTrue(run.location.endswith("f.rimpbak"))
        self.assertFalse(self.staged.exists())

    def test_fenster_zu_wartet(self):
        run, st = self.run_obj(done=[1]), FakeStore()
        self.go(run, st, open_=False)
        self.assertEqual(run.status, "paused")
        self.assertEqual(st.sent, [])
        self.assertTrue(self.staged.exists())
        self.assertIn("nächsten Fenster", run.log[-1]["text"])

    def test_kleine_datei_geht_sofort(self):
        run, st = self.run_obj(), FakeStore()
        run.detail["parts_total"] = 1
        self.go(run, st, open_=False)
        self.assertEqual(st.sent, [1])

    def test_fehler_pausiert_bis_drei_fenster(self):
        run = self.run_obj(done=[1], fails=0)
        self.go(run, FakeStore(fail=True))
        self.assertEqual(run.status, "paused")
        self.assertEqual(run.detail["failed_windows"], 1)
        run = self.run_obj(done=[1], fails=bj.MAX_FAILED_WINDOWS - 1)
        with self.assertRaises(bj.BackupError):
            self.go(run, FakeStore(fail=True))

    def test_ohne_zwischendatei_fehler(self):
        run = self.run_obj()
        self.staged.unlink()
        with self.assertRaises(bj.BackupError):
            self.go(run, FakeStore())


# =============================================================================
# HiDrive-Eigenheiten: 403 statt 404, falscher Benutzer, SFTP bricht ab
# =============================================================================
class HiDriveDav(DavHandler):
    """Wie HiDrive: fehlende Ordner -> 403; /users listet nur den eigenen Bereich."""
    def do_PROPFIND(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        p = self.path.rstrip("/") or "/"
        if p == "/users" and self.headers.get("Depth") == "1":
            body = "".join(f"<d:response><d:href>/users/{u}/</d:href></d:response>"
                           for u in ["", "backup-homelab2026"])
            return self._send(207, f'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">{body}'
                                   "</d:multistatus>".encode())
        if p in self.dirs:
            return self._send(207, b'<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"/>')
        self._send(403)

    def do_MKCOL(self):
        p = self.path.rstrip("/")
        if p in self.dirs:
            return self._send(405)
        if not p.startswith("/users/backup-homelab2026/"):
            return self._send(403)
        self.dirs.add(p)
        self._send(201)


class HiDriveDavStrict(HiDriveDav):
    """Wie im Feld beobachtet: /users ist fuer normale Benutzer gesperrt (403), auch als Liste."""
    def do_PROPFIND(self):
        p = self.path.rstrip("/") or "/"
        if p in ("/", "/users"):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            return self._send(403)
        super().do_PROPFIND()


class HiDriveQuirksTest(unittest.TestCase):
    def serve(self, handler=HiDriveDav):
        DavHandler.files, DavHandler.dirs, DavHandler.seen = {}, {"/", "/users", "/users/backup-homelab2026"}, []
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def store(self, url, user):
        st = bj.Store(target(), {"username": user, "password": "p"})
        st.host = url.split("://", 1)[1]
        st._dav_base = lambda: url
        return st

    def test_403_fuer_fehlenden_ordner_legt_an(self):
        url = self.serve()
        self.store(url, "backup-homelab2026").prepare("0001-job")
        self.assertIn("/users/backup-homelab2026/rimperio/0001-job", DavHandler.dirs)

    def test_users_gesperrt_eigener_bereich_reicht(self):
        url = self.serve(HiDriveDavStrict)
        st = self.store(url, "backup-homelab2026")
        st.prepare("0001-job")
        self.assertIn("/users/backup-homelab2026/rimperio/0001-job", DavHandler.dirs)
        self.assertTrue(st.test()["ok"])

    def test_users_gesperrt_bereich_fehlt_klare_meldung(self):
        url = self.serve(HiDriveDavStrict)
        with self.assertRaises(bj.BackupError) as ctx:
            self.store(url, "backup-homelab").prepare("")
        msg = str(ctx.exception)
        self.assertIn("Zugriffsrechte und Protokolle", msg)
        self.assertIn("/users/backup-homelab", msg)

    def test_falscher_benutzer_nennt_sichtbare_ordner(self):
        url = self.serve()
        with self.assertRaises(bj.BackupError) as ctx:
            self.store(url, "backup-homelab").prepare("")
        msg = str(ctx.exception)
        self.assertIn("backup-homelab2026", msg)
        self.assertIn("Benutzername", msg)

    def test_sftp_zweiter_versuch_ohne_grosses_fenster(self):
        import paramiko
        st = bj.Store(target(options={"protocol": "sftp"}), {"username": "max", "password": "p"})
        calls = []

        def open_(big_window):
            calls.append(big_window)
            if big_window:
                raise paramiko.SSHException("EOF during negotiation")
            return "tr", "sftp"
        st._sftp_open = open_
        self.assertEqual(st._sftp(), ("tr", "sftp"))
        self.assertEqual(calls, [True, False])

    def test_sftp_abbruch_klare_meldung(self):
        import paramiko
        st = bj.Store(target(options={"protocol": "sftp"}), {"username": "max", "password": "p"})

        def open_(big_window):
            raise paramiko.SSHException("EOF during negotiation")
        st._sftp_open = open_
        with self.assertRaises(bj.BackupError) as ctx:
            st._sftp()
        self.assertIn("Zugriffsrechte und Protokolle", str(ctx.exception))



# =============================================================================
# Assistent: probiert die Wege der Reihe nach
# =============================================================================
class HiDriveSetupTest(unittest.TestCase):
    def run_setup(self, results, **kw):
        tried = []

        def fake_test(store):
            tried.append((store.proto, store.user))
            r = results[store.proto]
            if isinstance(r, Exception):
                raise r
            return {"ok": True, "where": f"HiDrive ({store.proto}): /users/{store.user}/rimperio/", "free_bytes": 5}
        with mock.patch.object(bj.Store, "test", fake_test):
            return bj.hidrive_setup(**kw), tried

    def test_webdav_geht(self):
        res, tried = self.run_setup({"webdav": True, "sftp": True}, username=" Backup-Homelab ", password="p")
        self.assertTrue(res["ok"])
        self.assertEqual((res["protocol"], res["username"]), ("webdav", "backup-homelab"))
        self.assertEqual(tried, [("webdav", "backup-homelab")])
        self.assertIn("klein", res["steps"][0]["text"])

    def test_faellt_auf_sftp_zurueck(self):
        res, tried = self.run_setup({"webdav": bj.BackupError("HiDrive: 403"), "sftp": True}, username="u", password="p")
        self.assertEqual(res["protocol"], "sftp")
        self.assertEqual([p for p, _ in tried], ["webdav", "sftp"])
        self.assertFalse(res["steps"][0]["ok"])

    def test_nichts_geht_sagt_was_zu_tun_ist(self):
        res, _ = self.run_setup({"webdav": bj.BackupError("HiDrive: 403"), "sftp": bj.BackupError("SFTP: EOF")},
                                username="u", password="p")
        self.assertFalse(res["ok"])
        self.assertIn("Verwaltung → Nutzer", res["todo"])

    def test_falsches_passwort(self):
        e = bj.BackupError("SFTP: Anmeldung abgelehnt – Benutzer oder Passwort falsch.")
        res, _ = self.run_setup({"webdav": bj.BackupError("HiDrive: Anmelden fehlgeschlagen (HTTP 401) – Anmeldung abgelehnt"),
                                 "sftp": e}, username="u", password="p")
        self.assertIn("Passwort", res["todo"])

    def test_bevorzugter_weg_zuerst(self):
        _, tried = self.run_setup({"webdav": True, "sftp": True}, username="u", password="p", prefer="sftp")
        self.assertEqual(tried[0][0], "sftp")



class HiDriveSetupRouteTest(unittest.TestCase):
    """POST /api/backups/hidrive/setup: speichert nur, wenn ein Weg geht."""

    class FakeDB:
        def __init__(self, existing=None):
            self.existing, self.added = existing, []

        async def get(self, model, pk):
            return self.existing

        def add(self, obj):
            self.added.append(obj)

        async def commit(self):
            pass

        async def refresh(self, obj):
            pass

    def call(self, db, result, **body):
        from app.routes import backupjobs as rt
        data = rt.HiDriveSetupIn(**body)
        user = SimpleNamespace(username="admin")
        with mock.patch.object(bj, "hidrive_setup", return_value=result) as setup, \
                mock.patch.object(rt.vault, "put", mock.AsyncMock(return_value=SimpleNamespace(id=7))) as put, \
                mock.patch.object(rt.vault, "get", mock.AsyncMock(return_value={"username": "alt", "password": "geheim"})), \
                mock.patch.object(rt.journal, "fire"):
            out = asyncio.run(rt.hidrive_setup(data, db=db, user=user))
        return out, setup, put

    OK = {"ok": True, "protocol": "sftp", "username": "backup-homelab", "path": "rimperio", "steps": [],
          "where": "HiDrive (SFTP): /users/backup-homelab/rimperio/", "free_bytes": 9}

    def test_neuer_ort_mit_gefundenem_weg(self):
        db = self.FakeDB()
        out, setup, put = self.call(db, self.OK, name="HiDrive", username="Backup-Homelab", password="pw",
                                    options={"window": True, "window_start": "22:00", "window_end": "06:00"})
        self.assertTrue(out["ok"])
        t = db.added[0]
        self.assertEqual(t.kind, "hidrive")
        self.assertEqual(t.options["protocol"], "sftp")
        self.assertTrue(t.options["window"])
        self.assertEqual(t.free_bytes, 9)
        self.assertEqual(put.call_args.kwargs["username"], "backup-homelab")
        self.assertEqual(put.call_args.kwargs["password"], "pw")

    def test_nichts_geht_speichert_nichts(self):
        db = self.FakeDB()
        out, _, put = self.call(db, {"ok": False, "steps": [], "todo": "x"}, username="u", password="pw")
        self.assertFalse(out["ok"])
        self.assertEqual(db.added, [])
        put.assert_not_called()

    def test_vorhandener_ort_nutzt_hinterlegtes_passwort(self):
        from app.models import BackupTarget
        t = BackupTarget(name="HiDrive", kind="hidrive", path="rimperio", options={}, secret_id=3, enabled=True)
        db = self.FakeDB(existing=t)
        out, setup, put = self.call(db, self.OK, target_id=1, name="HiDrive", username="backup-homelab")
        self.assertEqual(setup.call_args.args[:2], ("backup-homelab", "geheim"))
        self.assertIsNone(put.call_args.kwargs["password"])          # Passwort bleibt unveraendert
        self.assertEqual(t.options["protocol"], "sftp")


if __name__ == "__main__":
    unittest.main()
