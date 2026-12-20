#!/bin/sh
# ==============================================================================
# Datei:        server/backend/entrypoint.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.20.12.00.00
# Beschreibung: Start des Backend-Containers. Laeuft kurz als root (nur mit
#               CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID), gibt Volumes und
#               Geheimnisse dem eigenen Konto (UID 10020) und wechselt dann
#               endgueltig auf dieses Konto - ohne jede Faehigkeit, ohne
#               Moeglichkeit, sie zurueckzubekommen (no-new-privileges).
#               Danach ist der Prozess ein gewoehnlicher Benutzer ohne Rechte
#               auf dem Host (mit userns-remap sogar ein unbekanntes Konto).
#
#               Notfall-Overlay server/deploy/privileged.yml
#               (RIMPERIO_LEGACY_PRIVILEGED=true): bleibt root wie vor 0.46.
# ==============================================================================
set -eu

APP_UID="${RIMPERIO_UID:-10020}"
APP_GID="${RIMPERIO_GID:-10020}"

if [ "$(id -u)" != "0" ]; then
    # Schon als Benutzer gestartet (z. B. "user:" in einem eigenen Overlay).
    exec "$@"
fi

if [ "${RIMPERIO_LEGACY_PRIVILEGED:-}" = "true" ]; then
    echo "entrypoint: Notfall-Overlay aktiv - Backend laeuft als root (privileged.yml)." >&2
    exec "$@"
fi

# Volumes dem eigenen Konto geben. Nur, was noch jemand anderem gehoert -
# beim ersten Start nach dem Umstieg ist das alles, danach fast nichts mehr
# (Caddy legt in /caddy-certs als root an - das wird bei jedem Start geholt).
for dir in /app/data /backups /caddy-certs "${RIMPERIO_CLUSTER_STATE_DIR:-/run/rimperio-cluster}/requests"; do
    [ -d "$dir" ] || continue
    find "$dir" -xdev ! -user "$APP_UID" -exec chown -h "$APP_UID:$APP_GID" {} + 2>/dev/null \
        || echo "entrypoint: $dir nicht vollstaendig uebernehmbar (nur lesend eingehaengt?)" >&2
done

# Geheimnisse: der Ordner <install>/secrets ist nur lesend eingehaengt und
# gehoert root (0600). Eine Kopie im fluechtigen /run (tmpfs) bekommt das
# eigene Konto - lesbar nur fuer das Backend, weg mit dem Container.
mkdir -p /run/rimperio
chmod 0700 /run/rimperio
for name in secret_key hostd_token; do
    if [ -f "/run/rimperio-secrets/$name" ]; then
        # Mit userns-remap muss die Datei dem Versatz gehoeren
        # (server/deploy/rimperio-userns.sh fix-perms) - sonst nur melden.
        if cp "/run/rimperio-secrets/$name" "/run/rimperio/$name" 2>/dev/null; then
            chmod 0400 "/run/rimperio/$name"
        else
            echo "entrypoint: secrets/$name nicht lesbar - Besitzer pruefen: sudo server/deploy/rimperio-userns.sh fix-perms <installation>" >&2
        fi
    fi
done
chown -R "$APP_UID:$APP_GID" /run/rimperio

# Mit dem Wechsel der UID verfallen die wirksamen Faehigkeiten; geerbte und
# Umgebungs-Faehigkeiten werden ausdruecklich geleert, no-new-privs verhindert,
# dass ein setuid-Programm sie zurueckholt.
exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups \
    --inh-caps=-all --ambient-caps=-all --no-new-privs \
    -- "$@"
