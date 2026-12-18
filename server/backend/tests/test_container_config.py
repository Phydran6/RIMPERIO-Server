"""Compose-Anpassungen der Zusatzdienste (app/container_config.py) und ihre Endpunkte."""

import asyncio
import json
import unittest
from unittest import mock

from fastapi import HTTPException

from app import container_config as cc
from app import containers, hostexec
from app.routes import containers as container_routes
from app.routes import mobile

BASE = "/opt/rimperio"
OVERRIDE = f"{BASE}/docker-compose.override.yml"


class FakeHost:
    """Dateien und docker compose auf dem Host - so weit, wie das Modul sie braucht."""

    def __init__(self, files=None, config_ok=True, up_ok=True, states=None):
        self.files = dict(files or {})
        self.config_ok = config_ok
        self.up_ok = up_ok
        self.states = list(states or [("running", "")])
        self.commands = []

    async def read(self, path, timeout=10.0):
        return self.files.get(path)

    async def write(self, path, content, mode="0644", timeout=20.0):
        self.files[path] = content
        return hostexec.HostResult(ok=True, returncode=0, stdout="", stderr="")

    async def run(self, command, timeout=60.0, input_text=None):
        self.commands.append(command)
        result = lambda ok, out="": hostexec.HostResult(ok=ok, returncode=0 if ok else 1, stdout=out, stderr="")
        if command[:2] == ["rm", "-f"]:
            self.files.pop(command[2], None)
            return result(True)
        script = command[-1] if command[0] == "sh" else ""
        if "config' '--quiet'" in script:
            if self.config_ok:
                return result(True)
            return result(False, f"services.postgres.mem_limit invalid in {BASE}/data/compose-override.candidate.yml")
        if "'--no-interpolate'" in script:
            return result(True, json.dumps({"services": {"postgres": {
                "image": "postgres:${POSTGRES_VERSION:-17}-alpine",
                "environment": {"POSTGRES_PASSWORD": "geheim", "TZ": "Europe/Berlin"}}}}))
        if "'up' '-d'" in script:
            return result(self.up_ok, "Container recreated" if self.up_ok else "Error: bad option")
        if "'ps' '-a'" in script:
            state, health = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return result(True, json.dumps({"Service": "postgres", "State": state, "Health": health}))
        return result(True)

    def patches(self):
        return [
            mock.patch.object(hostexec, "nsenter_available", return_value=True),
            mock.patch.object(hostexec, "host_paths", return_value={
                "install_dir": BASE, "state_dir": f"{BASE}/data"}),
            mock.patch.object(hostexec, "read_host_file", side_effect=self.read),
            mock.patch.object(hostexec, "write_host_file", side_effect=self.write),
            mock.patch.object(hostexec, "run_host", side_effect=self.run),
            mock.patch.object(cc.asyncio, "sleep", new=mock.AsyncMock()),
        ]

    def __enter__(self):
        self._p = self.patches()
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._p):
            p.stop()

    def scripts(self):
        return [c[-1] for c in self.commands if c[0] == "sh"]


def run(coro):
    return asyncio.run(coro)


class ParseTests(unittest.TestCase):
    def test_plain_and_wrapped(self):
        self.assertEqual(cc.parse_section("mem_limit: 1g\n", "postgres"), {"mem_limit": "1g"})
        self.assertEqual(cc.parse_section("postgres:\n  mem_limit: 1g\n", "postgres"), {"mem_limit": "1g"})
        self.assertEqual(cc.parse_section("services:\n  postgres:\n    mem_limit: 1g\n", "postgres"),
                         {"mem_limit": "1g"})
        self.assertIsNone(cc.parse_section("  \n# nur Kommentar\n", "postgres"))

    def test_rejects_other_service_and_bad_input(self):
        with self.assertRaises(cc.ConfigError):
            cc.parse_section("services:\n  caddy:\n    mem_limit: 1g\n", "postgres")
        with self.assertRaises(cc.ConfigError) as ctx:
            cc.parse_section("environment:\n  - A\n B: [\n", "postgres")
        self.assertIn("Zeile", str(ctx.exception))
        with self.assertRaises(cc.ConfigError):
            cc.parse_section("- nur\n- eine Liste\n", "postgres")
        with self.assertRaises(cc.ConfigError):
            cc.parse_section("x" * (cc.MAX_BYTES + 1), "postgres")

    def test_protected_keys(self):
        for text in ("container_name: anders\n", "profiles: [x]\n",
                     "labels:\n  de.rimperio.component: x\n", "labels:\n  - de.rimperio.origin=foreign\n",
                     "labels: !reset {}\n"):
            with self.subTest(text=text), self.assertRaises(cc.ConfigError):
                cc.parse_section(text, "postgres")
        self.assertEqual(cc.parse_section("labels:\n  mein.label: ja\n", "postgres"),
                         {"labels": {"mein.label": "ja"}})

    def test_compose_tags_survive(self):
        text = 'ports: !override\n  - "127.0.0.1:5433:5432"\nhealthcheck: !reset null\n'
        section = cc.parse_section(text, "postgres")
        self.assertEqual(section["ports"], cc.ComposeTag("!override", ["127.0.0.1:5433:5432"]))
        dumped = cc.dump(section)
        self.assertIn("!override", dumped)
        self.assertIn("!reset", dumped)
        self.assertEqual(cc.load(dumped), section)

    def test_merge_document_keeps_other_services(self):
        doc = {"services": {"caddy": {"mem_limit": "256m"}}, "volumes": {"x": {}}}
        merged = cc.merge_document(doc, "postgres", {"mem_limit": "1g"})
        self.assertEqual(merged["services"], {"caddy": {"mem_limit": "256m"}, "postgres": {"mem_limit": "1g"}})
        self.assertEqual(cc.merge_document(merged, "postgres", None)["services"], {"caddy": {"mem_limit": "256m"}})
        self.assertEqual(cc.merge_document({"services": {"postgres": {"a": 1}}}, "postgres", None), {})

    def test_mask_secrets(self):
        masked = cc.mask_secrets({"environment": {"POSTGRES_PASSWORD": "geheim", "TZ": "UTC",
                                                  "N8N_PASSWORD": "${N8N_PASSWORD}"}})
        self.assertEqual(masked["environment"]["POSTGRES_PASSWORD"], "••••••")
        self.assertEqual(masked["environment"]["TZ"], "UTC")
        self.assertEqual(masked["environment"]["N8N_PASSWORD"], "${N8N_PASSWORD}")
        self.assertEqual(cc.mask_secrets({"environment": ["API_TOKEN=abc", "A=b"]})["environment"],
                         ["API_TOKEN=••••••", "A=b"])

    def test_only_foreign_services(self):
        for component in ("backend", "frontend", "syslog", "unbekannt"):
            with self.subTest(component=component), self.assertRaises(cc.ConfigError):
                cc._service(component)
        self.assertEqual(cc._service("postgres"), "postgres")


class HostTests(unittest.TestCase):
    def env(self, compose_file="docker-compose.yml:server/deploy/optional.yml"):
        return {f"{BASE}/.env": f"DB_PASSWORD=x\nCOMPOSE_FILE={compose_file}\n"}

    def test_read_shows_section_and_effective(self):
        files = {**self.env(), OVERRIDE: "services:\n  postgres:\n    mem_limit: 1g\n  caddy:\n    x: 1\n"}
        with FakeHost(files) as host:
            data = run(cc.read("postgres"))
        self.assertEqual(data["content"], "mem_limit: 1g\n")
        self.assertTrue(data["customized"])
        self.assertIn("••••••", data["effective"])
        self.assertNotIn("geheim", data["effective"])
        # Die Anpassungsdatei ist Teil der -f-Liste, auch wenn COMPOSE_FILE sie nicht nennt.
        self.assertTrue(any("'-f' 'docker-compose.override.yml'" in s for s in host.scripts()))

    def test_save_checks_backs_up_and_lists_file(self):
        files = {**self.env(), OVERRIDE: "services:\n  caddy:\n    mem_limit: 256m\n"}
        with FakeHost(files) as host:
            res = run(cc.save("postgres", "environment:\n  TZ: Europe/Berlin\n"))
        self.assertTrue(res["changed"])
        written = cc.load(host.files[OVERRIDE])
        self.assertEqual(written["services"]["postgres"], {"environment": {"TZ": "Europe/Berlin"}})
        self.assertEqual(written["services"]["caddy"], {"mem_limit": "256m"})
        self.assertTrue(host.files[OVERRIDE].startswith("# Von RIMPERIO verwaltet"))
        self.assertIn("COMPOSE_FILE=docker-compose.yml:server/deploy/optional.yml:docker-compose.override.yml",
                      host.files[f"{BASE}/.env"])
        self.assertTrue(res["backup"].startswith(f"{BASE}/data/compose-overrides/"))
        self.assertEqual(host.files[res["backup"]], "services:\n  caddy:\n    mem_limit: 256m\n")
        check = next(s for s in host.scripts() if "'--quiet'" in s)
        self.assertIn("compose-override.candidate.yml", check)
        self.assertNotIn(f"{BASE}/data/compose-override.candidate.yml", host.files)   # aufgeraeumt

    def test_rejected_config_writes_nothing(self):
        files = self.env()
        with FakeHost(files, config_ok=False) as host:
            with self.assertRaises(cc.ConfigError) as ctx:
                run(cc.save("postgres", "mem_limit: viel\n"))
        self.assertIn(cc.OVERRIDE_NAME, str(ctx.exception))
        self.assertNotIn("candidate", str(ctx.exception))
        self.assertNotIn(OVERRIDE, host.files)
        self.assertNotIn("override", host.files[f"{BASE}/.env"])

    def test_empty_removes_file_and_listing(self):
        files = {**self.env("docker-compose.yml:docker-compose.override.yml"),
                 OVERRIDE: "services:\n  postgres:\n    mem_limit: 1g\n"}
        with FakeHost(files) as host:
            res = run(cc.save("postgres", ""))
        self.assertFalse(res["customized"])
        self.assertNotIn(OVERRIDE, host.files)
        self.assertIn("COMPOSE_FILE=docker-compose.yml\n", host.files[f"{BASE}/.env"])

    def test_without_compose_file_env_untouched(self):
        files = {f"{BASE}/.env": "DB_PASSWORD=x\n"}
        with FakeHost(files) as host:
            run(cc.save("postgres", "mem_limit: 1g\n"))
        self.assertEqual(host.files[f"{BASE}/.env"], "DB_PASSWORD=x\n")
        self.assertIn(OVERRIDE, host.files)

    def test_unchanged_is_noop(self):
        with FakeHost(self.env()) as host:
            run(cc.save("postgres", "mem_limit: 1g\n"))
            res = run(cc.save("postgres", "mem_limit: 1g\n"))
        self.assertFalse(res["changed"])

    def test_apply_ok(self):
        with FakeHost(self.env(), states=[("running", "starting"), ("running", "healthy")]) as host:
            res = run(cc.apply("postgres", None))
        self.assertIn("neuen Einstellung", res["message"])
        up = [s for s in host.scripts() if "'up' '-d'" in s]
        self.assertEqual(len(up), 1)
        self.assertIn("'--no-deps' 'postgres'", up[0])

    def test_apply_rolls_back_when_container_dies(self):
        previous = "services:\n  caddy:\n    mem_limit: 256m\n"
        files = {**self.env(), OVERRIDE: "services:\n  postgres:\n    command: kaputt\n"}
        with FakeHost(files, states=[("restarting", "")]) as host:
            with self.assertRaises(RuntimeError) as ctx:
                run(cc.apply("postgres", previous))
        self.assertIn("alte Stand ist zurück", str(ctx.exception))
        self.assertEqual(host.files[OVERRIDE], previous)
        self.assertEqual(len([s for s in host.scripts() if "'up' '-d'" in s]), 2)

    def test_apply_rollback_removes_new_file(self):
        files = {**self.env(), OVERRIDE: "services:\n  postgres:\n    command: kaputt\n"}
        with FakeHost(files, up_ok=False) as host:
            with self.assertRaises(RuntimeError):
                run(cc.apply("postgres", None))
        self.assertNotIn(OVERRIDE, host.files)


class RouteTests(unittest.TestCase):
    def setUp(self):
        containers._jobs.clear()

    def test_app_item_flag_and_capability(self):
        item = {"name": "rimperio-ext-postgres", "component": "postgres", "origin": "upstream",
                "update_path": "image", "service": "postgres", "image": "postgres:17-alpine"}
        self.assertTrue(mobile._app_container(item)["can_configure"])
        self.assertFalse(mobile._app_container({**item, "component": "backend"})["can_configure"])
        self.assertIn("container-config", mobile.CAPABILITIES)

    def test_errors_map_to_http(self):
        async def go():
            with self.assertRaises(HTTPException) as ctx:
                await container_routes.read_config("backend")
            return ctx.exception.status_code
        with FakeHost({}):
            self.assertEqual(run(go()), 422)

    def test_save_and_apply_starts_config_job(self):
        files = {f"{BASE}/.env": "COMPOSE_FILE=docker-compose.yml\n"}

        async def go():
            with mock.patch.object(container_routes.journal, "fire"):
                res = await container_routes.save_config("postgres", "mem_limit: 1g\n", True,
                                                         actor="admin", source_ip="127.0.0.1", via=" (App)")
                await asyncio.gather(*list(containers._tasks))
            return res

        with FakeHost(files):
            res = run(go())
        self.assertTrue(res["saved"])
        self.assertEqual(res["job"]["kind"], "config")
        self.assertEqual(res["job"]["step"], "apply")
        self.assertEqual(containers.job("postgres")["status"], "done")

    def test_save_refused_while_job_runs(self):
        containers._jobs["postgres"] = {"component": "postgres", "status": "running", "started_at": 0}

        async def go():
            with self.assertRaises(HTTPException) as ctx:
                await container_routes.save_config("postgres", "mem_limit: 1g\n", True,
                                                   actor="admin", source_ip="")
            return ctx.exception.status_code
        with FakeHost({f"{BASE}/.env": ""}):
            self.assertEqual(run(go()), 422)


if __name__ == "__main__":
    unittest.main()
