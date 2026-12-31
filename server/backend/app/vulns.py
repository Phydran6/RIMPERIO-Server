# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Schwachstellen: CVEs der installierten Pakete (OSV),
#               fehlende Sicherheitsupdates, Konfigurationsmängel, Support-Ende;
#               Alarme nur, wenn die automatische Behebung (app/vulnfix.py)
#               nicht reicht
# ==============================================================================
"""
Schwachstellen je Rechner.

Vier Quellen ergeben zusammen die Sicherheitslage eines Rechners:

* **CVEs der installierten Pakete** (Linux: Debian, Ubuntu, Raspberry Pi OS,
  Proxmox, Rocky, Alma). Die Paketliste kommt mit der Inventur, der Abgleich
  läuft gegen die freie Schwachstellen-Datenbank OSV (osv.dev, Google). Es
  zählen nur Lücken, für die es **ein Update gibt** - die übrigen werden nur
  gezählt (der Hersteller hat noch keinen Fix bzw. stuft sie als unwichtig ein).
  Schwere aus CVSS (3.x), aktiv ausgenutzte Lücken aus dem CISA-KEV-Katalog
  (Update-Quellen, app/advisories.py).
* **Fehlende Sicherheitsupdates** aus dem Patch-Scan (Windows und Linux).
* **Konfigurationsmängel** aus den Prüfungen des Agents (SMBv1, RDP ohne NLA,
  UAC aus, Virenschutz aus, Firewall aus, SSH mit root-Passwort …).
* **Support-Ende** des Betriebssystems.

Was sich automatisch beheben lässt, behebt app/vulnfix.py (Standard: an).
Alarme (Ereignis ``rmm_security``, quittierbar) gibt es dann nur noch, wenn
ein Mensch gebraucht wird:

* ``vuln:kev``       kritisch - aktiv ausgenutzte Lücke, Update fehlgeschlagen
                     oder nach der Frist (12 h) noch offen,
* ``vuln:critical``  Warnung  - Lücken mit CVSS ≥ 9, ebenso (Frist 48 h),
* ``vuln:eol``       Warnung  - Betriebssystem ohne Sicherheitsupdates,
* ``vuln:cfg:<x>``   Warnung  - schwerer Mangel ohne automatische Behebung
                     oder automatische Behebung fehlgeschlagen,
* ``vuln:fix:offline`` kritisch - Rechner nach einer Behebung nicht zurück.

Ist die automatische Behebung aus, gilt das frühere Verhalten (jeder Befund
sofort).

Der OSV-Abgleich läuft im Hintergrund (``loop``) alle ``interval_hours`` je
Rechner bzw. sobald sich die Paketliste ändert; Ergebnisse von OSV werden
zwischengespeichert (``osv_cache``), damit gleiche Pakete auf vielen Rechnern
nur einmal abgefragt werden.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import journal, live, notify, rmm
from .database import Base, async_session, engine
from .models import Advisory, Agent, OsvCache, PatchReport, RmmAlert, Setting, UpdateSource

logger = logging.getLogger("rimperio.vulns")

SETTING_KEY = "vuln_config"
DEFAULT_CONFIG = {"enabled": True, "osv_url": "https://api.osv.dev", "interval_hours": 12,
                  # Automatische Behebung (app/vulnfix.py)
                  "autofix": True, "autofix_skip": [], "kev_grace_hours": 12, "cve_grace_hours": 48}
LOOP_SECONDS = 900
QUERY_TTL = timedelta(hours=20)
DETAIL_TTL = timedelta(days=7)
MAX_ITEMS = 500
BATCH = 500
CONCURRENCY = 8
USER_AGENT = "RIMPERIO-Schwachstellen"

SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "unknown": 0}
SEVERITY_LABEL = {"critical": "kritisch", "high": "hoch", "medium": "mittel", "low": "niedrig", "unknown": "unbekannt"}
_ADVISORY_PREFIX = ("DSA-", "DLA-", "DTSA-", "USN-", "RLSA-", "ALSA-", "RHSA-")


# ------------------------------------------------------------------------------
# CVSS 3.x
# ------------------------------------------------------------------------------
_W = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
}


def _roundup(x: float) -> float:
    i = int(round(x * 100000))
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> Optional[float]:
    """Basiswert aus einem CVSS-3.0/3.1-Vektor (None, wenn kein gültiger)."""
    if not isinstance(vector, str) or not vector.startswith("CVSS:3"):
        return None
    m = dict(p.split(":", 1) for p in vector.split("/")[1:] if ":" in p)
    try:
        scope = m["S"]
        pr = {"N": 0.85, "L": 0.68 if scope == "C" else 0.62, "H": 0.5 if scope == "C" else 0.27}[m["PR"]]
        av, ac, ui = _W["AV"][m["AV"]], _W["AC"][m["AC"]], _W["UI"][m["UI"]]
        c, i, a = _W["CIA"][m["C"]], _W["CIA"][m["I"]], _W["CIA"][m["A"]]
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    impact = 6.42 * iss if scope == "U" else 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    expl = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    if scope == "U":
        return _roundup(min(impact + expl, 10))
    return _roundup(min(1.08 * (impact + expl), 10))


def severity_for(score: Optional[float]) -> str:
    if score is None:
        return "unknown"
    if score >= 9:
        return "critical"
    if score >= 7:
        return "high"
    if score >= 4:
        return "medium"
    return "low" if score > 0 else "unknown"


# ------------------------------------------------------------------------------
# Betriebssystem → OSV-Ökosystem, Paketliste → Abfragen
# ------------------------------------------------------------------------------
def _specs(agent_or_inv) -> Tuple[dict, dict]:
    inv = agent_or_inv.inventory if isinstance(agent_or_inv, Agent) else agent_or_inv
    inv = inv if isinstance(inv, dict) else {}
    specs = inv.get("specs") if isinstance(inv.get("specs"), dict) else {}
    return inv, specs


def ecosystem_for(inv: dict) -> Tuple[Optional[str], str]:
    """(OSV-Ökosystem, Art deb|rpm) - oder (None, Grund)."""
    specs = inv.get("specs") if isinstance(inv.get("specs"), dict) else {}
    os_ = specs.get("os") or {}
    name = f"{os_.get('name') or ''} {inv.get('os') or ''}".lower()
    ver = str(os_.get("version") or "").strip()
    if (inv.get("platform") or "") == "windows" or "windows" in name:
        return None, "Windows: Lücken werden über fehlende Sicherheitsupdates erkannt."
    major = ver.split(".")[0] if ver else ""
    if "ubuntu" in name and re.fullmatch(r"\d{2}\.\d{2}", ver):
        yy, mm = ver.split(".")
        lts = mm == "04" and int(yy) % 2 == 0
        return f"Ubuntu:{ver}{':LTS' if lts else ''}", "deb"
    if ("debian" in name or "raspbian" in name or "proxmox" in name) and major.isdigit():
        return f"Debian:{major}", "deb"
    if "rocky" in name and major.isdigit():
        return f"Rocky Linux:{major}", "rpm"
    if "alma" in name and major.isdigit():
        return f"AlmaLinux:{major}", "rpm"
    if not specs:
        return None, "Noch keine Angaben zum System (Agent ab 0.28.0)."
    return None, f"Für {os_.get('name') or inv.get('os') or 'dieses System'} gibt es noch keinen CVE-Abgleich."


def queries_for(software: Iterable[dict], kind: str) -> Dict[Tuple[str, str], List[str]]:
    """(Paket, Version) für OSV → installierte Pakete, die dazugehören.

    Debian/Ubuntu: Quellpaket und Quellversion (so führt OSV die Lücken),
    rpm: Paketname und volle Version mit Epoche."""
    out: Dict[Tuple[str, str], List[str]] = {}
    for s in software or []:
        if not isinstance(s, dict) or not s.get("name"):
            continue
        if kind == "deb":
            key = (s.get("source") or s["name"], s.get("src_version") or s.get("version") or "")
        else:
            key = (s["name"], s.get("full") or s.get("version") or "")
        if not key[1]:
            continue
        out.setdefault(key, []).append(s["name"])
    return out


# Kernelpakete mit Version im Namen bleiben nach einem Update nebeneinander liegen
# (linux-image-6.8.0-50-generic, linux-hwe-6.8-headers-6.8.0-50 …). Metapakete wie
# linux-image-generic-6.8 oder linux-libc-dev gehören nicht dazu.
_DEB_KERNEL = re.compile(r"^linux-.*?-(\d+\.\d+\.\d+.*)$")
_RPM_KERNEL = re.compile(r"^kernel(-(core|modules|modules-core|modules-extra|devel|uek|rt))*$")


def running_kernel(inv: dict) -> str:
    specs = inv.get("specs") if isinstance(inv.get("specs"), dict) else {}
    return str((specs.get("os") or {}).get("kernel") or "").strip()


def _abi(release: str) -> str:
    """6.8.0-50-generic → 6.8.0-50; 6.1.0-27-common → 6.1.0-27 (ohne Variante)."""
    return re.sub(r"-[a-z].*$", "", release)


def _release_key(release: str) -> List[int]:
    return [int(x) for x in re.findall(r"\d+", release)]


def _kernel_release(s: dict, kind: str) -> Optional[str]:
    """Kernelstand eines installierten Pakets - None, wenn es keins mit eigenem Stand ist."""
    name = str(s.get("name") or "")
    if kind == "deb":
        m = _DEB_KERNEL.match(name)
        return _abi(m.group(1)) if m else None
    if _RPM_KERNEL.match(name):
        return str(s.get("full") or s.get("version") or "").split(":", 1)[-1] or None
    return None


def split_kernels(software: Iterable[dict], kind: str, running: str) -> Tuple[List[dict], List[dict], List[dict]]:
    """(übrige Pakete, laufender Kernel, neuere installierte Kernel).

    Angreifbar ist nur der laufende Kernel: ältere, die der Paketmanager als
    Rückfall behält, fallen weg; neuere wirken erst nach dem Neustart. Ist der
    laufende Kernel unbekannt oder keinem Paket zuzuordnen (Container, eigener
    Kernel), bleibt alles in der ersten Liste."""
    items = [s for s in software or [] if isinstance(s, dict)]
    run = _abi(running) if kind == "deb" else re.sub(r"\.(x86_64|aarch64|ppc64le|s390x)$", "", running)
    rel = [(s, _kernel_release(s, kind)) for s in items]
    if not run or not any(r == run for _, r in rel):
        return items, [], []
    return ([s for s, r in rel if r is None], [s for s, r in rel if r == run],
            [s for s, r in rel if r and r != run and _release_key(r) > _release_key(run)])


def mark_kernel(items: List[dict], current: Iterable[Tuple[str, str]], newer: Iterable[Tuple[str, str]],
                hits: Dict[Tuple[str, str], List[str]]) -> None:
    """Lücken im laufenden Kernel kennzeichnen; ``kernel_ready``: ein bereits
    installierter neuerer Kernel hat sie nicht mehr (fehlt nur der Neustart)."""
    current, newer = set(current), set(newer)
    for i in items:
        if (i["package"], i["installed"]) not in current:
            continue
        i["kernel"] = True
        ready = [k for k in newer if k[0] == i["package"] and k in hits and i["osv"] not in hits[k]]
        if ready:
            i["kernel_ready"] = max((k[1] for k in ready), key=_release_key)


def software_signature(software: Iterable[dict], kernel: str = "") -> str:
    """Ändert sich mit den Paketen und mit dem laufenden Kernel (Neustart)."""
    h = hashlib.sha1(kernel.encode("utf-8", "replace"))
    for s in sorted((f"{x.get('name')}={x.get('src_version') or x.get('full') or x.get('version')}"
                     for x in software or [] if isinstance(x, dict))):
        h.update(s.encode("utf-8", "replace"))
    return h.hexdigest()


# ------------------------------------------------------------------------------
# OSV-Einträge auswerten
# ------------------------------------------------------------------------------
def parse_vuln(rec: dict, ecosystem: str) -> dict:
    """Das Nötige aus einem OSV-Eintrag: CVEs, Schwere, behebende Version je Paket."""
    vid = str(rec.get("id") or "")
    cves = sorted({x for x in [vid, *(rec.get("aliases") or []), *(rec.get("upstream") or []),
                               *(rec.get("related") or [])] if isinstance(x, str) and x.startswith("CVE-")})
    score, label = None, None
    for s in rec.get("severity") or []:
        if not isinstance(s, dict):
            continue
        if s.get("type") == "CVSS_V3":
            sc = cvss3_score(str(s.get("score") or ""))
            if sc is not None and (score is None or sc > score):
                score = sc
        elif s.get("type") == "Ubuntu":
            label = str(s.get("score") or "").lower()
    fixed: Dict[str, Optional[str]] = {}
    unimportant = False
    for a in rec.get("affected") or []:
        pkg = a.get("package") or {}
        if pkg.get("ecosystem") != ecosystem:
            continue
        fix = None
        for r in a.get("ranges") or []:
            for e in r.get("events") or []:
                if e.get("fixed"):
                    fix = e["fixed"]
        fixed[str(pkg.get("name"))] = fix
        urgency = str((a.get("ecosystem_specific") or {}).get("urgency") or "").lower()
        if urgency.startswith("unimportant"):
            unimportant = True
    severity = severity_for(score)
    if severity == "unknown" and label:
        severity = {"critical": "critical", "high": "high", "medium": "medium", "low": "low",
                    "negligible": "low"}.get(label, "unknown")
    if label == "negligible":
        unimportant = True
    return {"id": vid, "cves": cves, "summary": str(rec.get("summary") or "")[:300],
            "score": score, "severity": severity, "published": rec.get("published"),
            "fixed": fixed, "unimportant": unimportant, "advisory": vid.startswith(_ADVISORY_PREFIX)}


def build_items(queries: Dict[Tuple[str, str], List[str]], hits: Dict[Tuple[str, str], List[str]],
                details: Dict[str, dict], kev: set) -> Tuple[List[dict], int]:
    """Befunde eines Rechners: (Lücken mit Update, Anzahl ohne Update)."""
    items: Dict[Tuple[str, str], dict] = {}
    unfixed = set()
    advisories: List[Tuple[Tuple[str, str], dict]] = []
    for key, ids in hits.items():
        pkg, ver = key
        for vid in ids:
            d = details.get(vid)
            if not d or d["unimportant"]:
                continue
            if d["advisory"]:
                advisories.append((key, d))
                continue
            cve = d["cves"][0] if d["cves"] else vid
            fix = d["fixed"].get(pkg)
            if not fix:
                unfixed.add((pkg, cve))
                continue
            items[(pkg, cve)] = _item(pkg, ver, queries.get(key) or [], d, cve, fix, kev)
    # Sicherheitsmeldungen (DSA, USN, RLSA …): nur, was keine CVE-Zeile schon abdeckt
    for (pkg, ver), d in advisories:
        fix = d["fixed"].get(pkg)
        if not fix:
            continue
        cves = d["cves"] or [d["id"]]
        if all((pkg, c) in items or (pkg, c) in unfixed for c in cves):
            continue
        cve = next((c for c in cves if (pkg, c) not in items), cves[0])
        items[(pkg, cve)] = _item(pkg, ver, queries.get((pkg, ver)) or [], d, cve, fix, kev, extra=cves)
    out = sorted(items.values(), key=lambda x: (-int(x["kev"]), -SEVERITY_ORDER[x["severity"]],
                                                -(x["score"] or 0), x["package"], x["id"]))
    return out[:MAX_ITEMS], len(unfixed)


def _item(pkg: str, ver: str, binaries: List[str], d: dict, cve: str, fix: str, kev: set,
          extra: Optional[List[str]] = None) -> dict:
    cves = sorted(set(extra or []) | ({cve} if cve.startswith("CVE-") else set()))
    is_kev = any(c in kev for c in cves)
    return {"id": cve, "osv": d["id"], "cves": cves[:20], "package": pkg, "installed": ver, "fixed": fix,
            "binaries": sorted(set(binaries))[:10], "severity": "critical" if is_kev else d["severity"],
            "score": d["score"], "kev": is_kev, "summary": d["summary"], "published": d["published"]}


# ------------------------------------------------------------------------------
# Support-Ende, Konfiguration, fehlende Updates
# ------------------------------------------------------------------------------
_WIN_SERVER = [("2008", "2020-01-14"), ("2012", "2023-10-10"), ("2016", "2027-01-12"),
               ("2019", "2029-01-09"), ("2022", "2031-10-14"), ("2025", "2034-10-10")]
# Windows 11: Build → (Home/Pro, Enterprise/Education)
_WIN11 = {"22000": ("2023-10-10", "2024-10-08"), "22621": ("2024-10-08", "2025-10-14"),
          "22631": ("2025-11-11", "2026-11-10"), "26100": ("2026-10-13", "2027-10-12"),
          "26200": ("2027-10-12", "2028-10-10")}
_DEBIAN = {"8": "2020-06-30", "9": "2022-06-30", "10": "2024-06-30", "11": "2026-08-31",
           "12": "2028-06-30", "13": "2030-06-30"}
_UBUNTU_LTS = {"14.04": "2019-04-30", "16.04": "2021-04-30", "18.04": "2023-05-31", "20.04": "2025-05-31",
               "22.04": "2027-06-01", "24.04": "2029-05-31", "26.04": "2031-05-31"}
_EL = {"7": "2024-06-30", "8": "2029-05-31", "9": "2032-05-31", "10": "2035-05-31"}


def os_support(inv: dict, today: Optional[date] = None) -> Optional[dict]:
    """Support-Ende des Betriebssystems: {name, until, ended, days} oder None."""
    today = today or datetime.utcnow().date()
    specs = inv.get("specs") if isinstance(inv.get("specs"), dict) else {}
    os_ = specs.get("os") or {}
    name = str(os_.get("name") or inv.get("os") or "")
    low = name.lower()
    ver = str(os_.get("version") or "")
    build = str(os_.get("build") or "").split(".")[0]
    until: Optional[str] = None
    if "windows" in low:
        ent = any(w in low for w in ("enterprise", "education"))
        if "server" in low:
            until = next((d for y, d in _WIN_SERVER if y in low), None)
        elif "ltsc" in low or "ltsb" in low:
            until = {"14393": "2026-10-13", "17763": "2029-01-09", "19044": "2027-01-12",
                     "26100": "2029-10-09"}.get(build)
        elif "windows 11" in low and build in _WIN11:
            until = _WIN11[build][1 if ent else 0]
        elif "windows 10" in low:
            until = "2025-10-14"
        elif "windows 7" in low:
            until = "2020-01-14"
        elif "windows 8" in low:
            until = "2023-01-10"
    elif "ubuntu" in low and re.fullmatch(r"\d{2}\.\d{2}", ver):
        until = _UBUNTU_LTS.get(ver)
        if until is None:                                   # Zwischenversion: 9 Monate
            y, m = 2000 + int(ver[:2]), int(ver[3:])
            m += 9
            until = f"{y + (m - 1) // 12}-{(m - 1) % 12 + 1:02d}-28"
    elif any(w in low for w in ("debian", "raspbian", "proxmox")):
        until = _DEBIAN.get(ver.split(".")[0])
    elif "centos stream" in low:
        until = {"8": "2024-05-31", "9": "2027-05-31"}.get(ver.split(".")[0])
    elif "centos" in low:
        until = {"7": "2024-06-30", "8": "2021-12-31"}.get(ver.split(".")[0])
    elif any(w in low for w in ("rocky", "alma", "red hat", "rhel")):
        until = _EL.get(ver.split(".")[0])
    if not until:
        return None
    end = date.fromisoformat(until)
    return {"name": name, "until": until, "ended": end < today, "days": (end - today).days}


def failing_checks(specs: dict) -> List[dict]:
    checks = ((specs.get("security") or {}).get("checks") or []) if isinstance(specs, dict) else []
    return [c for c in checks if isinstance(c, dict) and c.get("ok") is False]


_SEC_UPDATE = re.compile(r"(?i)security|sicherheit|critical|kritisch|important|wichtig|high")


def security_updates(report: Optional[PatchReport]) -> List[dict]:
    """Ausstehende Sicherheitsupdates aus dem letzten Patch-Scan."""
    if report is None:
        return []
    out = []
    for u in report.updates or []:
        if not isinstance(u, dict):
            continue
        sev = str(u.get("severity") or "")
        cls = " ".join(str(u.get(k) or "") for k in ("classification", "category", "origin", "tier"))
        if _SEC_UPDATE.search(sev) or _SEC_UPDATE.search(cls):
            out.append({"title": str(u.get("title") or u.get("name") or u.get("id") or "")[:200],
                        "kb": u.get("kb"), "severity": sev or None})
    return out[:200]


# ------------------------------------------------------------------------------
# Zusammenfassung und Alarme
# ------------------------------------------------------------------------------
def summarize(cve: Optional[dict], config: Optional[dict], fix: Optional[dict] = None) -> dict:
    items = (cve or {}).get("items") or []
    s = {k: sum(1 for i in items if i.get("severity") == k) for k in SEVERITY_ORDER}
    s["kev"] = sum(1 for i in items if i.get("kev"))
    s["cves"] = len(items)
    s["unfixed"] = int((cve or {}).get("unfixed") or 0)
    cfg = config or {}
    s["config"] = len(cfg.get("checks") or [])
    s["config_high"] = sum(1 for c in cfg.get("checks") or [] if c.get("severity") == "high")
    s["updates"] = len(cfg.get("updates") or [])
    eol = cfg.get("eol") or {}
    s["eol"] = bool(eol.get("ended"))
    if s["kev"] or s["critical"] or s["eol"] or s["config_high"]:
        s["state"] = "critical" if s["kev"] or s["eol"] else "high"
    elif s["high"] or s["config"] or s["updates"]:
        s["state"] = "medium"
    elif cve is None and not cfg:
        s["state"] = None
    else:
        s["state"] = "ok"
    # Grobe Kennzahl 0–100 (100 = keine bekannten Mängel)
    risk = (s["kev"] * 25 + s["critical"] * 8 + s["high"] * 3 + s["medium"] + s["config_high"] * 10
            + (s["config"] - s["config_high"]) * 3 + min(s["updates"], 20) + (30 if s["eol"] else 0))
    s["score"] = max(0, 100 - min(100, risk))
    # Automatische Behebung: was läuft, was einen Menschen braucht
    states = [st for st in ((fix or {}).get("checks") or {}).values() if isinstance(st, dict)]
    s["fixing"] = sum(1 for st in states if st.get("status") in ("pending", "running", "verify", "retry"))
    s["fixed"] = sum(1 for st in states if st.get("status") == "done")
    s["fix_failed"] = sum(1 for st in states if st.get("status") == "failed")
    s["manual"] = sum(1 for st in states if st.get("status") in ("manual", "off"))
    s["escalated"] = len((fix or {}).get("escalated") or [])
    s["offline_after_fix"] = bool((fix or {}).get("offline"))
    s["needs_you"] = (s["fix_failed"] + s["escalated"] + int(s["offline_after_fix"]) + int(s["eol"])
                      + sum(1 for st in states if st.get("status") in ("manual", "off")
                            and st.get("severity") == "high"))
    return s


def alert_findings(cve: Optional[dict], config: Optional[dict], fix: Optional[dict] = None,
                   platform: Optional[str] = None, settings: Optional[dict] = None) -> Dict[str, tuple]:
    """Alarme eines Rechners. Mit ``fix`` (Zustand der automatischen Behebung)
    und eingeschalteter Behebung nur, was einen Menschen braucht."""
    from . import vulnfix
    out: Dict[str, tuple] = {}
    auto = fix is not None and (settings or {}).get("autofix", True)
    items = (cve or {}).get("items") or []
    if auto:
        esc = set(fix.get("escalated") or [])
        notes = fix.get("cves") or {}
        items = [dict(i, fix_note=(notes.get(vulnfix.cve_key(i)) or {}).get("note"))
                 for i in items if vulnfix.cve_key(i) in esc]
    kev = [i for i in items if i.get("kev")]
    if kev:
        names = ", ".join(sorted({f"{i['id']} ({i['package']})" for i in kev})[:5])
        out["vuln:kev"] = ("critical", f"{len(kev)} aktiv ausgenutzte Lücke(n), Update verfügbar: {names}"
                           + (f" – {kev[0]['fix_note']}" if auto and kev[0].get("fix_note") else ""),
                           {"ids": [i["id"] for i in kev][:50]})
    crit = [i for i in items if i.get("severity") == "critical" and not i.get("kev")]
    if crit:
        pk = ", ".join(sorted({i["package"] for i in crit})[:8])
        out["vuln:critical"] = ("warning", f"{len(crit)} kritische Lücke(n) (CVSS ≥ 9) mit Update: {pk}"
                                + (f" – {crit[0]['fix_note']}" if auto and crit[0].get("fix_note") else ""),
                                {"ids": [i["id"] for i in crit][:50]})
    cfg = config or {}
    eol = cfg.get("eol") or {}
    if eol.get("ended"):
        out["vuln:eol"] = ("warning", f"{eol.get('name')}: keine Sicherheitsupdates mehr seit {eol.get('until')}",
                           {"eol": eol})
    states = (fix or {}).get("checks") or {}
    for c in cfg.get("checks") or []:
        kind = f"vuln:cfg:{str(c.get('key'))[:60]}"
        text = f"Sicherheitsmangel: {c.get('title')} – nicht erfüllt" + (f" ({c['detail']})" if c.get("detail") else "")
        if not auto:
            if c.get("severity") == "high":
                out[kind] = ("warning", text, {"check": c})
            continue
        mode, reason, _ = vulnfix.plan(platform or "", str(c.get("key")), settings)
        st = states.get(str(c.get("key"))) or {}
        if mode == "auto":
            if st.get("status") == "failed":
                out[kind] = ("warning", f"Automatische Behebung fehlgeschlagen: {c.get('title')}"
                             + (f" – {st['error']}" if st.get("error") else ""), {"check": c, "fix": st})
        elif c.get("severity") == "high":
            out[kind] = ("warning", f"{text} – braucht dich: {reason}", {"check": c, "fix": st or None})
    off = (fix or {}).get("offline") if auto else None
    if off:
        what = "dem automatischen Neustart" if off.get("reboot") else f"der automatischen Behebung „{off.get('title')}“"
        out["vuln:fix:offline"] = ("critical", f"Nach {what} nicht mehr erreichbar (seit {off.get('since')})",
                                   {"offline": off})
    return out


async def apply_all_alerts(db: AsyncSession, agent: Agent, cur: dict, cfg: Optional[dict] = None) -> None:
    """Alle Schwachstellen-Alarme eines Rechners neu setzen."""
    cfg = cfg if cfg is not None else await load_config(db)
    from . import vulnfix
    findings = alert_findings(cur.get("cve"), cur.get("config"), cur.get("fix") or {},
                              vulnfix.platform_of(agent), cfg)
    # Was noch besteht, aber (jetzt) automatisch behoben wird: Alarm still beenden,
    # ohne „Behoben“-Meldung
    present = set(alert_findings(cur.get("cve"), cur.get("config")))
    present |= {f"vuln:cfg:{str(c.get('key'))[:60]}" for c in (cur.get("config") or {}).get("checks") or []}
    await _apply_alerts(db, agent, findings, ("vuln:",), present)


async def _apply_alerts(db: AsyncSession, agent: Agent, findings: Dict[str, tuple], prefixes: Tuple[str, ...],
                        present: Optional[set] = None) -> None:
    for kind, (sev, text, extra) in findings.items():
        if kind.startswith(prefixes):
            await rmm.raise_alert(db, agent, kind, sev, text, detail=extra)
    active = (await db.execute(select(RmmAlert).where(
        RmmAlert.agent_id == agent.id, RmmAlert.active.is_(True), RmmAlert.kind.like("vuln:%")))).scalars().all()
    for a in active:
        if a.kind.startswith(prefixes) and a.kind not in findings:
            await rmm.resolve_alert(db, agent, a.kind, quiet=a.kind in (present or set()))


def _store(agent: Agent, **parts) -> dict:
    cur = dict(agent.vulns) if isinstance(agent.vulns, dict) else {}
    cur.update(parts)
    cur["summary"] = summarize(cur.get("cve"), cur.get("config"), cur.get("fix"))
    agent.vulns = cur
    agent.vulns_at = datetime.utcnow()
    return cur


async def ingest_inventory(db: AsyncSession, agent: Agent) -> None:
    """Nach jeder Inventur: Konfiguration, Support-Ende und Updates neu bewerten."""
    inv, specs = _specs(agent)
    report = (await db.execute(select(PatchReport).where(PatchReport.agent_id == agent.id))).scalar_one_or_none()
    config = {"checks": failing_checks(specs), "passed": sum(1 for c in (specs.get("security") or {}).get("checks") or []
                                                            if isinstance(c, dict) and c.get("ok")),
              "eol": os_support(inv), "updates": security_updates(report),
              "has_checks": bool((specs.get("security") or {}).get("checks")),
              "at": rmm.iso(datetime.utcnow())}
    cur = _store(agent, config=config)
    await apply_all_alerts(db, agent, cur)


# ------------------------------------------------------------------------------
# OSV-Abgleich
# ------------------------------------------------------------------------------
async def load_config(db: AsyncSession) -> dict:
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    cfg = dict(DEFAULT_CONFIG)
    if row and isinstance(row.value, dict):
        cfg.update({k: row.value[k] for k in DEFAULT_CONFIG if k in row.value})
    return cfg


async def save_config(db: AsyncSession, incoming: dict) -> dict:
    cfg = await load_config(db)
    if "enabled" in incoming:
        cfg["enabled"] = bool(incoming["enabled"])
    if "interval_hours" in incoming:
        cfg["interval_hours"] = max(1, min(168, int(incoming["interval_hours"])))
    if isinstance(incoming.get("osv_url"), str) and incoming["osv_url"].startswith("https://"):
        cfg["osv_url"] = incoming["osv_url"].rstrip("/")
    if "autofix" in incoming:
        cfg["autofix"] = bool(incoming["autofix"])
    if "autofix_skip" in incoming:
        from . import vulnfix
        cfg["autofix_skip"] = vulnfix.valid_skip(incoming["autofix_skip"])
    for k in ("kev_grace_hours", "cve_grace_hours"):
        if k in incoming:
            cfg[k] = max(1, min(720, int(incoming[k])))
    row = (await db.execute(select(Setting).where(Setting.key == SETTING_KEY))).scalar_one_or_none()
    if row is None:
        db.add(Setting(key=SETTING_KEY, value=cfg, description="Schwachstellen-Abgleich (OSV)"))
    else:
        row.value = cfg
    await db.commit()
    return cfg


def weakened(before: dict, after: dict) -> List[str]:
    """Was an einer Änderung die Prüfung schwächt - Klartext für die Meldung."""
    out = []
    if before["enabled"] and not after["enabled"]:
        out.append("Der Abgleich ist abgeschaltet.")
    if after["osv_url"] != before["osv_url"] and after["osv_url"] != DEFAULT_CONFIG["osv_url"]:
        out.append(f"Lücken kommen jetzt von {after['osv_url']} statt von {before['osv_url']}.")
    if before["autofix"] and not after["autofix"]:
        out.append("Die automatische Behebung ist abgeschaltet.")
    new = sorted(set(after["autofix_skip"]) - set(before["autofix_skip"]))
    if new:
        out.append("Ohne automatische Behebung: " + ", ".join(new) + ".")
    for k, label in (("interval_hours", "Abstand der Prüfungen"), ("kev_grace_hours", "Frist für ausgenutzte Lücken"),
                     ("cve_grace_hours", "Frist für kritische Lücken")):
        if int(after[k]) > int(before[k]):
            out.append(f"{label}: {after[k]} statt {before[k]} Stunden.")
    return out


async def report_config_change(db: AsyncSession, before: dict, after: dict, user: str) -> None:
    """Jede Änderung ins Systemtagebuch; schwächt sie die Prüfung, dazu eine Meldung an alle Admins."""
    changed = {k: [before.get(k), after.get(k)] for k in DEFAULT_CONFIG if before.get(k) != after.get(k)}
    if not changed:
        return
    weak = weakened(before, after)
    await journal.record(db, category="rmm", event="vulns.config", level="warning" if weak else "info", actor=user,
                         message="Schwachstellen-Einstellungen geändert: " + (" ".join(weak) or ", ".join(changed)),
                         detail=changed)
    if weak:
        await notify.push(db, category="rmm", level="warning", title="Schwachstellen-Prüfung abgeschwächt",
                          body=f"{user}: " + " ".join(weak) + " War das nicht gewollt, bitte Zugänge prüfen.",
                          link="/rmm/vulns", event="security_config")


async def kev_cves(db: AsyncSession) -> set:
    ids = [s.id for s in (await db.execute(select(UpdateSource).where(
        UpdateSource.kind == "kev", UpdateSource.enabled.is_(True)))).scalars()]
    out: set = set()
    if not ids:
        return out
    for refs in (await db.execute(select(Advisory.refs).where(Advisory.source_id.in_(ids)))).scalars():
        out.update(c.upper() for c in (refs or {}).get("cve") or [])
    return out


async def _cache_get(db: AsyncSession, keys: List[str], ttl: timedelta) -> Dict[str, object]:
    out: Dict[str, object] = {}
    limit = datetime.utcnow() - ttl
    for i in range(0, len(keys), 500):
        rows = (await db.execute(select(OsvCache).where(OsvCache.key.in_(keys[i:i + 500])))).scalars()
        for r in rows:
            if r.fetched_at and r.fetched_at >= limit:
                out[r.key] = r.data
    return out


async def _cache_put(db: AsyncSession, items: Dict[str, object]) -> None:
    if not items:
        return
    now = datetime.utcnow()
    keys = list(items)
    existing = {}
    for i in range(0, len(keys), 500):
        for r in (await db.execute(select(OsvCache).where(OsvCache.key.in_(keys[i:i + 500])))).scalars():
            existing[r.key] = r
    for k, v in items.items():
        if k in existing:
            existing[k].data, existing[k].fetched_at = v, now
        else:
            db.add(OsvCache(key=k, data=v, fetched_at=now))


def _qkey(eco: str, name: str, ver: str) -> str:
    return f"q|{eco}|{name}|{ver}"[:500]


async def _osv_query(client: httpx.AsyncClient, url: str, eco: str,
                     keys: List[Tuple[str, str]]) -> Dict[Tuple[str, str], List[str]]:
    out: Dict[Tuple[str, str], List[str]] = {}
    for i in range(0, len(keys), BATCH):
        part = keys[i:i + BATCH]
        body = {"queries": [{"package": {"name": n, "ecosystem": eco}, "version": v} for n, v in part]}
        r = await client.post(f"{url}/v1/querybatch", json=body)
        r.raise_for_status()
        for k, res in zip(part, r.json().get("results") or []):
            out[k] = [v["id"] for v in (res or {}).get("vulns") or [] if v.get("id")]
    return out


# Gegenprobe: Heartbleed in einem uralten openssl. Kennt die Quelle nicht
# einmal das, ist sie kaputt oder gefälscht - und "keine Lücken" wäre gelogen.
CANARY = ("Debian:12", "openssl", "1.0.1e-2", "CVE-2014-0160")


class SourceError(ValueError):
    """Der Quelle für Lücken ist nicht zu trauen."""


async def check_source(client: httpx.AsyncClient, url: str) -> None:
    eco, name, version, cve = CANARY
    found = (await _osv_query(client, url, eco, [(name, version)])).get((name, version)) or []
    if not any(i.endswith(cve) for i in found):
        raise SourceError(f"Die Quelle {url} meldet eine seit Jahren bekannte Lücke ({cve}) nicht. "
                          "Ihre Ergebnisse werden nicht übernommen.")


async def _osv_details(client: httpx.AsyncClient, url: str, ids: List[str]) -> Dict[str, dict]:
    sem = asyncio.Semaphore(CONCURRENCY)
    out: Dict[str, dict] = {}

    async def one(vid: str) -> None:
        async with sem:
            try:
                r = await client.get(f"{url}/v1/vulns/{vid}")
                if r.status_code == 200:
                    out[vid] = r.json()
            except httpx.HTTPError as exc:
                logger.debug("OSV %s: %s", vid, exc)
    await asyncio.gather(*(one(v) for v in ids))
    return out


async def scan_agent(db: AsyncSession, agent: Agent, client: httpx.AsyncClient, cfg: dict, kev: set) -> dict:
    """CVE-Abgleich eines Rechners; Ergebnis in agent.vulns['cve']."""
    inv, _ = _specs(agent)
    eco, kind = ecosystem_for(inv)
    software = inv.get("software") or []
    running = running_kernel(inv)
    sig = software_signature(software, running)
    if eco is None:
        cur = _store(agent, cve={"supported": False, "reason": kind, "items": [], "unfixed": 0,
                                 "scanned_at": rmm.iso(datetime.utcnow()), "sig": sig})
        await apply_all_alerts(db, agent, cur, cfg)
        return cur["cve"]
    rest, current, newer = split_kernels(software, kind, running)
    kernel_q, newer_q = queries_for(current, kind), queries_for(newer, kind)
    # Der laufende Kernel zuletzt: bei gleicher Lücke zählt sein Stand
    queries = dict(sorted(queries_for(rest + current, kind).items(), key=lambda q: q[0] in kernel_q))
    keys = list(dict.fromkeys([*queries, *newer_q]))
    cached = await _cache_get(db, [_qkey(eco, n, v) for n, v in keys], QUERY_TTL)
    hits: Dict[Tuple[str, str], List[str]] = {}
    missing = []
    for k in keys:
        c = cached.get(_qkey(eco, *k))
        if isinstance(c, list):
            hits[k] = c
        else:
            missing.append(k)
    url = cfg.get("osv_url") or DEFAULT_CONFIG["osv_url"]
    if missing:
        fresh = await _osv_query(client, url, eco, missing)
        hits.update(fresh)
        await _cache_put(db, {_qkey(eco, *k): v for k, v in fresh.items()})
    ids = sorted({v for vs in hits.values() for v in vs})
    raw = await _cache_get(db, [f"v|{i}" for i in ids], DETAIL_TTL)
    need = [i for i in ids if f"v|{i}" not in raw]
    if need:
        got = await _osv_details(client, url, need)
        # Nur das Nötige speichern: der Eintrag je Ökosystem ist schnell ausgewertet
        await _cache_put(db, {f"v|{k}": _slim(v) for k, v in got.items()})
        raw.update({f"v|{k}": _slim(v) for k, v in got.items()})
    details = {i: parse_vuln(raw[f"v|{i}"], eco) for i in ids if isinstance(raw.get(f"v|{i}"), dict)}
    items, unfixed = build_items(queries, {k: hits[k] for k in queries if hits.get(k)}, details, kev)
    mark_kernel(items, kernel_q, newer_q, hits)
    cve = {"supported": True, "ecosystem": eco, "packages": len(queries), "items": items, "unfixed": unfixed,
           "scanned_at": rmm.iso(datetime.utcnow()), "sig": sig,
           "incomplete": len(details) < len(ids)}
    cur = _store(agent, cve=cve)
    await apply_all_alerts(db, agent, cur, cfg)
    return cve


def _slim(rec: dict) -> dict:
    keep = ("id", "aliases", "upstream", "related", "summary", "severity", "published")
    out = {k: rec.get(k) for k in keep if rec.get(k) is not None}
    out["affected"] = [{"package": a.get("package"), "ranges": a.get("ranges"),
                        "ecosystem_specific": {"urgency": (a.get("ecosystem_specific") or {}).get("urgency")}}
                       for a in rec.get("affected") or [] if isinstance(a, dict)]
    return out


def due(agent: Agent, cfg: dict, now: Optional[datetime] = None) -> bool:
    now = now or datetime.utcnow()
    cur = agent.vulns if isinstance(agent.vulns, dict) else {}
    cve = cur.get("cve") or {}
    inv, _ = _specs(agent)
    if not inv.get("software"):
        return False
    if cve.get("sig") != software_signature(inv.get("software") or [], running_kernel(inv)):
        return True
    try:
        last = datetime.fromisoformat(str(cve.get("scanned_at") or "").replace("Z", ""))
    except ValueError:
        return True
    return now - last >= timedelta(hours=int(cfg.get("interval_hours") or 12))


_status = {"running": False, "last_run": None, "last_error": None, "scanned": 0, "source_error": None}


def status() -> dict:
    return dict(_status)


async def _report_source(db: AsyncSession, text: str) -> None:
    """Einmal melden, nicht alle 15 Minuten."""
    if _status["source_error"] == text:
        return
    _status["source_error"] = text
    await journal.record(db, category="rmm", event="vulns.source", level="critical", ok=False, message=text)
    await notify.push(db, category="rmm", level="critical", title="Schwachstellen: Quelle liefert falsche Daten",
                      body=text, link="/rmm/vulns", event="security_config")


@live.traced("patch", "vulns", "Schwachstellen-Abgleich", link="/rmm/vulns")
async def scan_all(force: bool = False, agent_uid: Optional[str] = None) -> int:
    if _status["running"]:
        live.drop()
        return 0
    _status["running"], _status["last_error"] = True, None
    done = 0
    try:
        async with async_session() as db:
            cfg = await load_config(db)
            if not cfg["enabled"] and not force:
                live.drop()
                return 0
            kev = await kev_cves(db)
            q = select(Agent).where(Agent.agent_uid.is_not(None))
            if agent_uid:
                q = q.where(Agent.agent_uid == agent_uid)
            agents = (await db.execute(q)).scalars().all()
            agents = [a for a in agents if force or due(a, cfg)]
            if not agents:
                live.drop()
                return 0
            async with httpx.AsyncClient(timeout=60.0, headers={"User-Agent": USER_AGENT}) as client:
                try:
                    await check_source(client, cfg.get("osv_url") or DEFAULT_CONFIG["osv_url"])
                except SourceError as exc:
                    await _report_source(db, str(exc))
                    raise
                except httpx.HTTPError as exc:          # Quelle gerade weg: je Rechner wie bisher (Zwischenspeicher)
                    logger.info("Schwachstellen: Gegenprobe nicht möglich: %s", exc)
                else:
                    _status["source_error"] = None
                for number, agent in enumerate(agents, 1):
                    live.progress(number - 1, len(agents), agent.hostname)
                    try:
                        await scan_agent(db, agent, client, cfg, kev)
                        await db.commit()
                        done += 1
                        live.say(f"{agent.hostname}: geprüft ({number} von {len(agents)})")
                    except (httpx.HTTPError, ValueError) as exc:
                        await db.rollback()
                        _status["last_error"] = f"{agent.hostname}: {exc}"[:300]
                        live.say(_status["last_error"], "error")
                        logger.warning("Schwachstellen-Abgleich %s: %s", agent.hostname, exc)
    except Exception as exc:                                        # defensiv: Schleife läuft weiter
        _status["last_error"] = str(exc)[:300]
        live.close("error", exc)
        logger.warning("Schwachstellen-Abgleich fehlgeschlagen: %s", exc)
    finally:
        _status["running"] = False
        _status["last_run"] = rmm.iso(datetime.utcnow())
        _status["scanned"] = done
    return done


async def loop() -> None:
    from . import modules
    await asyncio.sleep(120)
    while True:
        await modules.wait_active("rmm")
        await scan_all()
        await asyncio.sleep(LOOP_SECONDS)


async def ensure_schema() -> None:
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[OsvCache.__table__]))
    except Exception as exc:                                        # defensiv
        logger.error("Schwachstellen-Schema nicht angelegt: %s", exc)


# ------------------------------------------------------------------------------
# Für die Oberfläche
# ------------------------------------------------------------------------------
def public(agent: Agent) -> dict:
    from . import vulnfix
    cur = agent.vulns if isinstance(agent.vulns, dict) else {}
    _, specs = _specs(agent)
    fix = cur.get("fix") or {}
    states = fix.get("checks") or {}
    checks = []
    for c in ((specs.get("security") or {}).get("checks") or []):
        if not isinstance(c, dict):
            continue
        st = states.get(str(c.get("key")))
        if st is None and c.get("ok") is False:
            mode, note, _ = vulnfix.plan(vulnfix.platform_of(agent), str(c.get("key")))
            st = {"mode": mode, "status": "pending" if mode == "auto" else mode, "note": note}
        checks.append({**c, "fix": st} if st else c)
    cve = cur.get("cve")
    if isinstance(cve, dict) and fix.get("cves"):
        notes = fix["cves"]
        cve = {**cve, "items": [{**i, "fix": notes.get(vulnfix.cve_key(i))} for i in cve.get("items") or []]}
    return {"cve": cve, "config": cur.get("config"), "checks": checks, "fix": fix or None,
            "summary": cur.get("summary") or summarize(None, None),
            "updated_at": rmm.iso(agent.vulns_at), "severity_labels": SEVERITY_LABEL}


def fleet_row(agent: Agent) -> dict:
    cur = agent.vulns if isinstance(agent.vulns, dict) else {}
    cve = cur.get("cve") or {}
    cfg = cur.get("config") or {}
    return {"agent_uid": agent.agent_uid, "hostname": agent.hostname, "site": agent.site or "Standard",
            "platform": agent.platform or "", "os": agent.os or "",
            "summary": cur.get("summary") or summarize(None, None),
            "supported": cve.get("supported"), "reason": cve.get("reason"),
            "scanned_at": cve.get("scanned_at"), "eol": cfg.get("eol"),
            "checks": [{**c, "fix": ((cur.get("fix") or {}).get("checks") or {}).get(str(c.get("key")))}
                       for c in cfg.get("checks") or []],
            "updates": len(cfg.get("updates") or []), "offline_after_fix": (cur.get("fix") or {}).get("offline")}


def by_cve(agents: Iterable[Agent]) -> List[dict]:
    """Je Lücke: Schwere, Pakete, betroffene Rechner - für die Ansicht „nach Lücke“."""
    out: Dict[str, dict] = {}
    for a in agents:
        cur = a.vulns if isinstance(a.vulns, dict) else {}
        for i in ((cur.get("cve") or {}).get("items") or []):
            e = out.setdefault(i["id"], {"id": i["id"], "severity": i["severity"], "score": i.get("score"),
                                         "kev": i.get("kev"), "summary": i.get("summary"), "packages": set(),
                                         "hosts": []})
            e["packages"].add(i["package"])
            if SEVERITY_ORDER.get(i["severity"], 0) > SEVERITY_ORDER.get(e["severity"], 0):
                e["severity"] = i["severity"]
            e["hosts"].append({"agent_uid": a.agent_uid, "hostname": a.hostname, "installed": i["installed"],
                               "fixed": i["fixed"], "package": i["package"]})
    rows = []
    for e in out.values():
        e["packages"] = sorted(e["packages"])
        rows.append(e)
    rows.sort(key=lambda e: (-int(bool(e["kev"])), -SEVERITY_ORDER.get(e["severity"], 0), -(e["score"] or 0),
                             -len(e["hosts"]), e["id"]))
    return rows
