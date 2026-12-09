"""Container auf dem NAS: Synology Container Manager und TrueNAS-Apps (ohne echtes NAS)."""

import asyncio
import json
import unittest
from unittest import mock
from urllib.parse import parse_qs

import httpx

from app import nas, nascontainers


def _form(req: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


def _ok(data=None):
    return httpx.Response(200, json={"success": True, "data": data if data is not None else {}})


def _err(code):
    return httpx.Response(200, json={"success": False, "error": {"code": code}})


APIS = ("SYNO.API.Auth", "SYNO.Docker.Container", "SYNO.Docker.Image", "SYNO.Docker.Project",
        "SYNO.Docker.Container.Profile")

CONTAINERS = {"containers": [
    {"name": "plex", "id": "aaa111", "image": "linuxserver/plex:latest", "status": "running", "up_status": "Up 2 days"},
    {"name": "web", "id": "bbb222", "image": "nginx:1.27", "status": "running"},
    {"name": "db", "id": "ccc333", "image": "postgres:16", "State": {"Running": False, "Status": "restarting"}},
    {"name": "synology-pkg", "id": "ddd444", "image": "syno/thing:1", "status": "running", "is_package": True},
]}
IMAGES = {"images": [
    {"repository": "linuxserver/plex", "tags": ["latest"], "upgradable": True, "digest": "sha256:1"},
    {"repository": "nginx", "tags": ["1.27"], "upgradable": False},
    {"repository": "docker.io/library/postgres", "tags": ["16"], "digest": "sha256:old"},
    {"repository": "syno/thing", "tags": ["1"], "upgradable": True},
]}
PROJECTS = {"uuid-1": {"name": "web-stack", "status": "RUNNING", "path": "/volume1/docker/web",
                       "containerIds": ["bbb222ffffffff"]}}


def _dsm(handler, apis=APIS):
    dsm = nas.Synology("https://nas.test:5001")
    dsm._c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    dsm.apis = {a: {"path": "entry.cgi", "maxVersion": 1, "minVersion": 1} for a in apis}
    return dsm


def _reader(extra=None):
    calls = []

    def handler(req):
        f = _form(req)
        calls.append(f)
        key = (f["api"], f["method"])
        if extra:
            r = extra(f)
            if r is not None:
                return r
        return {("SYNO.Docker.Container", "list"): lambda: _ok(CONTAINERS),
                ("SYNO.Docker.Image", "list"): lambda: _ok(IMAGES),
                ("SYNO.Docker.Project", "list"): lambda: _ok(PROJECTS)}.get(key, lambda: _ok({}))()
    return handler, calls


class ReadTest(unittest.TestCase):
    def test_read_containers_updates_projects(self):
        handler, _ = _reader()
        cont = asyncio.run(nascontainers.synology_read(_dsm(handler)))
        self.assertTrue(cont["supported"])
        self.assertEqual(cont["engine"], "Container Manager")
        by = {i["name"]: i for i in cont["items"]}
        self.assertTrue(by["plex"]["update"])
        self.assertFalse(by["web"]["update"])
        self.assertEqual(by["web"]["project"], "web-stack")
        self.assertIsNone(by["db"]["update"])                 # kein upgradable -> Registry
        self.assertEqual(by["db"]["status"], "restarting")
        self.assertEqual(by["db"]["digest"], "sha256:old")
        self.assertEqual(cont["projects"][0]["id"], "uuid-1")
        self.assertEqual(cont["projects"][0]["containers"], ["web"])
        # Paket-Container zaehlen nicht als Update
        self.assertEqual([p["name"] for p in nascontainers.pending(cont)], ["plex"])
        self.assertEqual([p["what"] for p in nascontainers.problems(cont)], ["container:db"])

    def test_without_container_manager(self):
        cont = asyncio.run(nascontainers.synology_read(_dsm(lambda r: _ok(), apis=("SYNO.API.Auth",))))
        self.assertFalse(cont["supported"])
        self.assertIn("nicht installiert", cont["reason"])

    def test_registry_check_where_cm_says_nothing(self):
        handler, _ = _reader()
        cont = asyncio.run(nascontainers.synology_read(_dsm(handler)))

        async def remote(image):
            return "sha256:new", ""
        with mock.patch("app.containers.remote_digest", remote):
            asyncio.run(nascontainers.registry_check(cont))
        db = next(i for i in cont["items"] if i["name"] == "db")
        self.assertTrue(db["update"])
        self.assertEqual(db["update_source"], "registry")
        # beim naechsten Lesen ohne Pruefung bleibt das Ergebnis
        again = asyncio.run(nascontainers.synology_read(_dsm(handler)))
        nas._keep_registry_result(again, cont)
        self.assertTrue(next(i for i in again["items"] if i["name"] == "db")["update"])

    def test_image_keys(self):
        self.assertEqual(nascontainers.image_key("nginx"), "nginx:latest")
        self.assertEqual(nascontainers.image_key("docker.io/library/nginx:1"), "nginx:1")
        self.assertEqual(nascontainers.split_image("ghcr.io/a/b:2@sha256:x"), ("ghcr.io/a/b", "2"))
        self.assertEqual(nascontainers.split_image("localhost:5000/x"), ("localhost:5000/x", "latest"))


class ActionTest(unittest.TestCase):
    def test_restart_json_name_then_plain(self):
        seen = []

        def handler(req):
            f = _form(req)
            if f["method"] == "restart":
                seen.append(f["name"])
                return _err(120) if f["name"].startswith('"') else _ok()
            return _ok()
        logs = []
        asyncio.run(nascontainers.synology_action(_dsm(handler), "plex", "restart", logs.append))
        self.assertEqual(seen, ['"plex"', "plex"])
        self.assertIn("plex: restart erledigt", logs)

    def test_unknown_action(self):
        with self.assertRaises(nascontainers.ContainerError):
            asyncio.run(nascontainers.synology_action(_dsm(lambda r: _ok()), "x", "kill", print))


class UpdateTest(unittest.TestCase):
    def _items(self):
        handler, _ = _reader()
        return asyncio.run(nascontainers.synology_read(_dsm(handler)))

    def test_native_upgrade_by_container_manager(self):
        cont = self._items()

        def extra(f):
            if f["method"] == "upgrade_start":
                return _ok({"task_id": "t1"})
            if f["method"] == "upgrade_status":
                return _ok({"finished": True})
            return None
        handler, calls = _reader(extra)
        logs = []
        plex = [i for i in cont["items"] if i["name"] == "plex"]
        failed = asyncio.run(nascontainers.synology_update(_dsm(handler), plex, cont["projects"], logs.append,
                                                           recreate_single=False, keep=lambda *a: None))
        self.assertEqual(failed, [])
        up = next(c for c in calls if c["method"] == "upgrade_start")
        self.assertEqual(json.loads(up["repository"]), "linuxserver/plex")
        self.assertFalse(any(c["method"] in ("pull_start", "delete", "create") for c in calls))

    def test_project_container_pull_and_restart_project(self):
        cont = self._items()

        def extra(f):
            if f["method"] == "upgrade_start":
                return _err(103)
            if f["method"] == "upgrade":
                return _err(103)
            if f["method"] == "pull_start":
                return _ok({"task_id": "p1"})
            if f["method"] == "pull_status":
                return _ok({"finished": True})
            if f["method"] in ("stop_stream", "start_stream"):
                return httpx.Response(200, text="Container web Recreated\n", headers={"content-type": "text/plain"})
            return None
        handler, calls = _reader(extra)
        logs = []
        web = [i for i in cont["items"] if i["name"] == "web"]
        failed = asyncio.run(nascontainers.synology_update(_dsm(handler), web, cont["projects"], logs.append,
                                                           recreate_single=False, keep=lambda *a: None))
        self.assertEqual(failed, [])
        methods = [c["method"] for c in calls]
        self.assertLess(methods.index("pull_start"), methods.index("stop_stream"))
        self.assertLess(methods.index("stop_stream"), methods.index("start_stream"))
        self.assertEqual(json.loads(next(c for c in calls if c["method"] == "start_stream")["id"]), "uuid-1")

    def test_single_container_without_recreate_only_pulls(self):
        cont = self._items()

        def extra(f):
            if f["method"] in ("upgrade_start", "upgrade"):
                return _err(103)
            return None
        handler, calls = _reader(extra)
        logs = []
        plex = [i for i in cont["items"] if i["name"] == "plex"]
        failed = asyncio.run(nascontainers.synology_update(_dsm(handler), plex, cont["projects"], logs.append,
                                                           recreate_single=False, keep=lambda *a: None))
        self.assertEqual(failed, [])
        self.assertTrue(any(c["method"] == "pull_start" for c in calls))
        self.assertFalse(any(c["method"] in ("delete", "create") for c in calls))
        self.assertTrue(any("Zurücksetzen" in line for line in logs))

    def test_single_container_recreate_keeps_profile(self):
        cont = self._items()
        profile = {"name": "plex", "image": "linuxserver/plex:latest", "volume_bindings": [{"host": "/docker/plex"}]}

        def extra(f):
            if f["method"] in ("upgrade_start", "upgrade"):
                return _err(103)
            if f["api"] == "SYNO.Docker.Container.Profile" and f["method"] == "export":
                return httpx.Response(200, content=json.dumps(profile).encode(),
                                      headers={"content-type": "application/octet-stream"})
            return None
        handler, calls = _reader(extra)
        kept = {}
        failed = asyncio.run(nascontainers.synology_update(
            _dsm(handler), [i for i in cont["items"] if i["name"] == "plex"], cont["projects"], lambda _: None,
            recreate_single=True, keep=lambda n, p: kept.__setitem__(n, p)))
        self.assertEqual(failed, [])
        self.assertEqual(kept["plex"], profile)
        methods = [c["method"] for c in calls]
        self.assertLess(methods.index("delete"), methods.index("create"))
        create = next(c for c in calls if c["method"] == "create")
        self.assertEqual(json.loads(create["profile"]), profile)
        self.assertEqual(create["is_run_instantly"], "true")

    def test_recreate_without_profile_changes_nothing(self):
        cont = self._items()

        def extra(f):
            if f["method"] in ("upgrade_start", "upgrade"):
                return _err(103)
            if f["method"] == "export":
                return httpx.Response(200, content=b"not json", headers={"content-type": "text/plain"})
            return None
        handler, calls = _reader(extra)
        logs = []
        failed = asyncio.run(nascontainers.synology_update(
            _dsm(handler), [i for i in cont["items"] if i["name"] == "plex"], cont["projects"], logs.append,
            recreate_single=True, keep=lambda *a: None))
        self.assertEqual(failed, ["plex"])
        self.assertFalse(any(c["method"] in ("stop", "delete", "create") for c in calls))

    def test_package_container_untouched(self):
        cont = self._items()
        handler, calls = _reader()
        pkg = [i for i in cont["items"] if i["name"] == "synology-pkg"]
        failed = asyncio.run(nascontainers.synology_update(_dsm(handler), pkg, [], lambda _: None,
                                                           recreate_single=True, keep=lambda *a: None))
        self.assertEqual(failed, [])
        self.assertEqual(calls, [])


class TrueNasTest(unittest.TestCase):
    def _t(self, handler):
        t = nas.TrueNas("https://truenas.test", "key")
        t.c = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://truenas.test")
        return t

    def test_read_action_update(self):
        posts = []

        def handler(req):
            path = req.url.path
            if req.method == "GET" and path.endswith("/app"):
                return httpx.Response(200, json=[
                    {"name": "jellyfin", "state": "RUNNING", "upgrade_available": True, "version": "1.0.1",
                     "human_version": "10.9_1.0.1", "latest_version": "1.0.2",
                     "active_workloads": {"containers": 1, "container_details": [{"image": "jellyfin/jellyfin:10.9"}]}},
                    {"name": "pihole", "state": "STOPPED", "image_updates_available": True},
                    {"name": "broken", "state": "CRASHED"}])
            if req.method == "GET" and path.endswith("/core/get_jobs"):
                return httpx.Response(200, json=[{"state": "SUCCESS"}])
            posts.append((path.rsplit("/api/v2.0", 1)[-1], json.loads(req.content)))
            return httpx.Response(200, json=len(posts))

        async def run():
            t = self._t(handler)
            cont = await nascontainers.truenas_read(t)
            await nascontainers.truenas_action(t, "pihole", "restart", lambda _: None)
            failed = await nascontainers.truenas_update(t, [i for i in cont["items"] if i["update"]], lambda _: None)
            return cont, failed
        cont, failed = asyncio.run(run())
        self.assertTrue(cont["supported"])
        by = {i["name"]: i for i in cont["items"]}
        self.assertEqual(by["jellyfin"]["update_source"], "catalog")
        self.assertEqual(by["pihole"]["update_source"], "images")
        self.assertEqual(by["jellyfin"]["image"], "jellyfin/jellyfin:10.9")
        self.assertEqual([p["what"] for p in nascontainers.problems(cont)], ["container:broken"])
        self.assertEqual(failed, [])
        self.assertEqual(posts[0], ("/app/stop", "pihole"))
        self.assertEqual(posts[1], ("/app/start", "pihole"))
        self.assertEqual(posts[2], ("/app/upgrade", {"app_name": "jellyfin", "options": {}}))
        self.assertEqual(posts[3], ("/app/pull_images", {"name": "pihole", "options": {"redeploy": True}}))


class AutomationTest(unittest.TestCase):
    def test_summary_counts_containers(self):
        s = nas._upd_summary({"containers": [{"name": "plex"}], "packages": []})
        self.assertEqual(s["containers"], 1)
        self.assertIn("containers", nas.DEFAULT_AUTOMATION)
        self.assertEqual(nas.DEFAULT_AUTOMATION["containers"], "auto")   # ab 0.17.0 nach Stufe
        self.assertFalse(nas.DEFAULT_AUTOMATION["container_recreate"])


if __name__ == "__main__":
    unittest.main()
