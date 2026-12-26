#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        test-guest-agent.sh
# Projekt:      RIMPERIO — Agent
# Autor:        Phydran6
# Version:      2026.12.26.12.00.00
#
# Beschreibung: Prüft die Aufgabe guest-agent des Hilfsskripts (aus
#               install-agent.sh) in echten Containern (apt und dnf). Was der
#               Container für eine VM hält, spielt ein vorgetäuschtes
#               systemd-detect-virt vor: nicht in Containern und auf echter
#               Hardware, ohne Kanal nur mit --linked, danach ist das Paket da,
#               ein zweiter Lauf ändert nichts, falsche Angaben abgelehnt.
#               Aufruf aus dem Wurzelverzeichnis, braucht docker. Von ci.yml
#               (Job agent) und scripts/check.sh gerufen.
# ---------------------------------------------------------------------------
set -euo pipefail
cd "$(dirname "$0")/../../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
awk "/cat <<'HELPER'/{f=1;next} /^HELPER\$/{f=0} f" agent/installer/linux/install-agent.sh \
    | { printf '#!/bin/bash\nAGENT_USER=rimperio\nHELPER_VERSION=ci\nRELEASE_BASE=https://example.invalid\n'; cat; } \
    > "$work/rimperio-helper"
cat > "$work/run.sh" <<'EOS'
set -u
fail=0
printf '#!/bin/sh\ncat /tmp/virt\n' > /usr/local/bin/systemd-detect-virt
chmod 755 /usr/local/bin/systemd-detect-virt
check() {   # <Name> <erwartetes Ergebnis> <Virtualisierung> [Angaben …]
    local name="$1" want="$2" out
    echo "$3" > /tmp/virt; shift 3
    out="$(bash /t/rimperio-helper guest-agent "$@" 2>&1)"
    if grep -qx "@@result=$want" <<<"$out"; then echo "ok   $name"
    else echo "FEHLER $name"; tail -n 15 <<<"$out"; fail=1; fi
}
check "Container (lxc)"        not_vm     lxc --linked
check "echte Hardware"         not_vm     none --linked
check "VM ohne Kanal"          no_channel kvm
! command -v qemu-ga >/dev/null || { echo "FEHLER: qemu-ga ist zu früh da"; fail=1; }
check "VM aus Proxmox bekannt" installed  kvm --linked
command -v qemu-ga >/dev/null || { echo "FEHLER: qemu-ga fehlt"; fail=1; }
check "zweiter Lauf"           present    qemu
if bash /t/rimperio-helper guest-agent anderes-paket >/dev/null 2>&1; then
    echo "FEHLER: fremde Angabe angenommen"; fail=1
else echo "ok   fremde Angabe abgelehnt"; fi
exit $fail
EOS
[ $# -gt 0 ] || set -- debian:12 ubuntu:24.04 rockylinux/rockylinux:9
# Alle gleichzeitig, die Ausgabe danach der Reihe nach.
rc=0; n=0; pids=()
for image in "$@"; do
    docker run --rm -v "$work:/t:ro" "$image" bash /t/run.sh > "$work/log.$n" 2>&1 &
    pids+=($!); n=$((n + 1))
done
n=0
for image in "$@"; do
    wait "${pids[$n]}" || rc=1
    echo "--- $image"; grep -v 'Pull\|Download\|Digest' "$work/log.$n" || true
    n=$((n + 1))
done
exit $rc
