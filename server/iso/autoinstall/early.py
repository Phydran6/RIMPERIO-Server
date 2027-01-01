# ---------------------------------------------------------------------------
# Datei:        server/iso/autoinstall/early.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.21.57.35
# Beschreibung: early-command des RIMPERIO-Autoinstall.
#
#   Laeuft im Installer, bevor Subiquity die Konfiguration (/autoinstall.yaml)
#   endgueltig liest - was hier hineingeschrieben wird, gilt:
#
#     * Platten waehlen und pruefen: die kleinere ist die Systemplatte
#       (GPT, /boot, LVM vg-system -> ext4 /), die groessere die Datenplatte
#       (GPT, LVM vg-data -> XFS /srv/rimperio). Das Installationsmedium wird
#       nie gewaehlt. Weniger als zwei Platten oder zu klein: eigener
#       Bildschirm (Konsole 9) mit Ursache und Abhilfe; nach dem Aendern der
#       VM "erneut pruefen", neu starten oder ausschalten. Ein Abbruch in
#       Subiquity zeigte nur "Sorry, an unknown error occurred".
#     * BIOS oder UEFI erkennen (bios_grub- bzw. EFI-Partition).
#     * Testmodus (rimperio.unattended=1 auf der Kernel-Zeile, nur fuer den
#       QEMU-Boottest im Release-Workflow): Netzwerk nicht fragen, danach
#       ausschalten statt neu starten.
#
#   Nur Standardbibliothek und PyYAML (liegt im Installer, cloud-init braucht es).
# ---------------------------------------------------------------------------
"""Plattenauswahl und Testmodus fuer das RIMPERIO-Autoinstall."""

import glob
import json
import os
import subprocess
import sys
import time
import traceback

CONFIG = "/autoinstall.yaml"
# 30 GB: davon gehen bei UEFI 3 GiB fuer ESP und /boot ab; der Erststart
# (rimperio-appliance check) verlangt danach 25 GB fuer / selbst.
MIN_SYS_GB = 30
MIN_DATA_GB = 40
GB = 1000 ** 3
MIB = 1024 ** 2
GIB = 1024 ** 3
ERROR_VT = 9          # eigene Konsole: auf tty1 zeichnet Subiquity


class DiskError(Exception):
    """Die Platten der VM passen nicht - der Text geht an den Menschen davor."""


def lv_size(disk_bytes, used_before_pv):
    """Groesse eines logischen Volumes, das den Rest der Platte fuellt.

    Explizit in Bytes (Subiquity verlangt eine Groesse): 1 MiB vor der ersten
    Partition, 1 MiB GPT-Kopie am Ende, 1 MiB LVM-Metadaten, auf 4-MiB-Extents
    abgerundet und noch 8 MiB Luft.
    """
    free = disk_bytes - used_before_pv - 3 * MIB
    return free // (4 * MIB) * (4 * MIB) - 8 * MIB


def say(msg):
    line = f"RIMPERIO: {msg}"
    print(line, flush=True)
    try:
        with open("/dev/console", "w", encoding="utf-8") as con:
            con.write(line + "\n")
    except OSError:
        pass


def describe(found):
    return ", ".join(f"{dev} {size // GB} GB" for size, dev in found) or "keine"


def choose(found):
    """(Systemplatte, Datenplatte) als (Groesse, Geraet) - oder DiskError."""
    if len(found) < 2:
        raise DiskError("Die Appliance braucht zwei Platten, gefunden: "
                        f"{len(found)}.")
    (sys_size, sys_dev), (data_size, data_dev) = found[0], found[-1]
    if sys_size < MIN_SYS_GB * GB:
        raise DiskError(f"Systemplatte {sys_dev} hat {sys_size // GB} GB - mindestens {MIN_SYS_GB} GB.")
    if data_size < MIN_DATA_GB * GB:
        raise DiskError(f"Datenplatte {data_dev} hat {data_size // GB} GB - mindestens {MIN_DATA_GB} GB.")
    return found[0], found[-1]


def error_screen(msg, found):
    """Text des Fehlerbildschirms (nur ASCII: Schrift der Konsole unbekannt)."""
    return "\n".join([
        "", "  RIMPERIO - Installation angehalten", "  " + "=" * 34, "",
        "  " + msg, "",
        "  Gefundene Platten: " + describe(found), "",
        "  Gebraucht werden zwei Platten:",
        f"    - Systemplatte, mindestens {MIN_SYS_GB} GB (die kleinere)",
        f"    - Datenplatte,  mindestens {MIN_DATA_GB} GB (die groessere)", "",
        "  Abhilfe: in den Einstellungen der VM eine Platte hinzufuegen oder",
        "  vergroessern (Proxmox VE: Hardware > Hinzufuegen > Festplatte).", "",
        "  Es wurde noch keine Platte veraendert.", "",
        "    [Enter]  erneut pruefen",
        "    [n]      neu starten      (danach Enter)",
        "    [a]      ausschalten      (danach Enter)", "", "  > "])


def rescan():
    """SCSI/SATA neu absuchen: im Betrieb angehaengte oder vergroesserte Platten."""
    for path, value in ([(p, "- - -") for p in glob.glob("/sys/class/scsi_host/host*/scan")]
                        + [(p, "1") for p in glob.glob("/sys/class/block/sd*/device/rescan")]):
        try:
            with open(path, "w", encoding="ascii") as fh:
                fh.write(value)
        except OSError:
            pass
    subprocess.run(["udevadm", "settle", "--timeout=10"], check=False)


def ask_again(msg, found):
    """Fehler zeigen und warten, bis erneut geprueft werden soll."""
    with open(f"/dev/tty{ERROR_VT}", "r+b", buffering=0) as tty:
        tty.write(b"\x1b[2J\x1b[H" + error_screen(msg, found).replace("\n", "\r\n").encode("ascii", "replace"))
        subprocess.run(["chvt", str(ERROR_VT)], check=True)
        answer = tty.readline()
        if not answer:
            raise OSError("Konsole geschlossen")
        action = {b"n": "reboot", b"a": "poweroff"}.get(answer.strip().lower())
        if action:
            tty.write(b"\r\n  Einen Moment ...\r\n")
            subprocess.run(["systemctl", action], check=True)
            while True:          # bis systemd uns beendet - Subiquity darf nicht weiterlaufen
                time.sleep(60)
        tty.write(b"\r\n  Platten werden geprueft ...\r\n")
    rescan()


def select_disks(interactive):
    """Platten waehlen; passt es nicht, fragen (interaktiv) oder abbrechen."""
    asked = False
    while True:
        found = disks()
        say(f"Platten: {describe(found)}")
        try:
            chosen = choose(found)
            break
        except DiskError as exc:
            say(f"FEHLER - {exc}")
            if not interactive:
                say("Die Installation wurde abgebrochen, bevor eine Platte veraendert wurde.")
                sys.exit(1)
            ask_again(str(exc), found)
            asked = True
    if asked:
        subprocess.run(["chvt", "1"], check=False)
    return chosen


def install_media():
    """Geraete, von denen der Installer laeuft (CD/USB) - nie anfassen."""
    out = subprocess.run(["findmnt", "-n", "-o", "SOURCE", "/cdrom"],
                         capture_output=True, text=True, check=False).stdout.strip()
    media = set()
    if out:
        pk = subprocess.run(["lsblk", "-no", "PKNAME", out], capture_output=True,
                            text=True, check=False).stdout.strip()
        media.add(os.path.basename(out))
        if pk:
            media.add(pk.splitlines()[0].strip())
    return media


def disks():
    raw = subprocess.run(["lsblk", "-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,RO,RM,TRAN"],
                         capture_output=True, text=True, check=True).stdout
    media = install_media()
    found = []
    for dev in json.loads(raw).get("blockdevices", []):
        if dev.get("type") != "disk" or str(dev.get("ro")) in ("1", "True", "true"):
            continue
        name = dev["name"]
        if name in media or name.startswith(("loop", "sr", "ram", "zram", "fd", "nbd")):
            continue
        if int(dev.get("size") or 0) < 4 * GIB:     # Diskette, Kartenleser, leere Laufwerke
            continue
        if dev.get("tran") == "usb":            # USB-Sticks sind keine Zielplatten
            continue
        found.append((int(dev["size"]), f"/dev/{name}"))
    return sorted(found)


def storage(sys_dev, sys_size, data_dev, data_size, efi):
    first = GIB if efi else MIB
    cfg = [
        {"type": "disk", "id": "disk-sys", "path": sys_dev, "ptable": "gpt",
         "wipe": "superblock-recursive", "preserve": False, "grub_device": not efi},
    ]
    if efi:
        cfg += [
            {"type": "partition", "id": "p-esp", "device": "disk-sys", "number": 1, "size": GIB,
             "flag": "boot", "grub_device": True, "wipe": "superblock", "preserve": False},
            {"type": "format", "id": "f-esp", "volume": "p-esp", "fstype": "fat32"},
        ]
    else:
        cfg += [
            {"type": "partition", "id": "p-bios", "device": "disk-sys", "number": 1, "size": MIB,
             "flag": "bios_grub", "preserve": False},
        ]
    cfg += [
        {"type": "partition", "id": "p-boot", "device": "disk-sys", "number": 2, "size": 2 * GIB,
         "wipe": "superblock", "preserve": False},
        {"type": "format", "id": "f-boot", "volume": "p-boot", "fstype": "ext4"},
        {"type": "partition", "id": "p-sys", "device": "disk-sys", "number": 3, "size": -1,
         "wipe": "superblock", "preserve": False},
        {"type": "lvm_volgroup", "id": "vg-system", "name": "vg-system", "devices": ["p-sys"]},
        {"type": "lvm_partition", "id": "lv-root", "name": "lv-root", "volgroup": "vg-system",
         "size": lv_size(sys_size, first + 2 * GIB)},
        {"type": "format", "id": "f-root", "volume": "lv-root", "fstype": "ext4"},

        {"type": "disk", "id": "disk-data", "path": data_dev, "ptable": "gpt",
         "wipe": "superblock-recursive", "preserve": False},
        {"type": "partition", "id": "p-data", "device": "disk-data", "number": 1, "size": -1,
         "wipe": "superblock", "preserve": False},
        {"type": "lvm_volgroup", "id": "vg-data", "name": "vg-data", "devices": ["p-data"]},
        {"type": "lvm_partition", "id": "lv-data", "name": "lv-data", "volgroup": "vg-data",
         "size": lv_size(data_size, 0)},
        {"type": "format", "id": "f-data", "volume": "lv-data", "fstype": "xfs"},

        {"type": "mount", "id": "m-root", "device": "f-root", "path": "/"},
        {"type": "mount", "id": "m-boot", "device": "f-boot", "path": "/boot"},
    ]
    if efi:
        cfg.append({"type": "mount", "id": "m-esp", "device": "f-esp", "path": "/boot/efi"})
    cfg.append({"type": "mount", "id": "m-data", "device": "f-data", "path": "/srv/rimperio",
                "options": "defaults,noatime"})
    return {"config": cfg, "swap": {"size": 0}}


def main():
    import yaml    # liegt im Installer (cloud-init); hier, damit die Tests ohne PyYAML laufen

    cmdline = open("/proc/cmdline", encoding="utf-8").read().split()
    efi = os.path.isdir("/sys/firmware/efi")
    unattended = "rimperio.unattended=1" in cmdline
    say(f"Firmware: {'UEFI' if efi else 'BIOS'}")
    (sys_size, sys_dev), (data_size, data_dev) = select_disks(not unattended)
    say(f"Systemplatte {sys_dev} (ext4, LVM), Datenplatte {data_dev} (XFS, LVM, /srv/rimperio)")

    with open(CONFIG, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh) or {}
    # Je nach Subiquity-Stand mit oder ohne die Ebene "autoinstall:".
    conf = doc["autoinstall"] if isinstance(doc.get("autoinstall"), dict) else doc
    conf["storage"] = storage(sys_dev, sys_size, data_dev, data_size, efi)
    if unattended:
        say("Testmodus: Netzwerk per DHCP, danach ausschalten.")
        conf.pop("interactive-sections", None)
        conf["shutdown"] = "poweroff"
    with open(CONFIG + ".tmp", "w", encoding="utf-8") as fh:
        yaml.safe_dump(doc, fh, sort_keys=False)
    os.replace(CONFIG + ".tmp", CONFIG)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:    # sonst steht der Grund nur im Protokoll von Subiquity
        say(f"FEHLER - early.py: {type(err).__name__}: {err}")
        traceback.print_exc()
        sys.exit(1)
