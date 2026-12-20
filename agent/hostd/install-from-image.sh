#!/bin/sh
# ---------------------------------------------------------------------------
# Datei:        agent/hostd/install-from-image.sh
# Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
# Autor:        Phydran6
# Version:      2026.12.20.09.00.00
# Beschreibung: Richtet den Host-Helfer aus dem Image rimperio/hostd:local ein
#               (als root). Baut das Image, wenn es fehlt, holt das Programm
#               heraus und ruft install-hostd.sh. Gerufen von install.sh und
#               vom Wartungsskript nach dem Bauen der Container.
#
#   Aufruf:  install-from-image.sh <Installationsordner>
#   Rückgabe: wie install-hostd.sh (0 ok, 3 andere Instanz); 4 = kein systemd
# ---------------------------------------------------------------------------
set -eu
DIR="${1:?Installationsordner fehlt}"
IMAGE="rimperio/hostd:local"

if [ ! -d /run/systemd/system ]; then
    echo "[rimperio-hostd] Kein systemd - der Host-Helfer läuft nur mit systemd. RIMPERIO läuft ohne Host-Aktionen."
    exit 4
fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    (cd "$DIR" && docker compose build hostd-bootstrap)
fi
stage="$(mktemp -d /tmp/rimperio-hostd.XXXXXX)"
trap 'rm -rf "$stage"' EXIT
cid="$(docker create "$IMAGE")"
docker cp "$cid:/usr/local/lib/rimperio/rimperio-hostd" "$stage/rimperio-hostd" >/dev/null
docker rm -f "$cid" >/dev/null
rc=0
/bin/sh "$DIR/agent/hostd/install-hostd.sh" --binary "$stage/rimperio-hostd" --install-dir "$DIR" || rc=$?
exit "$rc"
