#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        test-ssh-harden.sh
# Projekt:      RIMPERIO — Agent
# Autor:        Phydran6
# Version:      2026.12.22.02.00.00
#
# Beschreibung: Prüft die Aufgabe ssh-harden des Hilfsskripts (aus
#               install-agent.sh) gegen einen echten sshd in einem Container
#               (ubuntu:24.04 mit openssh-server): ohne Schlüssel nur mit
#               Bestätigung, apply strict mit SSH-CA (Schlüssel und Zertifikat
#               gehen, Passwort nicht), confirm, apply keys, Rückfall, revert,
#               Ablehnung bei fremder Datei, auf dem RIMPERIO-Server und bei
#               falschen Angaben. Danach der Rückfall über den echten
#               systemd-Zeitgeber, mit sshd per ssh.socket (zweiter Container,
#               privilegiert, Frist 20 s statt 10 Minuten). Aufruf aus dem
#               Wurzelverzeichnis, braucht docker. Von ci.yml (Job agent) und
#               scripts/check.sh gerufen.
# ---------------------------------------------------------------------------
set -euo pipefail
cd "$(dirname "$0")/../../.."
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
awk "/cat <<'HELPER'/{f=1;next} /^HELPER\$/{f=0} f" agent/installer/linux/install-agent.sh \
    | { printf '#!/bin/bash\nAGENT_USER=rimperio\nHELPER_VERSION=ci\nRELEASE_BASE=https://example.invalid\n'; cat; } \
    > "$work/rimperio-helper"
cat > "$work/run.sh" <<'EOF'
set -u
apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq openssh-server openssh-client >/dev/null
mkdir -p /run/sshd && /usr/sbin/sshd
H=/w/rimperio-helper
fails=0
t() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
SSHO="-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
useradd -m -s /bin/bash alice; echo 'alice:Pw-12345' | chpasswd
t "status: Passwort an" 'bash $H ssh-harden status | grep -q "@@password_authentication=yes"'
bash $H ssh-harden apply strict > /tmp/o1 2>&1; rc=$?
t "ohne Schlüssel nur mit Bestätigung (Code 3)" '[ $rc = 3 ] && grep -q need_confirm /tmp/o1 && [ ! -e /etc/ssh/sshd_config.d/09-rimperio-agent.conf ]'
su alice -c 'mkdir -p ~/.ssh && ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_ed25519 && cp ~/.ssh/id_ed25519.pub ~/.ssh/authorized_keys'
ssh-keygen -q -t ed25519 -N "" -f /tmp/ca
CA=$(base64 -w0 /tmp/ca.pub)
t "apply strict mit CA" 'bash $H ssh-harden apply strict --ca "$CA" > /tmp/o2 2>&1 && grep -q "@@result=applied" /tmp/o2 && grep -q "@@offered=publickey" /tmp/o2'
t "sshd: kein Passwort, kein root" 'sshd -T | grep -qx "passwordauthentication no" && sshd -T | grep -qx "permitrootlogin no"'
t "sshd vertraut der CA" 'sshd -T | grep -qx "trustedusercakeys /etc/ssh/rimperio_agent_ca.pub"'
t "Schlüssel-Anmeldung geht" 'su alice -c "ssh $SSHO localhost true" 2>/dev/null'
t "Passwort wird nicht angeboten" 'ssh $SSHO -o PreferredAuthentications=password alice@localhost true 2>&1 | grep -q "Permission denied (publickey)"'
su alice -c 'ssh-keygen -q -t ed25519 -N "" -f /tmp/ak'; ssh-keygen -q -s /tmp/ca -I t -n alice -V +5m /tmp/ak.pub
t "Zertifikat der CA geht" 'su alice -c "ssh $SSHO -i /tmp/ak -o IdentitiesOnly=yes -o CertificateFile=/tmp/ak-cert.pub localhost true" 2>/dev/null'
t "Sicherung nur für root" '[ "$(stat -c "%U %a" /var/lib/rimperio-helper/ssh)" = "root 700" ]'
t "confirm" 'bash $H ssh-harden confirm | grep -q "@@result=confirmed" && [ ! -e /var/lib/rimperio-helper/ssh ]'
t "confirm nach Ablauf: expired" 'bash $H ssh-harden confirm | grep -q "@@result=expired"'
t "apply keys" 'bash $H ssh-harden apply keys >/dev/null 2>&1 && sshd -T | grep -qx "permitrootlogin without-password" && bash $H ssh-harden status | grep -q "@@hardened=keys"'
t "Rückfall holt den Stand davor" 'bash $H ssh-harden rollback | grep -q rolled_back && grep -q "Stufe: strict" /etc/ssh/sshd_config.d/09-rimperio-agent.conf'
t "revert" 'bash $H ssh-harden revert >/dev/null && [ ! -e /etc/ssh/sshd_config.d/09-rimperio-agent.conf ] && [ ! -e /etc/ssh/rimperio_agent_ca.pub ] && sshd -T | grep -qx "passwordauthentication yes"'
echo "PasswordAuthentication yes" > /etc/ssh/sshd_config.d/01-other.conf
bash $H ssh-harden apply strict > /tmp/o3 2>&1; rc=$?
t "fremde Datei gewinnt: abgelehnt, nichts geändert" '[ $rc != 0 ] && grep -q "greifen nicht" /tmp/o3 && [ ! -e /etc/ssh/sshd_config.d/09-rimperio-agent.conf ] && sshd -T | grep -qx "passwordauthentication yes"'
rm /etc/ssh/sshd_config.d/01-other.conf
touch /etc/ssh/sshd_config.d/10-rimperio.conf
t "RIMPERIO-Server selbst: abgelehnt" '! bash $H ssh-harden apply strict >/dev/null 2>&1 && [ ! -e /etc/ssh/sshd_config.d/09-rimperio-agent.conf ]'
rm /etc/ssh/sshd_config.d/10-rimperio.conf
t "RSA als CA abgelehnt" '! bash $H ssh-harden apply strict --ca "$(echo "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ x" | base64 -w0)" 2>/dev/null'
t "unbekannte Angabe abgelehnt" '! bash $H ssh-harden apply strict --evil 2>/dev/null'
t "unbekannte Stufe abgelehnt" '! bash $H ssh-harden apply all 2>/dev/null'
t "sshd läuft noch" 'pgrep -x sshd >/dev/null'
exit $fails
EOF
docker run --rm -v "$work:/w:ro" ubuntu:24.04 bash /w/run.sh

# Zweiter Teil: der Rückfall über den echten systemd-Zeitgeber, mit sshd per
# ssh.socket wie auf Ubuntu ab 22.10 (/run/sshd fehlt bis zur ersten
# Verbindung). Frist hier 20 s statt 10 Minuten (nur in dieser Kopie).
sed 's/--on-active=600/--on-active=20/' "$work/rimperio-helper" > "$work/rimperio-helper-fast"
cat > "$work/sd.sh" <<'SD'
set -u
H=/opt/h/rimperio-helper
fails=0
t() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
mkdir -p /opt/h && install -m 0755 /w/rimperio-helper-fast $H
useradd -m -s /bin/bash alice
su alice -c 'mkdir -p ~/.ssh && ssh-keygen -q -t ed25519 -N "" -f ~/.ssh/id_ed25519 && cp ~/.ssh/id_ed25519.pub ~/.ssh/authorized_keys'
t "systemd: apply mit Rückfall-Zeitgeber" '$H ssh-harden apply strict 2>&1 | grep -q "@@rollback_pending=yes"'
t "systemd: Passwort aus" 'sshd -T | grep -qx "passwordauthentication no"'
sleep 40
t "systemd: Rückfall nach Frist" '[ ! -e /etc/ssh/sshd_config.d/09-rimperio-agent.conf ] && sshd -T | grep -qx "passwordauthentication yes"'
t "systemd: Sicherung und Units weg" '[ ! -e /var/lib/rimperio-helper/ssh ] && ! systemctl list-units --all --no-legend | grep -q rimperio-ssh'
t "systemd: confirm danach meldet expired" '$H ssh-harden confirm | grep -q "@@result=expired"'
t "systemd: apply + confirm bleibt" '$H ssh-harden apply keys >/dev/null 2>&1 && $H ssh-harden confirm | grep -q "@@result=confirmed" && sleep 25 && sshd -T | grep -qx "passwordauthentication no"'
exit $fails
SD
name="rimperio-sshtest-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1; rm -rf "$work"' EXIT
docker run -d --name "$name" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw -v "$work:/w:ro" \
    ubuntu:24.04 bash -c 'apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq systemd systemd-sysv openssh-server openssh-client >/dev/null 2>&1; exec /sbin/init' >/dev/null
ready=0
for _ in $(seq 1 150); do
    if docker exec "$name" sh -c 'test -x /usr/sbin/sshd && systemctl is-system-running 2>/dev/null | grep -Eq "running|degraded"' 2>/dev/null; then ready=1; break; fi
    sleep 2
done
[ "$ready" = 1 ] || { echo "FAIL systemd im Container kam nicht hoch"; docker logs "$name" 2>&1 | tail -n 5; exit 1; }
docker exec "$name" bash /w/sd.sh
