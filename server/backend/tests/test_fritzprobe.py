# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.11.18.11.09
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: FRITZ!Box ueber einen Agent als Sonde
#               (app/fritzprobe.py) - ohne Datenbank, ohne Netz; Sicherung mit
#               zusaetzlicher Bestaetigung per Einmalkennwort (TOTP)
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


SEED = "JBSWY3DPEHPK3PXP"
EXPORT = b"**** FRITZ!Box CONFIGURATION EXPORT\nPassword=$$$$abc\n"
FAULT_866 = ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
             '<s:Fault><detail><UPnPError><errorCode>866</errorCode>'
             '<errorDescription>second factor authentication required</errorDescription></UPnPError>'
             '</detail></s:Fault></s:Body></s:Envelope>')


class TwoFactorBox(FakeBox):
    """Box, die die Sicherung nur nach einer Bestaetigung per Einmalkennwort herausgibt."""

    def __init__(self, configured: bool = True, button: bool = False, bind_action: bool = False):
        super().__init__()
        self.configured = configured
        self.button = button            # Bestaetigung an der Box (X_AVM-DE_Auth): Taste wird gedrueckt
        # Box, die die Bestaetigung nur fuer eine vorher angeforderte Aktion annimmt
        self.bind_action = bind_action
        self.pending = False
        self.confirmed = False
        self.codes = []
        self.export_form = {}

    def __call__(self, method, url, headers, body):
        import pyotp
        u = urlparse(url)
        authed = _digest_ok(method, headers.get("authorization", ""), PASSWORD)
        soap_ok = ('<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                   '<u:{a}Response xmlns:u="x">{args}</u:{a}Response></s:Body></s:Envelope>')
        if u.path == "/upnp/control/x_auth" and authed:
            action = headers.get("soapaction", "").strip('"').split("#")[-1]
            self.calls.append(action)
            state = "authenticated" if self.button and action == "GetState" else "waitingforauth"
            if action == "SetConfig" and b"<NewAction>stop</NewAction>" in body:
                state = "stopped"
            args = (f"<NewToken>T-1</NewToken><NewState>{state}</NewState><NewMethods>button</NewMethods>"
                    if action == "SetConfig" else f"<NewState>{state}</NewState>")
            return _resp(200, soap_ok.format(a=action, args=args))
        if u.path == "/upnp/control/deviceconfig" and "GetConfigFile" in headers.get("soapaction", "") and authed:
            self.calls.append("X_AVM-DE_GetConfigFile")
            if self.button and b"<avm:token" in body:
                url = "http://fritz.box:49000/x.export"
                return _resp(200, soap_ok.format(a="X_AVM-DE_GetConfigFile",
                                                 args=f"<NewX_AVM-DE_ConfigFileUrl>{url}</NewX_AVM-DE_ConfigFileUrl>"))
            return _resp(500, FAULT_866)
        if u.path == "/x.export":
            return {"status": 200, "headers": {"Content-Type": ["application/octet-stream"]},
                    "body": base64.b64encode(EXPORT).decode()}
        if u.path == "/twofactor.lua":
            f = {k: v[0] for k, v in parse_qs(body.decode(), keep_blank_values=True).items()}
            if f.get("sid") != "abcdef0123456789":
                return _resp(403, "")
            if "tfa_googleauth_info" in f:
                return _resp(200, json.dumps({"googleauth": {"deviceName": "Vaultwarden", "isConfigured": self.configured,
                                                             "isAvailable": self.configured}}), "application/json")
            if "tfa_googleauth" in f:
                self.codes.append(f["tfa_googleauth"])
                ok = f["tfa_googleauth"] == pyotp.TOTP(SEED).now()
                if ok and (not self.bind_action or self.pending):
                    self.confirmed = True
                return _resp(200, json.dumps({"err": 0 if ok else 1}), "application/json")
            if "tfa_active" in f:
                # Wie FRITZ!OS: nach der Bestaetigung ist der Vorgang abgeschlossen (done) und
                # laeuft nicht mehr (active: false) - das ist KEINE Ablehnung.
                return _resp(200, json.dumps({"done": self.confirmed, "active": not self.confirmed}),
                             "application/json")
            return _resp(200, json.dumps({"methods": "button,googleauth"}), "application/json")
        if u.path == "/cgi-bin/firmwarecfg":
            ctype = headers.get("content-type", "")
            boundary = ctype.split("boundary=")[-1].encode()
            form = {}
            for part in body.split(b"--" + boundary):
                m = re.search(rb'name="([^"]+)"\r\n\r\n(.*)\r\n$', part, re.S)
                if m:
                    form[m.group(1).decode()] = m.group(2).decode()
            self.export_form = form
            if form.get("sid") == "abcdef0123456789" and "ConfigExport" in form and self.confirmed:
                self.confirmed = False
                return {"status": 200, "headers": {"Content-Type": ["application/octet-stream"]},
                        "body": base64.b64encode(EXPORT).decode()}
            self.pending = True
            return _resp(200, "<html><head><title>FRITZ!Box</title></head><body>Bitte bestätigen sid=abcdef0123456789"
                              "</body></html>", "text/html")
        return super().__call__(method, url, headers, body)


class SecondFactorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.slept = []

        async def no_sleep(sec):
            self.slept.append(sec)

        self._orig = fritzprobe._sleep, fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT
        fritzprobe._sleep = no_sleep
        fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT = 0, 0.05

    async def asyncTearDown(self):
        fritzprobe._sleep, fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT = self._orig

    def test_error_class_and_code(self):
        e = fritzprobe.soap_error("X_AVM-DE_GetConfigFile", 500, "866", "second factor authentication required",
                                  "Philipp")
        self.assertIsInstance(e, fritzprobe.FritzSecondFactor)
        self.assertIsInstance(e, fritzprobe.FritzAuthError)
        self.assertEqual(e.code, "866")
        self.assertEqual(fritzprobe.soap_error("x", 500, "867", "").code, "867")

    async def _export(self, boxsim, totp, on_confirm=None):
        agent = FakeAgent(handler=boxsim, agent_id=AGENT).start()
        try:
            async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as box:
                await box.describe()
                box.on_confirm = on_confirm
                self.box = box
                return await fritzprobe.export_with_box(box, "sicher!", totp)
        finally:
            await agent.stop()

    async def test_export_with_totp_over_web(self):
        boxsim = TwoFactorBox()
        data, way = await self._export(boxsim, SEED)
        self.assertEqual(data, EXPORT)
        self.assertIn("Einmalkennwort", way)
        self.assertIn("X_AVM-DE_GetConfigFile", boxsim.calls)
        self.assertNotIn("SetConfig", boxsim.calls)       # mit TOTP: kein Warten auf die Taste
        self.assertEqual(boxsim.export_form.get("ImportExportPassword"), "sicher!")
        self.assertEqual(len(boxsim.codes), 1)

    async def test_done_and_inactive_is_not_a_rejection(self):
        # 0.21.3: "active: false" nach angenommenem Code galt als Ablehnung -> Taste -> Sperre 867
        boxsim = TwoFactorBox(button=True)
        hints = []

        async def told(how):
            hints.append(how)

        data, way = await self._export(boxsim, SEED, told)
        self.assertEqual(data, EXPORT)
        self.assertIn("Weboberfläche + Einmalkennwort", way)
        self.assertEqual(hints, [])                       # niemand musste an die Box
        self.assertNotIn("SetConfig", boxsim.calls)

    async def test_export_with_otpauth_uri(self):
        data, _ = await self._export(TwoFactorBox(), f"otpauth://totp/FRITZ!Box:{USER}?secret={SEED}&issuer=FRITZ")
        self.assertEqual(data, EXPORT)

    async def test_without_totp_says_what_to_do(self):
        boxsim = TwoFactorBox()
        with self.assertRaises(fritzprobe.FritzAuthError) as cm:
            await self._export(boxsim, "")
        msg = str(cm.exception)
        self.assertIn("nicht bestätigt", msg)           # Weg ueber die Taste (0.19.1) lief und lief ab
        self.assertIn("Bestätigung per App", msg)
        self.assertIn("Vaultwarden", msg)
        self.assertIn("SetConfig", boxsim.calls)

    async def test_without_totp_button_still_works(self):
        hints = []

        async def told(how):
            hints.append(how)

        data, way = await self._export(TwoFactorBox(button=True), "", told)
        self.assertEqual(data, EXPORT)
        self.assertEqual(way, "TR-064")
        self.assertEqual(hints, ["eine Taste an der Box drücken"])

    async def test_wrong_totp_never_asks_for_the_button(self):
        # Mit TOTP kein Tastendruck: sofort eine Fehlermeldung (vorher: zwei Minuten "Bitte bestaetigen")
        hints = []
        boxsim = TwoFactorBox(button=True)

        async def told(how):
            hints.append(how)

        with self.assertRaises(fritzprobe.FritzSecondFactor) as cm:
            await self._export(boxsim, "GEZDGNBVGY3TQOJQ", told)
        self.assertEqual(hints, [])
        self.assertNotIn("SetConfig", boxsim.calls)
        self.assertIn("abgelehnt", str(cm.exception))
        self.assertIn("Antworten der Box", str(cm.exception))
        self.assertIn('tfa_googleauth → {"err":1}', str(cm.exception))

    async def test_box_that_binds_confirmation_to_the_action(self):
        # Weg 2: erst Sicherung anfordern, dann bestaetigen, dann erneut anfordern
        boxsim = TwoFactorBox(bind_action=True)
        data, way = await self._export(boxsim, SEED)
        self.assertEqual(data, EXPORT)
        self.assertIn("Aktion zuerst", way)
        self.assertNotIn("SetConfig", boxsim.calls)

    async def test_no_file_despite_confirmation_names_box_answers(self):
        class Never(TwoFactorBox):
            def __call__(self, method, url, headers, body):
                if urlparse(url).path == "/cgi-bin/firmwarecfg":
                    return _resp(200, "<html><title>Anmeldung</title>sid=abcdef0123456789</html>", "text/html")
                return super().__call__(method, url, headers, body)

        with self.assertRaises(fritzprobe.FritzSecondFactor) as cm:
            await self._export(Never(), SEED)
        msg = str(cm.exception)
        self.assertIn("liefert die Sicherung trotzdem nicht", msg)
        self.assertIn("firmwarecfg → keine Sicherung", msg)
        self.assertIn("Anmeldung", msg)
        self.assertNotIn("abcdef0123456789", msg)              # keine SID in der Meldung

    async def test_without_totp_error_names_the_reason(self):
        agent = FakeAgent(handler=TwoFactorBox(), agent_id=AGENT).start()
        try:
            async with fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT) as box:
                await box.describe()
                box.confirm_note = "Im Zugang ist kein TOTP hinterlegt."
                with self.assertRaises(fritzprobe.FritzAuthError) as cm:
                    await fritzprobe.export_with_box(box, "sicher!", "")
        finally:
            await agent.stop()
        self.assertIn("kein TOTP hinterlegt", str(cm.exception))

    async def test_wrong_totp_is_rejected(self):
        with self.assertRaises(fritzprobe.FritzSecondFactor) as cm:
            await self._export(TwoFactorBox(), "GEZDGNBVGY3TQOJQ")
        self.assertIn("abgelehnt", str(cm.exception))
        # kurz nach tfa_start, dann einmal aufs naechste Zeitfenster gewartet
        self.assertEqual(len([x for x in self.slept if x >= 1]), 1)

    async def test_app_not_set_up_for_user(self):
        with self.assertRaises(fritzprobe.FritzSecondFactor) as cm:
            await self._export(TwoFactorBox(configured=False), SEED)
        self.assertIn("keine Bestätigung per App eingerichtet", str(cm.exception))

    async def test_unreadable_seed(self):
        with self.assertRaises(fritzprobe.FritzSecondFactor) as cm:
            await self._export(TwoFactorBox(), "kein base32!")
        self.assertIn("TOTP-Schlüssel nicht lesbar", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
