# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.08.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - NAS-Updates: Stufen (Grundpatch/Wichtig/Kritisch) und Dienste-Check
# ==============================================================================
"""Welche NAS-Updates laufen von selbst, welche brauchen eine Freigabe - und
woran sieht RIMPERIO, dass ein Update wirklich passt?

**Drei Stufen**, wie im Patchmanagement der Rechner (app/patchmgmt.py):

- ``normal``    *Grundpatch*: Pakete aus dem Paketzentrum, kleine DSM-Updates
                („Update 3 → Update 4“ derselben Version), gewöhnliche Container
                und TrueNAS-Apps. Laufen im Wartungsfenster von selbst.
- ``important`` *Wichtig*: neue Unterversion der Firmware (DSM 7.2.1 → 7.2.2,
                TrueNAS 25.04.1 → 25.04.2). Läuft ebenfalls von selbst; eine
                Freigabe braucht es nur, wenn das letzte Update desselben Teils
                auf diesem NAS fehlschlug oder den Dienste-Check nicht bestand.
- ``critical``  *Kritisch*: Hauptversion der Firmware (DSM 7 → 8), Datenbank-,
                Webserver- und Anmelde-Container, und was in „nie automatisch“
                steht. Nie ohne Freigabe.

Schlug ein Update fehl oder bestand es den Dienste-Check nicht, braucht das
nächste Update desselben Pakets (bzw. der Firmware, des Containers) eine
Freigabe - bis eines wieder durchläuft.

**Dienste-Check.** Vor dem Update merkt sich RIMPERIO, welche Pakete laufen,
welche Container laufen und wie die Volumes stehen. Nach dem Update (bei DSM nach
dem Neustart) muss alles, was vorher lief, wieder laufen - das aktualisierte
Paket vorneweg. Erst dann gilt das Update als *bestätigt*. Pakete und Container
brauchen nach einem Update etwas, bis sie wieder laufen; RIMPERIO prüft darum
mehrmals, bis zur eingestellten Frist (Standard 5 min, nach einem DSM-Neustart
15 min).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

TIERS = ("normal", "important", "critical")
TIER_LABEL = {"normal": "Grundpatch", "important": "Wichtig", "critical": "Kritisch"}
TIER_HINT = {
    "normal": "läuft im Wartungsfenster von selbst",
    "important": "läuft von selbst – Freigabe nur nach einem Fehlschlag",
    "critical": "nie ohne Freigabe",
}
AREAS = ("packages", "containers", "dsm")
AREA_LABEL = {"packages": "Paket", "containers": "Container", "dsm": "Firmware"}
AREA_MODES = ("off", "notify", "auto")

# Stand der Voreinstellungen: bis 0.16 standen DSM, Pakete und Container auf
# „nur melden“ - jedes Paket-Update kam als Rückfrage. Ab REV 2 laufen sie nach
# Stufe (siehe upgrade_automation).
AUTOMATION_REV = 2

DEFAULT_AUTOMATION: Dict[str, Any] = {
    "rev": AUTOMATION_REV,
    "dsm": "auto",              # off | notify | auto (auto = nach Stufe)
    "packages": "auto",         # off | notify | auto
    "containers": "auto",       # off | notify | auto - Container-Images (Container Manager, TrueNAS-Apps)
    "dsm_major": False,         # Hauptversionen (7.2 -> 8.0) wie „Wichtig“ statt „Kritisch“ behandeln
    "days": [0, 1, 2, 3, 4, 5, 6],  # 0 = Montag … 6 = Sonntag
    "start": "03:00",
    "duration_min": 180,
    "tz": "Europe/Berlin",
    "exclude": [],              # Paket-IDs, die nie automatisch aktualisiert werden (-> Kritisch)
    "container_exclude": [],    # Container-/App-Namen, die nie automatisch aktualisiert werden (-> Kritisch)
    "container_recreate": False,  # Synology: einzelne Container (ohne Projekt) loeschen und neu anlegen
    "backup_config_first": True,
    "service_check": True,      # nach jedem Update pruefen, ob alles wieder laeuft
    "check_minutes": 5,         # so lange warten Pakete/Container auf ihren Start (nach DSM: das Dreifache)
    "escalate_failed": True,    # nach einem Fehlschlag braucht das naechste Update eine Freigabe
}

# Container, die nie ohne Freigabe laufen (wie im Patchmanagement: Datenbanken,
# Webserver/Reverse-Proxys, Anmeldung und Zugang).
_RX_CRITICAL_IMAGE = re.compile(
    r"(?i)(^|/)(postgres|postgresql|postgis|pgvector|timescaledb|mariadb|mysql|percona-server|mongo|mongodb|redis|valkey|"
    r"keydb|influxdb|elasticsearch|opensearch|couchdb|clickhouse-server|cassandra|neo4j|nginx|nginx-proxy-manager|"
    r"httpd|caddy|traefik|haproxy|swag|zoraxy|cloudflared|keycloak|authelia|authentik|vaultwarden|lldap|openldap|"
    r"wg-easy|wireguard|openvpn|headscale|tailscale|guacamole|guacd)([:@/]|$)|goauthentik/|bitwarden/")

RUNNING = ("running", "start", "started", "healthy", "active", "up")


def upgrade_automation(raw: Optional[dict]) -> Tuple[dict, bool]:
    """Gespeicherte Automatik auf den heutigen Stand. „Nur melden“ aus den alten
    Voreinstellungen wird „nach Stufe installieren“ - wer „aus“ gewählt hat,
    behält es. Liefert (Automatik, geändert?)."""
    raw = dict(raw or {})
    if int(raw.get("rev") or 1) >= AUTOMATION_REV:
        return raw, False
    for area in AREAS:
        if raw.get(area, "notify") == "notify":
            raw[area] = "auto"
    raw["rev"] = AUTOMATION_REV
    return raw, True


def effective(raw: Optional[dict]) -> dict:
    return {**DEFAULT_AUTOMATION, **upgrade_automation(raw)[0]}


def version_key(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def firmware_step(current: str, available: str, major_flag: bool = False) -> str:
    """small | minor | major - wie groß ist der Firmware-Schritt?

    DSM: „DSM 7.2.2-72806 Update 3“ → „… Update 4“ ist klein (gleiche Version
    und Build), 7.2.1 → 7.2.2 eine Unterversion, 7.x → 8.x eine Hauptversion.
    TrueNAS: 25.04.1 → 25.04.2 Unterversion, 24.10 → 25.04 Hauptversion."""
    cur, new = version_key(current), version_key(available)
    if major_flag or (cur and new and cur[0] != new[0]):
        return "major"
    if len(cur) >= 4 and len(new) >= 4 and cur[:4] == new[:4]:
        return "small"
    if len(cur) >= 2 and len(new) >= 2 and cur[:2] != new[:2] and cur[0] >= 20:
        return "major"                                  # TrueNAS: 24.10 -> 25.04
    return "minor"


def key_of(area: str, ident: str) -> str:
    return f"{area}:{ident}"


def classify(area: str, item: dict, auto: dict, firmware: str = "", vendor: str = "synology") -> Tuple[str, str]:
    """(Stufe, Begründung) eines anstehenden Updates."""
    if area == "packages":
        if item.get("id") in (auto.get("exclude") or []):
            return "critical", "steht unter „nie automatisch“"
        return "normal", "Paket aus dem Paketzentrum"
    if area == "containers":
        if item.get("name") in (auto.get("container_exclude") or []):
            return "critical", "steht unter „nie automatisch“"
        if _RX_CRITICAL_IMAGE.search(item.get("image") or ""):
            return "critical", "Datenbank, Webserver oder Anmeldung"
        return "normal", "gewöhnlicher Container" if vendor != "truenas" else "App"
    step = firmware_step(firmware, item.get("version") or "", bool(item.get("major")))
    if step == "major":
        if auto.get("dsm_major"):
            return "important", "Hauptversion (laut Einstellung automatisch)"
        return "critical", "Hauptversion"
    if step == "small":
        return "normal", "kleines Update derselben Version"
    return "important", "neue Unterversion"


def plan(updates: Optional[dict], auto: dict, state: Optional[dict], firmware: str = "",
         vendor: str = "synology") -> List[dict]:
    """Alle anstehenden Updates mit Stufe, Begründung und ob sie eine Freigabe brauchen."""
    updates, state = updates or {}, state or {}
    failed = state.get("_upd_failed") or {}
    approved = state.get("_upd_approved") or {}
    out: List[dict] = []

    def add(area: str, ident: str, name: str, cur: str, new: str, item: dict) -> None:
        tier, reason = classify(area, item, auto, firmware, vendor)
        key = key_of(area, ident)
        prev = failed.get(key)
        escalated = bool(prev) and tier != "critical" and auto.get("escalate_failed", True)
        if escalated:
            tier = "important"
            reason = f"letztes Update fehlgeschlagen ({prev.get('error') or 'Dienste-Check'}) – braucht eine Freigabe"
        needs = tier == "critical" or escalated
        mode = auto.get(area, "auto")
        out.append({"area": area, "id": ident, "key": key, "name": name, "installed": cur, "available": new,
                    "tier": tier, "tier_label": TIER_LABEL[tier], "reason": reason, "escalated": escalated,
                    "needs_approval": needs, "approved": approved.get(key) == new,
                    "auto": mode == "auto" and (not needs or approved.get(key) == new), "mode": mode})

    dsm = updates.get("dsm") or {}
    if dsm.get("available"):
        add("dsm", "firmware", "DSM" if vendor == "synology" else "Firmware", firmware, dsm.get("version", ""), dsm)
    for p in updates.get("packages") or []:
        add("packages", p["id"], p.get("name") or p["id"], p.get("installed", ""), p.get("available", ""), p)
    for c in updates.get("containers") or []:
        add("containers", c["name"], c["name"], c.get("version", ""),
            c.get("available") or c.get("digest") or "neues Image", c)
    return out


def fingerprint(items: List[dict]) -> str:
    return "|".join(sorted(f"{i['key']}={i['available']}" for i in items))


# -----------------------------------------------------------------------------
# Dienste-Check
# -----------------------------------------------------------------------------
def _running(status: Any) -> bool:
    return str(status or "").lower() in RUNNING


def snapshot_from(packages: List[dict], containers: Optional[dict], volumes: List[dict],
                  services: Optional[Dict[str, str]] = None) -> dict:
    """Was läuft gerade? Pakete, Container (bzw. Apps), Volumes, Dienste (TrueNAS)."""
    return {
        "at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "packages": {str(p.get("id")): str(p.get("status") or "").lower() for p in packages or [] if p.get("id")},
        "names": {str(p.get("id")): str(p.get("name") or p.get("id")) for p in packages or [] if p.get("id")},
        "containers": {str(c.get("name")): str(c.get("status") or "").lower()
                       for c in ((containers or {}).get("items") or []) if c.get("name")},
        "volumes": {str(v.get("id") or v.get("name")): str(v.get("status") or "").lower()
                    for v in volumes or [] if (v.get("id") or v.get("name"))},
        "services": {k: str(v).lower() for k, v in (services or {}).items()},
    }


def compare(before: Optional[dict], after: Optional[dict], focus: Optional[List[str]] = None,
            updated_containers: Optional[List[str]] = None) -> List[str]:
    """Was lief vorher und läuft jetzt nicht mehr? Leere Liste = Dienste-Check bestanden.

    ``focus`` sind die aktualisierten Pakete: Lief eines davon vorher, muss es
    wieder laufen; fehlt es nach dem Update ganz, ist das ebenfalls ein Fehler."""
    if not after:
        return ["Zustand nach dem Update nicht lesbar – Dienste nicht prüfbar"]
    out: List[str] = []
    if not before:
        # Stand vorher unbekannt: wenigstens das Aktualisierte muss laufen.
        ap, ac = after.get("packages") or {}, after.get("containers") or {}
        names = after.get("names") or {}
        for pid in focus or []:
            if pid in ap and not _running(ap[pid]):
                out.append(f"Paket {names.get(pid, pid)} läuft nach dem Update nicht ({ap[pid] or 'unbekannt'})")
        for name in updated_containers or []:
            if name in ac and not _running(ac[name]):
                out.append(f"Container {name} läuft nach dem Update nicht ({ac[name] or 'unbekannt'})")
        for vid, st in (after.get("volumes") or {}).items():
            if st and st not in ("normal", "background"):
                out.append(f"Volume {vid}: {st}")
        return out
    names = {**(before.get("names") or {}), **(after.get("names") or {})}
    bp, ap = before.get("packages") or {}, after.get("packages") or {}
    for pid in focus or []:
        if pid in bp and pid not in ap:
            out.append(f"Paket {names.get(pid, pid)} ist nach dem Update nicht mehr installiert")
    for pid, st in bp.items():
        if _running(st) and pid in ap and not _running(ap[pid]):
            out.append(f"Paket {names.get(pid, pid)} läuft nicht mehr ({ap[pid] or 'unbekannt'})")
    bc, ac = before.get("containers") or {}, after.get("containers") or {}
    for name, st in bc.items():
        if _running(st):
            if name not in ac:
                out.append(f"Container {name} fehlt nach dem Update")
            elif not _running(ac[name]):
                out.append(f"Container {name} läuft nicht mehr ({ac[name] or 'unbekannt'})")
    for name in updated_containers or []:
        if name not in bc and name in ac and not _running(ac[name]):
            out.append(f"Container {name} läuft nach dem Update nicht ({ac[name] or 'unbekannt'})")
    bv, av = before.get("volumes") or {}, after.get("volumes") or {}
    for vid, st in bv.items():
        if st in ("normal", "background") and vid in av and av[vid] not in ("normal", "background"):
            out.append(f"Volume {vid}: {av[vid]}")
    bs, as_ = before.get("services") or {}, after.get("services") or {}
    for svc, st in bs.items():
        if _running(st) and svc in as_ and not _running(as_[svc]):
            out.append(f"Dienst {svc} läuft nicht mehr ({as_[svc]})")
    return out


def record_result(state: Optional[dict], keys: List[Tuple[str, str]], ok: bool, error: str = "",
                  job_id: Optional[int] = None) -> dict:
    """Ergebnis je Update merken: bestätigt (Dienste-Check bestanden) oder fehlgeschlagen.
    keys: (Schlüssel, Version)."""
    st = dict(state or {})
    failed = dict(st.get("_upd_failed") or {})
    verified = dict(st.get("_upd_verified") or {})
    approved = dict(st.get("_upd_approved") or {})
    now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    for key, version in keys:
        approved.pop(key, None)
        if ok:
            failed.pop(key, None)
            verified[key] = {"version": version, "at": now, "job_id": job_id}
        else:
            failed[key] = {"version": version, "at": now, "error": (error or "")[:300], "job_id": job_id}
    st["_upd_failed"], st["_upd_verified"], st["_upd_approved"] = failed, verified, approved
    return st
