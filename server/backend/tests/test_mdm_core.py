# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.29.22.30.00
# Beschreibung: RIMPERIO - Mobilgeräte: Prüfungen ohne Datenbank
# ==============================================================================
"""Rechnende Teile von app/mdm. Der ganze Ablauf mit einem simulierten iPhone steht in tests/db/."""
import os
import plistlib
import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import AttributeOID, NameOID

from app.mdm import (ade, android, apps, catalog, commands, compliance, databackup, enroll, groups, osupdates, pages, pki, profiles, scep,
                     templates)
from app.mdm import org as orgs
from app.models import MdmAssignment, MdmDevice, MdmOrg, MdmUpdatePlan

NOW = datetime(2026, 12, 1, 12, 0)
_KEY_ENV = mock.patch.dict(os.environ, {"RIMPERIO_SECRET_KEY": "test-" * 8, "RIMPERIO_SECRET_KEY_FILE": ""})


def setUpModule():
    _KEY_ENV.start()


def tearDownModule():
    _KEY_ENV.stop()


def phone(**more):
    values = {"platform": "ios", "channel": "device", "ownership": "company", "supervised": False, "os_version": "26.1",
              "product": "iPhone17,1", "name": "Test", "status": "enrolled", "security": {}, "ddm": {}, "info": {},
              "state": {}, "last_seen_at": NOW, "inventory_at": NOW}
    return MdmDevice(**{**values, **more})


class TestCatalog(unittest.TestCase):
    def test_every_item_is_usable(self):
        items = catalog.summary("apple")
        self.assertGreater(len(items), 80)
        groups_known = {key for key, _ in catalog.meta()["groups"]}
        for item in items:
            self.assertIn(item["group"], groups_known, item["type"])
            self.assertTrue(item["title"], item["type"])

    def test_wrong_values_are_named(self):
        with self.assertRaises(catalog.CatalogError) as caught:
            catalog.check("com.apple.mobiledevice.passwordpolicy", {"minLength": 99})
        self.assertTrue(caught.exception.problems)
        self.assertEqual(catalog.check("com.apple.applicationaccess", {"allowCamera": False}), {"allowCamera": False})

    def test_secrets_never_come_back(self):
        kind, values = "com.apple.wifi.managed", {"SSID_STR": "A", "Password": "geheim"}
        stored, secrets = catalog.split_secrets(kind, values, {})
        self.assertNotIn("geheim", str(stored))
        same, kept = catalog.split_secrets(kind, stored, secrets)
        self.assertEqual((same, kept), (stored, secrets))
        guessed, kept = catalog.split_secrets(kind, {"SSID_STR": "A", "Password": {"$secret": "fremd"}}, secrets)
        self.assertEqual((guessed, kept), ({"SSID_STR": "A"}, {}))
        self.assertEqual(catalog.join_secrets(stored, secrets), values)

    def test_search_finds_german_words(self):
        self.assertTrue(any("allowCamera" in str(hit) for hit in catalog.search("Kamera", "apple")))


class TestTemplates(unittest.TestCase):
    def test_templates_match_the_catalog(self):
        self.assertEqual({t["mode"] for t in templates.TEMPLATES}, set(orgs.MODES))
        for template in templates.TEMPLATES:
            with self.subTest(template["key"]):
                if template["kind"] == "profile":
                    for part in template["content"]:
                        try:
                            catalog.check(part["type"], part["values"])
                        except catalog.CatalogError:
                            self.assertTrue(template.get("needs"), "unvollständig, sagt es aber nicht")
                elif template["kind"] == "compliance":
                    compliance.clean_rules(template["rules"])
                    compliance.clean_actions(template["actions"])
                elif template["kind"] == "update":
                    osupdates.clean(template["platform"], template["config"])
                else:
                    [groups.check_rule(rule) for _, rule in template["groups"]]


class TestGroups(unittest.TestCase):
    def test_rules(self):
        rule = groups.check_rule({"match": "all", "rules": [{"field": "os_version", "op": "ge", "value": "26"},
                                                            {"field": "supervised", "op": "eq", "value": False}]})
        self.assertTrue(groups.matches(phone(), rule))
        self.assertFalse(groups.matches(phone(os_version="18.7"), rule))
        self.assertFalse(groups.matches(phone(), {}), "eine leere Regel trifft niemanden")
        for bad in ({}, {"rules": [{"field": "udid", "op": "eq", "value": "1"}]}):
            with self.assertRaises(ValueError):
                groups.check_rule(bad)

    def test_exclude_wins_and_closer_beats_wider(self):
        def row(**kw):
            return MdmAssignment(**{"kind": "app", "object_id": 1, "mode": "include", "intent": "required", **kw})
        everyone = row(target="all")
        self.assertEqual(groups.resolve([everyone, row(target="device", target_id=7, intent="remove")], 7, set())["app"], {1: "remove"})
        self.assertEqual(groups.resolve([everyone, row(target="group", target_id=3, mode="exclude")], 7, {3}), {})
        self.assertEqual(groups.resolve([row(target="group", target_id=4)], 7, {3}), {})


class TestCompliance(unittest.TestCase):
    def test_states(self):
        rules = compliance.clean_rules({"passcode": True, "min_os_apple": "26.2", "min_os_android": "13", "max_offline_days": 7})
        found = {r["rule"]: r["state"] for r in compliance.check(phone(security={"PasscodePresent": True}), rules, now=NOW)}
        self.assertEqual(found, {"passcode": "ok", "min_os_apple": "violation", "max_offline_days": "ok"})

    def test_grace_period(self):
        bad = [{"state": "violation"}]
        self.assertEqual(compliance.summarize(bad, NOW - timedelta(hours=1), 24, NOW), "grace")
        self.assertEqual(compliance.summarize(bad, NOW - timedelta(hours=25), 24, NOW), "violation")
        actions = compliance.clean_actions([{"do": "quarantine", "after_hours": 72}, {"do": "alert"}])
        self.assertEqual([a["do"] for a in compliance.due(actions, NOW - timedelta(hours=1), [], NOW)], ["alert"])
        self.assertEqual(compliance.due(actions, NOW - timedelta(hours=1), ["alert@0"], NOW), [])


class TestUpdates(unittest.TestCase):
    VERSIONS = [{"version": "27.1", "build": "B", "products": ["iPhone17,1"]},
                {"version": "26.4", "build": "A", "products": ["iPhone17,1", "iPhone12,1"]}]

    def test_targets(self):
        plan = MdmUpdatePlan(platform="apple", config=osupdates.clean("apple", {"mode": "latest", "days": 5}), state={})
        today = date(2026, 12, 1)
        goal = osupdates.target(plan, phone(), self.VERSIONS, today)
        self.assertEqual((goal["version"], goal["date"]), ("27.1", "2026-12-06"))
        self.assertEqual(osupdates.target(plan, phone(), self.VERSIONS, date(2026, 12, 4))["date"], "2026-12-06", "die Frist bleibt")
        self.assertEqual(osupdates.target(plan, phone(product="iPhone12,1"), self.VERSIONS, today)["version"], "26.4")
        self.assertIsNone(osupdates.target(plan, phone(os_version="27.1"), self.VERSIONS, today))
        plan.config = {**plan.config, "mode": "minor"}
        self.assertEqual(osupdates.target(plan, phone(), self.VERSIONS, today)["version"], "26.4")

    def test_plan_checks(self):
        for bad in ({"mode": "version"}, {"time": "25:00"}, {"url": "http://x"}):
            with self.assertRaises(ValueError):
                osupdates.clean("apple", bad)
        with self.assertRaises(ValueError):
            osupdates.clean("android", {"type": "automatic", "freeze": [{"start": "01-01", "end": "06-01"}]})


class TestConnection(unittest.TestCase):
    """Android: Die App soll nur dauernd laufen, wo es jemand will oder ein Kind geschützt wird."""

    def test_rests_by_default(self):
        old = MdmOrg(settings={"android_instant": True})            # von früher mitgespeichert, nie gewählt
        self.assertEqual(android.connection(orgs.settings(old), False), {"instant": False, "awake": False})

    def test_children_only_while_in_use(self):
        self.assertEqual(android.connection(orgs.settings(None), True), {"instant": True, "awake": True})

    def test_on_request(self):
        chosen = orgs.settings(MdmOrg(settings=orgs.clean_settings({"android_live": True}, {"android_instant": False})))
        self.assertNotIn("android_instant", chosen)
        for guarded in (False, True):
            self.assertEqual(android.connection(chosen, guarded), {"instant": True, "awake": False})


class TestCommands(unittest.TestCase):
    def test_what_a_device_allows(self):
        def why(kind, **more):
            return commands.obstacle(commands.KINDS[kind], phone(**more))
        self.assertTrue(why("restart"))
        self.assertFalse(why("restart", supervised=True))
        self.assertTrue(why("wipe", channel="user", ownership="personal"))
        self.assertTrue(why("wipe", ownership="personal"), "private Geräte werden nie gelöscht")
        self.assertTrue(why("locate", supervised=True), "Standort nur im Verloren-Modus")

    def test_secrets_in_the_queue(self):
        locked = commands.protect({"passcode": "4711", "message": "x"})
        self.assertNotIn("4711", str(locked))
        self.assertEqual(commands.plain(locked)["passcode"], "4711")

    def test_nobody_approves_themselves(self):
        order = SimpleNamespace(status=commands.APPROVAL, created_by="chef", kind="wipe", result=None, expires_at=None)
        with self.assertRaises(commands.CommandError):
            commands.approve(order, "chef")
        commands.approve(order, "zweite")
        self.assertEqual(order.status, "queued")


class TestCertificates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ca, cls.ca_key = pki.make_ca("Test")
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.cert = pki.issue(cls.ca, cls.ca_key, cls.key.public_key(), common_name="Gerät")

    def test_signature_covers_the_message(self):
        import base64
        signed = pki.sign(b"Nachricht", self.cert, self.key)
        content, signer, _ = pki.open_signed(signed)
        self.assertEqual((content, pki.fingerprint(signer)), (b"Nachricht", pki.fingerprint(self.cert)))
        with self.assertRaises(pki.PkiError):
            pki.verify_header(base64.b64encode(signed[:-1] + bytes([signed[-1] ^ 1])).decode(), b"Nachricht")
        with self.assertRaises(pki.PkiError):
            pki.verify_header("", b"Nachricht")
        self.assertTrue(pki.issued_by(self.cert, self.ca))

    def test_scep_only_for_this_authority(self):
        other, other_key = pki.make_ca("Andere")
        csr = (x509.CertificateSigningRequestBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "x")]))
               .add_attribute(AttributeOID.CHALLENGE_PASSWORD, b"einmal").sign(self.key, hashes.SHA256()))
        envelope = scep._envelope(csr.public_bytes(serialization.Encoding.DER), self.ca, "aes256_cbc")
        plain, _ = scep._decrypt(scep.cms.ContentInfo.load(envelope)["content"], self.ca, self.ca_key)
        self.assertEqual(plain, csr.public_bytes(serialization.Encoding.DER))
        with self.assertRaises(scep.ScepError):
            scep._decrypt(scep.cms.ContentInfo.load(envelope)["content"], other, other_key)
        for junk in (b"", b"x", envelope):
            with self.assertRaises(scep.ScepError):
                scep.parse(junk, self.ca, self.ca_key)

    def test_apple_roots_are_apples(self):
        self.assertTrue(all("Apple" in c.subject.rfc4514_string() for c in pki.apple_roots()))
        self.assertFalse(pki.from_device_ca(self.cert))


class TestAppleBusiness(unittest.TestCase):
    def test_oauth_signature(self):
        """Gleiche Eingaben, gleiche Unterschrift - und nie ein Geheimnis im Klartext."""
        token = {"consumer_key": "CK", "consumer_secret": "CS", "access_token": "AT", "access_secret": "AS"}
        one = ade.oauth_header("GET", "https://mdmenrollment.apple.com/session", token, nonce="n", stamp="1")
        self.assertEqual(one, ade.oauth_header("get", "https://mdmenrollment.apple.com/session", token, nonce="n", stamp="1"))
        self.assertNotEqual(one, ade.oauth_header("GET", "https://mdmenrollment.apple.com/session", {**token, "access_secret": "X"},
                                                  nonce="n", stamp="1"))
        self.assertNotIn("CS", one.replace("oauth_consumer_key", ""))

    def test_setup_profile_checks(self):
        with self.assertRaises(ValueError):
            ade.clean_settings({"min_os": "neu"})
        self.assertEqual(ade.clean_settings({"skip": ["AppleID", "GibtEsNicht"]})["skip"], ["AppleID"])

    def test_strangers_cannot_pose_as_iphone(self):
        ca, ca_key = pki.make_ca("Falsch")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        fake = pki.sign(plistlib.dumps({"SERIAL": "X"}), pki.issue(ca, ca_key, key.public_key(), common_name="Apple iPhone"), key)
        with self.assertRaises(ade.AdeError):
            ade.machine_info(fake)


class TestPages(unittest.TestCase):
    def test_names_are_escaped(self):
        org = MdmOrg(name="<script>alert(1)</script>", settings={}, uuid="u")
        page = pages.sign_in(org, '"><img src=x>')
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<img src=x>", page)

    def test_privacy_is_honest(self):
        org = MdmOrg(settings={})
        mine = enroll.privacy(org, "user", "personal", "apple")
        self.assertIn("Ihren Standort", mine["cannot"])
        firm = enroll.privacy(org, "device", "company", "apple")
        self.assertTrue(any("zurücksetzen" in line for line in firm["can"]))

    def test_privacy_without_a_work_profile(self):
        org = MdmOrg(settings={"mode": "home", "location": "always"})
        house, mine = (enroll.privacy(org, "app", owner, "android") for owner in ("company", "personal"))
        self.assertTrue(any("Standort" in line for line in house["can"]))
        self.assertIn("Ihren Standort", mine["cannot"])
        self.assertIn("Ihre übrigen Apps", mine["cannot"])
        for found in (house, mine):
            self.assertTrue(any("das Gerät löschen" in line for line in found["cannot"]))
            self.assertTrue(found["cannot"][0].startswith("Fotos"))
        org.settings = {**org.settings, "app_backup": True, "backup_media": True}
        for channel in ("app", "owner"):
            found = enroll.privacy(org, channel, "company", "android")
            self.assertTrue(any("Bilder und Videos" in line for line in found["can"]))
            self.assertFalse(any("Fotos" in line for line in found["cannot"]))
            self.assertFalse(any("Kontakte" in line for line in found["can"]))
        org.settings = {**org.settings, "backup_all_files": True, "backup_data": ["contacts", "calendar", "calls", "settings"]}
        for channel in ("app", "owner"):
            found = enroll.privacy(org, channel, "company", "android")
            for text in ("alle Dateien im gemeinsamen Speicher", "Kontakte, Kalender und Anrufliste sichern", "nur die Anzahl", "Einstellungen des Handys sichern"):
                self.assertTrue(any(text in line for line in found["can"]), text)
            self.assertTrue(found["cannot"][0].startswith("Nachrichten, E-Mails, Browserverlauf"), found["cannot"][0])
        org.settings = {**org.settings, "backup_data": ["calls", "sms"]}
        self.assertFalse(any("SMS" in line for line in enroll.privacy(org, "app", "company", "android")["can"]))      # pausiert
        with mock.patch.dict(databackup.PAUSED, clear=True):
            found = enroll.privacy(org, "app", "company", "android")
        self.assertTrue(any("Anrufliste und SMS sichern" in line for line in found["can"]))
        self.assertTrue(found["cannot"][0].startswith("Chats, E-Mails, Browserverlauf"), found["cannot"][0])
        # Ein privates Gerät gehört nicht dazu
        self.assertFalse(any("Kontakte" in line for line in enroll.privacy(org, "app", "personal", "android")["can"]))


class TestApps(unittest.TestCase):
    def test_config_secrets(self):
        stored, secrets = apps.split_config({"a": {"$plain": "geheim"}, "b": [1, {"c": "x"}]}, {})
        self.assertNotIn("geheim", str(stored))
        self.assertEqual(catalog.join_secrets(stored, secrets), {"a": "geheim", "b": [1, {"c": "x"}]})
        self.assertEqual(apps.split_config({"a": {"$secret": "fremd"}}, {}), ({}, {}))

    def test_paths_stay_inside(self):
        for name in ("../../etc/passwd", "x.ipa", "a" * 64 + ".sh", ""):
            self.assertIsNone(apps.path_of({"stored": name}))

    def test_rights_of_a_private_device(self):
        org = MdmOrg(settings={}, uuid="u", server_url="https://mdm.example.com")
        settings = profiles.mdm_settings(org, "com.apple.mgmt.X", channel="user", ownership="personal", assigned_id="kim@example.com")
        self.assertEqual((settings["EnrollmentMode"], settings["AssignedManagedAppleID"]), ("BYOD", "kim@example.com"))
        self.assertNotIn("AccessRights", settings)


if __name__ == "__main__":
    unittest.main()
