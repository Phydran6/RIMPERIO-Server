# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.26.17.00.00
# Beschreibung: RIMPERIO - Tests: Stack ausrollen, alte Compose-Datei nur
#               zurueck, solange keine neue Version lief (echter Docker)
# ==============================================================================
import asyncio
import os
import subprocess
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from app import compose


def docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True)


READY = False
try:
    READY = docker("compose", "version").returncode == 0 and docker("info").returncode == 0 and all(
        docker("image", "inspect", i).returncode == 0 or docker("pull", "-q", i).returncode == 0
        for i in ("alpine:3", "busybox:1"))
except OSError:
    pass


@unittest.skipUnless(READY, "docker compose (oder die Images dafür) fehlt")
class TestStackRollback(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.project = "rimperio-test-" + uuid.uuid4().hex[:8]
        self.file = os.path.join(self.folder.name, "compose.yml")
        self.addCleanup(lambda: docker("compose", "-p", self.project, "-f", self.file, "down", "-t", "0", "--remove-orphans"))
        self.write(self.yaml("alpine:3"))
        self.assertEqual(docker("compose", "-p", self.project, "-f", self.file, "up", "-d").returncode, 0)

    def write(self, text):
        with open(self.file, "w", encoding="utf-8") as f:
            f.write(text)

    @staticmethod
    def yaml(image, app="sleep 600", extra=""):
        return f"services:\n  app:\n    image: {image}\n    command: {app}\n    stop_grace_period: 0s\n{extra}"

    def deploy(self, text):
        async def run(db, agent, user, script, source, timeout=0, wait=0):
            r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
            return SimpleNamespace(status="done" if r.returncode == 0 else "error", stdout=r.stdout, stderr=r.stderr)

        async def stack(*_):
            return {"name": self.project, "dir": self.folder.name, "files": [self.file]}
        with mock.patch.object(compose, "_run", run), mock.patch.object(compose, "_stack", stack):
            return asyncio.run(compose.save_stack(None, None, "chef", self.project, self.file, text, deploy=True))

    def image(self):
        cid = docker("compose", "-p", self.project, "-f", self.file, "ps", "-aq", "app").stdout.strip()
        return docker("inspect", "-f", "{{.Config.Image}} {{.State.Running}}", cid).stdout.strip()

    def test_new_version_ran(self):
        """Die neue Version lief schon, erst ein anderer Dienst scheitert: nicht zurueck."""
        r = self.deploy(self.yaml("busybox:1", extra="  zwei:\n    image: busybox:1\n    depends_on: [app]\n    command: /gibt-es-nicht\n"))
        self.assertFalse(r["ok"])
        self.assertFalse(r["rolled_back"], r)
        self.assertIn("lief schon", r["message"])
        self.assertEqual(self.image(), "busybox:1 true")

    def test_new_version_never_ran(self):
        r = self.deploy(self.yaml("busybox:1", app="/gibt-es-nicht"))
        self.assertTrue(r["rolled_back"], r)
        self.assertEqual(self.image(), "alpine:3 true")


if __name__ == "__main__":
    unittest.main()
