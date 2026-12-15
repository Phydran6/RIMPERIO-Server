# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.15.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Sicherheitsdurchsicht 0.33.1 (SSO-Mandant,
#               Webhook-Schluessel, Einstellungen, .env/Postfix-Zeilen)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from app import dsmpackage, mail, sso, stacks, tenancy
from app.routes import settings as settings_routes
from app.routes import webhooks as webhook_routes

TENANT = "11111111-2222-3333-4444-555555555555"
FOREIGN = "99999999-8888-7777-6666-555555555555"
ISSUER_TEMPLATE = "https://login.microsoftonline.com/{tenantid}/v2.0"


class _Keys:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.private.public_key(), as_dict=True)
        jwk.update({"kid": "k1", "alg": "RS256", "use": "sig"})
        self.jwks = {"keys": [jwk]}

    def token(self, tid: str, nonce: str = "n1", aud: str = "client") -> str:
        now = int(time.time())
        claims = {"iss": ISSUER_TEMPLATE.replace("{tenantid}", tid), "aud": aud, "tid": tid,
                  "nonce": nonce, "iat": now, "nbf": now, "exp": now + 600,
                  "preferred_username": "anna@firma.de"}
        return jwt.encode(claims, self.private, algorithm="RS256", headers={"kid": "k1"})


KEYS = _Keys()


def _verify(config: dict, token: str) -> dict:
    async def meta(_config, force=False):
        return {"issuer": ISSUER_TEMPLATE}

    async def keys(_config, force=False):
        return KEYS.jwks

    with mock.patch.object(sso, "metadata", meta), mock.patch.object(sso, "jwks", keys):
        return asyncio.run(sso.verify_id_token(config, token, "n1"))


class SsoTenant(unittest.TestCase):
    """Ein Aussteller mit {tenantid} (Sammeladresse) darf nur den eigenen
    Mandanten durchlassen - nicht jeden Microsoft-Mandanten."""

    def test_own_tenant_passes(self):
        config = {"provider": "entra", "tenant_id": TENANT, "client_id": "client"}
        self.assertEqual(_verify(config, KEYS.token(TENANT))["tid"], TENANT)

    def test_foreign_tenant_rejected(self):
        config = {"provider": "entra", "tenant_id": TENANT, "client_id": "client"}
        with self.assertRaises(RuntimeError):
            _verify(config, KEYS.token(FOREIGN))

    def test_common_endpoint_rejected(self):
        for alias in ("common", "organizations", "Consumers"):
            config = {"provider": "entra", "tenant_id": alias, "client_id": "client"}
            with self.assertRaises(RuntimeError, msg=alias):
                _verify(config, KEYS.token(FOREIGN))

    def test_save_refuses_common(self):
        class Db:
            async def execute(self, *_a, **_k):
                return SimpleNamespace(scalar_one_or_none=lambda: None)

        async def load(_db):
            return dict(sso.DEFAULT_CONFIG)

        with mock.patch.object(sso, "load_config", load):
            with self.assertRaises(ValueError):
                asyncio.run(sso.save_config(Db(), {"provider": "entra", "tenant_id": "common",
                                                    "client_id": "c", "client_secret": "s"}))

    def test_begin_refuses_common(self):
        with self.assertRaises(ValueError):
            asyncio.run(sso.begin({"enabled": True, "provider": "entra", "tenant_id": "organizations"},
                                  "https://rimperio.example"))


def _webhook():
    now = datetime.utcnow()
    return SimpleNamespace(id=1, name="n8n", description=None, filters={}, max_results=100,
                           include_raw=False, is_active=True, token="geheim", call_count=0,
                           last_called_at=None, created_at=now, updated_at=now)


class WebhookToken(unittest.TestCase):
    def test_admin_sees_token(self):
        out = webhook_routes._visible(_webhook(), SimpleNamespace(role="admin"))
        self.assertEqual(out.token, "geheim")

    def test_user_does_not(self):
        out = webhook_routes._visible(_webhook(), SimpleNamespace(role="user"))
        self.assertEqual(out.token, "")
        self.assertEqual(out.name, "n8n")


class GeneralSettings(unittest.TestCase):
    def test_internal_state_protected(self):
        for key in ("vault_config", "billing_api_keys", "license_state", "tenancy",
                    "self_update_state", "agent_update", "sso_config", "ldap"):
            self.assertTrue(settings_routes._is_protected(key), key)
        self.assertFalse(settings_routes._is_protected("log_retention_days"))

    def test_users_read_only_general_values(self):
        user, admin = SimpleNamespace(role="user"), SimpleNamespace(role="admin")
        self.assertTrue(settings_routes._readable("agent_offline_timeout", user))
        self.assertFalse(settings_routes._readable("discovery_config", user))
        self.assertFalse(settings_routes._readable("pve_patching", user))
        self.assertTrue(settings_routes._readable("pve_patching", admin))
        self.assertFalse(settings_routes._readable("vault_config", admin))


class OneLineValues(unittest.TestCase):
    def test_postfix_env_no_injected_lines(self):
        text = mail.render_postfix_env({"myhostname": "mx.firma.de\nMYNETWORKS=0.0.0.0/0",
                                        "from_address": "a@firma.de",
                                        "relay_host": "smtp.example\r\nX=1", "relay_user": "u",
                                        "relay_password": " p\nw "})
        keys = [line.split("=", 1)[0] for line in text.splitlines() if line and not line.startswith("#")]
        self.assertEqual(keys.count("MYNETWORKS"), 1)
        self.assertNotIn("X", keys)
        self.assertIn("RELAYHOST_PASSWORD= pw ", text.splitlines())

    def test_env_values_refuse_newlines(self):
        with self.assertRaises(ValueError):
            asyncio.run(stacks.write_env_values({"COMPOSE_PROFILES": "a\nJWT_SECRET=x"}))
        with self.assertRaises(ValueError):
            asyncio.run(stacks.write_env_values({"A=B": "x"}))


class TenantPaths(unittest.TestCase):
    def test_instance_wide_and_operator_paths_closed(self):
        for method, path in (("PUT", "/api/rmm/vulns/config"), ("POST", "/api/backups/hidrive/setup"),
                             ("POST", "/api/backups/cloud/start"), ("GET", "/api/backups/cloud/abc"),
                             ("POST", "/api/backups/cloud/abc/finish"), ("DELETE", "/api/backups/cloud/abc")):
            self.assertFalse(tenancy.tenant_path_allowed(path, method), (method, path))

    def test_own_vulns_still_readable(self):
        self.assertTrue(tenancy.tenant_path_allowed("/api/rmm/vulns", "GET"))
        self.assertTrue(tenancy.tenant_path_allowed("/api/backups/targets", "GET"))


class DsmSourceCache(unittest.TestCase):
    def test_cache_is_bounded(self):
        async def fake_build(server, *_a, **_k):
            return {"version": dsmpackage._spk_version(), "data": b"x" * 10, "filename": "a.spk", "md5": ""}

        dsmpackage._source_cache.clear()
        with mock.patch.object(dsmpackage, "build_spk", fake_build):
            for i in range(50):
                asyncio.run(dsmpackage.source_spk(f"https://host{i}.example"))
        self.assertLessEqual(len(dsmpackage._source_cache), dsmpackage.SOURCE_CACHE_MAX)
        self.assertIn("https://host49.example", dsmpackage._source_cache)
        dsmpackage._source_cache.clear()


if __name__ == "__main__":
    unittest.main()
