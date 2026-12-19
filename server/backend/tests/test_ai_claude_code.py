# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: KI-Weg "Claude-Abo" (Claude Code kopflos, Token, Werkzeuge, Fehler)
# ==============================================================================
"""Claude-Abo: python -m unittest discover -s tests (in server/backend).

Ohne Netz und ohne echtes Claude Code: an seiner Stelle laeuft ein kleines
Skript, das Aufruf, Umgebung und Eingabe als Antwort zurueckgibt.
"""

import asyncio
import json
import os
import stat
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from app import ai, claude_code

TOKEN = "sk-ant-oat01-test"
CFG = {**ai.DEFAULT_CONFIG, "provider": "claude_code", "api_key": TOKEN, "model": "sonnet"}

FAKE = textwrap.dedent(f"""\
    #!{sys.executable}
    import json, os, sys
    args = sys.argv[1:]
    prompt = sys.stdin.read()
    mode_file = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "mode")
    mode = open(mode_file).read().strip() if os.path.exists(mode_file) else ""
    if mode == "auth":
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": True,
                          "api_error_status": 401, "api_error_type": "authentication_error",
                          "result": "Failed to authenticate. API Error: 401 OAuth access token is invalid."}}))
        sys.exit(1)
    if mode == "limit":
        print(json.dumps({{"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429,
                          "result": "Claude AI usage limit reached"}}))
        sys.exit(1)
    info = {{"args": args, "prompt": prompt, "token": os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"),
            "leaked": [k for k in ("DB_PASSWORD", "JWT_SECRET", "ANTHROPIC_API_KEY") if k in os.environ],
            "home": os.environ.get("HOME"), "cwd": os.getcwd()}}
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
                      "result": "Antwort " + json.dumps(info) + " siehe https://example.org/a.",
                      "modelUsage": {{"claude-sonnet-5-5": {{}}}}, "usage": {{"output_tokens": 3}}}}))
""")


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
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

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
        with self.assertRaises(RuntimeError) as ctx:
            asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("Nutzungslimit", str(ctx.exception))

    def test_not_installed(self):
        with mock.patch.object(claude_code, "find_cli", lambda: None):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(ai.ask_text(CFG, "S", "Frage"))
        self.assertIn("nicht installiert", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
