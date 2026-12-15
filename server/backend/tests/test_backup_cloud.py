# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Cloud-Backup-Orte (SharePoint/OneDrive, Google
#               Drive, Dropbox) gegen nachgestellte Anbieter, Assistent-Regeln
# ==============================================================================
"""Cloud-Orte: python -m unittest discover -s tests (in server/backend).

Jeder Anbieter wird mit ``httpx.MockTransport`` im Speicher nachgestellt -
kleine und grosse Dateien (Upload in Stuecken), Holen, Loeschen, freier Platz,
Token-Erneuerung. Dazu die Regeln des Assistenten ohne Netz.
"""

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from fastapi import HTTPException

from app import backupcloud as bc
from app import backupcloud_setup as setup
from app import backupjobs as bj
from app.routes import backupjobs as routes


def _target(kind, path="RIMPERIO/Backups", **options):
    return SimpleNamespace(id=1, name="Cloud", kind=kind, host="", port=None, share="", path=path, options=options,
                           enabled=True, secret_id=None, nas_id=None)


def _cred(user="", **blob):
    return {"username": user, "password": json.dumps(blob)}


class FakeGraph:
    """Ein Laufwerk von Microsoft Graph im Speicher."""

    def __init__(self):
        self.files, self.folders, self.sessions, self.tokens = {}, {""}, {}, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        if url.netloc == "login.microsoftonline.com":
            form = parse_qs(request.content.decode())
            self.tokens.append(form)
            body = {"access_token": "tok", "expires_in": 3600}
            if form.get("grant_type") == ["refresh_token"]:
                body["refresh_token"] = "neu-" + form["refresh_token"][0]
            return httpx.Response(200, json=body)
        if url.netloc == "upload.example":
            sid = url.path.strip("/")
            start, end, total = map(int, re.match(r"bytes (\d+)-(\d+)/(\d+)",
                                                  request.headers["content-range"]).groups())
            buf = self.sessions[sid]
            assert start == len(buf["data"]), "Stuecke in falscher Reihenfolge"
            assert "authorization" not in request.headers, "Upload-Adresse braucht kein Token"
            buf["data"] += request.content
            if end + 1 == total:
                self.files[buf["path"]] = bytes(buf["data"])
                return httpx.Response(201, json={"id": "x"})
            return httpx.Response(202, json={"nextExpectedRanges": [f"{end + 1}-"]})
        path = unquote(url.path)
        m = re.match(r"^/v1\.0/drives/d1/root(?::/(.*?):)?(/.*)?$", path)
        if not m:
            if path == "/v1.0/drives/d1":
                return httpx.Response(200, json={"quota": {"remaining": 12345}})
            return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": path}})
        item, rest = (m.group(1) or "").strip("/"), m.group(2) or ""
        if request.method == "GET" and rest == "":
            if item in self.folders:
                return httpx.Response(200, json={"id": item, "folder": {}})
            if item in self.files:
                return httpx.Response(200, json={"id": item, "file": {}})
            return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": item}})
        if request.method == "POST" and rest == "/children":
            name = json.loads(request.content)["name"]
            full = "/".join(p for p in (item, name) if p)
            assert item in self.folders, f"Elternordner {item!r} fehlt"
            if full in self.folders:
                return httpx.Response(409, json={"error": {"code": "nameAlreadyExists", "message": "da"}})
            self.folders.add(full)
            return httpx.Response(201, json={"id": full, "name": name, "folder": {}})
        if request.method == "PUT" and rest == "/content":
            self.files[item] = request.content
            return httpx.Response(201, json={"id": item})
        if request.method == "POST" and rest == "/createUploadSession":
            sid = f"s{len(self.sessions)}"
            self.sessions[sid] = {"path": item, "data": bytearray()}
            return httpx.Response(200, json={"uploadUrl": f"https://upload.example/{sid}"})
        if request.method == "GET" and rest == "/content":
            if item not in self.files:
                return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": item}})
            return httpx.Response(302, headers={"Location": f"https://download.example/{item}"})
        if request.method == "DELETE":
            if self.files.pop(item, None) is None:
                return httpx.Response(404, json={"error": {"code": "itemNotFound", "message": item}})
            return httpx.Response(204)
        return httpx.Response(400, json={"error": {"code": "unexpected", "message": f"{request.method} {path}"}})

    def full(self, request):
        url = urlparse(str(request.url))
        if url.netloc == "download.example":
            assert "authorization" not in request.headers, "Token darf nicht zum Download-Server"
            return httpx.Response(200, content=self.files[unquote(url.path).strip("/")])
        return self.handler(request)


class FakeGoogle:
    def __init__(self):
        self.items = {"root": {"name": "Meine Ablage", "parents": [], "folder": True}}
        self.uploads, self.n = {}, 0

    def _id(self):
        self.n += 1
        return f"id{self.n}"

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        q = parse_qs(url.query)
        if url.netloc == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "g", "expires_in": 3600})
        if url.netloc == "upload.google":
            up = self.uploads[url.path.strip("/")]
            start, end, total = map(int, re.match(r"bytes (\d+)-(\d+)/(\d+)",
                                                  request.headers["content-range"]).groups())
            assert start == len(up["data"])
            up["data"] += request.content
            if end + 1 == total:
                fid = self._id()
                self.items[fid] = {"name": up["name"], "parents": up["parents"], "folder": False,
                                   "data": bytes(up["data"])}
                return httpx.Response(200, json={"id": fid})
            return httpx.Response(308, headers={"Range": f"bytes=0-{end}"})
        path = url.path
        if path == "/upload/drive/v3/files" and request.method == "POST":
            meta = json.loads(request.content)
            uid = f"u{len(self.uploads)}"
            self.uploads[uid] = {**meta, "data": bytearray()}
            return httpx.Response(200, headers={"Location": f"https://upload.google/{uid}"})
        if path == "/drive/v3/files" and request.method == "GET":
            query = q["q"][0]
            parent = re.search(r"'([^']+)' in parents", query).group(1)
            name = re.search(r"name = '([^']*)'", query)
            want_folder = "mimeType = 'application/vnd.google-apps.folder'" in query
            no_folder = "mimeType != " in query
            hits = [{"id": i, "name": v["name"]} for i, v in self.items.items()
                    if parent in v["parents"] and (not name or v["name"] == name.group(1))
                    and (not want_folder or v["folder"]) and (not no_folder or not v["folder"])]
            return httpx.Response(200, json={"files": hits})
        if path == "/drive/v3/files" and request.method == "POST":
            meta = json.loads(request.content)
            fid = self._id()
            self.items[fid] = {"name": meta["name"], "parents": meta["parents"], "folder": True}
            return httpx.Response(200, json={"id": fid, "name": meta["name"]})
        m = re.match(r"^/drive/v3/files/([^/]+)$", path)
        if m and request.method == "GET":
            return httpx.Response(200, content=self.items[m.group(1)]["data"])
        if m and request.method == "DELETE":
            self.items.pop(m.group(1), None)
            return httpx.Response(204)
        if path == "/drive/v3/about":
            return httpx.Response(200, json={"storageQuota": {"limit": "1000", "usage": "250"}})
        return httpx.Response(400, json={"error": {"code": 400, "message": f"{request.method} {path}"}})


class FakeDropbox:
    def __init__(self):
        self.files, self.sessions = {}, {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        if url.path == "/oauth2/token":
            return httpx.Response(200, json={"access_token": "d", "expires_in": 14400})
        arg = json.loads(request.headers.get("dropbox-api-arg") or "null")
        ep = url.path.replace("/2/", "", 1)
        if ep == "files/upload":
            self.files[arg["path"].lower()] = request.content
            return httpx.Response(200, json={"name": "x"})
        if ep == "files/upload_session/start":
            sid = f"s{len(self.sessions)}"
            self.sessions[sid] = bytearray(request.content)
            return httpx.Response(200, json={"session_id": sid})
        if ep == "files/upload_session/append_v2":
            buf = self.sessions[arg["cursor"]["session_id"]]
            assert arg["cursor"]["offset"] == len(buf)
            buf += request.content
            return httpx.Response(200, content=b"null")
        if ep == "files/upload_session/finish":
            buf = self.sessions[arg["cursor"]["session_id"]]
            assert arg["cursor"]["offset"] == len(buf)
            self.files[arg["commit"]["path"].lower()] = bytes(buf)
            return httpx.Response(200, json={"name": "x"})
        if ep == "files/download":
            data = self.files.get(arg["path"].lower())
            if data is None:
                return httpx.Response(409, json={"error_summary": "path/not_found/.."})
            return httpx.Response(200, content=data)
        if ep == "files/delete_v2":
            body = json.loads(request.content)
            if self.files.pop(body["path"].lower(), None) is None:
                return httpx.Response(409, json={"error_summary": "path_lookup/not_found/.."})
            return httpx.Response(200, json={})
        if ep == "users/get_space_usage":
            return httpx.Response(200, json={"used": 100, "allocation": {".tag": "individual", "allocated": 1000}})
        return httpx.Response(400, json={"error_summary": f"unexpected {ep}"})


class CloudStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.patches = [mock.patch.object(bc, "CHUNK_RETRIES", (0, 0, 0))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        bc.TRANSPORT = None

    def _file(self, size):
        f = self.tmp / f"f{size}"
        f.write_bytes(bytes(i % 251 for i in range(size)))
        return f

    def _roundtrip(self, store, size, sub="job-1"):
        src = self._file(size)
        where = store.put(src, sub, "sicherung.bin")
        back = self.tmp / "back"
        store.get(sub, "sicherung.bin", back)
        self.assertEqual(back.read_bytes(), src.read_bytes())
        return where

    def test_sharepoint_klein_gross_holen_loeschen(self):
        fake = FakeGraph()
        bc.TRANSPORT = httpx.MockTransport(fake.full)
        t = _target("sharepoint", drive_id="d1", tenant_id="t1", client_id="app", label="IT › Dokumente")
        store = bj.Store(t, _cred("app", client_secret="geheim"))
        self.assertEqual(store.part_bytes, 0)                       # am Stueck, kein Bereitlegen
        where = self._roundtrip(store, 1000)
        self.assertEqual(where, "SharePoint: IT › Dokumente › RIMPERIO/Backups/job-1/sicherung.bin")
        self.assertIn("RIMPERIO/Backups/job-1", fake.folders)
        with mock.patch.object(bc, "SMALL_GRAPH", 100), mock.patch.object(bc, "GRAPH_CHUNK", 64):
            self._roundtrip(store, 1000, "job-2")
        self.assertTrue(fake.sessions)
        store.delete("job-2", "sicherung.bin")
        self.assertNotIn("RIMPERIO/Backups/job-2/sicherung.bin", fake.files)
        store.delete("job-2", "sicherung.bin")                     # schon weg: kein Fehler
        with self.assertRaises(bj.BackupError):
            store.get("job-2", "sicherung.bin", self.tmp / "x")
        # Anmeldung der App: Client-Credentials am Mandanten
        token = fake.tokens[0]
        self.assertEqual(token["grant_type"], ["client_credentials"])
        self.assertEqual(token["client_secret"], ["geheim"])

    def test_test_meldet_freien_platz(self):
        fake = FakeGraph()
        bc.TRANSPORT = httpx.MockTransport(fake.full)
        t = _target("onedrive_biz", path="", drive_id="d1", tenant_id="t1", client_id="app", label="OneDrive von Eva")
        with mock.patch.object(bj, "WORK_DIR", self.tmp):
            res = bj.Store(t, _cred("app", client_secret="s")).test()
        self.assertTrue(res["ok"])
        self.assertEqual(res["free_bytes"], 12345)
        self.assertEqual(res["where"], "OneDrive for Business: OneDrive von Eva")
        self.assertEqual(fake.files, {})                            # Testdatei wieder weg

    def test_onedrive_privat_dreht_refresh_token(self):
        fake = FakeGraph()
        bc.TRANSPORT = httpx.MockTransport(fake.full)
        t = _target("onedrive", drive_id="d1", client_id="pub")
        store = bj.Store(t, _cred("eva@outlook.de", refresh_token="alt"))
        store.cloud.token()
        self.assertEqual(store.cloud.rotated, {"refresh_token": "neu-alt"})
        sent = fake.tokens[0]
        self.assertEqual(sent["grant_type"], ["refresh_token"])
        self.assertNotIn("client_secret", sent)                     # oeffentlicher Client

    def test_google_ordner_und_stuecke(self):
        fake = FakeGoogle()
        bc.TRANSPORT = httpx.MockTransport(fake.handler)
        t = _target("gdrive", path="", folder_id="root", label="Meine Ablage/RIMPERIO")
        store = bj.Store(t, _cred("x@gmail.com", client_id="c", client_secret="s", refresh_token="r"))
        with mock.patch.object(bc, "GOOGLE_CHUNK", 300):
            self._roundtrip(store, 1000)
            self._roundtrip(store, 500)                             # gleicher Name: ersetzt
        files = [v for v in fake.items.values() if v["name"] == "sicherung.bin"]
        self.assertEqual(len(files), 1)
        self.assertEqual(sum(1 for v in fake.items.values() if v["name"] == "job-1"), 1)
        self.assertEqual(store.cloud.free(), 750)
        store.delete("job-1", "sicherung.bin")
        self.assertFalse([v for v in fake.items.values() if v["name"] == "sicherung.bin"])

    def test_dropbox_klein_und_sitzung(self):
        fake = FakeDropbox()
        bc.TRANSPORT = httpx.MockTransport(fake.handler)
        t = _target("dropbox", path="Backups/RIMPERIO", label="Dropbox von Eva")
        store = bj.Store(t, _cred("eva@example.de", app_key="k", refresh_token="r"))
        self._roundtrip(store, 1000)
        self.assertIn("/backups/rimperio/job-1/sicherung.bin", fake.files)
        with mock.patch.object(bc, "DROPBOX_SMALL", 100), mock.patch.object(bc, "DROPBOX_CHUNK", 300):
            self._roundtrip(store, 1000, "job-2")
        self.assertTrue(fake.sessions)
        store.delete("job-1", "sicherung.bin")
        store.delete("job-1", "sicherung.bin")                     # schon weg: kein Fehler
        self.assertEqual(store.cloud.free(), 900)

    def test_dropbox_arg_nur_ascii(self):
        self.assertEqual(bc.dropbox_arg({"path": "/Sicherung-für-Ölwerk"}), '{"path": "/Sicherung-f\\u00fcr-\\u00d6lwerk"}')

    def test_ohne_zugang_klare_meldung(self):
        store = bj.Store(_target("dropbox"), None)
        self.assertEqual(store.describe("", ""), "Dropbox: Dropbox › RIMPERIO/Backups")
        with self.assertRaises(bj.BackupError) as ctx:
            store.put(self._file(10), "", "x")
        self.assertIn("Assistent", str(ctx.exception))


class SetupRulesTest(unittest.TestCase):
    def test_pfade(self):
        self.assertEqual(setup._norm_path(" /RIMPERIO//Backups\\Nacht/ "), "RIMPERIO/Backups/Nacht")
        for bad in ("../etc", "a/../b", "a:b", "x*y"):
            with self.assertRaises(setup.SetupError):
                setup._norm_path(bad)

    def test_alias_fuer_gruppe(self):
        self.assertEqual(setup._alias("Büro Backup"), "Buero-Backup")
        self.assertTrue(setup._alias("ÄÖÜ!!!").startswith("AeOeUe"))
        self.assertTrue(setup._alias("!!!").startswith("rimperio-backup-"))

    def test_dropbox_pkce(self):
        flow = setup._new_flow("dropbox", "app", "admin", None)
        try:
            setup._dropbox_start(flow, "key123", "")
            pub = setup.public(flow)
            self.assertEqual(pub["status"], "code")
            q = parse_qs(urlparse(pub["auth_url"]).query)
            self.assertEqual(q["client_id"], ["key123"])
            self.assertEqual(q["token_access_type"], ["offline"])
            self.assertEqual(q["code_challenge_method"], ["S256"])
            self.assertNotIn(flow["_verifier"], pub["auth_url"])
            # Nichts Geheimes in der Antwort an die Oberflaeche
            self.assertFalse([k for k in pub if k.startswith("_")])
            self.assertNotIn("_blob", json.dumps(pub, default=str))
        finally:
            setup._flows.pop(flow["id"], None)

    def test_fremder_admin_sieht_assistent_nicht(self):
        flow = setup._new_flow("dropbox", "app", "admin", None)
        try:
            with self.assertRaises(KeyError):
                setup.get_flow(flow["id"], "jemand")
            self.assertIs(setup.get_flow(flow["id"], "admin"), flow)
        finally:
            setup._flows.pop(flow["id"], None)

    def test_schritte_je_art(self):
        for kind, mode, first in (("sharepoint", "app", "login"), ("onedrive", "app", "login"),
                                  ("onedrive", "own", "user"), ("gdrive", "service", "user"),
                                  ("dropbox", "app", "user")):
            flow = setup._new_flow(kind, mode, "admin", None)
            setup._flows.pop(flow["id"], None)
            self.assertEqual(flow["steps"][0]["id"], first, kind)

    def test_cloud_ort_nur_per_assistent(self):
        data = routes.TargetIn(name="SP", kind="sharepoint")
        with self.assertRaises(HTTPException) as ctx:
            routes._check_target(data)
        self.assertIn("Assistent", ctx.exception.detail)
        current = SimpleNamespace(kind="sharepoint", secret_id=1)
        routes._check_target(data, current)                         # umbenennen geht
        with self.assertRaises(HTTPException):
            routes._check_target(routes.TargetIn(name="SP", kind="smb", host="x", share="y"), current)

    def test_arten_bekannt(self):
        for kind in bc.CLOUD_KINDS:
            self.assertIn(kind, bj.TARGET_KINDS)
            self.assertIn(kind, bj.NEW_TARGET_KINDS)
            self.assertIn(kind, bc.URIS)
            self.assertLessEqual(len(kind), 16)                     # Spalte backup_targets.kind


class BusinessFlowTest(unittest.IsolatedAsyncioTestCase):
    """SharePoint-Assistent gegen ein nachgestelltes Entra/Graph: App, Rechte, Beschraenkung, Aufraeumen."""

    async def test_vorbereiten_waehlen_abschliessen(self):
        import jwt
        calls = []
        roles = {"Sites.Selected": "r-sel", "Sites.FullControl.All": "r-fc", "User.Read.All": "r-ur",
                 "Group.ReadWrite.All": "r-gr", "Files.ReadWrite.All": "r-frw"}

        def handler(req: httpx.Request) -> httpx.Response:
            url = urlparse(str(req.url))
            path = unquote(url.path)
            body = json.loads(req.content) if req.content and req.headers.get("content-type", "").startswith(
                "application/json") else None
            calls.append((req.method, path, body))
            if url.netloc == "login.microsoftonline.com":
                tok = jwt.encode({"roles": list(roles)[:4], "tid": "t1"}, "x" * 32, algorithm="HS256")
                return httpx.Response(200, json={"access_token": tok, "expires_in": 3600})
            if path == "/v1.0/me":
                return httpx.Response(200, json={"id": "u1", "displayName": "Admin",
                                                 "userPrincipalName": "admin@contoso.com"})
            if path == "/v1.0/servicePrincipals" and req.method == "GET":
                return httpx.Response(200, json={"value": [{"id": "gsp", "appRoles": [
                    {"value": k, "id": v} for k, v in roles.items()]}]})
            if path == "/v1.0/applications" and req.method == "POST":
                return httpx.Response(201, json={"id": "obj1", "appId": "app1"})
            if path == "/v1.0/servicePrincipals" and req.method == "POST":
                return httpx.Response(201, json={"id": "sp1"})
            if path == "/v1.0/applications/obj1/logo":
                return httpx.Response(204)
            if path == "/v1.0/servicePrincipals/gsp/appRoleAssignedTo" and req.method == "POST":
                return httpx.Response(201, json={"id": "as-" + body["appRoleId"]})
            if path == "/v1.0/applications/obj1/addPassword":
                return httpx.Response(200, json={"secretText": "sec", "endDateTime": "2028-12-01T00:00:00Z"})
            if path == "/v1.0/sites/root":
                return httpx.Response(200, json={"id": "root", "displayName": "Contoso",
                                                 "webUrl": "https://contoso.sharepoint.com"})
            if path == "/v1.0/sites":
                return httpx.Response(200, json={"value": [
                    {"id": "s2", "displayName": "IT", "webUrl": "https://contoso.sharepoint.com/sites/it"},
                    {"id": "p1", "displayName": "Eva", "webUrl": "https://contoso-my.sharepoint.com/personal/eva"}]})
            if path == "/v1.0/sites/s2/permissions":
                return httpx.Response(201, json={"id": "perm"})
            if req.method in ("DELETE", "PATCH"):
                return httpx.Response(204)
            return httpx.Response(400, json={"error": {"code": "unexpected", "message": f"{req.method} {path}"}})

        transport = httpx.MockTransport(handler)
        bc.TRANSPORT = transport
        real = httpx.AsyncClient
        flow = setup._new_flow("sharepoint", "app", "admin", None)
        flow["_admin_token"] = jwt.encode({"tid": "t1"}, "x" * 32, algorithm="HS256")
        try:
            with mock.patch.object(setup.httpx, "AsyncClient",
                                   lambda *a, **kw: real(*a, transport=transport, **kw)), \
                    mock.patch("app.mail_m365.APP_LOGO", Path(__file__)):
                await setup._prepare_business(flow)
                self.assertEqual(flow["status"], "ready", flow.get("error"))
                app = next(b for m, p, b in calls if m == "POST" and p == "/v1.0/applications")
                self.assertEqual(app["signInAudience"], "AzureADMyOrg")
                wanted = {a["id"] for a in app["requiredResourceAccess"][0]["resourceAccess"]}
                self.assertEqual(wanted, {"r-sel", "r-fc", "r-ur", "r-gr"})
                self.assertTrue(any(p == "/v1.0/applications/obj1/logo" for _, p, _ in calls))

                sites = await setup.browse(flow["id"], "admin", "sites")
                self.assertEqual([s["id"] for s in sites["items"]], ["root", "s2"])   # ohne OneDrive-Seiten

                saved = mock.AsyncMock()
                with mock.patch.object(setup, "_save_and_test", saved):
                    await setup.finish(flow["id"], "admin", name="SP", place={
                        "site_id": "s2", "site_name": "IT", "drive_id": "d1", "drive_name": "Dokumente",
                        "path": "RIMPERIO"})
                    await flow["task"]
            self.assertNotEqual(flow["status"], "error", flow.get("error"))
            grant = next(b for m, p, b in calls if p == "/v1.0/sites/s2/permissions")
            self.assertEqual(grant["roles"], ["write"])
            self.assertEqual(grant["grantedToIdentities"][0]["application"]["id"], "app1")
            removed = {p.rsplit("/", 1)[1] for m, p, _ in calls if m == "DELETE"}
            self.assertEqual(removed, {"as-r-fc", "as-r-ur", "as-r-gr"})
            patch = next(b for m, p, b in calls if m == "PATCH")
            self.assertEqual([a["id"] for a in patch["requiredResourceAccess"][0]["resourceAccess"]], ["r-sel"])
            opts = flow["_place"]["opts"]
            self.assertEqual((opts["permission"], opts["drive_id"], opts["tenant_id"], opts["client_id"]),
                             ("selected", "d1", "t1", "app1"))
            self.assertEqual(flow["_blob"], {"client_secret": "sec"})
            saved.assert_awaited_once()
        finally:
            setup._flows.pop(flow["id"], None)
            bc.TRANSPORT = None


if __name__ == "__main__":
    unittest.main()
