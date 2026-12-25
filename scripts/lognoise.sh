#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/lognoise.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.07.03.46
# Beschreibung: Der Rauschfilter für Logs wirkt an drei Stellen mit denselben
#               Regeln: im Backend, im Syslog-Empfänger und im Agent. Jede
#               Stelle wird für sich gebaut (eigener Docker-Kontext, Go-Paket),
#               darum liegen dort Kopien. Maßstab ist server/backend/app:
#
#   scripts/lognoise.sh sync     Kopien neu schreiben
#   scripts/lognoise.sh check    prüfen, ob die Kopien aktuell sind
#
# Neue Regel: in server/backend/app/lognoise.json eintragen, mindestens eine
# Beispielzeile in server/backend/tests/lognoise_samples.json, dann sync. Die
# Tests von Backend (Python) und Agent (Go) prüfen dieselben Beispiele.
# ---------------------------------------------------------------------------
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

copies() {      # Quelle Ziel
    echo "server/backend/app/lognoise.json server/syslog/lognoise.json"
    echo "server/backend/app/lognoise.py server/syslog/lognoise.py"
    echo "server/backend/app/lognoise.json agent/internal/core/lognoise.json"
}

case "${1:-check}" in
    sync)
        copies | while read -r from to; do
            cp "$from" "$to"
            echo "$to"
        done
        ;;
    check)
        stale=0
        while read -r from to; do
            cmp -s "$from" "$to" || { echo "veraltet: $to (Quelle: $from)"; stale=1; }
        done < <(copies)
        if [ "$stale" -ne 0 ]; then
            echo "Bitte 'bash scripts/lognoise.sh sync' ausführen und mit einchecken."
            exit 1
        fi
        echo "Rauschfilter: Kopien aktuell."
        ;;
    *)
        echo "Aufruf: scripts/lognoise.sh sync|check"
        exit 2
        ;;
esac
