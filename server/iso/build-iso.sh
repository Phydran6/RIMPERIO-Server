#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/iso/build-iso.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.21.57.35
# Beschreibung: Baut das RIMPERIO-ISO aus dem offiziellen Ubuntu-Server-ISO.
#
#   Schritte (Konzept "ISO- und Cluster-Konzept"):
#     1. Ubuntu Server LTS (live-server, amd64) holen und per SHA256SUMS pruefen
#        (oder ein vorhandenes ISO mit --ubuntu-iso)
#     2. auspacken (xorriso), verkleinern: Paket-Pool und HWE-Kernel raus -
#        Kernel und Pakete kommen bei der Installation vom Ubuntu-Spiegel
#     3. einspielen: Autoinstall (nocloud/), early.py, Appliance-Dateien,
#        RIMPERIO-Quellen (git archive des Stands), Bootmenue mit Theme
#     4. wieder packen - BIOS und UEFI wie im Original (MBR, El Torito,
#        angehaengte EFI-Partition)
#     5. Groesse pruefen: ueber ISO_MAX_MIB (Standard 1536 = 1,5 GiB) -> Abbruch
#     6. SHA256 daneben schreiben
#
#   Aufruf:
#     bash server/iso/build-iso.sh [--ubuntu-iso DATEI] [--ref REF] [--out DATEI]
#
#     --ubuntu-iso  vorhandenes Ubuntu-ISO (sonst Download nach $CACHE)
#     --ref         Git-Stand, der ins ISO kommt (Standard HEAD)
#     --out         Ziel (Standard dist/rimperio-<VERSION>-amd64.iso)
#
#   Braucht: xorriso, git, curl, sha256sum, python3.
# ---------------------------------------------------------------------------

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
UBUNTU_SERIES="${UBUNTU_SERIES:-24.04}"
UBUNTU_MIRROR="${UBUNTU_MIRROR:-https://releases.ubuntu.com}"
CACHE="${CACHE:-$REPO/dist/cache}"
ISO_MAX_MIB="${ISO_MAX_MIB:-1536}"
REF="HEAD"
SRC_ISO=""
OUT=""

die() { echo "FEHLER: $*" >&2; exit 1; }
log() { echo "==> $*"; }

while [ $# -gt 0 ]; do
    case "$1" in
        --ubuntu-iso) SRC_ISO="${2:-}"; shift ;;
        --ref)        REF="${2:-}"; shift ;;
        --out)        OUT="${2:-}"; shift ;;
        -h|--help)    sed -n '/^#   Aufruf/,/^#   Braucht/p' "$0" | sed 's/^#//'; exit 0 ;;
        *) die "Unbekannte Option: $1" ;;
    esac
    shift
done

for tool in xorriso git curl sha256sum python3; do
    command -v "$tool" >/dev/null || die "$tool fehlt (apt-get install xorriso git curl python3)"
done

VERSION="$(git -C "$REPO" show "$REF:VERSION" | tr -d '[:space:]')"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] || die "VERSION in $REF ungueltig: $VERSION"
OUT="${OUT:-$REPO/dist/rimperio-$VERSION-amd64.iso}"
mkdir -p "$(dirname "$OUT")" "$CACHE"

# --- 1. Ubuntu-ISO -----------------------------------------------------------
if [ -z "$SRC_ISO" ]; then
    log "Ubuntu Server $UBUNTU_SERIES: neuestes live-server-ISO suchen"
    sums="$(curl -fsSL "$UBUNTU_MIRROR/$UBUNTU_SERIES/SHA256SUMS")" || die "SHA256SUMS nicht ladbar"
    line="$(printf '%s\n' "$sums" | grep -E '\*?ubuntu-[0-9.]+-live-server-amd64\.iso$' | sort -t- -k2,2V | tail -n1)"
    [ -n "$line" ] || die "Kein live-server-ISO in SHA256SUMS"
    want="${line%% *}"; name="${line##*[ *]}"
    SRC_ISO="$CACHE/$name"
    if [ ! -f "$SRC_ISO" ] || [ "$(sha256sum "$SRC_ISO" | cut -d' ' -f1)" != "$want" ]; then
        log "Lade $name"
        curl -fL --retry 3 -o "$SRC_ISO.part" "$UBUNTU_MIRROR/$UBUNTU_SERIES/$name"
        mv -f "$SRC_ISO.part" "$SRC_ISO"
    fi
    [ "$(sha256sum "$SRC_ISO" | cut -d' ' -f1)" = "$want" ] || die "Pruefsumme von $name stimmt nicht"
    log "Pruefsumme ok: $name"
fi
[ -f "$SRC_ISO" ] || die "Ubuntu-ISO fehlt: $SRC_ISO"

WORK="$(mktemp -d "${TMPDIR:-/tmp}/rimperio-iso.XXXXXX")"
trap 'rm -rf -- "${WORK:?}"' EXIT
TREE="$WORK/tree"

# --- 2. auspacken und verkleinern -------------------------------------------
log "Auspacken"
xorriso -osirrox on -indev "$SRC_ISO" -extract / "$TREE" >/dev/null 2>&1 || die "Auspacken fehlgeschlagen"
chmod -R u+w "$TREE"
[ -f "$TREE/casper/vmlinuz" ] && [ -f "$TREE/boot/grub/grub.cfg" ] || die "Unerwarteter Aufbau des Ubuntu-ISO"

log "Verkleinern: Paket-Pool und HWE-Kernel entfernen"
# Der Pool (~2 GB, Treiber und Firmware fuer Offline-Installationen) faellt weg.
# /dists bleibt: Subiquity bindet die CD als Paketquelle ein und braucht deren
# Index; fehlende Pakete holt apt dann vom Spiegel.
rm -rf -- "${TREE:?}/pool"
rm -f -- "$TREE"/casper/hwe-vmlinuz "$TREE"/casper/hwe-initrd "$TREE"/casper/*generic-hwe*
rm -f -- "$TREE/boot/memtest86+x64.bin"

# --- 3. einspielen -----------------------------------------------------------
log "RIMPERIO $VERSION einspielen"
mkdir -p "$TREE/nocloud" "$TREE/rimperio/appliance" "$TREE/boot/grub/theme"
install -m 644 "$HERE/autoinstall/user-data" "$HERE/autoinstall/meta-data" "$TREE/nocloud/"
install -m 644 "$HERE/autoinstall/early.py" "$TREE/rimperio/early.py"
for f in rimperio-appliance.sh webwizard.py restore_find.py rimperio-firstboot.service rimperio-console.service rimperio-webwizard.service; do
    install -m 644 "$HERE/appliance/$f" "$TREE/rimperio/appliance/$f"
done
git -C "$REPO" archive --format=tar --prefix=src/ "$REF" | gzip -9 > "$TREE/rimperio/src.tar.gz"
printf '%s\n' "$VERSION" > "$TREE/rimperio/VERSION"
sed "s/@VERSION@/$VERSION/g" "$HERE/grub/grub.cfg" > "$TREE/boot/grub/grub.cfg"
install -m 644 "$HERE/grub/theme/theme.txt" "$TREE/boot/grub/theme/theme.txt"
# Einfarbiger Hintergrund (16x16, #0f172a) - GRUB verlangt ein desktop-image.
python3 -I - "$TREE/boot/grub/theme/background.png" <<'PY'
import struct, sys, zlib
def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
rows = (b"\0" + bytes.fromhex("0f172a") * 16) * 16
with open(sys.argv[1], "wb") as fh:
    fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
             + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
PY
# loopback.cfg (Start des ISO als Datei aus einem anderen GRUB) nennt die
# entfernten HWE-Eintraege - auf das neue Menue umlenken.
printf 'source /boot/grub/grub.cfg\n' > "$TREE/boot/grub/loopback.cfg"
printf 'RIMPERIO %s (Ubuntu %s, amd64) %s\n' "$VERSION" "$UBUNTU_SERIES" "$(date -u +%Y%m%d)" > "$TREE/.disk/info"

log "md5sum.txt neu schreiben"
( cd "$TREE" && find . -type f ! -name md5sum.txt ! -path './boot.catalog' ! -path './boot/grub/i386-pc/eltorito.img' -print0 \
    | sort -z | xargs -0 md5sum > md5sum.txt )

# --- 4. packen ---------------------------------------------------------------
log "Bootbereiche aus dem Original uebernehmen"
dd if="$SRC_ISO" of="$WORK/mbr.img" bs=1 count=432 status=none
report="$(xorriso -indev "$SRC_ISO" -report_el_torito as_mkisofs 2>/dev/null)"
efi_iv="$(printf '%s\n' "$report" | sed -n "s/^-append_partition 2 [0-9a-f]* --interval:local_fs:\([0-9]*\)d-\([0-9]*\)d::.*/\1 \2/p")"
[ -n "$efi_iv" ] || die "EFI-Partition im Original nicht gefunden"
read -r efi_start efi_end <<< "$efi_iv"
dd if="$SRC_ISO" of="$WORK/efi.img" bs=512 skip="$efi_start" count=$((efi_end - efi_start + 1)) status=none

log "ISO bauen: $OUT"
label="RIMPERIO $VERSION"
label="${label:0:32}"
xorriso -as mkisofs -r -V "$label" -o "$OUT" \
    --grub2-mbr "$WORK/mbr.img" \
    -partition_offset 16 --mbr-force-bootable \
    -append_partition 2 28732ac11ff8d211ba4b00a0c93ec93b "$WORK/efi.img" \
    -appended_part_as_gpt \
    -iso_mbr_part_type a2a0d0ebe5b9334487c068b6b72699c7 \
    -c /boot.catalog \
    -b /boot/grub/i386-pc/eltorito.img -no-emul-boot -boot-load-size 4 -boot-info-table --grub2-boot-info \
    -eltorito-alt-boot \
    -e '--interval:appended_partition_2:::' -no-emul-boot \
    "$TREE" >/dev/null 2>"$WORK/xorriso.log" || { cat "$WORK/xorriso.log" >&2; die "xorriso fehlgeschlagen"; }

# --- 5. Groesse --------------------------------------------------------------
size=$(stat -c %s "$OUT")
mib=$(( (size + 1048575) / 1048576 ))
log "Groesse: $mib MiB (Grenze $ISO_MAX_MIB MiB)"
if [ "$mib" -gt "$ISO_MAX_MIB" ]; then
    rm -f -- "$OUT"
    die "Das ISO ist mit $mib MiB groesser als $ISO_MAX_MIB MiB - abgebrochen."
fi

# --- 6. Pruefsumme -----------------------------------------------------------
( cd "$(dirname "$OUT")" && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256" )
log "Fertig: $OUT"
cat "$OUT.sha256"
