"""DSM-Verbindung: eigener Sitzungsname, erneute Anmeldung bei verlorener Sitzung,
Paket-Update mit DSM-Kodierung als zweitem Versuch (ohne echtes NAS)."""

import asyncio
import json
import unittest
from urllib.parse import parse_qs

import httpx

from app import nas


def _form(req: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


class DsmTest(unittest.TestCase):
    def _dsm(self, handler):
        dsm = nas.Synology("https://nas.test:5001")
        dsm._c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        dsm.apis = {"SYNO.API.Auth": {"path": "entry.cgi", "maxVersion": 7, "minVersion": 1},
                    "SYNO.Core.Package.Installation": {"path": "entry.cgi", "maxVersion": 1, "minVersion": 1},
                    "SYNO.Core.Package.Installation.Download": {"path": "entry.cgi", "maxVersion": 1, "minVersion": 1}}
        return dsm

    def test_relogin_and_unique_session(self):
        seen = {"logins": [], "status": 0}

        def handler(req):
            f = _form(req)
            if f["api"] == "SYNO.API.Auth" and f["method"] == "login":
                seen["logins"].append(f["session"])
                return httpx.Response(200, json={"success": True, "data": {"sid": f"s{len(seen['logins'])}", "did": "dev"}})
            if f["method"] == "status":
                seen["status"] += 1
                if seen["status"] == 1:
                    return httpx.Response(200, json={"success": False, "error": {"code": 119}})
                return httpx.Response(200, json={"success": True, "data": {"finished": True}})
            return httpx.Response(200, json={"success": True, "data": {}})

        async def run():
            dsm = self._dsm(handler)
            await dsm.login("admin", "pw")
            data = await dsm.call("SYNO.Core.Package.Installation", "status", version=1, task_id="t")
            return dsm, data
        dsm, data = asyncio.run(run())
        self.assertTrue(data["finished"])
        self.assertEqual(len(seen["logins"]), 2)
        self.assertTrue(seen["logins"][0].startswith("RIMPERIO-"))
        self.assertNotEqual(nas.Synology("https://x").session_name, dsm.session_name)

    def test_package_install_falls_back_to_json_strings(self):
        calls = []

        def handler(req):
            f = _form(req)
            calls.append(f)
            if f["method"] == "install":
                if not f["name"].startswith('"'):
                    return httpx.Response(200, json={"success": False, "error": {"code": 120}})
                return httpx.Response(200, json={"success": True, "data": {"taskid": "t1"}})
            if f["method"] == "status":
                return httpx.Response(200, json={"success": True, "data": {"finished": True}})
            return httpx.Response(200, json={"success": True, "data": {"message": "ok"}})

        logs = []
        pkg = {"id": "ContainerManager", "link": "https://dl/x.spk", "md5": "abc", "size": 10,
               "installed": "1", "available": "2"}
        asyncio.run(nas.synology_update_package(self._dsm(handler), pkg, logs.append))
        installs = [c for c in calls if c["method"] == "install"]
        self.assertEqual(len(installs), 2)
        self.assertEqual(json.loads(installs[1]["url"]), "https://dl/x.spk")
        self.assertTrue(any(c["method"] == "upgrade" for c in calls))

    def _pkg_dsm(self, handler):
        dsm = self._dsm(handler)
        dsm.apis["SYNO.Core.Package"] = {"path": "entry.cgi", "maxVersion": 1, "minVersion": 1}
        return dsm

    def test_upgrade_4501_falls_back_to_install_of_download(self):
        calls = []
        state = {"version": "1.9.0-20810"}

        def handler(req):
            f = _form(req)
            calls.append(f)
            m = f["method"]
            if f["api"] == "SYNO.Core.Package" and m == "get":
                return httpx.Response(200, json={"success": True, "data": {"id": "SAS", "version": state["version"]}})
            if f["api"] == "SYNO.Core.Package.Installation.Download":
                return httpx.Response(200, json={"success": True, "data": {
                    "version": "1.9.1-20813", "filename": "/volume1/@tmp/synopkg/download.x/@SYNOPKG_DOWNLOAD_SAS"}})
            if m == "install" and "url" in f:
                return httpx.Response(200, json={"success": True, "data": {"taskid": "@SYNOPKG_DOWNLOAD_SAS"}})
            if m == "status":
                return httpx.Response(200, json={"success": True, "data": {"finished": True,
                                                                           "tmp_folder": "/volume1/@tmp/synopkg/download.x"}})
            if m == "check":
                return httpx.Response(200, json={"success": True, "data": {"volume_path": "/volume2"}})
            if m == "upgrade":
                return httpx.Response(200, json={"success": False, "error": {"code": 4501}})
            if m == "install":
                # Wie DSM: extra_values muss eine JSON-Zeichenkette sein, kein Objekt.
                if not isinstance(json.loads(f["extra_values"]), str):
                    return httpx.Response(200, json={"success": False, "error": {
                        "code": 120, "errors": {"name": "extra_values", "reason": "type"}}})
                state["version"] = "1.9.1-20813"
                return httpx.Response(200, json={"success": True, "data": {"packageName": "SAS"}})
            return httpx.Response(200, json={"success": True, "data": {}})

        logs = []
        pkg = {"id": "SAS", "link": "https://dl/x.spk", "md5": "abc", "size": 10,
               "installed": "1.9.0-20810", "available": "1.9.1-20813"}
        asyncio.run(nas.synology_update_package(self._pkg_dsm(handler), pkg, logs.append))
        upgrades = [c for c in calls if c["method"] == "upgrade"]
        self.assertEqual(len(upgrades), 2)
        self.assertEqual(upgrades[1]["path"], "/volume1/@tmp/synopkg/download.x/@SYNOPKG_DOWNLOAD_SAS")
        inst = [c for c in calls if c["method"] == "install" and "path" in c][0]
        self.assertEqual(inst["path"], "/volume1/@tmp/synopkg/download.x/@SYNOPKG_DOWNLOAD_SAS")
        self.assertEqual(inst["volume_path"], "/volume2")
        self.assertIn("1.9.1-20813", logs[-1])

    def test_stale_download_is_discarded_and_version_verified(self):
        calls = []
        state = {"downloads": 0}

        def handler(req):
            f = _form(req)
            calls.append(f)
            m = f["method"]
            if f["api"] == "SYNO.Core.Package" and m == "get":
                return httpx.Response(200, json={"success": True, "data": {"id": "SAS", "version": "1.9.0-20810"}})
            if f["api"] == "SYNO.Core.Package.Installation.Download":
                v = "1.9.0-20810" if state["downloads"] == 1 else "1.9.1-20813"
                return httpx.Response(200, json={"success": True, "data": {"version": v, "filename": "/tmp/f"}})
            if m == "install" and "url" in f:
                state["downloads"] += 1
                return httpx.Response(200, json={"success": True, "data": {"taskid": "t"}})
            if m == "status":
                return httpx.Response(200, json={"success": True, "data": {"finished": True}})
            return httpx.Response(200, json={"success": True, "data": {}})

        pkg = {"id": "SAS", "link": "https://dl/x.spk", "installed": "1.9.0-20810", "available": "1.9.1-20813"}
        orig = nas._wait

        async def nowait(_):
            return None
        nas._wait = nowait
        try:
            with self.assertRaises(nas.NasError) as ctx:
                asyncio.run(nas.synology_update_package(self._pkg_dsm(handler), pkg, lambda _: None))
        finally:
            nas._wait = orig
        self.assertEqual(state["downloads"], 2)
        self.assertTrue(any(c["method"] == "delete" for c in calls))
        self.assertIn("weiterhin 1.9.0-20810", str(ctx.exception))

    def test_package_error_text(self):
        def handler(req):
            return httpx.Response(200, json={"success": False, "error": {"code": 4503}})

        async def run():
            await self._dsm(handler).call("SYNO.Core.Package.Installation", "status", version=1)
        with self.assertRaises(nas.NasError) as ctx:
            asyncio.run(run())
        self.assertIn("Speicher", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()


class ConfigBackupTest(unittest.TestCase):
    """Konfigurationssicherung wie die Systemsteuerung: v1, task_id, finish, download."""

    def test_start_status_download_with_task(self):
        calls = []
        dss = b"DSS" + b"x" * 200

        def handler(req):
            f = _form(req)
            calls.append(f)
            if f["api"] != "SYNO.Backup.Config.Backup":
                return httpx.Response(200, json={"success": True, "data": {}})
            if f["version"] != "1":
                return httpx.Response(200, json={"success": False, "error": {"code": 103}})
            if f["method"] == "start":
                return httpx.Response(200, json={"success": True, "data": {"task_id": "@administrators/Cfg1"}})
            if f["method"] == "status":
                done = sum(1 for c in calls if c["method"] == "status") >= 2
                return httpx.Response(200, json={"success": True, "data": {"finish": done}})
            if f["method"] == "download":
                return httpx.Response(200, content=dss, headers={"Content-Type": "application/octet-stream"})
            return httpx.Response(200, json={"success": False, "error": {"code": 103}})

        dsm = nas.Synology("https://nas.test:5001")
        dsm._c = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        dsm.apis = {"SYNO.Backup.Config.Backup": {"path": "entry.cgi", "maxVersion": 2, "minVersion": 1}}

        async def session(db, n):
            return dsm

        async def no_wait(_s):
            return None

        old = nas.synology_session, nas._wait
        nas.synology_session, nas._wait = session, no_wait
        try:
            data = asyncio.run(nas.config_backup(None, None))
        finally:
            nas.synology_session, nas._wait = old
        self.assertEqual(data, dss)
        backup = [c for c in calls if c["api"] == "SYNO.Backup.Config.Backup"]
        self.assertEqual([c["method"] for c in backup], ["start", "status", "status", "download"])
        self.assertTrue(all(c["version"] == "1" for c in backup))
        self.assertTrue(all(json.loads(c["task_id"]) == "@administrators/Cfg1" for c in backup[1:]))
