# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Snapshots der Patch-Läufe mit Proxmox abgleichen: was liegt
#               dort wirklich, und kennt RIMPERIO dazu noch einen Lauf?
# ==============================================================================
"""
Die Liste der Sicherungen kam bisher nur aus den Patch-Laeufen. Ein Snapshot
verschwand dort, obwohl er in Proxmox weiter lag, wenn

- der Rechner geloescht wurde (seine Laeufe gehen mit),
- der Proxmox-Host entfernt und neu verbunden wurde (andere Host-Nummer),
- Proxmox den Gast voruebergehend nicht meldete ("gibt es nicht mehr"),
- das Anlegen in eine Zeitueberschreitung lief, der Snapshot aber entstand.

Massstab ist darum Proxmox selbst: `scan` liest die Snapshots aller Gaeste,
`reconcile` (stuendlich) holt sie zu ihrem Lauf zurueck - dann gelten Loeschfrist
und Pruefung wieder. Was zu keinem Lauf gehoert, zeigt `foreign` an; geloescht
wird es nur von Hand: Es kann von einer zweiten RIMPERIO-Instanz stammen.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from . import patchmgmt as pm, pve, pvemanage, tenancy
from .models import Agent, PatchRun, PveHost, Tenant

logger = logging.getLogger("rimperio.snapsync")

_NAME = re.compile(r"^rimperio_(\d{8}_\d{6})$")
_NOTE = re.compile(r"^RIMPERIO vor Patch-Lauf #(\d+)\s*$")
SCAN_TIMEOUT = 40.0                         # Sekunden je Host
_SLACK = timedelta(minutes=10)


def parse(row: dict) -> Optional[Tuple[int, datetime]]:
    """(Lauf, Zeitpunkt), wenn der Snapshot aus einem Patch-Lauf stammt. Name UND
    Beschreibung muessen passen - von Hand angelegte bleiben aussen vor."""
    name, note = _NAME.match(str(row.get("name") or "")), _NOTE.match(str(row.get("description") or ""))
    if not name or not note:
        return None
    try:
        return int(note[1]), datetime.strptime(name[1], "%Y%m%d_%H%M%S")
    except ValueError:
        return None


async def _scan_host(host: PveHost) -> Tuple[List[dict], int]:
    """(Snapshots der Patch-Laeufe, Zahl der nicht lesbaren Gaeste)."""
    found: List[dict] = []
    failed = 0
    async with pve.PveClient(host, timeout=15.0) as client:
        guests = await client.get("/cluster/resources", type="vm") or []
        gate = asyncio.Semaphore(8)

        async def one(g: dict) -> None:
            nonlocal failed
            kind = g.get("type") or "qemu"
            try:
                async with gate:
                    rows = await client.get(f"/nodes/{g['node']}/{kind}/{g['vmid']}/snapshot") or []
            except pve.PveError:
                failed += 1
                return
            for row in rows:
                hit = parse(row)
                if hit:
                    found.append({"host_id": host.id, "host": host.name, "node": g["node"], "guest_type": kind,
                                  "vmid": int(g["vmid"]), "guest_name": g.get("name") or "",
                                  "name": row["name"], "run_id": hit[0], "created_at": pm._zulu(hit[1])})

        await asyncio.gather(*(one(g) for g in guests
                               if g.get("node") and g.get("vmid") and not g.get("template")))
    return found, failed


async def scan(hosts: Iterable[PveHost]) -> Tuple[List[dict], List[dict]]:
    """(Snapshots, Fehler je Host). Ein Host, der nicht antwortet, haelt die
    anderen nicht auf. Knoten desselben Clusters zaehlen nur einmal."""
    hosts = list(hosts)

    async def one(host: PveHost):
        try:
            return await asyncio.wait_for(_scan_host(host), SCAN_TIMEOUT)
        except asyncio.TimeoutError:
            return pve.PveError("Zeitüberschreitung beim Lesen der Snapshots.")
        except pve.PveError as exc:
            return exc

    found: Dict[tuple, dict] = {}
    errors: List[dict] = []
    for host, res in zip(hosts, await asyncio.gather(*(one(h) for h in hosts))):
        if isinstance(res, Exception):
            errors.append({"host": host.name, "error": str(res)})
            continue
        rows, failed = res
        if failed:
            errors.append({"host": host.name, "error": f"Snapshots von {failed} Gast/Gästen nicht lesbar."})
        for f in rows:
            found.setdefault((f["node"], f["vmid"], f["name"]), f)
    return sorted(found.values(), key=lambda f: f["name"], reverse=True), errors


def state(run: Optional[PatchRun], f: dict) -> str:
    """Wie steht der Lauf zu diesem Snapshot?

    open = kennt ihn · active = Lauf laeuft noch · reopen = haelt ihn fuer
    geloescht · adopt = hat ihn angelegt, aber nicht vermerkt · unknown = kein
    passender Lauf."""
    if run is None:
        return "unknown"
    snap = run.snapshot or {}
    if snap.get("name"):
        if snap["name"] != f["name"] or str(snap.get("vmid")) != str(f["vmid"]):
            return "unknown"
        if run.status in pm.ACTIVE_RUN:
            return "active"
        return "reopen" if snap.get("deleted_at") else "open"
    # Nur die Nummer passt: nach einer Neuinstallation zaehlen Laeufe wieder ab 1.
    # Darum muss auch die Zeit stimmen.
    at = datetime.fromisoformat(f["created_at"].rstrip("Z"))
    begin = run.started_at or run.created_at
    if begin is None or not begin - _SLACK <= at <= (run.finished_at or begin + timedelta(days=1)) + _SLACK:
        return "unknown"
    if run.status in pm.ACTIVE_RUN:
        return "active"
    return "unknown" if snap.get("volid") else "adopt"


async def _runs(db: AsyncSession, found: List[dict]) -> Dict[int, PatchRun]:
    """Die Laeufe zu den Snapshots - ueber alle Mandanten, sonst saehe ein Lauf
    eines anderen Mandanten wie verwaist aus."""
    ids = {f["run_id"] for f in found}
    if not ids:
        return {}
    rows = (await db.execute(select(PatchRun).where(PatchRun.id.in_(ids))
                             .execution_options(**tenancy.ALL_TENANTS))).scalars().all()
    return {r.id: r for r in rows}


async def reconcile(db: AsyncSession) -> int:
    """Snapshots, die noch in Proxmox liegen, ihrem Lauf zurueckgeben. Danach
    raeumt `patchmgmt.cleanup_snapshots` sie wie gewohnt auf. Laeuft im
    Patch-Takt, nie gleichzeitig mit dem Aufraeumen."""
    hosts = (await db.execute(select(PveHost).where(PveHost.enabled.is_(True)).order_by(PveHost.id))).scalars().all()
    known = set((await db.execute(select(PveHost.id))).scalars())
    found, errors = await scan(hosts)
    for e in errors:
        logger.info("Snapshots abgleichen, Proxmox %s: %s", e["host"], e["error"])
    runs = await _runs(db, found)
    changed = 0
    for f in found:
        run = runs.get(f["run_id"])
        st = state(run, f)
        if st in ("unknown", "active"):
            continue
        snap = dict(run.snapshot or {})
        here = {"host_id": f["host_id"], "node": f["node"]}
        if st == "open":
            if int(snap.get("host_id") or 0) in known:
                continue
            run.snapshot = {**snap, **here}
            pm._log(run, f"Proxmox-Host neu verbunden – Sicherung {f['name']} wieder zugeordnet.")
        elif st == "reopen":
            for k in ("deleted_at", "deleted_by", "delete_verified", "verify_after"):
                snap.pop(k, None)
            # Loeschen war schon beschlossen (und geprueft), nur nicht passiert.
            run.snapshot = {**snap, **here, "delete_after": pm._zulu(datetime.utcnow()),
                            "skip_check": True, "keep": False}
            pm._log(run, "Sicherung war trotz Löschung noch in Proxmox vorhanden — wird erneut gelöscht.", "warning")
        else:
            run.snapshot = {**snap, **here, "mode": "snapshot", "name": f["name"], "vmid": f["vmid"],
                            "guest_type": f["guest_type"], "guest_name": f["guest_name"],
                            "created_at": f["created_at"]}
            pm._log(run, f"Snapshot {f['name']} in Proxmox gefunden und dem Lauf zugeordnet.")
        changed += 1
    await db.commit()
    return changed


def _job_state(f: dict) -> dict:
    """Loeschauftrag zu diesem Snapshot: laeuft er, woran ist er gescheitert?"""
    out = {"deleting": False, "delete_error": None}
    for job in pvemanage.SNAPSHOT_JOBS.values():
        if job["host_id"] != f["host_id"] or job["vmid"] != f["vmid"]:
            continue
        for item in job["items"]:
            if item["name"] == f["name"]:
                out = {"deleting": item["status"] in ("pending", "running"), "delete_error": item["error"]}
    return out


async def foreign(db: AsyncSession) -> dict:
    """Snapshots aus Patch-Laeufen, die in der Liste der Sicherungen fehlen:
    {"items": [...], "errors": [...]}. `reason`: unknown (kein Lauf), tenant
    (Rechner eines anderen Mandanten), pending (der naechste Abgleich holt ihn)."""
    hosts = (await db.execute(select(PveHost).where(PveHost.enabled.is_(True)).order_by(PveHost.id))).scalars().all()
    found, errors = await scan(hosts)
    runs = await _runs(db, found)
    # Dieselbe Abfrage mit Mandanten-Filter: was steht in der Liste dieses Benutzers?
    visible = set((await db.execute(select(PatchRun.id).where(PatchRun.id.in_(list(runs))))).scalars()) if runs else set()
    tenants: Dict[int, str] = {}
    if not tenancy.forced() and set(runs) - visible:
        rows = await db.execute(select(PatchRun.id, Tenant.name).join(Agent, Agent.id == PatchRun.agent_id)
                                .join(Tenant, Tenant.id == Agent.tenant_id)
                                .where(PatchRun.id.in_(set(runs) - visible))
                                .execution_options(**tenancy.ALL_TENANTS))
        tenants = {rid: name for rid, name in rows}
    items = []
    for f in found:
        st = state(runs.get(f["run_id"]), f)
        if st == "unknown":
            items.append({**f, "reason": "unknown", **_job_state(f)})
        elif f["run_id"] not in visible:
            items.append({**f, "reason": "tenant", "tenant": tenants.get(f["run_id"])})
        elif st in ("reopen", "adopt"):
            items.append({**f, "reason": "pending"})
    return {"items": items, "errors": errors}


async def delete_foreign(db: AsyncSession, wanted: Iterable[Tuple[int, int, str]], user: str) -> dict:
    """Snapshots ohne Lauf loeschen. `wanted`: (Host, VM-ID, Name). Vorher wird neu
    gelesen: geloescht wird nur, was jetzt noch da ist und zu keinem Lauf gehoert."""
    wanted = set(wanted)
    listed = {(f["host_id"], f["vmid"], f["name"]): f for f in (await foreign(db))["items"]
              if f["reason"] == "unknown" and not f["deleting"]}
    groups: Dict[tuple, List[str]] = {}
    errors = []
    for key in sorted(wanted):
        f = listed.get(key)
        if f is None:
            errors.append({"vmid": key[1], "name": key[2], "error": "nicht (mehr) ohne Lauf in Proxmox gefunden"})
            continue
        groups.setdefault((f["host_id"], f["node"], f["guest_type"], f["vmid"]), []).append(f["name"])
    queued = 0
    for (host_id, node, kind, vmid), names in groups.items():
        host = await db.get(PveHost, host_id)
        try:
            pvemanage.start_snapshot_bulk_delete(host, node, kind, vmid, names, user)
            queued += len(names)
        except pve.PveError as exc:
            errors += [{"vmid": vmid, "name": n, "error": str(exc)} for n in names]
    return {"queued": queued, "errors": errors}
