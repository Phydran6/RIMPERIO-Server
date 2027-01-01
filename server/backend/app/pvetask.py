# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2027.01.01.04.00.00
# Beschreibung: RIMPERIO - Proxmox-Tasks mitlesen: Protokoll und Fortschritt, während sie laufen,
#               und bei einem Fehler der eigentliche Grund statt nur „job errors“
# ==============================================================================
"""
Der Endstatus eines Proxmox-Tasks sagt oft nichts: Scheitert ``vzdump``, steht dort nur „job errors“. Der Grund steht
im Protokoll des Tasks (``/nodes/<knoten>/tasks/<upid>/log``). ``follow`` liest es laufend mit, ``reason`` zieht den
Fehler heraus und ergänzt, was dagegen hilft.
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from . import pve
from .models import PveHost

POLL = 3.0                                  # Sekunden zwischen zwei Blicken
RENEW = 600.0                               # so lange bleibt eine Anmeldung offen
OUTAGE = 300.0                              # so lange darf Proxmox zwischendurch weg sein
RETRY = 10.0
PAGE = 500                                  # Zeilen je Abruf

Say = Callable[[str, str], None]
Tick = Callable[[int, int], None]

_UNITS = {"B": 1, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40, "P": 2**50}
_PROGRESS = re.compile(r"\b\d+% \(([\d.]+) ([KMGTP]?)i?B of ([\d.]+) ([KMGTP]?)i?B\)")
_FAILED = re.compile(r"Backup of (?:VM|CT) \d+ failed - (.+)")
_DISK = re.compile(r"^(?:scsi|virtio|sata|ide|efidisk|tpmstate|mp)\d+$|^rootfs$")
_SIZE = re.compile(r"(?:^|,)size=([\d.]+)([KMGT]?)")

HINTS: Tuple[Tuple[str, str], ...] = (
    (r"no space left on device|\berr -28\b|disk quota exceeded",
     "Dort ist kein Platz mehr. Auf dem Speicher aufräumen oder im Auftrag einen größeren Speicher wählen."),
    (r"insufficient free space|not enough free (?:space|extents)|no free extents",
     "Für den Snapshot fehlt freier Platz in der LVM-Gruppe des Knotens."),
    (r"(?:vm|ct) is locked|can't lock file|can't acquire lock",
     "Der Gast ist gesperrt – es läuft noch ein anderer Vorgang, oder ein abgebrochener hat die Sperre hinterlassen "
     "(auf dem Knoten: „qm unlock <ID>“ bzw. „pct unlock <ID>“, erst wenn wirklich nichts mehr läuft)."),
    (r"only \d+ backups? allowed|backup limit|maximum number of backups",
     "Der Speicher nimmt keine weitere Sicherung an – in Proxmox alte löschen oder die Aufbewahrung des Speichers ändern."),
    (r"storage '[^']*' (?:is not online|does not exist|is not available|is disabled)|unable to activate storage|stale file handle",
     "Der Speicher ist in Proxmox nicht erreichbar oder abgeschaltet."),
    (r"input/output error|\berr -5\b|medium error",
     "Lese- oder Schreibfehler: Platte und Dateisystem des Knotens prüfen (SMART, „dmesg“)."),
    (r"read-only file system", "Der Speicher ist nur lesbar eingehängt – oft nach einem Plattenfehler, auf dem Knoten prüfen."),
    (r"permission denied|operation not permitted",
     "Proxmox darf etwas nicht lesen oder schreiben – Rechte auf dem Speicher und im Container prüfen."),
    (r"interrupted by signal|received interrupt|unexpected status",
     "Der Task wurde in Proxmox abgebrochen."),
)


def _path(node: str, upid: str) -> str:
    return f"/nodes/{node}/tasks/{quote(upid, safe='')}"


def level(line: str) -> str:
    if re.match(r"(?:TASK )?ERROR\b", line):
        return "error"
    return "warning" if re.match(r"(?:TASK )?WARN(?:ING)?", line) else "output"


def progress(line: str) -> Optional[Tuple[int, int]]:
    """„INFO:  12% (3.9 GiB of 32.0 GiB) in 9s …“ -> (gelesen, gesamt) in Bytes."""
    m = _PROGRESS.search(line)
    if not m:
        return None
    return int(float(m[1]) * _UNITS[m[2] or "B"]), int(float(m[3]) * _UNITS[m[4] or "B"])


def reason(lines: List[str], exitstatus: str) -> str:
    """Der eigentliche Fehler aus dem Protokoll, dazu, was hilft. Steht dort nichts, bleibt der Endstatus."""
    errors = [re.sub(r"^(?:TASK )?ERROR:\s*", "", x).strip() for x in lines if level(x) == "error"]
    errors = [x for x in errors if x and x != exitstatus]
    found = next((m[1] for m in map(_FAILED.search, errors) if m), None) or (errors[-1] if errors else "")
    text = (found or exitstatus or "ohne Angabe gescheitert")[:500].strip()
    # Erst der Fehler selbst, dann der Rest: Bei Containern steht die Ursache (tar, zstd) ein paar Zeilen davor.
    for where in ("\n".join(errors) or text, "\n".join(lines[-40:])):
        for pattern, hint in HINTS:
            m = re.search(pattern, where, re.I)
            if m:
                cause = "" if m[0].lower() in text.lower() else f" ({m[0]})"
                return f"{text}{cause}{'' if text.endswith('.') and not cause else '.'} {hint}"
    return text


async def _new_lines(client: pve.PveClient, path: str, seen: int) -> List[dict]:
    """Zeilen nach ``seen`` (Proxmox zählt ab 1)."""
    out: List[dict] = []
    while True:
        page = await client.get(f"{path}/log", start=seen + len(out), limit=PAGE) or []
        # Ein leeres Protokoll meldet Proxmox als eine Zeile „no content“.
        page = [x for x in page if int(x.get("n") or 0) > seen + len(out) and x.get("t") != "no content"]
        out += page
        if len(page) < PAGE:
            return out


async def follow(host: PveHost, node: str, upid: str, say: Say, tick: Optional[Tick] = None,
                 timeout: float = 6 * 3600) -> Dict[str, object]:
    """Wartet auf das Ende des Tasks und reicht jede neue Zeile an ``say(text, level)`` weiter.

    Ergebnis wie ``pve.task_status``, dazu ``reason`` bei einem Fehler. Ist Proxmox kurz weg (Last während der
    Sicherung, Neustart der Oberfläche), läuft der Task dort weiter - dann wird gewartet statt aufgegeben.
    """
    if not upid:
        return {"done": True, "ok": True, "exitstatus": "OK", "reason": ""}
    path, deadline = _path(node, upid), time.monotonic() + timeout
    seen, lines, at = 0, [], None
    lost: Optional[float] = None
    unreadable = False

    async def read(client: pve.PveClient) -> None:
        nonlocal seen, at
        for row in await _new_lines(client, path, seen):
            seen, text = int(row["n"]), str(row.get("t") or "").rstrip()
            if text:
                lines.append(text)
                say(text, level(text))
                at = progress(text) or at

    while True:
        try:
            async with pve.PveClient(host, timeout=20.0) as client:
                renew = time.monotonic() + RENEW
                while time.monotonic() < renew:
                    st = await client.get(f"{path}/status") or {}
                    if lost is not None:
                        lost = None
                        say("Proxmox antwortet wieder.", "info")
                    done = st.get("status") == "stopped"
                    for attempt in range(3 if done else 1):     # das Ende des Protokolls nicht verpassen
                        try:
                            await read(client)
                            break
                        except pve.PveError as exc:
                            if not unreadable:
                                unreadable = True
                                say(f"Protokoll von Proxmox nicht lesbar: {exc}", "warning")
                            if done and attempt < 2:
                                await asyncio.sleep(1)
                    if done:
                        status = str(st.get("exitstatus") or "")
                        # „WARNINGS: 2“: fertig, aber mit Hinweisen - die Sicherung ist da.
                        ok = status == "OK" or status.startswith("WARNINGS")
                        return {"done": True, "ok": ok, "exitstatus": status, "reason": "" if ok else reason(lines, status)}
                    if tick and at:
                        tick(*at)
                    if time.monotonic() >= deadline:
                        return {"done": False, "ok": False, "exitstatus": "", "reason": ""}
                    await asyncio.sleep(POLL)
        except pve.PveError as exc:
            now = time.monotonic()
            if lost is None:
                lost = now
                say(f"Proxmox antwortet gerade nicht ({exc}) – der Task läuft dort weiter, es wird gewartet.", "warning")
            elif now - lost > OUTAGE or now >= deadline:
                raise
            await asyncio.sleep(RETRY)


async def explain(host: PveHost, node: str, upid: str, exitstatus: str) -> str:
    """Grund eines schon gescheiterten Tasks. Ist das Protokoll nicht lesbar, bleibt es beim Endstatus."""
    try:
        async with pve.PveClient(host, timeout=15.0) as client:
            rows = await _new_lines(client, _path(node, upid), 0)
        return reason([str(r.get("t") or "") for r in rows], exitstatus)
    except Exception:                                               # Beiwerk - darf den Ablauf nie stören
        return exitstatus


async def guest_size(host: PveHost, node: str, guest_type: str, vmid: int) -> Optional[int]:
    """So groß sind die Platten, die vzdump sichert (Obergrenze, vor dem Packen). None = nicht zu ermitteln."""
    try:
        async with pve.PveClient(host, timeout=15.0) as client:
            cfg = await client.get(f"/nodes/{node}/{guest_type}/{int(vmid)}/config") or {}
    except pve.PveError:
        return None
    total = 0
    for key, value in cfg.items():
        value = str(value)
        size = _SIZE.search(value)
        if not _DISK.match(key) or not size or "media=cdrom" in value:
            continue
        # VM: alles außer backup=0. Container: weitere Ordner (mp…) nur mit backup=1.
        if re.search(r"(?:^|,)backup=0\b", value) or key.startswith("mp") and not re.search(r"(?:^|,)backup=1\b", value):
            continue
        total += int(float(size[1]) * _UNITS[size[2] or "B"])
    return total or None


def choose(storages: List[dict], need: Optional[int]) -> dict:
    """Speicher für die Zwischenablage: „local“, außer der Gast passt dort sicher nicht hin und woanders ist mehr frei."""
    def free(s: dict) -> int:
        return int(float(s.get("avail") or 0))
    first = next((s for s in storages if s["storage"] == "local"), storages[0])
    if not need or "avail" not in first or free(first) >= need:
        return first
    best = max(storages, key=free)
    return best if free(best) > free(first) else first
