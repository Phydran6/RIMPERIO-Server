"""Zusatzdienste aktualisieren (Open WebUI & Co.): Versionen, Auftraege, App-Endpunkte."""

import asyncio
import unittest
from unittest import mock

import httpx
from fastapi import HTTPException

from app import containers
from app.guard import BackupDecision
from app.routes import containers as container_routes
from app.routes import mobile


def _release(tag="v0.6.34", body="Neu: alles besser"):
    return httpx.Response(200, json={"tag_name": tag, "name": tag, "body": body,
                                     "html_url": "https://github.com/open-webui/open-webui/releases/tag/" + tag,
                                     "published_at": "2026-12-01T10:00:00Z"})


_RealClient = httpx.AsyncClient


class _Client:
    """Ersetzt httpx.AsyncClient durch einen mit festem Handler."""

    def __init__(self, handler):
        self.handler = handler

    def __call__(self, *args, **kwargs):
        kwargs.pop("transport", None)
        return _RealClient(transport=httpx.MockTransport(self.handler))


OPENWEBUI = {
    "name": "rimperio-ext-openwebui", "component": "openwebui", "origin": "upstream",
    "update_path": "image", "service": "openwebui",
    "image": "ghcr.io/open-webui/open-webui:main", "version_label": "",
    "source_repo": "open-webui/open-webui",
}


class VersionTests(unittest.TestCase):
    def test_clean_version(self):
        self.assertEqual(containers.clean_version("v0.6.32"), "0.6.32")
        self.assertEqual(containers.clean_version("n8n@1.2.3"), "1.2.3")
        self.assertEqual(containers.clean_version("2.27.1-alpine"), "2.27.1")
        self.assertEqual(containers.clean_version("main"), "")

    def test_is_newer(self):
        self.assertTrue(containers.is_newer("0.6.34", "0.6.32"))
        self.assertTrue(containers.is_newer("0.10.0", "0.9.9"))
        self.assertFalse(containers.is_newer("0.6.32", "0.6.32"))
        self.assertFalse(containers.is_newer("2.0", "2.0.0"))
        self.assertFalse(containers.is_newer("0.6.34", ""))       # unbekannt -> kein Update behaupten

    def test_label_only_when_it_is_a_version(self):
        self.assertEqual(containers._version_from_label({"org.opencontainers.image.version": "main"}), "")
        self.assertEqual(containers._version_from_label({"org.opencontainers.image.version": "v2.4.1"}), "2.4.1")

    def test_source_repo(self):
        self.assertEqual(containers._source_repo(
            "x/y:1", {"org.opencontainers.image.source": "https://github.com/acme/tool.git"}, "x"), "acme/tool")
        self.assertEqual(containers._source_repo("n8nio/n8n:latest", {}, "n8n"), "n8n-io/n8n")
        self.assertEqual(containers._source_repo("ghcr.io/foo/bar:main", {}, "bar"), "foo/bar")
        self.assertEqual(containers._source_repo("postgres:16", {}, "postgres"), "")

    def test_tracks_latest(self):
        self.assertTrue(containers.tracks_latest("ghcr.io/open-webui/open-webui:main", "0.6.34"))
        self.assertTrue(containers.tracks_latest("caddy:2-alpine", "2.9.1"))
        self.assertFalse(containers.tracks_latest("portainer/portainer-ce:lts", "2.33.0"))
        self.assertFalse(containers.tracks_latest("postgres:16", "17.2"))


class VersionInfoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        containers._release_cache.clear()
        containers._probe_cache.clear()

    async def test_openwebui_installed_and_latest(self):
        def handler(req: httpx.Request):
            if req.url.host == "openwebui":
                return httpx.Response(200, json={"version": "0.6.32"})
            if req.url.host == "api.github.com":
                self.assertTrue(req.url.path.endswith("/open-webui/open-webui/releases/latest"))
                return _release()
            return httpx.Response(404)

        with mock.patch.object(containers.httpx, "AsyncClient", _Client(handler)):
            info = await containers.version_info(dict(OPENWEBUI))
        self.assertEqual(info["installed"], "0.6.32")
        self.assertEqual(info["latest"], "0.6.34")
        self.assertTrue(info["newer"])
        self.assertIn("alles besser", info["notes"])
        self.assertIn("/releases/tag/v0.6.34", info["release_url"])

    async def test_rate_limit_is_explained_not_raised(self):
        def handler(req):
            if req.url.host == "openwebui":
                raise httpx.ConnectError("aus")
            return httpx.Response(403)

        with mock.patch.object(containers.httpx, "AsyncClient", _Client(handler)):
            info = await containers.version_info(dict(OPENWEBUI))
        self.assertEqual(info["installed"], "")
        self.assertFalse(info["newer"])
        self.assertIn("GITHUB_TOKEN", info["error"])

    async def test_lts_tag_shows_no_misleading_latest(self):
        item = {**OPENWEBUI, "component": "portainer", "image": "portainer/portainer-ce:lts",
                "source_repo": "portainer/portainer"}

        def handler(req):
            if req.url.host == "portainer":
                return httpx.Response(200, json={"Version": "2.27.9"})
            return _release("2.33.0")

        with mock.patch.object(containers.httpx, "AsyncClient", _Client(handler)):
            info = await containers.version_info(item)
        self.assertEqual(info["installed"], "2.27.9")
        self.assertEqual(info["latest"], "")
        self.assertEqual(info["newest_upstream"], "2.33.0")
        self.assertFalse(info["newer"])


class UnlabelledImageTests(unittest.IsolatedAsyncioTestCase):
    """docker-proxy ("nightly") und guacd (gar keine Angabe)."""

    def setUp(self):
        containers._release_cache.clear()
        containers._probe_cache.clear()

    async def test_docker_proxy_shows_build_date_and_haproxy(self):
        item = {"name": "rimperio-ext-docker-proxy", "component": "docker-proxy", "version_label": "",
                "image": "tecnativa/docker-socket-proxy:latest", "source_repo": ""}
        image = {"Created": "2026-12-20T02:55:58.795258389Z", "Config": {"Env": ["HAPROXY_VERSION=3.4.10"]}}
        with mock.patch.object(containers.dockerapi, "image_inspect", mock.AsyncMock(return_value=image)):
            info = await containers.version_info(item)
        self.assertEqual(info["installed"], "")          # HAProxy ist nicht die Version des Images
        self.assertEqual(info["base"], "HAProxy 3.4.10")
        self.assertEqual(info["build_date"], image["Created"])
        self.assertFalse(info["newer"])

    async def test_guacd_version_from_startup_log(self):
        line = b"guacd[1]: INFO:\tGuacamole proxy daemon (guacd) version 1.6.0 started\n"
        seen = {}

        def handler(req):
            if req.url.path == "/containers/rimperio-ext-guacd/json":
                return httpx.Response(200, json={"State": {"StartedAt": "2026-12-22T10:00:00.123456789Z"}})
            if req.url.path == "/containers/rimperio-ext-guacd/logs":
                seen.update(req.url.params)
                return httpx.Response(200, content=b"\x02\x00\x00\x00" + len(line).to_bytes(4, "big") + line)
            return httpx.Response(404)

        def client(*_, **kwargs):
            return _RealClient(transport=httpx.MockTransport(handler), base_url="http://docker")

        item = {"name": "rimperio-ext-guacd", "component": "guacd", "version_label": "",
                "image": "guacamole/guacd:latest", "source_repo": ""}
        with mock.patch.object(containers.httpx, "AsyncClient", client):
            info = await containers.version_info(item)
        self.assertEqual(info["installed"], "1.6.0")
        self.assertEqual(int(seen["until"]) - int(seen["since"]), 30)

    def test_placeholder_build_date_is_ignored(self):
        self.assertEqual(containers._build_date({"Created": "0001-01-01T00:00:00Z"}), "")
        self.assertEqual(containers._build_date({"Created": "1970-01-01T00:00:00Z"}), "")


class DockerProxyUpdateTests(unittest.IsolatedAsyncioTestCase):
    async def _pull(self, available):
        run = mock.AsyncMock(return_value=(True, "ok"))
        with mock.patch.object(containers.hostd, "available", return_value=True), \
                mock.patch.object(containers, "compose_run", run), \
                mock.patch.object(containers.asyncio, "sleep", mock.AsyncMock()), \
                mock.patch.object(containers.dockerapi, "available", available):
            await containers.pull_and_recreate("docker-proxy")
        return [call.args for call in run.call_args_list]

    async def test_update_waits_for_the_proxy(self):
        available = mock.AsyncMock(side_effect=[False, False, True])
        self.assertEqual(await self._pull(available), [("pull", "docker-proxy"), ("up", "docker-proxy")])
        self.assertEqual(available.await_count, 3)

    async def test_proxy_that_stays_away_is_an_error(self):
        with self.assertRaises(RuntimeError):
            await self._pull(mock.AsyncMock(return_value=False))

    async def test_stop_is_refused(self):
        with self.assertRaises(ValueError):
            await containers.lifecycle("docker-proxy", "stop")


class JobTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        containers._jobs.clear()

    async def _wait(self, component):
        for _ in range(100):
            if containers.job(component)["status"] != "running":
                return containers.job(component)
            await asyncio.sleep(0.01)
        self.fail("Auftrag wurde nicht fertig")

    async def test_update_runs_in_background(self):
        gate = asyncio.Event()
        finished = []

        async def pull(component):
            await gate.wait()
            return {"message": f"{component} läuft jetzt mit dem neueren Image.", "output": "pulled"}

        async def prepare():
            return {"created": True}

        async def finish(state):
            finished.append(state)

        with mock.patch.object(containers, "pull_and_recreate", pull):
            state = containers.start_update("openwebui", actor="admin", prepare=prepare, on_finish=finish)
            self.assertEqual(state["status"], "running")
            await asyncio.sleep(0.02)
            self.assertEqual(containers.job("openwebui")["step"], "pull")
            with self.assertRaises(ValueError):          # nicht zweimal gleichzeitig
                containers.start_update("openwebui", actor="admin")
            gate.set()
            done = await self._wait("openwebui")
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["pre_backup"], {"created": True})
        self.assertEqual(finished[0]["status"], "done")
        self.assertEqual([j["component"] for j in containers.jobs()], ["openwebui"])

    async def test_failed_backup_touches_nothing(self):
        pull = mock.AsyncMock()

        async def prepare():
            raise HTTPException(status_code=500, detail="Sicherung fehlgeschlagen: Platte voll")

        with mock.patch.object(containers, "pull_and_recreate", pull):
            containers.start_update("openwebui", actor="admin", prepare=prepare)
            done = await self._wait("openwebui")
        pull.assert_not_called()
        self.assertEqual(done["status"], "failed")
        self.assertIn("Platte voll", done["message"])

    def test_unknown_component(self):
        with self.assertRaises(ValueError):
            containers.start_update("irgendwas", actor="admin")


INVENTORY = {"available": True, "containers": [
    {**OPENWEBUI, "running": True},
    {"name": "rimperio-app-backend", "component": "backend", "origin": "rimperio",
     "update_path": "source", "service": "backend", "image": "rimperio/backend:local"},
]}


class BeginUpdateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        containers._jobs.clear()

    async def test_backup_question_is_required(self):
        with self.assertRaises(HTTPException) as ctx:
            await container_routes.begin_update("openwebui", BackupDecision(), actor="admin")
        self.assertEqual(ctx.exception.status_code, 400)

    async def test_source_built_container_is_refused(self):
        with mock.patch.object(containers, "inventory", mock.AsyncMock(return_value=INVENTORY)):
            with self.assertRaises(HTTPException) as ctx:
                await container_routes.begin_update("backend", BackupDecision(create=False), actor="admin")
        self.assertEqual(ctx.exception.status_code, 409)

    async def test_starts_job(self):
        with mock.patch.object(containers, "inventory", mock.AsyncMock(return_value=INVENTORY)), \
                mock.patch.object(containers, "probe_version", mock.AsyncMock(return_value="0.6.32")), \
                mock.patch.object(containers, "pull_and_recreate",
                                  mock.AsyncMock(return_value={"message": "ok", "output": ""})), \
                mock.patch.object(container_routes.journal, "fire") as fire:
            state = await container_routes.begin_update("openwebui", BackupDecision(create=False),
                                                        actor="admin", via=" (App)")
            self.assertEqual(state["status"], "running")
            for _ in range(100):
                if containers.job("openwebui")["status"] != "running":
                    break
                await asyncio.sleep(0.01)
        self.assertEqual(containers.job("openwebui")["status"], "done")
        kwargs = fire.call_args.kwargs
        self.assertEqual(kwargs["event"], "container.updated")
        self.assertEqual(kwargs["detail"]["version_before"], "0.6.32")
        self.assertIn("(App)", kwargs["message"])


class AppEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_compact_list(self):
        checked = {"available": True, "summary": "1 von 1 fremden Images haben ein Update.",
                   "updates_pending": ["rimperio-ext-openwebui"], "checked_at": 1.0,
                   "containers": [
                       {**OPENWEBUI, "running": True, "role": "KI", "update": {"update_available": True},
                        "version": {"installed": "0.6.32", "latest": "0.6.34", "newer": True,
                                    "release_url": "u", "notes": "n"}},
                       {**INVENTORY["containers"][1], "running": True},
                   ]}
        with mock.patch.object(containers, "check_updates", mock.AsyncMock(return_value=checked)):
            data = await mobile.app_containers(force=False, _=None)
        self.assertTrue(data["available"])
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertTrue(item["can_update"])
        self.assertTrue(item["update_available"])
        self.assertEqual((item["installed"], item["latest"]), ("0.6.32", "0.6.34"))
        self.assertEqual(data["own"][0]["component"], "backend")

    def test_capability(self):
        self.assertIn("server-containers", mobile.CAPABILITIES)


if __name__ == "__main__":
    unittest.main()
