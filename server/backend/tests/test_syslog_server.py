# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/syslog.md
# Beschreibung: RIMPERIO - Tests: Syslog-Empfaenger (server/syslog): Formate,
#               Zusammenfassen, Schreiben bei Stoerungen, TCP-Rahmen
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend).

Der Empfaenger ist ein eigenes Programm neben dem Backend - geladen wird hier
seine Datei; asyncpg bringt das Backend ohnehin mit.
"""

import asyncio
import importlib.util
import json
import logging
import sys
import unittest
from pathlib import Path
from unittest import mock

import asyncpg

from app import logexplain

_FILE = Path(__file__).resolve().parents[2] / "syslog" / "syslog_server.py"
_spec = importlib.util.spec_from_file_location("syslog_server", _FILE)
syslog = importlib.util.module_from_spec(_spec)
sys.path.insert(0, str(_FILE.parent))               # lognoise.py liegt daneben
_spec.loader.exec_module(syslog)
sys.path.remove(str(_FILE.parent))
logging.getLogger("syslog_server").setLevel(logging.CRITICAL)

parse = syslog.SyslogParser().parse


class Formats(unittest.TestCase):
    def test_rfc5424(self):
        r = parse("<34>1 2026-01-01T00:00:00Z host app 123 ID47 - Hallo Welt", "10.0.0.1")
        self.assertEqual((r["hostname"], r["source"], r["level"], r["message"]),
                         ("host", "app", "critical", "Hallo Welt"))
        self.assertNotIn("structured_data", r["extra_data"])

    def test_rfc5424_structured_data_stays_out_of_the_message(self):
        sd = r'[exampleSDID@32473 iut="3" eventSource="Eine App" note="a \] b"][x y="1"]'
        r = parse(f"<165>1 2026-01-01T00:00:00Z host evntslog - ID47 {sd} \ufeffEin Ereignis", "10.0.0.1")
        self.assertEqual(r["message"], "Ein Ereignis")
        self.assertEqual(r["extra_data"]["structured_data"], sd)

    def test_rfc5424_without_structured_data(self):
        r = parse("<34>1 2026-01-01T00:00:00Z host app 123 ID47 Meldung ohne den Teil", "10.0.0.1")
        self.assertEqual(r["message"], "Meldung ohne den Teil")
        r = parse("<34>1 2026-01-01T00:00:00Z host app 123 ID47 -", "10.0.0.1")
        self.assertEqual((r["hostname"], r["source"]), ("host", "app"))

    def test_multiline_keeps_level_and_source(self):
        """Ein Stacktrace im Paket: frueher wurde daraus 'info' von 'unknown'."""
        r = parse("<11>Oct 11 22:14:15 web app[7]: Fehler\n  at a()\n  at b()", "10.0.0.1")
        self.assertEqual((r["level"], r["source"], r["hostname"]), ("error", "app", "web"))
        self.assertEqual(r["message"], "Fehler\n  at a()\n  at b()")
        r = parse("<11>erste Zeile\nzweite Zeile", "10.0.0.1")
        self.assertEqual((r["level"], r["message"]), ("error", "erste Zeile\nzweite Zeile"))

    def test_bsd_unifi_cisco(self):
        r = parse("<38>Oct 11 22:14:15 fw sshd[12]: Accepted", "10.0.0.1")
        self.assertEqual((r["hostname"], r["source"], r["level"]), ("fw", "sshd", "info"))
        r = parse("<6>{f1d1} [1234.56] mclagsyncd[1]: Los", "10.0.0.2")
        self.assertEqual((r["hostname"], r["source"], r["device_type"]), ("10.0.0.2", "mclagsyncd", "unifi_ap"))
        r = parse("<30>784558fc21cf,U6-LR-6.7.31+15618: hostapd: STA da", "10.0.0.2")
        self.assertEqual((r["mac_address"], r["source"]), ("78:45:58:fc:21:cf", "hostapd"))
        r = parse("<189>Oct 15 09:13:55.123: %LINK-3-UPDOWN: Interface up", "10.0.0.3")
        self.assertEqual((r["source"], r["level"], r["message"]), ("LINK", "error", "Interface up"))

    def test_json_levels(self):
        for given, want in (("warn", "warning"), ("ERR", "error"), (50, "error"), (30, "info"),
                            ("fatal", "critical"), ("trace", "debug"), ("quatsch", "notice")):
            r = parse("<13>" + json.dumps({"level": given, "msg": "x", "app": 7}), "10.0.0.1")
            self.assertEqual(r["level"], want, given)

    def test_template_matches_the_backend(self):
        for text in ("Session 17 von 10.0.0.5:22 um 2026-01-01T10:00:00Z", "a  b\t c 0xdeadbeef 1,5",
                     "id 123e4567-e89b-12d3-a456-426614174000 mac aa:bb:cc:dd:ee:ff", "", "ä" * 3000):
            for limit in (200, 300):
                self.assertEqual(syslog.template(text, limit), logexplain.template(text, limit))


class Values(unittest.TestCase):
    def test_what_postgres_refuses_is_cleaned(self):
        broken = json.loads('{"a": "x\\u0000y", "b": ["\\ud800"], "c": NaN, "d\\u0000": 1}')
        text = syslog.dump_json(broken)
        self.assertNotIn("\\u0000", text)
        self.assertEqual(json.loads(text), {"a": "xy", "b": ["?"], "c": "nan", "d": 1})
        self.assertEqual(syslog.clean_text("gr\ud800ün\x00"), "gr?ün")

    def test_normal_values_stay(self):
        value = {"text": "Grüße 🎉 \\u0000 ist nur Text", "n": 1.5, "none": None}
        self.assertEqual(json.loads(syslog.dump_json(value))["n"], 1.5)
        self.assertIn("🎉", syslog.dump_json(value))


class FakeDb:
    """Verbindung und Pool in einem - gerade so viel, wie der Schreiber braucht."""

    def __init__(self):
        self.logs, self.agents, self.updates = {}, {}, []
        self.next_id, self.fail = 1, []                 # fail: Ausnahmen fuer die naechsten COPYs
        self.refuse = lambda record: None               # Ausnahme fuer eine einzelne Zeile
        self.copies = 0

    # Pool
    def acquire(self, timeout=None):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def expire_connections(self):
        pass

    def terminate(self):
        pass

    # Verbindung
    def is_closed(self):
        return False

    async def fetch(self, sql, _sequence, count):
        first, self.next_id = self.next_id, self.next_id + count
        return [(i,) for i in range(first, first + count)]

    async def fetchval(self, sql, *args):
        if "pg_get_serial_sequence" in sql:
            return "public.logs_id_seq"
        if sql.startswith("INSERT INTO agents"):
            self.agents[(args[0], args[1])] = len(self.agents) + 1
            return self.agents[(args[0], args[1])]
        if "IS NOT DISTINCT FROM" in sql:
            return self.logs[args[0]][9] == args[1]
        raise AssertionError(sql)

    async def fetchrow(self, sql, *args):
        agent = self.agents.get(tuple(args))
        return agent and {"id": agent, "device_type": "syslog", "mac_address": None}

    async def execute(self, sql, *args, timeout=None):
        self.updates.append((sql, args))

    async def copy_records_to_table(self, table, records, columns, timeout=None):
        self.copies += 1
        if self.fail:
            raise self.fail.pop(0)
        for record in records:
            error = self.refuse(record)
            if error:
                raise error
            if record[0] in self.logs:
                raise asyncpg.UniqueViolationError("logs_pkey")
        self.logs.update({record[0]: record for record in records})

    def messages(self):
        return [self.logs[i][9] for i in sorted(self.logs)]


def _line(text, level=4, host="dev", app="app"):
    return parse(f"<{8 + level}>Oct 11 22:14:15 {host} {app}[1]: {text}", "10.0.0.9")


class Writer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = syslog.DatabaseManager()
        self.db.pool = self.fake = FakeDb()
        patcher = mock.patch.object(syslog, "disk_blocked", return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _extra(self, index=0):
        return json.loads(self.fake.logs[sorted(self.fake.logs)[index]][11])

    async def test_order_and_device(self):
        for i in range(3):
            self.db.submit(_line(f"Meldung {i}"))
        self.assertTrue(await self.db.flush())
        self.assertEqual(self.fake.messages(), ["Meldung 0", "Meldung 1", "Meldung 2"])
        self.assertEqual({r[1] for r in self.fake.logs.values()}, {self.fake.agents[("dev", "10.0.0.9")]})
        times = [self.fake.logs[i][4] for i in sorted(self.fake.logs)]
        self.assertEqual(times, sorted(times))
        self.assertEqual(self.fake.copies, 1)

    async def test_same_message_in_one_batch_is_one_row(self):
        for _ in range(5):
            self.db.submit(_line("Lüfter ausgefallen"))
        await self.db.flush()
        self.assertEqual(len(self.fake.logs), 1)
        self.assertEqual(self._extra()["repeat"], 5)
        self.assertNotIn("repeat_similar", self._extra())

    async def test_repeats_after_writing_go_to_the_row_id(self):
        self.db.submit(_line("Lease 1 erneuert", level=6))
        self.db.submit(_line("Lease 2 erneuert", level=6))
        await self.db.flush()
        self.assertEqual(self._extra()["repeat"], 2)
        self.assertTrue(self._extra()["repeat_similar"])
        for i in range(3, 6):
            self.db.submit(_line(f"Lease {i} erneuert", level=6))
        await self.db.flush()
        await self.db._flush_repeats()
        self.assertEqual(len(self.fake.logs), 1)
        sql, args = self.fake.updates[-1]
        self.assertIn("l.id = u.id", sql)
        self.assertEqual((args[0], args[1]), ([1], [3]))
        self.fake.updates.clear()
        await self.db._flush_repeats()                  # nichts doppelt
        self.assertEqual(self.fake.updates, [])

    async def test_warnings_are_never_merged_across_batches(self):
        for i in range(2):
            self.db.submit(_line("Platte 1 defekt", level=4))
            await self.db.flush()
        self.assertEqual(len(self.fake.logs), 2)

    async def test_database_gone_nothing_lost(self):
        self.db.submit(_line("vorher"))
        self.fake.fail = [OSError("weg"), asyncpg.CannotConnectNowError("startet")]
        self.assertFalse(await self.db.flush())
        self.db.submit(_line("währenddessen"))
        self.assertFalse(await self.db.flush())
        self.assertEqual(self.db.waiting(), 2)
        self.assertTrue(await self.db.flush())
        self.assertEqual(self.fake.messages(), ["vorher", "währenddessen"])
        self.assertEqual(self.db.waiting(), 0)

    async def test_lost_confirmation_does_not_duplicate(self):
        """COPY kam an, die Antwort nicht mehr: der zweite Versuch merkt es."""
        self.db.submit(_line("a"))
        self.db.submit(_line("b"))
        original = self.fake.copy_records_to_table

        async def stored_but_unconfirmed(*args, **kwargs):
            await original(*args, **kwargs)
            self.fake.copy_records_to_table = original
            raise asyncio.TimeoutError()

        self.fake.copy_records_to_table = stored_but_unconfirmed
        self.assertFalse(await self.db.flush())
        self.assertTrue(await self.db.flush())
        self.assertEqual(self.fake.messages(), ["a", "b"])

    async def test_one_bad_row_costs_only_itself(self):
        self.fake.refuse = lambda r: asyncpg.DataError("kaputt") if r[9] == "Meldung 13" else None
        for i in range(40):
            self.db.submit(_line(f"Meldung {i}"))
        self.assertTrue(await self.db.flush())
        self.assertEqual(len(self.fake.logs), 39)
        self.assertNotIn("Meldung 13", self.fake.messages())
        self.assertEqual(self.db.waiting(), 0)

    async def test_deleted_device_is_created_again(self):
        self.db.submit(_line("eins"))
        await self.db.flush()
        self.fake.agents.clear()                        # in der Oberflaeche geloescht
        self.fake.fail = [asyncpg.ForeignKeyViolationError("agent_id")]
        self.db.submit(_line("zwei"))
        self.assertTrue(await self.db.flush())
        self.assertEqual(self.fake.messages(), ["eins", "zwei"])
        self.assertIn(("dev", "10.0.0.9"), self.fake.agents)

    async def test_full_buffer_drops_instead_of_growing(self):
        with mock.patch.object(syslog, "BUFFER_MAX", 10):
            accepted = [self.db.submit(_line(f"x{i}y")) for i in range(15)]
        self.assertEqual(accepted.count(True), 10)
        self.assertEqual(self.db.waiting(), 10)

    async def test_close_writes_the_rest(self):
        self.db.submit(_line("Lease 1", level=6))
        await self.db.flush()
        self.db.submit(_line("Lease 2", level=6))       # Wiederholung, noch nicht gebucht
        self.db.submit(_line("letzte Meldung"))
        await self.db.close()
        self.assertEqual(self.fake.messages(), ["Lease 1", "letzte Meldung"])
        self.assertTrue(any("repeat" in sql for sql, _ in self.fake.updates))


class Noise(unittest.IsolatedAsyncioTestCase):
    """Der Rauschfilter am Eingang: weglassen, zaehlen - und das Geraet lebt."""

    def setUp(self):
        self.db = syslog.DatabaseManager()
        self.db.pool = self.fake = FakeDb()
        for patcher in (mock.patch.object(syslog, "disk_blocked", return_value=False),
                        mock.patch.object(syslog.LOG_RULES, "noise", syslog.lognoise.load())):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_routine_is_not_stored_but_counted(self):
        for _ in range(3):
            self.assertFalse(self.db.submit(_line("(root) CMD (test -x /usr/sbin/anacron)", 6, app="CRON")))
        self.assertTrue(self.db.submit(_line("(root) FAILED to open PAM security session", 3, app="CRON")))
        await self.db.flush()
        self.assertEqual(self.fake.messages(), ["(root) FAILED to open PAM security session"])
        await self.db._flush_last_seen()
        [counted] = [args for sql, args in self.fake.updates if "log_noise" in sql]
        self.assertEqual(counted[:3], ([1], ["cron"], [3]))
        self.assertFalse(self.db._noise)

    async def test_device_with_nothing_but_noise_is_still_alive(self):
        """Frueher galt ein Geraet als still, dessen Zeilen alle wegfielen."""
        self.db.submit(_line("(root) CMD (true)", 6, app="CRON"))
        await self.db.flush()
        self.assertFalse(self.fake.logs)
        await self.db._flush_last_seen()
        [seen] = [args for sql, args in self.fake.updates if "last_seen" in sql]
        self.assertEqual(seen[0], [self.fake.agents[("dev", "10.0.0.9")]])

    async def test_blocked_by_a_user_rule_is_alive_too(self):
        with mock.patch.object(syslog.LOG_RULES, "check", return_value="drop"):
            self.assertFalse(self.db.submit(_line("egal")))
        await self.db._flush_last_seen()
        self.assertTrue([1 for sql, _ in self.fake.updates if "last_seen" in sql])

    async def test_switched_off(self):
        syslog.LOG_RULES.noise.configure("off", ())
        self.assertTrue(self.db.submit(_line("(root) CMD (true)", 6, app="CRON")))
        syslog.LOG_RULES.noise.configure("standard", ["cron"])
        self.assertTrue(self.db.submit(_line("(root) CMD (wahr)", 6, app="CRON")))

    async def test_key_value_uses_the_full_text(self):
        """Fortinet und Co.: message ist nur die Kurzfassung."""
        data = _line("kurz", 5)
        data["raw_message"], data["extra_data"] = "der ganze Text", {"format": "kv"}
        with mock.patch.object(syslog.LOG_RULES.noise, "check", return_value=None) as check:
            self.db.submit(data)
        self.assertEqual(check.call_args.args[2], "der ganze Text")

    async def test_counters_survive_a_missing_table(self):
        """Neuer Empfaenger, altes Backend: Die Tabelle fehlt noch."""
        self.db.submit(_line("(root) CMD (true)", 6, app="CRON"))
        execute = self.fake.execute

        async def refuse(sql, *args, **kw):
            if "log_noise" in sql:
                raise asyncpg.UndefinedTableError("log_noise")
            await execute(sql, *args, **kw)

        self.fake.execute = refuse
        await self.db._flush_last_seen()                # darf nicht werfen

    async def test_settings_are_read_from_the_database(self):
        rules = syslog.LogRules()

        class Conn(FakeDb):
            async def fetch(self, sql, *args):
                if "FROM settings" in sql:
                    return [{"key": "log_noise_filter", "value": '{"mode": "strict", "keep": ["cron"]}'},
                            {"key": "log_dedup", "value": '{"enabled": false, "window_seconds": 60}'}]
                return []

            async def fetchval(self, sql, *args):
                return True

        await rules.refresh(Conn())
        self.assertEqual((rules.noise.mode, set(rules.noise.keep)), ("strict", {"cron"}))
        self.assertEqual(rules.dedup, {"enabled": False, "window_seconds": 60})


class TcpFraming(unittest.IsolatedAsyncioTestCase):
    async def _read(self, data):
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        reader.feed_eof()
        out = []
        while (message := await syslog.read_message(reader)) is not None:
            out.append(message.decode().strip())
        return [m for m in out if m]

    async def test_one_line_per_message(self):
        self.assertEqual(await self._read(b"<13>eins\n\n<13>zwei\n<13>ohne Ende"),
                         ["<13>eins", "<13>zwei", "<13>ohne Ende"])

    async def test_length_prefix(self):
        first, second = "<11>Fehler\n  in Zeile 2", "<13>größer"
        data = b"".join(b"%d %s" % (len(m.encode()), m.encode()) for m in (first, second))
        self.assertEqual(await self._read(data), [first, second])

    async def test_lines_that_only_look_like_a_length(self):
        self.assertEqual(await self._read(b"12 Flaschen Bier\n1234: Oct 15 09:13\n5\n<13>x\n"),
                         ["12 Flaschen Bier", "1234: Oct 15 09:13", "5", "<13>x"])

    async def test_connection_ends_inside_a_message(self):
        self.assertEqual(await self._read(b"50 <13>abgeschnitten"), ["<13>abgeschnitten"])


if __name__ == "__main__":
    unittest.main()
