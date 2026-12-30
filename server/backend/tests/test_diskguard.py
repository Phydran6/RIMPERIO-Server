# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.30.19.30.00
# Beschreibung: Plattenwaechter - Docker-Reste zuerst, kleine Logs bleiben stehen
# ==============================================================================
import asyncio
import unittest
from unittest import mock

from app import diskguard, dockerapi, hostd

GB = 1024 ** 3


def disk(percent, used=42 * GB):
    return {"path": "/", "total_bytes": 49 * GB, "used_bytes": used, "free_bytes": 4 * GB, "percent": percent}


class Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def execute(self, *_):
        return mock.Mock(rowcount=0)

    async def commit(self):
        pass

    rollback = commit


class Cleanup(unittest.TestCase):
    def setUp(self):
        diskguard._docker_cleaned_at = None
        diskguard._last_journaled = None

    def run_cleanup(self, logs_bytes, percent=91.5, actor="system", usage=None, times=1, call=None):
        self.delete = mock.AsyncMock(return_value=10)
        self.full = mock.AsyncMock(return_value={"reason": "voll"})
        self.call = call or mock.AsyncMock(return_value={"cache_ok": True, "images_ok": True})
        self.record = mock.AsyncMock()
        with mock.patch("app.database.async_session", Session), \
                mock.patch.object(diskguard, "usage", side_effect=usage or (lambda *_: disk(percent))), \
                mock.patch.object(diskguard, "_database_size", mock.AsyncMock(return_value=(logs_bytes, logs_bytes))), \
                mock.patch.object(diskguard, "_retention_days", mock.AsyncMock(return_value=30)), \
                mock.patch.object(diskguard, "enforce_retention", mock.AsyncMock(return_value=(0, []))), \
                mock.patch.object(diskguard, "delete_older_than", self.delete), \
                mock.patch.object(diskguard, "vacuum", mock.AsyncMock()), \
                mock.patch.object(diskguard, "maybe_vacuum_full", self.full), \
                mock.patch.object(diskguard.journal, "prune", mock.AsyncMock(return_value=0)), \
                mock.patch.object(diskguard.journal, "record", self.record), \
                mock.patch.object(hostd, "call", self.call):
            async def go():
                return [await diskguard.cleanup(actor=actor) for _ in range(times)]
            return asyncio.run(go())

    def test_small_logs_are_kept(self):
        report = self.run_cleanup(217 * 1024 ** 2)[0]
        self.delete.assert_not_called()
        self.full.assert_not_called()
        self.assertTrue(any("Logs nicht vorzeitig gelöscht" in s for s in report["steps"]))

    def test_big_logs_are_shortened(self):
        self.run_cleanup(20 * GB)
        self.delete.assert_called()

    def test_unknown_size_deletes_nothing(self):
        self.run_cleanup(0)
        self.delete.assert_not_called()

    def test_docker_first_and_enough(self):
        state = {"p": disk(91.5)}

        async def call(action, **params):
            self.assertEqual((action, params["cache_hours"]), ("docker.cleanup", 0))
            state["p"] = disk(60, 28 * GB)
            return {"cache_ok": True, "images_ok": True}

        report = self.run_cleanup(20 * GB, usage=lambda *_: state["p"], call=call)[0]
        self.delete.assert_not_called()
        self.assertIn("14.0 GB frei", report["steps"][0])
        self.record.assert_called_once()

    def test_automatic_run_is_throttled(self):
        self.run_cleanup(0, percent=82, times=3)
        self.call.assert_called_once()
        self.assertEqual(self.call.call_args.kwargs["cache_hours"], 24)
        self.record.assert_called_once()

    def test_manual_run_is_not_throttled(self):
        self.run_cleanup(0, actor="chef", times=2)
        self.assertEqual(self.call.call_count, 2)
        self.assertEqual(self.record.call_count, 2)

    def test_old_helper_does_not_stop_the_run(self):
        call = mock.AsyncMock(side_effect=hostd.HostdError("unbekannte Aktion"))
        report = self.run_cleanup(20 * GB, call=call)[0]
        self.assertIn("unbekannte Aktion", report["steps"][0])
        self.delete.assert_called()


class DockerUsage(unittest.TestCase):
    ANSWER = {"LayersSize": 5 * GB, "Images": [{"Containers": 0}, {"Containers": 2}],
              "BuildCache": [{"Size": 7}, {"Size": 9, "Shared": True}], "Containers": [{"SizeRw": 3}, {}],
              "Volumes": [{"Name": "a", "UsageData": {"Size": 1, "RefCount": 0}},
                          {"Name": "b", "UsageData": {"Size": 4, "RefCount": 1}}, {"Name": "c"}]}

    def test_sums_and_fallback_for_old_docker(self):
        get = mock.AsyncMock(side_effect=[dockerapi.DockerError("400"), mock.Mock(json=lambda: self.ANSWER)])
        with mock.patch.object(dockerapi, "_get", get):
            data = asyncio.run(dockerapi.disk_usage())
        self.assertEqual([c.args[0] for c in get.call_args_list], ["/v1.44/system/df", "/system/df"])
        self.assertEqual((data["cache_bytes"], data["containers_bytes"], data["volumes_bytes"], data["images_unused"]),
                         (7, 3, 5, 1))
        self.assertEqual([v["name"] for v in data["volumes"]], ["b", "a", "c"])
        self.assertTrue(data["volumes"][1]["unused"])

    def test_breakdown_survives_missing_parts(self):
        with mock.patch.object(dockerapi, "disk_usage", mock.AsyncMock(side_effect=dockerapi.DockerError("weg"))), \
                mock.patch.object(hostd, "call", mock.AsyncMock(return_value={"dirs": [{"path": "/x", "bytes": GB}]})):
            data = asyncio.run(diskguard.breakdown())
        self.assertEqual((data["docker"], data["docker_error"]), (None, "weg"))
        self.assertEqual(data["dirs"][0]["human"], "1.0 GB")


if __name__ == "__main__":
    unittest.main()
