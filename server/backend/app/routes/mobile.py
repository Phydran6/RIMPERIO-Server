# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Schlanke API fuer die Handy-App
# ==============================================================================
"""
Eine eigene Schnittstelle fuer die App unter `/api/app`.

Warum nicht einfach die vorhandene? Weil eine App andere Sorgen hat als ein
Browser im gleichen Netz:

* **Wenig Daten.** Ueber Mobilfunk zaehlt jedes Kilobyte. Die Antworten hier
  tragen nur, was auf dem Bildschirm landet - keine Rohzeilen, solange sie
  niemand aufklappt.
* **Blaettern per Cursor statt per Seite.** Bei `page=42` verschiebt sich alles,
  sobald waehrenddessen neue Logs eintreffen: man sieht Zeilen doppelt oder
  ueberspringt welche. Mit `before_id` passiert das nicht.
* **Nachlaufen statt neu laden.** `since_id` liefert nur, was seit dem letzten
  Blick dazugekommen ist.
* **Lesbare Logs.** Die Rohzeile ist auf einem Handy unbrauchbar. Deshalb kommt
  jede Zeile hier durch den Anzeige-Parser (`logparse`) und bringt eine
  Zusammenfassung und ein paar Abzeichen mit.
* **Ein Aufruf beim Start.** `/bootstrap` beantwortet auf einen Schlag, was die
  App zum Aufbauen der Oberflaeche braucht.

Die Anmeldung ist dieselbe wie ueberall: Bearer-Token aus `/api/auth/login`
bzw. dem QR-Code-Weg.
"""

import logging
from datetime import datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import guests, loghandling, logparse, logquery, modules, public_url, tenancy
from ..auth import get_current_admin, get_current_user
from ..branding import load_config as load_branding
from ..config import settings
from ..database import get_db
from ..models import AGENT_SLIM, Agent, Log, Setting

logger = logging.getLogger("rimperio.mobile")

router = APIRouter(prefix="/api/app", tags=["Mobile App"])

# Was die App an Funktionen erwarten darf. Aeltere App-Versionen koennen daran
# ablesen, was dieser Server kann, statt es auszuprobieren.
API_LEVEL = 4
CAPABILITIES = [
    "modules",           # ab 0.88.0: server.modules in /bootstrap - welche von rmm, mdm, logs laufen
    "live",              # ab 0.98.0: Live zusehen - GET /api/live (was läuft, `about`=mdm:12|nas:3|agent:<uid> ...) und
                         # GET /api/live/{id}?after=&mark= (Protokoll in Teilen)
    "tenants",           # Mandanten: X-Rimperio-Tenant, bootstrap.tenancy (Gaeste ab 0.80.0:
                         # is_provider=false, "tenants" = wohin sie umschalten koennen)
    "notifications",     # /api/app/notifications - Eingang (Freigaben, Fehlschlaege)
    "patch-approvals",   # Updates freigeben/ablehnen inkl. KI-Einschaetzung
    "patch-runs",        # Laeufe ansehen, zurueckrollen
    "patch-install",     # sofort installieren
    "patch-installable", # freigegebene/automatische Updates je Rechner/Container installieren
    "docker-updates",    # Container-Updates wie Watchtower
    "container-config",  # ab 0.39.0: Compose-Anpassung der Zusatzdienste: GET/PUT
                         # /api/app/server/containers/{component}/config, POST .../config/check
    "snmp-status",       # SNMP-Geraete und Probleme
    "ai-connections",    # ab 0.51.0: mehrere KIs - Auswahl je Anfrage (`connection` in /api/ai/analyze,
                         # /api/app/chat[/jobs]), `connections`/`chain` in den Status-Antworten,
                         # Ausweichen (Claude-Limit -> andere KI) mit `connection_name`/`fallback_note`
    "cursor-paging",     # before_id / since_id statt Seitenzahlen
    "parsed-logs",       # Zusammenfassung und Abzeichen pro Zeile
    "log-explain",       # Klartext, Kategorie und Hinweis je Zeile (logexplain)
    "log-handling",      # /api/log-handling: Rauschen, Sperrregeln, Aufbewahrung
    "log-tail",          # Nachlaufen ohne vollstaendiges Neuladen
    "device-summary",
    "family",            # ab 0.67.0: Kindersicherung - /api/family (Kinder, Regeln, Pause, Extrazeit, Wuensche)
    "mdm-android-app",   # ab 0.82.0: Einladung `channel: app` (Android ohne Arbeitsprofil)
    "mdm-invite",        # ab 0.84.0: Family nie mit Arbeitsprofil; GET /api/mdm/enrollments/options (was es zur Auswahl gibt),
                         # POST .../{id}/resend (neuer Link, auf Wunsch per E-Mail), `replaces` (Arbeitsprofil umstellen),
                         # Geraet umbenennen (`name` in PUT /api/mdm/devices/{id})
    "mdm-controls",      # ab 0.85.0: Einstellungen eines Android-Handys: GET/PUT /api/mdm/devices/{id}/controls,
                         # GET .../controls/raw (alle Werte), POST .../controls/copy (auf andere Handys uebertragen)
    "mdm-data-backup",   # ab 0.86.0: Kontakte, Kalender, Anrufliste, Hintergrundbild, Einstellungen: GET /api/mdm/devices/{id}/data,
                         # POST /api/mdm/data/{id}/restore; alle Dateien (settings.backup_all_files); Umzug auf ein anderes
                         # Handy: GET/POST /api/mdm/devices/{id}/transfer
    "mdm-sms-backup",    # ab 0.87.0: SMS als weitere Art (`sms`). Zurueck geht es am Handy weiter (`attended`)
    "mdm-areas",         # ab 0.70.0: Enterprise oder Family (org.settings.mode), `child` je Geraet
    "mdm-app-backup",    # ab 0.70.0: App-Sicherungen - /api/mdm/backups, /api/mdm/devices/{id}/backups
    "mdm",               # ab 0.65.0: Mobilgeraete - /api/mdm (Uebersicht, Geraete, Befehle, Freigaben)
    "severity-filter",
    "search",
    "device-push",       # Geraeteschluessel fuer die Hintergrundabfrage (laeuft nicht nach 24 h ab)
    "server-update",     # RIMPERIO selbst aktualisieren
    "service-status",    # /api/health/services - Dienste des Servers mit Ampel
    "pve-updates",       # /api/pve/updates - Proxmox-Knoten aktualisieren
    "pve-patching",      # /api/pve/patching, /api/pve/hosts/{id}/patch - rollierend, Zeitplan
    "pve-console",       # /api/pve/console/ws - Konsole Knoten/LXC/VM
    "remote-console",    # Befehle auf Rechnern (Linux als rimperio, Windows PowerShell)
    "live-shell",        # Live-Shell ueber den Agent-Tunnel: POST /api/remote/{uid}/sessions
                         # (kind=shell), dann WS /api/remote/sessions/{id}/shell (Ticket "console")
    "rdp",               # RDP-Verbindung zu Windows-Rechnern
    "rdp-tunnel",        # RDP-App des Handys durch den Agent-Tunnel (POST /remote/{uid}/rdp/tunnel, WS .../tcp)
    "db-updates",        # /api/db-updates - Datenbank-Updates mit Probelauf
    "patch-tiers",       # Updates mit Stufe (normal/important/critical) und Dringlichkeit (immediate/soon/low)
    "system-list",       # /api/patching/systems - Systemliste je Rechner erkennen und bestaetigen
    "system-rating",     # ab 0.73.0: je Eintrag "important", "suggested", "source" (rule|ai|manual|default), "reason";
                         # beim Bestaetigen "include" fuer ausdruecklich angehakte
    "rmm-alerts",        # /api/rmm/alerts?state=open, .../{id}/ack, /unack, /resolve, /alerts/ack;
                         # RAID je Rechner: /api/rmm/agents/{uid}/raid, Uebersicht /api/rmm/raid
    "rmm-hardware",      # Specs und Hardware-Zustand je Rechner: /api/rmm/agents/{uid}/hardware,
                         # Asset-Liste /api/rmm/specs
    "rmm-vulns",         # Schwachstellen: /api/rmm/agents/{uid}/vulns, Uebersicht /api/rmm/vulns
    "rmm-vulns-autofix", # ab 0.38.0: automatische Behebung - je Pruefung/Luecke ``fix`` (Stand, Hinweis),
                         # Zusammenfassung fixing/fixed/needs_you; POST /api/rmm/agents/{uid}/vulns/fix {"key"}
    "hypervisors",       # ab 0.36.0: Hypervisor-Ueberwachung (Proxmox VE, Hyper-V): /api/hypervisors,
                         # /api/hypervisors/{key}, .../history?obj=&hours=, .../refresh (Admin)
    "hypervisors-vmware",  # ab 0.40.0: VMware vCenter/ESXi in /api/hypervisors (platform "vmware": Sensoren,
                           # vCenter-Alarme, Lizenzen, Cluster mit HA/DRS, Appliance-Zustand, Ereignisse)
    "ai-analysis",       # /api/ai/analyze, falls eingerichtet
    "ai-chat",           # /api/app/chat - Analyse-Chat: Frage stellen, RIMPERIO prueft Logs, Alarme, Checks selbst
    "ai-chat-jobs",      # ab 0.43.0: POST /api/app/chat/jobs (sofort 202 mit "job"), GET /api/app/chat/jobs/{job}
                         # -> status running|done (result)|error (error); kein Proxy-Timeout (504) bei langsamer KI
    "ai-connect",        # ab 0.17.0: KI aus der App einrichten (Admin) - GET/PUT /api/ai/config,
                         # POST /api/ai/models (ungespeicherte Angaben), POST /api/ai/test
    "nas",               # /api/nas - NAS per HTTPS (Synology DSM, TrueNAS): Zustand, Updates
    "fritzbox",          # /api/fritzbox - FRITZ!Box ueber einen Agent im selben Netz (Sonde):
                         # Zustand, Internet, WLAN, Heimnetz, Neustart, Update, Wake-on-LAN
    "fritzbox-full",     # ab 0.16.0: Oberflaeche der Box im Browser (POST /{id}/web), Protokolle und
                         # Anrufliste, WLAN, Portfreigaben, alle TR-064-Aktionen, Konfigurationssicherung
    "fritzbox-labels",   # ab 0.63.0: GET /{id}/tr064 mit "title", "hint", "warn", "group", Feldnamen ("label",
                         # "options") und "prefill"; POST liefert zusaetzlich "rows" (lesbare Antwort)
    "backup-jobs",       # /api/backups - Backup-Bereich: Auftraege, Laeufe, jetzt sichern
    "vault",             # /api/vault - Zugangsdaten in Vaultwarden
    "agent-update",      # ab 0.18.0: /api/agent-update - Agents von Hand oder automatisch aktualisieren
    "notification-target",  # ab 0.18.0: Meldungen tragen "target" (welches System) - Tippen fuehrt dorthin
    "system-access",     # ab 0.21.0: /api/vault/systems/{fritzbox|nas}/{id} - Zugang aendern (Benutzer, Passwort,
                         # TOTP) oder vorhandenen Vaultwarden-Eintrag zuordnen; /api/vault/items zum Suchen
    "pve-manage",        # ab 0.26.0: /api/pve/manage - Proxmox komplett: Übersicht, Gäste starten/stoppen,
                         # Snapshots, Sicherungen, Wiederherstellen, Hardware, Migrieren, Klonen, Löschen, Tasks
    "snapshot-bulk-delete",  # ab 0.32.0: Sicherungen der Patch-Läufe: GET /api/app/patching/snapshots,
                         # mehrere löschen POST /api/app/patching/snapshots/delete {run_ids, force};
                         # Snapshots eines Gasts: POST /api/pve/manage/…/{vmid}/snapshots/delete {names}
    "pve-offsite-backup",  # ab 0.34.0: Backup-Auftrag Art "pve" mit Ort (target_id/target_ids): vzdump, dann
                         # weiter an HiDrive, S3, NAS …; source.keep_on_pve, source.insecure, encrypt, keep_last
    "system-access-pve", # ab 0.37.0: /api/vault/systems/pve/{id} (+ /suggest) - Proxmox-Login liegt im Tresor
                         # (Vaultwarden live), aendern oder Eintrag zuordnen; Benutzer mit "!" = API-Token
    "backup-retention",  # ab 0.45.0: Backup-Auftraege mit "retention" (daily, weekly, monthly, yearly,
                         # max_days, max_gb) und "retention_summary"; GET /api/backups/retention/presets,
                         # POST /api/backups/jobs/{id}/retention/preview|apply; Server-Sicherungen:
                         # GET/PUT /api/backup/retention. Ohne "retention" beim Aendern bleibt sie, wie sie ist.
    "backup-mobile",     # ab 0.80.0: Backup-Auftrag "mdm_device" (source: device_id, media), POST /api/backups/runs/{id}/to-device,
                         # Bilder: /api/mdm/devices/{id}/media (deleted, q), /media/restore, /api/mdm/media/{id}/thumb
    "backup-multi-target",  # ab 0.48.0: ein Backup-Auftrag je System mit mehreren Orten ("target_ids",
                         # auch beim Aendern; "targets" mit letztem Lauf je Ort). Die Daten werden einmal geholt
                         # und an jedem Ort abgelegt, je Ort ein Lauf ("target_id", "batch_id"). POST /jobs mit
                         # gleicher Quelle und gleichen Einstellungen ergaenzt den vorhandenen ("merged": true);
                         # POST /api/backups/jobs/{id}/merge {job_ids} fuehrt Auftraege eines Systems zusammen
    "server-containers", # ab 0.24.0: /api/app/server/containers - Zusatzdienste (Open WebUI, n8n, Portainer …)
                         # mit Version und neuester Veroeffentlichung, Update im Hintergrund (vorher Sicherung)
    "ai-claude-login",   # ab 0.49.0: Claude-Abo per Assistent: POST /api/ai/claude-login/start|finish|cancel,
                         # GET /api/ai/claude - Token-Ablauf und Nutzungslimit; Chat/Analyse: 429 bei
                         # erreichtem Limit, "limit" in /api/app/chat/status und in Chat-Auftraegen
]

# Nur diese Spalten holen. `raw_message` bleibt draussen, bis jemand eine
# einzelne Zeile wirklich aufklappt.
LIST_COLUMNS = (
    Log.id, Log.hostname, Log.ip_address, Log.timestamp,
    Log.level, Log.source, Log.message, Log.facility, Log.agent_id,
    Log.extra_data["repeat"].as_integer().label("repeat"),
)


def _compact(row: dict, parse: bool) -> dict:
    """Eine Logzeile so klein wie moeglich - aber lesbar."""
    item = {
        "id": row["id"],
        "ts": row["timestamp"].isoformat() if row.get("timestamp") else None,
        "host": row.get("hostname"),
        "ip": row.get("ip_address"),
        "level": row.get("level"),
        "source": row.get("source"),
        "message": row.get("message"),
    }
    if row.get("repeat") and int(row.get("repeat") or 1) > 1:
        item["repeat"] = int(row["repeat"])
    if not parse:
        return item

    parsed = logparse.parse(
        raw=row.get("message") or "",
        message=row.get("message") or "",
        level=row.get("level") or "",
        source=row.get("source") or "",
        facility=row.get("facility"),
    )
    # Nur mitschicken, was der Rohtext nicht schon hergibt - sonst wird die
    # Antwort groesser statt kleiner.
    if parsed["summary"] and parsed["summary"] != item["message"]:
        item["summary"] = parsed["summary"]
    if parsed["highlights"]:
        item["badges"] = parsed["highlights"]
    if parsed["meta"].get("app") and parsed["meta"]["app"] != item["source"]:
        item["app"] = parsed["meta"]["app"]
    if parsed.get("category") and parsed["category"] != "other":
        item["category"] = parsed["category"]
        item["category_label"] = parsed.get("category_label")
    if (parsed.get("explain") or {}).get("hint"):
        item["has_hint"] = True
    return item


# =============================================================================
# Start
# =============================================================================
@router.get("/bootstrap")
async def bootstrap(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Alles, was die App beim Start braucht — in einem Aufruf."""
    # load_config liest eine kleine JSON-Datei und ist bewusst synchron.
    branding = load_branding()

    hostnames = (await db.execute(
        select(Agent.hostname).where(Agent.hostname.isnot(None))
        .distinct().order_by(Agent.hostname).limit(500)
    )).scalars().all()
    device_types = (await db.execute(
        select(Agent.device_type).where(Agent.device_type.isnot(None))
        .distinct().order_by(Agent.device_type)
    )).scalars().all()

    # Mandanten (app/tenancy.py): wer bin ich, wohin kann ich umschalten?
    from ..models import Tenant
    own = await db.get(Tenant, user.tenant_id) if user.tenant_id else None
    tenant_list = []
    if user.tenant_id is None and tenancy.enabled():
        tenant_list = [{"id": t.id, "name": t.name, "slug": t.slug}
                       for t in (await db.execute(select(Tenant).where(Tenant.is_active.is_(True))
                                                  .order_by(Tenant.name))).scalars()]
    if user.is_guest:
        tenant_list = [{"id": c.tenant_id, "name": c.name, "slug": c.slug}
                       for c in await guests.choices(db, user) if c.tenant_id]
    return {
        "tenancy": {
            "enabled": tenancy.enabled(),
            "is_provider": user.tenant_id is None,
            "tenant": {"id": own.id, "name": own.name, "slug": own.slug} if own else None,
            "scope": tenancy.current(),
            "tenants": tenant_list,
            "header": tenancy.HEADER,
        },
        "server": {
            "name": branding.company_name or "RIMPERIO",
            "version": settings.app_version,
            "api_level": API_LEVEL,
            # Ohne die Faehigkeiten ausgeschalteter Module (app/modules.py).
            "capabilities": modules.filter_capabilities(CAPABILITIES),
            "modules": modules.ordered(modules.enabled()),
            "site_url": public_url.site_url() or None,
        },
        "user": {
            "username": user.username,
            "role": user.role,
            "is_admin": user.role == "admin",
            "mfa_enabled": bool(user.mfa_enabled),
            # "sso": Zweitfaktor kommt vom Anbieter (Microsoft), nicht von RIMPERIO.
            "auth_source": user.auth_source or "local",
        },
        "theme": {
            "primary_color": branding.primary_color,
            "default_theme": branding.default_theme,
            "allow_theme_toggle": branding.allow_theme_toggle,
            "logo_path": branding.logo_path,
        },
        "filters": {
            "hostnames": list(hostnames),
            "device_types": list(device_types),
            "levels": ["emergency", "alert", "critical", "error",
                       "warning", "notice", "info", "debug"],
        },
    }


# =============================================================================
# Logs
# =============================================================================
async def _conditions(db: AsyncSession, *, hostname=None, level=None, min_severity=None, source=None,
                      search=None, device_type=None, since_hours=None, exclude_low=False, levels=None) -> list:
    where = []
    if exclude_low:
        # Diese Stufen kommen in der Ansicht der App nicht vor - nur ueber die Suche.
        where.append(await loghandling.not_low(db))
    if levels:
        where.append(await logquery.column_equals(
            db, "level", *(name for wanted in levels.split(",") for name in logquery.same_level(wanted))))
    if hostname:
        where.append(await logquery.column_equals(db, "hostname", hostname.strip()))
    if level:
        where.append(await logquery.column_equals(db, "level", *logquery.same_level(level)))
    if min_severity:
        rank = logquery.SEVERITY.get(min_severity.strip().lower())
        if rank is None:
            raise HTTPException(status_code=400,
                                detail=f"Unbekannter Schweregrad '{min_severity}'.")
        where.append(await logquery.column_equals(db, "level", *logquery.levels_up_to(rank)))
    if source:
        where.append(await logquery.column_contains(db, "source", source.strip()))
    if search:
        where.append(logquery.contains(Log.message, search.strip()))
    if device_type:
        where.append(await logquery.device_type_is(db, device_type.strip()))
    if since_hours:
        where.append(Log.timestamp >= datetime.utcnow() - timedelta(hours=since_hours))
    return where


@router.get("/logs")
async def logs(
    limit: int = Query(50, ge=1, le=200),
    before_id: Optional[int] = Query(None, description="Ältere Zeilen als diese ID (Blättern)"),
    hostname: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    min_severity: Optional[str] = Query(None, description="Dieses Level und alles Dringendere"),
    source: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    device_type: Optional[str] = Query(None),
    since_hours: Optional[int] = Query(None, ge=1, le=8760),
    parse: bool = Query(True, description="Zusammenfassung und Abzeichen mitliefern"),
    exclude_low: bool = Query(False, description="Debug/Info/Hinweis weglassen (Ansicht der App)"),
    levels: Optional[str] = Query(None, description="Kommagetrennte Stufen, z. B. info,notice (Suche)"),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    """Logzeilen, neueste zuerst, per Cursor blätterbar.

    Kein `total`: das Zählen über Millionen Zeilen kostet mehr als die Abfrage
    selbst, und in einer endlos scrollenden Liste sieht es ohnehin niemand.
    """
    where = await _conditions(db, hostname=hostname, level=level, min_severity=min_severity, source=source,
                              search=search, device_type=device_type, since_hours=since_hours,
                              exclude_low=exclude_low, levels=levels)
    if before_id:
        where.append(Log.id < before_id)

    rows = (await db.execute(
        select(*LIST_COLUMNS).where(*where).order_by(desc(Log.id)).limit(limit + 1)
    )).mappings().all()

    has_more = len(rows) > limit
    rows = rows[:limit]
    items = [_compact(dict(row), parse) for row in rows]

    return {
        "items": items,
        "has_more": has_more,
        # Damit blättert die App weiter, ohne selbst rechnen zu müssen.
        "next_before_id": items[-1]["id"] if items and has_more else None,
        "newest_id": items[0]["id"] if items else None,
    }


@router.get("/logs/tail")
async def tail(
    since_id: int = Query(..., description="Nur Zeilen neuer als diese ID"),
    limit: int = Query(100, ge=1, le=500),
    hostname: Optional[str] = Query(None),
    level: Optional[str] = Query(None),
    min_severity: Optional[str] = Query(None),
    device_type: Optional[str] = Query(None),
    parse: bool = Query(True),
    exclude_low: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    """Was ist seit `since_id` dazugekommen?

    Der günstige Weg für eine offene Liste: die App merkt sich die höchste ID
    und fragt in Ruhe nach, statt alles neu zu laden.
    """
    where = await _conditions(db, hostname=hostname, level=level, min_severity=min_severity,
                              device_type=device_type, exclude_low=exclude_low)
    rows = (await db.execute(
        select(*LIST_COLUMNS).where(Log.id > since_id, *where).order_by(desc(Log.id)).limit(limit)
    )).mappings().all()

    items = [_compact(dict(row), parse) for row in rows]
    items.reverse()   # aelteste zuerst: die App haengt sie unten an

    return {
        "items": items,
        "newest_id": items[-1]["id"] if items else since_id,
        "count": len(items),
        "truncated": len(rows) == limit,
    }


@router.get("/logs/{log_id}")
async def log_detail(log_id: int, db: AsyncSession = Depends(get_db),
                     _=Depends(get_current_user)):
    """Eine einzelne Zeile — vollständig und zerlegt.

    Hier kommt auch die Rohzeile mit: wenn der Parser danebenliegt, muss man
    nachsehen können, was wirklich ankam.
    """
    log = (await db.execute(select(Log).where(Log.id == log_id))).scalar_one_or_none()
    if not log:
        raise HTTPException(status_code=404, detail="Diese Logzeile gibt es nicht.")

    parsed = logparse.parse_log_row(log)
    return {
        "id": log.id,
        "ts": log.timestamp.isoformat() if log.timestamp else None,
        "host": log.hostname,
        "ip": log.ip_address,
        "level": log.level,
        "source": log.source,
        "message": log.message,
        "facility": log.facility,
        "agent_id": log.agent_id,
        "extra": log.extra_data or {},
        "parsed": parsed,
        "raw": log.raw_message,
    }


# =============================================================================
# Uebersicht und Geraete
# =============================================================================
@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Die Zahlen für den Startbildschirm der App."""
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)

    # Gesamtzahl aus der Schaetzung der Datenbank: ein echtes COUNT(*) ueber
    # Millionen Zeilen laesst den Startbildschirm sekundenlang haengen.
    total = await tenancy.log_total(db)

    level = func.lower(func.coalesce(Log.level, "unknown"))
    by_level = dict((await db.execute(
        select(level, func.count()).where(Log.timestamp >= today).group_by(level)
    )).all())

    offline_timeout = 300
    setting = (await db.execute(
        select(Setting).where(Setting.key == "agent_offline_timeout")
    )).scalar_one_or_none()
    if setting:
        try:
            offline_timeout = int(setting.value)
        except (TypeError, ValueError):
            pass
    cutoff = datetime.utcnow() - timedelta(seconds=offline_timeout)

    total_devices = (await db.execute(select(func.count(Agent.id)))).scalar() or 0
    online_devices = (await db.execute(
        select(func.count(Agent.id)).where(Agent.last_seen >= cutoff)
    )).scalar() or 0

    problems = sum(by_level.get(name, 0) for name in logquery.levels_up_to(logquery.SEVERITY["error"]))

    return {
        "logs_total": int(total),
        "logs_today": sum(by_level.values()),
        "by_level_today": by_level,
        "problems_today": problems,
        "devices": {"total": total_devices, "online": online_devices,
                    "offline": total_devices - online_devices},
        "generated_at": datetime.utcnow().isoformat(),
    }


@router.get("/devices")
async def devices(
    limit: int = Query(100, ge=1, le=500),
    only_offline: bool = Query(False),
    db: AsyncSession = Depends(get_db),
    _=Depends(get_current_user),
):
    """Kompakte Geräteliste mit Online-Zustand."""
    from ..rmm import power_state as rmm_power_state
    offline_timeout = 300
    setting = (await db.execute(
        select(Setting).where(Setting.key == "agent_offline_timeout")
    )).scalar_one_or_none()
    if setting:
        try:
            offline_timeout = int(setting.value)
        except (TypeError, ValueError):
            pass
    cutoff = datetime.utcnow() - timedelta(seconds=offline_timeout)

    query = select(Agent).order_by(desc(Agent.last_seen)).limit(limit).options(*AGENT_SLIM)
    if only_offline:
        query = query.where((Agent.last_seen < cutoff) | (Agent.last_seen.is_(None)))

    items = []
    for agent in (await db.execute(query)).scalars().all():
        rmm_online = bool(agent.rmm_last_seen and agent.rmm_last_seen >= cutoff)
        items.append({
            "id": agent.id,
            "host": agent.hostname,
            "ip": agent.ip_address,
            "type": agent.device_type,
            "last_seen": agent.last_seen.isoformat() if agent.last_seen else None,
            "online": bool(agent.last_seen and agent.last_seen >= cutoff) or rmm_online,
            # Fernwartung: nur bei Rechnern mit RIMPERIO-Agent
            "agent_uid": agent.agent_uid,
            "platform": agent.platform,
            "os": agent.os,
            "rmm_online": rmm_online if agent.agent_uid else None,
            # online | off (abgemeldet: ausgeschaltet/schläft) | offline (verstummt)
            "power_state": rmm_power_state(agent, offline_timeout) if agent.agent_uid else None,
        })
    return {"items": items, "offline_after_seconds": offline_timeout}


# =============================================================================
# Eingang, Patchmanagement, SNMP (API-Level 3)
# =============================================================================
# Bewusst schmal: nur, was auf ein Handy gehoert - freigeben, ablehnen, sehen,
# was laeuft, und im Notfall zurueckrollen. Eingerichtet wird im Browser.

class AppDecisionIn(BaseModel):
    ids: List[int] = Field(min_length=1, max_length=500)
    decision: str = Field(pattern="^(approve|reject|defer)$")
    defer_days: int = Field(default=7, ge=1, le=90)


class AppInstallIn(BaseModel):
    agent_uid: str
    item_ids: List[int] = Field(default_factory=list, max_length=500)
    snapshot: Optional[bool] = None


class AppReadIn(BaseModel):
    ids: List[int] = Field(default_factory=list, max_length=500)


def _app_item(it, agent) -> dict:
    from .. import patchmgmt as pm
    ai = it.ai or {}
    return {
        "id": it.id, "host": agent.hostname if agent else None,
        "agent_uid": agent.agent_uid if agent else None, "kind": it.kind,
        "platform": it.platform, "title": it.title, "kb": it.kb or None,
        "from": it.version_from or None, "to": it.version_to or None,
        "security": it.security, "urgent": it.urgent, "reboot": it.reboot,
        "tier": it.tier or None, "tier_label": pm.TIER_LABEL.get(it.tier or "") or None,
        "escalated": bool((it.data or {}).get("escalated")),
        "urgency": it.urgency or None, "urgency_label": pm.URGENCY_LABEL.get(it.urgency or "") or None,
        "db_migration_id": (it.data or {}).get("db_migration_id"),
        "status": it.status, "reason": it.reason,
        "ai": {"risk": ai.get("risk"), "recommendation": ai.get("recommendation"),
               "urgency": ai.get("urgency") or None,
               "summary": ai.get("summary"), "known_issues": ai.get("known_issues") or [],
               "error": ai.get("error")} if ai else None,
        "advisories": [{"title": a.get("title"), "link": a.get("link"), "source": a.get("source")}
                       for a in (it.advisories or [])[:4]],
    }


@router.get("/notifications")
async def app_notifications(since_id: Optional[int] = Query(None), unread: bool = Query(False),
                            limit: int = Query(50, ge=1, le=200),
                            db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    """Neue Meldungen seit `since_id` - die App fragt in Ruhe nach."""
    from ..models import Notification
    from .. import notify
    allowed = await notify.visible(db, user)
    q = select(Notification).where(allowed)
    if since_id:
        q = q.where(Notification.id > since_id)
    if unread:
        q = q.where(Notification.read_at.is_(None))
    rows = (await db.execute(q.order_by(desc(Notification.id)).limit(limit))).scalars().all()
    unread_count = (await db.execute(select(func.count()).select_from(Notification)
                                     .where(Notification.read_at.is_(None), allowed))).scalar_one()
    return {"items": [notify.public(n) for n in rows], "unread": unread_count,
            "newest_id": rows[0].id if rows else since_id}


@router.post("/notifications/read")
async def app_notifications_read(data: AppReadIn, db: AsyncSession = Depends(get_db),
                                 _=Depends(get_current_user)):
    from .. import notify
    return {"marked": await notify.mark_read(db, data.ids or None)}


@router.get("/patching/summary")
async def app_patch_summary(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    from ..models import PatchItem, PatchRun
    from .. import patchmgmt as pm
    counts = dict((await db.execute(select(PatchItem.status, func.count())
                                    .group_by(PatchItem.status))).all())
    running = (await db.execute(select(func.count()).select_from(PatchRun)
                                .where(PatchRun.status.in_(pm.ACTIVE_RUN)))).scalar_one()
    failed = (await db.execute(select(func.count()).select_from(PatchRun).where(
        PatchRun.status == "failed",
        PatchRun.finished_at >= datetime.utcnow() - timedelta(days=7)))).scalar_one()
    waiting = dict((await db.execute(select(PatchItem.tier, func.count())
                                     .where(PatchItem.status == "needs_approval")
                                     .group_by(PatchItem.tier))).all())
    urgent_open = (await db.execute(select(func.count()).select_from(PatchItem).where(
        PatchItem.urgency == "immediate", PatchItem.status.in_(pm.OPEN_STATES)))).scalar_one()
    urgent_waiting = (await db.execute(select(func.count()).select_from(PatchItem).where(
        PatchItem.urgency == "immediate", PatchItem.status == "needs_approval"))).scalar_one()
    return {"needs_approval": counts.get("needs_approval", 0), "automatic": counts.get("auto", 0),
            "needs_approval_critical": waiting.get("critical", 0),
            "needs_approval_important": waiting.get("important", 0),
            "immediate_open": urgent_open, "needs_approval_immediate": urgent_waiting,
            "approved": counts.get("approved", 0), "reviewing": counts.get("review", 0),
            "failed_items": counts.get("failed", 0), "runs_active": running,
            "runs_failed_7d": failed}


@router.get("/patching/approvals")
async def app_patch_approvals(limit: int = Query(100, ge=1, le=500),
                              db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Was wartet auf eine Entscheidung - sofort/kritisch zuerst."""
    from ..models import PatchItem
    from .. import patchmgmt as pm
    rows = (await db.execute(select(PatchItem, Agent).join(Agent, Agent.id == PatchItem.agent_id)
                             .where(PatchItem.status == "needs_approval")
                             .order_by(desc(PatchItem.urgent), desc(PatchItem.security), Agent.hostname)
                             .limit(limit))).all()
    rows.sort(key=lambda r: pm.sort_key(r[0]))
    return {"items": [_app_item(i, a) for i, a in rows]}


@router.post("/patching/decide")
async def app_patch_decide(data: AppDecisionIn, db: AsyncSession = Depends(get_db),
                           admin=Depends(get_current_admin)):
    from .. import patchmgmt as pm
    try:
        return {"changed": await pm.decide(db, data.ids, data.decision, f"{admin.username} (App)",
                                           data.defer_days)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/patching/install")
async def app_patch_install(data: AppInstallIn, db: AsyncSession = Depends(get_db),
                            admin=Depends(get_current_admin)):
    from .. import patchmgmt as pm
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == data.agent_uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    try:
        run = await pm.install_now(db, agent, data.item_ids, f"{admin.username} (App)", data.snapshot, "app")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if run is None:
        return {"id": None, "status": "db_update",
                "message": "Datenbank-Container: DB-Update mit Sicherung und Probelauf gestartet (Mehr → DB-Updates)."}
    return pm.public_run(run, agent)


@router.get("/patching/runs")
async def app_patch_runs(limit: int = Query(30, ge=1, le=200),
                         db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    from ..models import PatchRun
    rows = (await db.execute(select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id)
                             .order_by(desc(PatchRun.id)).limit(limit))).all()
    out = []
    for r, a in rows:
        snap = r.snapshot or {}
        out.append({"id": r.id, "host": a.hostname, "status": r.status, "trigger": r.trigger,
                    "items": len(r.items or []),
                    "started_at": r.started_at.isoformat() if r.started_at else None,
                    "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                    "last": (r.log or [{}])[-1].get("text"),
                    "snapshot": snap.get("name") or snap.get("volid"),
                    "snapshot_delete_after": snap.get("delete_after"),
                    "can_rollback": bool(snap.get("name")) and snap.get("mode") == "snapshot"
                    and not snap.get("deleted_at") and not snap.get("delete_upid")
                    and r.status in ("failed", "succeeded"),
                    "snapshot_state": _snapshot_state(snap) if (snap.get("name") or snap.get("volid")) else None})
    return {"items": out}


@router.post("/patching/runs/{run_id}/rollback")
async def app_patch_rollback(run_id: int, db: AsyncSession = Depends(get_db),
                             admin=Depends(get_current_admin)):
    from .. import patchmgmt as pm, pve
    try:
        run = await pm.rollback(db, run_id, f"{admin.username} (App)")
    except (ValueError, pve.PveError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"id": run.id, "status": run.status}


class AppSnapshotDeleteIn(BaseModel):
    run_ids: List[int] = Field(min_length=1, max_length=500)
    force: bool = False


def _snapshot_state(snap: dict) -> str:
    if snap.get("deleted_at"):
        return "deleted"
    if snap.get("delete_upid"):
        return "deleting"
    if snap.get("final_check") and not (snap.get("final_check") or {}).get("at"):
        return "checking"
    if snap.get("keep"):
        return "kept"
    return "open"


@router.get("/patching/snapshots")
async def app_patch_snapshots(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Offene Sicherungen der Patch-Läufe (Snapshot oder vzdump), neueste zuerst."""
    from ..models import PatchRun
    rows = (await db.execute(select(PatchRun, Agent).join(Agent, Agent.id == PatchRun.agent_id)
                             .order_by(desc(PatchRun.id)).limit(500))).all()
    out = []
    for r, a in rows:
        snap = r.snapshot or {}
        if not (snap.get("name") or snap.get("volid")) or snap.get("deleted_at"):
            continue
        out.append({"run_id": r.id, "host": a.hostname, "run_status": r.status,
                    "name": snap.get("name") or snap.get("volid"), "mode": snap.get("mode"),
                    "vmid": snap.get("vmid"), "node": snap.get("node"),
                    "created_at": snap.get("created_at"), "delete_after": snap.get("delete_after"),
                    "keep": bool(snap.get("keep")), "state": _snapshot_state(snap),
                    "error": snap.get("delete_error")})
    return {"items": out}


@router.post("/patching/snapshots/delete")
async def app_patch_snapshots_delete(data: AppSnapshotDeleteIn, db: AsyncSession = Depends(get_db),
                                     admin=Depends(get_current_admin)):
    """Mehrere Sicherungen auf einmal löschen (vormerken; je VM eine nach der anderen)."""
    from .. import patchmgmt as pm
    results = await pm.delete_snapshots(db, data.run_ids, f"{admin.username} (App)", data.force)
    ok = [r["run_id"] for r in results if r["ok"]]
    if ok:
        from .. import journal
        journal.fire(category="rmm", event="patch.snapshots.delete", actor=admin.username,
                     detail={"run_ids": ok, "force": data.force, "via": "app"},
                     message=f"{len(ok)} Sicherung(en) aus der App zum Löschen vorgemerkt.")
    return {"items": results, "queued": len(ok)}


@router.get("/snmp")
async def app_snmp(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    from ..models import SnmpDevice, SnmpMetric
    devices = (await db.execute(select(SnmpDevice).order_by(SnmpDevice.name))).scalars().all()
    problems: dict = {}
    for m in (await db.execute(select(SnmpMetric).where(
            SnmpMetric.status.in_(("warning", "critical"))))).scalars():
        problems.setdefault(m.device_id, []).append(
            {"label": m.label, "value": m.value, "text": m.text, "unit": m.unit, "status": m.status})
    return {"items": [{"id": d.id, "name": d.name, "host": d.host, "site": d.site, "status": d.status,
                       "last_ok_at": d.last_ok_at.isoformat() if d.last_ok_at else None,
                       "problems": problems.get(d.id, [])[:5]} for d in devices]}


# =============================================================================
# Geraeteschluessel fuer die Hintergrundabfrage (API-Level 4)
# =============================================================================
# Der Sitzungs-Token laeuft nach 24 h ab. Damit die Benachrichtigungen danach
# nicht verstummen, meldet sich das Handy einmal mit Sitzung an und bekommt
# einen Schluessel, der ausschliesslich neue Meldungen abholen darf.
import hashlib as _hashlib
import secrets as _secrets

from fastapi import Header, Request

from ..limiter import client_ip as _client_ip, limiter as _limiter


class DeviceIn(BaseModel):
    name: str = Field(default="", max_length=120)
    platform: str = Field(default="", max_length=16)


def _hash(key: str) -> str:
    return _hashlib.sha256(key.encode()).hexdigest()


@router.post("/devices/register", status_code=201)
async def register_device(data: DeviceIn, request: Request, db: AsyncSession = Depends(get_db),
                          user=Depends(get_current_user)):
    from ..models import AppDevice
    from .. import journal
    key = "rimdev_" + _secrets.token_urlsafe(32)
    dev = AppDevice(user_id=user.id, name=data.name.strip()[:120] or "Handy", platform=data.platform[:16],
                    key_hash=_hash(key), last_ip=_client_ip(request))
    db.add(dev)
    await db.commit()
    await db.refresh(dev)
    journal.fire(category="auth", event="app.device.registered", actor=user.username, target=dev.name,
                 message=f"App auf „{dev.name}“ für Benachrichtigungen angemeldet.")
    return {"device_id": dev.id, "device_key": key}


@router.get("/devices")
async def my_devices(db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from ..models import AppDevice
    q = select(AppDevice).where(AppDevice.revoked_at.is_(None))
    if user.role != "admin":
        q = q.where(AppDevice.user_id == user.id)
    rows = (await db.execute(q.order_by(desc(AppDevice.id)))).scalars().all()
    return {"items": [{"id": d.id, "name": d.name, "platform": d.platform, "user_id": d.user_id,
                       "created_at": d.created_at.isoformat() + "Z" if d.created_at else None,
                       "last_seen_at": d.last_seen_at.isoformat() + "Z" if d.last_seen_at else None}
                      for d in rows]}


@router.delete("/devices/{device_id}")
async def revoke_device(device_id: int, db: AsyncSession = Depends(get_db), user=Depends(get_current_user)):
    from ..models import AppDevice
    dev = await db.get(AppDevice, device_id)
    if dev is None or (dev.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=404, detail="Unbekanntes Gerät.")
    dev.revoked_at = datetime.utcnow()
    await db.commit()
    return {"revoked": True}


@router.get("/push")
@_limiter.limit("120/minute")
async def push_poll(request: Request, since_id: Optional[int] = Query(None),
                    limit: int = Query(20, ge=1, le=100),
                    x_device_key: str = Header(..., alias="X-Device-Key"),
                    db: AsyncSession = Depends(get_db)):
    """Neue Meldungen fuer die Hintergrundabfrage - nur mit Geraeteschluessel."""
    from ..models import AppDevice, Notification, User
    from .. import notify
    dev = (await db.execute(select(AppDevice).where(AppDevice.key_hash == _hash(x_device_key or ""),
                                                    AppDevice.revoked_at.is_(None)))).scalar_one_or_none()
    if dev is None:
        raise HTTPException(status_code=401, detail="Gerät unbekannt oder abgemeldet.")
    owner = await db.get(User, dev.user_id)
    if owner is None or not owner.is_active:
        raise HTTPException(status_code=401, detail="Das Konto zu diesem Gerät ist gesperrt.")
    guest_only = None
    if owner.is_guest:
        # Gast: Meldungen aus allen Mandanten, auf die er gerade Zugriff hat.
        # "Familie" bleibt draussen - dort zaehlen die Eltern, nicht die Rolle.
        ids = [c.tenant_id for c in await guests.choices(db, owner)]
        if not ids or not owner.mfa_enabled:
            raise HTTPException(status_code=401, detail="Dieser Gastzugang hat keinen Zugriff mehr.")
        guest_only = and_(Notification.category != "family",
                          func.coalesce(Notification.tenant_id, tenancy.UNASSIGNED).in_(ids))
    elif owner.tenant_id is not None:
        # Die Hintergrundabfrage eines Mandanten-Kontos: nur seine Meldungen.
        from ..models import Tenant
        tenant = await db.get(Tenant, owner.tenant_id)
        if tenant is None or not tenant.is_active:
            raise HTTPException(status_code=401, detail="Der Mandant dieses Kontos ist gesperrt.")
        tenancy.set_scope(int(owner.tenant_id), force=True)
    now = datetime.utcnow()
    if not dev.last_seen_at or (now - dev.last_seen_at).total_seconds() > 60:
        dev.last_seen_at, dev.last_ip = now, _client_ip(request)
        await db.commit()
    allowed = guest_only if guest_only is not None else await notify.visible(db, owner)
    q = select(Notification).where(allowed)
    if since_id:
        q = q.where(Notification.id > since_id)
    rows = (await db.execute(q.order_by(desc(Notification.id)).limit(limit))).scalars().all()
    unread = (await db.execute(select(func.count()).select_from(Notification)
                               .where(Notification.read_at.is_(None), allowed))).scalar_one()
    # Ohne data, aber mit dem Ziel (welches System) - die Benachrichtigung auf
    # dem Handy fuehrt beim Antippen dorthin.
    return {"items": [{k: v for k, v in notify.public(n).items() if k != "data"} for n in rows],
            "unread": unread, "newest_id": rows[0].id if rows else since_id}


# =============================================================================
# Updates: alles Offene, Installierbares je Rechner, Suche, Lauf im Detail
# =============================================================================
class AppScanIn(BaseModel):
    agent_uid: Optional[str] = None


class AppInstallAllIn(BaseModel):
    agent_uids: List[str] = Field(default_factory=list, max_length=500)
    snapshot: Optional[bool] = None


async def _offline_after(db: AsyncSession) -> int:
    setting = (await db.execute(select(Setting).where(Setting.key == "agent_offline_timeout"))).scalar_one_or_none()
    try:
        return int(setting.value) if setting else 300
    except (TypeError, ValueError):
        return 300


@router.get("/patching/open")
async def app_patch_open(db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    """Alle offenen Updates je Rechner - auch 'wird geprueft' und 'automatisch',
    damit nichts unsichtbar bleibt."""
    from ..models import PatchItem, PatchRun, PveLink
    from .. import patchmgmt as pm, dbmigrate
    from ..rmm import is_online
    offline_after = await _offline_after(db)
    rows = (await db.execute(select(PatchItem, Agent).join(Agent, Agent.id == PatchItem.agent_id)
                             .where(PatchItem.status.in_(("review", "auto", "needs_approval", "approved",
                                                          "installing", "failed")))
                             .order_by(Agent.hostname, desc(PatchItem.security), PatchItem.title)
                             .options(*AGENT_SLIM))).all()
    active = {r.agent_id: r for r in (await db.execute(select(PatchRun).where(
        PatchRun.status.in_(pm.ACTIVE_RUN)))).scalars()}
    linked = {l.agent_id for l in (await db.execute(select(PveLink))).scalars()}
    hosts: dict = {}
    for it, a in rows:
        h = hosts.setdefault(a.agent_uid, {
            "agent_uid": a.agent_uid, "host": a.hostname, "platform": a.platform, "os": a.os,
            "online": is_online(a, offline_after), "snapshot_possible": a.id in linked,
            "active_run": ({"id": active[a.id].id, "status": active[a.id].status}
                           if a.id in active else None),
            "counts": {}, "items": []})
        h["counts"][it.status] = h["counts"].get(it.status, 0) + 1
        item = _app_item(it, a)
        item["status_label"] = pm.STATUS_LABEL.get(it.status, it.status)
        item["installable"] = it.status in pm.INSTALLABLE
        item["db"] = it.kind == "docker" and dbmigrate.is_db_image((it.data or {}).get("image", ""))
        item["not_before"] = it.not_before.isoformat() + "Z" if it.not_before else None
        h["items"].append(item)
        h.setdefault("_rows", []).append(it)
    for h in hosts.values():
        order = sorted(range(len(h["items"])), key=lambda n: pm.sort_key(h["_rows"][n]))
        h["items"] = [h["items"][n] for n in order]
        h.pop("_rows", None)
    out = list(hosts.values())
    for h in out:
        h["installable"] = sum(1 for i in h["items"] if i["installable"])
    return {"hosts": out,
            "totals": {"hosts": len(out),
                       "installable": sum(h["installable"] for h in out),
                       "needs_approval": sum(h["counts"].get("needs_approval", 0) for h in out),
                       "reviewing": sum(h["counts"].get("review", 0) for h in out)}}


@router.post("/patching/install-all", status_code=201)
async def app_patch_install_all(data: AppInstallAllIn, db: AsyncSession = Depends(get_db),
                                admin=Depends(get_current_admin)):
    """Freigegebene und automatische Updates jetzt installieren - je Rechner ein
    Lauf mit allem, was dazugehoert (Snapshot, Vorher/Nachher, Neustart, Pruefung)."""
    from ..models import PatchItem
    from .. import patchmgmt as pm
    q = select(Agent).where(Agent.agent_uid.is_not(None))
    if data.agent_uids:
        q = q.where(Agent.agent_uid.in_(data.agent_uids))
    started, skipped = [], []
    for agent in (await db.execute(q)).scalars().all():
        has = (await db.execute(select(PatchItem.id).where(
            PatchItem.agent_id == agent.id, PatchItem.status.in_(pm.INSTALLABLE)))).first()
        if not has:
            continue
        try:
            run = await pm.install_now(db, agent, [], f"{admin.username} (App)", data.snapshot, "app")
            started.append({"host": agent.hostname, "run_id": run.id if run else None,
                            "db_update": run is None})
        except ValueError as exc:
            await db.rollback()
            skipped.append({"host": agent.hostname, "reason": str(exc)})
    return {"started": started, "skipped": skipped}


@router.post("/patching/scan", status_code=201)
async def app_patch_scan(data: AppScanIn, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Jetzt nach Updates suchen - ein Rechner oder alle."""
    from .. import patchmgmt as pm
    q = select(Agent).where(Agent.agent_uid.is_not(None))
    if data.agent_uid:
        q = q.where(Agent.agent_uid == data.agent_uid)
    n = 0
    for agent in (await db.execute(q)).scalars().all():
        _, settings = await pm.policy_for(db, agent)
        n += len(await pm.queue_scan(db, agent, settings, f"{admin.username} (App)"))
    await db.commit()
    return {"queued": n}


@router.get("/patching/runs/{run_id}")
async def app_patch_run(run_id: int, db: AsyncSession = Depends(get_db), _=Depends(get_current_user)):
    from ..models import PatchItem, PatchRun
    from .. import patchmgmt as pm
    run = await db.get(PatchRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Unbekannter Lauf.")
    agent = await db.get(Agent, run.agent_id)
    items = (await db.execute(select(PatchItem).where(PatchItem.id.in_(run.items or [])))).scalars().all()
    out = pm.public_run(run, agent)
    out["item_list"] = [{"id": i.id, "title": i.title, "status": i.status,
                         "status_label": pm.STATUS_LABEL.get(i.status, i.status), "error": i.error} for i in items]
    return out


# =============================================================================
# RIMPERIO selbst aktualisieren
# =============================================================================
class AppServerUpdateIn(BaseModel):
    confirm: str
    backup: bool = True


@router.get("/server/update")
async def app_server_update_status(force: bool = Query(False), _=Depends(get_current_admin)):
    from .. import updater
    try:
        st = await updater.update_status(force=force)
    except Exception as exc:                                        # defensiv
        logger.warning("Update-Stand nicht lesbar: %s", exc)
        return {"installed": settings.app_version, "available": None, "update_available": False,
                "is_downgrade": False, "reason": f"Stand nicht lesbar: {exc}", "host_access": False,
                "run": None, "relation": "unknown", "unreleased": None, "target_ref": None,
                "oneliner": None, "notes": ""}
    local, remote = st.get("local") or {}, st.get("remote") or {}
    return {"installed": local.get("version"), "available": remote.get("version"),
            "update_available": bool(st.get("update_available")),
            "is_downgrade": bool(st.get("is_downgrade")), "reason": st.get("reason"),
            "host_access": bool(local.get("host_access")), "run": st.get("run"),
            "relation": st.get("relation"), "unreleased": st.get("unreleased"),
            "target_ref": st.get("target_ref"), "oneliner": st.get("oneliner"),
            "notes": (remote.get("notes") or remote.get("body") or "")[:4000] if isinstance(remote, dict) else ""}


@router.post("/server/update", status_code=202)
async def app_server_update(data: AppServerUpdateIn, request: Request, db: AsyncSession = Depends(get_db),
                            admin=Depends(get_current_admin)):
    """Wie RIMPERIO-Server → Updates in der Oberflaeche: erst sichern, dann
    einspielen. Die App ist waehrend des Updates kurz ohne Verbindung."""
    from .updates import UpdateRequest, apply_update
    from ..guard import BackupDecision
    req = UpdateRequest(confirm=data.confirm, database_backup=True,
                        backup=BackupDecision(create=bool(data.backup), note="Vor Update aus der App"))
    return await apply_update(req, request, db, admin)


@router.get("/server/autopilot")
async def app_autopilot(_=Depends(get_current_admin)):
    """Autopilot (RIMPERIO haelt sich selbst aktuell): Plan, wartende Freigabe, Verlauf."""
    from .. import selfupdate
    p = await selfupdate.plan()
    st = p.get("state") or {}
    return {"enabled": bool(p["config"].get("enabled")), "action": p["action"], "reason": p["reason"],
            "installed": p["installed"], "candidate": p.get("candidate"), "window": p["config"].get("window"),
            "in_window": p.get("in_window"), "history": (st.get("history") or [])[-10:][::-1],
            "pending": st.get("pending")}


class AppAutopilotIn(BaseModel):
    version: str = Field(..., min_length=1, max_length=64)
    decision: str = Field(..., pattern="^(approve|skip)$")


@router.post("/server/autopilot")
async def app_autopilot_decide(data: AppAutopilotIn, admin=Depends(get_current_admin)):
    """Freigabe aus der App: kritische Updates (Hauptversion, [Freigabe]) mit einem Tipp."""
    from .. import journal, selfupdate
    if data.decision == "approve":
        res = await selfupdate.approve(data.version, admin.username)
    else:
        res = await selfupdate.skip(data.version, admin.username)
    journal.fire(category="system", event=f"selfupdate.{data.decision}", actor=admin.username,
                 message=f"Update {data.version} in der App {'freigegeben' if data.decision == 'approve' else 'übersprungen'}.")
    return res


@router.get("/server/update/log")
async def app_server_update_log(lines: int = Query(80, ge=10, le=500), _=Depends(get_current_admin)):
    from .. import updater
    return {"lines": await updater.read_run_log(lines=lines)}


# =============================================================================
# Zusatzdienste und Container des Servers (Open WebUI, n8n, Portainer, Caddy …)
# =============================================================================
class AppContainerUpdateIn(BaseModel):
    confirm: str = Field(..., min_length=1, max_length=64, description="Name der Komponente, z. B. openwebui")
    backup: bool = True


class AppContainerConfigIn(BaseModel):
    content: str = Field("", max_length=64 * 1024, description="Abschnitt fuer docker-compose.override.yml")
    apply: bool = True


def _app_container(item: dict) -> dict:
    from .. import container_config, containers
    upd = item.get("update") or {}
    ver = item.get("version") or {}
    return {
        "name": item["name"], "component": item["component"], "role": item.get("role") or "",
        "image": item.get("image") or "", "running": bool(item.get("running")),
        "state": item.get("state") or "", "status": item.get("status") or "",
        "critical": bool(item.get("critical")), "origin": item.get("origin"),
        "can_update": item.get("update_path") == "image" and bool(item.get("service"))
        and item.get("origin") == "upstream",
        "update_available": bool(upd.get("update_available")),
        "update_error": upd.get("error") or "",
        "checked_at": upd.get("checked_at"),
        "installed": ver.get("installed") or item.get("version_label") or "",
        "build_date": ver.get("build_date") or "",
        "base": ver.get("base") or "",
        "latest": ver.get("latest") or "",
        "newer": bool(ver.get("newer")),
        "release_url": ver.get("release_url") or "",
        "release_name": ver.get("release_name") or "",
        "published_at": ver.get("published_at") or "",
        "notes": ver.get("notes") or "",
        "job": containers.job(item["component"]),
        "can_configure": item["component"] in container_config.EDITABLE,
    }


@router.get("/server/containers")
async def app_containers(force: bool = Query(False, description="Registries und GitHub neu fragen"),
                         _=Depends(get_current_admin)):
    """Fremde Dienste des Servers mit Version und Update-Stand.

    Ohne `force` kommen Abdruck und Version aus dem Zwischenspeicher (1 h bzw.
    6 h) - die Seite oeffnet also schnell, ausser beim allerersten Mal.
    """
    from .. import containers
    data = await containers.check_updates(force=force)
    if not data.get("available"):
        return {"available": False, "reason": data.get("reason") or "", "items": [], "own": [],
                "pending": [], "summary": "", "jobs": containers.jobs()}
    items = data.get("containers") or []
    return {
        "available": True,
        "summary": data.get("summary") or "",
        "checked_at": data.get("checked_at"),
        "pending": data.get("updates_pending") or [],
        "items": [_app_container(i) for i in items if i.get("origin") == "upstream"],
        "own": [{"name": i["name"], "component": i["component"], "role": i.get("role") or "",
                 "running": bool(i.get("running")), "status": i.get("status") or ""}
                for i in items if i.get("origin") == "rimperio"],
        "jobs": containers.jobs(),
    }


@router.post("/server/containers/{component}/update", status_code=202)
async def app_container_update(component: str, data: AppContainerUpdateIn, request: Request,
                               admin=Depends(get_current_admin)):
    """Image holen und den Container neu erzeugen - im Hintergrund, vorher Sicherung."""
    from ..guard import BackupDecision
    from ..limiter import client_ip
    from .containers import begin_update
    if data.confirm.strip() != component:
        raise HTTPException(status_code=400, detail=f"Bestätigung fehlt: 'confirm' muss '{component}' lauten.")
    return await begin_update(
        component, BackupDecision(create=bool(data.backup), note=f"Vor Update von {component} aus der App"),
        actor=admin.username, source_ip=client_ip(request), via=" (App)")


@router.get("/server/containers/{component}/config")
async def app_container_config(component: str, _=Depends(get_current_admin)):
    """Compose-Anpassung (docker-compose.override.yml) und wirksame Einstellung eines Dienstes."""
    from .containers import read_config
    return await read_config(component)


@router.post("/server/containers/{component}/config/check")
async def app_container_config_check(component: str, data: AppContainerConfigIn, _=Depends(get_current_admin)):
    from .containers import check_config
    return await check_config(component, data.content)


@router.put("/server/containers/{component}/config")
async def app_container_config_save(component: str, data: AppContainerConfigIn, request: Request,
                                    admin=Depends(get_current_admin)):
    """Speichern und auf Wunsch anwenden - als Auftrag wie das Update (siehe /jobs)."""
    from ..limiter import client_ip
    from .containers import save_config
    return await save_config(component, data.content, data.apply, actor=admin.username,
                             source_ip=client_ip(request), via=" (App)")


@router.get("/server/containers/jobs")
async def app_container_jobs(_=Depends(get_current_admin)):
    from .. import containers
    return {"jobs": containers.jobs()}


@router.get("/server/containers/{name}/logs")
async def app_container_logs(name: str, lines: int = Query(150, ge=10, le=1000), _=Depends(get_current_admin)):
    from .. import containers
    try:
        return {"name": name, "lines": await containers.logs(name, lines=lines)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# =============================================================================
# Fernzugriff: Befehle (Linux als Dienstkonto rimperio, Windows PowerShell), RDP
# =============================================================================
class AppExecIn(BaseModel):
    command: str = Field(..., min_length=1, max_length=8000)
    cwd: str = Field(default="", max_length=1000)
    timeout: int = Field(default=120, ge=5, le=3600)


_CWD_MARK = "__RIMPERIO_CWD__"


def _linux_wrap(command: str, cwd: str) -> str:
    """Laeuft als Dienstkonto rimperio - auch wenn der Agent (alte Installation)
    als root laeuft. Das Arbeitsverzeichnis wandert zwischen den Befehlen mit."""
    def q(v: str) -> str:
        return "'" + v.replace("'", "'\\''") + "'"
    inner = (f"cd {q(cwd)} 2>/dev/null || cd ~ 2>/dev/null; {command}\n"
             f"__rc=$?; printf '\\n{_CWD_MARK}%s\\n' \"$(pwd)\"; exit $__rc")
    return (f"if [ \"$(id -u)\" = 0 ] && id rimperio >/dev/null 2>&1; then "
            f"exec su -s /bin/sh rimperio -c {q(inner)}; else sh -c {q(inner)}; fi")


def _windows_wrap(command: str, cwd: str) -> str:
    esc = cwd.replace("'", "''")
    return ((f"Set-Location -LiteralPath '{esc}' -ErrorAction SilentlyContinue; " if cwd else "")
            + f"{command}\n\"`n{_CWD_MARK}$((Get-Location).Path)\"")


@router.post("/remote/{uid}/exec", status_code=201)
async def app_remote_exec(uid: str, data: AppExecIn, db: AsyncSession = Depends(get_db),
                          admin=Depends(get_current_admin)):
    from ..models import Command
    from .. import agentwake, journal
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    windows = (agent.platform or "").lower().startswith("win")
    cmd = Command(agent_id=agent.id, shell="powershell" if windows else "sh",
                  command=_windows_wrap(data.command, data.cwd) if windows else _linux_wrap(data.command, data.cwd),
                  timeout=data.timeout, kind="shell", source=f"App-Konsole: {data.command[:100]}",
                  created_by=f"{admin.username} (App)")
    db.add(cmd)
    await db.commit()
    await db.refresh(cmd)
    agentwake.notify(agent.id)
    journal.fire(category="shell", event="app.remote.exec", actor=admin.username, target=agent.hostname,
                 message=f"{admin.username} (App) → {agent.hostname}: {data.command[:200]}")
    return {"id": cmd.id, "status": cmd.status}


@router.get("/remote/commands/{cmd_id}")
async def app_remote_result(cmd_id: int, db: AsyncSession = Depends(get_db), _=Depends(get_current_admin)):
    from ..models import Command
    cmd = await db.get(Command, cmd_id)
    if cmd is None:
        raise HTTPException(status_code=404, detail="Unbekannter Befehl.")
    out, cwd = cmd.stdout or "", None
    if _CWD_MARK in out:
        head, _, tail = out.rpartition(_CWD_MARK)
        out, cwd = head.rstrip("\r\n"), tail.strip().splitlines()[0] if tail.strip() else None
    return {"id": cmd.id, "status": cmd.status, "exit_code": cmd.exit_code, "stdout": out[-60000:],
            "stderr": (cmd.stderr or "")[-20000:], "cwd": cwd,
            "finished_at": cmd.finished_at.isoformat() + "Z" if cmd.finished_at else None}


ENABLE_RDP_PS = r"""
Set-ItemProperty -Path 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -Name fDenyTSConnections -Value 0
Set-ItemProperty -Path 'HKLM:\System\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' -Name UserAuthentication -Value 1
Enable-NetFirewallRule -DisplayGroup 'Remotedesktop' -ErrorAction SilentlyContinue
Enable-NetFirewallRule -DisplayGroup 'Remote Desktop' -ErrorAction SilentlyContinue
Set-Service -Name TermService -StartupType Automatic; Start-Service TermService
"RDP ist an (mit Netzwerkebenen-Authentifizierung)."
"""


def rdp_uri(address: str, port: int, username: str = "") -> str:
    """rdp://-Adresse fuer die RDP-Apps von Microsoft (Windows App / Remote Desktop
    unter Android, iOS, macOS): ``rdp://full%20address=s:host:port&username=s:...``."""
    from urllib.parse import quote
    attrs = [("full address", "s", f"{address}:{port}")]
    if username:
        attrs.append(("username", "s", username))
    return "rdp://" + "&".join(f"{quote(k)}={t}:{quote(v, safe=':@.-_')}" for k, t, v in attrs)


def rdp_file(address: str, port: int, username: str = "") -> str:
    lines = [f"full address:s:{address}:{port}", "prompt for credentials:i:1", "administrative session:i:1",
             "authentication level:i:2", "screen mode id:i:2", "smart sizing:i:1", "dynamic resolution:i:1"]
    if username:
        lines.append(f"username:s:{username}")
    return "\r\n".join(lines) + "\r\n"


async def _windows_agent(db: AsyncSession, uid: str) -> Agent:
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None:
        raise HTTPException(status_code=404, detail="Unbekannter Rechner.")
    if not (agent.platform or "").lower().startswith("win"):
        raise HTTPException(status_code=400, detail="RDP gibt es nur für Windows-Rechner – Linux über die Konsole.")
    return agent


@router.get("/remote/{uid}/rdp")
async def app_remote_rdp(uid: str, username: str = Query("", max_length=120), db: AsyncSession = Depends(get_db),
                         _=Depends(get_current_admin)):
    """Verbindungsdaten fuer eine RDP-App (Microsoft Remote Desktop / Windows App) - direkt
    zur Adresse des Rechners. Ohne VPN geht es ueber ``POST /remote/{uid}/rdp/tunnel``."""
    agent = await _windows_agent(db, uid)
    address = agent.ip_address or agent.hostname
    return {"host": agent.hostname, "address": address, "port": 3389,
            "rdp_file": rdp_file(address, 3389, username), "uri": rdp_uri(address, 3389, username),
            "hint": "Das Handy muss den Rechner erreichen (gleiches Netz oder VPN). Gebraucht wird eine RDP-App, "
                    "z. B. „Windows App“ (Microsoft Remote Desktop). Ohne VPN: RDP durch den Agent-Tunnel."}


@router.post("/remote/{uid}/rdp/tunnel", status_code=201)
async def app_remote_rdp_tunnel(uid: str, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    """Eine Verbindung der RDP-App durch den Agent-Tunnel - ohne VPN, ohne offenen Port.

    Die App haelt auf dem Handy einen Port auf 127.0.0.1 offen; fuer jede Verbindung,
    die die RDP-App dort aufbaut, holt sie hier eine Sitzung und haengt sie an
    ``WS /api/remote/sessions/{id}/tcp`` (Ticket ``console``). Der Agent verbindet
    sich auf dem Rechner mit 127.0.0.1:3389. Zugangsdaten sieht RIMPERIO nicht."""
    from .. import journal, remote, rmm
    from .remote import open_tunnel
    agent = await _windows_agent(db, uid)
    s = await open_tunnel(db, agent, admin.username, "rdp", raw=True, actor_suffix=" (App)")
    journal.fire(category="shell", event="app.remote.rdp_tunnel", actor=admin.username, target=agent.hostname,
                 message=f"{admin.username} (App): RDP-App durch den Tunnel zu {agent.hostname}.")
    return {**remote.public(s), "ws": f"/api/remote/sessions/{s.id}/tcp", "online": rmm.is_online(agent, 300),
            "hostname": agent.hostname}


@router.post("/remote/{uid}/enable-rdp", status_code=201)
async def app_remote_enable_rdp(uid: str, db: AsyncSession = Depends(get_db), admin=Depends(get_current_admin)):
    from ..models import Command
    from .. import agentwake, journal
    agent = (await db.execute(select(Agent).where(Agent.agent_uid == uid))).scalar_one_or_none()
    if agent is None or not (agent.platform or "").lower().startswith("win"):
        raise HTTPException(status_code=404, detail="Unbekannter Windows-Rechner.")
    cmd = Command(agent_id=agent.id, shell="powershell", command=ENABLE_RDP_PS, timeout=120, kind="shell",
                  source="RDP einschalten", created_by=f"{admin.username} (App)")
    db.add(cmd)
    await db.commit()
    await db.refresh(cmd)
    agentwake.notify(agent.id)
    journal.fire(category="rmm", event="app.remote.enable_rdp", actor=admin.username, target=agent.hostname,
                 message=f"{admin.username} (App): RDP auf {agent.hostname} eingeschaltet.")
    return {"id": cmd.id}
