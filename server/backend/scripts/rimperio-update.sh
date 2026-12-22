#!/bin/bash
# ==============================================================================
#  RIMPERIO - Wartungsskript (Update / Rueckfall)
# ==============================================================================
#
# Autor:        Phydran6
# Version:      2026.12.22.01.00.00
#
# Beschreibung:
#   Aktualisiert eine RIMPERIO-Installation aus dem Git-Repository und faehrt sie
#   im Fehlerfall wieder auf den vorherigen Stand zurueck.
#
#   Das Skript laeuft auf dem HOST, nicht im Container: waehrend des Updates
#   werden alle Container neu gebaut und ersetzt - inklusive des Backends, das
#   den Lauf angestossen hat. Gestartet wird es seit 0.46 vom Host-Helfer
#   rimperio-hostd (Aktion update.start) ueber systemd-run: der legt es aus
#   der Installation nach /var/lib/rimperio-hostd/rimperio-update.sh und
#   startet es als eigene Unit. Nach dem Bauen richtet das Skript den Helfer
#   selbst aus dem neuen Stand ein (agent/hostd/install-from-image.sh).
#
#   Von Hand geht auch, direkt aus der Installation:
#
#     sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh apply
#     sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh rollback
#     sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh refresh
#     sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh status
#
#   refresh: gleicher Code, neue Basis-Images. Die eigenen Container
#   (Backend, Frontend, Syslog) werden mit --pull neu gebaut, damit z. B. ein
#   Sicherheitsfix in nginx:alpine oder python:3.12-slim sofort ankommt - ohne
#   auf ein RIMPERIO-Release zu warten. Unveraenderte Images: nichts passiert.
#   Antwortet die Oberflaeche danach nicht, laufen wieder die alten Images.
#
#   Fortschritt und Ergebnis landen in <dir>/data/update-state.json, das
#   ausfuehrliche Protokoll in <dir>/data/update.log. Die Oberflaeche liest
#   beides aus.
#
# WICHTIG - Datenbestand:
#   Ein Update taucht den Code aus. Die Log-Datenbank liegt in einem Docker-
#   Volume und bleibt dabei normalerweise erhalten. Trotzdem wird vor jedem
#   Update gesichert (Dateien + optional ein Datenbank-Abzug), denn ein
#   Schema-Wechsel oder ein Rueckfall kann Daten kosten.
#
# ==============================================================================

# Bewusst kein "set -e": jeder Schritt wird einzeln geprueft, damit im
# Fehlerfall der Rueckfall noch laufen kann.
set -uo pipefail

# ==============================================================================
# Vorgaben und Parameter
# ==============================================================================

ACTION="${1:-status}"
[[ $# -gt 0 ]] && shift

DIR="/opt/rimperio"
REPO="https://github.com/Phydran6/RIMPERIO-Server.git"
BRANCH="main"
# Welcher Stand geholt wird. Leer = der Zweig aus --branch. Sonst ein Tag, ein
# Release oder ein Commit - damit laesst sich der Server auf einer bestimmten
# Version festhalten, statt immer dem Zweig zu folgen.
REF=""
DB_BACKUP="true"
BACKUP_CHOICE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dir)           DIR="${2:-$DIR}"; shift ;;
        --repo)          REPO="${2:-$REPO}"; shift ;;
        --branch)        BRANCH="${2:-$BRANCH}"; shift ;;
        --ref)           REF="${2:-}"; shift ;;
        --backup)        BACKUP_CHOICE="${2:-}"; shift ;;
        --db-backup)     DB_BACKUP="true" ;;
        --no-db-backup)  DB_BACKUP="false" ;;
        *)               echo "Unbekannter Parameter: $1" ;;
    esac
    shift || true
done

# Ohne eigene Angabe ist der Zweig das Ziel.
TARGET="${REF:-$BRANCH}"

DIR="${DIR%/}"
DATA_DIR="$DIR/data"
STATE_FILE="$DATA_DIR/update-state.json"
LOG_FILE="$DATA_DIR/update.log"
BACKUP_ROOT="${DIR}-backups"

# Wie lange darf ein Schritt dauern?
HEALTH_TIMEOUT="${RIMPERIO_HEALTH_TIMEOUT:-420}"    # Sekunden bis die Oberflaeche antworten muss
DB_DUMP_TIMEOUT="${RIMPERIO_DUMP_TIMEOUT:-3600}"    # Sekunden fuer den Datenbank-Abzug
KEEP_BACKUPS="${RIMPERIO_KEEP_BACKUPS:-5}"          # Anzahl aufbewahrter Sicherungen

STARTED_AT="$(date -Is)"
PROGRESS=0
BACKUP_NAME=""
DB_DUMP_DONE="false"
ROLLED_BACK="false"
VERSION_BEFORE=""
VERSION_AFTER=""
COMMIT_BEFORE=""
COMMIT_AFTER=""

# ==============================================================================
# Hilfsfunktionen
# ==============================================================================

log() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$*"
}

# Anfuehrungszeichen, Backslashes und Zeilenumbrueche fuer JSON entschaerfen.
esc() {
    printf '%s' "${1:-}" | tr '\n\r\t' '   ' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

write_state() {
    local status="$1" step="$2" message="$3"
    mkdir -p "$DATA_DIR" 2>/dev/null
    local tmp="$STATE_FILE.tmp"
    cat > "$tmp" <<EOF
{
  "status": "$(esc "$status")",
  "action": "$(esc "$ACTION")",
  "step": "$(esc "$step")",
  "message": "$(esc "$message")",
  "progress": $PROGRESS,
  "started_at": "$(esc "$STARTED_AT")",
  "updated_at": "$(date -Is)",
  "backup": "$(esc "$BACKUP_NAME")",
  "database_dump": $DB_DUMP_DONE,
  "rolled_back": $ROLLED_BACK,
  "version_before": "$(esc "$VERSION_BEFORE")",
  "version_after": "$(esc "$VERSION_AFTER")",
  "commit_before": "$(esc "$COMMIT_BEFORE")",
  "commit_after": "$(esc "$COMMIT_AFTER")",
  "install_dir": "$(esc "$DIR")",
  "log_file": "$(esc "$LOG_FILE")"
}
EOF
    mv -f "$tmp" "$STATE_FILE" 2>/dev/null || cp -f "$tmp" "$STATE_FILE" 2>/dev/null
    chmod 0644 "$STATE_FILE" 2>/dev/null
}

step() {
    PROGRESS="$1"
    log "== $2"
    write_state "running" "$2" "$3"
}

finish_ok() {
    PROGRESS=100
    log "FERTIG: $1"
    write_state "success" "Abgeschlossen" "$1"
    exit 0
}

finish_fail() {
    log "FEHLER: $1"
    # Auch nach einem Fehlschlag aufraeumen: sonst haeuft jeder gescheiterte
    # Versuch eine weitere Sicherung samt Datenbank-Abzug an - auf derselben
    # Platte, die dann irgendwann vollaeuft. Die neueste (die fuer den
    # Rueckfall) bleibt dabei immer stehen.
    prune_backups || true
    write_state "failed" "Abgebrochen" "$1"
    exit 1
}

compose() {
    ( cd "$DIR" && docker compose "$@" )
}

read_version() {
    if [[ -f "$DIR/VERSION" ]]; then
        head -n1 "$DIR/VERSION" | tr -d '\r\n'
    fi
}

read_commit() {
    git -C "$DIR" rev-parse HEAD 2>/dev/null | tr -d '\r\n'
}

# HTTP-Abfrage mit dem, was auf dem System vorhanden ist.
http_ok() {
    local url="$1"
    if command -v curl >/dev/null 2>&1; then
        curl -fsS -L -k -m 10 -o /dev/null "$url" 2>/dev/null
        return $?
    fi
    if command -v wget >/dev/null 2>&1; then
        wget -q --no-check-certificate --timeout=10 -O /dev/null "$url" 2>/dev/null
        return $?
    fi
    return 2   # kein Werkzeug vorhanden
}

wait_healthy() {
    local deadline=$(( $(date +%s) + HEALTH_TIMEOUT ))
    local probe
    while [[ "$(date +%s)" -lt "$deadline" ]]; do
        http_ok "http://127.0.0.1/api/health"
        probe=$?
        if [[ $probe -eq 0 ]]; then
            log "Oberflaeche antwortet wieder."
            return 0
        fi
        if [[ $probe -eq 2 ]]; then
            # Weder curl noch wget: ersatzweise die Container-Zustaende ansehen.
            if ! compose ps 2>/dev/null | grep -qiE 'exit|restarting'; then
                log "Kein curl/wget vorhanden - pruefe nur die Container-Zustaende."
                return 0
            fi
        fi
        sleep 5
    done
    return 1
}

# ==============================================================================
# Voraussetzungen
# ==============================================================================

preflight() {
    mkdir -p "$DATA_DIR" 2>/dev/null

    if [[ $EUID -ne 0 ]]; then
        finish_fail "Das Wartungsskript braucht Root-Rechte."
    fi
    if [[ ! -d "$DIR" ]]; then
        finish_fail "Installationsverzeichnis $DIR existiert nicht."
    fi
    if [[ ! -f "$DIR/docker-compose.yml" ]]; then
        finish_fail "In $DIR liegt keine docker-compose.yml - falsches Verzeichnis?"
    fi
    if ! command -v docker >/dev/null 2>&1; then
        finish_fail "Docker ist auf diesem Host nicht installiert."
    fi
    if ! docker compose version >/dev/null 2>&1; then
        finish_fail "Docker Compose (Plugin) fehlt - Update nicht moeglich."
    fi
    if ! command -v git >/dev/null 2>&1; then
        finish_fail "git ist nicht installiert - der neue Stand kann nicht geholt werden."
    fi

    # Git meckert sonst ueber "dubious ownership", wenn root ein fremdes Repo anfasst.
    git config --global --add safe.directory "$DIR" >/dev/null 2>&1 || true
}

# ==============================================================================
# Sicherung
# ==============================================================================

create_backup() {
    BACKUP_NAME="$(date +%Y%m%d-%H%M%S)"
    local target="$BACKUP_ROOT/$BACKUP_NAME"

    mkdir -p "$target/files" || finish_fail "Sicherungsverzeichnis $target konnte nicht angelegt werden."

    # Dateien sichern. data/ bleibt aussen vor - das sind Protokolle dieses Skripts.
    if ! cp -a "$DIR/." "$target/files/" 2>>"$LOG_FILE"; then
        finish_fail "Die Dateien konnten nicht gesichert werden (Platz auf der Platte?)."
    fi
    rm -rf "$target/files/data" 2>/dev/null

    if [[ "$DB_BACKUP" == "true" ]]; then
        backup_database "$target"
    else
        log "Datenbank-Abzug abgewaehlt."
    fi

    cat > "$target/backup.json" <<EOF
{
  "created_at": "$(date -Is)",
  "version": "$(esc "$VERSION_BEFORE")",
  "commit": "$(esc "$COMMIT_BEFORE")",
  "branch": "$(esc "$BRANCH")",
  "ref": "$(esc "$TARGET")",
  "database_dump": $DB_DUMP_DONE
}
EOF
    log "Sicherung liegt unter $target"
}

backup_database() {
    local target="$1" services

    # Bei externer Datenbank gibt es keinen postgres-Container - dann kein Abzug.
    # Erst einlesen, dann suchen: mit pipefail kann "compose | grep -q" trotz
    # Treffer scheitern (SIGPIPE) - dann liefe das Update ohne Abzug.
    services="$(compose ps --services 2>/dev/null)"
    if ! grep -qx "postgres" <<< "$services"; then
        log "Kein postgres-Container in diesem Stack (externe Datenbank?) - kein Abzug."
        return 0
    fi

    # Passt der Abzug ueberhaupt noch auf die Platte? Ein Abzug, der die Platte
    # vollschreibt, legt genau die Datenbank lahm, die er sichern soll. Grobe,
    # vorsichtige Rechnung: frei muss mindestens die halbe Datenbankgroesse
    # sein (gzip schrumpft Logs meist auf ein Zehntel) plus 1 GB Reserve.
    local db_bytes free_bytes
    db_bytes="$(compose exec -T postgres sh -c \
        'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT pg_database_size(current_database())"' \
        2>/dev/null | tr -dc '0-9')"
    free_bytes="$(df -PB1 "$(dirname "$target")" 2>/dev/null | awk 'NR==2 {print $4}')"
    if [[ -n "$db_bytes" && -n "$free_bytes" ]] \
        && (( free_bytes < db_bytes / 2 + 1073741824 )); then
        log "WARNUNG: Zu wenig Platz fuer den Datenbank-Abzug (Datenbank $(( db_bytes / 1048576 )) MB," \
            "frei $(( free_bytes / 1048576 )) MB) - Abzug wird uebersprungen, das Update laeuft weiter."
        return 0
    fi

    log "Erstelle Datenbank-Abzug (kann bei vielen Logs dauern)..."
    # --clean --if-exists: der Abzug raeumt beim Einspielen selbst auf und laesst
    # sich damit ueber eine bestehende Datenbank legen.
    if timeout "$DB_DUMP_TIMEOUT" bash -c \
        "cd '$DIR' && docker compose exec -T postgres sh -c 'pg_dump --clean --if-exists -U \"\$POSTGRES_USER\" \"\$POSTGRES_DB\"'" \
        2>>"$LOG_FILE" | gzip > "$target/database.sql.gz"; then
        if [[ -s "$target/database.sql.gz" ]]; then
            DB_DUMP_DONE="true"
            log "Datenbank-Abzug fertig ($(du -sh "$target/database.sql.gz" 2>/dev/null | cut -f1))."
            return 0
        fi
    fi

    rm -f "$target/database.sql.gz" 2>/dev/null
    log "WARNUNG: Datenbank-Abzug fehlgeschlagen - das Update laeuft trotzdem weiter."
    return 0
}

prune_backups() {
    [[ -d "$BACKUP_ROOT" ]] || return 0
    local count
    count="$(ls -1 "$BACKUP_ROOT" 2>/dev/null | wc -l)"
    [[ "$count" -le "$KEEP_BACKUPS" ]] && return 0
    ls -1 "$BACKUP_ROOT" 2>/dev/null | sort | head -n "$(( count - KEEP_BACKUPS ))" | while read -r old; do
        [[ -n "$old" ]] || continue
        log "Entferne alte Sicherung $old"
        rm -rf "${BACKUP_ROOT:?}/$old"
    done
    return 0
}

# ==============================================================================
# Neuen Stand holen
# ==============================================================================

fetch_sources() {
    if [[ -d "$DIR/.git" ]]; then
        log "Hole Stand '$TARGET' per git..."
        # Erst alles holen, was es gibt (Zweige UND Tags) - danach steht der
        # gewuenschte Punkt lokal zur Verfuegung, egal ob Tag, Zweig oder Commit.
        if ! git -C "$DIR" fetch --tags --prune --force origin \
                "+refs/heads/*:refs/remotes/origin/*" >>"$LOG_FILE" 2>&1; then
            log "git fetch fehlgeschlagen - versuche es mit einem frischen Clone."
        else
            # Reihenfolge der Versuche: Tag/Commit direkt, dann der Zweig auf
            # dem Server. So gewinnt ein Tag namens wie ein Zweig nicht zufaellig.
            local resolved=""
            for candidate in "refs/tags/$TARGET" "origin/$TARGET" "$TARGET"; do
                if git -C "$DIR" rev-parse --verify --quiet "${candidate}^{commit}" >/dev/null 2>&1; then
                    resolved="$candidate"
                    break
                fi
            done
            if [[ -z "$resolved" ]]; then
                log "'$TARGET' ist im Repository nicht auffindbar - versuche einen frischen Clone."
            elif git -C "$DIR" reset --hard "$resolved" >>"$LOG_FILE" 2>&1; then
                log "Stand gesetzt auf $resolved ($(git -C "$DIR" rev-parse --short HEAD 2>/dev/null))."
                return 0
            else
                log "git reset fehlgeschlagen - versuche es mit einem frischen Clone."
            fi
        fi
    else
        log "Installation ist kein Git-Repository - hole die Dateien per Clone."
    fi

    local tmp
    tmp="$(mktemp -d /tmp/rimperio-src.XXXXXX)" || return 1
    # --branch nimmt auch ein Tag entgegen; ein Commit dagegen nicht - dafuer
    # der zweite Versuch mit vollem Clone und anschliessendem Auschecken.
    if ! git clone --depth 1 --branch "$TARGET" "$REPO" "$tmp/repo" >>"$LOG_FILE" 2>&1; then
        log "Flacher Clone von '$TARGET' fehlgeschlagen - versuche vollen Clone."
        rm -rf "$tmp/repo"
        if ! git clone "$REPO" "$tmp/repo" >>"$LOG_FILE" 2>&1 \
           || ! git -C "$tmp/repo" checkout --force "$TARGET" >>"$LOG_FILE" 2>&1; then
            rm -rf "$tmp"
            return 1
        fi
    fi
    if [[ ! -f "$tmp/repo/docker-compose.yml" ]]; then
        rm -rf "$tmp"
        log "Im geholten Stand fehlt docker-compose.yml."
        return 1
    fi
    # Ueberkopieren statt loeschen: .env und data/ liegen nicht im Repo und
    # bleiben damit unangetastet.
    cp -a "$tmp/repo/." "$DIR/" >>"$LOG_FILE" 2>&1
    local rc=$?
    rm -rf "$tmp"
    return $rc
}

# Schluessel fuer lokale Geheimnisse ausserhalb des Volumes (seit 0.20, siehe
# RIMPERIO_SECRET_KEY_FILE in docker-compose.yml). Fehlt er, wird er angelegt;
# das Backend schreibt beim Start alles vom alten secret.key auf ihn um. Ein
# vorhandener Schluessel wird nie ersetzt.
ensure_secret_key() {
    local dir="$DIR/secrets" key_file="$DIR/secrets/secret_key"
    [[ -s "$key_file" ]] && return 0
    ( umask 077; mkdir -p "$dir" ) && chmod 700 "$dir" || return 0
    if command -v openssl >/dev/null 2>&1; then
        ( umask 077; openssl rand -base64 48 > "$key_file" )
    else
        ( umask 077; head -c 48 /dev/urandom | base64 > "$key_file" )
    fi
    chmod 600 "$key_file" 2>/dev/null || true
    log "Schlüssel für lokale Geheimnisse angelegt: $key_file (separat sichern!)"
}

rebuild_stack() {
    ensure_secret_key
    log "Baue Container neu..."
    if ! compose build --pull >>"$LOG_FILE" 2>&1; then
        log "Bauen mit --pull fehlgeschlagen - versuche es ohne."
        if ! compose build >>"$LOG_FILE" 2>&1; then
            return 1
        fi
    fi
    install_hostd
    fix_container_perms
    log "Starte Container..."
    if ! compose up -d --remove-orphans >>"$LOG_FILE" 2>&1; then
        return 1
    fi
    return 0
}

# Besitzer der Host-Dateien, die Container lesen, passend zu userns-remap
# (server/deploy/rimperio-userns.sh). Ohne Remapping aendert sich nichts.
fix_container_perms() {
    local helper="$DIR/server/deploy/rimperio-userns.sh"
    [[ -f "$helper" ]] || return 0
    bash "$helper" fix-perms "$DIR" >>"$LOG_FILE" 2>&1 \
        || log "WARNUNG: Besitzer für userns-remap nicht angepasst - siehe $LOG_FILE."
    return 0
}

# Host-Helfer (seit 0.46) aus dem eben gebauten Image auffrischen. Laeuft
# dieses Skript gerade selbst ueber den Helfer, stoert das nicht: es ist eine
# eigene systemd-Unit. Ein Fehler hier bricht das Update nicht ab.
install_hostd() {
    local helper="$DIR/agent/hostd/install-from-image.sh" rc=0
    [[ -f "$helper" ]] || return 0
    log "Richte den Host-Helfer (rimperio-hostd) ein..."
    sh "$helper" "$DIR" >>"$LOG_FILE" 2>&1 || rc=$?
    case "$rc" in
        0) log "Host-Helfer ist aktuell." ;;
        3|4) log "Host-Helfer: für diese Installation nicht eingerichtet (Code $rc)." ;;
        *) log "WARNUNG: Host-Helfer ließ sich nicht einrichten (Code $rc) - siehe $LOG_FILE." ;;
    esac
    return 0
}

# ==============================================================================
# Rueckfall
# ==============================================================================

restore_backup() {
    local name="$1"
    local source="$BACKUP_ROOT/$name"

    [[ -d "$source/files" ]] || { log "Sicherung $name ist unvollstaendig."; return 1; }

    log "Stelle Dateien aus Sicherung $name wieder her..."
    compose down --remove-orphans >>"$LOG_FILE" 2>&1

    if ! cp -a "$source/files/." "$DIR/" >>"$LOG_FILE" 2>&1; then
        log "Dateien konnten nicht zurueckgespielt werden."
        return 1
    fi

    mtls_reset_for_old
    log "Starte Container mit dem alten Stand..."
    if ! compose build >>"$LOG_FILE" 2>&1; then
        log "Bauen des alten Standes fehlgeschlagen."
        return 1
    fi
    sync_db_password
    if ! compose up -d --remove-orphans >>"$LOG_FILE" 2>&1; then
        log "Start des alten Standes fehlgeschlagen."
        return 1
    fi

    if [[ -f "$source/database.sql.gz" ]]; then
        restore_database "$source/database.sql.gz"
    fi
    return 0
}

# Der zurueckgespielte Stand ist aelter als 0.54 und kennt kein mTLS zum
# Host-Helfer? Dann nimmt der Helfer das Token wieder an und legt die Kopie
# fuer das Backend neu an - sonst waere der alte Stand ausgesperrt.
mtls_reset_for_old() {
    local bin=/usr/local/lib/rimperio/rimperio-hostd ver
    [[ -x "$bin" && -f /etc/rimperio-hostd/tls/enforced ]] || return 0
    ver="$(tr -d '[:space:]' < "$DIR/VERSION" 2>/dev/null)"
    [[ "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 0
    [[ "$(printf '%s\n0.54.0\n' "$ver" | sort -V | head -n1)" == "0.54.0" ]] && return 0
    if "$bin" mtls-reset >>"$LOG_FILE" 2>&1; then
        log "Host-Helfer nimmt fuer den alten Stand ($ver) wieder das Token an."
    else
        log "WARNUNG: mtls-reset fehlgeschlagen - siehe $LOG_FILE."
    fi
}

# Die zurueckgespielte .env hat ein Datenbank-Passwort (Stand vor den
# kurzlebigen Konten aus OpenBao)? Dann bekommt die Besitzerrolle genau
# dieses wieder - sonst kaeme der alte Stand nicht an die Datenbank.
# Das Passwort geht ueber stdin, nie ueber die Kommandozeile.
sync_db_password() {
    local pw user
    pw="$(sed -n 's/^DB_PASSWORD=//p' "$DIR/.env" 2>/dev/null | tail -n1)"
    user="$(sed -n 's/^DB_USER=//p' "$DIR/.env" 2>/dev/null | tail -n1)"
    user="${user:-rimperio}"
    [[ -n "$pw" ]] || return 0
    grep -q '^RIMPERIO_DB_SOURCE=openbao' "$DIR/.env" 2>/dev/null && return 0
    [[ "$user" =~ ^[a-z_][a-z0-9_]{0,40}$ ]] || return 0
    compose up -d postgres >>"$LOG_FILE" 2>&1 || true
    local _
    for _ in $(seq 1 30); do
        compose exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1 && break
        sleep 2
    done
    # SQL samt Passwort ueber stdin ('' fuer ein ' im Passwort).
    # shellcheck disable=SC2016 # $POSTGRES_* wertet die Shell im Container aus
    if printf "ALTER ROLE \"%s\" WITH LOGIN PASSWORD '%s';\n" "$user" "${pw//\'/\'\'}" \
        | compose exec -T postgres sh -c 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >>"$LOG_FILE" 2>&1; then
        log "Datenbank-Passwort der Sicherung wieder gesetzt."
    else
        log "WARNUNG: Datenbank-Passwort der Sicherung nicht gesetzt - siehe $LOG_FILE."
    fi
}

# Nach einem gelungenen Update: Datenbank auf kurzlebige Konten aus OpenBao
# (macht nichts, wenn das schon so ist oder nicht geht). Erst hier - vorher
# koennte das Update noch auf die alte .env zurueckrollen.
bao_db_setup() {
    local bin=/usr/local/lib/rimperio/rimperio-hostd
    [[ -x "$bin" ]] || return 0
    "$bin" bao-setup >>"$LOG_FILE" 2>&1 \
        || log "WARNUNG: OpenBao/Datenbank-Konten nicht eingerichtet - siehe $LOG_FILE (RIMPERIO laeuft weiter mit dem Passwort aus der .env)."
    return 0
}

restore_database() {
    local dump="$1"

    log "Warte auf die Datenbank..."
    local deadline=$(( $(date +%s) + 120 ))
    while [[ "$(date +%s)" -lt "$deadline" ]]; do
        if compose exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null 2>&1; then
            break
        fi
        sleep 3
    done

    log "Spiele Datenbank-Abzug ein..."
    if gunzip -c "$dump" | ( cd "$DIR" && docker compose exec -T postgres sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"' ) >>"$LOG_FILE" 2>&1; then
        log "Datenbank zurueckgespielt."
        return 0
    fi
    log "WARNUNG: Der Datenbank-Abzug konnte nicht vollstaendig eingespielt werden."
    return 1
}

newest_backup() {
    ls -1 "$BACKUP_ROOT" 2>/dev/null | sort -r | head -n1
}

# ==============================================================================
# Aktionen
# ==============================================================================

do_apply() {
    preflight
    VERSION_BEFORE="$(read_version)"
    COMMIT_BEFORE="$(read_commit)"

    step 5 "Vorbereitung" "Installation wird geprueft."

    step 15 "Sicherung" "Dateien und - falls gewaehlt - die Datenbank werden gesichert."
    create_backup

    step 40 "Neuer Stand" "Stand '$TARGET' wird von GitHub geholt."
    if ! fetch_sources; then
        step 60 "Rueckfall" "Der neue Stand konnte nicht geholt werden - Rueckfall laeuft."
        ROLLED_BACK="true"
        restore_backup "$BACKUP_NAME"
        finish_fail "Der Stand '$TARGET' konnte nicht von GitHub geholt werden (Netz, Repository, Branch oder Release pruefen). Der alte Stand wurde wiederhergestellt."
    fi

    VERSION_AFTER="$(read_version)"
    COMMIT_AFTER="$(read_commit)"

    step 60 "Container" "Container werden neu gebaut und gestartet."
    if ! rebuild_stack; then
        step 75 "Rueckfall" "Der Neubau ist fehlgeschlagen - Rueckfall laeuft."
        ROLLED_BACK="true"
        if restore_backup "$BACKUP_NAME"; then
            finish_fail "Die neuen Container liessen sich nicht bauen bzw. starten. Der vorherige Stand laeuft wieder. Einzelheiten stehen im Protokoll."
        fi
        finish_fail "Die neuen Container liessen sich nicht bauen und der Rueckfall ist ebenfalls fehlgeschlagen. Bitte das Protokoll ansehen: $LOG_FILE"
    fi

    step 85 "Kontrolle" "Es wird geprueft, ob die Oberflaeche wieder antwortet."
    if ! wait_healthy; then
        step 90 "Rueckfall" "Die Oberflaeche antwortet nicht - Rueckfall laeuft."
        ROLLED_BACK="true"
        if restore_backup "$BACKUP_NAME"; then
            finish_fail "Nach dem Update hat die Oberflaeche nicht geantwortet. Der vorherige Stand laeuft wieder."
        fi
        finish_fail "Nach dem Update hat die Oberflaeche nicht geantwortet und der Rueckfall ist fehlgeschlagen. Bitte das Protokoll ansehen: $LOG_FILE"
    fi

    prune_backups
    bao_db_setup
    finish_ok "Update erfolgreich. Installiert ist jetzt ${VERSION_AFTER:-$COMMIT_AFTER}."
}

do_rollback() {
    preflight
    VERSION_BEFORE="$(read_version)"
    COMMIT_BEFORE="$(read_commit)"

    local name="$BACKUP_CHOICE"
    [[ -n "$name" ]] || name="$(newest_backup)"
    [[ -n "$name" ]] || finish_fail "Es gibt keine Sicherung, auf die zurueckgefallen werden koennte."
    [[ -d "$BACKUP_ROOT/$name" ]] || finish_fail "Die Sicherung '$name' gibt es nicht."

    BACKUP_NAME="$name"
    step 10 "Rueckfall" "Sicherung $name wird wiederhergestellt."

    if ! restore_backup "$name"; then
        finish_fail "Der Rueckfall auf '$name' ist fehlgeschlagen. Bitte das Protokoll ansehen: $LOG_FILE"
    fi

    ROLLED_BACK="true"
    VERSION_AFTER="$(read_version)"
    COMMIT_AFTER="$(read_commit)"

    step 85 "Kontrolle" "Es wird geprueft, ob die Oberflaeche wieder antwortet."
    if ! wait_healthy; then
        finish_fail "Der alte Stand wurde eingespielt, aber die Oberflaeche antwortet nicht. Bitte das Protokoll ansehen: $LOG_FILE"
    fi

    finish_ok "Rueckfall auf ${VERSION_AFTER:-$name} abgeschlossen."
}

# Die selbst gebauten Images laut docker-compose.yml (image: rimperio/...).
own_images() {
    sed -n 's/^[[:space:]]*image:[[:space:]]*\(rimperio\/[^[:space:]]*\)[[:space:]]*$/\1/p' "$DIR/docker-compose.yml"
}

image_id() {
    docker image inspect -f '{{.Id}}' "$1" 2>/dev/null
}

do_refresh() {
    preflight
    VERSION_BEFORE="$(read_version)"; VERSION_AFTER="$VERSION_BEFORE"
    COMMIT_BEFORE="$(read_commit)"; COMMIT_AFTER="$COMMIT_BEFORE"

    local img before="" after=""
    step 10 "Basis-Images" "Die eigenen Container werden mit den neuesten Basis-Images gebaut."
    for img in $(own_images); do
        before+="$img=$(image_id "$img");"
        docker tag "$img" "${img%:*}:previous" >>"$LOG_FILE" 2>&1 || true
    done
    if ! compose build --pull >>"$LOG_FILE" 2>&1; then
        finish_fail "Neubau mit frischen Basis-Images fehlgeschlagen - es laeuft unveraendert der bisherige Stand."
    fi
    for img in $(own_images); do after+="$img=$(image_id "$img");"; done
    if [[ "$before" == "$after" ]]; then
        finish_ok "Basis-Images unveraendert - nichts zu tun."
    fi

    step 60 "Container" "Geaenderte Container werden neu gestartet."
    if compose up -d --remove-orphans >>"$LOG_FILE" 2>&1 && wait_healthy; then
        finish_ok "Eigene Container laufen mit frischen Basis-Images (Sicherheitsupdates von nginx, Python, Debian/Alpine)."
    fi

    step 80 "Rueckfall" "Die Oberflaeche antwortet nicht - die vorherigen Images werden wieder gestartet."
    ROLLED_BACK="true"
    for img in $(own_images); do
        docker tag "${img%:*}:previous" "$img" >>"$LOG_FILE" 2>&1 || true
    done
    compose up -d --remove-orphans >>"$LOG_FILE" 2>&1
    if wait_healthy; then
        finish_fail "Mit den neuen Basis-Images startete RIMPERIO nicht. Die vorherigen Images laufen wieder."
    fi
    finish_fail "Mit den neuen Basis-Images startete RIMPERIO nicht, und der Rueckfall antwortet ebenfalls nicht. Protokoll: $LOG_FILE"
}

do_status() {
    if [[ -f "$STATE_FILE" ]]; then
        cat "$STATE_FILE"
    else
        echo '{"status":"idle","message":"Bisher kein Wartungslauf."}'
    fi
}

# ==============================================================================
# Start
# ==============================================================================

mkdir -p "$DATA_DIR" 2>/dev/null
case "$ACTION" in
    apply)     log "---- Update gestartet (Ziel $TARGET, Verzeichnis $DIR) ----"; do_apply ;;
    rollback)  log "---- Rueckfall gestartet (Verzeichnis $DIR) ----"; do_rollback ;;
    refresh)   log "---- Basis-Images auffrischen (Verzeichnis $DIR) ----"; do_refresh ;;
    status)    do_status ;;
    *)         echo "Aufruf: $0 {apply|rollback|refresh|status} [--dir <pfad>] [--repo <url>] [--branch <name>] [--ref <release|tag|commit>] [--backup <name>] [--no-db-backup]"; exit 2 ;;
esac
