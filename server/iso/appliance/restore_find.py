#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# Datei:        server/iso/appliance/restore_find.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.28.22.30.00
# Beschreibung: Sicherungen von RIMPERIO auf einem eingehaengten Datentraeger
#               finden und ins Volume backup_data uebernehmen (nur Standard-
#               bibliothek; aufgerufen von rimperio-appliance.sh).
#
#   restore_find.py ZIEL QUELLE [QUELLE ...]
#
#   Gesucht wird bis vier Ordner tief nach
#     *.zip                  mit manifest.json einer RIMPERIO-Sicherung
#     *.zip.rimpbak          aus Backup-Auftraegen (Kopf: content = rimperio-backup)
#     *.part001 ...          dieselben, in Teilen - werden zusammengesetzt
#
#   Uebernommen werden die neuesten fuenf. Verschluesselte ZIP liegen danach in
#   ZIEL, alles andere in ZIEL/eingang: Eine .rimpbak oeffnet erst RIMPERIO
#   (Sicherung -> "Gefunden, noch verschlossen"), hier fragt niemand nach dem
#   Schluessel. Besitzer wie ZIEL (das Backend, mit userns-remap verschoben).
#
#   Exit 0 = mindestens eine uebernommen, 1 = keine.
# ---------------------------------------------------------------------------
"""Sicherungen von RIMPERIO auf einem Datentraeger finden und uebernehmen."""

import io
import json
import os
import re
import shutil
import struct
import sys
import zipfile

MAGIC = b"RIMPBAK1"
CONTENT = "rimperio-backup"
INBOX = "eingang"
DEPTH = 4
KEEP = 5
BLOCK = 1024 * 1024
MAX_HEADER = 64 * 1024
MAX_MANIFEST = 16 * 1024 * 1024
MAX_BLOCK = 64 * 1024 * 1024
LIMIT = int(1.5 * 1024 ** 3)            # mehr nimmt RIMPERIO nicht an (backupintake.MAX_BYTES)
RESERVE = int(os.environ.get("RIMPERIO_RESTORE_RESERVE", 1024 ** 3))
NAME_RE = re.compile(r"^rimperio-backup-\d{8}-\d{6}(-[a-z0-9]{6})?\.zip$")
WANTED_RE = re.compile(r"\.(zip|rimpbak)$", re.I)
PART_RE = re.compile(r"^(.+\.(?:zip|rimpbak))\.part(\d{3,})$", re.I)
SKIP_DIRS = {"@eadir", "#recycle", "@recycle", "#snapshot", ".snapshot", "$recycle.bin", "system volume information",
             "lost+found"}
LABELS = {"synology-dss": "NAS-Konfiguration", "fritzbox-export": "FRITZ!Box-Konfiguration",
          "rimperio-mobile": "Mobilgeraet", "tar.gz": "Ordner auf einem Rechner"}


class Unusable(Exception):
    """Grund, warum eine Datei nicht uebernommen wird."""


class Joined(io.RawIOBase):
    """Mehrere Teile lesen, als waeren sie eine Datei."""

    def __init__(self, paths):
        super().__init__()
        self.paths, self.pos, self.fh, self.index = paths, 0, None, -1
        self.sizes = [os.path.getsize(p) for p in paths]
        self.size = sum(self.sizes)

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        self.pos = max(0, offset + (0, self.pos, self.size)[whence])
        return self.pos

    def readinto(self, buffer):
        start = 0
        for i, size in enumerate(self.sizes):
            if self.pos < start + size:
                break
            start += size
        else:
            return 0
        if i != self.index:
            if self.fh:
                self.fh.close()
            self.fh, self.index = open(self.paths[i], "rb"), i
        self.fh.seek(self.pos - start)
        data = self.fh.read(min(len(buffer), start + size - self.pos))
        buffer[:len(data)] = data
        self.pos += len(data)
        return len(data)

    def close(self):
        if self.fh:
            self.fh.close()
        super().close()


def clean(text):
    """Namen vom Datentraeger landen auf der Konsole: keine Steuerzeichen."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:160]


def say(text):
    print(clean(text))


def walk(root):
    """(Ordner, Dateinamen), bis DEPTH Ordner tief, ohne Verknuepfungen und Papierkoerbe."""
    base = root.rstrip("/").count("/")
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d.lower() not in SKIP_DIRS) if folder.rstrip("/").count("/") - base < DEPTH else []
        yield folder, sorted(f for f in files if os.path.isfile(p := os.path.join(folder, f)) and not os.path.islink(p))


def candidates(folder, files):
    """(Name, [Pfade]) je Sicherung; Teile zusammengefasst und nach Nummer sortiert."""
    parts = {}
    for name in files:
        if WANTED_RE.search(name):
            yield name, [os.path.join(folder, name)], None
        elif m := PART_RE.match(name):
            parts.setdefault(m[1], {})[int(m[2])] = os.path.join(folder, name)
    for name, found in parts.items():
        if name in files:                                   # liegt auch am Stueck da
            continue
        missing = next((n for n in range(1, max(found) + 1) if n not in found), None)
        yield name, [found[n] for n in sorted(found)], missing


def stamp(value):
    """Zeitpunkt aus Kopf bzw. Manifest, vergleichbar als Text (beide UTC)."""
    text = str(value or "")[:19]
    return text if re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$", text) else ""


def look(name, src):
    """Was steckt drin? (Zeitpunkt, Zielname oder None fuer den Eingang). Fremdes -> Unusable."""
    src.seek(0)
    if src.read(8) == MAGIC:
        raw = src.read(4)
        length = struct.unpack(">I", raw)[0] if len(raw) == 4 else 0
        try:
            header = json.loads(src.read(length)) if 0 < length <= MAX_HEADER else None
        except ValueError:
            header = None
        if not isinstance(header, dict):
            raise Unusable("Kopf beschaedigt")
        content = str(header.get("content") or "")
        if content != CONTENT:
            raise Unusable(LABELS.get(content) or ("Proxmox-VM/-Container" if "vma" in content or "tar.zst" in content
                                                   else "keine Sicherung von RIMPERIO"))
        return stamp(header.get("created")), None
    if name.lower().endswith(".rimpbak"):
        raise Unusable("beschaedigt oder keine .rimpbak-Datei")
    try:
        src.seek(0)
        with zipfile.ZipFile(src) as container:
            names = container.namelist()
            if container.getinfo("manifest.json").file_size > MAX_MANIFEST:
                return None
            manifest = json.loads(container.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, ValueError, EOFError, RuntimeError, NotImplementedError):
        if name.startswith("rimperio-backup-"):
            raise Unusable("ZIP beschaedigt") from None
        return None                                         # irgendeine ZIP - nicht der Rede wert
    if not isinstance(manifest, dict) or "payload_sha256" not in manifest:
        return None
    target = next((n for n in (name, str(manifest.get("name") or "")) if NAME_RE.match(n)), None)
    # Offener Inhalt gehoert nicht in die Liste: RIMPERIO verschluesselt ihn beim Uebernehmen.
    return stamp(manifest.get("created_at")), target if "payload.bin" in names else None


def whole(src):
    """Reicht die .rimpbak bis zum Ende eines Blocks? Ein fehlender letzter Teil faellt so auf."""
    src.seek(8)
    pos = 12 + struct.unpack(">I", src.read(4))[0]
    end = src.seek(0, 2)
    if pos >= end:
        return False
    while pos < end:
        src.seek(pos)
        raw = src.read(4)
        if len(raw) < 4 or struct.unpack(">I", raw)[0] > MAX_BLOCK:
            return False
        pos += 4 + struct.unpack(">I", raw)[0]
    return pos == end


def scan(sources):
    """Brauchbare Sicherungen (Zeit, Name, Pfade, Zielname), dazu (Name, Grund) fuer den Rest."""
    good, other = [], []
    for root in sources:
        for folder, files in walk(root):
            for name, paths, missing in candidates(folder, files):
                if missing:
                    other.append((name, f"Teil {missing} fehlt"))
                    continue
                try:
                    with io.BufferedReader(Joined(paths)) as src:
                        seen = look(name, src)
                    if seen:
                        good.append((seen[0], name, paths, seen[1]))
                except Unusable as exc:
                    other.append((name, str(exc)))
                except OSError as exc:
                    other.append((name, f"nicht lesbar ({exc.strerror})"))
    good.sort(key=lambda g: (g[0], g[1]), reverse=True)
    return good, other


def fetch(dest, name, paths, target, owner, free, limit, reserve):
    """Eine Sicherung kopieren; gibt den Weg im Ziel zurueck, None = liegt schon da."""
    folder = dest if target else os.path.join(dest, INBOX)
    with io.BufferedReader(Joined(paths), BLOCK) as src:
        size = src.seek(0, 2)
        if not target and size > limit:
            raise Unusable(f"groesser als {limit / 1024 ** 3:.1f} GB - Umweg im Handbuch unter Wiederherstellen")
        # Beim Oeffnen in RIMPERIO liegt sie kurz noch zweimal daneben (offen und neu verschluesselt).
        if free(dest) < size * (1 if target else 3) + reserve:
            raise Unusable("zu wenig freier Platz auf dem Server")
        with_magic = name.lower().endswith(".rimpbak")
        if with_magic and not whole(src):
            raise Unusable("unvollstaendig")
        if not os.path.isdir(folder):
            os.mkdir(folder, 0o700)
            os.chown(folder, *owner)
        final = os.path.join(folder, target or name)
        n = 2
        while os.path.exists(final):
            if target:
                return None
            final, n = os.path.join(folder, f"{n}-{name}"), n + 1
        part = os.path.join(folder, f".{n}-uebernahme")
        try:
            src.seek(0)
            with open(os.open(part, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "wb") as out:
                shutil.copyfileobj(src, out, BLOCK)
                out.flush()
                os.fsync(out.fileno())
            if os.path.getsize(part) != size:
                raise Unusable("beim Kopieren abgebrochen")
            os.chown(part, *owner)
            os.rename(part, final)
        finally:
            if os.path.exists(part):
                os.unlink(part)
    return final


def run(dest, sources, keep=KEEP, limit=LIMIT, reserve=RESERVE, free=lambda p: shutil.disk_usage(p).free):
    good, other = scan(sources)
    st = os.stat(dest)
    taken, waiting, older, seen = 0, 0, 0, set()
    for when, name, paths, target in good:
        same = (when, name, sum(os.path.getsize(p) for p in paths))
        if same in seen:                                    # dieselbe Datei in einem zweiten Ordner
            continue
        seen.add(same)
        if taken >= keep:
            older += 1
            continue
        try:
            final = fetch(dest, name, paths, target, (st.st_uid, st.st_gid), free, limit, reserve)
        except Unusable as exc:
            other.append((name, str(exc)))
            continue
        except OSError as exc:
            other.append((name, f"nicht kopiert ({exc.strerror})"))
            continue
        taken += 1
        waiting += not target
        say(f"  {'uebernommen' if final else 'schon vorhanden'}: {os.path.basename(final or target)}"
            + ("" if target else " (noch verschlossen)"))
    if older:
        say(f"  {older} aeltere nicht uebernommen (nur die neuesten {keep}).")
    if other:
        say("  Nicht uebernommen:")
        for name, reason in other[:10]:
            say(f"    {name}: {reason}")
        if len(other) > 10:
            say(f"    ... und {len(other) - 10} weitere")
    if not taken:
        say("Keine Sicherung von RIMPERIO gefunden, die sich uebernehmen laesst.")
        say("Gesucht bis vier Ordner tief nach *.zip.rimpbak (auch in Teilen: .part001 ...) und *.zip.")
        return 1
    say(f"{taken} Sicherung(en) uebernommen. Weiter in RIMPERIO unter Backup -> RIMPERIO selbst sichern.")
    if waiting:
        say(f"{waiting} davon noch verschlossen: dort den Backup-Schluessel des alten Servers eingeben.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("Aufruf: restore_find.py ZIEL QUELLE [QUELLE ...]")
    os.umask(0o077)
    sys.exit(run(sys.argv[1], sys.argv[2:]))
