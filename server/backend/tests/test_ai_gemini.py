# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: KI-Anbieter Gemini direkt (Anfrage, Modellliste, Fehlermeldungen, Speichern)
# ==============================================================================
"""Gemini (Google): python -m unittest discover -s tests (in server/backend).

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

BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
CFG = {**ai.DEFAULT_CONFIG, "provider": "gemini", "api_key": "AIza-test", "model": "gemini-helium"}


def _patched(handler):
    """ai._client so ersetzen, dass alle Anfragen an `handler` gehen."""
    def factory(config, timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)
    return mock.patch.object(ai, "_client", factory)


def _answer(text="Verbindung steht."):
    return {"model": "gemini-helium", "choices": [{"message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 3}}


class Catalog(unittest.TestCase):
    def test_listed_and_not_local(self):
        entry = next(p for p in ai.catalog() if p["id"] == "gemini")
        self.assertTrue(entry["needs_key"])
        self.assertFalse(entry["needs_url"])
        self.assertFalse(entry["local"])
        self.assertEqual(entry["default_model"], "gemini-helium")
        self.assertIn("aistudio.google.com", entry["key_url"])
        # Der Hinweis auf die kostenlose Stufe gehoert dazu - Logs sind heikel.
        self.assertIn("kostenlosen Stufe", entry["hint"])

    def test_endpoint_ignores_leftover_url(self):
        self.assertEqual(ai._chat_endpoint({**CFG, "webhook_url": "http://alt:11434"}),
                         f"{BASE}/chat/completions")

    def test_bearer_without_openrouter_title(self):
        h = ai._auth_headers(CFG)
        self.assertEqual(h["Authorization"], "Bearer AIza-test")
        self.assertNotIn("X-Title", h)

    def test_no_web_search(self):
        self.assertFalse(ai.supports_native_web_search(CFG))


class Requests(unittest.TestCase):
    def setUp(self):
        ai._gemini_probed.clear()

    def _capture(self, text="Das hier könnte es sein: X"):
        seen = {}

        def handler(request):
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            seen["body"] = json.loads(request.content)
            return httpx.Response(200, json=_answer(text))
        return seen, handler

    def test_chat(self):
        seen, handler = self._capture()
        with _patched(handler):
            res = asyncio.run(ai.chat(CFG, "sys", [{"role": "user", "content": "Was ist los?"}]))
        self.assertEqual(res["answer"], "Das hier könnte es sein: X")
        self.assertEqual(res["provider"], "gemini")
        self.assertEqual(seen["url"], f"{BASE}/chat/completions")
        self.assertEqual(seen["auth"], "Bearer AIza-test")
        self.assertEqual(seen["body"]["model"], "gemini-helium")
        self.assertEqual(seen["body"]["messages"][0], {"role": "system", "content": "sys"})

    def test_test_connection(self):
        seen, handler = self._capture("Verbindung steht.")
        with _patched(handler):
            res = asyncio.run(ai.test_connection(CFG))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["provider"], "gemini")
        self.assertEqual(seen["url"], f"{BASE}/chat/completions")

    def test_ask_text_default_model(self):
        seen, handler = self._capture("ok")
        with _patched(handler):
            res = asyncio.run(ai.ask_text({**CFG, "model": ""}, "sys", "prompt", web_search=True))
        self.assertEqual(res["answer"], "ok")
        self.assertEqual(seen["body"]["model"], "gemini-helium")
        self.assertNotIn("plugins", seen["body"])

    def test_google_error_list_and_bad_key(self):
        # Google antwortet im Fehlerfall teils mit einer Liste.
        body = [{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                           "status": "INVALID_ARGUMENT"}}]
        with _patched(lambda r: httpx.Response(400, json=body)):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(ai.ask_text(CFG, "sys", "prompt"))
        self.assertIn("API key not valid", str(ctx.exception))
        self.assertIn("Schlüssel stimmt nicht", str(ctx.exception))

    def test_models_text_only_without_prefix(self):
        data = {"object": "list", "data": [
            {"id": "models/gemini-helium", "object": "model", "owned_by": "google"},
            {"id": "models/gemini-4-carbon", "object": "model", "owned_by": "google"},
            {"id": "models/gemma-4-31b-it", "object": "model", "owned_by": "google"},
            {"id": "models/gemini-3.8-flash-tts", "object": "model"},
            {"id": "models/gemini-3.1-flash-image", "object": "model"},
            {"id": "models/gemini-live-1", "object": "model"},
            {"id": "models/gemini-embedding-001", "object": "model"},
            {"id": "models/imagen-4.0-generate-001", "object": "model"},
            {"id": "models/gemini-nano-banana-2.1", "object": "model"},
            {"id": "models/gemini-decision-1", "object": "model"},
            {"object": "model"},
        ]}
        seen = {}

        def handler(request):
            if request.method == "POST":
                return httpx.Response(200, json=_answer("ok"))
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            return httpx.Response(200, json=data)

        with _patched(handler):
            res = asyncio.run(ai.list_models(CFG))
        self.assertEqual(res["error"], "")
        self.assertEqual(seen["url"], f"{BASE}/models")
        self.assertEqual(seen["auth"], "Bearer AIza-test")
        self.assertEqual([m["id"] for m in res["models"]],
                         ["gemini-4-carbon", "gemini-helium", "gemma-4-31b-it"])

    def _list(self, answers, probes=None):
        """Modellliste, wenn die Probe je Modell mit (Status, Meldung) antwortet."""
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": f"models/{m}"} for m in answers]})
            body = json.loads(request.content)
            if probes is not None:
                probes.append(body)
            status, message = answers[body["model"]]
            if status == 200:
                return httpx.Response(200, json=_answer("ok"))
            return httpx.Response(status, json=[{"error": {"code": status, "message": message}}])
        with _patched(handler):
            return asyncio.run(ai.list_models(CFG))

    def test_models_unusable_hidden(self):
        probes = []
        answers = {
            "gemini-a-ok": (200, ""),
            "gemini-b-gone": (404, "This model is no longer available to new users."),
            "gemini-c-denied": (403, "Permission denied."),
            "gemini-d-no-free": (429, "Quota exceeded for metric: requests, limit: 0, model: x"),
            "gemini-e-other-api": (400, "This model only supports the Interactions API."),
            # Unklar oder voruebergehend: bleibt in der Liste.
            "gemini-f-busy": (503, "This model is currently experiencing high demand."),
            "gemini-g-limit": (429, "Quota exceeded for metric: requests, limit: 20, model: x"),
            "gemini-h-param": (400, "max_tokens is not supported with this model."),
        }
        res = self._list(answers, probes)
        self.assertEqual([m["id"] for m in res["models"]],
                         ["gemini-a-ok", "gemini-f-busy", "gemini-g-limit", "gemini-h-param"])
        self.assertEqual(len(probes), 8)
        self.assertEqual(probes[0]["messages"], [{"role": "user", "content": "ok"}])
        # Beim zweiten Laden nur noch die unklaren fragen.
        probes.clear()
        self._list(answers, probes)
        self.assertEqual({p["model"] for p in probes}, {"gemini-f-busy", "gemini-g-limit", "gemini-h-param"})

    def test_models_none_usable(self):
        res = self._list({"gemini-b-gone": (404, "gone")})
        self.assertEqual(res["models"], [])
        self.assertIn("kein Text-Modell", res["error"])

    def test_models_slow_probe_keeps_model(self):
        async def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "models/gemini-slow"}]})
            await asyncio.sleep(30)
        with _patched(handler), mock.patch.object(ai, "_GEMINI_PROBE_SECONDS", 0.05):
            res = asyncio.run(ai.list_models(CFG))
        self.assertEqual([m["id"] for m in res["models"]], ["gemini-slow"])

    def test_overloaded_message(self):
        with _patched(lambda r: httpx.Response(503, json=[{"error": {"message": "Please try again later."}}])):
            with self.assertRaises(RuntimeError) as ctx:
                asyncio.run(ai.ask_text(CFG, "sys", "prompt"))
        self.assertIn("again later. Das ist meist vorübergehend", str(ctx.exception))

    def test_models_need_key(self):
        res = asyncio.run(ai.list_models({**CFG, "api_key": ""}))
        self.assertEqual(res["models"], [])
        self.assertIn("Schlüssel", res["error"])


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
        v = self._save({}, {"provider": "gemini", "api_key": "AIza-x"})
        self.assertEqual(v["model"], "gemini-helium")
        # Gespeichert wird der Schluessel nie im Klartext (secretstore).
        self.assertEqual(secretbox.decrypt(v["api_key"]), "AIza-x")
        self.assertNotIn("AIza-x", str(v))

    def test_key_of_other_provider_not_reused(self):
        with self.assertRaises(ValueError):
            self._save({"provider": "openai", "api_key": "sk-x"}, {"provider": "gemini"})


if __name__ == "__main__":
    unittest.main()
