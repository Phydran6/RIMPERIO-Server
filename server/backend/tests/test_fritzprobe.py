# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.06.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: FRITZ!Box ueber einen Agent als Sonde
#               (app/fritzprobe.py) - ohne Datenbank, ohne Netz
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend).

Ein nachgebauter Agent (aus test_nas_relay) holt die Anfragen ab und
beantwortet sie mit einer nachgebauten FRITZ!Box: TR-064 mit Digest-Anmeldung,
login_sid.lua mit PBKDF2-Challenge und data.lua mit dem Ereignisprotokoll.
"""

import base64
import hashlib
import json
import re
import unittest
from datetime import timezone
from urllib.parse import parse_qs, urlparse

from app import fritzbox, fritzprobe

from test_nas_relay import FakeAgent

AGENT = 9
USER, PASSWORD = "rimperio", "geheim!"
REALM, NONCE = "F!Box SOAP-Auth", "4A5B6C7D"
CHALLENGE = "2$10000$5A1711$2000$5A1722"

DESC = """<?xml version="1.0"?>
<root xmlns="urn:dslforum-org:device-1-0">
 <systemVersion><Display>275.08.22</Display></systemVersion>
 <device>
  <deviceType>urn:dslforum-org:device:InternetGatewayDevice:1</deviceType>
  <friendlyName>FRITZ!Box 6690 Cable</friendlyName>
  <manufacturer>AVM</manufacturer>
  <modelName>FRITZ!Box 6690 Cable</modelName>
  <serviceList>
   <service><serviceType>urn:dslforum-org:service:DeviceInfo:1</serviceType>
            <controlURL>/upnp/control/deviceinfo</controlURL></service>
   <service><serviceType>urn:dslforum-org:service:DeviceConfig:1</serviceType>
            <controlURL>/upnp/control/deviceconfig</controlURL></service>
   <service><serviceType>urn:dslforum-org:service:UserInterface:1</serviceType>
            <controlURL>/upnp/control/userif</controlURL></service>
   <service><serviceType>urn:dslforum-org:service:Hosts:1</serviceType>
            <controlURL>/upnp/control/hosts</controlURL></service>
  </serviceList>
  <deviceList><device><serviceList>
   <service><serviceType>urn:dslforum-org:service:WLANConfiguration:1</serviceType>
            <controlURL>/upnp/control/wlanconfig1</controlURL></service>
   <service><serviceType>urn:dslforum-org:service:WANCommonInterfaceConfig:1</serviceType>
            <controlURL>/upnp/control/wancommonifconfig1</controlURL></service>
   <service><serviceType>urn:dslforum-org:service:WANIPConnection:1</serviceType>
            <controlURL>/upnp/control/wanipconnection1</controlURL></service>
  </serviceList></device></deviceList>
 </device>
</root>"""

HOSTS = """<?xml version="1.0"?><List>
<Item><Index>1</Index><IPAddress>192.168.178.20</IPAddress><MACAddress>AA:BB:CC:DD:EE:01</MACAddress>
<Active>1</Active><HostName>pc-buero</HostName><InterfaceType>Ethernet</InterfaceType></Item>
<Item><Index>2</Index><IPAddress>192.168.178.21</IPAddress><MACAddress>AA:BB:CC:DD:EE:02</MACAddress>
<Active>0</Active><HostName>drucker</HostName><InterfaceType>802.11</InterfaceType></Item>
</List>"""

ACTIONS = {
    "GetInfo@/upnp/control/deviceinfo": {"NewModelName": "FRITZ!Box 6690 Cable", "NewSoftwareVersion": "275.08.22",
                                         "NewSerialNumber": "ABC123", "NewUpTime": "86400",
                                         "NewHardwareVersion": "FRITZ!Box 6690 Cable"},
    "GetDeviceLog@/upnp/control/deviceinfo": {"NewDeviceLog": "30.07.26 12:00:01 Anmeldung erfolgreich.\n"},
    "GetInfo@/upnp/control/userif": {"NewUpgradeAvailable": "1", "NewX_AVM-DE_Version": "8.25"},
    "GetCommonLinkProperties@/upnp/control/wancommonifconfig1": {
        "NewWANAccessType": "Cable", "NewPhysicalLinkStatus": "Up",
        "NewLayer1UpstreamMaxBitRate": "50000000", "NewLayer1DownstreamMaxBitRate": "1000000000"},
    "GetTotalBytesSent@/upnp/control/wancommonifconfig1": {"NewTotalBytesSent": "1000"},
    "GetTotalBytesReceived@/upnp/control/wancommonifconfig1": {"NewTotalBytesReceived": "2000"},
    "GetInfo@/upnp/control/wanipconnection1": {"NewConnectionStatus": "Connected", "NewUptime": "3600",
                                               "NewExternalIPAddress": "203.0.113.7"},
    "GetInfo@/upnp/control/wlanconfig1": {"NewSSID": "Buero", "NewEnable": "1", "NewStatus": "Up",
                                          "NewChannel": "6", "NewStandard": "n"},
    "GetTotalAssociations@/upnp/control/wlanconfig1": {"NewTotalAssociations": "3"},
    "X_AVM-DE_GetHostListPath@/upnp/control/hosts": {"NewX_AVM-DE_HostListPath": "/devicehostlist.lua?sid=x"},
    "Reboot@/upnp/control/deviceconfig": {},
    "X_AVM-DE_WakeOnLANByMACAddress@/upnp/control/hosts": {},
}


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def _digest_ok(method: str, auth: str, password: str) -> bool:
    f = dict(re.findall(r'(\w+)="?([^",]*)"?', auth))
    if f.get("username") != USER or f.get("nonce") != NONCE:
        return False
    ha1 = _md5(f"{USER}:{REALM}:{password}")
    ha2 = _md5(f"{method}:{f.get('uri')}")
    want = _md5(f"{ha1}:{NONCE}:{f.get('nc')}:{f.get('cnonce')}:{f.get('qop')}:{ha2}")
    return f.get("response") == want


def _resp(status: int, text: str, ctype: str = "text/xml", extra: dict = None) -> dict:
    raw = text.encode()
    hdr = {"Content-Type": [ctype]}
    hdr.update(extra or {})
    return {"status": status, "headers": hdr, "body": base64.b64encode(raw).decode() if raw else ""}


class FakeBox:
    def __init__(self, password: str = PASSWORD):
        self.password = password
        self.calls = []

    def __call__(self, method, url, headers, body):
        u = urlparse(url)
        if u.port == 49000 and u.path == "/tr64desc.xml":
            return _resp(200, DESC)
        if u.port == 49000 and u.path == "/devicehostlist.lua":
            return _resp(200, HOSTS)
        if u.port == 49000 and u.path.startswith("/upnp/control/"):
            auth = headers.get("authorization", "")
            if not auth.startswith("Digest") or not _digest_ok(method, auth, self.password):
                return _resp(401, "", extra={"WWW-Authenticate": [
                    f'Digest realm="{REALM}", nonce="{NONCE}", algorithm=MD5, qop="auth"']})
            action = headers.get("soapaction", "").strip('"').split("#")[-1]
            self.calls.append(action)
            out = ACTIONS.get(f"{action}@{u.path}")
            if out is None:
                return _resp(500, '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                                  '<s:Fault><detail><UPnPError><errorCode>401</errorCode>'
                                  '<errorDescription>Invalid Action</errorDescription></UPnPError>'
                                  '</detail></s:Fault></s:Body></s:Envelope>')
            args = "".join(f"<{k}>{v}</{k}>" for k, v in out.items())
            return _resp(200, '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                              f'<u:{action}Response xmlns:u="x">{args}</u:{action}Response></s:Body></s:Envelope>')
        if u.path == "/login_sid.lua":
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if "logout" in q:
                return _resp(200, "<SessionInfo><SID>0000000000000000</SID></SessionInfo>")
            f = {k: v[0] for k, v in parse_qs(body.decode()).items()} if body else {}
            sid = "0000000000000000"
            if f and f.get("username") == USER and \
                    f.get("response") == fritzprobe.login_response(CHALLENGE, self.password):
                sid = "abcdef0123456789"
            return _resp(200, f"<SessionInfo><SID>{sid}</SID><Challenge>{CHALLENGE}</Challenge>"
                              f"<BlockTime>0</BlockTime><Users><User last=\"1\">{USER}</User></Users></SessionInfo>")
        if u.path == "/data.lua":
            f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            if f.get("sid") != "abcdef0123456789":
                return _resp(403, "")
            return _resp(200, json.dumps({"data": {"log": [
                {"date": "30.07.26", "time": "12:00:01", "msg": "Anmeldung an der Benutzeroberfläche gescheitert.",
                 "id": 503, "group": "sys"},
                {"date": "30.07.26", "time": "11:59:00", "msg": "WLAN-Gerät angemeldet.", "id": 30005,
                 "group": "wlan"}]}}), "application/json")
        return _resp(404, "")


class ParserTests(unittest.TestCase):
    def test_login_response_pbkdf2(self):
        # Beispiel aus der AVM-Dokumentation (Session-ID, Technical Note)
        self.assertEqual(fritzprobe.login_response("2$10000$5A1711$2000$5A1722", "1example!"),
                         "5A1722$1798a1672bca7c6463d6b245f82b53703b0f50813401b03e4045a5861e689adb")

    def test_login_response_md5(self):
        self.assertEqual(fritzprobe.login_response("1234567z", "äbc"), "1234567z-9e224a41eeefa284df7bb0f26c2913e2")

    def test_description(self):
        d = fritzprobe.parse_description(DESC)
        self.assertTrue(fritzprobe.is_fritzbox(d))
        self.assertEqual(d["model"], "FRITZ!Box 6690 Cable")
        self.assertEqual(d["version"], "275.08.22")
        self.assertEqual(d["services"][fritzprobe.SVC_WANIP], "/upnp/control/wanipconnection1")
        self.assertIn("urn:dslforum-org:service:WLANConfiguration:1", d["services"])

    def test_rejects_dtd(self):
        with self.assertRaises(fritzprobe.FritzError):
            fritzprobe.parse_description('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><root/>')

    def test_event_log_formats(self):
        new = fritzprobe.parse_event_log({"data": {"log": [
            {"date": "30.07.26", "time": "12:00:01", "msg": "Text", "id": 504, "group": "sys"}]}})
        old = fritzprobe.parse_event_log([["30.07.26", "12:00:01", "Text", "504", 1, "/help"]])
        for rows in (new, old):
            self.assertEqual(rows[0]["event_id"], 504)
            self.assertEqual(rows[0]["timestamp"].tzinfo, timezone.utc)
            self.assertEqual(rows[0]["timestamp"].hour, 10)       # Sommerzeit Berlin = UTC+2
        self.assertEqual(new[0]["group"], "sys")
        self.assertIsNone(old[0]["group"])                        # Zahl statt Name: unbrauchbar

    def test_device_log(self):
        rows = fritzprobe.parse_device_log("30.01.26 08:00:00 Internetverbindung getrennt.\nMüll\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["timestamp"].hour, 7)            # Winterzeit = UTC+1

    def test_hosts(self):
        hosts = fritzprobe.parse_hosts(HOSTS)
        self.assertEqual([h["name"] for h in hosts], ["pc-buero", "drucker"])
        self.assertTrue(hosts[0]["active"])
        self.assertEqual(hosts[0]["mac"], "aa:bb:cc:dd:ee:01")

    def test_evaluate(self):
        self.assertEqual(fritzprobe.evaluate({"wan": {"link_status": "Up", "connection_status": "Connected"}})[0], "ok")
        lvl, probs = fritzprobe.evaluate({"wan": {"link_status": "Up", "connection_status": "Disconnected"}})
        self.assertEqual(lvl, "critical")
        self.assertIn("getrennt", probs[0]["text"])
        self.assertEqual(fritzprobe.evaluate({"wan": {"link_status": "Down"}})[0], "critical")
        self.assertEqual(fritzprobe.evaluate({"update": {"available": True, "version": "8.25"}})[0], "warning")

    def test_candidates(self):
        class A:
            inventory = {"local_ip": "10.1.2.33"}
            ip_address = "10.1.2.33"
        self.assertEqual(fritzprobe.candidate_hosts(A()), ["fritz.box", "10.1.2.1", "192.168.178.1"])
        self.assertEqual(fritzprobe.candidate_hosts(None), ["fritz.box", "192.168.178.1"])

    def test_classify_still_works_for_probe_entries(self):
        self.assertEqual(fritzbox.classify(503, "sys", "x"), ("warning", "fritzbox-auth"))


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_not_connected(self):
        with self.assertRaises(fritzprobe.FritzError) as cm:
            async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT):
                pass
        self.assertIn("nicht verbunden", str(cm.exception))

    async def test_state_logs_and_actions_over_agent(self):
        boxsim = FakeBox()
        agent = FakeAgent(handler=boxsim, agent_id=AGENT).start()
        try:
            found = await fritzprobe.probe("fritz.box", via_agent=AGENT)
            self.assertEqual(found["model"], "FRITZ!Box 6690 Cable")
            async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as box:
                await fritzprobe.connect_box(box)
                st = await fritzprobe.read_state(box)
                log = await box.event_log()
                tr_log = await box.device_log()
                await box.reboot()
                await box.wake("AA:BB:CC:DD:EE:02")
            self.assertEqual(st["system"]["serial"], "ABC123")
            self.assertEqual(st["wan"]["connection_status"], "Connected")
            self.assertEqual(st["wan"]["external_ip"], "203.0.113.7")
            self.assertEqual(st["wan"]["max_down_bps"], 1000000000)
            self.assertEqual(st["wlan"][0]["clients"], 3)
            self.assertEqual(st["hosts_active"], 1)
            self.assertTrue(st["update"]["available"])
            self.assertEqual(fritzprobe.evaluate(st)[0], "warning")
            self.assertEqual([e["event_id"] for e in log], [503, 30005])
            self.assertEqual(tr_log[0]["message"], "Anmeldung erfolgreich.")
            self.assertIn("Reboot", boxsim.calls)
            # Alles lief über den Agent, nichts direkt
            self.assertTrue(all("fritz.box" in i["url"] for i in agent.seen))
        finally:
            await agent.stop()

    async def test_wrong_password(self):
        agent = FakeAgent(handler=FakeBox(password="anders"), agent_id=AGENT).start()
        try:
            with self.assertRaises(fritzprobe.FritzAuthError):
                async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as box:
                    await fritzprobe.connect_box(box)
            with self.assertRaises(fritzprobe.FritzAuthError):
                async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as box:
                    await box.login()
        finally:
            await agent.stop()

    async def test_username_from_box(self):
        agent = FakeAgent(handler=FakeBox(), agent_id=AGENT).start()
        try:
            async with fritzprobe.FritzBox("fritz.box", "", PASSWORD, via_agent=AGENT) as box:
                await fritzprobe.connect_box(box)
                self.assertEqual(box.username, USER)
        finally:
            await agent.stop()

    async def test_not_authorized_shows_code_and_box(self):
        box = FakeBox()
        orig = box.__call__

        def deny(method, url, headers, body):
            if urlparse(url).path == "/upnp/control/deviceinfo" and headers.get("authorization", "").startswith(
                    "Digest") and _digest_ok(method, headers["authorization"], PASSWORD):
                return _resp(500, '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                                  '<s:Fault><detail><UPnPError><errorCode>606</errorCode>'
                                  '<errorDescription>Action Not Authorized</errorDescription></UPnPError>'
                                  '</detail></s:Fault></s:Body></s:Envelope>')
            return orig(method, url, headers, body)

        agent = FakeAgent(handler=deny, agent_id=AGENT).start()
        try:
            with self.assertRaises(fritzprobe.FritzAuthError) as cm:
                async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as b:
                    await fritzprobe.connect_box(b)
            msg = str(cm.exception)
            self.assertIn("Fehler 606", msg)
            self.assertIn("Action Not Authorized", msg)
            self.assertIn(f"Benutzer „{USER}“", msg)
            self.assertIn("FRITZ!Box 6690 Cable", msg)
            self.assertIn("unter fritz.box", msg)
        finally:
            await agent.stop()


class SoapErrorTest(unittest.TestCase):
    def test_invalid_action_is_no_auth_error(self):
        e = fritzprobe.soap_error("GetInfo", 500, "401", "Invalid Action")
        self.assertNotIsInstance(e, fritzprobe.FritzAuthError)
        self.assertIn("Aktion unbekannt", str(e))
        self.assertIn("Fehler 401", str(e))
        self.assertIn("Invalid Action", str(e))
        self.assertNotIn("Recht", str(e))

    def test_not_authorized_is_auth_error(self):
        e = fritzprobe.soap_error("GetInfo", 500, "606", "Action Not Authorized", "Philipp")
        self.assertIsInstance(e, fritzprobe.FritzAuthError)
        self.assertIn("Fehler 606", str(e))
        self.assertIn("Benutzer „Philipp“", str(e))

    def test_unknown_code_keeps_box_text(self):
        e = fritzprobe.soap_error("Foo", 500, "999", "Something")
        self.assertEqual(str(e), "Foo: [Box: Fehler 999 „Something“]")
        self.assertEqual(str(fritzprobe.soap_error("Foo", 503, "", "")), "Foo: [Box: HTTP 503]")


if __name__ == "__main__":
    unittest.main()
