#!/bin/bash
# ==============================================================================
#  RIMPERIO - Wartungsskript (Update / Rueckfall)
# ==============================================================================
#
# Autor:        Phydran6
# Version:      2027.01.01.20.00.00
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
#     sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh verify
#
#   verify: prueft nur, ob der installierte Stand unterschrieben ist.
#
#   Unterschriebene Releases (seit 0.94): Liegt auf dem Host
#   /etc/rimperio-release/allowed_signers (angelegt von rimperio-trust.sh),
#   spielt apply NUR noch Staende ein, zu denen es im Release ein
#   release-manifest.txt mit gueltiger Unterschrift gibt. Der Schluessel dazu
#   liegt nie auf GitHub: Wer das Repository oder das GitHub-Konto uebernimmt,
#   kommt damit nicht auf diesen Server. Aeltere (auch unterschriebene) Staende
#   lehnt apply ab, ausser mit --allow-downgrade. Einzelheiten:
#   docs/security/release-signing.md.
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
# Rueckfall - nie der alte Stand auf der neuen Datenbank:
#   Das Backend baut die Datenbank beim Start um. Ist der neue Stand einmal
#   gestartet, kommt der alte darum nur zusammen mit dem Datenbank-Abzug von
#   vor dem Update zurueck: erst alles anhalten, dann den Abzug einspielen
#   (ganz oder gar nicht), dann erst den alten Stand starten. Fehlt der Abzug
#   oder laesst er sich nicht einspielen, bleibt der neue Stand stehen und der
#   Lauf meldet es. Ist der neue Stand nie gestartet (Holen oder Bauen
#   fehlgeschlagen), bleibt die Datenbank unberuehrt.
#   Getestet mit server/backend/scripts/tests/test-rimperio-update.sh.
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
ALLOW_DOWNGRADE="false"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dir)           DIR="${2:-$DIR}"; shift ;;
        --repo)          REPO="${2:-$REPO}"; shift ;;
        --branch)        BRANCH="${2:-$BRANCH}"; shift ;;
        --ref)           REF="${2:-}"; shift ;;
        --backup)        BACKUP_CHOICE="${2:-}"; shift ;;
        --allow-downgrade) ALLOW_DOWNGRADE="true" ;;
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

# Wem dieser Host glaubt. Bewusst ausserhalb der Installation: Ein Update
# (und damit das Repository) kann diese Dateien nicht aendern.
TRUST_DIR="${RIMPERIO_TRUST_DIR:-/etc/rimperio-release}"
SIGNERS="$TRUST_DIR/allowed_signers"
SIGN_ID="rimperio-release"
# Passkeys fuer Freigaben (rimperio-trust.sh passkey). Geprueft werden sie vom
# installierten Host-Helfer, nie von einem aus dem neuen Stand.
PASSKEYS="$TRUST_DIR/passkeys.json"
HOSTD_BIN="${RIMPERIO_HOSTD_BIN:-/usr/local/lib/rimperio/rimperio-hostd}"
RELEASE_BASE="${RIMPERIO_RELEASE_BASE:-${REPO%.git}/releases/download}"
VERIFY_ERROR=""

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
UP_SINCE=""     # Unix-Zeit, ab der der neue Stand gestartet wurde (leer = noch nie)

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

    # Im Abzug stehen Konten und Logs, unter files/ die .env: nur fuer root.
    { ( umask 077; mkdir -p "$BACKUP_ROOT" ) && chmod 700 "$BACKUP_ROOT"; } \
        || finish_fail "Sicherungsverzeichnis $BACKUP_ROOT konnte nicht angelegt oder geschuetzt werden."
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

# --- Unterschrift -----------------------------------------------------------
# Gilt die Pflicht? Schon die Datei allein schaltet sie ein - ist sie leer oder
# kaputt, passt keine Unterschrift und es wird nichts eingespielt.
signing_enforced() { [[ -e "$SIGNERS" || -e "$PASSKEYS" ]]; }

download() {  # download URL DATEI
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --retry 3 -m 60 -o "$2" "$1" 2>/dev/null
    else
        wget -q --timeout=60 -O "$2" "$1" 2>/dev/null
    fi
}

# Genau ein Wert zu einem Schluessel im Manifest, sonst nichts.
manifest_value() {
    awk -v k="$1" '$1 == k { n++; v = $2 } END { if (n == 1) print v }' "$2"
}

SEMVER_RX='^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z.-]+)?$'

# Ist $1 aelter als $2? Eine Vorabversion ist aelter als dieselbe ohne Zusatz.
version_older() {
    local a="${1%%-*}" b="${2%%-*}"
    [[ "$1" == "$2" ]] && return 1
    if [[ "$a" == "$b" ]]; then
        [[ "$1" == *-* && "$2" != *-* ]] && return 0
        [[ "$1" != *-* ]] && return 1
        [[ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n1)" == "$1" ]]
        return
    fi
    [[ "$(printf '%s\n%s\n' "$a" "$b" | sort -V | head -n1)" == "$a" ]]
}

# verify_release GIT-ORDNER COMMIT - ist genau dieser Commit unterschrieben?
# Das Manifest nennt Version, Commit und Inhalt (tree); alle drei muessen
# passen. Ein verschobenes Tag oder ein ausgetauschtes Manifest faellt so auf.
verify_release() {
    local repo="$1" commit="$2" ver tree tmp rc=1 by="Unterschrift"
    VERIFY_ERROR=""
    ver="$(git -C "$repo" show "$commit:VERSION" 2>/dev/null | head -n1 | tr -d '[:space:]')"
    tree="$(git -C "$repo" rev-parse --verify --quiet "$commit^{tree}")"
    if ! [[ "$ver" =~ $SEMVER_RX ]] || [[ -z "$tree" ]]; then
        VERIFY_ERROR="Der Stand ${commit:0:7} nennt keine lesbare Version."
        return 1
    fi
    tmp="$(mktemp -d)" || { VERIFY_ERROR="Kein Platz fuer die Pruefung."; return 1; }
    # Zuerst die Freigabe mit Passkey (liegt auf diesem Host), sonst die
    # Unterschrift am Release.
    if [[ -e "$PASSKEYS" && -x "$HOSTD_BIN" ]] \
       && "$HOSTD_BIN" release-approval rimperio-server "$ver" > "$tmp/manifest" 2>"$tmp/err"; then
        by="Passkey-Freigabe"
    elif [[ ! -e "$SIGNERS" ]]; then
        VERIFY_ERROR="v$ver ist nicht freigegeben ($(tail -n1 "$tmp/err" 2>/dev/null || true)). In RIMPERIO unter System > Updates mit dem Passkey freigeben."
        [[ -x "$HOSTD_BIN" ]] || VERIFY_ERROR="Der Host-Helfer fehlt ($HOSTD_BIN) - ohne ihn laesst sich die Freigabe nicht pruefen."
    elif ! command -v ssh-keygen >/dev/null 2>&1; then
        VERIFY_ERROR="ssh-keygen fehlt auf diesem Host (Paket openssh-client)."
    elif ! download "$RELEASE_BASE/v$ver/release-manifest.txt" "$tmp/manifest" \
       || ! download "$RELEASE_BASE/v$ver/release-manifest.txt.sig" "$tmp/sig"; then
        VERIFY_ERROR="v$ver ist nicht unterschrieben (release-manifest.txt oder .sig fehlt im Release)."
    elif ! ssh-keygen -Y verify -f "$SIGNERS" -I "$SIGN_ID" -n "$SIGN_ID" -s "$tmp/sig" \
            < "$tmp/manifest" >/dev/null 2>&1; then
        VERIFY_ERROR="Die Unterschrift von v$ver passt zu keinem vertrauten Schluessel. Moeglicherweise hat jemand das Release veraendert."
    fi
    if [[ -n "$VERIFY_ERROR" ]]; then rm -rf "$tmp"; return 1; fi
    if [[ "$(manifest_value rimperio-release "$tmp/manifest")" != "1" \
         || "$(manifest_value product "$tmp/manifest")" != "rimperio-server" \
         || "$(manifest_value version "$tmp/manifest")" != "$ver" \
         || "$(manifest_value commit "$tmp/manifest")" != "$commit" \
         || "$(manifest_value tree "$tmp/manifest")" != "$tree" ]]; then
        VERIFY_ERROR="Das unterschriebene Manifest gehoert zu einem anderen Stand als ${commit:0:7} (v$ver). Moeglicherweise wurde das Tag verschoben."
    # Das gepruefte Manifest bleibt liegen: daraus nimmt das Backend die
    # Pruefsummen fuer die Agent-Updates (rimperio-hostd, install.info).
    elif ! { mkdir -p "$TRUST_DIR/manifests" && chmod 0755 "$TRUST_DIR/manifests" \
             && install -m 0644 "$tmp/manifest" "$TRUST_DIR/manifests/$ver.txt"; }; then
        VERIFY_ERROR="Das Manifest liess sich nicht unter $TRUST_DIR ablegen."
    else
        log "$by von v$ver gueltig (Commit ${commit:0:7})."
        rc=0
    fi
    rm -rf "$tmp"
    return $rc
}

# Aelter als der installierte Stand? Alte Releases sind auch unterschrieben,
# haben aber bekannte Luecken - darum nie von selbst dorthin zurueck.
refuse_downgrade() {  # refuse_downgrade GIT-ORDNER COMMIT
    local ver now
    [[ "$ALLOW_DOWNGRADE" == "true" ]] && return 1
    ver="$(git -C "$1" show "$2:VERSION" 2>/dev/null | head -n1 | tr -d '[:space:]')"
    now="$(read_version)"
    [[ "$now" =~ $SEMVER_RX ]] || return 1
    version_older "$ver" "$now" || return 1
    VERIFY_ERROR="v$ver ist aelter als der installierte Stand v$now. Gewollt? Dann auf dem Server mit --allow-downgrade."
    return 0
}

# resolve_target GIT-ORDNER - welcher Commit soll es werden?
#   0 = steht in RESOLVED, 1 = nicht auffindbar, 3 = nicht erlaubt (VERIFY_ERROR)
RESOLVED=""
resolve_target() {
    local repo="$1" candidate tag
    RESOLVED=""
    if signing_enforced && [[ -z "$REF" ]]; then
        # Ohne Angabe das neueste unterschriebene Release - nie der Zweig.
        while read -r tag; do
            candidate="$(git -C "$repo" rev-parse --verify --quiet "refs/tags/$tag^{commit}")" || continue
            if verify_release "$repo" "$candidate"; then
                refuse_downgrade "$repo" "$candidate" && return 3
                RESOLVED="$candidate"; TARGET="$tag"
                return 0
            fi
            log "Uebergehe $tag: $VERIFY_ERROR"
        done < <(git -C "$repo" tag -l 'v*' | grep -E '^v(0|[1-9][0-9]{0,2})\.[0-9]+\.[0-9]+$' | sort -V -r | head -n 10)
        VERIFY_ERROR="Unter den letzten Releases ist keines gueltig unterschrieben."
        return 3
    fi
    # Reihenfolge der Versuche: Tag/Commit direkt, dann der Zweig auf dem
    # Server. So gewinnt ein Tag namens wie ein Zweig nicht zufaellig.
    for candidate in "refs/tags/$TARGET" "origin/$TARGET" "$TARGET"; do
        RESOLVED="$(git -C "$repo" rev-parse --verify --quiet "${candidate}^{commit}" 2>/dev/null)" && break
        RESOLVED=""
    done
    [[ -n "$RESOLVED" ]] || return 1
    if signing_enforced; then
        verify_release "$repo" "$RESOLVED" || return 3
        refuse_downgrade "$repo" "$RESOLVED" && return 3
    fi
    return 0
}

# 0 = geholt, 1 = fehlgeschlagen, 3 = nicht erlaubt (nichts veraendert)
fetch_sources() {
    if [[ -d "$DIR/.git" ]]; then
        log "Hole Stand '$TARGET' per git..."
        # Erst alles holen, was es gibt (Zweige UND Tags) - danach steht der
        # gewuenschte Punkt lokal zur Verfuegung, egal ob Tag, Zweig oder Commit.
        if ! git -C "$DIR" fetch --tags --prune --force origin \
                "+refs/heads/*:refs/remotes/origin/*" >>"$LOG_FILE" 2>&1; then
            log "git fetch fehlgeschlagen - versuche es mit einem frischen Clone."
        else
            resolve_target "$DIR"
            case $? in
                3) return 3 ;;
                1) log "'$TARGET' ist im Repository nicht auffindbar - versuche einen frischen Clone." ;;
                0)  # Auf den geprueften Commit setzen, nicht auf den Namen.
                    if git -C "$DIR" reset --hard "$RESOLVED" >>"$LOG_FILE" 2>&1; then
                        log "Stand gesetzt auf $TARGET ($(git -C "$DIR" rev-parse --short HEAD 2>/dev/null))."
                        return 0
                    fi
                    log "git reset fehlgeschlagen - versuche es mit einem frischen Clone." ;;
            esac
        fi
    else
        log "Installation ist kein Git-Repository - hole die Dateien per Clone."
    fi

    local tmp rc
    tmp="$(mktemp -d /tmp/rimperio-src.XXXXXX)" || return 1
    # --branch nimmt auch ein Tag entgegen; ein Commit dagegen nicht - dafuer
    # der zweite Versuch mit vollem Clone und anschliessendem Auschecken.
    # Mit Unterschriftspflicht gleich voll: gebraucht werden die Tags.
    if signing_enforced \
       || ! git clone --depth 1 --branch "$TARGET" "$REPO" "$tmp/repo" >>"$LOG_FILE" 2>&1; then
        signing_enforced || log "Flacher Clone von '$TARGET' fehlgeschlagen - versuche vollen Clone."
        rm -rf "$tmp/repo"
        if ! git clone "$REPO" "$tmp/repo" >>"$LOG_FILE" 2>&1; then
            rm -rf "$tmp"
            return 1
        fi
        resolve_target "$tmp/repo"; rc=$?
        if [[ $rc -ne 0 ]] || ! git -C "$tmp/repo" checkout --force "$RESOLVED" >>"$LOG_FILE" 2>&1; then
            rm -rf "$tmp"
            [[ $rc -eq 3 ]] && return 3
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
    rc=$?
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

# Reste vom Bauen loeschen: Build-Cache (aelter als $1, leer = ganz) und
# Images ohne Namen. Ohne das waechst Docker mit jedem Update um einige GB.
# Volumes, Container und benannte Images bleiben (dafuer: remove_old_images).
docker_cleanup() {
    local age="${1:-}"
    docker builder prune -af ${age:+--filter "until=$age"} >>"$LOG_FILE" 2>&1 \
        || log "WARNUNG: Build-Cache liess sich nicht aufraeumen."
    docker image prune -f >>"$LOG_FILE" 2>&1 || true
    return 0
}

# Nach einem geglueckten Update: alte Staende der Images loeschen, die RIMPERIO
# selbst benutzt (rimperio/backend:previous, postgres:16-alpine neben 17 ...).
# Fremde Images bleiben. Ohne -f lehnt Docker ab, was ein Container noch braucht.
remove_old_images() {
    local used repo img
    used="$(compose config --images 2>/dev/null)"
    [[ -n "$used" ]] || return 0
    while read -r repo; do
        while read -r img; do
            [[ "$img" == *"<none>"* ]] && continue
            grep -qxF -- "$img" <<<"$used" && continue
            if docker image rm "$img" >>"$LOG_FILE" 2>&1; then
                log "Altes Image geloescht: $img"
            fi
        done < <(docker image ls --format '{{.Repository}}:{{.Tag}}' "$repo" 2>/dev/null)
    done < <(sed -E 's/@.*$//; s/:[^:\/]*$//' <<<"$used" | sort -u)
    return 0
}

# Wenig Platz? Dann vor dem Bauen aufraeumen, sonst bricht es mittendrin ab.
make_room() {
    local root free_kb
    root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)"
    free_kb="$(df -Pk "${root:-/}" 2>/dev/null | awk 'NR==2 {print $4}')"
    if [[ "$free_kb" =~ ^[0-9]+$ ]] && (( free_kb < 8 * 1024 * 1024 )); then
        log "Nur noch $(( free_kb / 1024 )) MB frei - alter Build-Cache wird vorher geloescht."
        docker_cleanup
    fi
    return 0
}

rebuild_stack() {
    ensure_secret_key
    make_room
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
    UP_SINCE="$(date +%s)"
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

# Lief das Backend des neuen Standes schon? Dann kann es die Datenbank umgebaut
# haben. Im Zweifel: ja.
new_backend_ran() {
    local id started
    [[ -n "$UP_SINCE" ]] || return 1
    id="$(compose ps -a -q backend 2>/dev/null)" || return 0
    # Der alte Container ist weg, der neue noch nicht angelegt.
    [[ -n "$id" ]] || return 1
    started="$(docker inspect -f '{{.State.StartedAt}}' "${id%%$'\n'*}" 2>/dev/null)" || return 0
    [[ "$started" == 0001-* ]] && return 1
    started="$(date -d "$started" +%s 2>/dev/null)" || return 0
    [[ "$started" -ge "$UP_SINCE" ]]
}

# Im Cluster: dieser Knoten ist nur Standby. Seine Datenbank ist eine Kopie, die
# sich nicht zurueckspielen laesst - und auf der gemeinsamen arbeitet der
# Partner ohnehin noch mit dem bisherigen Stand weiter.
db_is_standby() {
    # shellcheck disable=SC2016 # wertet die Shell im Container aus
    [[ "$(compose exec -T postgres sh -c \
        'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT pg_is_in_recovery()"' \
        2>/dev/null </dev/null | tr -d '[:space:]')" == "t" ]]
}

# restore_backup NAME yes|no - "yes" spielt auch den Datenbank-Abzug ein.
#   0  der alte Stand ist gestartet
#   1  fehlgeschlagen, der alte Stand laeuft nicht
#   2  Datenbank nicht zurueckgespielt: nichts veraendert, der bisherige Stand
#      ist wieder gestartet
restore_backup() {
    local name="$1" with_db="$2"
    local source="$BACKUP_ROOT/$name"

    [[ -d "$source/files" ]] || { log "Sicherung $name ist unvollstaendig."; return 1; }

    # Zuerst die Datenbank, solange der neue Stand noch vollstaendig daliegt:
    # geht dabei etwas schief, laeuft er einfach weiter.
    if [[ "$with_db" == "yes" ]]; then
        if ! stop_all_but_db || ! restore_database "$source/database.sql.gz"; then
            log "Der alte Stand wird nicht gestartet - die Datenbank passt nicht zu ihm."
            compose up -d --remove-orphans >>"$LOG_FILE" 2>&1 \
                || log "WARNUNG: Der bisherige Stand liess sich nicht wieder vollstaendig starten."
            return 2
        fi
    fi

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

# Alles anhalten, was in die Datenbank schreiben koennte. OpenBao bleibt an
# (sonst waere es versiegelt) - es schreibt nicht hinein.
stop_all_but_db() {
    local all
    local -a others
    all="$(compose ps -a --services 2>/dev/null)" || return 1
    mapfile -t others < <(grep -vxE 'postgres|openbao|' <<< "$all")
    [[ ${#others[@]} -eq 0 ]] && return 0
    log "Halte alles bis auf die Datenbank an..."
    if ! compose stop "${others[@]}" >>"$LOG_FILE" 2>&1; then
        log "Die Container liessen sich nicht anhalten."
        return 1
    fi
    return 0
}

# SQL von stdin im postgres-Container ausfuehren; beim ersten Fehler Schluss.
db_psql() {
    # shellcheck disable=SC2016 # wertet die Shell im Container aus
    compose exec -T postgres sh -c \
        'psql -X -q -tA -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
}

# Spielt den Abzug ein - ganz oder gar nicht. Alles laeuft in EINER Transaktion:
# scheitert eine Anweisung oder ist die Datei beschaedigt, fehlt das COMMIT und
# die Datenbank bleibt genau, wie sie war.
restore_database() {
    local dump="$1" ready="" _

    if ! gzip -t "$dump" 2>>"$LOG_FILE"; then
        log "Der Datenbank-Abzug fehlt oder ist beschaedigt: $dump"
        return 1
    fi

    log "Warte auf die Datenbank..."
    compose up -d --no-deps postgres >>"$LOG_FILE" 2>&1
    for _ in $(seq 1 40); do
        # shellcheck disable=SC2016 # wertet die Shell im Container aus
        if compose exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
                >/dev/null 2>&1 </dev/null; then
            ready=1
            break
        fi
        sleep 3
    done
    [[ -n "$ready" ]] || { log "Die Datenbank antwortet nicht."; return 1; }

    # Bis zum COMMIT liegen alter und neuer Bestand nebeneinander auf der Platte.
    # Lieber gar nicht anfangen, als sie vollzuschreiben.
    local need_kb free_kb
    need_kb="$(db_psql <<< 'SELECT pg_database_size(current_database()) / 1024;' 2>/dev/null | tr -dc '0-9')"
    # shellcheck disable=SC2016 # wertet die Shell im Container aus
    free_kb="$(compose exec -T postgres sh -c 'df -Pk "$PGDATA"' 2>/dev/null </dev/null | awk 'NR==2 {print $4}')"
    if [[ "$need_kb" =~ ^[0-9]+$ && "$free_kb" =~ ^[0-9]+$ ]] && (( free_kb < need_kb )); then
        log "Zu wenig Platz, um den Abzug einzuspielen (gebraucht bis zu $(( need_kb / 1024 )) MB, frei $(( free_kb / 1024 )) MB)."
        return 1
    fi

    log "Spiele Datenbank-Abzug ein..."
    # Vorher leeren: der Abzug raeumt nur weg, was er selbst kennt. Tabellen, die
    # erst der neue Stand angelegt hat, blieben sonst liegen oder hielten das
    # Loeschen der alten auf (Fremdschluessel).
    if {
        cat <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
 WHERE datname = current_database() AND pid <> pg_backend_pid() AND backend_type = 'client backend';
BEGIN;
SET LOCAL client_min_messages = warning;
DO $leeren$
DECLARE s name;
BEGIN
    FOR s IN SELECT nspname FROM pg_namespace
              WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' LOOP
        EXECUTE format('DROP SCHEMA %I CASCADE', s);
    END LOOP;
END $leeren$;
CREATE SCHEMA public AUTHORIZATION pg_database_owner;
GRANT USAGE ON SCHEMA public TO PUBLIC;
SQL
        gunzip -c "$dump" && printf '\nCOMMIT;\n'
    } | db_psql >/dev/null 2>>"$LOG_FILE"; then
        log "Datenbank zurueckgespielt."
        return 0
    fi
    log "Der Datenbank-Abzug liess sich nicht einspielen - die Datenbank ist unveraendert."
    return 1
}

newest_backup() {
    ls -1 "$BACKUP_ROOT" 2>/dev/null | sort -r | head -n1
}

# ==============================================================================
# Aktionen
# ==============================================================================

# Das Update ist gescheitert. Regel: war der neue Stand einmal gestartet, kommt
# der alte nur zusammen mit der Datenbank von vorher zurueck.
fall_back() {
    local cause="$1" with_db="no"

    if ! new_backend_ran; then
        log "Der neue Stand ist nie gestartet - die Datenbank bleibt unberuehrt."
    elif db_is_standby; then
        log "Dieser Knoten ist Standby - die Datenbank bleibt unberuehrt."
    elif [[ "$DB_DUMP_DONE" == "true" ]]; then
        with_db="yes"
    else
        finish_fail "$cause Kein automatischer Rueckfall: der neue Stand lief schon und kann die Datenbank umgebaut haben, und es gibt keinen Datenbank-Abzug von vorher. Der neue Stand bleibt stehen - Ursache im Protokoll ansehen: $LOG_FILE"
    fi

    step 90 "Rueckfall" "$cause Rueckfall laeuft."
    restore_backup "$BACKUP_NAME" "$with_db"
    case $? in
        0)  ROLLED_BACK="true"
            if [[ "$with_db" == "yes" ]]; then
                finish_fail "$cause Der vorherige Stand laeuft wieder, mit der Datenbank von vor dem Update. Einzelheiten stehen im Protokoll."
            fi
            finish_fail "$cause Der vorherige Stand laeuft wieder. Einzelheiten stehen im Protokoll." ;;
        2)  finish_fail "$cause Kein Rueckfall: der Datenbank-Abzug liess sich nicht einspielen, und der alte Stand startet nicht auf der umgebauten Datenbank. Der neue Stand bleibt stehen. Protokoll: $LOG_FILE" ;;
        *)  finish_fail "$cause Der Rueckfall ist ebenfalls fehlgeschlagen. Bitte das Protokoll ansehen: $LOG_FILE" ;;
    esac
}

do_apply() {
    preflight
    VERSION_BEFORE="$(read_version)"
    COMMIT_BEFORE="$(read_commit)"

    step 5 "Vorbereitung" "Installation wird geprueft."

    step 15 "Sicherung" "Dateien und - falls gewaehlt - die Datenbank werden gesichert."
    create_backup

    step 40 "Neuer Stand" "Stand '$TARGET' wird von GitHub geholt."
    local fetched=0
    fetch_sources || fetched=$?
    if [[ $fetched -eq 3 ]]; then
        finish_fail "Nicht eingespielt: $VERIFY_ERROR Es wurde nichts veraendert, RIMPERIO laeuft weiter."
    elif [[ $fetched -ne 0 ]]; then
        fall_back "Der Stand '$TARGET' konnte nicht von GitHub geholt werden (Netz, Repository, Branch oder Release pruefen)."
    fi

    VERSION_AFTER="$(read_version)"
    COMMIT_AFTER="$(read_commit)"

    step 60 "Container" "Container werden neu gebaut und gestartet."
    if ! rebuild_stack; then
        fall_back "Die neuen Container liessen sich nicht bauen bzw. starten."
    fi

    step 85 "Kontrolle" "Es wird geprueft, ob die Oberflaeche wieder antwortet."
    if ! wait_healthy; then
        fall_back "Nach dem Update hat die Oberflaeche nicht geantwortet."
    fi

    prune_backups
    bao_db_setup
    remove_old_images
    docker_cleanup 24h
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

    # Von Hand gewaehlt: ohne Abzug bleibt die Datenbank, wie sie ist - das sagt
    # die Oberflaeche vorher dazu.
    local with_db="no"
    if [[ -f "$BACKUP_ROOT/$name/database.sql.gz" ]]; then
        with_db="yes"
    else
        log "WARNUNG: Sicherung ohne Datenbank-Abzug - der alte Stand laeuft auf der heutigen Datenbank."
    fi
    restore_backup "$name" "$with_db"
    case $? in
        0) ;;
        2) finish_fail "Kein Rueckfall auf '$name': der Datenbank-Abzug liess sich nicht einspielen. Es laeuft weiter der bisherige Stand. Protokoll: $LOG_FILE" ;;
        *) finish_fail "Der Rueckfall auf '$name' ist fehlgeschlagen. Bitte das Protokoll ansehen: $LOG_FILE" ;;
    esac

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
    make_room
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
        remove_old_images
        docker_cleanup 24h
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

# Ist der installierte Stand unterschrieben? Legt dabei sein Manifest ab.
do_verify() {
    local commit
    signing_enforced || { echo "Auf diesem Server ist kein Schluessel hinterlegt (rimperio-trust.sh add)."; exit 2; }
    git config --global --add safe.directory "$DIR" >/dev/null 2>&1 || true
    commit="$(read_commit)"
    [[ -n "$commit" ]] || { echo "Die Installation ist kein Git-Repository - nicht pruefbar."; exit 1; }
    if ! verify_release "$DIR" "$commit"; then echo "NICHT BESTAETIGT: $VERIFY_ERROR"; exit 1; fi
    # Lokale Aenderungen an versionierten Dateien
    if [[ -n "$(git -C "$DIR" status --porcelain --untracked-files=no 2>/dev/null)" ]]; then
        echo "WARNUNG: Dateien der Installation weichen vom unterschriebenen Stand ab:"
        git -C "$DIR" status --short --untracked-files=no
        exit 1
    fi
    echo "Der installierte Stand ist unterschrieben und unveraendert."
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

# Nur eingelesen (Tests)? Dann hier Schluss.
[[ "${BASH_SOURCE[0]}" == "$0" ]] || return 0

mkdir -p "$DATA_DIR" 2>/dev/null
case "$ACTION" in
    apply)     log "---- Update gestartet (Ziel $TARGET, Verzeichnis $DIR) ----"; do_apply ;;
    rollback)  log "---- Rueckfall gestartet (Verzeichnis $DIR) ----"; do_rollback ;;
    refresh)   log "---- Basis-Images auffrischen (Verzeichnis $DIR) ----"; do_refresh ;;
    verify)    do_verify ;;
    status)    do_status ;;
    *)         echo "Aufruf: $0 {apply|rollback|refresh|verify|status} [--dir <pfad>] [--repo <url>] [--branch <name>] [--ref <release|tag|commit>] [--backup <name>] [--no-db-backup] [--allow-downgrade]"; exit 2 ;;
esac
