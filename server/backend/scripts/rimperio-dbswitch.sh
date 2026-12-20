#!/bin/sh
# ==============================================================================
# Datei:        server/backend/scripts/rimperio-dbswitch.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.20.09.00.00
# Beschreibung: Datenbank umstellen: eingebaut <-> externer PostgreSQL-Server.
#               Laeuft als root auf dem Host, gestartet von rimperio-hostd
#               (Aktion dbswitch.start) als eigene systemd-Unit im
#               Installationsordner - das Backend startet dabei neu.
#
#               Aufruf: rimperio-dbswitch.sh <Parameterdatei> <Zustandsdatei>
#
#               Die Parameterdatei (0600, legt hostd an) enthaelt
#               TARGET_URL, SSLMODE, MIGRATE und INSTANCE. Sie wird nur
#               gelesen, nie als Shell ausgefuehrt, und am Ende geloescht -
#               die Adresse enthaelt das Passwort. Leere TARGET_URL = zurueck
#               zur eingebauten Datenbank.
# ==============================================================================
set -u

PARAMS="${1:?Parameterdatei fehlt}"
STATE="${2:?Zustandsdatei fehlt}"
EXTERNAL_COMPOSE="server/deploy/external-db.yml"

param() { sed -n "s/^$1=//p" "$PARAMS" | head -n1; }
TARGET_URL="$(param TARGET_URL)"
SSLMODE="$(param SSLMODE)"
MIGRATE="$(param MIGRATE)"
INSTANCE="$(param INSTANCE)"; INSTANCE="${INSTANCE:-rimperio}"
rm -f "$PARAMS"
LOCAL_CONTAINER="${INSTANCE}-ext-postgres"

step() {
    printf '{"step":"%s","status":"%s","at":"%s"}\n' "$1" "$2" "$(date -Iseconds)" >> "$STATE"
    echo "[$(date -Iseconds)] $1: $2"
}
fail() { step "$1" "error"; echo "FEHLER: $2"; step "done" error; exit 1; }

: > "$STATE"
[ -f docker-compose.yml ] || fail backup "kein Installationsordner ($(pwd))"

env_get() { grep -E "^$1=" .env | head -n1 | cut -d= -f2- | tr -d "'\""; }
DBU="$(env_get DB_USER)"; DBU="${DBU:-rimperio}"
DBN="$(env_get DB_NAME)"; DBN="${DBN:-rimperio}"

cp -a .env ".env.before-db-switch-$(date +%Y%m%d%H%M%S)" || fail backup '.env nicht sicherbar'
step backup ok

if [ -n "$TARGET_URL" ]; then
    PSQL_TARGET="$TARGET_URL"
    [ -n "$SSLMODE" ] && PSQL_TARGET="${TARGET_URL}?sslmode=${SSLMODE}"
    docker start "$LOCAL_CONTAINER" >/dev/null 2>&1
    docker compose stop backend syslog >/dev/null 2>&1
    step stop ok
    if [ "$MIGRATE" = "true" ]; then
        step copy running
        docker exec "$LOCAL_CONTAINER" pg_dump -U "$DBU" -d "$DBN" --no-owner --no-acl --clean --if-exists \
            | sed -e '/^SET transaction_timeout/d' \
            | docker exec -i "$LOCAL_CONTAINER" psql -q -v ON_ERROR_STOP=1 "$PSQL_TARGET" \
            || { docker compose start backend syslog; fail copy 'Daten konnten nicht übernommen werden - alte Datenbank läuft weiter.'; }
        step copy ok
    else
        step schema running
        docker exec -i "$LOCAL_CONTAINER" psql -q "$PSQL_TARGET" -c 'SELECT 1 FROM users LIMIT 1' >/dev/null 2>&1 \
            || docker exec -i "$LOCAL_CONTAINER" psql -q -v ON_ERROR_STOP=1 "$PSQL_TARGET" < server/db/init.sql \
            || { docker compose start backend syslog; fail schema 'Grundschema konnte nicht angelegt werden.'; }
        step schema ok
    fi
    sed -i -e '/^DATABASE_URL=/d' -e '/^DB_SSLMODE=/d' .env
    # Die Adresse enthaelt weder ' noch $ (prueft hostd) - wortwoertlich in die .env.
    printf "DATABASE_URL='%s'\nDB_SSLMODE=%s\n" "$TARGET_URL" "$SSLMODE" >> .env
    CF="$(env_get COMPOSE_FILE)"; CF="${CF:-docker-compose.yml}"
    case ":$CF:" in
        *":$EXTERNAL_COMPOSE:"*) ;;
        *) CF="$CF:$EXTERNAL_COMPOSE" ;;
    esac
    sed -i '/^COMPOSE_FILE=/d' .env; echo "COMPOSE_FILE=$CF" >> .env
    step env ok
    docker compose up -d --remove-orphans || fail start 'Neustart fehlgeschlagen - .env-Sicherung liegt daneben.'
    docker stop "$LOCAL_CONTAINER" >/dev/null 2>&1
    step start ok
else
    sed -i -e '/^DATABASE_URL=/d' -e '/^DB_SSLMODE=/d' .env
    CF="$(env_get COMPOSE_FILE)"
    CF="$(printf '%s' "$CF" | sed -e "s#:$EXTERNAL_COMPOSE##g" -e "s#$EXTERNAL_COMPOSE:##g" -e "s#^$EXTERNAL_COMPOSE\$##")"
    sed -i '/^COMPOSE_FILE=/d' .env
    [ -n "$CF" ] && echo "COMPOSE_FILE=$CF" >> .env
    step env ok
    docker compose up -d --remove-orphans || fail start 'Neustart fehlgeschlagen - .env-Sicherung liegt daneben.'
    step start ok
fi
step "done" ok
