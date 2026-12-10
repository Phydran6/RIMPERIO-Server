# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.10.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Provider-Check (app/linecheck.py) - Erwartung,
#               Urteil je Messung, geduldige Bewertung (erst nach 4 h melden,
#               zwei gute Messungen fuer die Entwarnung), Zaehler der Box und
#               der Speedtest ueber die Weiterleitung - ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import base64
import json
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app import agentwake, linecheck, relay
from app.snmp_templates import TEMPLATE_INDEX

AGENT = 41
T0 = datetime(2026, 12, 10, 8, 0, 0)


def run_series(verdicts, window_hours=4.0, step_min=30):
    """Messungen nacheinander einordnen wie linecheck.run. Liefert die Ereignisse und den letzten Stand."""
    state, bad_since, fault, history, events = {}, None, False, [], []
    status = "unknown"
    for i, v in enumerate(verdicts):
        now = T0 + timedelta(minutes=step_min * i)
        history.append((now, v))
        state["prev_status"] = status
        res = linecheck.assess(state, v, now, bad_since,
                               [h for h in history if bad_since is None or h[0] >= bad_since],
                               window_hours, fault)
        state["ok_streak"] = res["ok_streak"]
        bad_since, fault, status = res["bad_since"], res["fault"], res["status"]
        if res["event"]:
            events.append((i, res["event"]))
    return events, status, bad_since


class ExpectationTests(unittest.TestCase):
    def test_contract_wins_over_modem(self):
        self.assertEqual(linecheck.expected(100, 40, 250, 40), (100, 40, "contract"))

    def test_modem_without_contract(self):
        self.assertEqual(linecheck.expected(None, None, 116.8, 46.7), (116.8, 46.7, "modem"))

    def test_local_link_caps_expectation(self):
        down, up, basis = linecheck.expected(None, None, 1000, 500, local_limit=90)
        self.assertEqual((down, up), (90, 90))
        self.assertEqual(basis, "modem+local")

    def test_nothing_known(self):
        self.assertEqual(linecheck.expected(None, None, None, None), (None, None, ""))

    def test_local_limit_from_fritz_hosts(self):
        hosts = [{"ip": "192.168.178.20", "interface": "Ethernet", "speed": 100},
                 {"ip": "192.168.178.30", "interface": "802.11", "speed": 400}]
        self.assertEqual(linecheck.local_limit_from_hosts(hosts, "192.168.178.20"), (90.0, "Ethernet"))
        self.assertEqual(linecheck.local_limit_from_hosts(hosts, "192.168.178.30"), (200.0, "802.11"))
        self.assertEqual(linecheck.local_limit_from_hosts(hosts, "10.0.0.1"), (None, ""))

    def test_fritz_line_only_for_real_access_lines(self):
        dsl = SimpleNamespace(state={"wan": {"access_type": "DSL", "connection_status": "Connected",
                                             "max_down_bps": 116_800_000, "max_up_bps": 46_700_000}})
        self.assertEqual(linecheck.fritz_line(dsl)["sync_down"], 116.8)
        behind = SimpleNamespace(state={"wan": {"access_type": "Ethernet", "connection_status": "Connected",
                                                "max_down_bps": 1_000_000_000, "max_up_bps": 1_000_000_000}})
        line = linecheck.fritz_line(behind)
        self.assertIsNone(line["sync_down"])
        self.assertIn("Vertragswerte", line["no_sync_reason"])


class VerdictTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(linecheck.classify(60, 20, 100, 40, 50), "ok")
        self.assertEqual(linecheck.classify(49, 20, 100, 40, 50), "bad")
        self.assertEqual(linecheck.classify(90, 10, 100, 40, 50), "bad")       # Upload zu schwach
        self.assertEqual(linecheck.classify(None, None, 100, 40, 50), "bad")
        self.assertEqual(linecheck.classify(5, 1, None, None, 50), "unknown")
        self.assertEqual(linecheck.classify(30, None, 100, None, 25), "ok")

    def test_counter_rate(self):
        a = {"rx": 1_000_000, "tx": 0, "wide": True}
        b = {"rx": 101_000_000, "tx": 0, "wide": True}
        self.assertEqual(linecheck.counter_rate(a, b, "rx", 8.0), 100.0)
        # 32-Bit-Zaehler laeuft ueber
        a32 = {"rx": 2 ** 32 - 50_000_000, "wide": False}
        b32 = {"rx": 50_000_000, "wide": False}
        self.assertEqual(linecheck.counter_rate(a32, b32, "rx", 8.0), 100.0)
        # 64 Bit rueckwaerts: Box neu gestartet - kein Wert
        self.assertIsNone(linecheck.counter_rate(b, a, "rx", 8.0))
        self.assertIsNone(linecheck.counter_rate(None, b, "rx", 8.0))

    def test_parse_addon(self):
        res = {"NewX_AVM_DE_TotalBytesReceived64": "123456789012", "NewX_AVM_DE_TotalBytesSent64": "42",
               "NewTotalBytesReceived": "1", "NewByteReceiveRate": "1250000", "NewByteSendRate": "0"}
        out = linecheck.parse_addon(res)
        self.assertEqual(out["rx"], 123456789012)
        self.assertTrue(out["wide"])
        self.assertEqual(out["rx_rate"], 1250000)
        self.assertEqual(linecheck.parse_addon({"NewTotalBytesReceived": "7"})["rx"], 7)

    def test_box_counters_rescue_busy_line(self):
        """Agent schafft nur 30 von 100 (nebenher laedt jemand) - die Box sah 95: kein Befund."""
        c = SimpleNamespace(booked_down_mbps=None, booked_up_mbps=None, threshold_pct=50)
        m = {"line": {"sync_down": 100.0, "sync_up": 40.0, "access": "DSL", "hosts": []},
             "down": {"down_bps": 30e6, "down_seconds": 8, "ping_ms": 12},
             "up": {"up_bps": 35e6, "up_seconds": 8},
             "counters": {"c0": {"rx": 0, "tx": 0, "wide": True},
                          "c1": {"rx": 95_000_000, "tx": 0, "wide": True},
                          "c2": {"rx": 95_000_000, "tx": 36_000_000, "wide": True}}}
        values, verdict = linecheck.build_sample(c, m, None)
        self.assertEqual(verdict, "ok")
        self.assertEqual(values["down_mbps"], 95.0)
        self.assertEqual(values["detail"]["agent_down_mbps"], 30.0)

    def test_failed_test_is_error_not_bad(self):
        c = SimpleNamespace(booked_down_mbps=100, booked_up_mbps=40, threshold_pct=50)
        m = {"line": {}, "down": {"error": "Testserver nicht erreichbar"}, "up": {"error": "x"}, "counters": {}}
        _, verdict = linecheck.build_sample(c, m, None)
        self.assertEqual(verdict, "error")


class AssessTests(unittest.TestCase):
    def test_single_dip_never_reports(self):
        events, status, bad_since = run_series(["ok", "bad", "ok", "ok"] + ["ok"] * 10)
        self.assertEqual(events, [])
        self.assertEqual(status, "ok")
        self.assertIsNone(bad_since)

    def test_reports_only_after_four_hours(self):
        # alle 30 min zu langsam: 0:00 ... 4:00 ist die 9. Messung (Index 8)
        events, status, _ = run_series(["bad"] * 12)
        self.assertEqual(events, [(8, "fault")])
        self.assertEqual(status, "fault")
        events, status, _ = run_series(["bad"] * 8)
        self.assertEqual(events, [])
        self.assertEqual(status, "degraded")

    def test_one_good_outlier_does_not_reset(self):
        series = ["bad", "bad", "bad", "ok", "bad", "bad", "bad", "bad", "bad", "bad"]
        events, _, _ = run_series(series)
        self.assertEqual(events, [(8, "fault")])

    def test_flapping_line_is_not_a_fault(self):
        # abwechselnd gut/schlecht: 50 % - unter 75 %, keine Stoerung
        events, status, _ = run_series(["bad", "ok"] * 12)
        self.assertEqual(events, [])
        self.assertEqual(status, "degraded")

    def test_errors_do_not_count(self):
        series = ["bad", "error", "error", "bad", "skipped", "bad", "bad", "bad", "bad"]
        events, _, _ = run_series(series)
        self.assertEqual(events, [(8, "fault")])

    def test_recovery_needs_two_good(self):
        events, status, _ = run_series(["bad"] * 10 + ["ok"])
        self.assertEqual(status, "fault")
        events, status, bad_since = run_series(["bad"] * 10 + ["ok", "ok"])
        self.assertEqual(events, [(8, "fault"), (11, "recovered")])
        self.assertEqual(status, "ok")
        self.assertIsNone(bad_since)

    def test_window_is_configurable(self):
        events, _, _ = run_series(["bad"] * 6, window_hours=1.0)
        self.assertEqual(events, [(2, "fault")])


class FaultTextTests(unittest.TestCase):
    def test_text_has_numbers_for_the_provider(self):
        c = SimpleNamespace(name="Büro Köln", threshold_pct=50)
        samples = [SimpleNamespace(verdict="bad", down_mbps=20.0 + i, up_mbps=30.0, ping_ms=25.0,
                                   expected_down_mbps=100.0, expected_up_mbps=40.0, sync_down_mbps=100.0,
                                   sync_up_mbps=40.0, detail={"basis": "modem", "access": "DSL",
                                                              "external_ip": "203.0.113.7"})
                   for i in range(9)]
        text = linecheck.fault_text(c, samples, T0, T0 + timedelta(hours=4, minutes=30))
        self.assertIn("seit 4 h 30 min", text)
        self.assertIn("Median 24,0 Mbit/s von 100 Mbit/s laut Modem (24 %)", text)
        self.assertIn("seit 10.12. 09:00 Uhr: 9, davon 9 zu langsam", text)
        self.assertIn("203.0.113.7", text)


class TemplateTests(unittest.TestCase):
    def test_dsl_template_present(self):
        t = TEMPLATE_INDEX["dsl"]
        self.assertRegex("Digitalisierungsbox Smart 4", t["descr"])
        self.assertRegex("bintec be.IP plus", t["descr"])
        cols = {m["table"]["column"] for m in t["metrics"]}
        self.assertIn("1.3.6.1.2.1.10.251.1.2.2.1.2", cols)        # xdsl2ChStatusActDataRate


class SpeedtestRelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        relay.forget(AGENT)
        agentwake.forget(AGENT)

    async def test_speedtest_over_wait_connection(self):
        seen = []

        async def fake_agent():
            ev = agentwake.event(AGENT)
            while True:
                agentwake.mark_waiting(AGENT)
                ev.clear()
                for item in relay.take(AGENT):
                    seen.append(item)
                    body = base64.b64encode(json.dumps({"down_bps": 98e6, "up_bps": 39e6, "ping_ms": 11.5,
                                                        "local_ip": "192.168.178.20"}).encode()).decode()
                    relay.deliver(AGENT, [{"id": item["id"], "status": 200, "body": body}])
                try:
                    await asyncio.wait_for(ev.wait(), 0.5)
                except asyncio.TimeoutError:
                    pass

        relay.set_caps(AGENT, ["speedtest"])               # relay=off, Speedtest an
        agentwake.mark_waiting(AGENT)
        task = asyncio.create_task(fake_agent())
        try:
            self.assertTrue(relay.speedtest_capable(AGENT))
            self.assertFalse(relay.capable(AGENT))
            res = await relay.speedtest(AGENT, seconds=99, direction="down")
        finally:
            task.cancel()
        self.assertEqual(res["down_bps"], 98e6)
        self.assertEqual(seen[0]["kind"], "speedtest")
        self.assertEqual(seen[0]["speedtest"]["seconds"], 30)          # gedeckelt
        self.assertEqual(seen[0]["speedtest"]["direction"], "down")

    async def test_old_agent_is_refused(self):
        relay.set_caps(AGENT, ["relay"])
        agentwake.mark_waiting(AGENT)
        with self.assertRaises(relay.RelayUnavailable) as ctx:
            await relay.speedtest(AGENT)
        self.assertIn("0.22.0", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
