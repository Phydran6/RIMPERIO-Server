# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Single Sign-on fuer die App (ohne Datenbank)
# ==============================================================================
"""SSO-Rueckweg in die App: python -m unittest discover -s tests (in server/backend).

Geprueft wird, was ohne Microsoft und ohne Datenbank geht: der Merkzettel
merkt sich die App, der Einmal-Schluessel ist an den Pruefwert der App
gebunden, laesst sich nur einmal einloesen und verlangt keinen RIMPERIO-
Zweitfaktor.
"""

import base64
import hashlib
import secrets
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import sso
from app.database import get_db
from app.limiter import limiter
from app.routes import sso as routes


def pair():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode().rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


class FakeDb:
    def __init__(self, users):
        self.users = users

    async def get(self, _model, ident):
        return self.users.get(ident)


async def _no_journal(*_a, **_k):
    return None


async def _config(_db):
    return {"enabled": True, "provider": "entra"}


class AppFlow(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=7, username="anna@firma.de", role="admin", is_active=True,
                                    mfa_enabled=True, token_version=0, password_hash="x",
                                    tenant_id=None)
        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(routes.router)

        async def db():
            yield FakeDb({7: self.user})
        app.dependency_overrides[get_db] = db
        self.client = TestClient(app)
        patches = [
            mock.patch.object(routes.journal, "record", _no_journal),
            mock.patch.object(routes.sso, "load_config", _config),
            mock.patch.object(routes, "issue_access_token", lambda u: f"jwt-for-{u.username}"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_flow_remembers_app(self):
        state = sso.flows.start("v", "n", "", "c" * 43)
        self.assertEqual(sso.flows.peek(state)["app_challenge"], "c" * 43)
        self.assertIsNotNone(sso.flows.peek(state))       # peek verbraucht nicht
        self.assertEqual(sso.flows.take(state)["app_challenge"], "c" * 43)
        self.assertIsNone(sso.flows.peek(state))

    def test_status_announces_app(self):
        self.assertTrue(self.client.get("/api/auth/sso/status").json()["app"])

    def test_exchange_skips_rimperio_mfa(self):
        verifier, challenge = pair()
        code = routes.app_handoffs.put(7, challenge)
        res = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["access_token"], "jwt-for-anna@firma.de")
        self.assertNotIn("mfa_required", body)

    def test_exchange_only_once(self):
        verifier, challenge = pair()
        code = routes.app_handoffs.put(7, challenge)
        self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        res = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        self.assertEqual(res.status_code, 401)

    def test_exchange_needs_right_verifier(self):
        _verifier, challenge = pair()
        other, _ = pair()
        code = routes.app_handoffs.put(7, challenge)
        res = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": other})
        self.assertEqual(res.status_code, 401)

    def test_inactive_user(self):
        self.user.is_active = False
        verifier, challenge = pair()
        code = routes.app_handoffs.put(7, challenge)
        res = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        self.assertEqual(res.status_code, 401)

    def test_start_rejects_bad_challenge(self):
        res = self.client.get("/api/auth/sso/start", params={"app_challenge": "kurz"},
                              follow_redirects=False)
        self.assertEqual(res.status_code, 400)

    def test_callback_error_goes_back_to_app(self):
        state = sso.flows.start("v", "n", "", "c" * 43)
        res = self.client.get("/api/auth/sso/callback",
                              params={"state": state, "error": "access_denied",
                                      "error_description": "Abgebrochen"},
                              follow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn("de.phytech.rimperio://sso?error=Abgebrochen", res.text)
        self.assertIsNone(sso.flows.peek(state))

    def test_callback_error_web_unchanged(self):
        state = sso.flows.start("v", "n", "", "")
        res = self.client.get("/api/auth/sso/callback",
                              params={"state": state, "error": "access_denied"},
                              follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["location"].startswith("/login?sso_error="))

    def test_callback_success_hands_code_to_app(self):
        verifier, challenge = pair()
        state = sso.flows.start("v", "n", "", challenge)

        async def exchange(_config, _code, st, _base):
            flow = sso.flows.take(st)
            return {"_next": "", "_app_challenge": flow["app_challenge"]}

        async def upsert(_db, _config, _claims):
            return self.user

        with mock.patch.object(routes.sso, "exchange", exchange), \
                mock.patch.object(routes.sso, "upsert_user", upsert):
            res = self.client.get("/api/auth/sso/callback", params={"state": state, "code": "abc"},
                                  follow_redirects=False)
        self.assertEqual(res.status_code, 200)
        self.assertIn("default-src 'none'", res.headers["content-security-policy"])
        code = res.text.split("de.phytech.rimperio://sso?code=")[1].split('"')[0]
        ok = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_callback_after_tap_redirects_straight_to_app(self):
        """Mit Fingertipp davor (Sec-Fetch-User: ?1) direkt per 302 in die App."""
        verifier, challenge = pair()
        state = sso.flows.start("v", "n", "", challenge)

        async def exchange(_config, _code, st, _base):
            flow = sso.flows.take(st)
            return {"_next": "", "_app_challenge": flow["app_challenge"]}

        async def upsert(_db, _config, _claims):
            return self.user

        with mock.patch.object(routes.sso, "exchange", exchange), \
                mock.patch.object(routes.sso, "upsert_user", upsert):
            res = self.client.get("/api/auth/sso/callback", params={"state": state, "code": "abc"},
                                  headers={"Sec-Fetch-User": "?1"}, follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        location = res.headers["location"]
        self.assertTrue(location.startswith("de.phytech.rimperio://sso?code="), location)
        self.assertEqual(res.headers["cache-control"], "no-store")
        code = location.split("code=")[1]
        ok = self.client.post("/api/auth/sso/app/exchange", json={"code": code, "verifier": verifier})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_page_escapes_error(self):
        res = routes._back_to_app(error='<script>alert(1)</script>')
        self.assertNotIn(b"<script>", res.body)


if __name__ == "__main__":
    unittest.main()
