#!/bin/sh
# ==============================================================================
# Datei:        server/backend/scripts/rimperio-host-security.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.19.10.00.00
# Beschreibung: Sicherheitsupdates des Host-Betriebssystems einrichten
#               (unattended-upgrades bzw. dnf-automatic). Laeuft als root ueber
#               rimperio-hostd (Aktion host.security), Aufruf:
#               rimperio-host-security.sh <Neustart true|false> <HH:MM>
# ==============================================================================
set -e
REBOOT="$1"; REBOOT_TIME="$2"
if command -v apt-get >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  need=""
  dpkg -s unattended-upgrades >/dev/null 2>&1 || need="unattended-upgrades"
  dpkg -s needrestart >/dev/null 2>&1 || need="$need needrestart"
  # shellcheck disable=SC2086 # Paketliste bewusst getrennt
  if [ -n "$need" ]; then apt-get update -qq; apt-get install -y -qq $need; fi
  cat > /etc/apt/apt.conf.d/20auto-upgrades <<'EOF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
EOF
  cat > /etc/apt/apt.conf.d/52rimperio-unattended <<EOF
// RIMPERIO (Autopilot): Sicherheitsupdates der Distribution und die Docker-Engine
// taeglich von selbst. Wird neu geschrieben, wenn sich die Einstellung aendert.
Unattended-Upgrade::Origins-Pattern { "origin=Docker"; };
Unattended-Upgrade::Automatic-Reboot "$REBOOT";
Unattended-Upgrade::Automatic-Reboot-Time "$REBOOT_TIME";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
EOF
  # Dienste, die eine gepatchte Bibliothek (OpenSSL, glibc ...) geladen haben,
  # gleich neu starten - sonst laeuft der alte Code weiter.
  mkdir -p /etc/needrestart/conf.d
  echo "\$nrconf{restart} = 'a';" > /etc/needrestart/conf.d/rimperio.conf
  systemctl enable --now unattended-upgrades >/dev/null 2>&1 || true
  echo "OK: unattended-upgrades (Sicherheitsupdates und Docker täglich, Neustart: $REBOOT $REBOOT_TIME)"
elif command -v dnf >/dev/null 2>&1; then
  rpm -q dnf-automatic >/dev/null 2>&1 || rpm -q dnf5-plugin-automatic >/dev/null 2>&1 \
    || dnf install -y -q dnf-automatic >/dev/null 2>&1 || dnf install -y -q dnf5-plugin-automatic >/dev/null
  if [ "$REBOOT" = "true" ]; then RB="when-needed"; else RB="never"; fi
  mkdir -p /etc/dnf
  cat > /etc/dnf/automatic.conf <<EOF
# RIMPERIO (Autopilot): Sicherheitsupdates taeglich von selbst einspielen.
[commands]
upgrade_type = security
download_updates = yes
apply_updates = yes
reboot = $RB
[emitters]
emit_via = stdio
EOF
  systemctl enable --now dnf-automatic.timer >/dev/null 2>&1 \
    || systemctl enable --now dnf5-automatic.timer >/dev/null 2>&1 || true
  echo "OK: dnf-automatic (Sicherheitsupdates täglich, Neustart: $RB)"
else
  echo "UNSUPPORTED: weder apt noch dnf - Sicherheitsupdates des Hosts bitte selbst einrichten"
fi
