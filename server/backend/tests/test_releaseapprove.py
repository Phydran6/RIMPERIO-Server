# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Freigabe mit Passkey (Herkunftsnachweis, Manifest,
#               Aufgabe fuer den Passkey, Ablauf)
# ==============================================================================
"""Ohne Netz. Der Nachweis in tests/data ist ein echter (oeffentlicher) aus v0.99.3."""

import base64
import copy
import hashlib
import json
import unittest
from pathlib import Path
from unittest import mock

import httpx

from app import cluster, hostd, provenance, releaseapprove, releasetrust, updater

COMMIT = "3b98ff5f7e019a5dec5e99d590d0431b8a8ae9f0"
REPO = "Phydran6/RIMPERIO-Server"
BUNDLE = json.loads((Path(__file__).parent / "data" / "attestation-v0.99.3.json").read_text())
AMD64 = "d8563fdc1fa1dc2709325efc44dc4eb8e8de6ae204da9a7a3af22736e42bab2a"
WANT = {"repo": REPO, "workflow": "agent-release.yml", "refs": ["refs/tags/v0.99.3"], "commit": COMMIT}


class ProvenanceTest(unittest.TestCase):
    def test_real_attestation(self):
        found = provenance.verify(BUNDLE, **WANT)
        self.assertEqual(found["rimperio-agent-linux-amd64"], AMD64)
        self.assertEqual(len(found), 4)

    def test_other_origin_is_refused(self):
        for change in ({"repo": "boese/RIMPERIO-Server"}, {"workflow": "ci.yml"}, {"refs": ["refs/heads/main"]}, {"commit": "0" * 40}):
            with self.subTest(change), self.assertRaises(provenance.ProvenanceError):
                provenance.verify(BUNDLE, **{**WANT, **change})

    def test_tampering_is_refused(self):
        def payload(b):
            text = base64.b64decode(b["dsseEnvelope"]["payload"]).replace(AMD64.encode(), b"0" * 64)
            b["dsseEnvelope"]["payload"] = base64.b64encode(text).decode()

        def kind(b):
            b["dsseEnvelope"]["payloadType"] = "text/plain"

        def cert(b):
            raw = bytearray(base64.b64decode(b["verificationMaterial"]["certificate"]["rawBytes"]))
            at = raw.find(b"agent-release.yml")
            raw[at:at + 5] = b"AGENT"
            b["verificationMaterial"]["certificate"]["rawBytes"] = base64.b64encode(raw).decode()

        for change in (payload, kind, cert, lambda b: b.clear(), lambda b: b["dsseEnvelope"].update(signatures=[])):
            bundle = copy.deepcopy(BUNDLE)
            change(bundle)
            with self.subTest(change), self.assertRaises(provenance.ProvenanceError):
                provenance.verify(bundle, **WANT)

    def test_self_made_certificate_is_refused(self):
        """Gleicher Inhalt, eigener Aussteller."""
        from datetime import datetime, timedelta, timezone

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key, now = ec.generate_private_key(ec.SECP384R1()), datetime.now(timezone.utc)
        real = x509.load_pem_x509_certificate(provenance.FULCIO)
        own = (x509.CertificateBuilder().subject_name(real.subject).issuer_name(real.subject).public_key(key.public_key())
               .serial_number(1).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
               .sign(key, hashes.SHA384()))
        self.assertEqual(own.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value, "sigstore-intermediate")
        with self.assertRaises(provenance.ProvenanceError):
            provenance.verify(BUNDLE, issuer=own, **WANT)


STATE = {"enforced": True, "keys": [], "version": None, "files": {}, "approved": {},
         "passkeys": [{"id": "abc", "rp": "r.example.org", "origin": "https://r.example.org", "name": "u"}]}


class GitHub:
    """Ein Release, wie GitHub es beschreibt."""

    def __init__(self):
        self.version, self.status, self.calls = "0.99.3\n", "ahead", []
        self.assets = {"rimperio-agent-linux-amd64": AMD64}

    def __call__(self, request):
        path = request.url.path.removeprefix(f"/repos/{REPO}/")
        self.calls.append(path)
        if path == "git/ref/tags/v0.99.3":
            return httpx.Response(200, json={"object": {"type": "tag", "sha": "t"}})
        if path == "git/tags/t":
            return httpx.Response(200, json={"object": {"type": "commit", "sha": COMMIT}})
        if path == f"git/commits/{COMMIT}":
            return httpx.Response(200, json={"tree": {"sha": "b" * 40}})
        if path.startswith("contents/"):
            assert request.url.params["ref"] == COMMIT
            return httpx.Response(200, text=self.version if path.endswith("VERSION") else path)
        if path == f"compare/{COMMIT}...main":
            return httpx.Response(200, json={"status": self.status})
        if path.startswith("compare/"):
            return httpx.Response(200, json={"total_commits": 1, "commits": [
                {"sha": "1" * 40, "parents": [{}], "commit": {"message": "Neu\n\nmehr", "author": {"name": "A"}}}],
                "files": [{"filename": "README.md"}, {"filename": "server/backend/app/updater.py"}]})
        if path == "releases/tags/v0.99.3":
            return httpx.Response(200, json={"body": "", "assets": [
                {"name": n, "digest": f"sha256:{d}"} for n, d in self.assets.items()]})
        if path == f"attestations/sha256:{AMD64}":
            return httpx.Response(200, json={"attestations": [{"bundle": None}, {"bundle": BUNDLE}]})
        return httpx.Response(404)


class ApproveTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.github = GitHub()
        client = httpx.AsyncClient
        for patch in (mock.patch.object(releaseapprove.httpx, "AsyncClient",
                                        lambda **k: client(transport=httpx.MockTransport(self.github), **k)),
                      mock.patch.object(releasetrust, "state", mock.AsyncMock(return_value=STATE)),
                      mock.patch.object(releaseapprove, "AGENT_FILES", ("rimperio-agent-linux-amd64",)),
                      mock.patch.object(updater, "local_state", mock.AsyncMock(return_value={"commit": "c" * 40})),
                      mock.patch.object(releaseapprove.settings, "app_version", "0.99.2")):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_manifest_and_challenge(self):
        res = await releaseapprove.prepare("u", "v0.99.3")
        script = hashlib.sha256(b"contents/server/dbserver/rimperio-db.sh").hexdigest()
        self.assertTrue(res["manifest"].startswith(
            f"rimperio-release 1\nproduct rimperio-server\nversion 0.99.3\ncommit {COMMIT}\ntree {'b' * 40}\n"))
        self.assertIn(f"file {AMD64} rimperio-agent-linux-amd64\n", res["manifest"])
        self.assertIn(f"file {script} rimperio-db.sh\n", res["manifest"])
        self.assertEqual(releasetrust.parse(res["manifest"])["commit"], COMMIT)
        want = hashlib.sha256(b"rimperio-release-approval-1\n" + res["manifest"].encode()).digest()
        self.assertEqual(base64.urlsafe_b64decode(res["options"]["challenge"] + "="), want)
        self.assertEqual(res["options"]["userVerification"], "required")
        self.assertEqual(res["changes"]["sensitive"], ["server/backend/app/updater.py"])
        self.assertEqual(res["changes"]["commits"][0]["title"], "Neu")

    async def test_suspicious_releases_are_refused(self):
        def set_(**kw):
            return lambda: self.github.__dict__.update(kw)
        for name, change in (("Version passt nicht", set_(version="0.99.4")), ("nicht auf main", set_(status="diverged")),
                             ("Datei getauscht", set_(assets={"rimperio-agent-linux-amd64": "0" * 64})),
                             ("Datei fehlt", set_(assets={}))):
            self.github.__init__()
            change()
            with self.subTest(name), self.assertRaises(releaseapprove.ApproveError):
                await releaseapprove.prepare("u", "v0.99.3")
        for tag in ("main", "v1", "v1.2.3/../x", "mdm-v1"):
            with self.subTest(tag), self.assertRaises(releaseapprove.ApproveError):
                await releaseapprove.prepare("u", tag)
        self.github.__init__()
        with mock.patch.object(releaseapprove.settings, "app_version", "0.99.3"), self.assertRaises(releaseapprove.ApproveError):
            await releaseapprove.prepare("u", "v0.99.3")       # installiert ist ein anderer Commit
        with mock.patch.object(cluster, "ENABLED", True), self.assertRaises(releaseapprove.ApproveError):
            await releaseapprove.prepare("u", "v0.99.3")

    async def test_approve_once_and_start(self):
        answer = {"id": "abc", "response": {"clientDataJSON": "c", "authenticatorData": "a", "signature": "s"}}
        handle = (await releaseapprove.prepare("u", "v0.99.3"))["handle"]
        with self.assertRaises(releaseapprove.ApproveError):
            await releaseapprove.approve("jemand", handle, answer)
        start = mock.AsyncMock(return_value={"started": True})
        res = await releaseapprove.prepare("u", "v0.99.3")
        with mock.patch.object(updater, "start_run", start):
            with mock.patch.object(hostd, "call", mock.AsyncMock(side_effect=hostd.HostdError("nein"))), \
                    self.assertRaises(releaseapprove.ApproveError):
                await releaseapprove.approve("u", res["handle"], answer)
            start.assert_not_called()
            res = await releaseapprove.prepare("u", "v0.99.3")
            with mock.patch.object(hostd, "call", mock.AsyncMock(return_value={})) as call:
                out = await releaseapprove.approve("u", res["handle"], answer)
                self.assertEqual(call.call_args.kwargs["manifest"], res["manifest"])
                with self.assertRaises(releaseapprove.ApproveError):
                    await releaseapprove.approve("u", res["handle"], answer)
        self.assertTrue(out["started"])
        start.assert_awaited_once_with("apply", database_backup=True, ref="v0.99.3")

    async def test_register_needs_a_domain(self):
        for origin, rp in (("http://r.example.org", "r.example.org"), ("https://10.0.0.1", "10.0.0.1"), ("https://", "")):
            with self.subTest(origin), self.assertRaises(releaseapprove.ApproveError):
                releaseapprove.register_options("u", origin, rp)
        options = releaseapprove.register_options("u", "https://r.example.org", "r.example.org")["options"]
        self.assertEqual([p["alg"] for p in options["pubKeyCredParams"]], [-7])
        self.assertEqual(options["authenticatorSelection"]["userVerification"], "required")


if __name__ == "__main__":
    unittest.main()
