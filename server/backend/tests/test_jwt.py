# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: JWT mit PyJWT (Sitzungen, SSO-ID-Tokens,
#               Algorithmus-Verwechslung)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import base64
import hashlib
import hmac
import json
import time
import unittest
from unittest import mock

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import auth, sso
from app.mail_m365 import unverified_claims

ISSUER = "https://login.example.test/tenant/v2.0"
CLIENT_ID = "client-123"
NONCE = "nonce-abc"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SessionTokens(unittest.TestCase):
    def test_roundtrip_and_scope(self):
        token = auth.create_mfa_pending_token("admin")
        self.assertEqual(auth.decode_mfa_pending_token(token), "admin")

    def test_expired_token_rejected(self):
        token = auth.create_access_token({"sub": "admin", "scope": auth.SCOPE_MFA_PENDING},
                                         expires_delta=auth.timedelta(seconds=-5))
        with self.assertRaises(auth.HTTPException):
            auth.decode_mfa_pending_token(token)

    def test_alg_none_rejected(self):
        token = jwt.encode({"sub": "admin", "scope": auth.SCOPE_MFA_PENDING}, None, algorithm="none")
        with self.assertRaises(auth.HTTPException):
            auth.decode_mfa_pending_token(token)


class IdTokens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.private.public_key()))
        jwk.update({"kid": "k1", "use": "sig"})
        cls.jwk = jwk

    def _verify(self, token, jwk=None):
        keys = {"keys": [jwk or self.jwk]}
        with mock.patch.object(sso, "metadata", mock.AsyncMock(return_value={"issuer": ISSUER})), \
             mock.patch.object(sso, "jwks", mock.AsyncMock(return_value=keys)):
            return asyncio.run(sso.verify_id_token({"client_id": CLIENT_ID}, token, NONCE))

    def _claims(self, **extra):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "u1", "nonce": NONCE,
                  "iat": now, "exp": now + 300}
        claims.update(extra)
        return claims

    def _sign(self, claims, alg="RS256"):
        return jwt.encode(claims, self.private, algorithm=alg, headers={"kid": "k1"})

    def test_valid_token(self):
        self.assertEqual(self._verify(self._sign(self._claims()))["sub"], "u1")

    def test_wrong_audience_and_nonce(self):
        with self.assertRaises(RuntimeError):
            self._verify(self._sign(self._claims(aud="fremd")))
        with self.assertRaises(RuntimeError):
            self._verify(self._sign(self._claims(nonce="anders")))

    def test_expired(self):
        with self.assertRaises(RuntimeError):
            self._verify(self._sign(self._claims(exp=int(time.time()) - 600)))

    def test_hmac_with_public_key_rejected(self):
        # Klassische Algorithmus-Verwechslung: HS256, "Geheimnis" = oeffentlicher
        # Schluessel (PEM bzw. DER). Von Hand gebaut, weil PyJWT das selbst verweigert.
        pub = self.private.public_key()
        for secret in (pub.public_bytes(serialization.Encoding.PEM,
                                        serialization.PublicFormat.SubjectPublicKeyInfo),
                       pub.public_bytes(serialization.Encoding.DER,
                                        serialization.PublicFormat.SubjectPublicKeyInfo)):
            head = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": "k1"}).encode())
            body = _b64(json.dumps(self._claims()).encode())
            sig = _b64(hmac.new(secret, f"{head}.{body}".encode(), hashlib.sha256).digest())
            with self.assertRaises(RuntimeError):
                self._verify(f"{head}.{body}.{sig}")

    def test_alg_mismatch_with_key_rejected(self):
        # Schluessel ohne "alg": erlaubt sind alle asymmetrischen Verfahren, aber
        # ein PS256-Token passt nicht zu einem anders gebundenen Schluessel.
        jwk = dict(self.jwk, alg="RS256")
        with self.assertRaises(RuntimeError):
            self._verify(self._sign(self._claims(), alg="PS256"), jwk)


class UnverifiedClaims(unittest.TestCase):
    def test_reads_without_key(self):
        token = jwt.encode({"tid": "t1", "roles": ["Mail.Send"], "exp": 1}, "x" * 32, algorithm="HS256")
        self.assertEqual(unverified_claims(token)["tid"], "t1")


if __name__ == "__main__":
    unittest.main()
