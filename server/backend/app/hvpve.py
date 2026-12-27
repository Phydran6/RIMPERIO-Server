# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Hypervisor-Überwachung: Proxmox VE über die API
#               abfragen und in die gemeinsame Form bringen (app/hypervisor.py)
# ==============================================================================
"""
Proxmox VE für die Hypervisor-Überwachung abfragen.

Je Abfrage (Standard alle 5 Minuten):

* ``/cluster/resources`` – Knoten, Gäste, Speicher mit CPU, RAM, Platte, Netz-
  und Plattenzählern (daraus werden Raten in Byte/s),
* ``/cluster/status`` – Clustername, Quorum, Knoten online,
* ``/cluster/ha/status/current`` – HA-Dienste,
* ``/cluster/tasks`` – fehlgeschlagene Tasks, letzte Sicherung (vzdump) je Knoten,
* ``/cluster/backup-info/not-backed-up`` – Gäste ohne Sicherungsauftrag,
* je Knoten online: ``status`` (Last, IO-Wartezeit, Swap, Version, Kernel),
  ``disks/list`` (Platten; SMART und Verschleiß nur, wenn eingeschaltet),
  ``disks/zfs`` (Pools),
  ``certificates/info`` (Ablauf), ``replication`` (Replikationsjobs),
* alle 30 Minuten je Gast die Snapshots (für „Snapshot zu alt“).

**SMART ist ab Werk aus** (``skipsmart=1``, Einstellung ``pve_smart``): Sonst
ruft Proxmox bei jeder Abfrage ``smartctl`` für jede Platte auf. Manche
USB-Adapter hängen sich daran auf, der Kernel setzt sie dann alle paar Minuten
zurück - mitten in laufenden Kopien.

Was nicht lesbar ist (fehlendes Recht, älteres Proxmox), fehlt einfach – nur
``/cluster/resources`` muss gehen. Ein Knoten, dessen Status nicht lesbar
war, steht in ``unread``: über seine Platten, Pools und Zertifikate sagt
dieser Bericht dann nichts (keine falsche Entwarnung).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from . import pve, pvemanage
from .models import PveHost

PveError = pve.PveError

SNAPSHOT_EVERY = timedelta(minutes=30)
_COUNTERS = ("netin", "netout", "diskread", "diskwrite")
_STATE = {"running": "running", "stopped": "stopped", "paused": "paused", "suspended": "paused",
          "prelaunch": "starting"}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _iso(ts: Any) -> Optional[str]:
    t = _num(ts)
    if t <= 0:
        return None
    return datetime.utcfromtimestamp(t).isoformat(timespec="seconds") + "Z"


def _parse(text: Any) -> Optional[datetime]:
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).rstrip("Z"))
    except ValueError:
        return None


def shape_node(base: dict, st: dict, online: bool) -> dict:
    """Knoten aus /cluster/resources plus /nodes/{n}/status."""
    mem, swap, root = st.get("memory") or {}, st.get("swap") or {}, st.get("rootfs") or {}
    cpuinfo = st.get("cpuinfo") or {}
    out = {"name": base.get("node"), "state": "online" if online else "offline",
           "raw": base.get("status") or "", "cpu": round(_num(base.get("cpu")) * 100, 2),
           "cpus": int(_num(base.get("maxcpu"))), "mem": int(_num(base.get("mem"))),
           "maxmem": int(_num(base.get("maxmem"))), "disk": int(_num(base.get("disk"))),
           "maxdisk": int(_num(base.get("maxdisk"))), "uptime": int(_num(base.get("uptime")))}
    if st:
        out.update({
            "cpu": round(_num(st.get("cpu"), _num(base.get("cpu"))) * 100, 2),
            "iowait": round(_num(st.get("wait")) * 100, 2),
            "loadavg": [str(x) for x in (st.get("loadavg") or [])][:3],
            "swap": int(_num(swap.get("used"))), "maxswap": int(_num(swap.get("total"))),
            "disk": int(_num(root.get("used"), out["disk"])), "maxdisk": int(_num(root.get("total"), out["maxdisk"])),
            "version": st.get("pveversion") or "", "kernel": st.get("kversion") or "",
            "cpu_model": cpuinfo.get("model") or "", "sockets": int(_num(cpuinfo.get("sockets"))),
        })
        if mem.get("total"):
            out["mem"], out["maxmem"] = int(_num(mem.get("used"))), int(_num(mem.get("total")))
    return out


def shape_guest(row: dict, prev: Optional[dict], dt: Optional[float]) -> dict:
    """Gast aus /cluster/resources mit Raten aus dem letzten Bericht."""
    raw = row.get("status") or "unknown"
    kind = row.get("type")
    g = {"id": str(int(_num(row.get("vmid")))), "vmid": int(_num(row.get("vmid"))), "name": row.get("name") or "",
         "node": row.get("node") or "", "type": "lxc" if kind == "lxc" else "vm", "pve_type": kind,
         "state": _STATE.get(raw, "unknown"), "raw_state": raw,
         "cpu": round(_num(row.get("cpu")) * 100, 2), "cpus": int(_num(row.get("maxcpu"))),
         "mem": int(_num(row.get("mem"))), "maxmem": int(_num(row.get("maxmem"))),
         "disk": int(_num(row.get("disk"))), "maxdisk": int(_num(row.get("maxdisk"))),
         "uptime": int(_num(row.get("uptime"))), "tags": pvemanage._tags(row.get("tags")),
         "lock": row.get("lock") or None, "ha": row.get("hastate") or None,
         "template": bool(row.get("template")),
         "counters": {k: int(_num(row.get(k))) for k in _COUNTERS},
         "checkpoints": [], "disks": [], "nets": []}
    if g["state"] != "running":
        g["cpu"], g["mem"] = 0.0, 0
    old = (prev or {}).get("counters") or {}
    if dt and dt > 0 and g["state"] == "running" and (prev or {}).get("state") == "running":
        for k in _COUNTERS:
            cur, before = g["counters"][k], old.get(k)
            # Zähler laufen ab Gaststart - kleiner als vorher heißt neu gestartet
            if isinstance(before, (int, float)) and cur >= before:
                g[f"{k}_bps"] = round((cur - before) / dt, 1)
    return g


def shape_storages(rows: List[dict], online: set) -> List[dict]:
    """Speicher; gemeinsame (NFS, Ceph …) nur einmal."""
    out, shared_seen = [], set()
    for r in rows:
        if r.get("type") != "storage":
            continue
        name, node = r.get("storage") or "?", r.get("node") or ""
        shared = bool(r.get("shared"))
        if shared:
            if name in shared_seen:
                continue
            # Gemeinsamer Speicher: den Stand eines Knotens nehmen, der online ist
            if node not in online and any(x.get("storage") == name and x.get("node") in online
                                          and x.get("type") == "storage" for x in rows):
                continue
            shared_seen.add(name)
        raw = r.get("status") or "unknown"
        out.append({"name": name, "node": node, "type": r.get("plugintype") or "",
                    "state": "ok" if raw == "available" else "unknown", "raw": raw, "shared": shared,
                    "content": [c for c in str(r.get("content") or "").split(",") if c],
                    "used": int(_num(r.get("disk"))), "total": int(_num(r.get("maxdisk")))})
    return sorted(out, key=lambda s: (s["node"], s["name"]))


def shape_disk(node: str, d: dict) -> dict:
    wear = d.get("wearout")
    try:
        wear = float(wear)
    except (TypeError, ValueError):
        wear = None
    return {"node": node, "dev": d.get("devpath") or "", "model": d.get("model") or "",
            "serial": d.get("serial") or "", "type": d.get("type") or "", "size": int(_num(d.get("size"))),
            "health": d.get("health") or "", "wearout": wear, "used": d.get("used") or ""}


def cert_expiry(certs: List[dict]) -> Optional[str]:
    """Ablauf des Zertifikats, das die Weboberfläche/API benutzt."""
    by_name = {c.get("filename"): c for c in certs or [] if isinstance(c, dict)}
    cert = by_name.get("pveproxy-ssl.pem") or by_name.get("pve-ssl.pem")
    return _iso(cert.get("notafter")) if cert else None


def backups_from_tasks(tasks: List[dict], previous: Optional[dict]) -> Dict[str, dict]:
    """Letzte vzdump-Sicherung je Knoten (fertig). Tasks, die aus der Liste
    gefallen sind, bleiben aus dem letzten Bericht stehen."""
    out: Dict[str, dict] = {k: v for k, v in (previous or {}).items() if isinstance(v, dict)}
    for t in sorted((t for t in tasks or [] if t.get("type") == "vzdump" and t.get("endtime")),
                    key=lambda t: _num(t.get("endtime"))):
        node = t.get("node") or "?"
        status = str(t.get("status") or "")
        end = _iso(t.get("endtime"))
        before = _parse((out.get(node) or {}).get("end"))
        if before is not None and end and _parse(end) and _parse(end) < before:
            continue
        out[node] = {"end": end, "status": status, "upid": t.get("upid"),
                     "ok": status == "OK" or status.startswith("WARNINGS")}
    return out


def failed_tasks(tasks: List[dict], limit: int = 20) -> List[dict]:
    bad = [t for t in tasks or [] if t.get("endtime") and str(t.get("status") or "OK") != "OK"
           and not str(t.get("status") or "").startswith("WARNINGS")]
    bad.sort(key=lambda t: _num(t.get("endtime")), reverse=True)
    return [{"upid": t.get("upid"), "node": t.get("node"), "type": t.get("type") or "",
             "id": str(t.get("id") or ""), "user": t.get("user") or "", "status": str(t.get("status") or ""),
             "end": _iso(t.get("endtime"))} for t in bad[:limit]]


async def collect(host: PveHost, previous: Optional[dict] = None, smart: bool = False) -> dict:
    """Einen Proxmox-Host (oder -Cluster) vollständig lesen. `smart`: SMART je
    Platte mit abfragen (Proxmox ruft dafür smartctl auf)."""
    now = datetime.utcnow()
    prev = previous or {}
    errors: List[str] = []
    async with pve.PveClient(host, timeout=25.0) as client:
        async def opt(path: str, default, **params):
            try:
                data = await client.get(path, **params)
                return default if data is None else data
            except PveError as exc:
                errors.append(f"{path}: {exc}"[:300])
                return default

        rows = await client.get("/cluster/resources") or []
        version, status, ha, tasks, unbacked = await asyncio.gather(
            opt("/version", {}), opt("/cluster/status", []), opt("/cluster/ha/status/current", []),
            opt("/cluster/tasks", []), opt("/cluster/backup-info/not-backed-up", None))
        online = {r.get("node") for r in rows if r.get("type") == "node" and r.get("status") == "online"}
        for s in status or []:
            if s.get("type") == "node" and s.get("online") in (1, "1", True):
                online.add(s.get("name"))
        gate = asyncio.Semaphore(4)
        unread: List[str] = []

        async def per_node(node: str) -> dict:
            async with gate:
                st = await opt(f"/nodes/{node}/status", {})
                if not st:
                    unread.append(node)
                    return {}
                disks, pools, certs, repl = await asyncio.gather(
                    opt(f"/nodes/{node}/disks/list", [], skipsmart=0 if smart else 1),
                    opt(f"/nodes/{node}/disks/zfs", []),
                    opt(f"/nodes/{node}/certificates/info", []), opt(f"/nodes/{node}/replication", []))
                return {"status": st, "disks": disks, "pools": pools, "certs": certs, "repl": repl}

        node_rows = sorted((r for r in rows if r.get("type") == "node"), key=lambda r: r.get("node") or "")
        names = [r.get("node") for r in node_rows if r.get("node") and pvemanage._NODE.match(r.get("node"))]
        details = dict(zip(names, await asyncio.gather(*(per_node(n) if n in online else asyncio.sleep(0, {})
                                                         for n in names))))

        # Snapshots: alle 30 Minuten frisch, sonst aus dem letzten Bericht
        prev_guests = {g.get("id"): g for g in prev.get("guests") or [] if isinstance(g, dict)}
        snap_at = _parse(prev.get("snap_at"))
        fresh_snaps = snap_at is None or now - snap_at >= SNAPSHOT_EVERY
        guest_rows = [r for r in rows if r.get("type") in ("qemu", "lxc")]
        snaps: Dict[str, list] = {}
        if fresh_snaps:
            sgate = asyncio.Semaphore(6)

            async def read_snaps(r: dict) -> None:
                if r.get("template") or r.get("node") not in online:
                    return
                async with sgate:
                    path = f"/nodes/{r.get('node')}/{r.get('type')}/{int(_num(r.get('vmid')))}/snapshot"
                    try:
                        items = await client.get(path) or []
                    except PveError:
                        return
                snaps[str(int(_num(r.get("vmid"))))] = [
                    {"name": s.get("name"), "created": _iso(s.get("snaptime")),
                     "kind": "mit RAM" if s.get("vmstate") else ""}
                    for s in items if s.get("name") and s.get("name") != "current"]

            await asyncio.gather(*(read_snaps(r) for r in guest_rows))

    prev_at = _parse(prev.get("collected_at"))
    dt = (now - prev_at).total_seconds() if prev_at else None
    if dt is not None and dt > 3600:
        dt = None                                   # zu lange her - keine sinnvolle Rate
    nodes = [shape_node(r, (details.get(r.get("node")) or {}).get("status") or {}, r.get("node") in online)
             for r in node_rows]
    for n in nodes:
        n["cert_expires"] = cert_expiry((details.get(n["name"]) or {}).get("certs") or [])
    unbacked_ids = {str(int(_num(u.get("vmid")))) for u in unbacked or [] if isinstance(u, dict)}
    guests = []
    for r in guest_rows:
        g = shape_guest(r, prev_guests.get(str(int(_num(r.get("vmid"))))), dt)
        if fresh_snaps:
            g["checkpoints"] = snaps.get(g["id"], (prev_guests.get(g["id"]) or {}).get("checkpoints") or [])
        else:
            g["checkpoints"] = (prev_guests.get(g["id"]) or {}).get("checkpoints") or []
        g["checkpoints"].sort(key=lambda c: c.get("created") or "", reverse=True)
        g["backup"] = g["id"] not in unbacked_ids if unbacked is not None else None
        guests.append(g)
    guests.sort(key=lambda g: (g["node"], g["vmid"]))

    disks, pools, replication = [], [], []
    for node, d in details.items():
        for x in d.get("disks") or []:
            if isinstance(x, dict):
                disks.append(shape_disk(node, x))
        for p in d.get("pools") or []:
            if isinstance(p, dict):
                pools.append({"node": node, "name": p.get("name"), "health": p.get("health") or "",
                              "size": int(_num(p.get("size"))), "alloc": int(_num(p.get("alloc"))),
                              "free": int(_num(p.get("free"))), "frag": int(_num(p.get("frag")))})
        for j in d.get("repl") or []:
            if isinstance(j, dict):
                replication.append({"id": j.get("id"), "guest": str(j.get("guest") or ""), "source": node,
                                    "target": j.get("target") or "", "last_sync": _iso(j.get("last_sync")),
                                    "next_sync": _iso(j.get("next_sync")),
                                    "fail_count": int(_num(j.get("fail_count"))),
                                    "error": j.get("error") or "", "duration": _num(j.get("duration")),
                                    "state": "error" if j.get("error") or _num(j.get("fail_count")) else "ok"})
    cluster, quorate = None, None
    for s in status or []:
        if s.get("type") == "cluster":
            cluster, quorate = s.get("name"), bool(s.get("quorate"))
    return {
        "platform": "proxmox", "collected_at": now.isoformat(timespec="seconds") + "Z",
        "name": host.name, "url": host.url,
        "version": (version or {}).get("version") or "", "release": (version or {}).get("release") or "",
        "cluster": cluster, "quorate": quorate,
        "nodes": nodes, "guests": guests, "storages": shape_storages(rows, online),
        "disks": disks, "smart": smart, "pools": pools, "replication": replication,
        "ha": [{"sid": h.get("sid"), "state": h.get("state"), "node": h.get("node"),
                "crm_state": h.get("crm_state")} for h in ha or [] if isinstance(h, dict) and h.get("type") == "service"],
        "backups": backups_from_tasks(tasks or [], prev.get("backups")),
        "tasks_failed": failed_tasks(tasks or []),
        "snap_at": (now.isoformat(timespec="seconds") + "Z") if fresh_snaps else prev.get("snap_at"),
        "unread": sorted(set(unread)), "errors": errors[:20], "switches": [], "events": [],
    }
