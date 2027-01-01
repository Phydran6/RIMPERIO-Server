# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: unterschriebene Releases (Manifest, Pruefsummen
#               fuer Agents, Auswahl der Releases) und Gegenprobe der CVE-Quelle
# ==============================================================================
"""Ohne Datenbank und ohne Netz."""

import asyncio
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import httpx

from app import agentupdate, gpopackage, hostd, onboard, pve, releasetrust, updater, vulns
from app.config import settings
from app.mdm import agentapk

V = settings.app_version
NAMES = ["rimperio-agent.exe", "rimperio-tray.exe", "rimperio-agent.msi", "install-agent.sh", "install-agent.ps1", "rimperio-db.sh",
         *(f"rimperio-agent-linux-{a}" for a in releasetrust.LINUX)]
PINS = {n: hashlib.sha256(n.encode()).hexdigest() for n in NAMES}


def manifest(version=V, product="rimperio-server", files=None):
    return "\n".join(["rimperio-release 1", f"product {product}", f"version {version}", "commit " + "a" * 40,
                      *(f"file {s} {n}" for n, s in (PINS if files is None else files).items())]) + "\n"


def host(signing, socket="/"):
    """Host-Helfer, der diesen Stand meldet."""
    releasetrust._cache.update(at=0.0, value=None)
    call = mock.AsyncMock(return_value={"signing": signing}) if not isinstance(signing, Exception) else mock.AsyncMock(side_effect=signing)
    return mock.patch.multiple(hostd, SOCKET=socket, call=call)


class TrustTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.addCleanup(releasetrust._cache.update, at=0.0, value=None)

    def test_parse_is_strict(self):
        self.assertEqual(releasetrust.parse(manifest())["files"], PINS)
        self.assertEqual(releasetrust.parse(manifest() + f"file {'0' * 64} rimperio-agent.exe\n")["files"], {})
        self.assertEqual(releasetrust.parse(manifest() + "version 9.9.9\n")["files"], {})
        self.assertEqual(releasetrust.parse("product x\n"), {"files": {}})

    async def test_pins(self):
        with host({}, socket="/gibt/es/nicht"):
            self.assertIsNone(await releasetrust.pins(V))
        with host({"enforced": False}):
            self.assertIsNone(await releasetrust.pins(V))
        with host({"enforced": True, "manifest": manifest()}):
            self.assertEqual(await releasetrust.pins(V), PINS)
            with self.assertRaises(releasetrust.TrustError):
                await releasetrust.pins("99.0.0")
        for bad in ({"enforced": True}, {"enforced": True, "manifest": manifest(product="rimperio-mdm")},
                    hostd.HostdError("weg")):
            with host(bad), self.assertRaises(releasetrust.TrustError):
                await releasetrust.pins(V)

    async def test_every_way_to_an_agent_is_pinned(self):
        linux = " ".join(PINS[f"rimperio-agent-linux-{a}"] for a in releasetrust.LINUX)
        with host({"enforced": True, "manifest": manifest()}):
            cmd = await pve.install_command("linux", "https://x", "s")
            self.assertIn(f"RIMPERIO_SHA256='{linux}'", cmd)
            win = await pve.install_command("windows", "https://x", "s")
            self.assertIn(PINS["rimperio-tray.exe"], win)
            self.assertNotIn("/main/", cmd + win + " ".join((await releasetrust.current_commands()).values()))
        with host({"enforced": True}), self.assertRaises(releasetrust.TrustError):
            await pve.install_command("linux", "https://x", "s")
        ssh = onboard.build_rmm_install_command("/tmp/i.sh", fqdn="x", token="s", env=releasetrust.linux_env(V, PINS))
        self.assertTrue(ssh.startswith("env RIMPERIO_BASE_URL="))
        self.assertIn(f"'RIMPERIO_SHA256={linux}'", ssh)

    async def test_only_signed_releases_count(self):
        signed = [{"name": releasetrust.MANIFEST}, {"name": releasetrust.SIGNATURE}]
        rel = [{"tag": "v999.2.0", "signed": releasetrust.is_signed(signed[:1])},
               {"tag": "v999.1.0", "signed": releasetrust.is_signed(signed)}]
        with mock.patch.object(updater, "list_releases", mock.AsyncMock(return_value={"releases": rel})):
            with host({"enforced": False}):
                self.assertEqual((await updater.latest_release())["tag"], "v999.2.0")
            with host({"enforced": True, "keys": ["SHA256:x"]}):
                self.assertEqual((await updater.latest_release())["tag"], "v999.1.0")
                self.assertEqual(await updater.unsigned_release(), "v999.2.0")
                with self.assertRaises(ValueError):
                    await updater.save_channel("edge")
            # Nur Passkeys hinterlegt: eine angehaengte Unterschrift zaehlt nicht, die Freigabe schon.
            with host({"enforced": True, "passkeys": [{"id": "x"}]}):
                self.assertIsNone(await updater.latest_release())
                self.assertEqual(await updater.unsigned_release(), "v999.2.0")
            approved = [{"product": "rimperio-server", "version": "999.2.0", "manifest": manifest("999.2.0")}]
            with host({"enforced": True, "passkeys": [{"id": "x"}], "approvals": approved}):
                self.assertEqual((await updater.latest_release())["tag"], "v999.2.0")
                self.assertIsNone(await updater.unsigned_release())
            rel[1]["signed"] = False
            with host({"enforced": True}):
                self.assertEqual(await updater.resolve_target_ref({"channel": "stable"}), f"v{V}")

    async def test_gpo_refuses_changed_msi(self):
        for content, ok in ((b"rimperio-agent.msi", True), (b"boese", False)):
            client = httpx.AsyncClient
            with tempfile.TemporaryDirectory() as tmp, host({"enforced": True, "manifest": manifest()}), \
                    mock.patch.object(gpopackage, "CACHE", Path(tmp)), \
                    mock.patch.object(gpopackage.httpx, "AsyncClient", lambda **k: client(
                        transport=httpx.MockTransport(lambda r, c=content: httpx.Response(200, content=c)), **k)):
                if ok:
                    self.assertEqual(await gpopackage._msi(), content)
                else:
                    with self.assertRaises(releasetrust.TrustError):
                        await gpopackage._msi()

    async def test_mdm_app_takes_highest_valid_signature(self):
        def release(v, sig, product="rimperio-mdm"):
            files = {f"rimperio-mdm-{v}.apk": "1" * 64}
            texts[f"/{v}/m"], texts[f"/{v}/s"] = manifest(v, product, files), sig
            return {"tag_name": f"mdm-v{v}", "assets": [
                {"name": f"rimperio-mdm-{v}.apk"},
                {"name": releasetrust.MANIFEST, "browser_download_url": f"https://x/{v}/m"},
                {"name": releasetrust.SIGNATURE, "browser_download_url": f"https://x/{v}/s"}]}
        texts = {}
        releases = [release("1.9.0", "gut"), release("1.11.0", "falsch"), release("1.10.0", "gut"),
                    release("1.12.0", "gut", "rimperio-server"), {"tag_name": "mdm-v2.0.0", "assets": []}]

        approvals = []

        async def verify(action, timeout, manifest="", signature=""):
            if action == "install.info":
                return {"signing": {"enforced": True, "keys": ["SHA256:x"], "approvals": approvals}}
            return {"valid": signature == "gut"}
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=texts[r.url.path]))) as client:
            with mock.patch.multiple(hostd, SOCKET="/", call=verify):
                asset, digest = await agentapk._signed(client, releases)
                self.assertEqual((asset["name"], digest), ("rimperio-mdm-1.10.0.apk", "1" * 64))
                with self.assertRaises(agentapk.AgentError):
                    await agentapk._signed(client, releases[1:2])
                # Mit Passkey freigegeben: gilt ohne angehaengte Unterschrift.
                approvals.append({"product": "rimperio-mdm", "version": "2.0.0", "manifest": manifest(
                    "2.0.0", "rimperio-mdm", {"rimperio-mdm-2.0.0.apk": "2" * 64})})
                releasetrust.forget()
                releases[-1]["assets"] = [{"name": "rimperio-mdm-2.0.0.apk"}]
                self.assertEqual((await agentapk._signed(client, releases))[1], "2" * 64)


class ScriptTest(unittest.TestCase):
    """Die erzeugten Befehle in einer echten Shell, mit Attrappen fuer curl, sudo und uname."""

    def shell(self, script, content, helper=""):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "bin").mkdir()
            (t / "content").write_bytes(content)
            fakes = {"uname": "echo x86_64", "sudo": '[ "$1" = -n ] && shift; exec "$@"',
                     "curl": f'while [ $# -gt 0 ]; do [ "$1" = -o ] && O="$2"; shift; done; if [ -n "$O" ]; then cp {t}/content "$O"; else cat {t}/content; fi',
                     "systemd-run": 'for l; do :; done; exec bash -c "$l" > run.log 2>&1', "sleep": ":", "env": 'exec /usr/bin/env "$@"'}
            for name, body in fakes.items():
                (t / "bin" / name).write_text("#!/bin/bash\n" + body + "\n")
                (t / "bin" / name).chmod(0o755)
            if helper:
                (t / "helper").write_text(helper)
                (t / "helper").chmod(0o755)
            r = subprocess.run(["sh", "-c", script.replace("/opt/RMM/rimperio/lib/rimperio-helper", f"{t}/helper")], cwd=t,
                               env={"PATH": f"{t}/bin:/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
            log = t / "run.log"
            return r.returncode, r.stdout + r.stderr + (log.read_text() if log.exists() else "")

    INSTALLER = b'echo "LIEF als $RIMPERIO_USER mit $RIMPERIO_SHA256 $*"\n'

    def pins(self):
        return {**PINS, "install-agent.sh": hashlib.sha256(self.INSTALLER).hexdigest()}

    def test_update_with_installer(self):
        s = agentupdate.linux_script("1.0.0", self.pins())
        code, out = self.shell(s, self.INSTALLER)
        self.assertIn("mit " + PINS["rimperio-agent-linux-amd64"], out)
        self.assertNotIn("LIEF", self.shell(s, b'echo "LIEF"\n')[1])
        self.assertIn("LIEF", self.shell(agentupdate.linux_script("1.0.0"), self.INSTALLER)[1])     # ohne Pflicht wie bisher

    def test_update_with_helper(self):
        new = '#!/bin/sh\n# agent-update VERSION [SHA256]\necho "HELFER $*"\n'
        old = '#!/bin/sh\n# agent-update VERSION\necho "HELFER $*"\n'
        amd = PINS["rimperio-agent-linux-amd64"]
        s = agentupdate.linux_script("1.0.0", PINS)
        self.assertIn(f"HELFER agent-update 1.0.0 {amd}", self.shell(s, b"egal", new)[1])
        self.assertEqual(self.shell(s, b"rimperio-agent-linux-amd64", old), (0, "HELFER agent-update 1.0.0\n"))
        code, out = self.shell(s, b"boese", old)
        self.assertEqual(code, 3)
        self.assertNotIn("HELFER", out)
        self.assertEqual(self.shell(agentupdate.linux_script("1.0.0"), b"", new), (0, "HELFER agent-update 1.0.0\n"))

    def test_install_command(self):
        cmd = releasetrust.install_commands("1.0.0", self.pins())["linux"] + " --server https://x"
        self.assertIn("--server https://x", self.shell(cmd, self.INSTALLER)[1])
        self.assertIn(" ".join(PINS[f"rimperio-agent-linux-{a}"] for a in releasetrust.LINUX), self.shell(cmd, self.INSTALLER)[1])
        self.assertNotIn("LIEF", self.shell(cmd, b"echo LIEF\n")[1])
        root = releasetrust.install_commands("1.0.0", self.pins())["linux_root"]
        self.assertFalse(set('"$`') & set(root))                       # steht bei Proxmox in "…"

    def test_windows_pins(self):
        s = agentupdate.windows_script("1.0.0", PINS)
        self.assertIn(f"'rimperio-agent.msi' = '{PINS['rimperio-agent.msi']}'", s)
        self.assertIn("$Pins = $null", agentupdate.windows_script("1.0.0"))


class SourceTest(unittest.TestCase):
    def check(self, ids):
        def answer(request):
            return httpx.Response(200, json={"results": [{"vulns": [{"id": i} for i in ids]}]})

        async def run():
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
                await vulns.check_source(client, "https://osv.test")
        asyncio.run(run())

    def test_canary(self):
        self.check(["DEBIAN-CVE-2014-0160"])
        for ids in ([], ["DEBIAN-CVE-2024-1"]):
            with self.assertRaises(vulns.SourceError):
                self.check(ids)

    def test_weakened(self):
        base = dict(vulns.DEFAULT_CONFIG)
        self.assertEqual(vulns.weakened(base, base), [])
        self.assertEqual(vulns.weakened(base, {**base, "interval_hours": 6}), [])
        for change in ({"enabled": False}, {"osv_url": "https://boese.test"}, {"autofix": False},
                       {"autofix_skip": ["smb1"]}, {"kev_grace_hours": 700}):
            self.assertEqual(len(vulns.weakened(base, {**base, **change})), 1, change)
            self.assertEqual(vulns.weakened({**base, **change}, base), [], change)


if __name__ == "__main__":
    unittest.main()
