# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.31.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Provider-Check: misst alle 30 Minuten Download und
#               Upload der Internetleitung (ueber einen Agent im Netz des
#               Modems), vergleicht mit dem, was das Modem (FRITZ!Box,
#               Digitalisierungsbox) bzw. der Vertrag sagt, und meldet eine
#               Provider-Stoerung erst, wenn die Leitung laenger als 4 Stunden
#               deutlich zu langsam ist
# ==============================================================================
"""
Provider-Check - liefert die Leitung, was sie soll?

Fuer jedes Modem legt RIMPERIO von selbst einen Check an (Standard-Check):
jede FRITZ!Box und jedes SNMP-Geraet mit der Vorlage *DSL-Leitung*
(Digitalisierungsbox Smart 4 und andere bintec-elmeg-Router). Alle 30 Minuten
misst ein RIMPERIO-Agent im Netz des Modems Ping, Download und Upload
(``relay.speedtest``, Agent ab 0.23.0).

**Erwartung.** Vertragswerte, wenn eingetragen - sonst die Leitung laut Modem
(Synchronisation bei DSL, bereitgestellte Rate bei Kabel und Glasfaser). Haengt
der messende Rechner nur am WLAN oder an einem langsamen Port (laut
FRITZ!Box-Heimnetz), deckelt RIMPERIO die Erwartung darauf - sonst meldete
der Check die Hausverkabelung als Provider-Stoerung.

**Messwert.** Was der Agent geschafft hat - bei einer FRITZ!Box zusaetzlich die
Zaehler der Box waehrend des Tests (``GetAddonInfos``). Das Hoehere zaehlt: Laedt
nebenher jemand etwas herunter, sieht die Box den ganzen Verkehr, der Agent nur
seinen Teil. So fuehrt eine belegte Leitung nicht zu einer falschen Stoerung.

**Bewertung (bewusst geduldig).** Eine Messung ist *zu langsam*, wenn Download
oder Upload unter ``threshold_pct`` (Standard 50 %) der Erwartung liegt.
Einzelne Ausreisser stoeren nicht:

* Die erste zu langsame Messung startet die Beobachtung (``bad_since``,
  Status *degraded* - nichts wird gemeldet).
* Eine **Stoerung** ist es erst, wenn das seit mindestens ``window_hours``
  (Standard 4 h) so geht, mindestens ``MIN_SAMPLES`` Messungen vorliegen und
  mindestens ``BAD_SHARE`` (75 %) davon zu langsam waren. Dann geht eine
  Meldung *Provider-Stoerung* hinaus - mit allen Zahlen fuer die
  Stoerungsmeldung beim Anbieter.
* Erst **zwei gute Messungen hintereinander** beenden Beobachtung bzw.
  Stoerung (Entwarnung). Ein einzelner guter Wert setzt nichts zurueck.
* Fehlgeschlagene Messungen (Internet getrennt, Agent weg) zaehlen weder
  dafuer noch dagegen - einen Totalausfall meldet die Modem-Ueberwachung
  selbst. Latenz wird nur aufgezeichnet, nie gemeldet.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import alerts, background, journal, live, relay, vault
from .models import Agent, FritzDevice, LineCheck, LineSample, Notification, SnmpDevice, SnmpMetric

logger = logging.getLogger("rimperio.linecheck")

# Voreinstellungen eines neuen Checks
DEFAULT_INTERVAL_MIN = 30
DEFAULT_WINDOW_HOURS = 4.0
DEFAULT_THRESHOLD_PCT = 50
DEFAULT_TEST_SECONDS = 8
# Speedtest-Dienst (Schnittstelle von speed.cloudflare.com). Leer = Vorgabe des Agents.
DEFAULT_TEST_URL = os.getenv("RIMPERIO_SPEEDTEST_URL", "").strip()
# Bewertung
BAD_SHARE = 0.75            # so viel der Messungen seit Beginn muessen zu langsam sein
MIN_SAMPLES = 3             # und mindestens so viele gueltige Messungen
RECOVER_OK = 2              # so viele gute Messungen hintereinander beenden es
# Hausverkabelung: was ein Port bzw. WLAN laut FRITZ!Box hergibt (Anteil der Linkrate)
LAN_FACTOR = 0.9
WLAN_FACTOR = 0.5
# Zugangsarten, bei denen die Rate der Box die Leitung beschreibt
SYNC_ACCESS = ("dsl", "x_avm-de_fiber", "x_avm-de_cable", "fiber", "cable", "docsis", "pon", "gpon")
SAMPLE_RETENTION_DAYS = 90
LOOP_SECONDS = 60
PARALLEL = 4
# SNMP-Vorlage "dsl" (app/snmp_templates.py): Schluessel der Leitungsraten in Mbit/s
SNMP_TEMPLATE = "dsl"
REMOVED_TEXT = "Der Provider-Check wurde während der Messung entfernt."

_busy: Dict[int, bool] = {}
_agents_busy: Dict[int, bool] = {}


# =============================================================================
# Kleinkram
# =============================================================================
def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


def _mbps(bps: Any) -> Optional[float]:
    try:
        v = float(bps)
    except (TypeError, ValueError):
        return None
    return round(v / 1e6, 1) if v > 0 else None


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _local(dt: datetime) -> datetime:
    """UTC (ohne Zone, wie in der Datenbank) -> deutsche Ortszeit fuer Meldungen."""
    try:
        from zoneinfo import ZoneInfo
        return dt.replace(tzinfo=timezone.utc).astimezone(ZoneInfo("Europe/Berlin"))
    except Exception:                                               # defensiv: ohne Zeitzonendaten
        return dt


def fmt_mbps(v: Optional[float]) -> str:
    if v is None:
        return "–"
    s = f"{v:.0f}" if v >= 100 else f"{v:.1f}"
    return s.replace(".", ",") + " Mbit/s"


def fmt_duration(td: timedelta) -> str:
    minutes = int(td.total_seconds() // 60)
    h, m = divmod(minutes, 60)
    if h >= 48:
        return f"{h // 24} Tagen"
    if h:
        return f"{h} h {m} min" if m else f"{h} h"
    return f"{m} min"


# =============================================================================
# Bewertung (rein, ohne Datenbank - getestet in tests/test_linecheck.py)
# =============================================================================
def expected(booked_down: Optional[float], booked_up: Optional[float],
             sync_down: Optional[float], sync_up: Optional[float],
             local_limit: Optional[float] = None) -> Tuple[Optional[float], Optional[float], str]:
    """Was die Leitung liefern sollte (Mbit/s) - und woher das kommt."""
    down, up, basis = None, None, ""
    if booked_down or booked_up:
        down, up, basis = _num(booked_down), _num(booked_up), "contract"
    elif sync_down or sync_up:
        down, up, basis = _num(sync_down), _num(sync_up), "modem"
    if local_limit and (down or up):
        capped = False
        if down and down > local_limit:
            down, capped = local_limit, True
        if up and up > local_limit:
            up, capped = local_limit, True
        if capped:
            basis += "+local"
    return down, up, basis


def classify(down: Optional[float], up: Optional[float], exp_down: Optional[float],
             exp_up: Optional[float], threshold_pct: int) -> str:
    """ok | bad | unknown (keine Erwartung bekannt)."""
    if not exp_down and not exp_up:
        return "unknown"
    pct = max(1, min(int(threshold_pct or DEFAULT_THRESHOLD_PCT), 100)) / 100.0
    if exp_down and (down or 0) < exp_down * pct:
        return "bad"
    if exp_up and (up or 0) < exp_up * pct:
        return "bad"
    return "ok"


def assess(state: dict, verdict: str, now: datetime, bad_since: Optional[datetime],
           samples_since: List[Tuple[datetime, str]], window_hours: float,
           was_fault: bool) -> dict:
    """Neue Messung einordnen. Liefert {status, bad_since, ok_streak, fault, event}.

    ``samples_since``: (Zeitpunkt, Urteil) aller Messungen seit ``bad_since``
    (einschliesslich der neuen). ``event``: "fault" (jetzt melden),
    "recovered" (Entwarnung) oder "".
    """
    ok_streak = int(state.get("ok_streak") or 0)
    event = ""
    if verdict == "bad":
        ok_streak = 0
        bad_since = bad_since or now
    elif verdict == "ok":
        ok_streak += 1
        if bad_since and ok_streak >= RECOVER_OK:
            bad_since = None
    # error / skipped / unknown: nichts aendert sich

    fault = was_fault
    if bad_since is None:
        if was_fault:
            event = "recovered"
        fault = False
    else:
        valid = [v for t, v in samples_since if t >= bad_since and v in ("ok", "bad")]
        bad = sum(1 for v in valid if v == "bad")
        long_enough = now - bad_since >= timedelta(hours=window_hours or DEFAULT_WINDOW_HOURS)
        if not was_fault and long_enough and len(valid) >= MIN_SAMPLES and bad / len(valid) >= BAD_SHARE:
            fault, event = True, "fault"
    if fault:
        status = "fault"
    elif bad_since is not None:
        status = "degraded"
    elif verdict in ("ok", "bad"):
        status = "ok"
    else:
        # Messung ohne Urteil (Fehler, uebersprungen, kein Sollwert): Stand bleibt.
        prev = state.get("prev_status") or "unknown"
        status = prev if prev in ("ok", "unknown", "error") else "unknown"
        if verdict == "unknown":
            status = "unknown"
        elif verdict == "error" and prev in ("unknown", "error"):
            status = "error"
    return {"status": status, "bad_since": bad_since, "ok_streak": ok_streak, "fault": fault, "event": event}


def local_limit_from_hosts(hosts: List[dict], ip: str) -> Tuple[Optional[float], str]:
    """Wie schnell ist der messende Rechner an die Box angebunden (Heimnetz der FRITZ!Box)?"""
    if not ip:
        return None, ""
    for h in hosts or []:
        if h.get("ip") != ip:
            continue
        speed = _num(h.get("speed"))
        iface = (h.get("interface") or "").strip()
        if not speed:
            return None, iface
        wlan = "802.11" in iface or "wlan" in iface.lower()
        return round(speed * (WLAN_FACTOR if wlan else LAN_FACTOR), 1), iface
    return None, ""


# =============================================================================
# Modem: was sagt die Leitung?
# =============================================================================
def fritz_line(dev: FritzDevice) -> dict:
    """Leitung laut FRITZ!Box (aus dem letzten Zustand, alle 5 min frisch)."""
    st = dev.state or {}
    wan = st.get("wan") or {}
    access = (wan.get("access_type") or "").strip()
    out = {"access": access, "connected": wan.get("connection_status") == "Connected"
           if wan.get("connection_status") else None,
           "link": wan.get("link_status") or "", "external_ip": wan.get("external_ip") or "",
           "sync_down": None, "sync_up": None, "hosts": st.get("hosts") or []}
    if access.lower() in SYNC_ACCESS:
        out["sync_down"], out["sync_up"] = _mbps(wan.get("max_down_bps")), _mbps(wan.get("max_up_bps"))
    else:
        out["no_sync_reason"] = (f"Die Box geht über „{access}“ ins Internet – ihre Rate beschreibt nicht die "
                                 "Leitung des Anbieters. Bitte die Vertragswerte eintragen.") if access else ""
    return out


async def snmp_line(db: AsyncSession, dev: SnmpDevice) -> dict:
    """Leitung laut SNMP (Vorlage "DSL-Leitung": VDSL2-LINE-MIB bzw. ADSL-LINE-MIB)."""
    rows = (await db.execute(select(SnmpMetric).where(
        SnmpMetric.device_id == dev.id, SnmpMetric.key.like("dsl.%")))).scalars().all()
    vdsl = [r.value for r in rows if r.key.startswith("dsl.rate") and r.value]
    adsl_down = [r.value for r in rows if r.key.startswith("dsl.adsl_down") and r.value]
    adsl_up = [r.value for r in rows if r.key.startswith("dsl.adsl_up") and r.value]
    down = up = None
    if vdsl:
        # Je Leitung zwei Zeilen (Amt- und Kundenseite) - die groessere ist der Download.
        down = max(vdsl)
        up = min(vdsl) if len(vdsl) > 1 else None
    elif adsl_down or adsl_up:
        down = max(adsl_down) if adsl_down else None
        up = max(adsl_up) if adsl_up else None
    # Ob das Internet steht, sagt SNMP nicht - "down" hiesse nur: Box antwortet nicht per SNMP.
    out = {"access": "DSL" if (down or up) else "", "connected": None,
           "sync_down": round(down, 1) if down else None, "sync_up": round(up, 1) if up else None,
           "external_ip": "", "hosts": []}
    if not (down or up):
        out["no_sync_reason"] = ("Die Box nennt per SNMP keine Leitungsrate (Vorlage „DSL-Leitung“ ohne Werte). "
                                 "Bitte die Vertragswerte eintragen.")
    return out


def parse_addon(res: Optional[Dict[str, str]]) -> Optional[dict]:
    """Antwort von ``GetAddonInfos``: Byte-Zaehler (64 Bit, sonst 32) und aktuelle Raten."""
    if not res:
        return None

    def pick(*names: str) -> Optional[int]:
        for n in names:
            v = res.get(n)
            if v not in (None, ""):
                try:
                    return int(v)
                except ValueError:
                    continue
        return None

    rx = pick("NewX_AVM_DE_TotalBytesReceived64", "NewX_AVM-DE_TotalBytesReceived64", "NewTotalBytesReceived")
    tx = pick("NewX_AVM_DE_TotalBytesSent64", "NewX_AVM-DE_TotalBytesSent64", "NewTotalBytesSent")
    wide = res.get("NewX_AVM_DE_TotalBytesReceived64") or res.get("NewX_AVM-DE_TotalBytesReceived64")
    return {"rx": rx, "tx": tx, "wide": bool(wide),
            "rx_rate": pick("NewByteReceiveRate"), "tx_rate": pick("NewByteSendRate")}


def counter_rate(a: Optional[dict], b: Optional[dict], key: str, seconds: float) -> Optional[float]:
    """Mbit/s aus zwei Zaehlerstaenden (32-Bit-Ueberlauf beruecksichtigt)."""
    if not a or not b or a.get(key) is None or b.get(key) is None or seconds <= 0:
        return None
    delta = b[key] - a[key]
    if delta < 0:
        if a.get("wide"):
            return None                        # 64 Bit laeuft nicht ueber: Box neu gestartet
        delta += 2 ** 32
    return round(delta * 8 / seconds / 1e6, 1)


# =============================================================================
# Darstellung
# =============================================================================
def public(c: LineCheck, agent: Optional[Agent] = None) -> dict:
    st = c.state or {}
    return {"id": c.id, "name": c.name, "source": c.source, "fritz_id": c.fritz_id,
            "snmp_device_id": c.snmp_device_id, "agent_id": c.agent_id, "auto": bool(c.auto),
            "tenant_id": c.tenant_id, "removed": bool(c.removed),
            "enabled": bool(c.enabled), "interval_min": c.interval_min, "window_hours": c.window_hours,
            "threshold_pct": c.threshold_pct, "booked_down_mbps": c.booked_down_mbps,
            "booked_up_mbps": c.booked_up_mbps, "test_seconds": c.test_seconds, "test_url": c.test_url or "",
            "status": c.status, "text": st.get("text", ""), "hint": st.get("hint", ""),
            "last": st.get("last") or {}, "median": st.get("median") or {},
            "bad_since": _iso(c.bad_since), "fault_since": _iso(c.fault_since),
            "last_run_at": _iso(c.last_run_at), "last_ok_at": _iso(c.last_ok_at), "last_error": c.last_error,
            "next_run_at": _iso(next_run(c)),
            "agent": ({"id": agent.id, "hostname": agent.hostname, "version": agent.agent_version,
                       "ready": relay.speedtest_capable(agent.id) and _live(agent.id),
                       "live": _live(agent.id), "capable": relay.speedtest_capable(agent.id)}
                      if agent else None)}


def public_sample(s: LineSample) -> dict:
    return {"id": s.id, "ts": _iso(s.ts), "verdict": s.verdict, "down_mbps": s.down_mbps, "up_mbps": s.up_mbps,
            "ping_ms": s.ping_ms, "jitter_ms": s.jitter_ms, "expected_down_mbps": s.expected_down_mbps,
            "expected_up_mbps": s.expected_up_mbps, "sync_down_mbps": s.sync_down_mbps,
            "sync_up_mbps": s.sync_up_mbps, "detail": s.detail or {}, "error": s.error}


def _live(agent_id: int) -> bool:
    from . import agentwake
    return agentwake.is_live(agent_id)


def next_run(c: LineCheck) -> Optional[datetime]:
    if not c.enabled:
        return None
    interval = timedelta(minutes=max(5, c.interval_min or DEFAULT_INTERVAL_MIN))
    if c.last_run_at:
        return c.last_run_at + interval
    # Erster Lauf versetzt, damit nicht alle Leitungen gleichzeitig messen
    offset = timedelta(minutes=(c.id * 7) % max(5, c.interval_min or DEFAULT_INTERVAL_MIN))
    return (c.created_at or datetime.utcnow()) + min(offset, timedelta(minutes=5))


# =============================================================================
# Standard-Checks anlegen
# =============================================================================
async def sync_defaults(db: AsyncSession) -> int:
    """Jedes Modem bekommt seinen Check: FRITZ!Boxen und SNMP-Geraete mit Vorlage "DSL-Leitung"."""
    made = 0
    have_fritz = {r for (r,) in (await db.execute(select(LineCheck.fritz_id).where(
        LineCheck.fritz_id.is_not(None)))).all()}
    for dev in (await db.execute(select(FritzDevice))).scalars().all():
        if dev.id in have_fritz:
            continue
        db.add(LineCheck(name=dev.name, source="fritzbox", fritz_id=dev.id, tenant_id=dev.tenant_id,
                         auto=True, enabled=True))
        made += 1
    have_snmp = {r for (r,) in (await db.execute(select(LineCheck.snmp_device_id).where(
        LineCheck.snmp_device_id.is_not(None)))).all()}
    for dev in (await db.execute(select(SnmpDevice))).scalars().all():
        if dev.id in have_snmp or SNMP_TEMPLATE not in (dev.templates or []):
            continue
        db.add(LineCheck(name=dev.name, source="snmp", snmp_device_id=dev.id, tenant_id=dev.tenant_id,
                         auto=True, enabled=True))
        made += 1
    if made:
        await db.commit()
        logger.info("Provider-Check: %d Standard-Check(s) angelegt", made)
    return made


async def remove(db: AsyncSession, c: LineCheck) -> None:
    """Check samt Messungen entfernen. Haengt er an einem Modem, bleibt die Zeile
    als Merker stehen - sonst kaeme der Standard-Check in der naechsten Minute wieder."""
    for n in (await db.execute(select(Notification).where(
            Notification.category == "fritzbox", Notification.resolved_at.is_(None)))).scalars().all():
        if (n.data or {}).get("linecheck_id") == c.id:
            n.resolved_at = datetime.utcnow()
    alerts.forget(f"line:{c.id}")
    if not (c.fritz_id or c.snmp_device_id):
        await db.delete(c)
        return
    await db.execute(delete(LineSample).where(LineSample.check_id == c.id))
    c.removed, c.enabled, c.status, c.state = True, False, "unknown", {}
    c.bad_since = c.fault_since = c.last_run_at = c.last_ok_at = c.last_error = None


async def _gone(db: AsyncSession, check_id: int) -> bool:
    """Wurde der Check waehrend der Messung entfernt?"""
    return (await db.execute(select(LineCheck.removed).where(LineCheck.id == check_id))).scalar() is not False


async def agent_for(db: AsyncSession, c: LineCheck) -> Optional[Agent]:
    """Wer misst: der eingestellte Agent, sonst die Sonde der FRITZ!Box bzw. der SNMP-Poller."""
    if c.agent_id:
        return await db.get(Agent, c.agent_id)
    if c.source == "fritzbox" and c.fritz_id:
        dev = await db.get(FritzDevice, c.fritz_id)
        if dev and dev.via_agent_id:
            return await db.get(Agent, dev.via_agent_id)
    if c.source == "snmp" and c.snmp_device_id:
        dev = await db.get(SnmpDevice, c.snmp_device_id)
        if dev and dev.poller and dev.poller != "server":
            return (await db.execute(select(Agent).where(Agent.agent_uid == dev.poller))).scalars().first()
    return None


# =============================================================================
# Messen
# =============================================================================
async def _speed(agent_id: int, c: LineCheck, direction: str) -> dict:
    return await relay.speedtest(agent_id, url=c.test_url or DEFAULT_TEST_URL,
                                 seconds=c.test_seconds or DEFAULT_TEST_SECONDS, direction=direction)


async def measure(db: AsyncSession, c: LineCheck, agent: Agent) -> dict:
    """Eine Messung: Speedtest ueber den Agent, dazu die Leitung (und Zaehler) des Modems."""
    line: dict = {}
    fritz: Optional[FritzDevice] = None
    if c.source == "fritzbox" and c.fritz_id:
        fritz = await db.get(FritzDevice, c.fritz_id)
        if fritz is not None:
            line = fritz_line(fritz)
    elif c.source == "snmp" and c.snmp_device_id:
        dev = await db.get(SnmpDevice, c.snmp_device_id)
        if dev is not None:
            line = await snmp_line(db, dev)
    if line.get("connected") is False:
        return {"skipped": "Das Modem meldet keine Internetverbindung – das meldet die Überwachung des "
                           "Modems selbst, der Provider-Check misst erst wieder, wenn sie steht.", "line": line}

    counters: Dict[str, Any] = {}
    res_down: dict = {}
    res_up: dict = {}
    box_ok = False
    if fritz is not None and fritz.secret_id and not await vault.paused(db):
        # Mit den Zaehlern der Box: vorher, nach dem Download, nach dem Upload.
        from . import fritzprobe
        try:
            async with fritzprobe.opened(db, fritz) as box:
                async def addon() -> Optional[dict]:
                    r, _ = await box.try_soap(fritzprobe.SVC_WANCOMMON, "GetAddonInfos")
                    return parse_addon(r)
                counters["c0"] = await addon()
                box_ok = True
                res_down = await _speed(agent.id, c, "down")
                counters["c1"] = await addon()
                res_up = await _speed(agent.id, c, "up")
                counters["c2"] = await addon()
        except (fritzprobe.FritzError, vault.VaultError) as exc:
            counters["error"] = str(exc)[:300]
            if not box_ok:
                res_down = res_up = {}
    if not res_down and not res_up:
        both = await _speed(agent.id, c, "both")
        res_down = res_up = both
    return {"down": res_down, "up": res_up, "counters": counters, "line": line}


def build_sample(c: LineCheck, m: dict, agent: Optional[Agent]) -> Tuple[dict, str]:
    """Messung -> Werte einer Stichprobe und Urteil."""
    line = m.get("line") or {}
    down, up = m.get("down") or {}, m.get("up") or {}
    agent_down, agent_up = _mbps(down.get("down_bps")), _mbps(up.get("up_bps"))
    cnt = m.get("counters") or {}
    wan_down = counter_rate(cnt.get("c0"), cnt.get("c1"), "rx", float(down.get("down_seconds") or 0))
    wan_up = counter_rate(cnt.get("c1"), cnt.get("c2"), "tx", float(up.get("up_seconds") or 0))
    # Das Hoehere zaehlt: die Box sieht auch den Verkehr der anderen.
    eff_down = max([v for v in (agent_down, wan_down) if v is not None], default=None)
    eff_up = max([v for v in (agent_up, wan_up) if v is not None], default=None)
    local_ip = down.get("local_ip") or up.get("local_ip") or (agent.ip_address if agent else "") or ""
    limit, iface = local_limit_from_hosts(line.get("hosts") or [], local_ip)
    exp_down, exp_up, basis = expected(c.booked_down_mbps, c.booked_up_mbps,
                                       line.get("sync_down"), line.get("sync_up"), limit)
    error = (down.get("error") or up.get("error") or "").strip()
    if error and eff_down is None and eff_up is None:
        verdict = "error"
    else:
        verdict = classify(eff_down, eff_up, exp_down, exp_up, c.threshold_pct)
    bg = (cnt.get("c0") or {})
    detail = {"agent_down_mbps": agent_down, "agent_up_mbps": agent_up, "wan_down_mbps": wan_down,
              "wan_up_mbps": wan_up, "basis": basis, "local_limit_mbps": limit, "local_interface": iface,
              "local_ip": local_ip, "access": line.get("access") or "", "external_ip": line.get("external_ip") or "",
              "server": down.get("colo") or up.get("colo") or "",
              "background_down_mbps": _mbps((bg.get("rx_rate") or 0) * 8),
              "background_up_mbps": _mbps((bg.get("tx_rate") or 0) * 8)}
    if cnt.get("error"):
        detail["modem_error"] = cnt["error"]
    if not exp_down and not exp_up and line.get("no_sync_reason"):
        detail["hint"] = line["no_sync_reason"]
    ping = down.get("ping_ms") or up.get("ping_ms")
    jitter = down.get("jitter_ms") or up.get("jitter_ms")
    values = {"down_mbps": eff_down, "up_mbps": eff_up, "ping_ms": _num(ping), "jitter_ms": _num(jitter),
              "expected_down_mbps": exp_down, "expected_up_mbps": exp_up,
              "sync_down_mbps": line.get("sync_down"), "sync_up_mbps": line.get("sync_up"),
              "detail": {k: v for k, v in detail.items() if v not in (None, "")}, "error": error or None}
    return values, verdict


def _median(vals: List[Optional[float]]) -> Optional[float]:
    xs = [v for v in vals if v is not None]
    return round(statistics.median(xs), 1) if xs else None


def fault_text(c: LineCheck, samples: List[LineSample], since: datetime, now: datetime) -> str:
    """Klartext fuer die Meldung - so, dass er sich direkt an den Anbieter weitergeben laesst."""
    valid = [s for s in samples if s.verdict in ("ok", "bad")]
    bad = [s for s in valid if s.verdict == "bad"]
    md, mu = _median([s.down_mbps for s in valid]), _median([s.up_mbps for s in valid])
    last = samples[-1] if samples else None
    ed = last.expected_down_mbps if last else None
    eu = last.expected_up_mbps if last else None

    def share(v: Optional[float], e: Optional[float]) -> str:
        return f" ({round(v / e * 100)} %)" if v is not None and e else ""

    basis = ((last.detail or {}).get("basis") or "") if last else ""
    exp_from = "laut Vertrag" if basis.startswith("contract") else "laut Modem"
    lines = [f"Die Internetleitung „{c.name}“ liefert seit {fmt_duration(now - since)} deutlich weniger "
             f"als erwartet (Schwelle {c.threshold_pct} %).",
             f"Download: Median {fmt_mbps(md)} von {fmt_mbps(ed)} {exp_from}{share(md, ed)}",
             f"Upload: Median {fmt_mbps(mu)} von {fmt_mbps(eu)} {exp_from}{share(mu, eu)}"]
    if last and (last.sync_down_mbps or last.sync_up_mbps):
        acc = (last.detail or {}).get("access") or ""
        lines.append(f"Leitung laut Modem: {fmt_mbps(last.sync_down_mbps)} / {fmt_mbps(last.sync_up_mbps)}"
                     + (f" ({acc})" if acc else ""))
    pings = _median([s.ping_ms for s in valid])
    if pings is not None:
        lines.append(f"Ping: Median {str(pings).replace('.', ',')} ms")
    lines.append(f"Messungen seit {_local(since).strftime('%d.%m. %H:%M')} Uhr: {len(valid)}, "
                 f"davon {len(bad)} zu langsam.")
    if last and (last.detail or {}).get("external_ip"):
        lines.append(f"Externe IP: {last.detail['external_ip']}")
    return "\n".join(lines)


async def run(db: AsyncSession, c: LineCheck, manual: bool = False) -> dict:
    """Messen, speichern, bewerten, melden."""
    now = datetime.utcnow()
    c.last_run_at = now
    agent = await agent_for(db, c)
    st = dict(c.state or {})
    if agent is None:
        c.status, c.last_error = "error", "Kein Agent zum Messen: in den Einstellungen des Checks einen " \
                                         "RIMPERIO-Agent im Netz des Modems wählen."
        st["hint"] = c.last_error
        c.state = st
        await db.commit()
        return {"ok": False, "error": c.last_error}
    # Vor der Messung (rund 30 s) festschreiben - sonst haelt sie die Zeile gesperrt
    # und Aendern oder Entfernen wartet so lange.
    await db.commit()
    try:
        with live.watch("network", f"line:{c.id}", "Leitung messen", target=c.name, tenant_id=c.tenant_id, link=f"/devices/linechecks/{c.id}") as seen:
            seen.say(f"Speedtest über {agent.hostname}, rund 30 Sekunden …")
            m = await measure(db, c, agent)
            down, up = _mbps((m.get("down") or {}).get("down_bps")), _mbps((m.get("up") or {}).get("up_bps"))
            seen.finish("done", m.get("skipped") or f"Download {fmt_mbps(down)}, Upload {fmt_mbps(up)}")
    except relay.RelayError as exc:
        if await _gone(db, c.id):
            return {"ok": False, "error": REMOVED_TEXT}
        c.last_error = str(exc)
        st["hint"] = c.last_error
        if c.status in ("unknown", "error"):
            c.status = "error"
        c.state = st
        db.add(LineSample(check_id=c.id, ts=now, verdict="error", error=str(exc)[:1000]))
        await db.commit()
        return {"ok": False, "error": c.last_error}

    if await _gone(db, c.id):
        return {"ok": False, "error": REMOVED_TEXT}
    if m.get("skipped"):
        sample = LineSample(check_id=c.id, ts=now, verdict="skipped", error=m["skipped"][:1000],
                            sync_down_mbps=(m.get("line") or {}).get("sync_down"),
                            sync_up_mbps=(m.get("line") or {}).get("sync_up"))
        verdict = "skipped"
    else:
        values, verdict = build_sample(c, m, agent)
        sample = LineSample(check_id=c.id, ts=now, verdict=verdict, **values)
    db.add(sample)
    await db.flush()

    since = c.bad_since or now
    rows = (await db.execute(select(LineSample).where(
        LineSample.check_id == c.id, LineSample.ts >= since).order_by(LineSample.ts))).scalars().all()
    if sample not in rows:
        rows.append(sample)
    st["prev_status"] = c.status
    res = assess(st, verdict, now, c.bad_since, [(s.ts, s.verdict) for s in rows],
                 c.window_hours or DEFAULT_WINDOW_HOURS, c.status == "fault")
    old_status = c.status
    c.bad_since = res["bad_since"]
    st["ok_streak"] = res["ok_streak"]
    if verdict == "error":
        c.last_error = sample.error
        st["hint"] = sample.error or ""
    elif verdict == "skipped":
        st["hint"] = sample.error or ""
    else:
        c.last_error = None
        c.last_ok_at = now
        st["hint"] = (sample.detail or {}).get("hint", "")
        if verdict == "unknown":
            st["hint"] = st["hint"] or ("Kein Sollwert bekannt: Das Modem nennt keine Leitungsrate – bitte die "
                                        "Vertragswerte eintragen. Bis dahin zeichnet RIMPERIO nur auf.")
    st["last"] = public_sample(sample)
    recent = (await db.execute(select(LineSample).where(
        LineSample.check_id == c.id, LineSample.ts >= now - timedelta(hours=24),
        LineSample.verdict.in_(("ok", "bad"))).order_by(LineSample.ts))).scalars().all()
    st["median"] = {"down_mbps": _median([s.down_mbps for s in recent]),
                    "up_mbps": _median([s.up_mbps for s in recent]),
                    "ping_ms": _median([s.ping_ms for s in recent]), "count": len(recent)}
    c.status = res["status"]
    if c.status == "fault":
        st["text"] = fault_text(c, [s for s in rows if c.bad_since and s.ts >= c.bad_since], c.bad_since or now, now)
    elif c.status == "degraded":
        st["text"] = (f"Zu langsam seit {fmt_duration(now - c.bad_since)} – gemeldet wird erst nach "
                      f"{str(c.window_hours).rstrip('0').rstrip('.').replace('.', ',')} h.")
    else:
        st["text"] = ""
    c.state = st

    link = f"/devices/linechecks/{c.id}"
    if res["event"] == "fault":
        c.fault_since = now
        journal.fire(category="agent", event="linecheck.fault", level="warning", target=c.name,
                     message=f"Provider-Störung: {c.name}")
        await db.commit()
        await alerts.dispatch("provider_fault", f"RIMPERIO: Provider-Störung – „{c.name}“", st["text"],
                              level="critical", key=f"line:{c.id}",
                              detail={"link": link, "linecheck_id": c.id})
    elif res["event"] == "recovered":
        dur = fmt_duration(now - c.fault_since) if c.fault_since else ""
        c.fault_since = None
        journal.fire(category="agent", event="linecheck.recovered", level="info", target=c.name,
                     message=f"Provider-Störung behoben: {c.name}")
        await db.commit()
        alerts.forget(f"line:{c.id}")
        await alerts.dispatch("recovered", f"RIMPERIO: Leitung „{c.name}“ wieder in Ordnung",
                              (f"Die Störung dauerte {dur}. " if dur else "")
                              + f"Letzte Messung: {fmt_mbps(sample.down_mbps)} / {fmt_mbps(sample.up_mbps)}.",
                              level="info", key=f"line-ok:{c.id}", detail={"link": link, "linecheck_id": c.id})
    else:
        await db.commit()
    if old_status != c.status:
        logger.info("Provider-Check %s: %s -> %s", c.name, old_status, c.status)
    return {"ok": verdict in ("ok", "bad", "unknown"), "verdict": verdict, "sample": public_sample(sample),
            "status": c.status}


# =============================================================================
# Takt
# =============================================================================
async def _run_one(check_id: int, agent_id: Optional[int]) -> None:
    from .database import async_session
    try:
        async with async_session() as db:
            c = await db.get(LineCheck, check_id)
            if c is not None and c.enabled:
                await run(db, c)
    except Exception as exc:                                        # defensiv
        logger.warning("Provider-Check %s: %s", check_id, exc)
    finally:
        _busy.pop(check_id, None)
        if agent_id:
            _agents_busy.pop(agent_id, None)


async def tick() -> None:
    from .database import async_session
    async with async_session() as db:
        await sync_defaults(db)
        now = datetime.utcnow()
        checks = (await db.execute(select(LineCheck).where(LineCheck.enabled.is_(True)))).scalars().all()
        for c in sorted(checks, key=lambda x: next_run(x) or now):
            if sum(1 for v in _busy.values() if v) >= PARALLEL:
                break
            due = next_run(c)
            if _busy.get(c.id) or due is None or due > now:
                continue
            agent = await agent_for(db, c)
            if agent is not None and _agents_busy.get(agent.id):
                continue                                 # ein Test je Leitung/Agent zur Zeit
            if agent is not None and not (relay.speedtest_capable(agent.id) and _live(agent.id)):
                # Agent gerade nicht da oder zu alt: nicht im Minutentakt scheitern.
                c.last_run_at = now
                st = dict(c.state or {})
                st["hint"] = (f"Agent „{agent.hostname}“ ist nicht verbunden." if not _live(agent.id) else
                              f"Agent „{agent.hostname}“ kann die Leitung noch nicht messen – bitte auf "
                              f"Version 0.23.0 oder neuer aktualisieren.")
                c.state = st
                if c.status == "unknown":
                    c.status = "error"
                await db.commit()
                continue
            _busy[c.id] = True
            if agent is not None:
                _agents_busy[agent.id] = True
            background.spawn(_run_one(c.id, agent.id if agent else None))


async def cleanup() -> None:
    from .database import async_session
    async with async_session() as db:
        await db.execute(delete(LineSample).where(
            LineSample.ts < datetime.utcnow() - timedelta(days=SAMPLE_RETENTION_DAYS)))
        await db.commit()


async def ensure_schema() -> None:
    from . import schema
    from .database import Base, engine
    from .models import LINE_TABLES
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=LINE_TABLES))
            await schema.add_columns(conn, "line_checks", ("removed BOOLEAN NOT NULL DEFAULT FALSE",))
        logger.info("Provider-Check-Schema bereit")
    except Exception as exc:                                        # defensiv
        logger.error("Provider-Check-Schema nicht angelegt: %s", exc)


async def loop() -> None:
    from . import modules
    await asyncio.sleep(90 + random.randint(0, 30))
    last_cleanup = datetime.min
    while True:
        await modules.wait_active("rmm")
        try:
            await tick()
            if datetime.utcnow() - last_cleanup > timedelta(hours=6):
                await cleanup()
                last_cleanup = datetime.utcnow()
        except Exception as exc:                                    # defensiv
            logger.error("Provider-Check-Takt: %s", exc)
        await asyncio.sleep(LOOP_SECONDS)
