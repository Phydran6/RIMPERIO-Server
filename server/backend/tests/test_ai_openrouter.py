# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: KI-Anbieter OpenRouter (Anfrage, Modellliste, kostenlose Modelle, Websuche, Speichern)
# ==============================================================================
"""OpenRouter: python -m unittest discover -s tests (in server/backend).

Ohne Netz: die Gegenstelle ist ein httpx.MockTransport.
"""

import asyncio
import json
import os
import unittest
from unittest import mock

import httpx

from app import ai, secretbox


# Ohne OpenBao verschluesselt secretbox - mit einem festen Testschluessel,
# damit der Test nicht vom Datenordner des Rechners abhaengt.
_KEY_ENV = mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY": "test-" * 8, "RIMPERIO_SECRET_KEY_FILE": ""})


def setUpModule():
    _KEY_ENV.start()
    secretbox.reset_cache()


def tearDownModule():
    _KEY_ENV.stop()
    secretbox.reset_cache()

CFG = {**ai.DEFAULT_CONFIG, "provider": "openrouter", "api_key": "sk-or-test",
       "model": "anthropic/claude-sonnet-4.5"}


def _patched(handler):
    """ai._client so ersetzen, dass alle Anfragen an `handler` gehen."""
    def factory(config, timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)
    return mock.patch.object(ai, "_client", factory)


def _answer(text="Verbindung steht.", annotations=None):
    message = {"role": "assistant", "content": text}
    if annotations is not None:
        message["annotations"] = annotations
    return {"model": "anthropic/claude-sonnet-4.5", "choices": [{"message": message}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3}}


class Catalog(unittest.TestCase):
    def test_listed_and_not_local(self):
        entry = next(p for p in ai.catalog() if p["id"] == "openrouter")
        self.assertTrue(entry["needs_key"])
        self.assertFalse(entry["needs_url"])
        self.assertFalse(entry["local"])
        self.assertEqual(entry["default_model"], "openrouter/free")

    def test_endpoint(self):
        self.assertEqual(ai._chat_endpoint(CFG), "https://openrouter.ai/api/v1/chat/completions")

    def test_headers_without_referer(self):
        h = ai._auth_headers(CFG)
        self.assertEqual(h["Authorization"], "Bearer sk-or-test")
        self.assertEqual(h["X-Title"], "RIMPERIO")
        self.assertNotIn("HTTP-Referer", h)
        self.assertNotIn("X-Title", ai._auth_headers({**CFG, "provider": "openai"}))


class Requests(unittest.TestCase):
    def test_chat(self):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_answer("Das hier könnte es sein: X"))

        with _patched(handler):
            res = asyncio.run(ai.chat(CFG, "sys", [{"role": "user", "content": "Was ist los?"}]))
        self.assertEqual(res["answer"], "Das hier könnte es sein: X")
        self.assertEqual(res["provider"], "openrouter")
        self.assertEqual(seen["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(seen["auth"], "Bearer sk-or-test")
        self.assertEqual(seen["body"]["model"], "anthropic/claude-sonnet-4.5")
        self.assertEqual(seen["body"]["messages"][0], {"role": "system", "content": "sys"})

    def test_test_connection(self):
        with _patched(lambda r: httpx.Response(200, json=_answer())):
            res = asyncio.run(ai.test_connection(CFG))
        self.assertTrue(res["ok"], res)

    def test_web_search_plugin_and_sources(self):
        seen = {}
        notes = [{"type": "url_citation", "url_citation": {"url": "https://a.example/x", "title": "A"}},
                 {"type": "url_citation", "url_citation": {"url": "https://a.example/x", "title": "A"}},
                 {"type": "url_citation", "url_citation": {"url": "https://b.example/y", "title": "B"}}]

        def handler(request):
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_answer("{}", notes))

        self.assertTrue(ai.supports_native_web_search(CFG))
        with _patched(handler):
            res = asyncio.run(ai.ask_text(CFG, "sys", "prompt", web_search=True))
        self.assertEqual(seen["body"]["plugins"][0]["id"], "web")
        self.assertEqual([s["url"] for s in res["sources"]], ["https://a.example/x", "https://b.example/y"])

        with _patched(handler):
            asyncio.run(ai.ask_text(CFG, "sys", "prompt"))
        self.assertNotIn("plugins", seen["body"])

    def test_402_explains_credits(self):
        with _patched(lambda r: httpx.Response(402, json={"error": {"message": "Insufficient credits"}})):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(ai.ask_text(CFG, "sys", "prompt"))
        self.assertIn("Insufficient credits", str(ctx.exception))
        self.assertIn("Guthaben", str(ctx.exception))

    def test_models_with_price_free_first(self):
        text = {"output_modalities": ["text"]}
        data = {"data": [
            {"id": "openai/gpt-5", "name": "OpenAI: GPT-5", "architecture": text,
             "pricing": {"prompt": "0.00000125", "completion": "0.00001"}},
            {"id": "openrouter/auto", "name": "Auto Router", "architecture": {"output_modalities": ["text", "image"]},
             "pricing": {"prompt": "-1", "completion": "-1"}},
            {"id": "google/gemma-4-31b-it:free", "name": "Google: Gemma 4 31B (free)", "architecture": text,
             "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "openrouter/free", "name": "Free Models Router", "architecture": text,
             "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "google/lyria-3-pro-preview", "name": "Lyria", "architecture": {"output_modalities": ["text", "audio"]},
             "pricing": {"prompt": "0", "completion": "0"}},
            {"name": "ohne id"},
        ]}
        with _patched(lambda r: httpx.Response(200, json=data)):
            res = asyncio.run(ai.list_models({"provider": "openrouter"}))
        self.assertEqual(res["error"], "")
        ids = [m["id"] for m in res["models"]]
        # Kostenlose zuerst, der Router fuer kostenlose ganz oben; Musikmodelle raus.
        self.assertEqual(ids, ["openrouter/free", "google/gemma-4-31b-it:free", "openai/gpt-5", "openrouter/auto"])
        by_id = {m["id"]: m for m in res["models"]}
        self.assertEqual(by_id["openai/gpt-5"]["label"], "OpenAI: GPT-5 · 1.25 $ / 10 $ je 1 Mio. Token")
        self.assertFalse(by_id["openai/gpt-5"]["free"])
        self.assertTrue(by_id["google/gemma-4-31b-it:free"]["free"])
        self.assertTrue(by_id["google/gemma-4-31b-it:free"]["label"].endswith("kostenlos"))
        # -1 heisst "je nach Modell" - kostet Guthaben, ist nicht kostenlos.
        self.assertFalse(by_id["openrouter/auto"]["free"])
        self.assertIn("braucht Guthaben", by_id["openrouter/auto"]["label"])

    def test_no_paid_web_search_with_free_model(self):
        self.assertFalse(ai.supports_native_web_search({"provider": "openrouter", "model": "openrouter/free"}))
        self.assertFalse(ai.supports_native_web_search({"provider": "openrouter", "model": "x/y:free"}))
        self.assertFalse(ai.supports_native_web_search({"provider": "openrouter", "model": ""}))
        self.assertTrue(ai.supports_native_web_search(CFG))
        self.assertTrue(ai.supports_native_web_search({"provider": "anthropic"}))
        self.assertFalse(ai.supports_native_web_search({"provider": "openai"}))


class Save(unittest.TestCase):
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

    def test_default_model(self):
        v = self._save({}, {"provider": "openrouter", "api_key": "sk-or-x"})
        self.assertEqual(v["model"], "openrouter/free")
        self.assertEqual(secretbox.decrypt(v["api_key"]), "sk-or-x")
        self.assertNotIn("sk-or-x", str(v))

    def test_needs_key(self):
        with self.assertRaises(ValueError):
            self._save({"provider": "anthropic", "api_key": "sk-ant-x"}, {"provider": "openrouter"})


if __name__ == "__main__":
    unittest.main()
