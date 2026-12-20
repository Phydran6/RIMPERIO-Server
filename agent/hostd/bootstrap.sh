#!/bin/sh
# ---------------------------------------------------------------------------
# Datei:        agent/hostd/bootstrap.sh
# Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
# Autor:        Phydran6
# Version:      2026.12.20.09.00.00
# Beschreibung: Übergang älterer Installationen. Deren Wartungsskript kennt
#               den Host-Helfer noch nicht: es holt den neuen Stand und
#               startet die Container - mehr nicht. Damit das Backend danach
#               ohne Sonderrechte trotzdem Updates einspielen kann, richtet
#               dieser Einmal-Dienst (hostd-bootstrap) den Host-Helfer ein und
#               beendet sich. Ist der Helfer schon in derselben Fassung da,
#               tut er nichts. Kein Netz, kein Neustart, keine Ports.
#               Fällt mit der übernächsten Version weg (docs/security/hostd.md).
# ---------------------------------------------------------------------------
set -eu
DIR="${RIMPERIO_INSTALL_DIR:-/opt/rimperio}"
HOST=/proc/1/root
SRC=/usr/local/lib/rimperio

if [ ! -d "$HOST/run/systemd/system" ]; then
    echo "Kein systemd auf dem Host - Host-Helfer nicht möglich, RIMPERIO läuft ohne Host-Aktionen."
    exit 0
fi
if [ ! -f "$HOST$DIR/docker-compose.yml" ]; then
    echo "RIMPERIO_INSTALL_DIR=$DIR ist auf dem Host keine Installation - nichts zu tun."
    exit 0
fi
want="$(sha256sum "$SRC/rimperio-hostd" | cut -d' ' -f1)"
have="$(cat "$HOST/usr/local/lib/rimperio/rimperio-hostd.sha256" 2>/dev/null || true)"
if [ "$want" = "$have" ] && [ -S "$HOST/run/rimperio-hostd/hostd.sock" ]; then
    echo "Host-Helfer ist aktuell."
    exit 0
fi
stage="/var/lib/rimperio-hostd-stage"
mkdir -p "$HOST$stage"
chmod 0700 "$HOST$stage"
cp "$SRC/rimperio-hostd" "$SRC/install-hostd.sh" "$HOST$stage/"
rc=0
nsenter -t 1 -m -u -i -n -p -- /bin/sh "$stage/install-hostd.sh" \
    --binary "$stage/rimperio-hostd" --install-dir "$DIR" || rc=$?
rm -rf "$HOST$stage"
# 3: der Helfer gehört zu einer anderen Instanz auf diesem Server - kein Fehler.
[ "$rc" = 3 ] && rc=0
exit $rc
