"""Update-Pruefung fremder Images: nur die Registry-Antwort wird zwischengespeichert,
der lokale Stand frisch gelesen; Plattform-Abdruecke zaehlen als aktuell;
Version aus der Image-Umgebung (PostgreSQL, Caddy)."""

import asyncio
import unittest
from unittest import mock

from app import containers, dockerapi

IMG = "postgres:17-alpine"


def run(coro):
    return asyncio.run(coro)


class CheckImageTests(unittest.TestCase):
    def setUp(self):
        containers._check_cache.clear()

    def test_local_side_is_read_fresh_after_update(self):
        remote = mock.AsyncMock(return_value=("sha256:neu", ""))
        local = mock.AsyncMock(side_effect=[["sha256:alt"], ["sha256:neu"]])
        platforms = mock.AsyncMock(return_value=["sha256:amd64", "sha256:arm64"])
        with mock.patch.object(containers, "remote_digest", remote), \
             mock.patch.object(containers, "local_digests", local), \
             mock.patch.object(containers, "remote_platform_digests", platforms):
            before = run(containers.check_image(IMG))
            # Ein Update hat das neue Image geholt - ohne force, also Registry aus dem Speicher.
            after = run(containers.check_image(IMG))
        self.assertTrue(before["update_available"])
        self.assertFalse(after["update_available"])
        self.assertTrue(after["cached"])
        self.assertEqual(remote.await_count, 1)          # Registry nur einmal gefragt
        self.assertEqual(local.await_count, 2)           # lokal jedes Mal

    def test_platform_manifest_counts_as_current(self):
        with mock.patch.object(containers, "remote_digest", mock.AsyncMock(return_value=("sha256:index", ""))), \
             mock.patch.object(containers, "local_digests", mock.AsyncMock(return_value=["sha256:amd64"])), \
             mock.patch.object(containers, "remote_platform_digests",
                               mock.AsyncMock(return_value=["sha256:amd64", "sha256:arm64"])) as plat:
            first = run(containers.check_image(IMG))
            second = run(containers.check_image(IMG))
        self.assertFalse(first["update_available"])
        self.assertFalse(second["update_available"])
        self.assertEqual(plat.await_count, 1)            # Index-Liste mit zwischengespeichert

    def test_index_digest_match_needs_no_second_request(self):
        with mock.patch.object(containers, "remote_digest", mock.AsyncMock(return_value=("sha256:index", ""))), \
             mock.patch.object(containers, "local_digests", mock.AsyncMock(return_value=["sha256:index"])), \
             mock.patch.object(containers, "remote_platform_digests", mock.AsyncMock()) as plat:
            self.assertFalse(run(containers.check_image(IMG))["update_available"])
        plat.assert_not_awaited()

    def test_registry_error_is_reported(self):
        with mock.patch.object(containers, "remote_digest",
                               mock.AsyncMock(return_value=("", "Registry nicht erreichbar: x"))), \
             mock.patch.object(containers, "local_digests", mock.AsyncMock()) as local:
            out = run(containers.check_image(IMG))
        self.assertIn("nicht erreichbar", out["error"])
        self.assertFalse(out["update_available"])
        local.assert_not_awaited()

    def test_force_asks_registry_again(self):
        remote = mock.AsyncMock(return_value=("sha256:a", ""))
        with mock.patch.object(containers, "remote_digest", remote), \
             mock.patch.object(containers, "local_digests", mock.AsyncMock(return_value=["sha256:a"])):
            run(containers.check_image(IMG))
            run(containers.check_image(IMG, force=True))
        self.assertEqual(remote.await_count, 2)


def _inspect(data):
    # Antwort des Docker Socket Proxys auf GET /images/<name>/json
    return mock.patch.object(dockerapi, "_get", mock.AsyncMock(
        return_value=mock.Mock(json=mock.Mock(return_value=data))))


class LocalDigestTests(unittest.TestCase):
    def test_repo_digests_and_descriptor(self):
        data = {"RepoDigests": ["postgres@sha256:index"],
                "Descriptor": {"mediaType": "x", "digest": "sha256:other"}}
        with _inspect(data):
            self.assertEqual(run(containers.local_digests(IMG)), ["sha256:index", "sha256:other"])

    def test_old_docker_without_descriptor(self):
        with _inspect({"RepoDigests": ["postgres@sha256:index"]}):
            self.assertEqual(run(containers.local_digests(IMG)), ["sha256:index"])


    def test_missing_image(self):
        with mock.patch.object(dockerapi, "_get", mock.AsyncMock(side_effect=dockerapi.DockerError("404"))):
            self.assertEqual(run(containers.local_digests(IMG)), [])
            self.assertEqual(run(containers.env_version(IMG, "PG_VERSION")), "")


class EnvVersionTests(unittest.TestCase):
    def test_postgres_and_caddy(self):
        env = ["PATH=/usr/bin", "PG_MAJOR=17", "PG_VERSION=17.2", "CADDY_VERSION=v2.8.4"]
        with _inspect({"Config": {"Env": env}}):
            self.assertEqual(run(containers.env_version(IMG, "PG_VERSION")), "17.2")
            self.assertEqual(run(containers.env_version("caddy:2-alpine", "CADDY_VERSION")), "2.8.4")
            self.assertEqual(run(containers.env_version(IMG, "FEHLT")), "")

    def test_version_info_uses_env_for_postgres(self):
        item = {"component": "postgres", "image": IMG, "version_label": "", "source_repo": ""}
        with mock.patch.object(containers, "env_version", mock.AsyncMock(return_value="17.2")):
            self.assertEqual(run(containers.version_info(item))["installed"], "17.2")

    def test_inventory_flag(self):
        self.assertIn("postgres", containers.CONFIGURABLE)
        self.assertNotIn("backend", containers.CONFIGURABLE)


if __name__ == "__main__":
    unittest.main()
