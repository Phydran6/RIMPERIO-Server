#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/cluster/pg-entry.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.12.14.00.00
# Beschreibung: Startschranke fuer PostgreSQL im Cluster (Schutz vor Split-Brain).
#
#   Laeuft im Container ext-postgres VOR dem normalen docker-entrypoint.sh. Er
#   startet PostgreSQL erst, wenn das Cluster-Werkzeug auf dem Host gesagt hat,
#   in welcher Rolle:
#
#     /run/rimperio-cluster/pg-role   primary | standby | fenced | rebuild
#
#   primary   PostgreSQL startet normal (standby.signal wird entfernt).
#   standby   PostgreSQL startet als Hot Standby und folgt dem Partner ueber den
#             SSH-Tunnel (cluster-peer:5432). Verbindungsdaten werden hier
#             frisch geschrieben - das Passwort kommt aus einer Datei, die nur
#             root lesen kann, nie von der Kommandozeile.
#   fenced    "Abgeschottet": PostgreSQL startet NICHT. So steht es nach jedem
#   rebuild   Neustart des Hosts, bis klar ist, wer Primary ist - ein Knoten,
#             der nach einem Ausfall zurueckkommt, darf nicht blind als zweiter
#             Primary hochfahren (Split-Brain). Bei rebuild baut das
#             Werkzeug gerade die Daten neu auf (pg_rewind/pg_basebackup).
#
#   Fehlt die Datei, gilt fenced.
# ---------------------------------------------------------------------------
set -u

ROLE_FILE="/run/rimperio-cluster/pg-role"
SECRET_DIR="/run/rimperio-cluster-pg"
PGDATA="${PGDATA:-/var/lib/postgresql/data}"
CONF_BEGIN="# >>> rimperio-cluster (wird beim Start neu geschrieben)"
CONF_END="# <<< rimperio-cluster"

say() { echo "[rimperio-cluster] $*" >&2; }

current_role() {
    local r=""
    [ -r "$ROLE_FILE" ] && r="$(tr -d '[:space:]' < "$ROLE_FILE" 2>/dev/null)"
    case "$r" in
        primary|standby|fenced|rebuild) echo "$r" ;;
        *) echo "fenced" ;;
    esac
}

# Warten, bis eine startfaehige Rolle feststeht. Nur einmal je Zustand melden,
# sonst laeuft das Containerprotokoll voll.
role=""
last=""
while :; do
    role="$(current_role)"
    if [ "$role" = "primary" ] || [ "$role" = "standby" ]; then
        # Standby braucht Daten - die legt pg_basebackup an, nie initdb.
        if [ "$role" = "standby" ] && [ ! -s "$PGDATA/PG_VERSION" ]; then
            [ "$last" != "standby-empty" ] && say "Rolle standby, aber noch keine Daten - warte auf den Abgleich vom Partner."
            last="standby-empty"
            sleep 2
            continue
        fi
        break
    fi
    [ "$last" != "$role" ] && say "Rolle '$role' - PostgreSQL wartet auf die Freigabe durch das Cluster (rimperio-cluster status)."
    last="$role"
    sleep 2
done

say "Starte PostgreSQL als $role."

if [ -s "$PGDATA/PG_VERSION" ]; then
    auto="$PGDATA/postgresql.auto.conf"
    # Eigenen Abschnitt immer zuerst entfernen: Werte von gestern gelten nicht.
    if [ -f "$auto" ]; then
        awk -v b="$CONF_BEGIN" -v e="$CONF_END" '
            $0 == b {skip=1; next}
            $0 == e {skip=0; next}
            !skip {print}' "$auto" > "$auto.rimperio.tmp" && cat "$auto.rimperio.tmp" > "$auto"
        rm -f "$auto.rimperio.tmp"
    fi
    if [ "$role" = "primary" ]; then
        rm -f "$PGDATA/standby.signal" "$PGDATA/recovery.signal"
    else
        pw="$(tr -d '[:space:]' < "$SECRET_DIR/repl_password" 2>/dev/null || true)"
        node="$(tr -cd 'a-z0-9_' < "$SECRET_DIR/node_name" 2>/dev/null || true)"
        slot="$(tr -cd 'a-z0-9_' < "$SECRET_DIR/slot_name" 2>/dev/null || true)"
        if ! printf '%s' "$pw" | grep -Eq '^[A-Za-z0-9]{20,}$'; then
            say "Replikationspasswort fehlt oder ist zu kurz ($SECRET_DIR/repl_password) - Standby kann nicht starten."
            sleep 30
            exit 1
        fi
        {
            echo "$CONF_BEGIN"
            echo "primary_conninfo = 'host=cluster-peer port=5432 user=rimperio_repl password=$pw application_name=${node:-rimperio_node} connect_timeout=5 keepalives=1 keepalives_idle=10 keepalives_interval=5 keepalives_count=3'"
            [ -n "$slot" ] && echo "primary_slot_name = '$slot'"
            echo "recovery_target_timeline = 'latest'"
            echo "$CONF_END"
        } >> "$auto"
        touch "$PGDATA/standby.signal"
        chown postgres:postgres "$auto" "$PGDATA/standby.signal" 2>/dev/null || true
        chmod 600 "$auto" 2>/dev/null || true
        unset pw
    fi
fi

exec docker-entrypoint.sh "$@"
