# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: VMware vCenter/ESXi in der Hypervisor-
#               Überwachung (app/hvvmw.py, app/hypervisor.py) - SOAP-Lesen,
#               Abfrage gegen ein nachgebautes vCenter, Auswertung, Alarme
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import re
import types
import unittest
from datetime import datetime
from unittest import mock

import httpx
import xml.etree.ElementTree as ET

from app import hvvmw, hypervisor as hv, main  # noqa: F401 (main: Modelle/Router laden)
from app.models import HvState

NOW = datetime(2026, 12, 17, 12, 0, 0)
ST = hv.clean_settings({})
XSI = 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'


def envelope(method: str, inner: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope '
            'xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" ' + XSI + '><soapenv:Body>'
            f'<{method}Response xmlns="urn:vim25">{inner}</{method}Response></soapenv:Body></soapenv:Envelope>')


def fault(name: str, text: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope '
            'xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" ' + XSI + '><soapenv:Body><soapenv:Fault>'
            f'<faultcode>ServerFaultCode</faultcode><faultstring>{text}</faultstring><detail>'
            f'<{name}Fault xmlns="urn:vim25" xsi:type="{name}"></{name}Fault></detail></soapenv:Fault>'
            '</soapenv:Body></soapenv:Envelope>')


SERVICE = """<returnval><rootFolder type="Folder">group-d1</rootFolder>
<propertyCollector type="PropertyCollector">propertyCollector</propertyCollector>
<viewManager type="ViewManager">ViewManager</viewManager>
<about><name>VMware vCenter Server</name><fullName>VMware vCenter Server 8.0.2 build-22385739</fullName>
<version>8.0.2</version><build>22385739</build><apiType>VirtualCenter</apiType><apiVersion>8.0.2.0</apiVersion>
<instanceUuid>abc</instanceUuid></about>
<sessionManager type="SessionManager">SessionManager</sessionManager>
<perfManager type="PerformanceManager">PerfMgr</perfManager>
<eventManager type="EventManager">EventManager</eventManager>
<licenseManager type="LicenseManager">LicenseManager</licenseManager></returnval>"""


def prop(name, val, xtype=""):
    t = f' xsi:type="{xtype}"' if xtype else ""
    return f"<propSet><name>{name}</name><val{t}>{val}</val></propSet>"


HOST1 = ("<objects><obj type=\"HostSystem\">host-1</obj>" + prop("name", "esx1", "xsd:string")
         + prop("runtime", "<connectionState>connected</connectionState><powerState>poweredOn</powerState>"
                "<inMaintenanceMode>false</inMaintenanceMode><bootTime>2026-12-01T08:00:00.123456Z</bootTime>"
                "<healthSystemRuntime><systemHealthInfo>"
                "<numericSensorInfo><name>Fan 1</name><healthState><label>Red</label><key>red</key></healthState>"
                "<currentReading>0</currentReading><unitModifier>0</unitModifier><baseUnits>RPM</baseUnits>"
                "<sensorType>fan</sensorType></numericSensorInfo>"
                "<numericSensorInfo><name>CPU Temp</name><healthState><label>Green</label><key>green</key>"
                "</healthState><currentReading>4500</currentReading><unitModifier>-2</unitModifier>"
                "<sensorType>temperature</sensorType></numericSensorInfo>"
                "</systemHealthInfo><hardwareStatusInfo><memoryStatusInfo><name>DIMM A1</name>"
                "<status><label>Yellow</label><key>yellow</key></status></memoryStatusInfo></hardwareStatusInfo>"
                "</healthSystemRuntime>", "HostRuntimeInfo")
         + prop("summary", "<hardware><vendor>Dell Inc.</vendor><model>PowerEdge R650</model>"
                "<memorySize>137438953472</memorySize><cpuModel>Xeon</cpuModel><cpuMhz>2000</cpuMhz>"
                "<numCpuPkgs>2</numCpuPkgs><numCpuCores>32</numCpuCores><numCpuThreads>64</numCpuThreads></hardware>"
                "<quickStats><overallCpuUsage>16000</overallCpuUsage><overallMemoryUsage>65536</overallMemoryUsage>"
                "<uptime>3600</uptime></quickStats><config><product><fullName>VMware ESXi 8.0.2</fullName>"
                "<build>22380479</build></product></config>", "HostListSummary")
         + prop("overallStatus", "red", "ManagedEntityStatus")
         + prop("configIssue", "<HostConfigIssue xsi:type=\"Event\"><fullFormattedMessage>SSH ist eingeschaltet"
                "</fullFormattedMessage></HostConfigIssue>", "ArrayOfEvent")
         + "</objects>")
HOST2 = ("<objects><obj type=\"HostSystem\">host-2</obj>" + prop("name", "esx2", "xsd:string")
         + prop("runtime", "<connectionState>notResponding</connectionState><powerState>unknown</powerState>"
                "<inMaintenanceMode>false</inMaintenanceMode>", "HostRuntimeInfo")
         + prop("summary", "<hardware><memorySize>1</memorySize><cpuMhz>2000</cpuMhz><numCpuCores>8</numCpuCores>"
                "</hardware>", "HostListSummary") + "</objects>")
VM1 = ("<objects><obj type=\"VirtualMachine\">vm-10</obj>" + prop("name", "web01", "xsd:string")
       + prop("summary", "<config><memorySizeMB>8192</memorySizeMB><numCpu>4</numCpu><template>false</template>"
              "<guestFullName>Debian 12</guestFullName></config><quickStats><overallCpuUsage>2000</overallCpuUsage>"
              "<guestMemoryUsage>1024</guestMemoryUsage><hostMemoryUsage>4096</hostMemoryUsage>"
              "<uptimeSeconds>7200</uptimeSeconds></quickStats><storage><committed>1000</committed>"
              "<uncommitted>500</uncommitted></storage><overallStatus>green</overallStatus>", "VirtualMachineSummary")
       + prop("runtime", "<host type=\"HostSystem\">host-1</host><powerState>poweredOn</powerState>"
              "<connectionState>connected</connectionState><consolidationNeeded>true</consolidationNeeded>"
              "<dasVmProtection><dasProtected>true</dasProtected></dasVmProtection>", "VirtualMachineRuntimeInfo")
       + prop("guest", "<toolsRunningStatus>guestToolsRunning</toolsRunningStatus>"
              "<toolsVersionStatus2>guestToolsCurrent</toolsVersionStatus2><ipAddress>10.0.0.5</ipAddress>"
              "<hostName>web01</hostName><net><network>LAN</network><macAddress>00:50:56:aa:bb:cc</macAddress>"
              "<ipAddress>10.0.0.5</ipAddress><ipAddress>fe80::1</ipAddress><connected>true</connected></net>"
              "<disk><diskPath>/</diskPath><capacity>100</capacity><freeSpace>40</freeSpace></disk>"
              "<disk><diskPath>/var</diskPath><capacity>50</capacity><freeSpace>10</freeSpace></disk>", "GuestInfo")
       + prop("guestHeartbeatStatus", "red", "ManagedEntityStatus")
       + prop("snapshot", "<currentSnapshot type=\"VirtualMachineSnapshot\">snapshot-2</currentSnapshot>"
              "<rootSnapshotList><name>vor Update</name><createTime>2026-11-01T10:00:00Z</createTime>"
              "<state>poweredOff</state><childSnapshotList><name>danach</name>"
              "<createTime>2026-11-02T10:00:00Z</createTime><state>poweredOn</state></childSnapshotList>"
              "</rootSnapshotList>", "VirtualMachineSnapshotInfo")
       + prop("datastore", "<ManagedObjectReference type=\"Datastore\">datastore-1</ManagedObjectReference>",
              "ArrayOfManagedObjectReference")
       + "</objects>")
VM2 = ("<objects><obj type=\"VirtualMachine\">vm-11</obj>" + prop("name", "db01", "xsd:string")
       + prop("summary", "<config><memorySizeMB>4096</memorySizeMB><numCpu>2</numCpu></config>",
              "VirtualMachineSummary")
       + prop("runtime", "<host type=\"HostSystem\">host-2</host><powerState>poweredOff</powerState>"
              "<connectionState>inaccessible</connectionState>", "VirtualMachineRuntimeInfo")
       + "</objects>")
DS = ("<objects><obj type=\"Datastore\">datastore-1</obj>" + prop("name", "vsan", "xsd:string")
      + prop("summary", "<name>vsan</name><capacity>1000</capacity><freeSpace>30</freeSpace><uncommitted>500"
             "</uncommitted><accessible>true</accessible><multipleHostAccess>true</multipleHostAccess>"
             "<type>vsan</type><maintenanceMode>normal</maintenanceMode>", "DatastoreSummary")
      + prop("host", "<DatastoreHostMount><key type=\"HostSystem\">host-1</key></DatastoreHostMount>"
             "<DatastoreHostMount><key type=\"HostSystem\">host-2</key></DatastoreHostMount>",
             "ArrayOfDatastoreHostMount")
      + "</objects>")
DS2 = ("<objects><obj type=\"Datastore\">datastore-2</obj>"
       + prop("summary", "<name>local-esx2</name><capacity>100</capacity><freeSpace>50</freeSpace>"
              "<accessible>false</accessible><multipleHostAccess>false</multipleHostAccess>", "DatastoreSummary")
       + prop("host", "<DatastoreHostMount><key type=\"HostSystem\">host-2</key></DatastoreHostMount>",
              "ArrayOfDatastoreHostMount") + "</objects>")
CLUSTER = ("<objects><obj type=\"ClusterComputeResource\">domain-c1</obj>" + prop("name", "Prod", "xsd:string")
           + prop("summary", "<numHosts>2</numHosts><numEffectiveHosts>1</numEffectiveHosts><totalCpu>80000</totalCpu>"
                  "<totalMemory>274877906944</totalMemory>", "ClusterComputeResourceSummary")
           + prop("configuration.dasConfig.enabled", "true", "xsd:boolean")
           + prop("configuration.drsConfig.enabled", "true", "xsd:boolean")
           + prop("configuration.drsConfig.defaultVmBehavior", "fullyAutomated", "DrsBehavior")
           + prop("host", "<ManagedObjectReference type=\"HostSystem\">host-1</ManagedObjectReference>"
                  "<ManagedObjectReference type=\"HostSystem\">host-2</ManagedObjectReference>",
                  "ArrayOfManagedObjectReference")
           + "</objects>")
ALARMS = ("<returnval><objects><obj type=\"Folder\">group-d1</obj>" + prop(
    "triggeredAlarmState",
    "<AlarmState><key>alarm-7.host-1</key><entity type=\"HostSystem\">host-1</entity>"
    "<alarm type=\"Alarm\">alarm-7</alarm><overallStatus>red</overallStatus><time>2026-12-17T10:00:00Z</time>"
    "<acknowledged>false</acknowledged></AlarmState>"
    "<AlarmState><key>alarm-9.vm-10</key><entity type=\"VirtualMachine\">vm-10</entity>"
    "<alarm type=\"Alarm\">alarm-9</alarm><overallStatus>yellow</overallStatus><acknowledged>true</acknowledged>"
    "</AlarmState>"
    "<AlarmState><key>alarm-3.ds</key><entity type=\"Datastore\">datastore-1</entity>"
    "<alarm type=\"Alarm\">alarm-3</alarm><overallStatus>green</overallStatus></AlarmState>",
    "ArrayOfAlarmState") + "</objects></returnval>")
ALARM_NAMES = ("<returnval><objects><obj type=\"Alarm\">alarm-7</obj>" + prop("info.name", "Host hardware fan status")
               + prop("info.systemName", "alarm.HostHardwareFanAlarm") + "</objects>"
               "<objects><obj type=\"Alarm\">alarm-9</obj>" + prop("info.name", "VM CPU usage") + "</objects></returnval>")
LICENSES = ("<returnval><objects><obj type=\"LicenseManager\">LicenseManager</obj>" + prop(
    "licenses",
    "<LicenseManagerLicenseInfo><licenseKey>AAAAA-BBBBB-CCCCC-DDDDD-EEEEE</licenseKey><editionKey>esx.enterprisePlus"
    "</editionKey><name>vSphere 8 Enterprise Plus</name><total>8</total><used>4</used><costUnit>cpuPackage"
    "</costUnit><properties><key>expirationDate</key><value xsi:type=\"xsd:dateTime\">2026-12-27T00:00:00Z</value>"
    "</properties></LicenseManagerLicenseInfo>", "ArrayOfLicenseManagerLicenseInfo") + "</objects></returnval>")
PERF_COUNTERS = ("<returnval><objects><obj type=\"PerformanceManager\">PerfMgr</obj>" + prop(
    "perfCounter",
    "<PerfCounterInfo><key>143</key><nameInfo><key>received</key></nameInfo><groupInfo><key>net</key></groupInfo>"
    "<rollupType>average</rollupType></PerfCounterInfo>"
    "<PerfCounterInfo><key>144</key><nameInfo><key>received</key></nameInfo><groupInfo><key>net</key></groupInfo>"
    "<rollupType>maximum</rollupType></PerfCounterInfo>"
    "<PerfCounterInfo><key>130</key><nameInfo><key>read</key></nameInfo><groupInfo><key>disk</key></groupInfo>"
    "<rollupType>average</rollupType></PerfCounterInfo>", "ArrayOfPerfCounterInfo") + "</objects></returnval>")
PERF = ("<returnval xsi:type=\"PerfEntityMetric\"><entity type=\"VirtualMachine\">vm-10</entity>"
        "<value xsi:type=\"PerfMetricIntSeries\"><id><counterId>143</counterId><instance></instance></id>"
        "<value>100</value></value>"
        "<value xsi:type=\"PerfMetricIntSeries\"><id><counterId>130</counterId><instance></instance></id>"
        "<value>-1</value></value></returnval>")
EVENTS = ("<returnval xsi:type=\"VmFailedToPowerOnEvent\"><key>501</key><createdTime>2026-12-17T09:00:00Z"
          "</createdTime><userName>root</userName><vm><name>db01</name></vm>"
          "<fullFormattedMessage>Cannot power on db01: no access to file</fullFormattedMessage></returnval>"
          "<returnval xsi:type=\"UserLoginSessionEvent\"><key>502</key><createdTime>2026-12-17T09:01:00Z"
          "</createdTime><fullFormattedMessage>login</fullFormattedMessage></returnval>")


class FakeVcenter:
    """Antwortet auf die SOAP- und REST-Aufrufe, die app/hvvmw.py stellt."""

    def __init__(self, *, invalid_property=False, bad_login=False):
        self.invalid_property = invalid_property
        self.bad_login = bad_login
        self.calls = []
        self.session = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/session":
            if request.method == "POST":
                return httpx.Response(201, json="tok123")
            return httpx.Response(204)
        if path.startswith("/api/appliance/health/"):
            part = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"storage": "orange", "mem": "yellow"}.get(part, "green"))
        body = request.content.decode()
        method = re.search(r'<(\w+) xmlns="urn:vim25">', body).group(1)
        self.calls.append(method)
        if method != "RetrieveServiceContent" and method != "Login" and not self.session:
            return httpx.Response(500, text=fault("NotAuthenticated", "The session is not authenticated."))
        if method == "RetrieveServiceContent":
            return httpx.Response(200, text=envelope(method, SERVICE))
        if method == "Login":
            if self.bad_login:
                return httpx.Response(500, text=fault("InvalidLogin", "Cannot complete login"))
            self.session = True
            return httpx.Response(200, text=envelope(method, "<returnval><key>s1</key></returnval>"),
                                  headers={"set-cookie": "vmware_soap_session=abc; Path=/; HttpOnly"})
        if method == "CreateContainerView":
            return httpx.Response(200, text=envelope(method, '<returnval type="ContainerView">session[1]view</returnval>'))
        if method == "RetrievePropertiesEx":
            if "ContainerView" in body:
                if self.invalid_property and "config.certificate" in body:
                    return httpx.Response(500, text=fault("InvalidProperty", "InvalidProperty"))
                return httpx.Response(200, text=envelope(method, f"<returnval><token>t1</token>{HOST1}{HOST2}{VM1}"
                                                                 "</returnval>"))
            if "triggeredAlarmState" in body:
                return httpx.Response(200, text=envelope(method, ALARMS))
            if "info.name" in body:
                return httpx.Response(200, text=envelope(method, ALARM_NAMES))
            if "<pathSet>licenses</pathSet>" in body:
                return httpx.Response(200, text=envelope(method, LICENSES))
            if "perfCounter" in body:
                return httpx.Response(200, text=envelope(method, PERF_COUNTERS))
        if method == "ContinueRetrievePropertiesEx":
            return httpx.Response(200, text=envelope(method, f"<returnval>{VM2}{DS}{DS2}{CLUSTER}</returnval>"))
        if method == "QueryEvents":
            return httpx.Response(200, text=envelope(method, EVENTS if "<category>error" in body else ""))
        if method == "QueryPerf":
            return httpx.Response(200, text=envelope(method, PERF))
        if method in ("DestroyView", "Logout"):
            return httpx.Response(200, text=envelope(method, ""))
        return httpx.Response(500, text=fault("NotImplemented", method))


def run(coro):
    return asyncio.run(coro)


def collect(fake, **kw):
    host = types.SimpleNamespace(name="vc", url="vcenter.example", verify_tls=False, via_agent_id=None)
    with mock.patch.object(hvvmw.relay, "transport", lambda agent, verify=False: httpx.MockTransport(fake)):
        return run(hvvmw.collect(host, "monitor@vsphere.local", "geheim<&>", **kw))


class XmlTest(unittest.TestCase):
    def test_to_py(self):
        el = ET.fromstring('<val xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="ArrayOfInt">'
                           '<int>1</int><int>2</int></val>')
        self.assertEqual(hvvmw.to_py(el), ["1", "2"])
        ref = hvvmw.to_py(ET.fromstring('<obj type="HostSystem">host-1</obj>'))
        self.assertEqual((ref, ref.type), ("host-1", "HostSystem"))
        self.assertEqual(hvvmw.to_py(ET.fromstring('<a><b>1</b><b>2</b><c>x</c></a>')), {"b": ["1", "2"], "c": "x"})
        self.assertEqual(hvvmw.L({"x": 1}), [{"x": 1}])
        self.assertEqual(hvvmw._iso("2026-12-17T10:00:00.1234567+01:00"), "2026-12-17T09:00:00Z")

    def test_base_url(self):
        self.assertEqual(hvvmw.base_url("vc.example/ui/"), "https://vc.example")
        self.assertEqual(hvvmw.base_url("https://10.0.0.1:8443/sdk"), "https://10.0.0.1:8443")
        with self.assertRaises(hvvmw.VmwError):
            hvvmw.base_url("ftp://x")


class CollectTest(unittest.TestCase):
    def test_full_report(self):
        fake = FakeVcenter()
        r = collect(fake)
        self.assertEqual((r["platform"], r["kind"]), ("vmware", "vcenter"))
        self.assertEqual(r["version"], "VMware vCenter Server 8.0.2 build-22385739")
        self.assertEqual(r["cluster"], "Prod")
        nodes = {n["name"]: n for n in r["nodes"]}
        esx1 = nodes["esx1"]
        self.assertEqual((esx1["state"], esx1["cluster"], esx1["cpus"]), ("online", "Prod", 64))
        self.assertEqual(esx1["cpu"], 25.0)                         # 16000 von 32 × 2000 MHz
        self.assertEqual(esx1["mem"], 65536 * 1024 * 1024)
        self.assertEqual([s["name"] for s in esx1["sensors"]], ["Fan 1", "DIMM A1"])
        self.assertEqual(esx1["issues"], ["SSH ist eingeschaltet"])
        self.assertEqual(esx1["hardware"], "Dell Inc. PowerEdge R650")
        self.assertEqual(nodes["esx2"]["state"], "offline")
        g = {x["id"]: x for x in r["guests"]}
        web = g["vm-10"]
        self.assertEqual((web["state"], web["node"], web["cpus"]), ("running", "esx1", 4))
        self.assertEqual(web["cpu"], 25.0)                          # 2000 von 4 × 2000 MHz
        self.assertEqual((web["disk"], web["maxdisk"]), (100, 150))
        self.assertEqual(web["nets"][0]["ips"], ["10.0.0.5", "fe80::1"])
        self.assertEqual((web["heartbeat"], web["consolidate"], web["ha"]), ("lost", True, "geschützt"))
        self.assertTrue(web["tools"]["running"])
        self.assertEqual([c["name"] for c in web["checkpoints"]], ["danach", "vor Update"])
        self.assertEqual(web["checkpoints"][0]["kind"], "mit RAM")
        self.assertEqual(web["datastores"], ["vsan"])
        self.assertEqual(web["netin_bps"], 102400.0)
        self.assertNotIn("diskread_bps", web)                       # -1 = kein Wert
        self.assertEqual(g["vm-11"]["state"], "critical")
        st = {s["name"]: s for s in r["storages"]}
        self.assertEqual((st["vsan"]["shared"], st["vsan"]["node"], st["vsan"]["used"]), (True, "", 970))
        self.assertEqual(st["vsan"]["provisioned"], 1470)
        self.assertEqual((st["local-esx2"]["state"], st["local-esx2"]["node"]), ("offline", "esx2"))
        cl = r["clusters"][0]
        self.assertEqual((cl["ha"], cl["drs"], cl["effective_hosts"], cl["members"]), (True, True, 1, ["esx1", "esx2"]))
        self.assertEqual([(a["name"], a["entity_name"], a["status"]) for a in r["alarms"]],
                         [("Host hardware fan status", "esx1", "red"), ("VM CPU usage", "web01", "yellow")])
        self.assertEqual(r["licenses"][0]["key"], "…EEEEE")
        self.assertEqual(r["licenses"][0]["expires"], "2026-12-27T00:00:00Z")
        self.assertEqual([e["id"] for e in r["events"]], [501])     # Anmeldung ist kein Fehler
        self.assertEqual(r["appliance"]["health"]["storage"], "orange")
        self.assertEqual(r["errors"], [])
        self.assertIn("Logout", fake.calls)
        self.assertIn("DestroyView", fake.calls)

    def test_without_optional_properties(self):
        r = collect(FakeVcenter(invalid_property=True))
        self.assertEqual(len(r["nodes"]), 2)
        self.assertTrue(r["errors"][0].startswith("Bestand:"))

    def test_bad_login(self):
        with self.assertRaises(hvvmw.VmwFault) as ctx:
            collect(FakeVcenter(bad_login=True))
        self.assertIn("Anmeldung abgelehnt", str(ctx.exception))

    def test_password_is_escaped(self):
        seen = []

        def spy(request):
            seen.append(request.content.decode())
            return FakeVcenter()(request)
        host = types.SimpleNamespace(url="vc")
        with mock.patch.object(hvvmw.relay, "transport", lambda agent, verify=False: httpx.MockTransport(spy)):
            run(hvvmw.probe(host.url, username="a", password="x<&>y"))
        self.assertTrue(any("<password>x&lt;&amp;&gt;y</password>" in b for b in seen))


class EvaluateTest(unittest.TestCase):
    def report(self):
        return collect(FakeVcenter())

    def test_findings(self):
        r = self.report()
        r["cert_expires"] = "2026-12-20T00:00:00Z"
        findings, known, uncovered = hv.evaluate(r, {"running": ["vm-10"]}, ST, now=NOW)
        keys = set(findings)
        self.assertIn("node:esx2", keys)
        self.assertEqual(findings["sensor:esx1:Fan 1"][0], "critical")
        self.assertEqual(findings["sensor:esx1:DIMM A1"][0], "warning")
        self.assertEqual(findings["guest:vm-10:heartbeat"][0], "warning")
        self.assertIn("konsolidiert", findings["guest:vm-10:consolidate"][1])
        self.assertEqual(findings["guest:vm-11:state"][0], "critical")
        self.assertEqual(findings["storage:vsan"][0], "critical")      # 97 % voll
        self.assertNotIn("storage:esx2/local-esx2", keys)             # Knoten offline: nicht doppelt
        self.assertEqual(findings["alarm:host-1:alarm-7"][0], "critical")
        self.assertNotIn("alarm:vm-10:alarm-9", keys)                 # in vCenter quittiert
        self.assertEqual(findings["license:…EEEEE"][0], "warning")
        self.assertEqual(findings["vcsa:storage"][0], "critical")
        self.assertEqual(findings["vcsa:mem"][0], "warning")
        self.assertEqual(findings["cert:server"][0], "warning")
        self.assertIn("guest:vm-10:checkpoint", keys)                 # Snapshot vom 01.11.
        self.assertIn("sensor:esx2:", uncovered)

    def test_duplicate_alarms_skipped(self):
        r = self.report()
        r["alarms"][0]["system"] = "alarm.DatastoreDiskUsageAlarm"   # prüft RIMPERIO selbst
        findings, _, _ = hv.evaluate(r, None, ST, now=NOW)
        self.assertNotIn("alarm:host-1:alarm-7", findings)

    def test_switches(self):
        r = self.report()
        st = hv.clean_settings({"vcenter_alarms": False, "license_days": 0})
        findings, _, _ = hv.evaluate(r, None, st, now=NOW)
        self.assertFalse([k for k in findings if k.startswith(("alarm:", "license:"))])
        r["licenses"][0]["expires"] = "2026-12-01T00:00:00Z"
        findings, _, _ = hv.evaluate(r, None, ST, now=NOW)
        self.assertEqual(findings["license:…EEEEE"][0], "critical")


class AlertKeyTest(unittest.TestCase):
    def test_prefix_and_source(self):
        state = HvState(source="vmw:7", platform="vmware")
        self.assertEqual(hv.vmw_id(state), 7)
        self.assertEqual(hv.alert_prefix(state), "hv:vmw7:")
        self.assertEqual(hv._subject_source("hv:vmw7:node:esx1"), "vmw:7")
        self.assertEqual(hv._subject_source("hv:pve3:guest:101:down"), "pve:3")
        self.assertIsNone(hv._subject_source("hv:guest:x:down"))
        self.assertEqual(hv.alert_prefix(HvState(source="pve:3", platform="proxmox", pve_host_id=3)), "hv:pve3:")

    def test_forget_down(self):
        state = HvState(source="vmw:7", platform="vmware", known={"down": {"vm-10": "2026-12-17T10:00:00"}})
        self.assertTrue(hv.forget(state, "hv:vmw7:guest:vm-10:down"))
        self.assertEqual(state.known["down"], {})

    def test_summary_label(self):
        state = HvState(source="vmw:7", platform="vmware", name="vc", report={"kind": "esxi", "nodes": []})
        self.assertEqual(hv.summary(state)["platform_label"], "VMware ESXi")


if __name__ == "__main__":
    unittest.main()


class VaultSystemTest(unittest.IsolatedAsyncioTestCase):
    """Zugang einer VMware-Anbindung über /api/vault/systems/vmware/{id}."""

    def setUp(self):
        from app.models import VmwHost
        from app.routes import vault as vault_routes
        self.routes = vault_routes
        self.host = VmwHost(id=3, name="vc", url="https://vc.lan", verify_tls=False, via_agent_id=None,
                            secret_id=None, enabled=True)
        self.db = mock.MagicMock()
        self.db.get = mock.AsyncMock(side_effect=lambda model, pk: self.host if model is VmwHost else None)
        self.db.commit = mock.AsyncMock()
        self.user = types.SimpleNamespace(username="admin")

    def test_vmware_is_a_system(self):
        self.assertIn("vmware", self.routes.SYSTEMS)

    async def test_bad_login_changes_nothing(self):
        data = self.routes.SystemCredIn(username="mon@vsphere.local", password="falsch")
        put = mock.AsyncMock()
        with mock.patch.object(hvvmw, "probe", mock.AsyncMock(side_effect=hvvmw.VmwFault({"_type": "InvalidLogin"}))), \
                mock.patch.object(self.routes.vault, "put", put):
            with self.assertRaises(self.routes.HTTPException) as ctx:
                await self.routes.system_put("vmware", 3, data, self.db, self.user)
        self.assertEqual(ctx.exception.status_code, 422)
        self.assertIn("VMware", ctx.exception.detail)
        put.assert_not_awaited()
        self.assertIsNone(self.host.secret_id)

    async def test_good_login_stores_reference(self):
        data = self.routes.SystemCredIn(username="mon@vsphere.local", password="richtig")
        probe = mock.AsyncMock(return_value={"login": True})
        row = types.SimpleNamespace(id=9, name="VMware vc")
        with mock.patch.object(hvvmw, "probe", probe), \
                mock.patch.object(self.routes.vault, "put", mock.AsyncMock(return_value=row)), \
                mock.patch.object(self.routes, "_describe", mock.AsyncMock(return_value={})), \
                mock.patch.object(self.routes.journal, "fire"):
            out = await self.routes.system_put("vmware", 3, data, self.db, self.user)
        self.assertTrue(out["tested"])
        self.assertEqual(self.host.secret_id, 9)
        self.assertEqual(probe.await_args.kwargs["password"], "richtig")
