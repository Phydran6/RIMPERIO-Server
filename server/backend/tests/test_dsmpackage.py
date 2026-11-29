"""Synology-Paket (.spk): Aufbau, DSM-App im Hauptmenue, Start-/Stopp-Skript und index.cgi."""

import asyncio
import io
import json
import os
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import dsmpackage


def _build() -> dict:
    with mock.patch.object(dsmpackage, "_binary", mock.AsyncMock(return_value=None)):
        return asyncio.run(dsmpackage.build_spk("https://rmm.test", "geheim", "Büro", False))


def _members(data: bytes) -> dict:
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        return {m.name: (m, t.extractfile(m).read() if m.isfile() else b"") for m in t.getmembers()}


class SpkTest(unittest.TestCase):
    def test_layout_and_dsm_app(self):
        spk = _members(_build()["data"])
        info = spk["INFO"][1].decode()
        self.assertIn('dsmuidir="ui"', info)
        self.assertIn('dsmappname="com.rimperio.agent"', info)
        for want in ('maintainer="Phydran6"', 'distributor="Phydran6"', 'maintainer_url="https://github.com/Phydran6"',
                     'distributor_url="https://github.com/Phydran6/RIMPERIO-Server"'):
            self.assertIn(want, info)
        for line in info.strip().splitlines():          # key="value", kein weiteres " im Wert
            key, _, value = line.partition("=")
            self.assertTrue(value.startswith('"') and value.endswith('"') and value.count('"') == 2, line)
        for name in ("package.tgz", "conf/privilege", "scripts/start-stop-status", "scripts/postinst",
                     "WIZARD_UIFILES/install_uifile"):
            self.assertIn(name, spk)
        self.assertEqual(json.loads(spk["conf/privilege"][1])["defaults"]["run-as"], "package")
        pkg = _members(spk["package.tgz"][1])
        cfg = json.loads(pkg["ui/config"][1])
        app = cfg[".url"]["com.rimperio.agent"]
        self.assertEqual(app["url"], "/webman/3rdparty/RIMPERIOAgent/index.cgi")
        self.assertFalse(app["allUsers"])
        self.assertEqual(pkg["ui/index.cgi"][0].mode & 0o111, 0o111)
        self.assertIn("ui/images/icon_256.png", pkg)
        script = spk["scripts/start-stop-status"][1].decode()
        self.assertIn('"$B" foreground', script)
        self.assertNotIn('"$B" run', script)


class ScriptsTest(unittest.TestCase):
    """Die Skripte laufen mit einem nachgebauten Agent durch (ohne NAS)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.var, self.dest = root / "var", root / "target"
        (self.dest / "bin").mkdir(parents=True)
        self.var.mkdir()
        fake = self.dest / "bin" / "rimperio-agent-linux-amd64"
        # Nachbau: "foreground" laeuft bis SIGTERM, "help" nennt dsm-ui, "dsm-ui" antwortet als CGI.
        fake.write_text("#!/bin/sh\ncase \"$1\" in\n"
                        "  foreground) trap 'exit 0' TERM; while :; do sleep 1; done ;;\n"
                        "  help) echo 'rimperio-agent dsm-ui' >&2; exit 1 ;;\n"
                        "  dsm-ui) printf 'Content-Type: text/plain\\r\\n\\r\\nui:%s' \"$RIMPERIO_HOME\" ;;\n"
                        "esac\n")
        fake.chmod(0o755)
        spk = _members(_build()["data"])
        self.script = root / "start-stop-status"
        self.script.write_bytes(spk["scripts/start-stop-status"][1])
        self.script.chmod(0o755)
        self.env = dict(os.environ, SYNOPKG_PKGVAR=str(self.var), SYNOPKG_PKGDEST=str(self.dest))

    def tearDown(self):
        subprocess.run([str(self.script), "stop"], env=self.env, timeout=30)
        self.tmp.cleanup()

    def run_script(self, action):
        return subprocess.run([str(self.script), action], env=self.env, timeout=30).returncode

    def test_start_status_restart_stop(self):
        if os.uname().machine not in ("x86_64", "amd64"):
            self.skipTest("Nachbau nur fuer amd64")
        self.assertEqual(self.run_script("status"), 3)
        self.assertEqual(self.run_script("start"), 0)
        time.sleep(0.3)
        self.assertEqual(self.run_script("status"), 0)
        pid1 = (self.var / "agent.pid").read_text().strip()
        self.assertEqual(self.run_script("restart"), 0)
        time.sleep(0.3)
        self.assertEqual(self.run_script("status"), 0)
        self.assertNotEqual((self.var / "agent.pid").read_text().strip(), pid1)
        self.assertEqual(self.run_script("stop"), 0)
        self.assertEqual(self.run_script("status"), 3)

    def test_index_cgi_hands_over_to_agent(self):
        if os.uname().machine not in ("x86_64", "amd64"):
            self.skipTest("Nachbau nur fuer amd64")
        self.run_script("start")
        pkg = _members(_members(_build()["data"])["package.tgz"][1])
        cgi = Path(self.tmp.name) / "index.cgi"
        cgi.write_bytes(pkg["ui/index.cgi"][1].replace(b"/var/packages/RIMPERIOAgent/var", str(self.var).encode()))
        cgi.chmod(0o755)
        out = subprocess.run([str(cgi)], capture_output=True, timeout=30).stdout.decode()
        self.assertIn(f"ui:{self.var}", out)


if __name__ == "__main__":
    unittest.main()


class SourceTest(unittest.TestCase):
    """Paketquelle /api/dsm/packages: Liste, Download, keine Einladung, gleiches Paket bei gleichen Eingaben."""

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.limiter import limiter
        from app.routes import dsmsource
        dsmpackage._source_cache.clear()
        self.patch = mock.patch.object(dsmpackage, "_binary", mock.AsyncMock(return_value=None))
        self.patch.start()
        app = FastAPI()
        app.state.limiter = limiter
        app.include_router(dsmsource.router)
        self.client = TestClient(app)

    def tearDown(self):
        self.patch.stop()
        dsmpackage._source_cache.clear()

    def test_catalog_and_download(self):
        for method in ("get", "post"):
            r = getattr(self.client, method)("/api/dsm/packages", params={"arch": "x86_64", "build": "69057"})
            self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["keyrings"], [])
        pkg = data["packages"][0]
        self.assertEqual(pkg["package"], "RIMPERIOAgent")
        self.assertEqual(pkg["maintainer"], "Phydran6")
        self.assertTrue(pkg["link"].startswith("http://testserver/api/dsm/packages/RIMPERIO-Agent-"))
        path = pkg["link"].replace("http://testserver", "")
        spk = self.client.get(path)
        self.assertEqual(spk.status_code, 200)
        import hashlib
        self.assertEqual(hashlib.md5(spk.content).hexdigest(), pkg["md5"])
        self.assertEqual(len(spk.content), pkg["size"])
        postinst = _members(spk.content)["scripts/postinst"][1].decode()
        self.assertIn('SECRET="${wizard_secret:-}"', postinst)       # keine Einladung im Paket der Quelle
        self.assertEqual(self.client.get("/api/dsm/packages/icon_72.png").status_code, 200)
        self.assertEqual(self.client.get("/api/dsm/packages/RIMPERIO-Agent-0.0.1-0001-noarch.spk").status_code, 404)

    def test_reproducible(self):
        a = _build()
        time.sleep(1.1)
        self.assertEqual(a["md5"], _build()["md5"])
