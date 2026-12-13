# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Logo der automatisch angelegten Entra-Apps
# ==============================================================================
"""Logo der App-Registrierungen: python -m unittest discover -s tests (in server/backend).

Entra nimmt als Logo nur Bilder bis 100 KB an. Geprueft wird die Datei und
der Upload gegen ein nachgestelltes Graph (ohne Microsoft).
"""

import asyncio
import struct
import unittest

import httpx

from app import mail_m365


class EntraLogoTest(unittest.TestCase):
    def test_asset_fits_entra_limits(self):
        data = mail_m365.APP_LOGO.read_bytes()
        self.assertLess(len(data), 100 * 1024)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", data[16:24])
        self.assertEqual((width, height), (215, 215))

    def _run(self, handler):
        async def go():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                return await mail_m365.set_app_logo(client, "obj-1")
        return asyncio.run(go())

    def test_upload_puts_png(self):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(204)

        self.assertIsNone(self._run(handler))
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].method, "PUT")
        self.assertEqual(str(seen[0].url), f"{mail_m365.GRAPH}/applications/obj-1/logo")
        self.assertEqual(seen[0].headers["content-type"], "image/png")
        self.assertEqual(seen[0].content, mail_m365.APP_LOGO.read_bytes())

    def test_failure_does_not_raise(self):
        def handler(request):
            return httpx.Response(403, json={"error": {"code": "Authorization_RequestDenied",
                                                       "message": "nope"}})

        problem = self._run(handler)
        self.assertIn("Authorization_RequestDenied", problem)


if __name__ == "__main__":
    unittest.main()
