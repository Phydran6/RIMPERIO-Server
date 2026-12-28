# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Module RMM, MDM, LogM (ohne Datenbank)
# ==============================================================================
"""Module ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import itertools
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import hostd, modules, status, watchdog
from app.models import Setting

ROOT = Path(__file__).resolve().parents[3]


class FakeDb:
    """Gerade genug Sitzung fuer load_state/store_state."""

    def __init__(self, value=None):
        self.row = Setting(key=modules.SETTING_KEY, value=value) if value is not None else None
        self.commits = 0

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.row)

    def add(self, row):
        self.row = row

    async def commit(self):
        self.commits += 1


def all_paths() -> set:
    """Alle Pfade der App, auch die eingebundener Router (HTTP und WebSocket)."""
    from app.main import app
    out, todo = set(), list(app.routes)
    while todo:
        route = todo.pop()
        inner = getattr(route, "original_router", None)
        if inner is not None:
            todo.extend(inner.routes)
        elif getattr(route, "path", None):
            out.add(re.sub(r"\{[^}]+\}", "x", route.path).rstrip("/") or "/")
    return out


class ModulesCase(unittest.TestCase):
    def setUp(self):
        modules._active = None
        self.addCleanup(setattr, modules, "_active", None)

    def env(self, value):
        patch = mock.patch.dict(os.environ, {"RIMPERIO_MODULES": value})
        patch.start()
        self.addCleanup(patch.stop)


class Parse(ModulesCase):
    def test_empty_means_all(self):
        for value in ("", None, "  ", "all", "alle", "quatsch"):
            self.assertEqual(modules.parse(value), frozenset(modules.ALL), value)

    def test_every_combination(self):
        for n in (1, 2, 3):
            for combo in itertools.combinations(modules.ALL, n):
                self.assertEqual(modules.parse(modules.env_text(combo)), frozenset(combo))

    def test_spellings(self):
        self.assertEqual(modules.parse("LogM, RMM"), {"logs", "rmm"})
        self.assertEqual(modules.parse("log+mdm"), {"logs", "mdm"})

    def test_strict_from_ui(self):
        with self.assertRaises(ValueError):
            modules.normalize([])
        with self.assertRaises(ValueError):
            modules.normalize(["rmm", "crm"])

    def test_default_is_all(self):
        self.env("")
        self.assertTrue(modules.active("rmm") and modules.active("mdm") and modules.active("logs"))


class State(ModulesCase):
    def load(self, db):
        return asyncio.run(modules.load_state(db))

    def test_first_start_takes_env(self):
        self.env("mdm")
        db = FakeDb()
        self.assertEqual(self.load(db), {"mdm"})
        self.assertEqual(db.row.value, {"enabled": ["mdm"], "env_seen": "mdm"})
        self.assertFalse(modules.active("rmm", "logs"))

    def test_existing_installation_keeps_everything(self):
        self.env("")
        self.assertEqual(self.load(FakeDb()), set(modules.ALL))

    def test_standby_follows_without_writing(self):
        self.env("")
        db = FakeDb({"enabled": ["logs"], "env_seen": ""})
        asyncio.run(modules.read_state(db))
        self.assertEqual((modules.enabled(), db.commits), ({"logs"}, 0))
        asyncio.run(modules.read_state(FakeDb()))          # nichts gespeichert: bleibt
        self.assertEqual(modules.enabled(), {"logs"})

    def test_ui_choice_survives_restart(self):
        self.env("rmm,mdm,logs")
        db = FakeDb({"enabled": ["rmm"], "env_seen": "rmm,mdm,logs"})
        self.assertEqual(self.load(db), {"rmm"})
        self.assertEqual(db.commits, 0)

    def test_changed_env_wins(self):
        self.env("logs,rmm")
        db = FakeDb({"enabled": ["mdm"], "env_seen": "mdm"})
        self.assertEqual(self.load(db), {"rmm", "logs"})
        self.assertEqual(db.row.value["env_seen"], "rmm,logs")

    def test_store(self):
        db = FakeDb({"enabled": ["mdm"], "env_seen": "mdm"})
        asyncio.run(modules.store_state(db, ["logs", "rmm"]))
        self.assertEqual(db.row.value, {"enabled": ["rmm", "logs"], "env_seen": "mdm"})
        self.assertFalse(modules.active("mdm"))


class Gate(ModulesCase):
    OPEN = ("/api/auth/login", "/api/health/ready", "/api/users", "/api/settings", "/api/backups/jobs",
            "/api/updates/status", "/api/modules", "/api/notifications", "/api/app/bootstrap",
            "/api/rmm/agent/checkin", "/api/rmm/agent/enroll", "/api/rmm/agent/unregister",
            "/api/agents/decommission", "/api/cluster/status")

    def test_open_paths(self):
        for only in modules.ALL:
            modules._set_active([only])
            for path in self.OPEN:
                self.assertIsNone(modules.blocked(path), f"{path} mit {only}")

    def test_all_active_blocks_nothing(self):
        modules._set_active(modules.ALL)
        paths = all_paths()
        self.assertGreater(len(paths), 500)
        for path in paths:
            self.assertIsNone(modules.blocked(path), path)

    def expect(self, active, allowed, denied):
        modules._set_active(active)
        for path in allowed:
            self.assertIsNone(modules.blocked(path), f"{path} muss offen sein ({active})")
        for path in denied:
            self.assertIsNotNone(modules.blocked(path), f"{path} muss zu sein ({active})")

    RMM_ONLY = ("/api/rmm/agents", "/api/rmm/agents/abc/commands", "/api/patching/overview", "/api/snmp/devices",
                "/api/pve/console/ws", "/api/nas", "/api/fritzbox/3", "/api/remote/abc/sessions",
                "/api/discovery/devices", "/api/app/patching/summary", "/api/dsm/packages")
    MDM_ONLY = ("/api/mdm/devices", "/api/family", "/api/family/children/3", "/api/mdm/android/checkin",
                "/.well-known/com.apple.remotemanagement")
    LOGS_ONLY = ("/api/logs", "/api/logs/stats", "/api/log-handling/rules", "/api/agents/ingest",
                 "/api/rmm/agent/logs", "/api/webhooks", "/api/webhook/abc/call", "/api/app/logs")

    def test_rmm(self):
        self.expect(["rmm"], self.RMM_ONLY + ("/api/agent-tokens", "/api/rmm/alerts", "/api/agents"),
                    self.MDM_ONLY + self.LOGS_ONLY)

    def test_mdm(self):
        self.expect(["mdm"], self.MDM_ONLY + ("/api/rmm/alerts", "/api/rmm/alerts/ack"),
                    self.RMM_ONLY + self.LOGS_ONLY + ("/api/agent-tokens", "/api/agents"))

    def test_logs(self):
        self.expect(["logs"], self.LOGS_ONLY + ("/api/agent-tokens", "/api/agents", "/api/rmm/settings/logs"),
                    self.RMM_ONLY + self.MDM_ONLY + ("/api/rmm/alerts",))

    def test_pairs(self):
        self.expect(["rmm", "mdm"], self.RMM_ONLY + self.MDM_ONLY, self.LOGS_ONLY)
        self.expect(["mdm", "logs"], self.MDM_ONLY + self.LOGS_ONLY, self.RMM_ONLY)

    def test_similar_names_stay_open(self):
        modules._set_active(["mdm"])
        for path in ("/api/logsomething", "/api/nasty", "/api/settings/logs/all"):
            self.assertIsNone(modules.blocked(path), path)

    def test_devices_get_retry_people_get_403(self):
        """404/401/403 heisst fuer Agents und Handys "abgemeldet" - darum 503."""
        modules._set_active(["rmm"])
        for path in ("/api/agents/ingest", "/api/rmm/agent/logs", "/api/mdm/android/checkin", "/api/mdm/apple/checkin"):
            self.assertEqual(modules.blocked(path)[0], 503, path)
        for path in ("/api/logs", "/api/mdm/devices"):
            self.assertEqual(modules.blocked(path)[0], 403, path)

    def test_middleware(self):
        async def call(path, kind="http"):
            sent, passed = [], []

            async def app(scope, receive, send):
                passed.append(scope["path"])

            async def receive():
                return {"type": "websocket.connect"}

            async def send(message):
                sent.append(message)
            await modules.ModuleGateMiddleware(app)({"type": kind, "path": path}, receive, send)
            return sent, passed

        modules._set_active(["rmm"])
        sent, passed = asyncio.run(call("/api/agents/ingest"))
        self.assertFalse(passed)
        self.assertEqual(sent[0]["status"], 503)
        self.assertIn(b"retry-after", dict(sent[0]["headers"]))
        self.assertIn("LogM", sent[1]["body"].decode("utf-8"))
        sent, passed = asyncio.run(call("/api/rmm/agents"))
        self.assertEqual((sent, passed), ([], ["/api/rmm/agents"]))
        modules._set_active(["logs"])
        sent, passed = asyncio.run(call("/api/pve/console/ws", "websocket"))
        self.assertFalse(passed)
        self.assertEqual(sent[0]["type"], "websocket.close")

    def test_middleware_is_installed(self):
        from app.main import app
        self.assertIn(modules.ModuleGateMiddleware, [m.cls for m in app.user_middleware])

    def test_every_rule_matches_a_route(self):
        """Eine umbenannte Route faellt hier auf statt unbemerkt offen zu bleiben."""
        paths = all_paths()
        for pattern, _mods, _device in modules._RULES:
            self.assertTrue(any(pattern.fullmatch(p) for p in paths), pattern.pattern)


class Background(ModulesCase):
    def test_waits_until_enabled(self):
        async def run():
            modules._set_active(["mdm"])
            with mock.patch.object(modules, "WAIT_SECONDS", 0.01):
                task = asyncio.create_task(modules.wait_active("rmm"))
                await asyncio.sleep(0.05)
                self.assertFalse(task.done())
                modules._set_active(["rmm"])
                await asyncio.wait_for(task, 1)
        asyncio.run(run())

    def test_watchdog_silent_while_off(self):
        self.addCleanup(setattr, watchdog, "_logs_since", watchdog._logs_since)
        watchdog._state["silent"] = True
        watchdog._logs_paused()
        self.assertNotIn("silence", watchdog.problems())
        self.assertLess(datetime.utcnow() - watchdog._logs_since, timedelta(seconds=5))

    def test_status_shows_module_off_not_broken(self):
        modules._set_active(["mdm"])
        for probe in (status.probe_syslog, status.probe_guacd, status.probe_ingest):
            self.assertEqual(asyncio.run(probe()).status, "skip")


class Containers(ModulesCase):
    def test_env_values(self):
        self.assertEqual(modules.env_values(["mdm"]), {
            "RIMPERIO_MODULES": "mdm", "RIMPERIO_SYSLOG_REPLICAS": "0", "RIMPERIO_GUACD_REPLICAS": "0"})
        self.assertEqual(modules.env_values(modules.ALL)["RIMPERIO_SYSLOG_REPLICAS"], "1")

    def test_compose_knows_the_keys(self):
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("RIMPERIO_MODULES: ${RIMPERIO_MODULES:-}", text)
        for _service, key in modules.CONTAINERS.values():
            self.assertIn("replicas: ${%s:-1}" % key, text)

    def test_apply(self):
        calls = []

        async def fake_call(action, timeout=0, **params):
            calls.append((action, params["values"]))

        async def fake_run(op, service, **_kw):
            calls.append((op, service))
            return True, ""
        modules._set_active(["rmm"])
        with mock.patch.object(hostd, "call", fake_call), mock.patch("app.containers.compose_run", fake_run):
            self.assertEqual(asyncio.run(modules.apply_containers()), "")
        self.assertEqual(calls[0][1]["RIMPERIO_SYSLOG_REPLICAS"], "0")
        self.assertEqual({c[1] for c in calls[1:]}, {"syslog", "guacd"})

    def test_host_helper_refuses(self):
        async def refuse(*_a, **_k):
            raise hostd.HostdError("alt")
        with mock.patch.object(hostd, "call", refuse):
            self.assertIn("alt", asyncio.run(modules.apply_containers()))
        self.assertFalse(modules.container_state()["running"])


class App(ModulesCase):
    def test_capabilities(self):
        from app.routes.mobile import CAPABILITIES
        modules._set_active(modules.ALL)
        self.assertEqual(modules.filter_capabilities(CAPABILITIES), CAPABILITIES)
        modules._set_active(["mdm"])
        caps = modules.filter_capabilities(CAPABILITIES)
        for name in ("mdm", "family", "rmm-alerts", "notifications", "server-update", "backup-jobs"):
            self.assertIn(name, caps)
        for name in ("nas", "rdp", "patch-install", "hypervisors", "log-tail", "snmp-status", "agent-update"):
            self.assertNotIn(name, caps)
        modules._set_active(["logs"])
        caps = modules.filter_capabilities(CAPABILITIES)
        self.assertIn("log-tail", caps)
        self.assertNotIn("mdm", caps)
        self.assertNotIn("rmm-alerts", caps)

    def test_agent_is_told_to_stop_sending_logs(self):
        from app import rmm
        agent = SimpleNamespace(extra_data={})
        shipping = {"enabled": True, "min_level": "info"}
        modules._set_active(["rmm"])
        self.assertFalse(rmm.logs_for_agent(agent, shipping)["enabled"])
        modules._set_active(["rmm", "logs"])
        self.assertTrue(rmm.logs_for_agent(agent, shipping)["enabled"])


@unittest.skipUnless(shutil.which("bash") and (ROOT / "install.sh").exists(), "braucht bash und install.sh")
class Installer(ModulesCase):
    """install.sh --modules schreibt genau das, was die Oberflaeche schreibt."""

    def run_sh(self, script, env_text=""):
        source = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertTrue(source.rstrip().endswith('main "$@"'))
        source = source.rstrip()[:-len('main "$@"')]
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(env_text, encoding="utf-8")
            lib = Path(tmp) / "lib.sh"
            lib.write_text(source, encoding="utf-8")
            done = subprocess.run(
                ["bash", "-c", f'source "$0"; INSTALL_DIR="{tmp}"; {script}', str(lib)],
                capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
                env={"PATH": os.environ["PATH"], "LANG": "C.UTF-8"})
            values = dict(line.split("=", 1) for line in env_file.read_text(encoding="utf-8").splitlines() if "=" in line)
        return done, values

    def test_every_combination(self):
        for n in (1, 2, 3):
            for combo in itertools.combinations(modules.ALL, n):
                given = ",".join("LogM" if m == "logs" else m for m in reversed(combo))
                done, values = self.run_sh(f'parse_args install --modules "{given}" -y; choose_modules; '
                                           "apply_instance_config")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual({k: values.get(k) for k in modules.env_values(combo)}, modules.env_values(combo))

    def test_default_is_all(self):
        _done, values = self.run_sh("parse_args install -y; choose_modules; apply_instance_config")
        self.assertEqual(values["RIMPERIO_MODULES"], "rmm,mdm,logs")

    def test_reinstall_keeps_choice(self):
        _done, values = self.run_sh("parse_args install -y; choose_modules; apply_instance_config",
                                    "A=1\nRIMPERIO_MODULES=mdm\n")
        self.assertEqual((values["RIMPERIO_MODULES"], values["A"]), ("mdm", "1"))

    def test_update_without_option_changes_nothing(self):
        _done, values = self.run_sh("parse_args update -y; apply_instance_config", "RIMPERIO_MODULES=mdm\n")
        self.assertEqual(values["RIMPERIO_MODULES"], "mdm")
        self.assertNotIn("RIMPERIO_SYSLOG_REPLICAS", values)

    def test_typo_stops(self):
        for wrong in ("rmm,crm", ",", ""):
            done, values = self.run_sh(f'parse_args install --modules "{wrong}" -y; choose_modules; '
                                       "apply_instance_config")
            self.assertNotEqual(done.returncode, 0, wrong)
            self.assertNotIn("RIMPERIO_MODULES", values)


if __name__ == "__main__":
    unittest.main()
