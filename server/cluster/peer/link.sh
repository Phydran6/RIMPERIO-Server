#!/bin/sh
# ---------------------------------------------------------------------------
# Datei:        server/cluster/peer/link.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.04.00.00
# Beschreibung: Haelt den SSH-Tunnel zum Partnerknoten offen (Datenbank, API,
#               ab 0.57 OpenBao: API 8200 und Raft 8201).
#
#   Schluessel, known_hosts und ssh_config legt rimperio-cluster auf dem Host
#   unter /etc/rimperio-cluster/link ab (nur fuer dieses Konto lesbar). Der
#   Host-Schluessel des Partners ist fest hinterlegt (StrictHostKeyChecking
#   yes) - ein untergeschobener Server bekommt keine Verbindung.
#
#   Auf der Gegenseite darf dieser Schluessel NUR die beiden Ports oeffnen
#   (permitopen) und keinen Befehl ausfuehren.
# ---------------------------------------------------------------------------
set -u

PEER_DB_PORT="${PEER_DB_PORT:-5432}"
PEER_API_PORT="${PEER_API_PORT:-18000}"
PEER_BAO_PORT="${PEER_BAO_PORT:-18200}"
PEER_BAO_CLUSTER_PORT="${PEER_BAO_CLUSTER_PORT:-18201}"
CONFIG="/link/ssh_config"

case "$PEER_DB_PORT$PEER_API_PORT$PEER_BAO_PORT$PEER_BAO_CLUSTER_PORT" in
    *[!0-9]*) echo "Ungueltige Ports"; exit 2 ;;
esac

failures=0
while :; do
    if [ ! -r "$CONFIG" ]; then
        echo "Keine Cluster-Konfiguration unter /link - warte."
        sleep 10
        continue
    fi
    started="$(date +%s)"
    ssh -F "$CONFIG" -N \
        -L "0.0.0.0:5432:127.0.0.1:${PEER_DB_PORT}" \
        -L "0.0.0.0:18000:127.0.0.1:${PEER_API_PORT}" \
        -L "0.0.0.0:8200:127.0.0.1:${PEER_BAO_PORT}" \
        -L "0.0.0.0:8201:127.0.0.1:${PEER_BAO_CLUSTER_PORT}" \
        rimperio-peer
    rc=$?
    # Lief die Verbindung eine Weile, war es ein Abbruch - kein Dauerfehler.
    if [ $(( $(date +%s) - started )) -gt 60 ]; then failures=0; fi
    failures=$((failures + 1))
    # Nur die ersten Fehlschlaege und dann jeden 20. melden.
    if [ "$failures" -le 3 ] || [ $((failures % 20)) -eq 0 ]; then
        echo "Tunnel zum Partner getrennt (rc=$rc, Versuch $failures) - neuer Versuch gleich."
    fi
    if [ "$failures" -le 5 ]; then sleep 2; else sleep 5; fi
done
