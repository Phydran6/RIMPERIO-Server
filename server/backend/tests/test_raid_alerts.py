# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: RAID-Auswertung und quittierbare Alarme
# ==============================================================================
"""RAID-Bericht → Alarme, Quittieren, Erinnerungen - ohne Datenbank."""

import asyncio
import unittest
from unittest import mock
from datetime import datetime, timedelta

from app import raid, rmm
from app.models import Agent, RmmAlert


def report(*arrays, sources=None, unmonitored=None):
    return {"arrays": list(arrays), "sources": sources if sources is not None else
            sorted({a["source"] for a in arrays}), "unmonitored": unmonitored or []}


def arr(name, state, source="mdadm", **kw):
    return {"source": source, "name": name, "state": state, "level": kw.pop("level", "raid1"), **kw}


class EvaluateTest(unittest.TestCase):
    def test_ok_raises_nothing(self):
        findings, known, covered = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "checking")), None)
        self.assertEqual(findings, {})
        self.assertEqual(set(known), {"raid:mdadm:md0", "raid:mdadm:md1"})
        self.assertEqual(covered, {"raid:mdadm:md0", "raid:mdadm:md1"})

    def test_degraded_and_failed_are_critical(self):
        r = report(arr("md0", "degraded", members=[{"name": "sdb1", "state": "failed"}]),
                   arr("c0/v0", "failed", source="perccli", controller="PERC H730P", raw="OfLn"))
        findings, _, _ = raid.evaluate("srv", r, None)
        sev, text, extra = findings["raid:mdadm:md0"]
        self.assertEqual(sev, "critical")
        self.assertIn("eingeschränkt", text)
        self.assertIn("sdb1 defekt", text)
        self.assertEqual(extra["array"]["name"], "md0")
        sev, text, _ = findings["raid:perccli:c0/v0"]
        self.assertEqual(sev, "critical")
        self.assertIn("AUSGEFALLEN", text)
        self.assertIn("PERC H730P", text)

    def test_rebuilding_is_warning_with_progress(self):
        findings, _, _ = raid.evaluate("srv", report(arr("tank", "rebuilding", source="zfs", progress=41.7)), None)
        sev, text, _ = findings["raid:zfs:tank"]
        self.assertEqual(sev, "warning")
        self.assertIn("42 %", text)

    def test_vanished_array_is_critical_only_if_source_was_read(self):
        _, known, _ = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "ok")), None)
        prev = {"known": known}
        findings, known2, covered = raid.evaluate("srv", report(arr("md0", "ok")), prev)
        self.assertEqual(findings["raid:mdadm:md1"][0], "critical")
        self.assertIn("nicht mehr gefunden", findings["raid:mdadm:md1"][1])
        self.assertIn("raid:mdadm:md1", known2)
        self.assertIn("raid:mdadm:md1", covered)
        # Quelle diesmal nicht gelesen (z. B. Hilfsskript fehlte): kein Alarm, keine Entwarnung
        findings, _, covered = raid.evaluate("srv", report(sources=[]), prev)
        self.assertEqual(findings, {})
        self.assertNotIn("raid:mdadm:md0", covered)

    def test_unmonitored_controller_warns(self):
        r = report(sources=["mdadm"], unmonitored=[{"controller": "HPE Smart Array (hpsa)",
                                                    "hint": "Werkzeug ssacli nicht gefunden"}])
        findings, _, _ = raid.evaluate("srv", r, None)
        sev, text, _ = findings["raid-gap:HPE Smart Array (hpsa)"]
        self.assertEqual(sev, "warning")
        self.assertIn("nicht überwacht", text)

    def test_long_names_fit_kind_column(self):
        key = raid.array_key(arr("x" * 300, "ok"))
        self.assertLessEqual(len(key), 128)

    def test_summary_and_forget(self):
        self.assertEqual(raid.summary(report(arr("a", "ok"), arr("b", "rebuilding")))["state"], "rebuilding")
        self.assertIsNone(raid.summary(report())["state"])
        _, known, _ = raid.evaluate("srv", report(arr("md0", "ok"), arr("md1", "ok")), None)
        agent = Agent(hostname="srv", raid={"report": report(arr("md0", "ok")), "known": known})
        self.assertFalse(raid.forget(agent, "raid:mdadm:md0"))   # noch da: nicht vergessen
        self.assertTrue(raid.forget(agent, "raid:mdadm:md1"))
        self.assertNotIn("raid:mdadm:md1", agent.raid["known"])
        info = raid.public(agent)
        self.assertEqual(info["missing"], [])


def raid6(*states, name="md0", **kw):
    """RAID 6 aus fünf Platten; states: Zustand je Platte, None = ganz weg."""
    members = [{"name": f"sd{c}", "state": s, "model": "HDD", "serial": f"SN{c.upper()}"}
               for c, s in zip("abcde", states) if s]
    gone = states.count(None)
    members += [{"name": "(fehlt)", "state": "missing"}] * gone
    missing = gone + states.count("failed")
    return arr(name, "degraded" if missing else "ok", level="raid6", members=members, total=5, missing=missing, **kw)


class WhichDiskTest(unittest.TestCase):
    OK = ("ok",) * 5

    def test_names_serial_of_failed_and_vanished_disk(self):
        _, known, _ = raid.evaluate("imperio", report(raid6(*self.OK)), None)
        for state in ("failed", None):                       # als defekt markiert / ganz weg
            r = report(raid6("ok", state, "ok", "ok", "ok"))
            findings, after, _ = raid.evaluate("imperio", r, {"known": known})
            sev, text, _ = findings["raid:mdadm:md0"]
            self.assertEqual(sev, "critical")
            self.assertIn("Ausgefallen: sdb, HDD, S/N SNB", text)
            self.assertIn("Noch eine Platte Reserve", text)
            self.assertNotIn("SNC", text)
            # Auch im nächsten Bericht noch bekannt, welche fehlt
            self.assertIn("S/N SNB", raid.evaluate("imperio", r, {"known": after})[0]["raid:mdadm:md0"][1])

    def test_second_disk_no_reserve_left(self):
        _, known, _ = raid.evaluate("imperio", report(raid6(*self.OK)), None)
        text = raid.evaluate("imperio", report(raid6("ok", None, "failed", "ok", "ok")),
                             {"known": known})[0]["raid:mdadm:md0"][1]
        self.assertIn("KEINE Reserve mehr", text)
        self.assertIn("SNB", text)
        self.assertIn("SNC", text)

    def test_renamed_disks_are_not_lost(self):
        _, known, _ = raid.evaluate("imperio", report(raid6(*self.OK)), None)
        a = raid6("ok", None, "ok", "ok", "ok")
        a["members"][0]["name"] = "sdx"                      # umgesteckt, gleiche Seriennummer
        text = raid.evaluate("imperio", report(a), {"known": known})[0]["raid:mdadm:md0"][1]
        self.assertNotIn("SNA", text)

    def test_reserve_by_level(self):
        self.assertIn("KEINE", raid.reserve_text(arr("m", "degraded", level="raid5", total=4, missing=1)))
        self.assertIn("KEINE", raid.reserve_text(arr("m", "degraded", level="raid1", total=2, missing=1)))
        self.assertEqual(raid.reserve_text(arr("m", "degraded", level="raid10", total=4, missing=1)), "")
        self.assertEqual(raid.reserve_text(arr("m", "degraded", level="raid6")), "")      # alter Agent

    def test_rebuild_with_second_disk_missing_stays_critical(self):
        a = arr("md0", "rebuilding", level="raid6", total=5, missing=2, progress=3.0)
        self.assertEqual(raid.finding_for("h", a)[0], "critical")
        self.assertEqual(raid.finding_for("h", {**a, "missing": 1})[0], "warning")

    def test_lost_more(self):
        one, two = report(raid6("ok", None, *["ok"] * 3)), report(raid6(None, None, *["ok"] * 3))
        self.assertEqual(raid.lost_more(two, {"report": one}), {"raid:mdadm:md0"})
        self.assertEqual(raid.lost_more(two, {"report": two}), set())
        self.assertEqual(raid.lost_more(one, None), set())


class IgnoreTest(unittest.TestCase):
    KEY = "raid:mdadm:md50"

    def test_ignored_array(self):
        r = report(arr("md0", "ok"), arr("md50", "degraded"))
        _, known, _ = raid.evaluate("h", r, None)
        agent = Agent(hostname="h", raid={"report": r, "known": known, "summary": raid.summary(r)})
        self.assertFalse(raid.set_ignored(agent, "raid:mdadm:md9", True))
        self.assertTrue(raid.set_ignored(agent, self.KEY, True))
        self.assertEqual(agent.raid["summary"]["state"], "ok")
        self.assertEqual([a["ignored"] for a in raid.public(agent)["arrays"]], [False, True])
        self.assertEqual(raid.evaluate("h", r, agent.raid)[0], {})
        # Weg: kein Alarm, und ein neuer Verbund gleichen Namens wird wieder überwacht
        findings, known, _ = raid.evaluate("h", report(arr("md0", "ok")), agent.raid)
        self.assertEqual(findings, {})
        self.assertNotIn(self.KEY, known)
        self.assertTrue(raid.set_ignored(agent, self.KEY, False))
        self.assertIn(self.KEY, raid.evaluate("h", r, agent.raid)[0])


class NotifyTest(unittest.TestCase):
    """Was tatsächlich rausgeht: ein Ausfall, der zweite, Ruhe dazwischen, Entwarnung."""

    def test_sequence(self):
        agent = Agent(id=1, agent_uid="u", hostname="imperio")
        rows, sent = [], []

        class Db:
            def add(self, row):
                row.active = True
                rows.append(row)

            async def execute(self, _):
                active = [r for r in rows if r.active]
                return mock.Mock(scalars=lambda: mock.Mock(all=lambda: active))

        async def active(_db, _id, kind):
            return next((r for r in rows if r.active and r.kind == kind), None)

        async def dispatch(event, title, text, **kw):
            sent.append((event, text, kw.get("level")))

        def step(*states):
            sent.clear()
            asyncio.run(raid.ingest(Db(), agent, report(raid6(*states)) if states else report(sources=["mdadm"])))
            return list(sent)

        with mock.patch.object(rmm, "_active", active), mock.patch.object(rmm.alerts, "dispatch", dispatch):
            self.assertEqual(step(*["ok"] * 5), [])
            first = step("ok", "failed", "ok", "ok", "ok")
            self.assertEqual([(e, lv) for e, _, lv in first], [("rmm_raid", "critical")])
            self.assertEqual(step("ok", "failed", "ok", "ok", "ok"), [])         # keine Flut
            rmm.acknowledge(rows[0], "anna")
            second = step("ok", "failed", "failed", "ok", "ok")
            self.assertEqual(len(second), 1)
            self.assertIn("Verschlechtert", second[0][1])
            self.assertIn("KEINE Reserve mehr", second[0][1])
            self.assertIsNone(rows[0].acknowledged_at)                             # Quittung hinfällig
            self.assertEqual([e for e, *_ in step(*["ok"] * 5)], ["recovered"])
            gone = step()
            self.assertEqual(len(gone), 1)
            self.assertIn("nicht mehr gefunden", gone[0][1])


class AckTest(unittest.TestCase):
    def test_open_semantics(self):
        now = datetime.utcnow()
        active = RmmAlert(kind="cpu", severity="warning", active=True)
        self.assertTrue(rmm.is_open(active))
        gone_warn = RmmAlert(kind="cpu", severity="warning", active=False, resolved_at=now)
        self.assertFalse(rmm.is_open(gone_warn))
        # Kritisch, von selbst erledigt, nie quittiert: bleibt offen
        gone_crit = RmmAlert(kind="raid:mdadm:md0", severity="critical", active=False, resolved_at=now)
        self.assertTrue(rmm.is_open(gone_crit))
        rmm.acknowledge(gone_crit, "anna", "  Platte getauscht  ")
        self.assertFalse(rmm.is_open(gone_crit))
        self.assertEqual(gone_crit.acknowledged_by, "anna")
        self.assertEqual(gone_crit.ack_note, "Platte getauscht")

    def test_reminder(self):
        now = datetime.utcnow()
        a = RmmAlert(kind="raid:zfs:tank", severity="critical", active=True,
                     created_at=now - timedelta(hours=13), notified_at=now - timedelta(hours=13))
        self.assertTrue(rmm.reminder_due(a, 12, now))
        self.assertFalse(rmm.reminder_due(a, 0, now))           # abgeschaltet
        a.notified_at = now - timedelta(hours=1)
        self.assertFalse(rmm.reminder_due(a, 12, now))
        a.notified_at = now - timedelta(hours=13)
        rmm.acknowledge(a, "anna")
        self.assertFalse(rmm.reminder_due(a, 12, now))           # quittiert: Ruhe
        w = RmmAlert(kind="cpu", severity="warning", active=True, created_at=now - timedelta(days=2))
        self.assertFalse(rmm.reminder_due(w, 12, now))           # nur kritische

    def test_categories(self):
        self.assertEqual(rmm.alert_category("raid:mdadm:md0"), "raid")
        self.assertEqual(rmm.alert_category("raid-gap:PERC"), "raid")
        self.assertEqual(rmm.alert_category("check:4"), "check")
        self.assertEqual(rmm.alert_category("disk"), "threshold")
        self.assertEqual(rmm.alert_category("offline"), "offline")
        self.assertEqual(rmm.alert_category("snmp:3:down", None), "snmp")
        self.assertEqual(rmm._event("raid:zfs:tank"), "rmm_raid")
        self.assertIn("remind_hours", rmm.DEFAULT_THRESHOLDS)


if __name__ == "__main__":
    unittest.main()
