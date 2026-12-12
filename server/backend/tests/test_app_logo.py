# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Logo an der Microsoft-365-App-Registrierung
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import os
import unittest

import httpx

from app import mail_m365


class AppLogoTest(unittest.TestCase):
    def test_logo_fits_graph_limits(self):
        data = open(mail_m365.APP_LOGO_PATH, "rb").read()
        self.assertTrue(data.startswith(b"\x89PNG"))
        self.assertLessEqual(len(data), 100 * 1024)       # Graph: hoechstens 100 KB

    def _run(self, handler):
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await mail_m365.set_app_logo(client, "obj-1")
        return asyncio.run(go())

    def test_puts_png_to_application_logo(self):
        seen = {}

        def handler(request):
            seen.update(method=request.method, url=str(request.url),
                        type=request.headers["content-type"], size=len(request.content))
            return httpx.Response(204)

        self.assertIsNone(self._run(handler))
        self.assertEqual(seen["method"], "PUT")
        self.assertTrue(seen["url"].endswith("/applications/obj-1/logo"))
        self.assertEqual(seen["type"], "image/png")
        self.assertEqual(seen["size"], os.path.getsize(mail_m365.APP_LOGO_PATH))

    def test_failure_is_reported_not_raised(self):
        problem = self._run(lambda request: httpx.Response(403, json={"error": {"code": "x", "message": "nein"}}))
        self.assertIn("nein", problem)


if __name__ == "__main__":
    unittest.main()
