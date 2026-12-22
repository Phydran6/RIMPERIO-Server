#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/dbserver/rimperio-db.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.22.30.00
# Beschreibung: Zentraler Datenbankserver auf einer eigenen Ubuntu-VM: jede
#               Datenbank in einem eigenen PostgreSQL-Container (mit pgvector),
#               eigener Port, eigener DNS-Name, nur per TLS erreichbar.
#               Ein Skript für beides - Einrichten der VM und Verwalten. Die
#               Oberfläche von RIMPERIO (Geräte → Datenbankserver) ruft über
#               den Agent dieselben Befehle auf.
#
#   sudo bash rimperio-db.sh install --domain db.example.com
#
#   rimperio-db create wiki [--allow 192.0.2.10/32,198.51.100.0/24] [--port 5440]
#   rimperio-db list | credentials wiki | rotate wiki | allow wiki <Netze>
#   rimperio-db start|stop|restart wiki
#   rimperio-db backup wiki|--all | backups wiki | restore wiki <Datei> --confirm wiki
#   rimperio-db delete wiki --confirm wiki
#
# Alles liegt unter /opt/docker/rimperio-db/<name>/. Doku: docs/dbserver/README.md
# ---------------------------------------------------------------------------
set -euo pipefail
umask 077

TOOL_VERSION="1"
BASE="${RIMPERIO_DB_BASE:-/opt/docker/rimperio-db}"
CONF="$BASE/dbserver.conf"
CA_DIR="$BASE/ca"
BIN="/usr/local/sbin/rimperio-db"
IMAGE="${RIMPERIO_DB_IMAGE:-pgvector/pgvector:pg17}"
# postgres im Image (Debian-Variante) hat fest die UID/GID 999.
PG_UID=999
PRIVATE_NETS="10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
CERT_DAYS=397
RENEW_DAYS=30
DRY=0
JSON=0

log()  { echo "[$(date '+%H:%M:%S')] $*" >&2; }
warn() { echo "[$(date '+%H:%M:%S')] WARNUNG: $*" >&2; }
die()  { echo "@@FAIL=$*"; echo "FEHLER: $*" >&2; exit 1; }
run()  { if [ "$DRY" = 1 ]; then echo "[Probelauf] $*" >&2; else "$@"; fi; }

need_root() { [ "$(id -u)" -eq 0 ] || die "Bitte als root ausführen (sudo)."; }
need_setup() {
    [ -r "$CONF" ] || die "Der Datenbankserver ist noch nicht eingerichtet (rimperio-db install)."
    # shellcheck disable=SC1090
    . "$CONF"
}
# Nur eine Änderung zur selben Zeit (Oberfläche, Konsole, Nachtlauf).
lock() { exec 9>"$BASE/.lock"; flock -w 300 9 || die "Ein anderer Vorgang läuft noch."; }

# --- Prüfungen ---------------------------------------------------------------
check_name() {
    [[ "${1:-}" =~ ^[a-z]([a-z0-9-]{0,28}[a-z0-9])?$ ]] \
        || die "Ungültiger Name: Kleinbuchstaben, Ziffern und Bindestrich, höchstens 30 Zeichen, am Anfang ein Buchstabe."
    case "$1" in
        postgres|template0|template1|public|none|ca|backups|removed|rimperio-*|pg-*) die "Der Name „$1“ ist reserviert." ;;
    esac
}
need_db() { check_name "$1"; [ -f "$BASE/$1/meta.json" ] || die "Die Datenbank „$1“ gibt es nicht."; }

# Netze prüfen und vereinheitlichen (IPv4; einzelne Adresse = /32).
check_nets() {
    python3 -I - "$1" <<'PY' || die "Ungültige Netzangabe: $1 (Beispiel: 192.0.2.10/32,198.51.100.0/24; nur IPv4)"
import ipaddress, sys
nets = [n.strip() for n in sys.argv[1].split(",") if n.strip()]
if not nets:
    sys.exit(1)
try:
    print(",".join(str(ipaddress.IPv4Network(n, strict=False)) for n in nets))
except ValueError:
    sys.exit(1)
PY
}

meta() { jq -r --arg k "$2" '.[$k] // ""' "$BASE/$1/meta.json"; }
meta_set() { # <name> <schlüssel> <wert>
    local f="$BASE/$1/meta.json"
    jq --arg k "$2" --arg v "$3" '.[$k] = $v' "$f" > "$f.new" && mv "$f.new" "$f"
}
need_running() {
    [ "$(docker inspect -f '{{.State.Status}}' "db-$1" 2>/dev/null)" = running ] \
        || die "Die Datenbank „$1“ läuft nicht - bitte erst starten: rimperio-db start $1"
}
# Einen Abzug ganz durchlesen. "pg_restore -l" reicht nicht: Das Verzeichnis
# steht am Anfang, ein abgeschnittener Abzug fiele damit nicht auf.
dump_ok() { docker exec -i "db-$1" pg_restore -f /dev/null < "$2" >/dev/null; }
psql_in() { local n="$1"; shift; docker exec -i "db-$n" psql -X -q -v ON_ERROR_STOP=1 -U postgres "$@"; }
dc() { local n="$1"; shift; docker compose -f "$BASE/$n/compose.yml" "$@"; }

# --- Zertifikate -------------------------------------------------------------
make_ca() {
    openssl ecparam -name prime256v1 -genkey -noout -out "$CA_DIR/ca.key"
    openssl req -x509 -new -key "$CA_DIR/ca.key" -sha256 -days 3650 -out "$CA_DIR/ca.crt" \
        -subj "/O=RIMPERIO/CN=RIMPERIO Datenbankserver CA" \
        -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign"
    cp "$CA_DIR/ca.crt" "$CA_DIR/root.crt"
}

# Zwischenzertifikat einer eigenen Root-CA übernehmen. Der Schlüssel der Root
# bleibt, wo er ist - hier kommt nur das Zwischenzertifikat an.
import_ca() { # <zwischenzertifikat> <schlüssel> <root-zertifikat>
    local f
    for f in "$@"; do [ -r "$f" ] || die "Datei nicht lesbar: $f"; done
    [ "$(openssl x509 -in "$1" -noout -pubkey)" = "$(openssl pkey -in "$2" -pubout 2>/dev/null)" ] \
        || die "Zwischenzertifikat und Schlüssel passen nicht zusammen."
    openssl x509 -in "$1" -noout -ext basicConstraints 2>/dev/null | grep -q 'CA:TRUE' \
        || die "Das Zertifikat ist keine Zertifizierungsstelle (CA:TRUE fehlt)."
    openssl verify -CAfile "$3" "$1" >/dev/null 2>&1 || die "Das Zwischenzertifikat stammt nicht von dieser Root."
    cp "$1" "$CA_DIR/ca.crt"; cp "$2" "$CA_DIR/ca.key"; cp "$3" "$CA_DIR/root.crt"
}

issue_cert() { # <name>
    local n="$1" d="$BASE/$1/tls" t
    t="$(mktemp -d)"
    openssl ecparam -name prime256v1 -genkey -noout -out "$t/server.key"
    openssl req -new -key "$t/server.key" -subj "/CN=$n.$DB_DOMAIN" -out "$t/csr"
    printf 'basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:%s.%s,DNS:localhost,IP:%s,IP:127.0.0.1\n' \
        "$n" "$DB_DOMAIN" "$DB_IP" > "$t/ext"
    openssl x509 -req -in "$t/csr" -CA "$CA_DIR/ca.crt" -CAkey "$CA_DIR/ca.key" -set_serial "0x$(openssl rand -hex 16)" \
        -sha256 -days "$CERT_DAYS" -extfile "$t/ext" -out "$t/server.crt" 2>/dev/null \
        || { rm -rf "$t"; die "Zertifikat für $n ließ sich nicht ausstellen."; }
    # Mit Zwischenzertifikat braucht die Gegenseite die ganze Kette.
    cmp -s "$CA_DIR/ca.crt" "$CA_DIR/root.crt" || cat "$CA_DIR/ca.crt" >> "$t/server.crt"
    install -o "$PG_UID" -g "$PG_UID" -m 0600 "$t/server.key" "$d/server.key"
    install -o "$PG_UID" -g "$PG_UID" -m 0644 "$t/server.crt" "$d/server.crt"
    rm -rf "$t"
}

# Wer darf sich anmelden: nur per TLS, nur die eigene Datenbank, nur aus den
# erlaubten Netzen. Der Superuser "postgres" geht nur im Container (Socket).
write_hba() { # <name>
    local n="$1" f="$BASE/$1/tls/pg_hba.conf" role net
    role="$(meta "$n" user)"
    {
        echo "# Angelegt von rimperio-db - ändern mit: rimperio-db allow $n <Netze>"
        echo "local all all trust"
        for net in $(meta "$n" allow | tr ',' ' '); do
            echo "hostssl \"$role\" \"$role\" $net scram-sha-256"
        done
        echo "host all all all reject"
    } > "$f.new"
    chown "$PG_UID:$PG_UID" "$f.new"; chmod 0600 "$f.new"; mv "$f.new" "$f"
}

write_compose() { # <name>
    local n="$1" d="$BASE/$1"
    cat > "$d/compose.yml" <<YML
# Angelegt von rimperio-db. Datenbank "$n", Port $(meta "$n" port).
name: db-$n
services:
  db:
    image: $(meta "$n" image)
    container_name: db-$n
    restart: unless-stopped
    command:
      - postgres
      - -c
      - listen_addresses=*
      - -c
      - ssl=on
      - -c
      - ssl_cert_file=/tls/server.crt
      - -c
      - ssl_key_file=/tls/server.key
      - -c
      - ssl_min_protocol_version=TLSv1.2
      - -c
      - password_encryption=scram-sha-256
      - -c
      - hba_file=/tls/pg_hba.conf
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/superuser
    # Nur IPv4: Über IPv6 sähe PostgreSQL statt des Absenders die Adresse des
    # Docker-Proxys - die Liste der erlaubten Netze griffe dann nicht.
    ports:
      - "0.0.0.0:$(meta "$n" port):5432"
    volumes:
      - $d/data:/var/lib/postgresql/data
      - $d/tls:/tls:ro
      - $d/secret/superuser:/run/secrets/superuser:ro
    shm_size: 256m
    security_opt:
      - no-new-privileges:true
    healthcheck:
      # Über den Socket (sonst stünde jede Prüfung als Ablehnung im Log). Beim
      # ersten Start läuft kurz ein Hilfsserver - erst als PID 1 zählt es.
      test: ["CMD-SHELL", "[ \"\$\$(cat /proc/1/comm)\" = postgres ] && pg_isready -q -U postgres"]
      interval: 5s
      timeout: 5s
      retries: 12
      start_period: 60s
    logging:
      driver: json-file
      options:
        max-size: 10m
        max-file: "3"
YML
}

wait_ready() { # <name>
    for _ in $(seq 1 60); do
        [ "$(docker inspect -f '{{.State.Health.Status}}' "db-$1" 2>/dev/null)" = healthy ] && return 0
        sleep 2
    done
    docker logs --tail 20 "db-$1" >&2 2>&1 || true
    return 1
}

used_ports() { local m; for m in "$BASE"/*/meta.json; do [ ! -f "$m" ] || jq -r '.port' "$m"; done; }
port_free() { ! grep -qx "$1" <<<"$(used_ports)" && [ -z "$(ss -Htln "sport = :$1")" ]; }
free_port() {
    local p
    for p in $(seq 5432 5999); do
        if port_free "$p"; then echo "$p"; return 0; fi
    done
    return 1
}

set_password() { # <name>
    local n="$1" pw
    pw="$(openssl rand -hex 24)"
    # Erst in der Datenbank, dann in der Datei - über stdin, nie als Argument.
    printf 'ALTER ROLE "%s" PASSWORD %s;\n' "$(meta "$n" user)" "'$pw'" | psql_in "$n" -d postgres
    printf '%s' "$pw" > "$BASE/$n/secret/password"
}

# --- Befehle -----------------------------------------------------------------
cmd_create() {
    local n="${1:-}" allow="$PRIVATE_NETS" port="" desc="" d role
    check_name "$n"; shift
    while [ $# -gt 0 ]; do
        case "$1" in
            --allow) allow="${2:?}"; shift 2 ;;
            --port) port="${2:?}"; shift 2 ;;
            --description) desc="${2:-}"; shift 2 ;;
            *) die "Unbekannte Angabe: $1" ;;
        esac
    done
    allow="$(check_nets "$allow")" || { echo "$allow"; exit 1; }
    lock
    d="$BASE/$n"
    [ ! -e "$d" ] || die "Die Datenbank „$n“ gibt es schon."
    ! docker inspect "db-$n" >/dev/null 2>&1 || die "Ein Container „db-$n“ existiert bereits."
    if [ -n "$port" ]; then
        [[ "$port" =~ ^[0-9]{4,5}$ ]] && [ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || die "Port: 1024 bis 65535."
        port_free "$port" || die "Port $port ist schon belegt."
    else
        port="$(free_port)" || die "Kein freier Port zwischen 5432 und 5999."
    fi
    role="${n//-/_}"
    if [ "$DRY" = 1 ]; then
        log "Probelauf: $n → $n.$DB_DOMAIN:$port, Benutzer $role, erlaubt $allow"; return 0
    fi
    log "Lege „$n“ an ($n.$DB_DOMAIN:$port) …"
    CREATING="$n"; trap undo_create EXIT
    mkdir -p "$d/data" "$d/tls" "$d/secret" "$BASE/backups/$n"
    chmod 0711 "$d"; chown "$PG_UID:$PG_UID" "$d/data" "$d/tls"; chmod 0700 "$d/data" "$d/tls" "$d/secret"
    openssl rand -hex 24 | tr -d '\n' > "$d/secret/superuser"
    chown "$PG_UID:$PG_UID" "$d/secret/superuser"; chmod 0400 "$d/secret/superuser"
    jq -n --arg name "$n" --arg host "$n.$DB_DOMAIN" --arg port "$port" --arg user "$role" --arg allow "$allow" \
        --arg description "$desc" --arg image "$IMAGE" --arg created "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
        '$ARGS.named' > "$d/meta.json"
    issue_cert "$n"; write_hba "$n"; write_compose "$n"
    dc "$n" up -d --quiet-pull >&2 || die "Der Container für „$n“ startet nicht (siehe oben)."
    wait_ready "$n" || die "Die Datenbank „$n“ wurde nicht bereit."
    psql_in "$n" -d postgres <<SQL
CREATE ROLE "$role" LOGIN;
CREATE DATABASE "$role" OWNER "$role";
REVOKE ALL ON DATABASE "$role" FROM PUBLIC;
SQL
    psql_in "$n" -d "$role" -c 'CREATE EXTENSION IF NOT EXISTS vector'
    set_password "$n"
    CREATING=""; trap - EXIT
    log "Fertig. Zugang anzeigen: rimperio-db credentials $n"
    [ "$JSON" = 1 ] && db_json "$n"
    return 0
}
undo_create() {
    [ -n "${CREATING:-}" ] || return 0
    warn "Anlegen von „$CREATING“ abgebrochen - räume auf."
    [ ! -f "$BASE/$CREATING/compose.yml" ] || dc "$CREATING" down >/dev/null 2>&1 || true
    rm -rf "${BASE:?}/$CREATING"
}

db_json() { # <name>
    local n="$1" d="$BASE/$1" state health size="" last="" until=""
    state="$(docker inspect -f '{{.State.Status}}' "db-$n" 2>/dev/null || echo fehlt)"
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "db-$n" 2>/dev/null || true)"
    if [ "$state" = running ]; then
        size="$(psql_in "$n" -d postgres -Atc "SELECT pg_database_size('$(meta "$n" user)')" 2>/dev/null || true)"
    fi
    last="$(find "$BASE/backups/$n" -name '*.dump' -printf '%T@\n' 2>/dev/null | sort -n | tail -1 | cut -d. -f1 || true)"
    until="$(openssl x509 -in "$d/tls/server.crt" -noout -enddate 2>/dev/null | cut -d= -f2 || true)"
    [ -z "$until" ] || until="$(date -u -d "$until" +%Y-%m-%dT%H:%M:%SZ)"
    [ -z "$last" ] || last="$(date -u -d "@$last" +%Y-%m-%dT%H:%M:%SZ)"
    jq -c --arg state "$state" --arg health "$health" --arg size "$size" --arg last_backup "$last" --arg cert_until "$until" \
        '. + {state: $state, health: $health, size: ($size | tonumber? // null), last_backup: $last_backup, cert_until: $cert_until}
         | .port = (.port | tonumber)' "$d/meta.json"
}

cmd_list() {
    local m n all="" free
    for m in "$BASE"/*/meta.json; do
        [ -f "$m" ] || continue
        n="$(basename "$(dirname "$m")")"
        all+="$(db_json "$n")"$'\n'
    done
    if [ "$JSON" = 1 ]; then
        free="$(df -B1 --output=avail "$BASE" | tail -1 | tr -d ' ')"
        printf '%s' "$all" | jq -cs --arg domain "$DB_DOMAIN" --arg ip "$DB_IP" --arg v "$TOOL_VERSION" --arg free "$free" \
            '{version: $v, domain: $domain, ip: $ip, disk_free: ($free | tonumber), databases: .}'
        return 0
    fi
    [ -n "$all" ] || { echo "Noch keine Datenbank. Anlegen: rimperio-db create <name>"; return 0; }
    { printf 'NAME\tADRESSE\tZUSTAND\tLETZTE SICHERUNG\n'
      printf '%s' "$all" | jq -r '[.name, "\(.host):\(.port)", (if .health == "" then .state else .health end), (if .last_backup == "" then "-" else .last_backup end)] | @tsv'
    } | column -t -s $'\t'
}

# Zugang anzeigen. --seal <Schlüssel>: das Passwort geht nur mit dem
# öffentlichen RSA-Schlüssel des Aufrufers verschlüsselt raus (RSA-OAEP).
# RIMPERIO nutzt das - die Ausgabe eines Auftrags steht dort in der Datenbank.
cmd_credentials() {
    local n="${1:-}" seal="" pw t sealed host port user
    need_db "$n"; shift
    [ "${1:-}" = --seal ] && seal="${2:?}"
    pw="$(cat "$BASE/$n/secret/password")"
    host="$(meta "$n" host)"; port="$(meta "$n" port)"; user="$(meta "$n" user)"
    if [ -n "$seal" ]; then
        t="$(mktemp -d)"
        base64 -d <<<"$seal" > "$t/pub" 2>/dev/null || true
        sealed="$(printf '%s' "$pw" | openssl pkeyutl -encrypt -pubin -inkey "$t/pub" -pkeyopt rsa_padding_mode:oaep \
            -pkeyopt rsa_oaep_md:sha256 2>/dev/null | base64 -w0)" || sealed=""
        rm -rf "$t"
        [ -n "$sealed" ] || die "Der Schlüssel zum Verpacken des Passworts ist ungültig."
        jq -cn --arg host "$host" --arg port "$port" --arg user "$user" --arg sealed "$sealed" --rawfile ca "$CA_DIR/root.crt" \
            '{host: $host, port: ($port | tonumber), user: $user, database: $user, password_sealed: $sealed, ca: $ca}'
        return 0
    fi
    cat <<TXT
Host:       $host
Port:       $port
Datenbank:  $user
Benutzer:   $user
Passwort:   $pw
CA-Datei:   $CA_DIR/root.crt  (auf die Gegenseite kopieren)

postgresql://$user:$pw@$host:$port/$user?sslmode=verify-full&sslrootcert=/pfad/zu/root.crt
TXT
}

cmd_rotate() { need_db "${1:-}"; lock; need_running "$1"; set_password "$1"; log "Neues Passwort für „$1“ gesetzt - das alte gilt nicht mehr."; }

cmd_allow() {
    local n="${1:-}" nets
    need_db "$n"
    nets="$(check_nets "${2:-}")" || { echo "$nets"; exit 1; }
    lock
    meta_set "$n" allow "$nets"; write_hba "$n"
    # Angehalten: gilt ab dem nächsten Start.
    if [ "$(docker inspect -f '{{.State.Status}}' "db-$n" 2>/dev/null)" = running ]; then
        psql_in "$n" -d postgres -Atc 'SELECT pg_reload_conf()' >/dev/null || die "Gespeichert, aber PostgreSQL hat die Liste nicht neu geladen."
    fi
    log "„$n“ ist jetzt erreichbar aus: $nets"
}

cmd_power() { # <start|stop|restart> <name>
    need_db "${2:-}"; lock
    dc "$2" "$1" >&2
    [ "$1" = stop ] || wait_ready "$2" || die "Die Datenbank „$2“ wurde nicht bereit."
}

backup_one() { # <name> [zusatz]
    local n="$1" dir="$BASE/backups/$1" f
    mkdir -p "$dir"
    f="$dir/$n-$(date +%Y%m%d-%H%M%S)${2:-}.dump"
    if ! docker exec "db-$n" pg_dump -U postgres -Fc -d "$(meta "$n" user)" > "$f.part"; then
        rm -f "$f.part"; return 1
    fi
    # Lesbar? Ein abgeschnittener Abzug fällt hier auf, nicht erst im Ernstfall.
    if ! dump_ok "$n" "$f.part"; then
        rm -f "$f.part"; return 1
    fi
    mv "$f.part" "$f"
    # Der Agent soll die Abzüge für einen Backup-Auftrag lesen können.
    if getent group "${AGENT_USER:-rimperio}" >/dev/null; then
        chgrp "${AGENT_USER:-rimperio}" "$BASE/backups" "$dir" "$f"; chmod 0750 "$BASE/backups" "$dir"; chmod 0640 "$f"
    fi
    LAST_BACKUP="$f"
    log "Sicherung: $f ($(du -h "$f" | cut -f1))"
}

cmd_backup() {
    local n m bad=""
    if [ "${1:-}" != --all ]; then
        need_db "${1:-}"; lock; need_running "$1"; backup_one "$1" || die "Sicherung von „$1“ fehlgeschlagen."
        return 0
    fi
    lock
    for m in "$BASE"/*/meta.json; do
        [ -f "$m" ] || continue
        n="$(basename "$(dirname "$m")")"
        # Bewusst angehaltene Datenbanken überspringen.
        [ "$(docker inspect -f '{{.State.Status}}' "db-$n" 2>/dev/null)" = exited ] && { log "„$n“ ist angehalten - übersprungen."; continue; }
        if backup_one "$n"; then
            # Aufräumen nur nach einer gelungenen Sicherung.
            find "$BASE/backups/$n" -name '*.dump' -mtime "+${KEEP_DAYS:-14}" -delete
        else
            bad+=" $n"
        fi
    done
    [ -z "$bad" ] || die "Sicherung fehlgeschlagen:$bad"
}

cmd_backups() {
    need_db "${1:-}"
    mkdir -p "$BASE/backups/$1"
    if [ "$JSON" = 1 ]; then
        find "$BASE/backups/$1" -name '*.dump' -printf '%f\t%s\t%T@\n' 2>/dev/null | sort -r \
            | jq -cRs 'split("\n") | map(select(. != "") | split("\t") | {file: .[0], size: (.[1] | tonumber), at: (.[2] | tonumber | floor | todate)})'
    else
        find "$BASE/backups/$1" -name '*.dump' -printf '%f\n' 2>/dev/null | sort -r
    fi
}

confirmed() { # <name> <rest…>: --confirm muss den Namen wiederholen
    local n="$1"; shift
    [ "${1:-}" = --confirm ] && [ "${2:-}" = "$n" ] || die "Zur Bestätigung fehlt: --confirm $n"
}

cmd_restore() {
    local n="${1:-}" file="${2:-}" role f
    need_db "$n"
    [[ "$file" =~ ^[a-z0-9-]+\.dump$ ]] || die "Dateiname wie von „rimperio-db backups $n“ angeben."
    f="$BASE/backups/$n/$file"; [ -f "$f" ] || die "Die Sicherung $file gibt es nicht."
    shift 2; confirmed "$n" "$@"
    lock; need_running "$n"
    role="$(meta "$n" user)"
    dump_ok "$n" "$f" || die "Die Sicherung $file ist beschädigt."
    backup_one "$n" -vor-restore || die "Der jetzige Stand ließ sich nicht sichern - nichts geändert."
    # Erst in eine neue Datenbank einspielen, dann tauschen: geht etwas schief,
    # läuft die alte unverändert weiter.
    log "Spiele $file ein …"
    psql_in "$n" -d postgres -c 'SET client_min_messages = warning' -c 'DROP DATABASE IF EXISTS "rimperio_restore"' \
        -c 'DROP DATABASE IF EXISTS "rimperio_old"' -c "CREATE DATABASE \"rimperio_restore\" OWNER \"$role\""
    if ! docker exec -i "db-$n" pg_restore -U postgres --exit-on-error -d rimperio_restore < "$f" >&2; then
        psql_in "$n" -d postgres -c 'DROP DATABASE IF EXISTS "rimperio_restore"'
        die "Einspielen fehlgeschlagen - die Datenbank ist unverändert."
    fi
    if ! psql_in "$n" -d postgres <<SQL
ALTER DATABASE "$role" ALLOW_CONNECTIONS false;
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$role' \g /dev/null
BEGIN;
ALTER DATABASE "$role" RENAME TO "rimperio_old";
ALTER DATABASE "rimperio_restore" RENAME TO "$role";
COMMIT;
SQL
    then
        psql_in "$n" -d postgres -c "ALTER DATABASE \"$role\" ALLOW_CONNECTIONS true" || true
        die "Tauschen fehlgeschlagen - die bisherige Datenbank läuft weiter."
    fi
    psql_in "$n" -d postgres -c "REVOKE ALL ON DATABASE \"$role\" FROM PUBLIC" -c 'DROP DATABASE "rimperio_old"'
    log "„$n“ steht auf dem Stand von $file. Der Stand davor: $(basename "$LAST_BACKUP")"
}

cmd_delete() {
    local n="${1:-}" to
    need_db "$n"; shift; confirmed "$n" "$@"
    lock
    if [ "$(docker inspect -f '{{.State.Status}}' "db-$n" 2>/dev/null)" = running ]; then
        backup_one "$n" -vor-loeschen || die "Letzte Sicherung fehlgeschlagen - nichts gelöscht."
    fi
    dc "$n" down >&2
    # Die Daten bleiben liegen, bis jemand sie von Hand entfernt.
    to="$BASE/removed/$n-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$BASE/removed"; mv "$BASE/$n" "$to"
    log "„$n“ ist weg. Daten und Sicherungen liegen noch unter $to und $BASE/backups/$n"
}

cmd_renew() {
    local m n
    lock
    for m in "$BASE"/*/meta.json; do
        [ -f "$m" ] || continue
        n="$(basename "$(dirname "$m")")"
        [ "${1:-}" != --force ] && openssl x509 -in "$BASE/$n/tls/server.crt" -noout -checkend $((RENEW_DAYS * 86400)) >/dev/null && continue
        issue_cert "$n"
        psql_in "$n" -d postgres -Atc 'SELECT pg_reload_conf()' >/dev/null 2>&1 || true
        log "Zertifikat für „$n“ erneuert."
    done
}

cmd_nightly() {
    local rc=0
    # Getrennt starten: ein Fehler beim einen darf das andere nicht verhindern.
    "$0" backup --all || rc=1
    "$0" renew || rc=1
    return $rc
}

# --- Einrichten --------------------------------------------------------------
install_docker() {
    if docker compose version >/dev/null 2>&1; then log "Docker ist schon da."; return 0; fi
    log "Installiere Docker (get.docker.com) …"
    [ "$DRY" = 1 ] && return 0
    local t; t="$(mktemp)"
    curl -fsSL https://get.docker.com -o "$t"
    sh "$t" >&2; rm -f "$t"
    systemctl enable --now docker
}

cmd_install() {
    local domain="" ip="" keep="" agent="" ca="" key="" root="" self c list=""
    while [ $# -gt 0 ]; do
        case "$1" in
            --domain) domain="${2:?}"; shift 2 ;;
            --ip) ip="${2:?}"; shift 2 ;;
            --keep-days) keep="${2:?}"; shift 2 ;;
            --agent-user) agent="${2:?}"; shift 2 ;;
            --ca-cert) ca="${2:?}"; shift 2 ;;
            --ca-key) key="${2:?}"; shift 2 ;;
            --ca-root) root="${2:?}"; shift 2 ;;
            *) die "Unbekannte Angabe: $1" ;;
        esac
    done
    # shellcheck disable=SC1091
    [ "$(. /etc/os-release; echo "$ID")" = ubuntu ] || warn "Getestet ist nur Ubuntu Server."
    # Ein zweiter Lauf behält, was nicht neu angegeben ist.
    if [ -r "$CONF" ]; then
        # shellcheck disable=SC1090
        . "$CONF"
        if [ -n "$domain" ] && [ "$domain" != "$DB_DOMAIN" ] && compgen -G "$BASE/*/meta.json" >/dev/null; then
            die "Die Domain lässt sich nicht mehr ändern, solange es Datenbanken gibt (sie steht in deren Zertifikaten)."
        fi
        domain="${domain:-$DB_DOMAIN}"; ip="${ip:-$DB_IP}"
        keep="${keep:-${KEEP_DAYS:-}}"; agent="${agent:-${AGENT_USER:-}}"
    fi
    keep="${keep:-14}"; agent="${agent:-rimperio}"
    self="$(readlink -f "$0")"
    grep -q '^TOOL_VERSION=' "$self" 2>/dev/null || die "Bitte erst als Datei speichern, dann: sudo bash rimperio-db.sh install …"
    [[ "$domain" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] || die "Bitte angeben: --domain db.example.com"
    [ -n "$ip" ] || ip="$(ip -4 route get 192.0.2.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)"
    [[ "$ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || die "IPv4-Adresse nicht erkannt - bitte mit --ip angeben."
    [[ "$keep" =~ ^[0-9]{1,4}$ ]] || die "--keep-days: Anzahl Tage."
    [[ "$agent" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] && [ "$agent" != root ] || die "Ungültiges Dienstkonto: $agent"
    if [ -n "$ca$key$root" ]; then
        [ -n "$ca" ] && [ -n "$key" ] && [ -n "$root" ] || die "--ca-cert, --ca-key und --ca-root gehören zusammen."
    fi

    log "Datenbankserver: $domain → $ip"
    run apt-get update -q >&2
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y -q ca-certificates curl jq openssl iproute2 bsdextrautils python3 >&2
    install_docker
    if [ "$DRY" = 1 ]; then log "Probelauf beendet - nichts geändert."; return 0; fi

    # Übergeordnete Ordner normal lesbar, sonst kommt der Agent nicht an die Abzüge.
    (umask 022; mkdir -p "$BASE")
    mkdir -p "$CA_DIR" "$BASE/backups"; chmod 0711 "$BASE"
    if [ -n "$ca" ]; then
        import_ca "$ca" "$key" "$root"; log "Zwischenzertifikat übernommen."
    elif [ ! -s "$CA_DIR/ca.key" ]; then
        make_ca; log "Eigene Zertifizierungsstelle angelegt."
    fi
    printf 'DB_DOMAIN=%s\nDB_IP=%s\nKEEP_DAYS=%s\nAGENT_USER=%s\n' "$domain" "$ip" "$keep" "$agent" > "$CONF"

    [ "$self" = "$BIN" ] || install -m 0755 "$self" "$BIN"

    # Der RIMPERIO-Agent darf genau diese Unterbefehle, nicht "install".
    for c in list create credentials rotate allow start stop restart backup backups restore delete; do
        list+="${list:+, }$BIN $c *, $BIN --json $c, $BIN --json $c *"
    done
    printf '# Angelegt von rimperio-db install.\n%s ALL=(root) NOPASSWD: %s\n' "$agent" "$list" > /etc/sudoers.d/rimperio-db.new
    chmod 0440 /etc/sudoers.d/rimperio-db.new
    if visudo -cf /etc/sudoers.d/rimperio-db.new >/dev/null; then
        mv /etc/sudoers.d/rimperio-db.new /etc/sudoers.d/rimperio-db
    else
        rm -f /etc/sudoers.d/rimperio-db.new; die "sudo-Regel ungültig."
    fi

    cat > /etc/systemd/system/rimperio-db-nightly.service <<UNIT
[Unit]
Description=RIMPERIO Datenbankserver: Sicherung und Zertifikate
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=$BIN nightly
UNIT
    cat > /etc/systemd/system/rimperio-db-nightly.timer <<'UNIT'
[Unit]
Description=RIMPERIO Datenbankserver: jede Nacht

[Timer]
OnCalendar=*-*-* 02:40
RandomizedDelaySec=10m
Persistent=true

[Install]
WantedBy=timers.target
UNIT
    chmod 0644 /etc/systemd/system/rimperio-db-nightly.{service,timer}
    systemctl daemon-reload
    systemctl enable --now rimperio-db-nightly.timer >/dev/null 2>&1

    # Domain oder IP kann sich geändert haben, CA auch: Zertifikate neu.
    "$BIN" renew --force
    cat <<TXT

Fertig. Noch zwei Schritte:
  1. DNS: *.$domain muss auf $ip zeigen (Pi-hole/dnsmasq: address=/$domain/$ip)
  2. Für die Verwaltung im Browser: RIMPERIO-Agent auf dieser VM installieren
     und unter Geräte → Datenbankserver hinzufügen (RIMPERIO ab 0.62)
Erste Datenbank an der Konsole: sudo rimperio-db create test
TXT
}

usage() { sed -n '/^#   sudo bash/,/^# Alles liegt/p' "$0" | sed 's/^# \{0,3\}//'; }

args=(); prev=""
for a in "$@"; do
    # Der Text nach --description ist frei - auch "--json" ist dort nur Text.
    case "$prev$a" in
        --json) JSON=1 ;;
        --dry-run) DRY=1 ;;
        *) args+=("$a") ;;
    esac
    prev=""; [ "$a" != --description ] || prev="="
done
set -- "${args[@]:-help}"
cmd="$1"; shift
case "$cmd" in
    install) need_root; cmd_install "$@" ;;
    create|list|credentials|rotate|allow|backup|backups|restore|delete|renew|nightly)
        need_root; need_setup; "cmd_$cmd" "$@" ;;
    start|stop|restart) need_root; need_setup; cmd_power "$cmd" "$@" ;;
    help|-h|--help) usage ;;
    *) usage; exit 2 ;;
esac
