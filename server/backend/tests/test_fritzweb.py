# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.23.30.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: FRITZ!Box-Einstellungen, TR-064-Katalog,
#               Konfigurationssicherung, Anrufliste und Weboberflaeche im
#               Browser (app/fritzprobe.py, app/fritzweb.py) - ohne Datenbank
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend).

Wie test_fritzprobe: ein nachgebauter Agent beantwortet die Anfragen mit einer
nachgebauten FRITZ!Box - hier mit SCPD, Konfigurationsexport, Anrufliste,
Portfreigaben und ein paar Seiten der Weboberflaeche.
"""

import base64
import time
import unittest
from urllib.parse import parse_qs, urlparse

from app import fritzprobe, fritzweb

from test_fritzprobe import AGENT, PASSWORD, USER, FakeBox, _resp
from test_nas_relay import FakeAgent

SCPD = """<?xml version="1.0"?>
<scpd xmlns="urn:dslforum-org:service-1-0">
 <actionList>
  <action><name>SetSSID</name><argumentList>
   <argument><name>NewSSID</name><direction>in</direction><relatedStateVariable>SSID</relatedStateVariable></argument>
  </argumentList></action>
  <action><name>GetInfo</name><argumentList>
   <argument><name>NewSSID</name><direction>out</direction><relatedStateVariable>SSID</relatedStateVariable></argument>
   <argument><name>NewStandard</name><direction>out</direction><relatedStateVariable>Standard</relatedStateVariable></argument>
  </argumentList></action>
  <action><name>X_AVM-DE_GetWLANHybridMode</name></action>
 </actionList>
 <serviceStateTable>
  <stateVariable><name>SSID</name><dataType>string</dataType></stateVariable>
  <stateVariable><name>Standard</name><dataType>string</dataType>
   <allowedValueList><allowedValue>n</allowedValue><allowedValue>ac</allowedValue></allowedValueList></stateVariable>
 </serviceStateTable>
</scpd>"""

CALLS = """<?xml version="1.0" encoding="utf-8"?><root><timestamp>1</timestamp>
<Call><Id>12</Id><Type>2</Type><Caller>0301234567</Caller><Called>SIP: 4711</Called><CalledNumber>4711</CalledNumber>
<Name>Max</Name><Device>FRITZ!Fon</Device><Date>07.12.26 09:30</Date><Duration>0:00</Duration></Call>
<Call><Id>11</Id><Type>3</Type><Caller>4711</Caller><Called>0897654321</Called>
<Name></Name><Device>Telefon</Device><Date>06.12.26 18:05</Date><Duration>0:12</Duration></Call>
</root>"""

EXPORT = b"**** FRITZ!Box 6690 Cable CONFIGURATION EXPORT\nPassword=$$$$ABC\n**** END OF EXPORT\n"

PORTS = [
    {"NewRemoteHost": "", "NewExternalPort": "443", "NewProtocol": "TCP", "NewInternalPort": "443",
     "NewInternalClient": "192.168.178.10", "NewEnabled": "1", "NewPortMappingDescription": "Web",
     "NewLeaseDuration": "0"},
]


def _soap_ok(action, out):
    args = "".join(f"<{k}>{v}</{k}>" for k, v in out.items())
    return _resp(200, '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                      f'<u:{action}Response xmlns:u="x">{args}</u:{action}Response></s:Body></s:Envelope>')


def _soap_fault(code, text):
    return _resp(500, '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                      f'<s:Fault><detail><UPnPError><errorCode>{code}</errorCode>'
                      f'<errorDescription>{text}</errorDescription></UPnPError></detail></s:Fault></s:Body></s:Envelope>')


class MoreBox(FakeBox):
    """FakeBox mit SCPD, Export, Anrufliste, Portfreigaben und Webseiten."""

    def __init__(self, export_host_reachable=True):
        super().__init__()
        self.export_host_reachable = export_host_reachable
        self.ports = list(PORTS)
        self.sent = []
        self.web_hits = []
        # Zusaetzliche Bestaetigung (2FA): None = aus, sonst so viele GetState bis "authenticated"
        self.confirm_after = None
        self.confirm_polls = 0

    def __call__(self, method, url, headers, body):
        u = urlparse(url)
        if u.port == 49000 and u.path == "/wlanconfigSCPD.xml":
            return _resp(200, SCPD)
        if u.port == 49000 and u.path == "/tr64desc.xml":
            r = super().__call__(method, url, headers, body)
            raw = base64.b64decode(r["body"]).decode().replace(
                "<controlURL>/upnp/control/wlanconfig1</controlURL>",
                "<controlURL>/upnp/control/wlanconfig1</controlURL><SCPDURL>/wlanconfigSCPD.xml</SCPDURL>")
            return _resp(200, raw)
        if u.port == 49443 and u.path == "/TMP/fritz.export":
            if u.hostname == "192.168.178.1" and not self.export_host_reachable:
                return {"error": "dial tcp: no route to host", "error_kind": "connect"}
            return {"status": 200, "headers": {"Content-Type": ["application/octet-stream"]},
                    "body": base64.b64encode(EXPORT).decode()}
        if u.port == 49000 and u.path == "/calllist.lua":
            q = parse_qs(u.query)
            self.sent.append(("calllist", q.get("max", [""])[0]))
            return _resp(200, CALLS)
        if u.port == 49000 and u.path.startswith("/upnp/control/") and headers.get("authorization", "").startswith(
                "Digest"):
            action = headers.get("soapaction", "").strip('"').split("#")[-1]
            text = body.decode()
            if action == "GetGenericPortMappingEntry":
                idx = int(text.split("<NewPortMappingIndex>")[1].split("<")[0])
                if idx >= len(self.ports):
                    r = super().__call__(method, url, headers, body)
                    if r["status"] == 401:
                        return r
                    return _soap_fault(713, "SpecifiedArrayIndexInvalid")
            r = super().__call__(method, url, headers, body)
            if r["status"] == 401:
                return r
            self.sent.append((action, text))
            token_ok = "<avm:token" in text and "TOK-1</avm:token>" in text
            if action == "SetConfig" and u.path == "/upnp/control/x_auth":
                if "<NewAction>stop</NewAction>" in text:
                    return _soap_ok(action, {"NewToken": "", "NewState": "stopped", "NewMethods": ""})
                return _soap_ok(action, {"NewToken": "TOK-1", "NewState": "waitingforauth",
                                         "NewMethods": "button,dtmf;*18136"})
            if action == "GetState" and u.path == "/upnp/control/x_auth":
                self.confirm_polls += 1
                done = token_ok and self.confirm_after is not None and self.confirm_polls >= self.confirm_after
                return _soap_ok(action, {"NewState": "authenticated" if done else "waitingforauth"})
            if action == "X_AVM-DE_GetConfigFile" and self.confirm_after is not None and not token_ok:
                return _soap_fault(866, "second factor authentication required")
            if action == "X_AVM-DE_GetConfigFile":
                return _soap_ok(action, {"NewX_AVM-DE_ConfigFileUrl": "https://192.168.178.1:49443/TMP/fritz.export"})
            if action == "GetCallList":
                return _soap_ok(action, {"NewCallListURL": "http://192.168.178.1:49000/calllist.lua?sid=1234"})
            if action == "GetGenericPortMappingEntry":
                return _soap_ok(action, self.ports[idx])
            if action in ("AddPortMapping", "DeletePortMapping", "SetSSID", "SetEnable"):
                return _soap_ok(action, {})
            return r
        if u.port in (None, 80) and u.path not in ("/login_sid.lua", "/data.lua"):
            self.web_hits.append((method, u.path, u.query, headers.get("cookie", "")))
            if u.path == "/":
                return _resp(200, '<html><head><title>x</title></head><body><a href="/home.lua">Home</a>'
                                  '<script src="/js/app.js"></script></body></html>', "text/html; charset=utf-8",
                             {"Set-Cookie": ["avm=1; Path=/"]})
            if u.path == "/js/app.js":
                return _resp(200, 'location.href="/logout.lua";var s="a/b".replace("/","");',
                             "application/javascript")
            if u.path == "/go":
                return _resp(303, "", "text/plain", {"Location": ["http://192.168.178.1/index.lua?x=1"]})
        return super().__call__(method, url, headers, body)


class ParserTests(unittest.TestCase):
    def test_scpd(self):
        p = fritzprobe.parse_scpd(SCPD)
        names = [a["name"] for a in p["actions"]]
        self.assertEqual(names[0], "GetInfo")                     # Lesen zuerst
        self.assertIn("SetSSID", names)
        info = next(a for a in p["actions"] if a["name"] == "GetInfo")
        self.assertEqual([a["name"] for a in info["out"]], ["NewSSID", "NewStandard"])
        self.assertEqual(info["out"][1]["allowed"], ["n", "ac"])
        setter = next(a for a in p["actions"] if a["name"] == "SetSSID")
        self.assertFalse(setter["readonly"])
        self.assertEqual(setter["in"][0]["name"], "NewSSID")

    def test_readonly(self):
        self.assertTrue(fritzprobe.is_readonly("GetInfo"))
        self.assertTrue(fritzprobe.is_readonly("X_AVM-DE_GetWLANHybridMode"))
        self.assertFalse(fritzprobe.is_readonly("X_AVM-DE_SetWLANHybridMode"))
        self.assertTrue(fritzprobe.is_readonly("X_AVM-DE_DialGetConfig"))
        self.assertFalse(fritzprobe.is_readonly("Reboot"))
        self.assertFalse(fritzprobe.is_readonly("ForceTermination"))

    def test_call_list(self):
        c = fritzprobe.parse_call_list(CALLS)
        self.assertEqual(c[0]["type_label"], "verpasst")
        self.assertEqual(c[0]["number"], "0301234567")
        self.assertEqual(c[0]["own_number"], "4711")
        self.assertEqual(c[0]["timestamp"], "2026-12-07T08:30:00Z")   # Winterzeit
        self.assertEqual(c[1]["type_label"], "ausgehend")
        self.assertEqual(c[1]["number"], "0897654321")

    def test_rewrite_html_css_js(self):
        p = "/api/fritzbox/web/KEY/"
        html = fritzweb.rewrite_text('<a href="/home.lua">x</a><img src=\'/css/a.png\'><a href="//cdn.x/y">'
                                     '<a href="https://avm.de/">', "html", p)
        self.assertIn('href="/api/fritzbox/web/KEY/home.lua"', html)
        self.assertIn("src='/api/fritzbox/web/KEY/css/a.png'", html)
        self.assertIn('href="//cdn.x/y"', html)
        self.assertIn('href="https://avm.de/"', html)
        css = fritzweb.rewrite_text("a{background:url(/css/x.png)} b{background:url('/y.svg')}", "css", p)
        self.assertEqual(css, "a{background:url(/api/fritzbox/web/KEY/css/x.png)} "
                              "b{background:url('/api/fritzbox/web/KEY/y.svg')}")
        js = fritzweb.rewrite_text('top.location.href="/logout.lua";location.replace("/x");s.replace("/","")',
                                   "js", p)
        self.assertIn('top.location.href="/api/fritzbox/web/KEY/logout.lua"', js)
        self.assertIn('location.replace("/api/fritzbox/web/KEY/x")', js)
        self.assertIn('s.replace("/","")', js)                     # gewoehnliches replace bleibt
        # Nicht doppelt
        again = fritzweb.rewrite_text(html, "html", p)
        self.assertEqual(again, html)

    def test_rewrite_body_injects_shim(self):
        out = fritzweb.rewrite_body(b"<html><head><meta charset=utf-8></head><body>\xc3\xa4</body></html>",
                                    "text/html; charset=utf-8", "/api/fritzbox/web/K/")
        self.assertIn(b'<head><script src="/api/fritzbox/web/K/__rimperio/shim.js"></script>', out)
        self.assertIn(b"\xc3\xa4", out)                               # UTF-8 unberuehrt
        self.assertEqual(fritzweb.rewrite_body(b"\x89PNG", "image/png", "/x/"), b"\x89PNG")


class BoxTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.boxsim = MoreBox()
        self.agent = FakeAgent(handler=self.boxsim, agent_id=AGENT).start()

    async def asyncTearDown(self):
        await self.agent.stop()
        for k in list(fritzweb._sessions):
            await fritzweb.close(k)
        fritzweb.clear_cache()

    async def _box(self):
        box = fritzprobe.FritzBox("192.168.178.1", USER, PASSWORD, via_agent=AGENT)
        await box.__aenter__()
        await box.describe()
        return box

    async def test_catalog(self):
        box = await self._box()
        try:
            cat = await box.catalog()
        finally:
            await box.__aexit__(None, None, None)
        wl = next(s for s in cat if s["name"] == "WLANConfiguration")
        self.assertIsNone(wl["error"])
        self.assertEqual(wl["control"], "/upnp/control/wlanconfig1")
        self.assertIn("SetSSID", [a["name"] for a in wl["actions"]])
        di = next(s for s in cat if s["name"] == "DeviceInfo")
        self.assertIn("SCPD", di["error"])

    async def test_export(self):
        box = await self._box()
        try:
            data = await box.export_config("s3cret")
        finally:
            await box.__aexit__(None, None, None)
        self.assertEqual(data, EXPORT)
        sent = dict(self.boxsim.sent)
        self.assertIn("<NewX_AVM-DE_Password>s3cret</NewX_AVM-DE_Password>", sent["X_AVM-DE_GetConfigFile"])

    async def test_export_with_confirmation(self):
        self.boxsim.confirm_after = 2
        hints = []

        async def hint(how):
            hints.append(how)

        old = fritzprobe.CONFIRM_POLL
        fritzprobe.CONFIRM_POLL = 0
        try:
            box = await self._box()
            box.on_confirm = hint
            try:
                data = await box.export_config("s3cret")
            finally:
                await box.__aexit__(None, None, None)
        finally:
            fritzprobe.CONFIRM_POLL = old
        self.assertEqual(data, EXPORT)
        self.assertEqual(hints, ["eine Taste an der Box drücken oder an einem Telefon der Box *18136 wählen"])
        actions = [a for a, _ in self.boxsim.sent]
        self.assertEqual(actions, ["X_AVM-DE_GetConfigFile", "SetConfig", "GetState", "GetState",
                                   "X_AVM-DE_GetConfigFile"])
        last = [t for a, t in self.boxsim.sent if a == "X_AVM-DE_GetConfigFile"][-1]
        self.assertIn('<s:Header><avm:token xmlns:avm="avm.de" s:mustUnderstand="1">TOK-1</avm:token></s:Header>',
                      last)

    async def test_export_confirmation_times_out(self):
        self.boxsim.confirm_after = 10 ** 6
        old = fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT
        fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT = 0, 0.05
        try:
            box = await self._box()
            try:
                with self.assertRaises(fritzprobe.FritzAuthError) as ctx:
                    await box.export_config("x")
            finally:
                await box.__aexit__(None, None, None)
        finally:
            fritzprobe.CONFIRM_POLL, fritzprobe.CONFIRM_WAIT = old
        self.assertIn("nicht bestätigt", str(ctx.exception))
        self.assertIn("*18136", str(ctx.exception))
        self.assertIn("<NewAction>stop</NewAction>", [t for a, t in self.boxsim.sent if a == "SetConfig"][-1])

    def test_confirm_hint(self):
        self.assertEqual(fritzprobe.confirm_hint("button"), "eine Taste an der Box drücken")
        self.assertEqual(fritzprobe.confirm_hint("dtmf;*11234"), "an einem Telefon der Box *11234 wählen")
        self.assertEqual(fritzprobe.confirm_hint(""), "an der Box bestätigen")

    async def test_export_falls_back_to_configured_host(self):
        self.boxsim.export_host_reachable = False
        box = fritzprobe.FritzBox("fritz.box", USER, PASSWORD, via_agent=AGENT)
        async with box:
            await box.describe()
            data = await box.export_config("x")
        self.assertEqual(data, EXPORT)
        self.assertTrue(any("fritz.box:49443/TMP/fritz.export" in i["url"] for i in self.agent.seen))

    async def test_calls_ports_wlan(self):
        box = await self._box()
        try:
            calls = await box.call_list(50)
            ports = await box.port_mappings(fritzprobe.SVC_WANIP)
            await box.add_port_mapping(fritzprobe.SVC_WANIP, {"external_port": 8080, "protocol": "TCP",
                                                               "internal_client": "192.168.178.9",
                                                               "internal_port": 80, "description": "Test"})
            await box.delete_port_mapping(fritzprobe.SVC_WANIP, "", 443, "TCP")
            done = await box.set_wlan(1, ssid="Neu", enabled=False)
        finally:
            await box.__aexit__(None, None, None)
        self.assertEqual(len(calls), 2)
        self.assertIn(("calllist", "50"), self.boxsim.sent)
        self.assertEqual(len(ports), 1)
        self.assertEqual(ports[0]["internal_client"], "192.168.178.10")
        self.assertTrue(ports[0]["enabled"])
        sent = dict(self.boxsim.sent)
        self.assertIn("<NewExternalPort>8080</NewExternalPort>", sent["AddPortMapping"])
        self.assertIn("<NewEnabled>1</NewEnabled>", sent["AddPortMapping"])
        self.assertIn("<NewExternalPort>443</NewExternalPort>", sent["DeletePortMapping"])
        self.assertIn("<NewSSID>Neu</NewSSID>", sent["SetSSID"])
        self.assertIn("<NewEnable>0</NewEnable>", sent["SetEnable"])
        self.assertEqual(done, ["Name", "aus"])

    async def _session(self):
        return await fritzweb.open_session(fritz_id=1, fritz_name="Büro", firmware="8.22", host="192.168.178.1",
                                           web_port=80, tr064_port=49000, via_agent_id=AGENT, username=USER,
                                           password=PASSWORD, actor="admin")

    async def test_web_session_flow(self):
        s = await self._session()
        self.assertEqual(s.sid, "abcdef0123456789")
        self.assertEqual(fritzweb.start_path(s), f"{s.prefix}?sid=abcdef0123456789")
        # Code gilt einmal, das Cookie nur mit dem richtigen Wert
        with self.assertRaises(fritzweb.WebError):
            fritzweb.redeem(s.key, "falsch")
        self.assertIs(fritzweb.redeem(s.key, s.code), s)
        with self.assertRaises(fritzweb.WebError):
            fritzweb.redeem(s.key, s.code or "x")
        with self.assertRaises(fritzweb.WebError):
            fritzweb.get(s.key, "anderer-browser")
        self.assertIs(fritzweb.get(s.key, s.bind), s)

        status, hdr, body = await fritzweb.forward(s, "GET", "", "sid=abcdef0123456789", {"accept": "text/html"}, b"")
        self.assertEqual(status, 200)
        self.assertIn(f'href="{s.prefix}home.lua"'.encode(), body)
        self.assertIn(f'{s.prefix}__rimperio/shim.js'.encode(), body)
        self.assertIn("Content-Security-Policy", dict(hdr))
        self.assertEqual(s.jar, {"avm": "1"})

        status, hdr, body = await fritzweb.forward(s, "GET", "js/app.js", "", {"cookie": "rimperio=x"}, b"")
        self.assertIn(f'location.href="{s.prefix}logout.lua"'.encode(), body)
        # Cookie der Box ja, Cookies von RIMPERIO nie
        self.assertEqual(self.boxsim.web_hits[-1][3], "avm=1")
        # zweites Mal aus dem Zwischenspeicher
        hits = len(self.boxsim.web_hits)
        await fritzweb.forward(s, "GET", "js/app.js", "", {}, b"")
        self.assertEqual(len(self.boxsim.web_hits), hits)

        status, hdr, _ = await fritzweb.forward(s, "GET", "go", "", {}, b"")
        self.assertEqual(status, 303)
        self.assertEqual(dict(hdr)["location"], f"{s.prefix}index.lua?x=1")

        self.assertEqual(len(fritzweb.active(1)), 1)
        self.assertEqual(await fritzweb.close_for(1), 1)
        with self.assertRaises(fritzweb.WebError):
            fritzweb.get(s.key, s.bind)

    async def test_web_session_expires(self):
        s = await self._session()
        s.last = time.time() - fritzweb.IDLE_SECONDS - 1
        with self.assertRaises(fritzweb.WebError):
            fritzweb.get(s.key, s.bind)
        await fritzweb.cleanup()
        self.assertNotIn(s.key, fritzweb._sessions)


class RouteTests(unittest.IsolatedAsyncioTestCase):
    """Die Wege unter /api/fritzbox/web/… im echten FastAPI (ohne Datenbank)."""

    async def asyncSetUp(self):
        import httpx
        from app import main
        self.boxsim = MoreBox()
        self.agent = FakeAgent(handler=self.boxsim, agent_id=AGENT).start()
        self.s = await fritzweb.open_session(fritz_id=2, fritz_name="Büro", firmware="8.22", host="192.168.178.1",
                                            web_port=80, tr064_port=49000, via_agent_id=AGENT, username=USER,
                                            password=PASSWORD, actor="admin")
        # Die Box-Oberflaeche laeuft auf eigenem Port: Caddy kennzeichnet ihre
        # Anfragen mit X-Rimperio-Listener: fritzweb (app/fritzweb_site.py).
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://rimperio.test:8444",
                                        headers={"x-forwarded-proto": "https", "x-rimperio-listener": "fritzweb"})
        self.main_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://rimperio.test",
                                             headers={"x-forwarded-proto": "https", "x-rimperio-listener": "main"})

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.main_client.aclose()
        await fritzweb.close_for(2)
        fritzweb.clear_cache()
        await self.agent.stop()

    async def test_start_cookie_and_proxy(self):
        s = self.s
        r = await self.client.get(f"{s.prefix}?sid={s.sid}")
        self.assertEqual(r.status_code, 403)                       # ohne Cookie wertlos
        r = await self.client.get(f"{s.prefix}__rimperio/start", params={"code": s.code})
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'data-start="{s.prefix}?sid={s.sid}"', r.text)
        cookie = r.headers["set-cookie"]
        self.assertIn(f"Path={s.prefix}", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Secure", cookie)
        r = await self.client.get(f"{s.prefix}__rimperio/start", params={"code": s.code or "x"})
        self.assertEqual(r.status_code, 403)                       # Code nur einmal

        sw = await self.client.get(f"{s.prefix}__rimperio/sw.js")
        self.assertEqual(sw.headers["service-worker-allowed"], s.prefix)
        self.assertIn("connect-src 'self'", sw.headers["content-security-policy"])

        page = await self.client.get(f"{s.prefix}", params={"sid": s.sid})
        self.assertEqual(page.status_code, 200)
        self.assertIn(f'href="{s.prefix}home.lua"', page.text)
        self.assertEqual(page.headers["x-frame-options"], "SAMEORIGIN")
        self.assertIn("connect-src 'self'", page.headers["content-security-policy"])
        self.assertEqual(page.headers["referrer-policy"], "same-origin")

        r = await self.client.get(f"{s.prefix}go")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], f"{s.prefix}index.lua?x=1")

        r = await self.client.post(f"{s.prefix}__rimperio/close")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((await self.client.get(f"{s.prefix}")).status_code, 403)

    async def test_other_api_keeps_deny(self):
        r = await self.client.get("/api/fritzbox/web/unbekannt/x")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.headers["x-frame-options"], "SAMEORIGIN")
        r = await self.main_client.get("/api/health")
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")

    async def test_box_pages_never_on_rimperio_address(self):
        """Unter der Adresse von RIMPERIO liefert das Backend keine Box-Seite aus -
        auch nicht mit gueltigem Code. Sonst kaemen deren Skripte an die
        Anmeldung von RIMPERIO im Browser."""
        s = self.s
        for client in (self.main_client,):
            r = await client.get(f"{s.prefix}__rimperio/start", params={"code": s.code})
            self.assertEqual(r.status_code, 404)
            self.assertNotIn("set-cookie", r.headers)
            r = await client.get(f"{s.prefix}", params={"sid": s.sid})
            self.assertEqual(r.status_code, 404)
        # Ohne Kennzeichnung (alte Caddy-Konfiguration) ebenso
        import httpx
        from app import main
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app),
                                     base_url="https://rimperio.test") as bare:
            r = await bare.get(f"{s.prefix}__rimperio/start", params={"code": s.code})
            self.assertEqual(r.status_code, 404)
        # Der Code ist dabei nicht verbraucht worden
        r = await self.client.get(f"{s.prefix}__rimperio/start", params={"code": s.code})
        self.assertEqual(r.status_code, 200)

    async def test_own_port_serves_nothing_else(self):
        for path in ("/api/health", "/api/auth/me", "/", "/api/fritzbox"):
            r = await self.client.get(path)
            self.assertEqual(r.status_code, 404, path)


if __name__ == "__main__":
    unittest.main()
