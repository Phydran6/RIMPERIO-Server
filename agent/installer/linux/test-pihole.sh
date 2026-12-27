#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        test-pihole.sh
# Projekt:      RIMPERIO — Agent
# Autor:        Phydran6
# Version:      2026.12.27.16.30.00
#
# Beschreibung: Prüft das Pi-hole-Update über den echten Weg: Agent als
#               Dienstkonto, sudo, Hilfsskript (aus install-agent.sh). Pi-hole
#               und systemctl sind vorgetäuscht, denn "pihole -up" endet immer
#               mit 0 - auch wenn nichts passiert ist oder DNS danach steht.
#               Aufruf aus dem Wurzelverzeichnis, braucht docker und go. Von
#               ci.yml (Job agent) und scripts/check.sh gerufen.
# ---------------------------------------------------------------------------
set -euo pipefail
cd "$(dirname "$0")/../../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 755 "$work"
awk "/cat <<'HELPER'/{f=1;next} /^HELPER\$/{f=0} f" agent/installer/linux/install-agent.sh \
    | { printf '#!/bin/bash\nAGENT_USER=rimperio\nHELPER_VERSION=ci\nRELEASE_BASE=https://example.invalid\n'; cat; } \
    > "$work/rimperio-helper"
(cd agent && CGO_ENABLED=0 go test -c -o "$work/core.test" ./internal/core)
cat > "$work/pihole" <<'EOS'
#!/bin/bash
# Vorgetäuschtes Pi-hole: endet wie das echte immer mit 0.
[ "$(id -u)" = 0 ] || { echo "braucht root"; exit 1; }
mode="$(cat /tmp/mode)"
local_version() { cat /etc/pihole/core; }
case "$1" in
    updatechecker)
        printf 'CORE_VERSION=%s\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=v6.1.4\n' "$(local_version)" > /etc/pihole/versions ;;
    -up)
        [ "$mode" = stuck ] || echo v6.1.4 > /etc/pihole/core
        [ "$mode" != dead ] || touch /tmp/ftl-dead
        printf '  \033[32mUpdate\033[0m\n' ;;
esac
exit 0
EOS
cat > "$work/run.sh" <<'EOS'
set -u
fail=0
(apt-get update -qq && apt-get install -y -qq sudo) >/dev/null 2>&1 || { echo "FEHLER: sudo nicht installierbar"; exit 1; }
useradd -r rimperio
mkdir -p /etc/pihole /opt/RMM/rimperio/lib
cp /t/rimperio-helper /opt/RMM/rimperio/lib/ && chmod 755 /opt/RMM/rimperio/lib/rimperio-helper
echo 'rimperio ALL=(root) NOPASSWD: /opt/RMM/rimperio/lib/rimperio-helper' > /etc/sudoers.d/rimperio-agent
printf '#!/bin/sh\n[ ! -e /tmp/ftl-dead ]\n' > /usr/local/bin/systemctl
chmod 755 /usr/local/bin/systemctl
check() {   # <Name> <Verhalten> <erwartet>
    local out
    install -m 755 /t/pihole /usr/local/bin/pihole
    echo "$2" > /tmp/mode; echo v6.0.5 > /etc/pihole/core; rm -f /tmp/ftl-dead
    if out="$(cd /tmp && sudo -u rimperio env RIMPERIO_TEST_PIHOLE="$3" /t/core.test -test.run TestPiholeOnSystem -test.v 2>&1)" \
        && ! grep -q SKIP <<<"$out"; then echo "ok   $1"
    else echo "FEHLER $1"; tail -n 20 <<<"$out"; fail=1; fi
}
check "Update"                          good  ok
check "nichts passiert trotz Exit 0"    stuck "weiterhin offen: Core v6.0.5 statt v6.1.4"
check "DNS-Dienst danach tot"           dead  "pihole-FTL läuft nicht mehr"
refused() {   # <Name> <Angaben …>
    local name="$1"; shift
    if bash /opt/RMM/rimperio/lib/rimperio-helper "$@" >/dev/null 2>&1; then echo "FEHLER: $name angenommen"; fail=1
    else echo "ok   $name abgelehnt"; fi
}
refused "fremde Angabe" pihole-update --anderes
chmod o+w /usr/local/bin/pihole; refused "für alle schreibbares Programm" pihole-update
chmod o-w /usr/local/bin/pihole; chown rimperio /usr/local/bin/pihole; refused "Programm, das nicht root gehört" pihole-update
exit $fail
EOS
# Der tote DNS-Dienst wird eine Minute lang beobachtet, bevor er als Fehler gilt.
docker run --rm ${RIMPERIO_TEST_DOCKER_ARGS:-} -v "$work:/t:ro" ubuntu:24.04 bash /t/run.sh
