# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Proxmox VE verwalten: Übersicht (Knoten, Gäste,
#               Speicher), Gäste starten/stoppen, Snapshots, Sicherungen und
#               Wiederherstellen, Hardware, Platte, Migrieren, Klonen, Löschen,
#               Knoten-Status und Tasks mit Protokoll
# ==============================================================================
"""
Proxmox VE komplett aus RIMPERIO (Weboberfläche und App) verwalten.

Alles läuft über die Proxmox-API mit dem gespeicherten API-Token des Hosts
(app/pve.py). Schreibende Aufrufe liefern in der Regel eine UPID - den Task
auf dem Knoten. Den fragt die Oberfläche über `task_detail` ab, bis er fertig
ist; so sieht man auch, was Proxmox dazu protokolliert.

Eingaben, die in einen Pfad der Proxmox-API wandern (Knoten, Speicher,
Snapshot-Namen, Laufwerke), prüft dieses Modul selbst - ein Name wie
`../../access` darf nie bis zu Proxmox durchkommen.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from . import pve
from .models import PveHost

PveError = pve.PveError

_NODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,99}$")
_STORAGE = re.compile(r"^[A-Za-z][A-Za-z0-9.\-_]{0,99}$")
_SNAP = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{1,39}$")
_DISK = re.compile(r"^(scsi|virtio|sata|ide|efidisk|tpmstate)\d{1,2}$|^rootfs$|^mp\d{1,3}$")
_SIZE = re.compile(r"^\+?\d{1,6}(\.\d{1,3})?[KMGT]?$")
_VOLID = re.compile(r"^[A-Za-z][A-Za-z0-9.\-_]{0,99}:[A-Za-z0-9._\-/]{1,250}$")
_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-+.]{0,63}$")
_UPID = re.compile(r"^UPID:[A-Za-z0-9.\-]+:[0-9A-Fa-f:]+:[A-Za-z0-9_\-]*:[^/\s]*:[A-Za-z0-9@.\-_!]+:$")

GUEST_TYPES = ("qemu", "lxc")
POWER_ACTIONS = {
    # Aktion: (Proxmox-Befehl, nur für, Bestätigungswort oder "")
    "start": ("start", GUEST_TYPES, ""),
    "shutdown": ("shutdown", GUEST_TYPES, ""),
    "reboot": ("reboot", GUEST_TYPES, ""),
    "stop": ("stop", GUEST_TYPES, "STOP"),
    "reset": ("reset", ("qemu",), "RESET"),
    "suspend": ("suspend", GUEST_TYPES, ""),
    "resume": ("resume", GUEST_TYPES, ""),
}
NODE_ACTIONS = {
    # Aktion: (Pfad, Daten, Bestätigungswort)
    "reboot": ("status", {"command": "reboot"}, "REBOOT"),
    "shutdown": ("status", {"command": "shutdown"}, "SHUTDOWN"),
    "startall": ("startall", {}, ""),
    "stopall": ("stopall", {}, "STOPALL"),
}
BACKUP_MODES = ("snapshot", "suspend", "stop")
COMPRESS = ("zstd", "lzo", "gzip", "0")


# =============================================================================
# Prüfen
# =============================================================================
def check_node(node: str) -> str:
    if not _NODE.match(node or ""):
        raise PveError("Ungültiger Knotenname.")
    return node


def check_type(guest_type: str) -> str:
    if guest_type not in GUEST_TYPES:
        raise PveError("Typ muss qemu (VM) oder lxc (Container) sein.")
    return guest_type


def check_vmid(vmid: Any) -> int:
    try:
        value = int(vmid)
    except (TypeError, ValueError) as exc:
        raise PveError("Ungültige VM-ID.") from exc
    if not 100 <= value <= 999_999_999:
        raise PveError("Die VM-ID liegt zwischen 100 und 999999999.")
    return value


def check_storage(storage: str) -> str:
    if not _STORAGE.match(storage or ""):
        raise PveError("Ungültiger Speichername.")
    return storage


def check_snapshot(name: str) -> str:
    if not _SNAP.match(name or ""):
        raise PveError("Snapshot-Name: mit einem Buchstaben beginnen, 2 bis 40 Zeichen, nur Buchstaben, Ziffern, _ und -.")
    if name == "current":
        raise PveError("„current“ ist bei Proxmox reserviert.")
    return name


def check_volid(volid: str) -> str:
    if not _VOLID.match(volid or "") or ".." in volid:
        raise PveError("Ungültige Datei (volid).")
    return volid


def check_upid(upid: str) -> str:
    if not _UPID.match(upid or ""):
        raise PveError("Ungültige Task-ID (UPID).")
    return upid


def guest_path(node: str, guest_type: str, vmid: Any) -> str:
    return f"/nodes/{check_node(node)}/{check_type(guest_type)}/{check_vmid(vmid)}"


def _num(value: Any, default: float = 0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _tags(raw: Any) -> List[str]:
    return [t for t in re.split(r"[;,\s]+", str(raw or "")) if t]


# =============================================================================
# Übersicht
# =============================================================================
def shape_resources(rows: List[dict]) -> dict:
    """/cluster/resources → Knoten, Gäste, Speicher (ohne Vorlagen bei den Gästen)."""
    nodes, guests, templates, storages = [], [], [], []
    for r in rows or []:
        kind = r.get("type")
        if kind == "node":
            nodes.append({"node": r.get("node"), "status": r.get("status") or "unknown",
                          "cpu": _num(r.get("cpu")), "maxcpu": int(_num(r.get("maxcpu"))),
                          "mem": int(_num(r.get("mem"))), "maxmem": int(_num(r.get("maxmem"))),
                          "disk": int(_num(r.get("disk"))), "maxdisk": int(_num(r.get("maxdisk"))),
                          "uptime": int(_num(r.get("uptime")))})
        elif kind in GUEST_TYPES:
            g = {"vmid": int(_num(r.get("vmid"))), "name": r.get("name") or "", "node": r.get("node"),
                 "type": kind, "status": r.get("status") or "unknown",
                 "cpu": _num(r.get("cpu")), "maxcpu": int(_num(r.get("maxcpu"))),
                 "mem": int(_num(r.get("mem"))), "maxmem": int(_num(r.get("maxmem"))),
                 "disk": int(_num(r.get("disk"))), "maxdisk": int(_num(r.get("maxdisk"))),
                 "uptime": int(_num(r.get("uptime"))), "tags": _tags(r.get("tags")),
                 "lock": r.get("lock") or None, "hastate": r.get("hastate") or None,
                 "template": bool(r.get("template"))}
            (templates if g["template"] else guests).append(g)
        elif kind == "storage":
            storages.append({"storage": r.get("storage"), "node": r.get("node"),
                             "status": r.get("status") or "unknown", "type": r.get("plugintype") or "",
                             "content": [c for c in str(r.get("content") or "").split(",") if c],
                             "shared": bool(r.get("shared")),
                             "disk": int(_num(r.get("disk"))), "maxdisk": int(_num(r.get("maxdisk")))})
    key = lambda x: (x.get("node") or "", x.get("vmid") or 0)  # noqa: E731
    return {"nodes": sorted(nodes, key=lambda n: n["node"] or ""), "guests": sorted(guests, key=key),
            "templates": sorted(templates, key=key),
            "storages": sorted(storages, key=lambda s: (s["node"] or "", s["storage"] or ""))}


async def overview(host: PveHost) -> dict:
    out = {"host_id": host.id, "host": host.name, "url": host.url, "cluster": None, "quorate": None,
           "nodes": [], "guests": [], "templates": [], "storages": [], "error": None}
    try:
        async with pve.PveClient(host, timeout=20.0) as client:
            rows = await client.get("/cluster/resources") or []
            try:
                status = await client.get("/cluster/status") or []
            except PveError:
                status = []
    except PveError as exc:
        out["error"] = str(exc)
        return out
    out.update(shape_resources(rows))
    for s in status:
        if s.get("type") == "cluster":
            out["cluster"], out["quorate"] = s.get("name"), bool(s.get("quorate"))
    return out


async def node_detail(host: PveHost, node: str) -> dict:
    check_node(node)
    async with pve.PveClient(host, timeout=20.0) as client:
        st = await client.get(f"/nodes/{node}/status") or {}
        storages = await client.get(f"/nodes/{node}/storage") or []
        try:
            services = await client.get(f"/nodes/{node}/services") or []
        except PveError:
            services = []
        try:
            tasks = await client.get(f"/nodes/{node}/tasks", limit=30) or []
        except PveError:
            tasks = []
    cpuinfo, mem, root, swap = st.get("cpuinfo") or {}, st.get("memory") or {}, st.get("rootfs") or {}, st.get("swap") or {}
    return {
        "node": node, "cpu": _num(st.get("cpu")), "wait": _num(st.get("wait")),
        "loadavg": [str(x) for x in (st.get("loadavg") or [])],
        "cpu_model": cpuinfo.get("model") or "", "cpus": int(_num(cpuinfo.get("cpus"))),
        "sockets": int(_num(cpuinfo.get("sockets"))),
        "mem": int(_num(mem.get("used"))), "maxmem": int(_num(mem.get("total"))),
        "swap": int(_num(swap.get("used"))), "maxswap": int(_num(swap.get("total"))),
        "rootfs": int(_num(root.get("used"))), "maxrootfs": int(_num(root.get("total"))),
        "uptime": int(_num(st.get("uptime"))), "kernel": st.get("kversion") or "",
        "pveversion": st.get("pveversion") or "",
        "storages": [{"storage": s.get("storage"), "type": s.get("type") or "",
                      "active": bool(s.get("active")), "enabled": s.get("enabled", 1) not in (0, "0"),
                      "shared": bool(s.get("shared")),
                      "content": [c for c in str(s.get("content") or "").split(",") if c],
                      "used": int(_num(s.get("used"))), "total": int(_num(s.get("total")))}
                     for s in storages],
        "services": [{"name": s.get("name") or s.get("service"), "state": s.get("state") or "",
                      "desc": s.get("desc") or ""} for s in services],
        "tasks": [shape_task(t) for t in tasks],
    }


async def node_action(host: PveHost, node: str, action: str, confirm: str = "") -> str:
    check_node(node)
    if action not in NODE_ACTIONS:
        raise PveError("Unbekannte Aktion für den Knoten.")
    path, data, word = NODE_ACTIONS[action]
    if word and confirm != word:
        raise PveError(f"Bestätigung fehlt: bitte „{word}“ eingeben.")
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.post(f"/nodes/{node}/{path}", data or None) or "")


# =============================================================================
# Ein Gast
# =============================================================================
_CONFIG_KEYS = ("name", "hostname", "cores", "sockets", "cpu", "memory", "balloon", "swap", "onboot",
                "startup", "description", "ostype", "tags", "protection", "agent", "boot", "bios",
                "machine", "arch", "unprivileged", "features", "nameserver", "searchdomain", "template", "lock")
_DISK_KEY = re.compile(r"^(scsi|virtio|sata|ide|efidisk|tpmstate|unused)\d+$|^rootfs$|^mp\d+$")
_NET_KEY = re.compile(r"^net\d+$")


def shape_config(guest_type: str, cfg: dict) -> dict:
    """Nur, was man in der App sehen und ändern will - aufbereitet."""
    out = {k: cfg[k] for k in _CONFIG_KEYS if k in cfg}
    out["tags"] = _tags(cfg.get("tags"))
    out["onboot"] = str(cfg.get("onboot", "0")) == "1"
    out["protection"] = str(cfg.get("protection", "0")) == "1"
    if guest_type == "qemu":
        out["agent"] = str(cfg.get("agent") or "").split(",")[0] in ("1", "enabled=1")
    disks, nets = [], []
    for key in sorted(cfg):
        value = str(cfg[key])
        if _DISK_KEY.match(key):
            if "media=cdrom" in value:
                disks.append({"key": key, "value": value, "cdrom": True, "size": ""})
                continue
            size = re.search(r"size=([0-9.]+[KMGT]?)", value)
            disks.append({"key": key, "value": value, "cdrom": False, "size": size.group(1) if size else "",
                          "resizable": not key.startswith(("unused", "efidisk", "tpmstate"))})
        elif _NET_KEY.match(key):
            mac = re.search(r"(?i)([0-9a-f]{2}(?::[0-9a-f]{2}){5})", value)
            bridge = re.search(r"bridge=([^,]+)", value)
            ip = re.search(r"\bip=([^,]+)", value)
            nets.append({"key": key, "value": value, "mac": mac.group(1) if mac else "",
                         "bridge": bridge.group(1) if bridge else "", "ip": ip.group(1) if ip else ""})
    out["disks"], out["nets"] = disks, nets
    return out


def shape_task(t: dict) -> dict:
    status = str(t.get("status") or "")
    return {"upid": t.get("upid"), "node": t.get("node"), "type": t.get("type") or "",
            "id": str(t.get("id") or ""), "user": t.get("user") or "",
            "starttime": int(_num(t.get("starttime"))), "endtime": int(_num(t.get("endtime"))) or None,
            "status": status or ("running" if not t.get("endtime") else ""),
            "ok": status == "OK", "running": not t.get("endtime") and not status}


async def guest_detail(host: PveHost, node: str, guest_type: str, vmid: int) -> dict:
    base = guest_path(node, guest_type, vmid)
    async with pve.PveClient(host, timeout=20.0) as client:
        status = await client.get(f"{base}/status/current") or {}
        cfg = await client.get(f"{base}/config") or {}

        async def opt(path: str, default, **params):
            try:
                return await client.get(path, **params) or default
            except PveError:
                return default

        snaps, tasks, node_rows, storages = await asyncio.gather(
            opt(f"{base}/snapshot", []),
            opt(f"/nodes/{node}/tasks", [], vmid=vmid, limit=20),
            opt("/nodes", []),
            opt(f"/nodes/{node}/storage", [], content="backup", enabled=1),
        )
        backups: List[dict] = []
        for s in storages:
            name = s.get("storage")
            if not name or not _STORAGE.match(name):
                continue
            for item in await opt(f"/nodes/{node}/storage/{name}/content", [], content="backup", vmid=vmid):
                backups.append({"volid": item.get("volid"), "storage": name, "size": int(_num(item.get("size"))),
                                "ctime": int(_num(item.get("ctime"))), "notes": item.get("notes") or "",
                                "protected": bool(item.get("protected")), "format": item.get("format") or ""})
        ips: List[str] = []
        if status.get("status") == "running":
            ips = await pve._guest_ips(client, {"node": node, "type": guest_type, "vmid": vmid,
                                                "qga": guest_type == "qemu"})
    snapshots = [{"name": s.get("name"), "description": (s.get("description") or "").strip(),
                  "snaptime": int(_num(s.get("snaptime"))) or None, "vmstate": bool(s.get("vmstate")),
                  "parent": s.get("parent")} for s in snaps if s.get("name") != "current"]
    snapshots.sort(key=lambda s: s["snaptime"] or 0, reverse=True)
    backups.sort(key=lambda b: b["ctime"], reverse=True)
    return {
        "node": node, "type": guest_type, "vmid": vmid,
        "name": status.get("name") or cfg.get("name") or cfg.get("hostname") or "",
        "status": status.get("status") or "unknown", "qmpstatus": status.get("qmpstatus"),
        "lock": status.get("lock") or cfg.get("lock"), "ha": (status.get("ha") or {}).get("managed") == 1,
        "cpu": _num(status.get("cpu")), "cpus": _num(status.get("cpus")),
        "mem": int(_num(status.get("mem"))), "maxmem": int(_num(status.get("maxmem"))),
        "disk": int(_num(status.get("disk"))), "maxdisk": int(_num(status.get("maxdisk"))),
        "netin": int(_num(status.get("netin"))), "netout": int(_num(status.get("netout"))),
        "uptime": int(_num(status.get("uptime"))), "ips": ips,
        "config": shape_config(guest_type, cfg),
        "snapshots": snapshots, "backups": backups,
        "tasks": [shape_task(t) for t in tasks],
        "nodes": sorted(n.get("node") for n in node_rows if n.get("node") and n.get("status") == "online"),
        "backup_storages": sorted(s.get("storage") for s in storages if s.get("storage")),
    }


async def power(host: PveHost, node: str, guest_type: str, vmid: int, action: str, confirm: str = "") -> str:
    base = guest_path(node, guest_type, vmid)
    if action not in POWER_ACTIONS:
        raise PveError("Unbekannte Aktion.")
    command, types, word = POWER_ACTIONS[action]
    if guest_type not in types:
        raise PveError("Diese Aktion gibt es nur für VMs.")
    if word and confirm != word:
        raise PveError(f"Bestätigung fehlt: bitte „{word}“ eingeben.")
    data: Dict[str, str] = {}
    if action == "suspend" and guest_type == "qemu":
        data["todisk"] = "0"
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.post(f"{base}/status/{command}", data or None) or "")


async def snapshot_create(host: PveHost, node: str, guest_type: str, vmid: int, name: str,
                          description: str = "", vmstate: bool = False) -> str:
    base = guest_path(node, guest_type, vmid)
    data = {"snapname": check_snapshot(name), "description": (description or "")[:500]}
    if vmstate and guest_type == "qemu":
        data["vmstate"] = "1"
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.post(f"{base}/snapshot", data) or "")


async def snapshot_delete(host: PveHost, node: str, guest_type: str, vmid: int, name: str) -> str:
    base = guest_path(node, guest_type, vmid)
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.delete(f"{base}/snapshot/{quote(check_snapshot(name))}") or "")


# Mehrere Snapshots eines Gasts loeschen. Proxmox sperrt den Gast waehrend eines
# Loeschens; ein zweiter Auftrag zur selben Zeit scheitert mit "VM is locked".
# Darum nacheinander im Hintergrund: einer, warten bis der Task fertig ist, der
# naechste. Der Stand liegt im Speicher (nach einem Neustart vergessen).
SNAPSHOT_JOBS: Dict[str, dict] = {}
BULK_MAX = 100
BULK_TASK_TIMEOUT = 1800                    # Sekunden je Snapshot
_log = logging.getLogger("rimperio.pvemanage")


def _job_view(job: dict) -> dict:
    items = job["items"]
    return {**job, "done": sum(1 for i in items if i["status"] == "deleted"),
            "failed": sum(1 for i in items if i["status"] == "failed"), "total": len(items)}


def snapshot_job(job_id: str) -> Optional[dict]:
    job = SNAPSHOT_JOBS.get(job_id)
    return _job_view(job) if job else None


def start_snapshot_bulk_delete(host: PveHost, node: str, guest_type: str, vmid: int,
                               names: List[str], user: str) -> dict:
    guest_path(node, guest_type, vmid)                  # prueft Knoten, Typ, VM-ID
    clean = list(dict.fromkeys(check_snapshot(n) for n in names))
    if not clean:
        raise PveError("Keine Snapshots ausgewählt.")
    if len(clean) > BULK_MAX:
        raise PveError(f"Höchstens {BULK_MAX} Snapshots auf einmal.")
    for j in SNAPSHOT_JOBS.values():
        if j["host_id"] == host.id and j["vmid"] == int(vmid) and j["status"] == "running":
            raise PveError("Für diesen Gast läuft bereits ein Löschauftrag.")
    if len(SNAPSHOT_JOBS) > 200:                        # alte, fertige Auftraege vergessen
        for k in sorted((k for k, j in SNAPSHOT_JOBS.items() if j["status"] != "running"),
                        key=lambda k: SNAPSHOT_JOBS[k]["started_at"])[:100]:
            SNAPSHOT_JOBS.pop(k, None)
    job = {"id": uuid.uuid4().hex[:12], "host_id": host.id, "host": host.name, "node": node,
           "guest_type": guest_type, "vmid": int(vmid), "user": user, "status": "running",
           "started_at": datetime.utcnow().isoformat(timespec="seconds") + "Z", "finished_at": None,
           "items": [{"name": n, "status": "pending", "upid": None, "error": None} for n in clean]}
    SNAPSHOT_JOBS[job["id"]] = job
    asyncio.create_task(_run_bulk_delete(host, job))
    return _job_view(job)


async def _wait_task(host: PveHost, node: str, upid: str) -> dict:
    waited = 0.0
    while True:
        st = await pve.task_status(host, pve.node_of_upid(upid, node), upid)
        if st["done"] or waited >= BULK_TASK_TIMEOUT:
            return st if st["done"] else {"done": True, "ok": False, "exitstatus": "Zeitüberschreitung"}
        await asyncio.sleep(2)
        waited += 2


async def _run_bulk_delete(host: PveHost, job: dict) -> None:
    from . import journal, patchmgmt
    from .database import async_session
    node, gtype, vmid = job["node"], job["guest_type"], job["vmid"]
    for item in job["items"]:
        item["status"] = "running"
        try:
            item["upid"] = await snapshot_delete(host, node, gtype, vmid, item["name"])
            st = await _wait_task(host, node, item["upid"]) if item["upid"] else {"ok": True}
            if st["ok"]:
                item["status"] = "deleted"
            else:
                item["status"], item["error"] = "failed", st.get("exitstatus") or "fehlgeschlagen"
        except Exception as exc:                        # PveError, Netz - weiter mit dem naechsten
            item["status"], item["error"] = "failed", str(exc)[:300]
        if item["status"] == "deleted":
            try:
                async with async_session() as db:
                    await patchmgmt.mark_deleted_by_name(db, host.id, vmid, item["name"], job["user"])
                    await db.commit()
            except Exception as exc:                    # defensiv
                _log.warning("Patch-Lauf zum Snapshot %s nicht nachgezogen: %s", item["name"], exc)
    job["status"] = "done"
    job["finished_at"] = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    view = _job_view(job)
    await journal.write(category="rmm", event="pve.snapshot.bulk_deleted", actor=job["user"],
                        target=f"{job['host']}/{node}/{vmid}", ok=view["failed"] == 0,
                        level="info" if view["failed"] == 0 else "warning",
                        detail={"names": [i["name"] for i in job["items"]],
                                "failed": {i["name"]: i["error"] for i in job["items"] if i["status"] == "failed"}},
                        message=f"{view['done']} von {view['total']} Snapshot(s) von Proxmox-Gast {vmid} "
                                f"({job['host']}/{node}) gelöscht.")


async def snapshot_rollback(host: PveHost, node: str, guest_type: str, vmid: int, name: str,
                            start: bool = False) -> str:
    base = guest_path(node, guest_type, vmid)
    data = {"start": "1"} if start else None
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.post(f"{base}/snapshot/{quote(check_snapshot(name))}/rollback", data) or "")


async def backup_now(host: PveHost, node: str, guest_type: str, vmid: int, storage: str = "",
                     mode: str = "snapshot", compress: str = "zstd", notes: str = "",
                     protected: bool = False) -> str:
    guest_path(node, guest_type, vmid)
    if mode not in BACKUP_MODES:
        raise PveError("Modus: snapshot, suspend oder stop.")
    if compress not in COMPRESS:
        raise PveError("Kompression: zstd, lzo, gzip oder 0.")
    data = {"vmid": str(vmid), "mode": mode, "compress": compress,
            "notes-template": (notes or "{{guestname}} – RIMPERIO")[:200]}
    storage = storage or host.default_storage or ""
    if storage:
        data["storage"] = check_storage(storage)
    if protected:
        data["protected"] = "1"
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.post(f"/nodes/{node}/vzdump", data) or "")


async def backup_delete(host: PveHost, node: str, volid: str) -> str:
    check_node(node)
    storage = check_volid(volid).split(":", 1)[0]
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.delete(f"/nodes/{node}/storage/{check_storage(storage)}/content/"
                                       f"{quote(volid, safe='')}") or "")


async def next_vmid(host: PveHost) -> int:
    async with pve.PveClient(host, timeout=15.0) as client:
        return int(await client.get("/cluster/nextid") or 0)


async def restore(host: PveHost, node: str, guest_type: str, volid: str, vmid: Optional[int] = None,
                  storage: str = "", force: bool = False, start: bool = False, unique: bool = True) -> dict:
    """Sicherung als neuen Gast (freie ID) oder über einen vorhandenen (force)."""
    check_node(node)
    check_type(guest_type)
    check_volid(volid)
    async with pve.PveClient(host, timeout=60.0) as client:
        target = check_vmid(vmid) if vmid else int(await client.get("/cluster/nextid") or 0)
        data: Dict[str, str] = {"vmid": str(target)}
        if guest_type == "qemu":
            data["archive"] = volid
            if unique:
                data["unique"] = "1"
        else:
            data["ostemplate"], data["restore"] = volid, "1"
            if unique:
                data["unique"] = "1"
        if storage:
            data["storage"] = check_storage(storage)
        if force:
            data["force"] = "1"
        if start:
            data["start"] = "1"
        upid = await client.post(f"/nodes/{node}/{guest_type}", data)
    return {"upid": str(upid or ""), "vmid": target}


# Was sich in der App ändern lässt: Schlüssel → Art. Alles andere bleibt Sache
# der Weboberfläche von Proxmox (Laufwerke anlegen, PCI, Netzwerk …).
_EDIT_QEMU = {"name": "name", "cores": "int", "sockets": "int", "memory": "int", "balloon": "int",
              "onboot": "bool", "protection": "bool", "description": "text", "tags": "tags",
              "agent": "bool", "startup": "text"}
_EDIT_LXC = {"hostname": "name", "cores": "int", "memory": "int", "swap": "int", "onboot": "bool",
             "protection": "bool", "description": "text", "tags": "tags", "startup": "text"}
_LIMITS = {"cores": (1, 512), "sockets": (1, 16), "memory": (16, 16 * 1024 * 1024),
           "balloon": (0, 16 * 1024 * 1024), "swap": (0, 16 * 1024 * 1024)}


def config_changes(guest_type: str, changes: Dict[str, Any]) -> Dict[str, str]:
    """Geprüfte Änderungen als Proxmox-Formular. Leere Texte löschen den Schlüssel."""
    allowed = _EDIT_QEMU if check_type(guest_type) == "qemu" else _EDIT_LXC
    data: Dict[str, str] = {}
    delete: List[str] = []
    for key, value in (changes or {}).items():
        kind = allowed.get(key)
        if kind is None:
            raise PveError(f"„{key}“ lässt sich hier nicht ändern.")
        if kind == "int":
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise PveError(f"{key}: bitte eine ganze Zahl.") from exc
            lo, hi = _LIMITS[key]
            if not lo <= number <= hi:
                raise PveError(f"{key}: erlaubt sind {lo} bis {hi}.")
            data[key] = str(number)
        elif kind == "bool":
            data[key] = "1" if value in (True, 1, "1", "true", "on") else "0"
        elif kind == "name":
            text = str(value or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9\-.]{0,61}[A-Za-z0-9])?", text):
                raise PveError("Name: nur Buchstaben, Ziffern, - und ., höchstens 63 Zeichen (DNS-Name).")
            data[key] = text
        elif kind == "tags":
            tags = value if isinstance(value, list) else _tags(value)
            tags = [str(t).strip().lower() for t in tags if str(t).strip()]
            for t in tags:
                if not _TAG.match(t):
                    raise PveError(f"Ungültiger Tag „{t}“.")
            if tags:
                data[key] = ";".join(dict.fromkeys(tags))
            else:
                delete.append(key)
        else:
            text = str(value or "")
            if len(text) > 8000:
                raise PveError(f"{key}: zu lang.")
            if key == "startup" and text and not re.fullmatch(r"(order=\d+|up=\d+|down=\d+)(,(order|up|down)=\d+)*", text):
                raise PveError("Start-Reihenfolge z. B. order=1,up=30,down=60.")
            if text.strip():
                data[key] = text
            else:
                delete.append(key)
    if delete:
        data["delete"] = ",".join(delete)
    if not data:
        raise PveError("Nichts zu ändern.")
    return data


async def update_config(host: PveHost, node: str, guest_type: str, vmid: int, changes: Dict[str, Any]) -> str:
    base = guest_path(node, guest_type, vmid)
    data = config_changes(guest_type, changes)
    async with pve.PveClient(host, timeout=30.0) as client:
        return str(await client.put(f"{base}/config", data) or "")


async def resize_disk(host: PveHost, node: str, guest_type: str, vmid: int, disk: str, size: str) -> str:
    base = guest_path(node, guest_type, vmid)
    if not _DISK.match(disk or ""):
        raise PveError("Ungültiges Laufwerk.")
    size = (size or "").strip().upper()
    if not _SIZE.match(size):
        raise PveError("Größe z. B. +10G (um 10 GiB vergrößern) oder 64G (neue Größe).")
    if not size.startswith("+") and not size[-1:].isalpha():
        size += "G"
    async with pve.PveClient(host, timeout=60.0) as client:
        return str(await client.put(f"{base}/resize", {"disk": disk, "size": size}) or "")


async def migrate(host: PveHost, node: str, guest_type: str, vmid: int, target: str, online: bool = True) -> str:
    base = guest_path(node, guest_type, vmid)
    check_node(target)
    if target == node:
        raise PveError("Der Gast liegt schon auf diesem Knoten.")
    data = {"target": target}
    if online:
        data["online" if guest_type == "qemu" else "restart"] = "1"
        if guest_type == "qemu":
            data["with-local-disks"] = "1"
    async with pve.PveClient(host, timeout=60.0) as client:
        return str(await client.post(f"{base}/migrate", data) or "")


async def clone(host: PveHost, node: str, guest_type: str, vmid: int, name: str = "",
                newid: Optional[int] = None, full: bool = True, target: str = "", storage: str = "") -> dict:
    base = guest_path(node, guest_type, vmid)
    async with pve.PveClient(host, timeout=60.0) as client:
        new = check_vmid(newid) if newid else int(await client.get("/cluster/nextid") or 0)
        data: Dict[str, str] = {"newid": str(new), "full": "1" if full else "0"}
        if name:
            config_changes(guest_type, {"name" if guest_type == "qemu" else "hostname": name})
            data["name" if guest_type == "qemu" else "hostname"] = name.strip()
        if target:
            data["target"] = check_node(target)
        if storage:
            data["storage"] = check_storage(storage)
        upid = await client.post(f"{base}/clone", data)
    return {"upid": str(upid or ""), "vmid": new}


async def destroy(host: PveHost, node: str, guest_type: str, vmid: int, confirm: str, purge: bool = True) -> str:
    base = guest_path(node, guest_type, vmid)
    if str(confirm).strip() != str(vmid):
        raise PveError(f"Bestätigung fehlt: bitte die VM-ID {vmid} eingeben.")
    async with pve.PveClient(host, timeout=30.0) as client:
        status = await client.get(f"{base}/status/current") or {}
        if status.get("status") == "running":
            raise PveError("Der Gast läuft noch – erst stoppen, dann löschen.")
        params = {"purge": "1", "destroy-unreferenced-disks": "1"} if purge else None
        return str(await client.delete(base, params) or "")


# =============================================================================
# Tasks
# =============================================================================
async def tasks(host: PveHost, node: str = "", vmid: Optional[int] = None, limit: int = 50) -> List[dict]:
    async with pve.PveClient(host, timeout=20.0) as client:
        rows = await client.get("/cluster/tasks") or []
    out = []
    for t in rows:
        if node and t.get("node") != node:
            continue
        if vmid and str(t.get("id") or "") != str(vmid):
            continue
        out.append(shape_task(t))
    out.sort(key=lambda t: t["starttime"], reverse=True)
    return out[:limit]


async def task_detail(host: PveHost, upid: str, limit: int = 400) -> dict:
    check_upid(upid)
    node = check_node(pve.node_of_upid(upid, ""))
    path = f"/nodes/{node}/tasks/{quote(upid, safe='')}"
    async with pve.PveClient(host, timeout=20.0) as client:
        st = await client.get(f"{path}/status") or {}
        try:
            lines = await client.get(f"{path}/log", start=0, limit=5000) or []
        except PveError:
            lines = []
    text = [str(line.get("t", "")) for line in lines][-limit:]
    task = shape_task({**st, "upid": upid, "node": node})
    task["running"] = st.get("status") == "running"
    task["status"] = "running" if task["running"] else str(st.get("exitstatus") or "")
    task["ok"] = task["status"] == "OK"
    task["log"] = text
    return task


async def stop_task(host: PveHost, upid: str) -> None:
    check_upid(upid)
    node = check_node(pve.node_of_upid(upid, ""))
    async with pve.PveClient(host, timeout=20.0) as client:
        await client.delete(f"/nodes/{node}/tasks/{quote(upid, safe='')}")
