# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Obergrenze fuer den Rumpf einer Anfrage
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import bodylimit
from app.main import app
from app.routes import backup

LOGIN = "/api/auth/login/mfa"
JSON = {"content-type": "application/json"}


class BodyLimit(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_announced_size(self):
        r = self.client.post(LOGIN, content=b"x" * (bodylimit.AUTH_LIMIT + 1), headers=JSON)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")

    def test_chunked_without_length(self):
        chunks = (b"x" * (bodylimit.AUTH_LIMIT // 2) for _ in range(5))
        self.assertEqual(self.client.post(LOGIN, content=chunks, headers=JSON).status_code, 413)

    def test_form_without_length(self):
        body = (b"username=" + b"x" * bodylimit.AUTH_LIMIT for _ in range(2))
        r = self.client.post("/api/auth/login", content=body,
                             headers={"content-type": "application/x-www-form-urlencoded"})
        self.assertEqual(r.status_code, 413)

    def test_general_limit_before_login_check(self):
        with mock.patch.object(bodylimit, "DEFAULT_LIMIT", 100):
            self.assertEqual(self.client.post("/api/webhooks", content=b"x" * 101, headers=JSON).status_code, 413)
            self.assertEqual(self.client.post("/api/webhooks", content=b"{}", headers=JSON).status_code, 401)

    def test_small_request_passes(self):
        self.assertEqual(self.client.post(LOGIN, content=b"{}", headers=JSON).status_code, 422)

    def test_large_uploads_keep_their_own_limit(self):
        for path in ("/api/backup-upload/7", "/api/mdm/apps/upload", "/api/mdm/android-agent/upload",
                     "/api/mdm/android/backup/files/" + "a" * 64, "/api/mdm/android/media/files/" + "a" * 64,
                     "/api/mdm/android/data/7/content"):
            self.assertIsNone(bodylimit.limit_for(path), path)
        self.assertGreater(bodylimit.limit_for("/api/backup/upload"), backup.MAX_UPLOAD_BYTES)
        self.assertEqual(bodylimit.limit_for("/api/backup-upload/7/x"), bodylimit.DEFAULT_LIMIT)


if __name__ == "__main__":
    unittest.main()
