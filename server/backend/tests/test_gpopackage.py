"""GPO-Paket (Active Directory): Inhalt des ZIPs, Konfiguration, Skripte."""

import asyncio
import io
import json
import unittest
import zipfile
from datetime import datetime
from unittest import mock

from app import gpopackage

FAKE_MSI = gpopackage.OLE_MAGIC + b"\0" * 2_000_000


def _build(msi=FAKE_MSI, **kw) -> dict:
    cfg = gpopackage.config("https://rmm.test", "geheim", invite_expires=datetime(2027, 11, 30), **kw)
    with mock.patch.object(gpopackage, "_msi", mock.AsyncMock(return_value=msi)):
        return asyncio.run(gpopackage.build_zip(cfg))


def _files(data: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


class GpoPackageTest(unittest.TestCase):
    def test_layout(self):
        pkg = _build(site="Büro Nord", gpo_name="RIMPERIO Server")
        files = _files(pkg["data"])
        self.assertTrue(pkg["msi"])
        self.assertEqual(set(files), {"rimperio-agent.msi", "Install-RimperioAgent.ps1", "Deploy-RimperioGpo.ps1",
                                      "rimperio-gpo.json", "LIESMICH.txt"})
        self.assertEqual(files["rimperio-agent.msi"][:8], gpopackage.OLE_MAGIC)
        self.assertTrue(pkg["filename"].startswith("RIMPERIO-GPO-") and pkg["filename"].endswith(".zip"))

    def test_config(self):
        cfg = json.loads(_files(_build(site="Büro Nord", site_from_ad=True, gpo_name="RIMPERIO Server")["data"])
                         ["rimperio-gpo.json"])
        self.assertEqual(cfg["server"], "https://rmm.test")
        self.assertEqual(cfg["secret"], "geheim")
        self.assertEqual(cfg["site"], "Büro Nord")
        self.assertTrue(cfg["site_from_ad"])
        self.assertTrue(cfg["upgrade"])
        self.assertFalse(cfg["insecure"])
        self.assertEqual(cfg["gpo_name"], "RIMPERIO Server")
        self.assertEqual(cfg["msi"], "rimperio-agent.msi")
        self.assertEqual(cfg["invite_expires"], "2027-11-30")
        self.assertTrue(cfg["msi_url"].endswith("/rimperio-agent.msi"))

    def test_scripts_have_bom_and_use_config(self):
        files = _files(_build()["data"])
        for name in gpopackage.SCRIPTS:
            # Windows PowerShell 5.1 liest UTF-8 nur mit BOM richtig (Umlaute).
            self.assertTrue(files[name].startswith(b"\xef\xbb\xbf"), name)
            self.assertNotIn(b"geheim", files[name])            # Eingaben nur in der JSON-Datei
        install = files["Install-RimperioAgent.ps1"].decode("utf-8-sig")
        for want in ("rimperio-gpo.json", "msiexec", "SECRET=\"***\"", "Remove-ItemProperty", "ProductVersion"):
            self.assertIn(want, install)
        deploy = files["Deploy-RimperioGpo.ps1"].decode("utf-8-sig")
        for want in ("{42B5FAAE-6536-11D2-AE5A-0000F87571E3}", "{40B6664F-4972-11D1-A7CA-0000F87571E3}",
                     "scripts.ini", "gPCMachineExtensionNames", "versionNumber", "SyncForegroundPolicy",
                     "New-GPLink", "NETLOGON", "-515", "/inheritance:r"):
            self.assertIn(want, deploy)

    def test_without_msi(self):
        pkg = _build(msi=None)
        files = _files(pkg["data"])
        self.assertFalse(pkg["msi"])
        self.assertNotIn("rimperio-agent.msi", files)
        self.assertIn("lädt es", files["LIESMICH.txt"].decode("utf-8-sig"))

    def test_safe_names(self):
        for ok in ("RIMPERIO Agent", "RIMPERIO-Server (DE)"):
            self.assertTrue(gpopackage.SAFE_NAME.match(ok))
        for bad in ("a;b", "x\"y", "", "a" * 65, "a\\b"):
            self.assertFalse(gpopackage.SAFE_NAME.match(bad))
        self.assertTrue(gpopackage.SAFE_FOLDER.match("RIMPERIO"))
        self.assertFalse(gpopackage.SAFE_FOLDER.match("RIM PERIO"))
        self.assertFalse(gpopackage.SAFE_FOLDER.match("..\\x"))


if __name__ == "__main__":
    unittest.main()
