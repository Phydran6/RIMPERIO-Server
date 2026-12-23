# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: KI-Weg "Claude-Abo" (Claude Code kopflos, Token, Werkzeuge, Fehler,
#               Nutzungslimit, Token-Ablauf, Anmelde-Assistent)
# ==============================================================================
"""Claude-Abo: python -m unittest discover -s tests (in server/backend).

Ohne Netz und ohne echtes Claude Code: an seiner Stelle laeuft ein kleines
Skript, das Aufruf, Umgebung und Eingabe als Antwort zurueckgibt.
"""

import asyncio
import importlib.util
import json
import os
import stat
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import ai, claude_code

TOKEN = "sk-ant-oat01-test"
CFG = {**ai.DEFAULT_CONFIG, "provider": "claude_code", "api_key": TOKEN, "model": "sonnet"}

FAKE = textwrap.dedent(f"""\
    #!{sys.executable}
    import json, os, sys, time, tty
    args = sys.argv[1:]
    mode_file = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "mode")
    mode = open(mode_file).read().strip() if os.path.exists(mode_file) else ""
    def emit(obj):
        print(json.dumps(obj), flush=True)
    if args[:1] == ["setup-token"]:
        # Wie Claude Code: Link als OSC-8-Verweis, dann auf den Code warten.
        tty.setraw(0)        # vor der Aufforderung - das Umschalten verwirft wartende Eingaben
        url = "https://claude.ai/oauth/authorize?code=true&state=abc"
        sys.stdout.write("Opening browser to sign in\\r\\n\\x1b]8;id=1;" + url + "\\x07" + url
                         + "\\x1b]8;;\\x07\\r\\n\\x1b[2CPaste code here if prompted > ")
        sys.stdout.flush()
        # Kommt Enter zusammen mit dem Code an, ist es (wie im Original seit 2.1.x)
        # nur eingefuegter Text - abgeschickt wird erst mit einem Enter fuer sich.
        code = ""
        while True:
            chunk = os.read(0, 4096).decode()
            if chunk == "\\r":
                break
            code += chunk
            sys.stdout.write("*" * len(chunk))
            sys.stdout.flush()
        if code == "gut#abc":
            sys.stdout.write("\\r\\nYour OAuth token (valid for 1 year):\\r\\n\\r\\n"
                             "sk-ant-oat01-" + "A" * 90 + "\\r\\n\\r\\nStore this token securely.\\r\\n")
        else:
            sys.stdout.write("\\r\\nOAuth error: That code wasn't accepted. Press Enter to retry.\\r\\n")
        sys.stdout.flush()
        time.sleep(30)
        sys.exit(0)
    prompt = sys.stdin.read()
    emit({{"type": "system", "subtype": "init"}})
    reset = int(time.time() + 3 * 3600) * 1000
    if mode == "auth":
        emit({{"type": "result", "subtype": "success", "is_error": True,
              "api_error_status": 401, "api_error_type": "authentication_error",
              "result": "Failed to authenticate. API Error: 401 OAuth access token is invalid."}})
        sys.exit(1)
    if mode == "limit":
        emit({{"type": "rate_limit_event", "rate_limit_info": {{"status": "rejected", "resetsAt": reset,
              "utilization": 1.0, "rateLimitType": "five_hour"}}}})
        emit({{"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
              "result": "You've hit your session limit · resets 3:45pm"}})
        sys.exit(1)
    if mode == "limit-text":
        emit({{"type": "result", "subtype": "success", "is_error": True,
              "result": "You've hit your weekly limit · resets Dec 22, 12am"}})
        sys.exit(1)
    status = "allowed_warning" if mode == "warn" else "allowed"
    emit({{"type": "rate_limit_event", "rate_limit_info": {{"status": status, "resetsAt": reset,
          "utilization": 0.85 if mode == "warn" else 0.2, "rateLimitType": "five_hour"}}}})
    info = {{"args": args, "prompt": prompt, "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
            "leaked": [k for k in ("DB_PASSWORD", "JWT_SECRET", "ANTHROPIC_API_KEY") if k in os.environ],
            "home": os.environ.get("HOME"), "cwd": os.getcwd()}}
    emit({{"type": "assistant", "message": {{"content": [{{"type": "text", "text": "..."}}]}}}})
    emit({{"type": "result", "subtype": "success", "is_error": False,
          "result": "Antwort " + json.dumps(info) + " siehe https://example.org/a.",
          "modelUsage": {{"claude-sonnet-5-5": {{}}}}, "usage": {{"output_tokens": 3}}}})
""")


def _fresh_state():
    claude_code.STATE.update({"status": "", "utilization": None, "resets_at": None, "kind": "",
                              "updated_at": None, "auth_error": ""})


class _Fake(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.bin = os.path.join(self.tmp, "claude")
        with open(self.bin, "w") as fh:
            fh.write(FAKE)
        os.chmod(self.bin, os.stat(self.bin).st_mode | stat.S_IEXEC)
        self.home = os.path.join(self.tmp, "home")
        patches = [
            mock.patch.dict(os.environ, {"RIMPERIO_CLAUDE_BIN": self.bin, "DB_PASSWORD": "geheim",
                                         "JWT_SECRET": "geheim", "ANTHROPIC_API_KEY": "sk-ant-api03-x"}),
            mock.patch.object(claude_code, "_HOME", self.home),
            mock.patch.object(claude_code, "on_state", None),     # keine Datenbank im Test
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        _fresh_state()
        self.addCleanup(_fresh_state)

    def mode(self, value: str) -> None:
        """Was das Ersatz-Skript tun soll (eine Datei: die Umgebung reicht Claude Code nicht weiter)."""
        with open(os.path.join(self.tmp, "mode"), "w") as fh:
            fh.write(value)

    def info(self, answer: str) -> dict:
        return json.loads(answer[len("Antwort "):answer.index(" siehe ")])


class Catalog(unittest.TestCase):
    def test_listed(self):
        entry = next(p for p in ai.catalog() if p["id"] == "claude_code")
        self.assertTrue(entry["needs_key"])
        self.assertFalse(entry["needs_url"])
        self.assertEqual(entry["default_model"], "sonnet")
        self.assertIn("setup-token", entry["key_hint"])

    def test_models_without_request(self):
        res = asyncio.run(ai.list_models(CFG))
        self.assertEqual(res["error"], "")
        self.assertEqual(res["models"][0]["id"], "sonnet")

    def test_web_search(self):
        self.assertTrue(ai.supports_native_web_search(CFG))

    def test_token_check(self):
        self.assertIsNone(claude_code.check_token(TOKEN))
        self.assertIn("API-Schlüssel", claude_code.check_token("sk-ant-api03-abc"))
        self.assertIsNotNone(claude_code.check_token("sk-or-v1-abc"))

    def test_flatten(self):
        self.assertEqual(claude_code.flatten([{"role": "user", "content": "Hallo"}]), "Hallo")
        text = claude_code.flatten([{"role": "user", "content": "A"}, {"role": "assistant", "content": "B"},
                                    {"role": "user", "content": "C"}])
        self.assertLess(text.index("[Benutzer]\nA"), text.index("[Assistent]\nB"))
        self.assertTrue(text.endswith("C"))


class Runs(_Fake):
    def test_ask_without_tools_and_secrets(self):
        res = asyncio.run(ai.ask_text(CFG, "System", "Frage"))
        info = self.info(res["answer"])
        args = info["args"]
        self.assertEqual(info["token"], TOKEN)
        self.assertEqual(info["leaked"], [])
        self.assertEqual(info["home"], self.home)
        self.assertNotEqual(os.path.realpath(info["cwd"]), os.path.realpath(os.getcwd()))
        self.assertFalse(os.path.exists(info["cwd"]))          # Arbeitsordner wieder weg
        self.assertEqual(args[args.index("--tools") + 1], "")  # keine Werkzeuge
        self.assertEqual(args[args.index("--model") + 1], "sonnet")
        self.assertEqual(args[args.index("--system-prompt") + 1], "System")
        self.assertIn("--strict-mcp-config", args)
        self.assertNotIn("--bare", args)                       # --bare liest das Abo-Token nicht
        self.assertEqual(info["prompt"], "Frage")
        self.assertEqual(res["model"], "claude-sonnet-5-5")
        self.assertEqual(res["provider"], "claude_code")
        self.assertEqual(res["sources"], [])

    def test_web_search_only_tool(self):
        res = asyncio.run(ai.ask_text(CFG, "S", "Frage", web_search=True))
        args = self.info(res["answer"])["args"]
        self.assertEqual(args[args.index("--tools") + 1], "WebSearch")
        self.assertEqual(args[args.index("--allowedTools") + 1], "WebSearch")
        self.assertEqual(res["sources"], [{"title": "", "url": "https://example.org/a"}])

    def test_chat_history(self):
        res = asyncio.run(ai.chat(CFG, "S", [{"role": "user", "content": "Erst"},
                                             {"role": "assistant", "content": "Antwort1"},
                                             {"role": "user", "content": "Dann"}]))
        prompt = self.info(res["answer"])["prompt"]
        self.assertIn("Antwort1", prompt)
        self.assertTrue(prompt.endswith("Dann"))

    def test_connection_test(self):
        res = asyncio.run(ai.test_connection(CFG))
        self.assertTrue(res["ok"], res)
        self.assertIn("Claude-Abo", res["message"])

    def test_auth_error(self):
        self.mode("auth")
        with self.assertRaises(RuntimeError) as ctx:
            asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("setup-token", str(ctx.exception))

    def test_limit(self):
        self.mode("limit")
        with self.assertRaises(claude_code.LimitReached) as ctx:
            asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("Nutzungslimit ist erreicht", str(ctx.exception))
        self.assertIn("Wieder verfügbar", str(ctx.exception))
        state = claude_code.public_state()
        self.assertTrue(state["limited"])
        self.assertEqual(state["utilization"], 100.0)
        self.assertTrue(state["resets_text"])
        # Bis zum Zuruecksetzen wird Claude Code gar nicht mehr gestartet.
        self.mode("")
        with mock.patch("asyncio.create_subprocess_exec", side_effect=AssertionError("gestartet")):
            with self.assertRaises(claude_code.LimitReached):
                asyncio.run(ai.chat(CFG, "S", [{"role": "user", "content": "Noch eine"}]))

    def test_limit_over_after_reset(self):
        claude_code.STATE.update({"status": "rejected", "resets_at": time.time() - 5})
        self.assertIsNone(claude_code.blocked())
        self.assertFalse(claude_code.public_state()["limited"])
        res = asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertEqual(res["rate_limit"]["status"], "allowed")

    def test_limit_from_text_only(self):
        self.mode("limit-text")
        with self.assertRaises(claude_code.LimitReached) as ctx:
            asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("Wochenlimit", str(ctx.exception))
        self.assertIn("Dec 22", str(ctx.exception))

    def test_usage_warning(self):
        self.mode("warn")
        res = asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertTrue(res["rate_limit"]["warning"])
        self.assertEqual(res["rate_limit"]["utilization"], 85.0)
        self.assertEqual(res["rate_limit"]["kind"], "five_hour")

    def test_auth_error_is_remembered(self):
        self.mode("auth")
        with self.assertRaises(RuntimeError):
            asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        cfg = {**CFG, "token_created_at": "2026-12-01T00:00:00Z"}
        self.assertEqual(ai.claude_status(cfg)["token_state"], "invalid")
        self.mode("")
        asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertEqual(claude_code.public_state()["auth_error"], "")

    def test_not_installed(self):
        with mock.patch.object(claude_code, "find_cli", lambda: None):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("nicht installiert", str(ctx.exception))


class Expiry(unittest.TestCase):
    def cfg(self, days_ago: float) -> dict:
        when = datetime.utcnow() - timedelta(days=days_ago)
        return {**CFG, "token_created_at": when.isoformat(timespec="seconds") + "Z"}

    def test_fresh(self):
        info = ai.token_expiry(self.cfg(0))
        self.assertEqual(info["token_state"], "ok")
        self.assertIn(info["token_days_left"], (364, 365))

    def test_soon_and_expired(self):
        self.assertEqual(ai.token_expiry(self.cfg(350))["token_state"], "soon")
        self.assertEqual(ai.token_expiry(self.cfg(366))["token_state"], "expired")

    def test_other_provider(self):
        info = ai.token_expiry({**self.cfg(10), "provider": "anthropic"})
        self.assertIsNone(info["token_expires_at"])

    def test_public_config_has_status(self):
        safe = ai.public_config(self.cfg(1))
        self.assertNotIn("api_key", safe)
        self.assertNotIn("token_reminded", safe)
        self.assertEqual(safe["claude"]["token_state"], "ok")
        self.assertIn("usage", safe["claude"])

    def test_reset_text(self):
        now = time.time()
        self.assertTrue(claude_code.reset_text(now + 60).startswith(("um ", "am ")))
        self.assertTrue(claude_code.reset_text(now + 3 * 86400).startswith("am "))
        self.assertEqual(claude_code.reset_text(None), "")
        self.assertEqual(claude_code._epoch(1766000000000), 1766000000.0)   # Millisekunden
        self.assertEqual(claude_code._utilization(0.5), 50.0)


class Login(_Fake):
    def test_login_ok(self):
        async def flow():
            start = await claude_code.login_start()
            self.assertEqual(start["url"], "https://claude.ai/oauth/authorize?code=true&state=abc")
            return await claude_code.login_finish(start["login_id"], " gut#abc ")
        token = asyncio.run(flow())
        self.assertEqual(token, "sk-ant-oat01-" + "A" * 90)
        self.assertIsNone(claude_code.check_token(token))
        self.assertEqual(claude_code._LOGINS, {})

    def test_login_wrong_code(self):
        async def flow():
            start = await claude_code.login_start()
            return await claude_code.login_finish(start["login_id"], "falsch")
        with self.assertRaises(ValueError) as ctx:
            asyncio.run(flow())
        self.assertIn("nicht angenommen", str(ctx.exception))

    def test_login_unknown(self):
        with self.assertRaises(ValueError):
            asyncio.run(claude_code.login_finish("gibtsnicht", "x"))

    def test_login_cancel(self):
        start = asyncio.run(claude_code.login_start())
        session = claude_code._LOGINS[start["login_id"]]
        pid = session.pid
        claude_code.login_cancel(start["login_id"])
        self.assertEqual(claude_code._LOGINS, {})
        with self.assertRaises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)


@unittest.skipUnless(importlib.util.find_spec("aiosqlite"), "aiosqlite nicht installiert")
class Reminder(unittest.TestCase):
    """Erinnerung vor dem Ablauf und Speichern ueber save_config - gegen SQLite."""

    def setUp(self):
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        from app.models import Base
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.Session = async_sessionmaker(self.engine, expire_on_commit=False)
        tables = [t for name, t in Base.metadata.tables.items()
                  if name in ("tenants", "settings", "notifications", "agents")]

        async def init():
            async with self.engine.begin() as conn:
                await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables))
        asyncio.run(init())

    def tearDown(self):
        asyncio.run(self.engine.dispose())

    def test_save_sets_date_and_reminds_once(self):
        from sqlalchemy import select
        from app.models import Notification, Setting

        async def flow():
            async with self.Session() as db:
                saved = await ai.save_config(db, {"provider": "claude_code", "api_key": TOKEN})
                self.assertEqual(saved["claude"]["token_state"], "ok")
                self.assertFalse(saved["claude"]["token_estimated"])
                self.assertIsNone(await ai.claude_watch_once(db))          # frisch: nichts zu melden
                # 360 Tage alt: Erinnerung "7 Tage", aber nur einmal
                row = (await db.execute(select(Setting).where(Setting.key == ai.SETTING_KEY))).scalar_one()
                old = (datetime.utcnow() - timedelta(days=360)).isoformat(timespec="seconds") + "Z"
                row.value = {**row.value, "token_created_at": old}
                await db.commit()
                self.assertEqual(await ai.claude_watch_once(db), "7")
                self.assertIsNone(await ai.claude_watch_once(db))
                titles = (await db.execute(select(Notification.title))).scalars().all()
                self.assertEqual(len(titles), 1)
                self.assertIn("läuft in", titles[0])
                # Speichern ohne neues Token laesst das Datum stehen
                await ai.save_config(db, {"provider": "claude_code", "system_prompt": "x"})
                self.assertEqual((await ai.load_config(db))["token_created_at"], old)
                # Anderer Weg: Datum weg
                await ai.save_config(db, {"provider": "anthropic", "api_key": "sk-ant-api03-x"})
                self.assertEqual((await ai.load_config(db))["token_created_at"], "")

        asyncio.run(flow())

    def test_migrate_estimates_date(self):
        from app.models import Setting

        async def flow():
            async with self.Session() as db:
                db.add(Setting(key=ai.SETTING_KEY, value={"provider": "claude_code", "api_key": TOKEN}))
                await db.commit()
                await ai.migrate_token_date(db)
                info = ai.token_expiry(await ai.load_config(db))
                self.assertTrue(info["token_estimated"])
                self.assertEqual(info["token_state"], "ok")

        asyncio.run(flow())


if __name__ == "__main__":
    unittest.main()
