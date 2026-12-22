# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: verstaendliche Texte zu den TR-064-Funktionen
#               der FRITZ!Box (app/fritzlabels.py) - ohne Datenbank
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import re
import unittest

from app import fritzlabels as fl
from app.fritzprobe import is_readonly


def _a(name, type_="string", allowed=()):
    return {"name": name, "type": type_, "allowed": list(allowed), "default": ""}


def _act(name, in_=(), out=()):
    return {"name": name, "in": list(in_), "out": list(out), "readonly": is_readonly(name)}


def _svc(name, *actions, version="1"):
    return {"service": f"urn:dslforum-org:service:{name}:{version}", "name": name, "version": version,
            "control": "/c", "actions": list(actions), "error": None}


def _one(svc, name, **kw):
    s = fl.annotate([svc], **kw)[0]
    return next(a for a in s["actions"] if a["name"] == name)


class Tables(unittest.TestCase):
    def test_complete(self):
        groups = dict(fl.GROUPS)
        for key, svc in fl.SERVICES.items():
            self.assertIn(svc["group"], groups, key)
            self.assertTrue(svc["title"] and svc["desc"] and svc["actions"], key)
            for name, a in svc["actions"].items():
                self.assertTrue(a["title"], f"{key}#{name}")
        for key, f in fl.FIELDS.items():
            self.assertTrue(f["label"], key)

    def test_titles_unique_per_service(self):
        for key, svc in fl.SERVICES.items():
            titles = {}
            for name, a in svc["actions"].items():
                other = titles.setdefault(a["title"], name)
                # Schreibweisen derselben Aktion (GetDNSServer/GetDNSServers) teilen den Titel.
                self.assertEqual(re.sub(r"(s|d)$", "", other), re.sub(r"(s|d)$", "", name), key)

    def test_shared_actions(self):
        self.assertEqual(fl.action("WANPPPConnection", "ForceTermination"), fl.action("WANIPConnection", "ForceTermination"))


class Annotate(unittest.TestCase):
    def test_keeps_technical_names(self):
        svc = _svc("WLANConfiguration", _act("SetSSID", [_a("NewSSID")]), _act("GetSSID", [], [_a("NewSSID")]))
        s = fl.annotate([svc])[0]
        self.assertEqual((s["name"], s["service"], s["version"]), (svc["name"], svc["service"], "1"))
        self.assertEqual(sorted(a["name"] for a in s["actions"]), ["GetSSID", "SetSSID"])
        self.assertEqual(s["group_title"], "WLAN")

    def test_vendor_prefix(self):
        a = _one(_svc("Hosts", _act("X_AVM-DE_WakeOnLANByMACAddress", [_a("NewMACAddress")])), "X_AVM-DE_WakeOnLANByMACAddress")
        self.assertEqual(a["title"], "Gerät aufwecken (Wake-on-LAN)")
        self.assertEqual(a["in"][0]["label"], "MAC-Adresse")

    def test_wlan_named_after_network(self):
        cat = [_svc("WLANConfiguration", _act("GetInfo"), version=v) for v in ("1", "2")]
        s = fl.annotate(cat, wlans=[{"index": 1, "ssid": "Buero", "band": "2400"}])
        self.assertEqual([x["title"] for x in s], ["WLAN 1 – Buero (2,4 GHz)", "WLAN 2"])

    def test_groups_in_order(self):
        s = fl.annotate([_svc("ManagementServer", _act("GetInfo")), _svc("X_VoIP", _act("GetInfo")),
                         _svc("WANCommonInterfaceConfig", _act("GetCommonLinkProperties"))])
        self.assertEqual([x["group"] for x in s], ["internet", "phone", "expert"])

    def test_same_name_with_and_without_prefix(self):
        svc = _svc("UserInterface", _act("GetInfo"), _act("X_AVM-DE_GetInfo"))
        self.assertNotEqual(_one(svc, "GetInfo")["title"], _one(svc, "X_AVM-DE_GetInfo")["title"])

    def test_important_first(self):
        s = fl.annotate([_svc("WLANConfiguration", _act("GetBSSID"), _act("X_AVM-DE_GetNeues"), _act("GetInfo"),
                              _act("GetDefaultWEPKeyIndex"))])[0]
        self.assertEqual([a["name"] for a in s["actions"]],
                         ["GetInfo", "GetBSSID", "X_AVM-DE_GetNeues", "GetDefaultWEPKeyIndex"])

    def test_unknown_gets_readable_title(self):
        a = _one(_svc("X_AVM-DE_Neu", _act("X_AVM-DE_SetGuestTimeout", [_a("NewX_AVM-DE_GuestTimeout")])), "X_AVM-DE_SetGuestTimeout")
        self.assertEqual(a["title"], "Gast Zeitlimit ändern")
        self.assertEqual(a["in"][0]["label"], "Gast Zeitlimit")

    def test_options(self):
        svc = _svc("WLANConfiguration", _act("SetBeaconType", [_a("NewBeaconType", allowed=["None", "11i", "X"])]),
                   _act("SetEnable", [_a("NewEnable", "boolean")]))
        self.assertEqual([o["label"] for o in _one(svc, "SetBeaconType")["in"][0]["options"]], ["Keine (offen)", "WPA2", "X"])
        self.assertEqual(_one(svc, "SetEnable")["in"][0]["options"],
                         [{"value": "1", "label": "Ein"}, {"value": "0", "label": "Aus"}])

    def test_warning_only_for_changes(self):
        self.assertIn("ALLE", _one(_svc("DeviceConfig", _act("FactoryReset")), "FactoryReset")["warn"])


class Prefill(unittest.TestCase):
    def test_wlan_enable_reads_own_network(self):
        svc = _svc("WLANConfiguration", _act("SetEnable", [_a("NewEnable", "boolean")]),
                   _act("X_AVM-DE_GetWLANHybridMode", [], [_a("NewEnable"), _a("NewSSID")]),
                   _act("GetInfo", [], [_a("NewEnable"), _a("NewSSID"), _a("NewChannel")]))
        self.assertEqual(_one(svc, "SetEnable")["prefill"], {"action": "GetInfo", "needs": [], "fields": ["NewEnable"]})

    def test_needs_key(self):
        svc = _svc("X_AVM-DE_TAM", _act("SetEnable", [_a("NewIndex", "ui2"), _a("NewEnable", "boolean")]),
                   _act("GetInfo", [_a("NewIndex", "ui2")], [_a("NewEnable")]))
        self.assertEqual(_one(svc, "SetEnable")["prefill"]["needs"], ["NewIndex"])

    def test_never_values_of_something_else(self):
        # Name der Box ist nicht der Name des Geräts; „an“ des Telefonbuchs nicht „an“ der Umleitung.
        hosts = _svc("Hosts", _act("X_AVM-DE_SetFriendlyNameByIP", [_a("NewIPAddress"), _a("NewX_AVM-DE_FriendlyName")]),
                     _act("X_AVM-DE_GetFriendlyName", [], [_a("NewX_AVM-DE_FriendlyName")]))
        self.assertIsNone(_one(hosts, "X_AVM-DE_SetFriendlyNameByIP")["prefill"])
        ontel = _svc("X_AVM-DE_OnTel", _act("SetDeflectionEnable", [_a("NewDeflectionId"), _a("NewEnable")]),
                     _act("GetInfo", [], [_a("NewEnable")]))
        self.assertIsNone(_one(ontel, "SetDeflectionEnable")["prefill"])

    def test_no_new_backup(self):
        svc = _svc("DeviceConfig", _act("X_AVM-DE_SetConfigFile", [_a("NewX_AVM-DE_Password"), _a("NewX_AVM-DE_ConfigFileUrl")]),
                   _act("X_AVM-DE_GetConfigFile", [_a("NewX_AVM-DE_Password")], [_a("NewX_AVM-DE_ConfigFileUrl")]))
        self.assertIsNone(_one(svc, "X_AVM-DE_SetConfigFile")["prefill"])

    def test_missing_password_is_announced(self):
        svc = _svc("X_AVM-DE_RemoteAccess", _act("SetConfig", [_a("NewUsername"), _a("NewPassword")]),
                   _act("GetInfo", [], [_a("NewUsername")]))
        pw = _one(svc, "SetConfig")["in"][1]
        self.assertTrue(pw["secret"])
        self.assertIn("neu eingeben", pw["hint"])


class Values(unittest.TestCase):
    def test_format(self):
        for svc, arg, raw, type_, want in [
            ("WLANConfiguration", "NewEnable", "1", "boolean", "Ein"),
            ("Hosts", "NewActive", "0", "boolean", "Nein"),
            ("DeviceInfo", "NewUpTime", "93784", "ui4", "1 Tag 2 Std."),
            ("WANIPConnection", "NewUptime", "0", "ui4", "0 Sek."),
            ("WANCommonInterfaceConfig", "NewLayer1DownstreamMaxBitRate", "250000000", "ui4", "250 Mbit/s"),
            ("WANDSLInterfaceConfig", "NewDownstreamCurrRate", "116797", "ui4", "116,8 Mbit/s"),
            ("WANCommonInterfaceConfig", "NewTotalBytesSent", "1610612736", "ui4", "1,5 GB"),
            ("X_AVM-DE_Homeauto", "NewTemperatureCelsius", "215", "i4", "21,5 °C"),
            ("X_AVM-DE_Homeauto", "NewMultimeterPower", "123456", "ui4", "1.234,56 W"),
            ("WANCommonInterfaceConfig", "NewWANAccessType", "X_AVM-DE_Fiber", "string", "Glasfaser"),
            ("WLANConfiguration", "NewX_AVM-DE_PossibleBeaconTypes", "None,11i", "string", "Keine (offen), WPA2"),
            ("WLANConfiguration", "NewChannel", "0", "ui1", "Automatisch"),
            ("WLANConfiguration", "NewSSID", "Buero", "string", "Buero"),
            ("WANIPConnection", "NewRemoteHost", "", "string", "–"),
            ("WANCommonInterfaceConfig", "NewTotalBytesSent", "kaputt", "ui4", "kaputt"),
        ]:
            with self.subTest(arg=arg, raw=raw):
                self.assertEqual(fl.format_value(svc, arg, raw, type_), want)

    def test_free_text_is_not_translated(self):
        # Ein Gerät, das „Error“ heißt, bleibt so stehen.
        self.assertEqual(fl.format_value("WLANConfiguration", "NewSSID", "Error"), "Error")
        self.assertEqual(fl.format_value("Hosts", "NewHostName", "down"), "down")

    def test_rows(self):
        act = _act("GetInfo", [], [_a("NewEnable", "boolean"), _a("NewSSID")])
        self.assertEqual(fl.describe_result("WLANConfiguration", act, {"NewEnable": "0", "NewSSID": "Gast"}), [
            {"name": "NewEnable", "label": "Funknetz eingeschaltet", "value": "0", "text": "Aus"},
            {"name": "NewSSID", "label": "WLAN-Name (SSID)", "value": "Gast", "text": "Gast"}])


if __name__ == "__main__":
    unittest.main()
