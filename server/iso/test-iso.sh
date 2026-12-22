#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/iso/test-iso.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.23.14.00.00
# Beschreibung: QEMU-Boottest des RIMPERIO-ISO (Release-Workflow).
#
#   1. Installation: ISO + zwei leere Platten (30 GB System, 50 GB Daten),
#      Kernel-Zeile mit rimperio.unattended=1 - early.py fragt dann das
#      Netzwerk nicht und schaltet am Ende aus. Prueft die Plattenauswahl und
#      dass Subiquity/Curtin ohne Fehler bis zum Ende der late-commands
#      durchlaufen. Meldet der Installer einen Fehler, bricht der Test sofort
#      ab und zeigt das Ende des Protokolls (statt das Zeitlimit abzuwarten).
#   2. Erster Start von der Platte: wartet auf "RIMPERIO-FIRSTBOOT-OK" auf der
#      seriellen Konsole (rimperio-appliance firstboot im Testmodus - ohne
#      Docker, ohne Internet-Download des Stacks).
#   Ab 0.61 mit einem TPM 2.0 aus swtpm (beide Läufe, gleicher Zustand):
#   firstboot meldet tpm=yes, sonst schlägt der Test fehl. TPM=off schaltet
#   das ab, TPM=auto (Vorgabe) nimmt swtpm, wenn es installiert ist.
#
#   Aufruf: bash server/iso/test-iso.sh ISO [bios|uefi]   (BIOS: i440fx, UEFI: q35)
#   Braucht: qemu-system-x86_64, qemu-img, xorriso, swtpm; mit /dev/kvm in Minuten,
#   ohne KVM (TCG) sehr langsam. Die VM braucht Internet (Spiegel).
# ---------------------------------------------------------------------------

set -euo pipefail

ISO="${1:?Aufruf: test-iso.sh ISO [bios|uefi]}"
FW="${2:-bios}"
INSTALL_TIMEOUT="${INSTALL_TIMEOUT:-3600}"
BOOT_TIMEOUT="${BOOT_TIMEOUT:-900}"
TPM="${TPM:-auto}"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/rimperio-isotest.XXXXXX")"
cleanup() {
    if [ -n "${qpid:-}" ]; then kill "$qpid" 2>/dev/null || true; fi
    if [ -f "$WORK/tpm/swtpm.pid" ]; then kill "$(cat "$WORK/tpm/swtpm.pid")" 2>/dev/null || true; fi
    # Protokoll von swtpm mitnehmen (liegt in $WORK - AppArmor erlaubt swtpm /tmp).
    cp "$WORK/tpm/swtpm.log" "$LOGDIR/swtpm-$FW.log" 2>/dev/null || true
    rm -rf -- "${WORK:?}" || true
}
trap cleanup EXIT
LOGDIR="${LOGDIR:-$PWD/iso-test-logs}"
mkdir -p "$LOGDIR"

die() { echo "FEHLER: $*" >&2; exit 1; }
log() { echo "==> $*"; }

# UEFI-VMs laufen mit q35 (SATA/AHCI); unter OVMF mit dem alten i440fx-
# Chipsatz findet Linux das IDE-CD-ROM nicht, und casper bleibt bei "Unable
# to find a medium containing a live file system" stehen.
machine=pc
[ "$FW" = uefi ] && machine=q35
accel=(-machine "$machine,accel=tcg")
if [ -w /dev/kvm ]; then accel=(-machine "$machine,accel=kvm" -cpu host); fi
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
# TPM 2.0 aus swtpm: je QEMU-Lauf neu gestartet (QEMU beendet swtpm beim
# Ausschalten), der Zustand bleibt in $WORK/tpm.
tpm=()
if [ "$TPM" != off ]; then
    if command -v swtpm >/dev/null 2>&1; then
        mkdir -p "$WORK/tpm"
        # shellcheck disable=SC2054
        tpm=(-chardev "socket,id=chrtpm,path=$WORK/tpm/sock" -tpmdev emulator,id=tpm0,chardev=chrtpm -device tpm-tis,tpmdev=tpm0)
    elif [ "$TPM" = on ]; then
        die "swtpm fehlt (apt-get install swtpm)"
    else
        log "swtpm fehlt - Test ohne TPM"
    fi
fi
start_tpm() {
    [ ${#tpm[@]} -gt 0 ] || return 0
    if [ -f "$WORK/tpm/swtpm.pid" ]; then kill "$(cat "$WORK/tpm/swtpm.pid")" 2>/dev/null || true; fi
    rm -f "$WORK/tpm/sock"
    swtpm socket --tpm2 --tpmstate "dir=$WORK/tpm" --ctrl "type=unixio,path=$WORK/tpm/sock" \
        --pid "file=$WORK/tpm/swtpm.pid" --log "file=$WORK/tpm/swtpm.log" --daemon \
        || die "swtpm startet nicht"
    for _ in $(seq 1 20); do [ -S "$WORK/tpm/sock" ] && return 0; sleep 0.5; done
    die "swtpm: kein Socket"
}
# shellcheck disable=SC2054  # Kommas gehoeren zur QEMU-Option, keine Trennung
common=("${accel[@]}" -m 4096 -smp 2 -display none -nic user,model=virtio-net-pci "${fw[@]}" "${tpm[@]}")

# Fehler: ein Subiquity-Schritt mit FAIL oder die Fehlermeldung des Installers.
# Nicht nach "crash" suchen - das steht auch im normalen Start
# ("apport.service - automatic crash report generation").
INSTALL_ERR="subiquity/[^ ]*: FAIL|An error occurred|Traceback|Unable to find a medium"
ILOG="$LOGDIR/install-$FW.log"
: > "$ILOG"

log "Installation ($FW, Zeitlimit ${INSTALL_TIMEOUT}s, TPM: $([ ${#tpm[@]} -gt 0 ] && echo swtpm || echo nein))"
start_tpm
qemu-system-x86_64 "${common[@]}" -cdrom "$ISO" "${disks[@]}" \
    -kernel "$WORK/vmlinuz" -initrd "$WORK/initrd" \
    -append "autoinstall ds=nocloud;s=/cdrom/nocloud/ rimperio.unattended=1 console=ttyS0,115200 ---" \
    -serial "file:$ILOG" -no-reboot &
qpid=$!
# Nach einem Fehler wartet der Installer auf Enter ("Press enter to start a
# shell") und schaltet nie aus - darum mitlesen und sofort abbrechen statt
# das ganze Zeitlimit abzuwarten.
start=$SECONDS
while kill -0 "$qpid" 2>/dev/null; do
    if grep -aqE "$INSTALL_ERR" "$ILOG"; then
        sleep 10                                   # Rest der Meldung mitschreiben lassen
        kill "$qpid" 2>/dev/null || true
        echo "--- Ende des Installer-Protokolls ---" >&2
        sed 's/\r//g; s/\x1b\[[0-9;?]*[a-zA-Z]//g' "$ILOG" | grep -av '^[[:space:]]*$' | tail -n 60 >&2 || true
        die "Installation mit Fehler (siehe $ILOG)"
    fi
    if (( SECONDS - start > INSTALL_TIMEOUT )); then
        kill "$qpid" 2>/dev/null || true
        die "Installation nicht in ${INSTALL_TIMEOUT}s fertig (siehe $ILOG)"
    fi
    sleep 5
done
wait "$qpid" || true
grep -aq "RIMPERIO: Systemplatte /dev/vda" "$ILOG" || die "early.py hat die Platten nicht gewaehlt"
if grep -aqE "$INSTALL_ERR" "$ILOG"; then
    die "Installation mit Fehler (siehe $ILOG)"
fi
# Erfolg: die late-commands sind durch (danach nur noch Logs und Ausschalten).
grep -aqE "finish: +subiquity/Late/run: *.?$" "$ILOG" \
    || die "late-commands nicht abgeschlossen (siehe $ILOG)"
log "Installation beendet"

log "Erster Start von der Platte (Zeitlimit ${BOOT_TIMEOUT}s)"
start_tpm
qemu-system-x86_64 "${common[@]}" "${disks[@]}" -serial "file:$LOGDIR/boot-$FW.log" \
    -pidfile "$WORK/qemu.pid" -daemonize
ok=0
for _ in $(seq 1 "$BOOT_TIMEOUT"); do
    if grep -q "RIMPERIO-FIRSTBOOT-OK" "$LOGDIR/boot-$FW.log" 2>/dev/null; then ok=1; break; fi
    sleep 1
done
kill "$(cat "$WORK/qemu.pid")" 2>/dev/null || true
if [ -f "$WORK/tpm/swtpm.pid" ]; then kill "$(cat "$WORK/tpm/swtpm.pid")" 2>/dev/null || true; fi
cp "$WORK/tpm/swtpm.log" "$LOGDIR/swtpm-$FW.log" 2>/dev/null || true
rm -rf -- "${WORK:?}"
[ $ok -eq 1 ] || die "Kein RIMPERIO-FIRSTBOOT-OK auf der seriellen Konsole (siehe $LOGDIR/boot-$FW.log)"
grep -q "RIMPERIO-FIRSTBOOT-OK.*userns=on" "$LOGDIR/boot-$FW.log" \
    || die "userns-remap fehlt in /etc/docker/daemon.json (siehe $LOGDIR/boot-$FW.log)"
if [ ${#tpm[@]} -gt 0 ]; then
    grep -q "RIMPERIO-FIRSTBOOT-OK.*tpm=yes" "$LOGDIR/boot-$FW.log" \
        || die "Kein TPM in der VM (swtpm angeschlossen, aber tpm=yes fehlt; siehe $LOGDIR/boot-$FW.log)"
    grep -q "RIMPERIO-FIRSTBOOT-OK.*tpm2tools=yes" "$LOGDIR/boot-$FW.log" \
        || die "tpm2-tools fehlen im installierten System (siehe $LOGDIR/boot-$FW.log)"
fi
log "Boottest ($FW) bestanden: $(grep -o 'RIMPERIO-FIRSTBOOT-OK.*' "$LOGDIR/boot-$FW.log" | head -n1)"
