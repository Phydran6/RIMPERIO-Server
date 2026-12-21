# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: mehrere KIs zugleich (Verbindungen, Zuordnung je Bereich,
#               Ausweichen bei Claude-Limit oder Fehler, Auswahl je Anfrage, Speichern)
# ==============================================================================
"""Mehrere KIs: python -m unittest discover -s tests (in server/backend).

Ohne Netz: Ollama ist ein httpx.MockTransport, das Claude-Abo ein Ersatz fuer
claude_code.run.
"""

import asyncio
import importlib.util
import json
import time
import unittest
from unittest import mock

import httpx

from app import ai, claude_code

TOKEN = "sk-ant-oat01-test"
OLLAMA = {"id": "kollama", "name": "Ollama im Keller", "provider": "ollama", "model": "llama3.1",
          "webhook_url": "http://192.168.1.50:11434", "webhook_header": "", "verify_tls": True,
          "api_key": "", "token_created_at": "", "token_created_estimated": False}
CFG = {**ai.DEFAULT_CONFIG, "provider": "claude_code", "api_key": TOKEN, "model": "sonnet",
       "connections": [OLLAMA], "fallback": ["kollama"]}


def _ollama(seen=None, fail=False):
    def handler(request):
        if seen is not None:
            seen.append(json.loads(request.content))
        if fail:
            return httpx.Response(500, json={"error": "kaputt"})
        return httpx.Response(200, json={"model": "llama3.1",
                                         "choices": [{"message": {"content": "Antwort von Ollama"}}]})

    def factory(config, timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)
    return mock.patch.object(ai, "_client", factory)


def _claude(answer=None, limit=False):
    async def run(token, model, system, prompt, **kw):
        if limit:
            claude_code.STATE.update({"status": "rejected", "resets_at": time.time() + 3600, "kind": "five_hour"})
            raise claude_code.LimitReached("Dein Claude-Nutzungslimit ist erreicht.", time.time() + 3600)
        return {"answer": answer or "Antwort von Claude", "model": model, "usage": {}, "sources": []}
    return mock.patch.object(claude_code, "run", run)


def _fresh_state():
    claude_code.STATE.update({"status": "", "utilization": None, "resets_at": None, "kind": "",
                              "updated_at": None, "auth_error": ""})


class _Base(unittest.TestCase):
    def setUp(self):
        _fresh_state()
        p = mock.patch.object(claude_code, "on_state", None)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(_fresh_state)


class Chain(_Base):
    def test_default_is_main_then_fallback(self):
        self.assertEqual([c["connection"] for c in ai.chain(CFG, "chat")], ["main", "kollama"])
        self.assertEqual(ai.chain(CFG, "chat")[1]["provider"], "ollama")
        self.assertEqual(ai.chain(CFG, "chat")[1]["max_logs"], CFG["max_logs"])   # gemeinsame Einstellung

    def test_plain_config_still_works(self):
        plain = {**ai.DEFAULT_CONFIG, "provider": "openrouter", "api_key": "x"}
        self.assertEqual([c["connection"] for c in ai.chain(plain)], ["main"])
        self.assertFalse(ai.available({**ai.DEFAULT_CONFIG}))

    def test_area_routing(self):
        cfg = {**CFG, "routing": {"log_explain": {"primary": "kollama", "fallback": []}}}
        self.assertEqual([c["connection"] for c in ai.chain(cfg, "log_explain")], ["kollama"])
        self.assertEqual([c["connection"] for c in ai.chain(cfg, "chat")], ["main", "kollama"])

    def test_main_off_uses_first_other(self):
        cfg = {**CFG, "provider": "off", "fallback": []}
        self.assertEqual([c["connection"] for c in ai.chain(cfg, "chat")], ["kollama"])
        self.assertTrue(ai.available(cfg, "patch_assess"))

    def test_explicit_connection(self):
        self.assertEqual([c["connection"] for c in ai.chain(CFG, "chat", "kollama")], ["kollama"])
        with self.assertRaises(ValueError):
            ai.chain(CFG, "chat", "gibtsnicht")


class Fallback(_Base):
    def test_claude_limit_falls_back_to_ollama(self):
        with _claude(limit=True), _ollama():
            res = asyncio.run(ai.ask_text(CFG, "S", "Frage", area="db_review"))
        self.assertEqual(res["answer"], "Antwort von Ollama")
        self.assertEqual(res["connection_name"], "Ollama im Keller")
        self.assertEqual(res["provider"], "ollama")
        self.assertIn("Limit erreicht", res["fallback_note"])
        self.assertEqual(res["fallback_from"][0]["connection"], "main")

    def test_known_limit_is_skipped_without_asking(self):
        claude_code.STATE.update({"status": "rejected", "resets_at": time.time() + 3600})
        with _claude(answer="darf nicht kommen"), _ollama():
            res = asyncio.run(ai.chat(CFG, "S", [{"role": "user", "content": "Was ist los?"}]))
        self.assertEqual(res["answer"], "Antwort von Ollama")
        view = ai.limit_view(CFG, "chat")
        self.assertFalse(view["limited"])
        self.assertTrue(view["claude_limited"])
        self.assertEqual(view["fallback_to"], "Ollama im Keller")

    def test_limit_without_fallback_still_blocks(self):
        claude_code.STATE.update({"status": "rejected", "resets_at": time.time() + 3600})
        cfg = {**CFG, "fallback": []}
        with self.assertRaises(claude_code.LimitReached):
            ai.precheck(cfg, "chat")
        self.assertTrue(ai.limit_view(cfg, "chat")["limited"])

    def test_primary_ok_no_fallback(self):
        with _claude(), _ollama(fail=True):
            res = asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertEqual(res["answer"], "Antwort von Claude")
        self.assertEqual(res["connection"], "main")
        self.assertNotIn("fallback_note", res)

    def test_all_fail_keeps_limit_type(self):
        with _claude(limit=True), _ollama(fail=True):
            with self.assertRaises(claude_code.LimitReached) as ctx:
                asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("Ollama im Keller", str(ctx.exception))

    def test_explicit_connection_does_not_fall_back(self):
        with _claude(), _ollama(fail=True):
            with self.assertRaises(RuntimeError):
                asyncio.run(ai.ask_text(CFG, "S", "Frage", connection="kollama"))

    def test_web_search_dropped_for_fallback(self):
        seen = []
        cfg = {**CFG, "provider": "openrouter", "api_key": "sk-or-x", "model": "anthropic/claude-sonnet-4.5",
               "routing": {"patch_assess": {"primary": "kollama", "fallback": ["main"]}}}
        with _ollama(seen):
            asyncio.run(ai.ask_text(cfg, "S", "Frage", web_search=True, area="patch_assess"))
        self.assertNotIn("plugins", seen[0])

    def test_logs_analysis_and_test_connection(self):
        class Log:
            timestamp = None
            hostname = "srv01"
            level = "error"
            source = "kernel"
            message = "Out of memory"
            raw_message = message
            facility = 1
            extra_data: dict = {}

        with _claude(limit=True), _ollama():
            res = asyncio.run(ai.ask(CFG, [Log()], "Was ist los?"))
            test = asyncio.run(ai.test_connection(CFG, "kollama"))
        self.assertEqual(res["connection"], "kollama")
        self.assertEqual(res["logs_sent"], 1)
        self.assertTrue(test["ok"])
        self.assertEqual(test["connection_name"], "Ollama im Keller")


@unittest.skipUnless(importlib.util.find_spec("aiosqlite"), "aiosqlite nicht installiert")
class Store(_Base):
    """Speichern gegen SQLite: weitere KIs, Zuordnung, Loeschen, Geheimnisse."""

    def setUp(self):
        super().setUp()
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from app.models import Base
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        tables = [t for name, t in Base.metadata.tables.items() if name in ("tenants", "settings")]

        async def init():
            async with self.engine.begin() as conn:
                await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
        asyncio.run(init())

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def test_flow(self):
        async def flow():
            async with self.Session() as db:
                await ai.save_config(db, {"provider": "claude_code", "api_key": TOKEN, "name": "Claude"})
                with self.assertRaises(ValueError):          # Ollama ohne Modell
                    await ai.save_connection(db, None, {"provider": "ollama", "webhook_url": "http://h:11434"})
                with self.assertRaises(ValueError):          # nur ein Claude-Abo
                    await ai.save_connection(db, None, {"provider": "claude_code", "api_key": TOKEN})
                conn = await ai.save_connection(db, None, {
                    "name": "Ollama", "provider": "openwebui", "webhook_url": "https://ki.firma.de/api",
                    "api_key": "sk-geheim", "model": "llama3.1"})
                self.assertTrue(conn["api_key_set"])
                self.assertEqual(conn["webhook_url"], "https://ki.firma.de")
                # Aendern ohne Schluessel: Schluessel bleibt
                conn = await ai.save_connection(db, conn["id"], {"model": "qwen3"})
                cfg = await ai.load_config(db)
                self.assertEqual(cfg["connections"][0]["api_key"], "sk-geheim")
                self.assertEqual(cfg["connections"][0]["model"], "qwen3")
                # Zuordnung
                await ai.save_routing(db, {"chat": {"primary": conn["id"], "fallback": ["main"]}}, [conn["id"]])
                with self.assertRaises(ValueError):
                    await ai.save_routing(db, {"chat": {"primary": "unbekannt"}}, None)
                cfg = await ai.load_config(db)
                self.assertEqual([c["connection"] for c in ai.chain(cfg, "chat")], [conn["id"], "main"])
                self.assertEqual([c["connection"] for c in ai.chain(cfg, "db_review")], ["main", conn["id"]])
                public = ai.public_config(cfg)
                self.assertNotIn("sk-geheim", json.dumps(public))
                self.assertNotIn(TOKEN, json.dumps(public))
                self.assertEqual(public["main_name"], "Claude")
                self.assertEqual([c["id"] for c in public["available"]], ["main", conn["id"]])
                # Hauptweg wechseln laesst die weitere KI stehen
                await ai.save_config(db, {"provider": "off"})
                self.assertEqual(len((await ai.load_config(db))["connections"]), 1)
                # Loeschen raeumt Verweise auf
                await ai.delete_connection(db, conn["id"])
                cfg = await ai.load_config(db)
                self.assertEqual(cfg["connections"], [])
                self.assertEqual(cfg["fallback"], [])
                self.assertEqual(cfg["routing"]["chat"], {"primary": "", "fallback": ["main"]})

        asyncio.run(flow())

    def test_claude_as_extra_gets_reminder_date(self):
        async def flow():
            async with self.Session() as db:
                await ai.save_config(db, {"provider": "ollama", "webhook_url": "http://h:11434", "model": "x"})
                conn = await ai.save_connection(db, None, {"provider": "claude_code", "api_key": TOKEN})
                self.assertEqual(conn["claude"]["token_state"], "ok")
                cfg = await ai.load_config(db)
                self.assertEqual(ai.claude_connection(cfg)["connection"], conn["id"])
                with self.assertRaises(ValueError):          # Haupt-KI darf jetzt kein zweites Abo sein
                    await ai.save_config(db, {"provider": "claude_code", "api_key": TOKEN})

        asyncio.run(flow())


if __name__ == "__main__":
    unittest.main()
