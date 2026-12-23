# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Schwachstellen (CVSS, OSV, Support-Ende, Alarme)
# ==============================================================================
"""Schwachstellen-Auswertung ohne Datenbank und ohne Netz."""

import asyncio
import unittest
from datetime import date
from unittest import mock

from app import rmm, vulns
from app.models import Agent

DEB_CVE = {
    "id": "DEBIAN-CVE-2023-5363", "upstream": ["CVE-2023-5363"], "summary": "",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}],
    "affected": [
        {"package": {"name": "openssl", "ecosystem": "Debian:12"},
         "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.0.11-1~deb12u2"}]}],
         "ecosystem_specific": {"urgency": "not yet assigned"}},
        {"package": {"name": "openssl", "ecosystem": "Debian:13"},
         "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.0.12-1"}]}]},
    ],
}
DEB_NOFIX = {"id": "DEBIAN-CVE-2025-1", "upstream": ["CVE-2025-1"],
             "affected": [{"package": {"name": "openssl", "ecosystem": "Debian:12"},
                           "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]}]}
DEB_UNIMPORTANT = {"id": "DEBIAN-CVE-2025-2", "upstream": ["CVE-2025-2"],
                   "affected": [{"package": {"name": "openssl", "ecosystem": "Debian:12"},
                                 "ranges": [{"events": [{"introduced": "0"}, {"fixed": "9"}]}],
                                 "ecosystem_specific": {"urgency": "unimportant"}}]}
DLA = {"id": "DLA-1-1", "upstream": ["CVE-2023-5363", "CVE-2024-9", "DEBIAN-CVE-2024-9"],
       "affected": [{"package": {"name": "openssl", "ecosystem": "Debian:12"},
                     "ranges": [{"events": [{"introduced": "0"}, {"fixed": "3.0.15-1"}]}]}]}
UBU = {"id": "UBUNTU-CVE-2022-1", "upstream": ["CVE-2022-1"],
       "severity": [{"type": "Ubuntu", "score": "high"}],
       "affected": [{"package": {"name": "openssl", "ecosystem": "Ubuntu:22.04:LTS"},
                     "ranges": [{"events": [{"introduced": "0"}, {"fixed": "3.0.2-0ubuntu1.16"}]}]}]}


class CvssTest(unittest.TestCase):
    def test_scores(self):
        self.assertEqual(vulns.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"), 9.8)
        self.assertEqual(vulns.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"), 7.5)
        self.assertEqual(vulns.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"), 10.0)
        self.assertEqual(vulns.cvss3_score("CVSS:3.0/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:H/A:H"), 7.8)
        self.assertEqual(vulns.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N"), 0.0)
        self.assertIsNone(vulns.cvss3_score("AV:N/AC:L/Au:N/C:P/I:P/A:P"))
        self.assertEqual(vulns.severity_for(9.8), "critical")
        self.assertEqual(vulns.severity_for(None), "unknown")


class EcosystemTest(unittest.TestCase):
    def inv(self, name, ver, platform="linux"):
        return {"platform": platform, "specs": {"os": {"name": name, "version": ver}}}

    def test_mapping(self):
        self.assertEqual(vulns.ecosystem_for(self.inv("Debian GNU/Linux 12 (bookworm)", "12")), ("Debian:12", "deb"))
        self.assertEqual(vulns.ecosystem_for(self.inv("Ubuntu 22.04.4 LTS", "22.04")), ("Ubuntu:22.04:LTS", "deb"))
        self.assertEqual(vulns.ecosystem_for(self.inv("Ubuntu 24.10", "24.10")), ("Ubuntu:24.10", "deb"))
        self.assertEqual(vulns.ecosystem_for(self.inv("Rocky Linux 9.4 (Blue Onyx)", "9.4")), ("Rocky Linux:9", "rpm"))
        self.assertEqual(vulns.ecosystem_for(self.inv("Raspbian GNU/Linux 11 (bullseye)", "11"))[0], "Debian:11")
        self.assertIsNone(vulns.ecosystem_for(self.inv("Microsoft Windows 11 Pro", "24H2", "windows"))[0])
        self.assertIsNone(vulns.ecosystem_for({"os": "Arch"})[0])

    def test_queries(self):
        sw = [{"name": "libssl3", "version": "3.0.11-1~deb12u1", "source": "openssl"},
              {"name": "openssl", "version": "3.0.11-1~deb12u1"},
              {"name": "libc6", "version": "2.36-9", "source": "glibc"}]
        q = vulns.queries_for(sw, "deb")
        self.assertEqual(q[("openssl", "3.0.11-1~deb12u1")], ["libssl3", "openssl"])
        self.assertIn(("glibc", "2.36-9"), q)
        q = vulns.queries_for([{"name": "openssl-libs", "version": "3.0.7", "full": "1:3.0.7-25.el9"}], "rpm")
        self.assertEqual(list(q), [("openssl-libs", "1:3.0.7-25.el9")])
        self.assertNotEqual(vulns.software_signature(sw), vulns.software_signature(sw[:2]))


def _k(name, ver, source="linux"):
    return {"name": name, "version": ver, "source": source, "src_version": ver}


class KernelTest(unittest.TestCase):
    OLD, RUN, NEW = "7.0.0-20.20", "7.0.0-22.22", "7.0.0-25.25"

    def software(self, *vers):
        out = [_k("linux-libc-dev", self.NEW), _k("linux-image-generic", "7.0.0-25.25", "linux-meta"),
               {"name": "curl", "version": "8"}]
        for v in vers:
            abi = v.rsplit(".", 1)[0]
            out += [_k(f"linux-image-{abi}-generic", v, "linux-signed"), _k(f"linux-modules-{abi}-generic", v),
                    _k(f"linux-headers-{abi}", v)]
        return out

    def split(self, sw, running, kind="deb"):
        return [[s["name"] for s in part] for part in vulns.split_kernels(sw, kind, running)]

    def test_split(self):
        rest, cur, newer = self.split(self.software(self.OLD, self.RUN, self.NEW), "7.0.0-22-generic")
        self.assertEqual(rest, ["linux-libc-dev", "linux-image-generic", "curl"])
        self.assertEqual(cur, ["linux-image-7.0.0-22-generic", "linux-modules-7.0.0-22-generic",
                               "linux-headers-7.0.0-22"])
        self.assertEqual(len(newer), 3)
        self.assertTrue(all("7.0.0-25" in n for n in newer))
        # Kernel unbekannt oder fremd (LXC auf Proxmox): nichts weglassen
        sw = self.software(self.OLD)
        for running in ("", "6.8.12-4-pve"):
            self.assertEqual(self.split(sw, running), [[s["name"] for s in sw], [], []])

    def test_split_other_names(self):
        names = ["linux-hwe-6.8-headers-6.8.0-50", "linux-image-generic-6.8", "linux-headers-6.1.0-27-common"]
        sw = [{"name": n, "version": "1"} for n in names]
        self.assertEqual(self.split(sw, "6.8.0-50-generic")[1], names[:1])
        self.assertEqual(self.split(sw, "6.1.0-27-amd64")[1], names[2:])
        deb13 = [{"name": "linux-image-6.12.41+deb13-amd64", "version": "6.12.41-1"}]
        self.assertEqual(len(self.split(deb13, "6.12.41+deb13-amd64")[1]), 1)
        rpm = [{"name": "kernel-core", "full": f"0:5.14.0-{r}.el9_4"} for r in ("427.9.1", "427.13.1", "427.20.1")]
        parts = vulns.split_kernels(rpm + [{"name": "kernel-tools", "full": "0:5.14.0-427.9.1.el9_4"}], "rpm",
                                    "5.14.0-427.13.1.el9_4.x86_64")
        self.assertEqual([len(p) for p in parts], [1, 1, 1])
        self.assertIn("427.20.1", parts[2][0]["full"])

    def scan(self, vers, running, vulnerable):
        """Kompletter Abgleich mit nachgebautem OSV."""
        rec = {"id": "UBUNTU-CVE-2026-1", "upstream": ["CVE-2026-1"], "severity": [{"type": "Ubuntu", "score": "critical"}],
               "affected": [{"package": {"name": "linux", "ecosystem": "Ubuntu:26.04:LTS"},
                             "ranges": [{"events": [{"introduced": "0"}, {"fixed": self.NEW}]}]}]}
        agent = Agent(id=1, agent_uid="d", hostname="docker1", platform="linux", inventory={
            "platform": "linux", "software": self.software(*vers),
            "specs": {"os": {"name": "Ubuntu 26.04.1 LTS", "version": "26.04", "kernel": running}}})

        async def query(client, url, eco, keys):
            return {k: ["UBUNTU-CVE-2026-1"] if k[0] == "linux" and k[1] in vulnerable else [] for k in keys}
        with mock.patch.object(vulns, "_osv_query", query), \
                mock.patch.object(vulns, "_osv_details", mock.AsyncMock(return_value={rec["id"]: rec})), \
                mock.patch.object(vulns, "_cache_get", mock.AsyncMock(return_value={})), \
                mock.patch.object(vulns, "_cache_put", mock.AsyncMock()), \
                mock.patch.object(vulns, "apply_all_alerts", mock.AsyncMock()):
            cve = asyncio.run(vulns.scan_agent(None, agent, None, dict(vulns.DEFAULT_CONFIG), set()))
        return agent, cve["items"]

    def test_scan(self):
        bad = {self.OLD, self.RUN}
        # der neue Kernel läuft, der alte liegt nur noch da: keine Lücke
        agent, items = self.scan([self.RUN, self.NEW], "7.0.0-25-generic", bad)
        self.assertEqual(items, [])
        self.assertFalse(vulns.due(agent, vulns.DEFAULT_CONFIG))
        # Neustart in einen anderen Kernel: neu abgleichen
        inv = agent.inventory
        agent.inventory = {**inv, "specs": {"os": {**inv["specs"]["os"], "kernel": "7.0.0-22-generic"}}}
        self.assertTrue(vulns.due(agent, vulns.DEFAULT_CONFIG))
        # der alte läuft noch, der neue ist installiert: Neustart fehlt
        _, items = self.scan([self.RUN, self.NEW], "7.0.0-22-generic", bad)
        self.assertEqual([(i["installed"], i["kernel"], i["kernel_ready"]) for i in items], [(self.RUN, True, self.NEW)])
        # nur der alte: Update fehlt
        _, items = self.scan([self.OLD, self.RUN], "7.0.0-22-generic", bad)
        self.assertEqual([(i["installed"], i["kernel"], i.get("kernel_ready")) for i in items], [(self.RUN, True, None)])


class ItemsTest(unittest.TestCase):
    def test_parse_and_build(self):
        d = vulns.parse_vuln(DEB_CVE, "Debian:12")
        self.assertEqual((d["cves"], d["score"], d["severity"]), (["CVE-2023-5363"], 7.5, "high"))
        self.assertEqual(d["fixed"], {"openssl": "3.0.11-1~deb12u2"})
        self.assertEqual(vulns.parse_vuln(UBU, "Ubuntu:22.04:LTS")["severity"], "high")
        details = {x["id"]: vulns.parse_vuln(x, "Debian:12") for x in (DEB_CVE, DEB_NOFIX, DEB_UNIMPORTANT, DLA)}
        key = ("openssl", "3.0.11-1~deb12u1")
        items, unfixed = vulns.build_items({key: ["libssl3", "openssl"]},
                                           {key: list(details)}, details, kev={"CVE-2024-9"})
        self.assertEqual(unfixed, 1)
        ids = [i["id"] for i in items]
        # DLA deckt CVE-2024-9 ab, das keine eigene Zeile hat; aktiv ausgenutzt → zuerst, kritisch
        self.assertEqual(ids, ["CVE-2024-9", "CVE-2023-5363"])
        self.assertTrue(items[0]["kev"])
        self.assertEqual(items[0]["severity"], "critical")
        self.assertEqual(items[1]["fixed"], "3.0.11-1~deb12u2")
        self.assertEqual(items[1]["binaries"], ["libssl3", "openssl"])


class SupportTest(unittest.TestCase):
    def sup(self, name, ver="", build=""):
        return vulns.os_support({"specs": {"os": {"name": name, "version": ver, "build": build}}},
                                today=date(2026, 12, 13))

    def test_eol(self):
        self.assertTrue(self.sup("Microsoft Windows 10 Pro", "22H2", "19045.5737")["ended"])
        self.assertTrue(self.sup("Microsoft Windows 11 Pro", "24H2", "26100.4061")["ended"])
        self.assertFalse(self.sup("Microsoft Windows 11 Enterprise", "24H2", "26100.4061")["ended"])
        self.assertFalse(self.sup("Microsoft Windows Server 2022 Standard", "", "20348")["ended"])
        self.assertTrue(self.sup("Microsoft Windows Server 2012 R2 Standard")["ended"])
        self.assertTrue(self.sup("Debian GNU/Linux 11 (bullseye)", "11")["ended"])
        self.assertFalse(self.sup("Debian GNU/Linux 12 (bookworm)", "12")["ended"])
        self.assertTrue(self.sup("Ubuntu 20.04.6 LTS", "20.04")["ended"])
        self.assertTrue(self.sup("Ubuntu 24.10", "24.10")["ended"])
        self.assertIsNone(self.sup("Arch Linux"))


class SummaryAlertTest(unittest.TestCase):
    def test_summary_and_alerts(self):
        cve = {"items": [{"id": "CVE-1", "package": "openssl", "severity": "critical", "kev": True},
                         {"id": "CVE-2", "package": "curl", "severity": "critical", "kev": False},
                         {"id": "CVE-3", "package": "curl", "severity": "medium", "kev": False}], "unfixed": 4}
        cfg = {"checks": [{"key": "smb1", "title": "SMBv1 abgeschaltet", "severity": "high", "ok": False},
                          {"key": "firewall", "title": "Firewall", "severity": "medium", "ok": False}],
               "eol": {"name": "Windows 10", "until": "2025-10-14", "ended": True}, "updates": [{"title": "x"}]}
        s = vulns.summarize(cve, cfg)
        self.assertEqual((s["kev"], s["critical"], s["medium"], s["unfixed"], s["config"]), (1, 2, 1, 4, 2))
        self.assertEqual(s["state"], "critical")
        self.assertLess(s["score"], 50)
        f = vulns.alert_findings(cve, cfg)
        self.assertEqual(set(f), {"vuln:kev", "vuln:critical", "vuln:eol", "vuln:cfg:smb1"})
        self.assertEqual(f["vuln:kev"][0], "critical")
        self.assertEqual(vulns.summarize({"items": []}, {"checks": []})["state"], "ok")
        self.assertIsNone(vulns.summarize(None, None)["state"])
        self.assertEqual(rmm._event("vuln:kev"), "rmm_security")
        self.assertEqual(rmm.alert_category("vuln:kev"), "security")

    def test_by_cve(self):
        a = Agent(agent_uid="a", hostname="h1", vulns={"cve": {"items": [
            {"id": "CVE-1", "package": "openssl", "severity": "high", "score": 7.5, "kev": False,
             "installed": "1", "fixed": "2"}]}})
        b = Agent(agent_uid="b", hostname="h2", vulns={"cve": {"items": [
            {"id": "CVE-1", "package": "openssl", "severity": "high", "score": 7.5, "kev": False,
             "installed": "1", "fixed": "2"}]}})
        rows = vulns.by_cve([a, b])
        self.assertEqual(len(rows), 1)
        self.assertEqual([h["hostname"] for h in rows[0]["hosts"]], ["h1", "h2"])

    def test_failing_checks(self):
        specs = {"security": {"checks": [{"key": "a", "ok": True}, {"key": "b", "ok": False}]}}
        self.assertEqual([c["key"] for c in vulns.failing_checks(specs)], ["b"])


if __name__ == "__main__":
    unittest.main()
