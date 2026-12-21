# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Analyse-Chat (Lagebericht, Verlauf, Telegram, n8n-Payload, Hintergrund-Fragen)
# ==============================================================================
"""Analyse-Chat: python -m unittest discover -s tests (in server/backend).

Die Hilfsfunktionen laufen ohne Datenbank. Der Lagebericht selbst wird gegen
SQLite geprueft, wenn `aiosqlite` installiert ist (sonst uebersprungen).
"""

import asyncio
import importlib.util
import os
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import ai, chat, secretbox, telegram_chat


# Ohne OpenBao verschluesselt secretbox - mit einem festen Testschluessel,
# damit der Test nicht vom Datenordner des Rechners abhaengt.
_KEY_ENV = mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY": "test-" * 8, "RIMPERIO_SECRET_KEY_FILE": ""})


def setUpModule():
    _KEY_ENV.start()
    secretbox.reset_cache()


def tearDownModule():
    _KEY_ENV.stop()
    secretbox.reset_cache()


class Helpers(unittest.TestCase):
    def test_keywords_skip_stopwords(self):
        kw = chat._keywords("Warum ist der Backup-Job auf nas2 gestern fehlgeschlagen?")
        self.assertIn("Backup-Job", kw)
        self.assertIn("nas2", kw)
        self.assertIn("fehlgeschlagen", kw)
        self.assertNotIn("Warum", kw)
        self.assertNotIn("gestern", kw)

    def test_hours_from_question(self):
        self.assertEqual(chat._hours_from_question("Fehler der letzten 3 Stunden"), 3)
        self.assertEqual(chat._hours_from_question("seit 2 Tagen langsam"), 48)
        self.assertEqual(chat._hours_from_question("was war diese Woche"), 168)
        self.assertEqual(chat._hours_from_question("was war heute Nacht"), 36)
        self.assertIsNone(chat._hours_from_question("Was ist los?"))
        self.assertEqual(chat._hours_from_question("letzte 9999 h"), 720)

    def test_match_hosts(self):
        agents = [{"hostname": "srv-db01.firma.local", "ip": "10.0.0.5"},
                  {"hostname": "nas2", "ip": "10.0.0.9"}, {"hostname": "pc", "ip": None}]
        names = [a["hostname"] for a in chat._match_hosts("warum ist SRV-DB01 so langsam", agents)]
        self.assertEqual(names, ["srv-db01.firma.local"])
        names = [a["hostname"] for a in chat._match_hosts("was ist mit 10.0.0.9", agents)]
        self.assertEqual(names, ["nas2"])
        # Kurze Namen nur als ganzes Wort - "pc" steckt nicht in "spcial".
        self.assertEqual(chat._match_hosts("spcial", agents), [])

    def test_clean_history(self):
        h = chat._clean_history([
            {"role": "assistant", "content": "Hallo"},            # Anfang muss Benutzer sein
            {"role": "user", "content": "A"}, {"role": "user", "content": "B"},
            {"role": "assistant", "content": "Antwort"},
            {"role": "system", "content": "böse"},
            {"role": "user", "content": "offen"},                 # unbeantwortet
        ])
        self.assertEqual([m["role"] for m in h], ["user", "assistant"])
        self.assertEqual(h[0]["content"], "A\n\nB")

    def test_summary_line(self):
        line = chat.summary_line({"logs_sent": 80, "logs_total": 12345, "alarms": 1, "checks_failed": 2,
                                  "hours": 24})
        self.assertEqual(line, "Geprüft: 80 Logzeilen (von 12.345) · 1 Alarm · 2 Prüfungen fehlgeschlagen · 24 h")

    def test_memory(self):
        m = chat.Memory(ttl_minutes=60, size=4)
        for i in range(3):
            m.add("k", f"q{i}", f"a{i}")
        self.assertEqual([x["content"] for x in m.get("k")], ["q1", "a1", "q2", "a2"])
        m._data["k"] = (datetime.utcnow() - timedelta(hours=2), m._data["k"][1])
        self.assertEqual(m.get("k"), [])

    def test_prompt_area(self):
        self.assertIn("chat", ai.AREAS)
        self.assertEqual(ai.prompt_for({}, "chat", chat.DEFAULT_CHAT_PROMPT), chat.DEFAULT_CHAT_PROMPT)
        self.assertEqual(ai.prompt_for({"prompts": {"chat": "eigen"}}, "chat", "x"), "eigen")


class Telegram(unittest.TestCase):
    def test_split_message(self):
        text = ("a" * 3000 + "\n\n") * 3
        parts = telegram_chat.split_message(text)
        self.assertTrue(all(len(p) <= telegram_chat.TELEGRAM_LIMIT for p in parts))
        self.assertEqual("".join(parts).replace("\n", ""), "a" * 9000)
        self.assertEqual(telegram_chat.split_message(""), ["(leere Antwort)"])

    def test_allowed_chats(self):
        self.assertEqual(telegram_chat.allowed_chats({"chat_id": "-100", "chat_ids": ""}), ["-100"])
        self.assertEqual(telegram_chat.allowed_chats({"chat_id": "-100", "chat_ids": "1, 2;3"}), ["1", "2", "3"])


class N8nPayload(unittest.TestCase):
    def test_chat_goes_to_n8n_with_question_and_messages(self):
        sent = {}

        async def fake(config, payload):
            sent.update(payload)
            return {"answer": "Das hier könnte es sein: X", "model": "n8n", "usage": {}}

        with mock.patch.object(ai, "_ask_n8n", fake):
            res = asyncio.run(ai.chat({"provider": "n8n_local", "webhook_url": "http://x"}, "sys",
                                      [{"role": "user", "content": "Frage + Bericht"}],
                                      extra={"user_question": "Frage"}))
        self.assertEqual(res["answer"], "Das hier könnte es sein: X")
        self.assertEqual(sent["kind"], "chat")
        self.assertEqual(sent["question"], "Frage + Bericht")
        self.assertEqual(sent["user_question"], "Frage")
        self.assertEqual(sent["system"], "sys")

    def test_off_refuses(self):
        with self.assertRaises(ValueError):
            asyncio.run(ai.chat({"provider": "off"}, "s", [{"role": "user", "content": "x"}]))


@unittest.skipUnless(importlib.util.find_spec("aiosqlite"), "aiosqlite nicht installiert")
class Report(unittest.TestCase):
    """Lagebericht gegen SQLite: richtige Zeilen, Belege, Alarme, Checks."""

    def setUp(self):
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from app.models import Base
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        tables = [t for name, t in Base.metadata.tables.items()
                  if name in ("tenants", "agents", "logs", "rmm_alerts", "checks", "check_results",
                              "nas_devices", "stored_secrets", "patch_runs", "notifications", "system_events")]

        async def init():
            async with self.engine.begin() as conn:
                await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
        asyncio.run(init())

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def _seed(self):
        from app.models import Agent, Check, CheckResult, Log, RmmAlert
        now = datetime.utcnow()

        async def run():
            async with self.Session() as db:
                db.add_all([
                    Agent(id=1, hostname="srv-db01", ip_address="10.0.0.5", agent_uid="a1",
                          rmm_last_seen=now - timedelta(hours=3)),
                    Agent(id=2, hostname="web01", ip_address="10.0.0.6", agent_uid="a2", rmm_last_seen=now),
                ])
                await db.flush()
                db.add_all([
                    Log(id=10, agent_id=1, hostname="srv-db01", timestamp=now - timedelta(hours=1),
                        level="error", source="postgres", message="could not write to file: No space left on device"),
                    Log(id=11, agent_id=1, hostname="srv-db01", timestamp=now - timedelta(minutes=50),
                        level="info", source="cron", message="backup started"),
                    Log(id=12, agent_id=2, hostname="web01", timestamp=now - timedelta(minutes=10),
                        level="warning", source="nginx", message="upstream timed out"),
                    Log(id=13, agent_id=2, hostname="web01", timestamp=now - timedelta(days=5),
                        level="error", source="nginx", message="uralt"),
                    RmmAlert(agent_id=1, kind="disk", severity="critical", message="Platte C: 98 %"),
                    Check(id=1, name="Postgres-Port", type="port"),
                ])
                await db.flush()
                db.add(CheckResult(check_id=1, agent_id=1, status="fail", value="closed"))
                await db.commit()
        asyncio.run(run())

    def test_report_focuses_on_named_host(self):
        self._seed()

        async def run():
            async with self.Session() as db:
                return await chat.gather(db, "Warum ist srv-db01 kaputt?", max_logs=50)
        rep = asyncio.run(run())
        ids = [x["id"] for x in rep["logs"]]
        self.assertEqual(rep["focus_hosts"], ["srv-db01"])
        self.assertIn(10, ids)
        self.assertIn(11, ids)          # alles vom genannten Gerät, auch Info
        self.assertIn(12, ids)          # Warnungen anderer Geräte zum Vergleich
        self.assertNotIn(13, ids)       # außerhalb des Zeitraums
        self.assertIn("Platte C: 98 %", rep["text"])
        self.assertIn("Postgres-Port", rep["text"])
        self.assertIn("OFFLINE", rep["text"])
        self.assertIn("[#10]", rep["text"])
        self.assertEqual(rep["stats"]["alarms"], 1)
        self.assertEqual(rep["stats"]["checks_failed"], 1)
        self.assertEqual(rep["stats"]["offline"], 1)

    def test_ask_returns_cited_evidence(self):
        self._seed()
        seen = {}

        async def fake_chat(config, system, messages, max_tokens=2500, extra=None, **kw):
            seen["messages"] = messages
            seen["extra"] = extra
            return {"answer": "Das hier könnte es sein: Platte voll [#10].", "model": "fake", "usage": {},
                    "provider": "anthropic", "duration_seconds": 0.1}

        async def run():
            async with self.Session() as db:
                with mock.patch.object(ai, "chat", fake_chat):
                    return await chat.ask(db, "Was ist los?", history=[
                        {"role": "user", "content": "Hallo"}, {"role": "assistant", "content": "Hi"}],
                        config={"provider": "anthropic", "api_key": "x", "max_logs": 100})
        res = asyncio.run(run())
        self.assertEqual([e["id"] for e in res["evidence"]], [10])
        self.assertTrue(res["summary"].startswith("Geprüft: "))
        self.assertEqual([m["role"] for m in seen["messages"]], ["user", "assistant", "user"])
        self.assertIn("LAGEBERICHT", seen["messages"][-1]["content"])
        self.assertEqual(seen["extra"]["user_question"], "Was ist los?")



def _prepared(config=None):
    return {"config": config or {"provider": "openrouter", "model": "x/y:free"}, "system": "s",
            "messages": [{"role": "user", "content": "q"}], "question": "Was ist los?", "channel": "app",
            "started": 0.0,
            "report": {"text": "", "logs": [{"id": 7, "message": "m"}], "hours": 24, "focus_hosts": [],
                       "stats": {"logs_sent": 1, "hours": 24}}}


class Jobs(unittest.TestCase):
    """Fragen im Hintergrund: sofort annehmen, Antwort abholen, Obergrenze."""

    def tearDown(self):
        chat._jobs.clear()

    def test_job_runs_and_result_is_fetched_by_owner_only(self):
        async def fake_chat(config, system, messages, max_tokens=2500, extra=None, **kw):
            await asyncio.sleep(0.05)
            return {"answer": "Platte voll [#7]", "model": "m", "provider": "openrouter"}

        async def run():
            with mock.patch.object(ai, "chat", fake_chat):
                job = chat.start_job(_prepared(), owner="1")
                self.assertEqual(job["status"], "running")
                self.assertIsNone(chat.get_job(job["job"], owner="2"))    # fremder Benutzer
                await asyncio.sleep(0.2)
                return chat.get_job(job["job"], owner="1")
        res = asyncio.run(run())
        self.assertEqual(res["status"], "done")
        self.assertEqual([e["id"] for e in res["result"]["evidence"]], [7])

    def test_deadline_gives_clear_message(self):
        async def slow_chat(config, system, messages, max_tokens=2500, extra=None, **kw):
            await asyncio.sleep(5)

        async def run():
            with mock.patch.object(ai, "chat", slow_chat), mock.patch.object(chat, "ANSWER_DEADLINE", 0.05):
                job = chat.start_job(_prepared(), owner="1")
                await asyncio.sleep(0.3)
                return chat.get_job(job["job"], owner="1")
        res = asyncio.run(run())
        self.assertEqual(res["status"], "error")
        self.assertIn("nicht geantwortet", res["error"])
        self.assertIn("OpenRouter", res["error"])

    def test_error_is_reported(self):
        async def bad_chat(config, system, messages, max_tokens=2500, extra=None, **kw):
            raise RuntimeError("OpenRouter hat mit HTTP 429 geantwortet")

        async def run():
            with mock.patch.object(ai, "chat", bad_chat):
                job = chat.start_job(_prepared(), owner="1")
                await asyncio.sleep(0.05)
                return chat.get_job(job["job"], owner="1")
        res = asyncio.run(run())
        self.assertEqual(res["status"], "error")
        self.assertIn("429", res["error"])

    def test_limit_per_user(self):
        async def slow_chat(config, system, messages, max_tokens=2500, extra=None, **kw):
            await asyncio.sleep(5)

        async def run():
            with mock.patch.object(ai, "chat", slow_chat):
                for _ in range(chat.JOB_MAX_RUNNING):
                    chat.start_job(_prepared(), owner="1")
                with self.assertRaises(ValueError):
                    chat.start_job(_prepared(), owner="1")
                chat.start_job(_prepared(), owner="2")               # andere Benutzer nicht betroffen
                for t in list(chat._tasks):
                    t.cancel()
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()


class ProviderSwitchKeepsNoForeignKey(unittest.TestCase):
    """Wechselt der Anbieter, darf der alte Schluessel nicht mitwandern."""

    def _save(self, current, incoming):
        row = mock.Mock()
        res = mock.Mock()
        res.scalar_one_or_none.return_value = row
        db = mock.Mock()
        db.execute = mock.AsyncMock(return_value=res)
        db.commit = mock.AsyncMock()
        cfg = {**ai.DEFAULT_CONFIG, **current}
        with mock.patch.object(ai, "load_config", mock.AsyncMock(return_value=cfg)):
            asyncio.run(ai.save_config(db, incoming))
        return row.value

    def test_switch_clears_key(self):
        v = self._save({"provider": "anthropic", "api_key": "sk-ant-x"},
                       {"provider": "ollama", "webhook_url": "http://10.0.0.5:11434", "model": "llama3"})
        self.assertEqual(v["api_key"], "")
        self.assertEqual(v["webhook_url"], "http://10.0.0.5:11434")

    def test_same_provider_keeps_key(self):
        v = self._save({"provider": "anthropic", "api_key": "sk-ant-x"}, {"provider": "anthropic", "model": "m"})
        self.assertEqual(secretbox.decrypt(v["api_key"]), "sk-ant-x")
        self.assertNotIn("sk-ant-x", str(v))

    def test_switch_needs_new_key(self):
        with self.assertRaises(ValueError):
            self._save({"provider": "anthropic", "api_key": "sk-ant-x"}, {"provider": "openai"})
