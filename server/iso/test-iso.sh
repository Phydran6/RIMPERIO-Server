#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/iso/test-iso.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.12.19.43.54
# Beschreibung: QEMU-Boottest des RIMPERIO-ISO (Release-Workflow).
#
#   1. Installation: ISO + zwei leere Platten (30 GB System, 50 GB Daten),
#      Kernel-Zeile mit rimperio.unattended=1 - early.py fragt dann das
#      Netzwerk nicht und schaltet am Ende aus. Prueft die Plattenauswahl und
#      dass Subiquity/Curtin ohne Fehler bis zum Ende der late-commands
#      durchlaufen.
#   2. Erster Start von der Platte: wartet auf "RIMPERIO-FIRSTBOOT-OK" auf der
#      seriellen Konsole (rimperio-appliance firstboot im Testmodus - ohne
#      Docker, ohne Internet-Download des Stacks).
#
#   Aufruf: bash server/iso/test-iso.sh ISO [bios|uefi]
#   Braucht: qemu-system-x86_64, qemu-img, xorriso; mit /dev/kvm in Minuten,
#   ohne KVM (TCG) sehr langsam. Die VM braucht Internet (Spiegel).
# ---------------------------------------------------------------------------

set -euo pipefail

ISO="${1:?Aufruf: test-iso.sh ISO [bios|uefi]}"
FW="${2:-bios}"
INSTALL_TIMEOUT="${INSTALL_TIMEOUT:-3600}"
BOOT_TIMEOUT="${BOOT_TIMEOUT:-900}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/rimperio-isotest.XXXXXX")"
LOGDIR="${LOGDIR:-$PWD/iso-test-logs}"
mkdir -p "$LOGDIR"

die() { echo "FEHLER: $*" >&2; exit 1; }
log() { echo "==> $*"; }

accel=(-machine accel=tcg)
[ -w /dev/kvm ] && accel=(-machine accel=kvm -cpu host)
fw=()
if [ "$FW" = uefi ]; then
    # Erste vorhandene Datei nehmen (nicht "ls a b | head": fehlt eine, endet
    # ls mit 2 und pipefail + set -e beenden das Skript ohne Meldung).
    code="" vars=""
    for f in /usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_CODE.fd; do
        [ -f "$f" ] && { code="$f"; break; }
    done
    for f in /usr/share/OVMF/OVMF_VARS_4M.fd /usr/share/OVMF/OVMF_VARS.fd; do
        [ -f "$f" ] && { vars="$f"; break; }
    done
    [ -n "$code" ] && [ -n "$vars" ] || die "OVMF fehlt (apt-get install ovmf)"
    cp "$vars" "$WORK/vars.fd"
    fw=(-drive "if=pflash,format=raw,readonly=on,file=$code" -drive "if=pflash,format=raw,file=$WORK/vars.fd")
fi

qemu-img create -f qcow2 "$WORK/sys.qcow2" 30G >/dev/null
qemu-img create -f qcow2 "$WORK/data.qcow2" 50G >/dev/null
xorriso -osirrox on -indev "$ISO" -extract /casper/vmlinuz "$WORK/vmlinuz" -extract /casper/initrd "$WORK/initrd" >/dev/null 2>&1 \
    || die "Kernel/Initrd nicht im ISO"
disks=(-drive "file=$WORK/sys.qcow2,if=virtio" -drive "file=$WORK/data.qcow2,if=virtio")
# shellcheck disable=SC2054  # Kommas gehoeren zur QEMU-Option, keine Trennung
common=("${accel[@]}" -m 4096 -smp 2 -display none -nic user,model=virtio-net-pci "${fw[@]}")

log "Installation ($FW, Zeitlimit ${INSTALL_TIMEOUT}s)"
set +e
timeout "$INSTALL_TIMEOUT" qemu-system-x86_64 "${common[@]}" -cdrom "$ISO" "${disks[@]}" \
    -kernel "$WORK/vmlinuz" -initrd "$WORK/initrd" \
    -append "autoinstall ds=nocloud;s=/cdrom/nocloud/ rimperio.unattended=1 console=ttyS0,115200 ---" \
    -serial "file:$LOGDIR/install-$FW.log" -no-reboot
rc=$?
set -e
[ $rc -eq 124 ] && die "Installation nicht in ${INSTALL_TIMEOUT}s fertig (siehe $LOGDIR/install-$FW.log)"
grep -q "RIMPERIO: Systemplatte /dev/vda" "$LOGDIR/install-$FW.log" || die "early.py hat die Platten nicht gewaehlt"
# Fehler: ein Subiquity-Schritt mit FAIL oder die Fehlermeldung des Installers.
# Nicht nach "crash" suchen - das steht auch im normalen Start
# ("apport.service - automatic crash report generation").
if grep -aqE "subiquity/[^ ]*: FAIL|An error occurred|Traceback" "$LOGDIR/install-$FW.log"; then
    die "Installation mit Fehler (siehe $LOGDIR/install-$FW.log)"
fi
# Erfolg: die late-commands sind durch (danach nur noch Logs und Ausschalten).
grep -aqE "finish: +subiquity/Late/run: *.?$" "$LOGDIR/install-$FW.log" \
    || die "late-commands nicht abgeschlossen (siehe $LOGDIR/install-$FW.log)"
log "Installation beendet"

log "Erster Start von der Platte (Zeitlimit ${BOOT_TIMEOUT}s)"
qemu-system-x86_64 "${common[@]}" "${disks[@]}" -serial "file:$LOGDIR/boot-$FW.log" \
    -pidfile "$WORK/qemu.pid" -daemonize
ok=0
for _ in $(seq 1 "$BOOT_TIMEOUT"); do
    if grep -q "RIMPERIO-FIRSTBOOT-OK" "$LOGDIR/boot-$FW.log" 2>/dev/null; then ok=1; break; fi
    sleep 1
done
kill "$(cat "$WORK/qemu.pid")" 2>/dev/null || true
rm -rf -- "${WORK:?}"
[ $ok -eq 1 ] || die "Kein RIMPERIO-FIRSTBOOT-OK auf der seriellen Konsole (siehe $LOGDIR/boot-$FW.log)"
log "Boottest ($FW) bestanden: $(grep -o 'RIMPERIO-FIRSTBOOT-OK.*' "$LOGDIR/boot-$FW.log" | head -n1)"
