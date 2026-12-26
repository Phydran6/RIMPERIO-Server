# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Dienste einstufen, festgehaltene Sicherungen neu pruefen
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import ai, journal, notify, patchmgmt as pm, svcrating, systemlist
from app.models import Agent, PatchRun, SystemList

AGENT = Agent(id=1, agent_uid="u1", hostname="web01", platform="linux")


def svc(name):
    return {"kind": "service", "name": name, "label": name}


def listing(names, confirmed=None, **kw):
    done = confirmed is not None
    return SystemList(agent_id=1, detected=[svc(n) for n in names], detected_at=datetime.utcnow(),
                      confirmed=[svc(n) for n in confirmed or []], status="confirmed" if done else "pending",
                      confirmed_at=datetime.utcnow() if done else None, **kw)


def confirm(sl, **kw):
    with mock.patch.object(systemlist, "get", mock.AsyncMock(return_value=sl)), \
            mock.patch.object(notify, "resolve", mock.AsyncMock()), mock.patch.object(journal, "fire"):
        asyncio.run(systemlist.confirm(None, AGENT, "admin", **kw))
    return [e["name"] for e in sl.confirmed]


def important(sl):
    return {e["name"]: (e["important"], e["source"]) for e in systemlist.public(sl, AGENT)["detected"]}


class RuleTests(unittest.TestCase):
    def test_groups(self):
        for name, want in {
            "user@1000.service": "short", "sshd@3-10.0.0.1:22.service": "short", "packagekit.service": "short",
            "systemd-hostnamed.service": "short", "run-u12.service": "short",
            "ssh.service": "important", "nginx.service": "important", "postgresql@16-main.service": "important",
            "docker.service": "important", "php8.3-fpm.service": "important", "pveproxy.service": "important",
            "systemd-networkd.service": "important", "NetworkManager.service": "important",
            "getty@tty1.service": "base", "systemd-journald.service": "base", "dbus.service": "base",
            "meineapp.service": "unknown", "user-api.service": "unknown", "runner.service": "unknown",
        }.items():
            self.assertEqual(svcrating.group(name), want, name)

    def test_windows_user_services_are_short(self):
        self.assertEqual(svcrating.group("CDPUserSvc_4a1f2", True), "short")
        self.assertEqual(svcrating.group("MSSQLSERVER", True), "unknown")

    def test_ai_answer_only_clear_false_counts(self):
        out = svcrating.read_answer({"items": [{"name": "a", "important": False, "reason": "x"},
                                               {"name": "b", "important": "false"}]}, ["a", "b", "c"])
        self.assertEqual([out[n]["important"] for n in "abc"], [False, True, True])
        with self.assertRaises(ValueError):
            svcrating.read_answer(None, ["a"])


class ChoiceTests(unittest.TestCase):
    NAMES = ["nginx.service", "user@1000.service", "app.service"]

    def test_old_confirmed_list_is_filtered(self):
        sl = listing(self.NAMES, self.NAMES)
        self.assertEqual([e["name"] for e in systemlist.confirmed_systems(sl, False)],
                         ["nginx.service", "app.service"])
        self.assertEqual(systemlist.public(sl, AGENT)["new"], [])

    def test_manual_choice_wins_and_survives_new_detection(self):
        sl = listing(self.NAMES)
        self.assertEqual(confirm(sl, exclude=[svc("nginx.service")], include=[svc("user@1000.service"), svc("app.service")]),
                         ["user@1000.service", "app.service"])
        sl.detected = [svc(n) for n in [*self.NAMES, "neu.service"]]
        self.assertEqual(important(sl), {
            "nginx.service": (False, "manual"), "user@1000.service": (True, "manual"),
            "app.service": (True, "default"), "neu.service": (True, "default")})
        self.assertEqual([e["name"] for e in systemlist.public(sl, AGENT)["new"]], ["neu.service"])
        optional, short = self.unimportant(sl, self.NAMES)
        self.assertEqual((optional, short), ({"nginx.service"}, {"nginx.service"}))

    def unimportant(self, sl, names):
        with mock.patch.object(systemlist, "get", mock.AsyncMock(return_value=sl)):
            return asyncio.run(systemlist.unimportant(None, AGENT, names))

    def test_old_app_ticks_everything(self):
        self.assertEqual(confirm(listing(self.NAMES), exclude=[]), ["nginx.service", "app.service"])

    def test_confirmed_service_stays_even_if_ai_changes_its_mind(self):
        sl = listing(self.NAMES)
        confirm(sl, exclude=[], include=[svc("nginx.service"), svc("app.service")])
        sl.rating = {**sl.rating, "ai": {"app.service": {"important": False, "reason": "x"}}}
        self.assertTrue(important(sl)["app.service"][0])

    def test_ai_rates_unknown_services_only(self):
        sl = listing(self.NAMES)
        ask = mock.AsyncMock(return_value={"answer": '{"items":[{"name":"app.service","important":false,"reason":"Test"}]}'})

        class DB:
            async def execute(self, *_):
                return mock.Mock(scalars=lambda: mock.Mock(all=lambda: [sl]))

            async def get(self, *_):
                return AGENT
        with mock.patch.object(pm, "policy_for", mock.AsyncMock(return_value=(None, pm.effective_settings(None)))), \
                mock.patch.object(ai, "load_config", mock.AsyncMock(return_value={"x": 1})), \
                mock.patch.object(ai, "available", return_value=True), \
                mock.patch.object(ai, "ask_text", ask), mock.patch.object(journal, "fire"):
            self.assertTrue(asyncio.run(systemlist.rate_unknown(DB())))
            self.assertFalse(asyncio.run(systemlist.rate_unknown(DB())))
        self.assertNotIn("nginx", ask.call_args.args[2])
        self.assertEqual(important(sl)["app.service"], (False, "ai"))


class HealthTests(unittest.TestCase):
    def test_unimportant_may_stop_but_not_fail(self):
        s = pm.effective_settings(None)
        before = {"running": ["user@1000.service", "dbus.service", "nginx.service"]}
        after = {"running": ["nginx.service"], "failed": ["dbus.service", "user@1000.service"]}
        out = pm.compare_health(before, after, s, False, None,
                                {"user@1000.service", "dbus.service"}, {"user@1000.service"})
        self.assertEqual(out, ["Neu fehlgeschlagene Units: dbus.service"])

    def test_socket_activated_service_counts_as_running(self):
        health = {"running": [], "sockets": ["ssh.socket", "docker.socket"]}
        check = lambda h: asyncio.run(systemlist.check(None, AGENT, h, [svc("ssh.service"), svc("docker.service")]))
        self.assertEqual(check(health), ["Dienste laufen nicht: docker.service"])
        self.assertIn("ssh.service", check({**health, "failed": ["ssh.service"]})[0])


class RecheckTests(unittest.TestCase):
    def kept(self, hours=13, log=(), **extra):
        at = pm._zulu(datetime.utcnow() - timedelta(hours=hours))
        return PatchRun(id=7, status="succeeded", log=list(log), snapshot={
            "name": "x", "keep": True, "final_check": {"at": at, "ok": False, "problems": ["p"]}, **extra})

    def test_only_kept_by_check_is_rechecked(self):
        now = datetime.utcnow()
        run = self.kept()
        self.assertTrue(pm._recheck(run, now))
        self.assertFalse(run.snapshot["keep"])
        self.assertEqual(run.snapshot["last_problems"], ["p"])
        self.assertFalse(pm._recheck(self.kept(hours=1), now))
        self.assertTrue(pm._recheck(self.kept(hours=1), now, force=True))
        # „Behalten“ von Hand - neu (keep_auto) wie alt (nur im Protokoll)
        self.assertFalse(pm._recheck(self.kept(keep_auto=False), now, force=True))
        self.assertFalse(pm._recheck(self.kept(log=[{"text": "admin: Sicherung behalten."}]), now, force=True))


if __name__ == "__main__":
    unittest.main()
