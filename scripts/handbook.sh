#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        scripts/handbook.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.14.12.00.00
# Beschreibung: Das Handbuch in der Oberfläche (Hilfe → Handbuch) zeigt die
#               Dokumentation aus docs/ und einige README-Dateien. Die
#               Oberfläche wird nur aus server/frontend gebaut (Docker-Kontext),
#               darum liegt dort eine Kopie: server/frontend/src/handbook/files.
#               Maßstab bleiben die Dateien unter docs/ - nach jeder Änderung:
#
#   scripts/handbook.sh sync     Kopie neu schreiben
#   scripts/handbook.sh check    prüfen, ob die Kopie aktuell ist (CI)
#
# Nicht übernommen: die Änderungsprotokolle je Bauteil (backend.md, agents.md …)
# - die gehören zum Code, nicht zur Bedienung. Die Neuerungen je Version
# (releases.md) sind dabei.
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
DEST="server/frontend/src/handbook/files"

files() {
    echo README.md
    find docs -name '*.md' -not -path 'docs/changelog/*' | sort
    echo docs/changelog/README.md
    echo docs/changelog/releases.md
    for f in agent/README.md agent/logship/README.md agent/installer/README.md licensing/README.md \
             server/db/README.md server/n8n/README.md; do
        [ -f "$f" ] && echo "$f"
    done
}

build() {
    local out="$1"
    rm -rf "$out"
    mkdir -p "$out"
    while read -r f; do
        mkdir -p "$out/$(dirname "$f")"
        cp "$f" "$out/$f"
    done < <(files)
}

case "${1:-check}" in
    sync)
        build "$DEST"
        echo "Handbuch: $(find "$DEST" -name '*.md' | wc -l) Dateien nach $DEST kopiert."
        ;;
    check)
        tmp="$(mktemp -d)"
        trap 'rm -rf "$tmp"' EXIT
        build "$tmp/files"
        if ! diff -r -q "$tmp/files" "$DEST" >/dev/null 2>&1; then
            diff -r -q "$tmp/files" "$DEST" || true
            echo "Handbuch veraltet: bitte 'bash scripts/handbook.sh sync' ausführen und mit einchecken."
            exit 1
        fi
        echo "Handbuch aktuell."
        ;;
    *)
        echo "Aufruf: scripts/handbook.sh sync|check"
        exit 2
        ;;
esac
