# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: NAS-Updates nach Stufe, Freigabe nach Fehlschlag, Dienste-Check
# ==============================================================================
"""Ohne NAS und Datenbank: python -m unittest discover -s tests (in server/backend)."""

import unittest

from app import nasplan as npl

AUTO = npl.effective(None)
UPD = {
    "dsm": {"available": True, "version": "DSM 7.2.2-72806 Update 4", "major": False},
    "packages": [{"id": "SynologyPhotos", "name": "Synology Photos", "installed": "1.7.0", "available": "1.7.1"}],
    "containers": [{"name": "jellyfin", "image": "jellyfin/jellyfin:latest", "digest": "sha256:abc"},
                   {"name": "db", "image": "postgres:16", "digest": "sha256:def"}],
}


def by_key(plan):
    return {i["key"]: i for i in plan}


class TierTest(unittest.TestCase):
    def test_defaults_install_by_tier(self):
        self.assertEqual((AUTO["dsm"], AUTO["packages"], AUTO["containers"]), ("auto", "auto", "auto"))
        self.assertTrue(AUTO["service_check"])

    def test_packages_small_dsm_and_containers_run_by_themselves(self):
        p = by_key(npl.plan(UPD, AUTO, {}, "DSM 7.2.2-72806 Update 3"))
        self.assertEqual(p["packages:SynologyPhotos"]["tier"], "normal")
        self.assertTrue(p["packages:SynologyPhotos"]["auto"])
        self.assertEqual(p["dsm:firmware"]["tier"], "normal")          # Update 3 -> Update 4
        self.assertTrue(p["dsm:firmware"]["auto"])
        self.assertTrue(p["containers:jellyfin"]["auto"])
        self.assertEqual(p["containers:db"]["tier"], "critical")
        self.assertFalse(p["containers:db"]["auto"])
        self.assertTrue(p["containers:db"]["needs_approval"])

    def test_firmware_steps(self):
        self.assertEqual(npl.firmware_step("DSM 7.2.1-69057 Update 5", "DSM 7.2.2-72806"), "minor")
        self.assertEqual(npl.firmware_step("DSM 7.2.2-72806", "DSM 8.0-80000"), "major")
        self.assertEqual(npl.firmware_step("25.04.1", "25.04.2"), "minor")
        self.assertEqual(npl.firmware_step("24.10.2", "25.04.0"), "major")
        self.assertEqual(npl.firmware_step("7.2.2-72806", "7.2.2-72806 Update 1"), "small")

    def test_minor_firmware_is_important_and_automatic_major_needs_approval(self):
        upd = {"dsm": {"available": True, "version": "DSM 7.2.2-72806"}}
        p = by_key(npl.plan(upd, AUTO, {}, "DSM 7.2.1-69057 Update 5"))["dsm:firmware"]
        self.assertEqual((p["tier"], p["auto"], p["needs_approval"]), ("important", True, False))
        upd = {"dsm": {"available": True, "version": "DSM 8.0-80000", "major": True}}
        p = by_key(npl.plan(upd, AUTO, {}, "DSM 7.2.2-72806"))["dsm:firmware"]
        self.assertEqual((p["tier"], p["auto"], p["needs_approval"]), ("critical", False, True))
        p = by_key(npl.plan(upd, {**AUTO, "dsm_major": True}, {}, "DSM 7.2.2-72806"))["dsm:firmware"]
        self.assertEqual((p["tier"], p["auto"]), ("important", True))

    def test_failure_escalates_until_approved(self):
        st = npl.record_result({}, [("packages:SynologyPhotos", "1.7.0")], False, "Paket läuft nicht", 7)
        p = by_key(npl.plan(UPD, AUTO, st, ""))["packages:SynologyPhotos"]
        self.assertTrue(p["escalated"])
        self.assertTrue(p["needs_approval"])
        self.assertFalse(p["auto"])
        st["_upd_approved"] = {"packages:SynologyPhotos": "1.7.1"}
        p = by_key(npl.plan(UPD, AUTO, st, ""))["packages:SynologyPhotos"]
        self.assertTrue(p["approved"] and p["auto"])
        st = npl.record_result(st, [("packages:SynologyPhotos", "1.7.1")], True, job_id=8)
        self.assertNotIn("packages:SynologyPhotos", st["_upd_failed"])
        self.assertNotIn("packages:SynologyPhotos", st["_upd_approved"])
        self.assertEqual(st["_upd_verified"]["packages:SynologyPhotos"]["version"], "1.7.1")

    def test_excluded_package_is_critical_and_notify_mode_never_installs(self):
        p = by_key(npl.plan(UPD, {**AUTO, "exclude": ["SynologyPhotos"]}, {}, ""))["packages:SynologyPhotos"]
        self.assertEqual(p["tier"], "critical")
        p = by_key(npl.plan(UPD, {**AUTO, "packages": "notify"}, {}, ""))["packages:SynologyPhotos"]
        self.assertFalse(p["auto"])

    def test_old_notify_defaults_become_auto_off_stays(self):
        new, changed = npl.upgrade_automation({"dsm": "notify", "packages": "notify", "containers": "off"})
        self.assertTrue(changed)
        self.assertEqual((new["dsm"], new["packages"], new["containers"]), ("auto", "auto", "off"))
        again, changed = npl.upgrade_automation(new)
        self.assertFalse(changed)
        self.assertEqual(again, new)


class ServiceCheckTest(unittest.TestCase):
    def snap(self, pk=None, ct=None, vol=None, svc=None):
        return npl.snapshot_from([{"id": k, "name": k, "status": v} for k, v in (pk or {}).items()],
                                 {"items": [{"name": k, "status": v} for k, v in (ct or {}).items()]},
                                 [{"id": k, "status": v} for k, v in (vol or {}).items()], svc)

    def test_all_back_passes(self):
        before = self.snap({"Photos": "running", "Drive": "stop"}, {"plex": "running"}, {"volume_1": "normal"})
        after = self.snap({"Photos": "running", "Drive": "stop"}, {"plex": "running"}, {"volume_1": "normal"})
        self.assertEqual(npl.compare(before, after, ["Photos"]), [])

    def test_stopped_package_container_volume_fail(self):
        before = self.snap({"Photos": "running", "Drive": "running"}, {"plex": "running"}, {"volume_1": "normal"})
        after = self.snap({"Photos": "stop", "Drive": "running"}, {"plex": "exited"}, {"volume_1": "degraded"})
        problems = npl.compare(before, after, ["Photos"])
        self.assertEqual(len(problems), 3, problems)
        self.assertTrue(any("Photos" in p for p in problems))

    def test_package_gone_after_update_fails(self):
        before = self.snap({"Photos": "stop"})
        after = self.snap({})
        self.assertTrue(npl.compare(before, after, ["Photos"]))

    def test_new_container_must_run_and_unknown_before_checks_focus(self):
        after = self.snap({"Photos": "stop"}, {"app": "exited"})
        self.assertTrue(npl.compare(self.snap(), after, updated_containers=["app"]))
        self.assertTrue(npl.compare(None, after, ["Photos"]))
        self.assertEqual(npl.compare(None, self.snap({"Photos": "running"}), ["Photos"]), [])
        self.assertTrue(npl.compare(self.snap(), None))

    def test_truenas_services(self):
        before = self.snap(svc={"cifs": "RUNNING", "nfs": "STOPPED"})
        self.assertEqual(npl.compare(before, self.snap(svc={"cifs": "RUNNING", "nfs": "STOPPED"})), [])
        self.assertTrue(npl.compare(before, self.snap(svc={"cifs": "STOPPED"})))


if __name__ == "__main__":
    unittest.main()
