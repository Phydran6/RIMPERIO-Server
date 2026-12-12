#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/cluster/rimperio-cluster.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.12.14.00.00
# Beschreibung: RIMPERIO-Cluster - zwei Knoten, eine Cluster-IP.
#
#   Ein Werkzeug fuer alles rund um den Cluster, installiert als
#   /usr/local/sbin/rimperio-cluster (Verweis auf diese Datei):
#
#     setup               Assistent: neuen Cluster anlegen oder beitreten
#     status              Zustand beider Knoten
#     sync                Konfiguration jetzt abgleichen (beide Richtungen)
#     sync-mode auto|manual
#     switchover          Primary geplant auf den anderen Knoten legen
#     vip-move            Cluster-IP an den Partner abgeben (60 s)
#     rejoin              diesen Knoten neu vom Partner aufbauen
#     promote --force     diesen Knoten zum Primary machen (Notfall)
#     leave               Cluster auf diesem Knoten aufloesen
#     events              letzte Cluster-Ereignisse
#
#   Intern (systemd, keepalived, SSH): daemon, boot, check, vrrp-notify,
#   accept-join, _ssh, _remote.
#
#   Bausteine:
#     keepalived   VRRP: haelt die Cluster-IP (VIP) auf genau einem Knoten.
#     HAProxy      Loadbalancer auf der VIP: active-active (beide Knoten,
#                  Sitzungen bleiben beim selben Knoten) oder active-passive
#                  (der andere nur als Reserve).
#     PostgreSQL   Streaming-Replikation Primary -> Standby durch SSH.
#     SSH          Einziger Weg zwischen den Knoten fuer Daten (Port 22 oder
#                  frei waehlbar): Replikation, API-Weitergabe, Datei-Abgleich.
#                  Eigenes Konto ohne Passwort und Shell, Schluessel ed25519,
#                  Host-Schluessel des Partners fest hinterlegt, jeder
#                  Schluessel darf nur genau das, wofuer er da ist.
#
#   Alles Weitere: docs/cluster/README.md
# ---------------------------------------------------------------------------
set -uo pipefail
umask 077

# ===========================================================================
# Feste Orte
# ===========================================================================
CONF_DIR="/etc/rimperio-cluster"
CONF="$CONF_DIR/cluster.conf"
STATE_DIR="/var/lib/rimperio-cluster"
SHARE="$STATE_DIR/share"
RUN_DIR="/run/rimperio-cluster"
SYNC_DIR="$STATE_DIR/sync"
NODE_STATE="$STATE_DIR/node.state"
EVENTS="$STATE_DIR/events.log"
LINK_DIR="$CONF_DIR/link"
PG_SECRET_DIR="$CONF_DIR/pg"
SSH_CONFIG="$CONF_DIR/ssh_config"
CTL_KEY="$CONF_DIR/id_ed25519"
KNOWN_HOSTS="$CONF_DIR/known_hosts"
SVC_USER="rimperio-cluster"
SVC_HOME="$STATE_DIR/home"
LINK_UID=10001
BIN="/usr/local/sbin/rimperio-cluster"
KEEPALIVED_CONF="/etc/keepalived/keepalived.conf"
HAPROXY_CONF="/etc/haproxy/haproxy.cfg"
SSHD_DROPIN="/etc/ssh/sshd_config.d/60-rimperio-cluster.conf"
SUDOERS="/etc/sudoers.d/rimperio-cluster"
SYSCTL_CONF="/etc/sysctl.d/60-rimperio-cluster.conf"
UNIT_DAEMON="/etc/systemd/system/rimperio-cluster.service"
UNIT_BOOT="/etc/systemd/system/rimperio-cluster-boot.service"
REPL_USER="rimperio_repl"
OVERLAY="server/deploy/cluster.yml"

# Zeiten in Sekunden - bewusst vorsichtig. Lieber ein paar Sekunden spaeter
# umschalten als einmal zu frueh (zwei Primaries).
DEAD_GRACE=10          # Partner weder per SSH noch per Ping erreichbar
ISOLATION_GRACE=4      # Primary ohne Gateway und ohne Partner: selbst abschotten
                       # (muss deutlich unter DEAD_GRACE liegen)
SELFFENCE_GRACE=30     # Primary ohne Steuerung zum Partner, VIP beim Partner:
                       # selbst abschotten (muss unter CONTROL_GRACE liegen)
CONTROL_GRACE=45       # Partner pingt, aber die Steuerung (SSH) antwortet nicht
PGDOWN_GRACE=90        # Partner erreichbar, aber seine Datenbank laeuft nicht
NOTSTREAM_GRACE=90     # Standby empfaengt nichts, obwohl der Primary da ist
BOOT_GRACE=60          # nach dem Start: Partner erst einmal eine Chance geben
MIN_SECRET_LEN=20      # Zugaenge nie kuerzer
SYNC_MAX_BYTES=$((64 * 1024 * 1024))
SYNC_ITEMS="env secrets data appdata caddycerts caddydata"

# Diese .env-Werte gehoeren dem einzelnen Knoten und werden nie abgeglichen.
ENV_LOCAL_RE='^(PUBLISH_IP|CLUSTER_[A-Z0-9_]*|RIMPERIO_CLUSTER[A-Z0-9_]*|RIMPERIO_INSTALL_DIR|RIMPERIO_ADMIN_INITIAL_PASSWORD|POSTFIX_HOSTNAME|COMPOSE_FILE|POSTGRES_VERSION|DB_HOST_PORT|DB_BIND|HTTP_PORT|HTTPS_PORT)$'

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'
BOLD='\033[1m'; DIM='\033[2m'; NC='\033[0m'

# ===========================================================================
# Kleinkram
# ===========================================================================
log_info()    { echo -e "${BLUE}[INFO]${NC} $*" >&2; }
log_ok()      { echo -e "${GREEN}[OK]${NC} $*" >&2; }
log_warn()    { echo -e "${YELLOW}[WARN]${NC} $*" >&2; }
log_error()   { echo -e "${RED}[ERROR]${NC} $*" >&2; }
die()         { log_error "$*"; exit 1; }
now()         { date +%s; }
have()        { command -v "$1" >/dev/null 2>&1; }
dlog()        { echo "$(date '+%F %T') $*" >&2; }      # Daemon -> journald

# Zufaellige Zugangsdaten: nur Buchstaben und Ziffern, Laenge >= 20.
gen_secret() {
    local len="${1:-48}" out=""
    while [ "${#out}" -lt "$len" ]; do
        out="$out$(head -c 256 /dev/urandom | tr -dc 'A-Za-z0-9')"
    done
    printf '%s' "${out:0:$len}"
}

valid_secret() { [[ "$1" =~ ^[A-Za-z0-9]+$ ]] && [ "${#1}" -ge "$MIN_SECRET_LEN" ]; }
valid_ipv4() {
    local ip="$1" o
    [[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
    for o in ${ip//./ }; do [ "$o" -le 255 ] || return 1; done
    return 0
}
valid_host() { valid_ipv4 "$1" || [[ "$1" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$ ]]; }
valid_port() { [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge 1 ] && [ "$1" -le 65535 ]; }
valid_name() { [[ "$1" =~ ^[a-z0-9][a-z0-9_]{0,30}$ ]]; }
valid_pubkey() { [[ "$1" =~ ^ssh-ed25519\ [A-Za-z0-9+/]{60,80}={0,2}(\ [A-Za-z0-9@._:-]{1,80})?$ ]]; }

ip_to_int() { local a b c d; IFS=. read -r a b c d <<<"$1"; echo $(( (a<<24) + (b<<16) + (c<<8) + d )); }
same_subnet() {  # same_subnet IP1 IP2 PREFIX
    local p="$3" mask
    mask=$(( (0xFFFFFFFF << (32 - p)) & 0xFFFFFFFF ))
    [ $(( $(ip_to_int "$1") & mask )) -eq $(( $(ip_to_int "$2") & mask )) ]
}

# LSN "16/B374D848" -> Zahl, zum Vergleichen.
lsn_int() {
    local l="${1:-0/0}"
    [[ "$l" =~ ^[0-9A-Fa-f]+/[0-9A-Fa-f]+$ ]] || { echo 0; return; }
    echo $(( (16#${l%/*} << 32) + 16#${l#*/} ))
}

json_str() {  # JSON-Zeichenkette mit Anfuehrungszeichen
    local s="${1:-}"
    s="${s//\\/\\\\}"; s="${s//\"/\\\"}"
    s="${s//$'\n'/ }"; s="${s//$'\r'/ }"; s="${s//$'\t'/ }"
    s="$(printf '%s' "$s" | tr -d '\000-\037')"
    printf '"%s"' "$s"
}
json_num() { [[ "${1:-}" =~ ^-?[0-9]+$ ]] && printf '%s' "$1" || printf 'null'; }
json_bool() { [ "${1:-}" = "yes" ] && printf 'true' || printf 'false'; }

# Schreibt eine Datei atomar (erst daneben, dann umbenennen).
write_atomic() {  # write_atomic ZIEL MODUS  (Inhalt von stdin)
    local target="$1" mode="${2:-600}" tmp
    tmp="$(mktemp "${target}.XXXXXX")" || return 1
    cat > "$tmp" || { rm -f "$tmp"; return 1; }
    chmod "$mode" "$tmp"
    mv -f "$tmp" "$target"
}

# ===========================================================================
# Konfiguration: key=value, wird gelesen, nie per "source" ausgefuehrt.
# ===========================================================================
declare -A C=()

conf_load() {
    C=()
    [ -r "$CONF" ] || return 1
    local line key val
    while IFS= read -r line || [ -n "$line" ]; do
        [[ "$line" =~ ^[[:space:]]*(#|$) ]] && continue
        [[ "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}"; val="${BASH_REMATCH[2]}"
        val="${val%\"}"; val="${val#\"}"
        C[$key]="$val"
    done < "$CONF"
    return 0
}
cget() { printf '%s' "${C[$1]:-${2:-}}"; }

conf_save() {
    mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
    local k
    {
        echo "# RIMPERIO-Cluster - von rimperio-cluster geschrieben. Aendern: rimperio-cluster setup"
        for k in $(printf '%s\n' "${!C[@]}" | sort); do
            printf '%s=%s\n' "$k" "${C[$k]}"
        done
    } | write_atomic "$CONF" 600
}

conf_set() { C[$1]="$2"; }

# ===========================================================================
# RIMPERIO-Installation und Docker
# ===========================================================================
INSTALL_DIR=""
env_file() { echo "$INSTALL_DIR/.env"; }
env_get() {
    local v
    v="$(grep -E "^$1=" "$(env_file)" 2>/dev/null | tail -n1 | cut -d= -f2-)"
    v="${v%\"}"; v="${v#\"}"
    printf '%s' "${v:-${2:-}}"
}
env_set() {
    local f key="$1" value="$2"
    f="$(env_file)"
    [[ "$value" == *$'\n'* ]] && return 1
    if grep -qE "^${key}=" "$f" 2>/dev/null; then
        local tmp; tmp="$(mktemp "$f.XXXXXX")"
        awk -v k="$key" -v v="$value" 'BEGIN{FS=OFS="="} index($0, k"=")==1 {print k"="v; next} {print}' "$f" > "$tmp"
        chmod 600 "$tmp"; mv -f "$tmp" "$f"
    else
        printf '%s=%s\n' "$key" "$value" >> "$f"
    fi
}

resolve_install_dir() {
    INSTALL_DIR="$(cget INSTALL_DIR)"
    if [ -z "$INSTALL_DIR" ]; then
        local self; self="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || true)"
        if [ -n "$self" ] && [ -f "$(dirname "$self")/../../docker-compose.yml" ]; then
            INSTALL_DIR="$(cd "$(dirname "$self")/../.." && pwd)"
        else
            INSTALL_DIR="/opt/rimperio"
        fi
    fi
}

RNAME="rimperio"
PG_C=""; BACKEND_C=""; CADDY_C=""; PEER_C=""
DB_USER="rimperio"; DB_NAME="rimperio"
load_runtime() {
    resolve_install_dir
    RNAME="$(env_get RIMPERIO_NAME rimperio)"
    PG_C="$RNAME-ext-postgres"; BACKEND_C="$RNAME-app-backend"
    CADDY_C="$RNAME-ext-caddy"; PEER_C="$RNAME-app-cluster-peer"
    DB_USER="$(env_get DB_USER rimperio)"; DB_NAME="$(env_get DB_NAME rimperio)"
}

compose() { (cd "$INSTALL_DIR" && docker compose "$@"); }
container_running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = "true" ]; }

psql_local() {  # psql_local SQL  -> Ausgabe ohne Kopf
    timeout 8 docker exec -u postgres "$PG_C" psql -X -q -A -t -v ON_ERROR_STOP=1 \
        -U "$DB_USER" -d "$DB_NAME" -c "$1" 2>/dev/null
}

# SQL gegen den Primary beim Partner - durch den Tunnel, aus dem eigenen
# Postgres-Container heraus (der haengt im selben Docker-Netz).
psql_peer() {
    local pw; pw="$(env_get DB_PASSWORD)"
    PGPASSWORD="$pw" timeout 15 docker exec -u postgres -e PGPASSWORD -e PGCONNECT_TIMEOUT=5 "$PG_C" \
        psql -X -q -A -t -v ON_ERROR_STOP=1 -h cluster-peer -p 5432 -U "$DB_USER" -d "$DB_NAME" -c "$1" 2>/dev/null
}

pg_container_pgdata() {
    docker exec "$PG_C" sh -c 'printf %s "${PGDATA:-/var/lib/postgresql/data}"' 2>/dev/null
}

volume_path() {  # volume_path CONTAINER ZIEL_IM_CONTAINER
    docker inspect -f "{{range .Mounts}}{{if eq .Destination \"$2\"}}{{.Source}}{{end}}{{end}}" "$1" 2>/dev/null
}

# ===========================================================================
# Rolle der Datenbank (Startschranke, siehe server/cluster/pg-entry.sh)
# ===========================================================================
role_file() { echo "$SHARE/pg-role"; }
get_role_file() {
    local r=""; r="$(tr -d '[:space:]' < "$(role_file)" 2>/dev/null)"
    case "$r" in primary|standby|fenced|rebuild) echo "$r" ;; *) echo "fenced" ;; esac
}
set_role_file() {
    mkdir -p "$SHARE"; chmod 755 "$SHARE"
    printf '%s\n' "$1" | write_atomic "$(role_file)" 644
}

node_state_get() { grep -E "^$1=" "$NODE_STATE" 2>/dev/null | tail -n1 | cut -d= -f2-; }
node_state_set() {
    mkdir -p "$STATE_DIR"
    local tmp; tmp="$(mktemp "$NODE_STATE.XXXXXX")"
    { grep -vE "^$1=" "$NODE_STATE" 2>/dev/null; printf '%s=%s\n' "$1" "$2"; } > "$tmp"
    chmod 600 "$tmp"; mv -f "$tmp" "$NODE_STATE"
}

# Liest den Zustand des eigenen PostgreSQL. Setzt:
#   L_PG        primary | standby | fenced | down
#   L_STREAM    yes | no       (Standby empfaengt vom Primary)
#   L_TL L_LSN  Zeitleiste und Stand
L_PG="down"; L_STREAM="no"; L_TL=""; L_LSN=""
read_local_pg() {
    L_PG="down"; L_STREAM="no"; L_TL=""; L_LSN=""
    local role; role="$(get_role_file)"
    if [ "$role" = "fenced" ] || [ "$role" = "rebuild" ]; then
        L_PG="fenced"
        L_TL="$(node_state_get last_tl)"; L_LSN="$(node_state_get last_lsn)"
        return 0
    fi
    local out
    out="$(psql_local "SELECT pg_is_in_recovery(),
        CASE WHEN pg_is_in_recovery() THEN COALESCE(pg_last_wal_replay_lsn(), '0/0')::text ELSE pg_current_wal_lsn()::text END,
        (SELECT timeline_id FROM pg_control_checkpoint()),
        COALESCE((SELECT status FROM pg_stat_wal_receiver LIMIT 1), ''),
        COALESCE((SELECT received_tli FROM pg_stat_wal_receiver LIMIT 1), 0)")" || return 0
    [ -n "$out" ] || return 0
    local rec lsn tl st rtl
    IFS='|' read -r rec lsn tl st rtl <<<"$out"
    if [ "$rec" = "t" ]; then
        L_PG="standby"
        [ "$st" = "streaming" ] && L_STREAM="yes"
        [ "${rtl:-0}" -gt "${tl:-0}" ] 2>/dev/null && tl="$rtl"
    elif [ "$rec" = "f" ]; then
        L_PG="primary"
    fi
    L_TL="$tl"; L_LSN="$lsn"
    node_state_set last_tl "$L_TL"; node_state_set last_lsn "$L_LSN"
    [ "$L_PG" = "primary" ] && node_state_set last_role primary
    [ "$L_PG" = "standby" ] && node_state_set last_role standby
    return 0
}

vrrp_state() { local s; s="$(cut -d' ' -f1 "$STATE_DIR/vrrp.state" 2>/dev/null)"; echo "${s:-UNKNOWN}"; }

# ===========================================================================
# ENTSCHEIDUNG - reine Funktion, ohne Seiteneffekte (getestet in
# server/cluster/tests/test_decide.sh). Eingaben als D_*-Variablen:
#
#   D_LOCAL          primary|standby|fenced|down  (eigene Datenbank)
#   D_LAST_ROLE      primary|standby|""           (zuletzt gesehen, auch nach Neustart)
#   D_STREAMING      yes|no                       (Standby empfaengt)
#   D_NOTSTREAM_SECS seit wann nicht              (Sekunden)
#   D_VRRP           MASTER|BACKUP|FAULT|UNKNOWN  (eigener keepalived)
#   D_PEER_SEEN      yes|no                       (Steuerung per SSH antwortet)
#   D_PEER_PG        primary|standby|fenced|down|unknown
#   D_PEER_VRRP      MASTER|BACKUP|FAULT|UNKNOWN
#   D_PEER_ICMP      yes|no                       (Partner antwortet auf Ping)
#   D_GW_OK          yes|no                       (Gateway/Pruefziel erreichbar)
#   D_GW_DOWN_SECS   seit wann das Gateway nicht antwortet
#   D_PEER_LOST_SECS seit wann der Partner nicht antwortet
#   D_PEER_PGDOWN_SECS seit wann seine Datenbank nicht laeuft
#   D_BOOT_SECS      seit wann dieser Dienst laeuft
#   D_DATA_CMP       newer|older|equal|unknown    (eigene Daten gegen die des Partners)
#   D_NODE_ID        1|2
#
# Ausgabe: none | promote | fence_peer_promote | become_standby | rejoin |
#          split_keep | fence_self
#
# Grundsaetze:
#   * Die Datenbank wechselt nur, wenn der Primary wirklich weg ist - nicht,
#     wenn nur die Cluster-IP wandert. Die Oberflaeche bleibt ueber beide
#     Knoten erreichbar, weil API-Aufrufe immer beim Primary (Leader) landen.
#   * Uebernehmen darf nur, wer VRRP-MASTER ist (keepalived hat entschieden,
#     Gateway erreichbar) UND den Partner auf keinem Weg mehr erreicht.
#   * Ist der Partner erreichbar, wird er erst abgeschottet, dann uebernommen.
#   * Ein Primary, der selbst abgeschnitten ist (kein Gateway, kein Partner)
#     oder dessen Partner die VIP haelt, ohne steuerbar zu sein, schottet
#     sich ab, BEVOR der Partner uebernehmen darf (ISOLATION_GRACE <
#     DEAD_GRACE, SELFFENCE_GRACE < CONTROL_GRACE).
#   * Zwei Primaries: es bleibt der VRRP-MASTER, sonst der mit den neueren
#     Daten, sonst Knoten 1. Der andere baut sich neu auf.
# ===========================================================================
_wins_tie() {
    case "${D_DATA_CMP:-unknown}" in
        newer) return 0 ;;
        older) return 1 ;;
    esac
    [ "$D_VRRP" = "MASTER" ] && [ "$D_PEER_VRRP" != "MASTER" ] && return 0
    [ "$D_PEER_VRRP" = "MASTER" ] && [ "$D_VRRP" != "MASTER" ] && return 1
    [ "$D_NODE_ID" = "1" ]
}

_can_take_over() {
    [ "$D_VRRP" = "MASTER" ] || return 1
    [ "$D_GW_OK" = "yes" ] || return 1
    local lost="${D_PEER_LOST_SECS:-0}"
    if [ "$D_PEER_ICMP" = "no" ]; then
        [ "$lost" -ge "$DEAD_GRACE" ]
    else
        [ "$lost" -ge "$CONTROL_GRACE" ]
    fi
}

decide() {
    case "$D_LOCAL" in
        primary)
            if [ "$D_PEER_SEEN" = "yes" ] && [ "$D_PEER_PG" = "primary" ]; then
                if _wins_tie; then echo "split_keep"; else echo "rejoin"; fi
                return
            fi
            if [ "$D_PEER_SEEN" != "yes" ]; then
                local lost="${D_PEER_LOST_SECS:-0}"
                if [ "$D_GW_OK" != "yes" ] && [ "$lost" -ge "$ISOLATION_GRACE" ] \
                   && [ "${D_GW_DOWN_SECS:-0}" -ge "$ISOLATION_GRACE" ]; then
                    echo "fence_self"; return
                fi
                if [ "$D_VRRP" != "MASTER" ] && [ "$lost" -ge "$SELFFENCE_GRACE" ]; then
                    echo "fence_self"; return
                fi
            fi
            echo "none" ;;
        standby)
            if [ "$D_PEER_SEEN" = "yes" ]; then
                case "$D_PEER_PG" in
                    primary)
                        if [ "$D_STREAMING" != "yes" ] && [ "${D_NOTSTREAM_SECS:-0}" -ge "$NOTSTREAM_GRACE" ]; then
                            echo "rejoin"
                        else
                            echo "none"
                        fi ;;
                    down)
                        if [ "${D_PEER_PGDOWN_SECS:-0}" -ge "$PGDOWN_GRACE" ]; then echo "fence_peer_promote"; else echo "none"; fi ;;
                    standby|fenced)
                        if _wins_tie; then echo "promote"; else echo "none"; fi ;;
                    *) echo "none" ;;
                esac
            elif _can_take_over; then
                echo "promote"
            else
                echo "none"
            fi ;;
        fenced)
            if [ "$D_PEER_SEEN" = "yes" ]; then
                case "$D_PEER_PG" in
                    primary)
                        if [ "$D_LAST_ROLE" = "primary" ]; then echo "rejoin"; else echo "become_standby"; fi ;;
                    down)
                        if [ "${D_PEER_PGDOWN_SECS:-0}" -ge "$PGDOWN_GRACE" ] && _wins_tie; then
                            echo "fence_peer_promote"
                        else
                            echo "none"
                        fi ;;
                    standby|fenced)
                        if _wins_tie; then echo "promote"; else echo "none"; fi ;;
                    *) echo "none" ;;
                esac
            elif [ "${D_BOOT_SECS:-0}" -ge "$BOOT_GRACE" ] && _can_take_over; then
                echo "promote"
            else
                echo "none"
            fi ;;
        *)
            echo "none" ;;
    esac
}

# Vergleicht (Zeitleiste, LSN) zweier Staende: newer|older|equal|unknown
compare_data() {  # compare_data TL1 LSN1 TL2 LSN2
    local t1="${1:-}" l1="${2:-}" t2="${3:-}" l2="${4:-}"
    if ! [[ "$t1" =~ ^[0-9]+$ && "$t2" =~ ^[0-9]+$ ]]; then echo "unknown"; return; fi
    if [ "$t1" -gt "$t2" ]; then echo "newer"; return; fi
    if [ "$t1" -lt "$t2" ]; then echo "older"; return; fi
    local a b; a="$(lsn_int "$l1")"; b="$(lsn_int "$l2")"
    if [ "$a" -gt "$b" ]; then echo "newer"
    elif [ "$a" -lt "$b" ]; then echo "older"
    else echo "equal"; fi
}

# Erlaubt "source rimperio-cluster.sh" fuer die Tests - ohne main.
if [ "${RIMPERIO_CLUSTER_LIB:-}" = "1" ]; then
    return 0 2>/dev/null || exit 0
fi

# ===========================================================================
# Ereignisse
# ===========================================================================
event() {  # event TYP TEXT
    mkdir -p "$STATE_DIR"
    local line
    line="$(now)	$1	$(printf '%s' "$2" | tr '\t\n' '  ')"
    printf '%s\n' "$line" >> "$EVENTS"
    if [ "$(wc -l < "$EVENTS")" -gt 400 ]; then
        tail -n 200 "$EVENTS" > "$EVENTS.tmp" && mv -f "$EVENTS.tmp" "$EVENTS"
    fi
    dlog "[$1] $2"
}

# Die Uebernahme durch den Reserveknoten. Das Backend des Leaders liest das
# aus state.json und meldet es EINMAL (app/cluster.py).
record_takeover() {  # record_takeover GRUND
    local id; id="$(now)-$(cget NODE_NAME)"
    {
        printf 'id=%s\n' "$id"
        printf 'at=%s\n' "$(now)"
        printf 'node=%s\n' "$(cget NODE_NAME)"
        printf 'from=%s\n' "$(cget PEER_NAME)"
        printf 'reason=%s\n' "$1"
    } | write_atomic "$STATE_DIR/takeover" 600
    event "takeover" "$(cget NODE_NAME) ist jetzt Primary ($1)"
}

# ===========================================================================
# SSH zum Partner (Steuerung)
# ===========================================================================
peer_ctl() {  # peer_ctl VERB [Zeitlimit]   (stdin wird durchgereicht)
    local verb="$1" limit="${2:-8}"
    mkdir -p "$RUN_DIR"; chmod 700 "$RUN_DIR"
    timeout "$limit" ssh -F "$SSH_CONFIG" rimperio-peer "$verb"
}

# Partnerzustand. Setzt P_* (P_SEEN=yes, wenn die Steuerung antwortet und es
# wirklich UNSER Cluster ist).
# shellcheck disable=SC2034  # P_* werden in Statusausgaben gelesen
P_SEEN="no"; P_PG="unknown"; P_VRRP="UNKNOWN"; P_TL=""; P_LSN=""; P_LAST_ROLE=""
P_VERSION=""; P_COMMIT=""; P_NAME=""; P_STREAM="no"; P_SYNC_MODE=""
read_peer() {
    P_SEEN="no"; P_PG="unknown"; P_VRRP="UNKNOWN"; P_TL=""; P_LSN=""; P_LAST_ROLE=""
    P_VERSION=""; P_COMMIT=""; P_NAME=""; P_STREAM="no"; P_SYNC_MODE=""
    [ -n "$(cget PEER_ADDR)" ] || return 1
    local out line k v cid=""
    out="$(peer_ctl status 6 </dev/null 2>/dev/null)" || return 1
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_]+)=([A-Za-z0-9./:_-]*)$ ]] || continue
        k="${BASH_REMATCH[1]}"; v="${BASH_REMATCH[2]}"
        case "$k" in
            cluster_id) cid="$v" ;;
            pg_role) P_PG="$v" ;;
            vrrp) P_VRRP="$v" ;;
            tl) P_TL="$v" ;;
            lsn) P_LSN="$v" ;;
            last_role) P_LAST_ROLE="$v" ;;
            version) P_VERSION="$v" ;;
            commit) P_COMMIT="$v" ;;
            node_name) P_NAME="$v" ;;
            streaming) P_STREAM="$v" ;;
            sync_mode) P_SYNC_MODE="$v" ;;
        esac
    done <<<"$out"
    if [ "$cid" != "$(cget CLUSTER_ID)" ]; then
        dlog "Partner antwortet, gehoert aber zu einem anderen Cluster ($cid) - ignoriert."
        P_PG="unknown"
        return 1
    fi
    P_SEEN="yes"
    return 0
}

ping_any() {  # ping_any ADRESSE... -> 0, wenn eine antwortet
    local a
    for a in "$@"; do
        [ -n "$a" ] || continue
        ping -c1 -W1 "$a" >/dev/null 2>&1 && return 0
    done
    return 1
}

gateway_ok() {
    local targets; targets="$(cget GW_TARGETS)"
    [ -z "$targets" ] && return 0
    # shellcheck disable=SC2086
    ping_any $targets
}

# ===========================================================================
# Aktionen auf der Datenbank
# ===========================================================================
wait_pg_ready() {  # wait_pg_ready SEKUNDEN
    local i
    for ((i = 0; i < $1; i++)); do
        psql_local "SELECT 1" >/dev/null && return 0
        sleep 1
    done
    return 1
}

wait_pg_stopped() {
    local i pgdata; pgdata="$(pg_container_pgdata)"
    for ((i = 0; i < 150; i++)); do
        if ! container_running "$PG_C"; then sleep 1; continue; fi
        # pg_ctl status: 3 = kein Server
        docker exec -u postgres "$PG_C" pg_ctl status -D "${pgdata:-/var/lib/postgresql/data}" >/dev/null 2>&1
        case $? in 3|4) return 0 ;; esac
        sleep 1
    done
    return 1
}

slot_for() { echo "rimperio_$1"; }

ensure_slot_local() {  # Replikationsslot fuer den Partner auf dem eigenen Primary
    local slot; slot="$(slot_for "$(cget PEER_NAME)")"
    valid_name "$(cget PEER_NAME)" || return 0
    # Slot verloren (Partner zu lange weg, max_slot_wal_keep_size)? Neu anlegen.
    psql_local "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots
                WHERE slot_name = '$slot' AND wal_status = 'lost' AND NOT active" >/dev/null
    psql_local "SELECT pg_create_physical_replication_slot('$slot', true)
                WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = '$slot')" >/dev/null
}

ensure_slot_on_peer() {  # Slot fuer UNS auf dem Primary beim Partner
    local slot; slot="$(slot_for "$(cget NODE_NAME)")"
    psql_peer "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots
               WHERE slot_name = '$slot' AND wal_status = 'lost' AND NOT active" >/dev/null
    psql_peer "SELECT pg_create_physical_replication_slot('$slot', true)
               WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name = '$slot')" >/dev/null
}

ensure_repl_user() {
    local pw; pw="$(tr -d '[:space:]' < "$PG_SECRET_DIR/repl_password" 2>/dev/null)"
    valid_secret "$pw" || { log_error "Replikationspasswort fehlt/zu kurz."; return 1; }
    psql_local "DO \$\$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$REPL_USER') THEN
            CREATE ROLE $REPL_USER WITH REPLICATION LOGIN;
        END IF;
    END \$\$;" >/dev/null || return 1
    # Passwort getrennt setzen (scram) - jedes Mal, damit es zur Datei passt.
    # Ueber stdin, nicht als Argument: sonst stuende das Passwort kurz in der
    # Prozessliste des Hosts.
    printf "SET password_encryption = 'scram-sha-256';\nALTER ROLE %s WITH REPLICATION LOGIN PASSWORD '%s';\n" "$REPL_USER" "$pw" \
        | timeout 8 docker exec -i -u postgres "$PG_C" psql -X -q -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" -f - >/dev/null 2>&1
}

# Nur eine Aktion zur Zeit - der Dienst und ein Befehl von Hand duerfen sich
# nicht in die Quere kommen (etwa zweimal befoerdern).
action_lock() {
    mkdir -p "$RUN_DIR"
    exec 8>"$RUN_DIR/action.lock"
    flock -w "${1:-600}" 8
}
action_unlock() { flock -u 8 2>/dev/null || true; }

# Nach einer Abgabe (switchover, fence) eine Weile nicht selbst uebernehmen -
# sonst holte sich der abgebende Knoten die Rolle sofort zurueck.
hold_set() { node_state_set hold_until "$(( $(now) + ${1:-180} ))"; }
hold_active() { [ "$(now)" -lt "$(node_state_get hold_until || echo 0)" ] 2>/dev/null; }

# Eigene Datenbank zum Primary machen.
do_promote() {  # do_promote GRUND
    local reason="$1" role last
    role="$(get_role_file)"; last="$(node_state_get last_role)"
    event "promote" "Werde Primary: $reason"
    if [ "$role" = "fenced" ] || [ "$role" = "rebuild" ]; then
        if [ "$last" = "primary" ]; then
            # Waren wir zuletzt Primary, geht es auf derselben Zeitleiste weiter.
            # Keine Uebernahme - also auch keine Meldung (etwa nach einem Neustart).
            set_role_file primary
            wait_pg_ready 120 || { event "error" "PostgreSQL startet nicht als Primary"; return 1; }
            node_state_set last_role primary
            ensure_slot_local
            event "promote" "Weiter als Primary ($reason)"
            return 0
        fi
        # Standby-Daten: erst als Standby hochfahren, dann richtig befoerdern
        # (neue Zeitleiste) - sonst waere ein spaeteres pg_rewind blind.
        set_role_file standby
        wait_pg_ready 120 || { event "error" "PostgreSQL startet nicht"; return 1; }
    fi
    local ok
    ok="$(psql_local "SELECT pg_promote(true, 90)")"
    if [ "$ok" != "t" ]; then
        # Schon Primary? Dann ist es auch gut.
        [ "$(psql_local "SELECT pg_is_in_recovery()")" = "f" ] || { event "error" "pg_promote fehlgeschlagen"; return 1; }
    fi
    set_role_file primary
    node_state_set last_role primary
    psql_local "CHECKPOINT" >/dev/null
    ensure_slot_local
    record_takeover "$reason"
    return 0
}

# Folgt dem Primary beim Partner (Daten passen schon).
do_become_standby() {
    event "standby" "Folge dem Primary auf $(cget PEER_NAME)"
    ensure_slot_on_peer || true
    set_role_file standby
    node_state_set last_role standby
}

# Baut die eigene Datenbank vom Partner neu auf: zuerst pg_rewind (schnell,
# holt nur die Unterschiede), sonst kompletter Abgleich per pg_basebackup.
do_rejoin() {  # do_rejoin [full]
    local full="${1:-}" pgdata pw rpw slot
    event "rejoin" "Baue Datenbank vom Primary auf $(cget PEER_NAME) neu auf${full:+ (vollstaendig)}"
    set_role_file rebuild
    if container_running "$PG_C"; then
        # STOPSIGNAL des Images ist SIGINT (fast shutdown) - sauber beendet.
        docker restart -t 120 "$PG_C" >/dev/null 2>&1 || true
    else
        compose up -d postgres >/dev/null 2>&1 || true
    fi
    wait_pg_stopped || { event "error" "PostgreSQL laesst sich nicht anhalten"; return 1; }
    container_running "$PG_C" || { event "error" "Postgres-Container laeuft nicht"; return 1; }
    pgdata="$(pg_container_pgdata)"; pgdata="${pgdata:-/var/lib/postgresql/data}"
    pw="$(env_get DB_PASSWORD)"
    rpw="$(tr -d '[:space:]' < "$PG_SECRET_DIR/repl_password" 2>/dev/null)"
    slot="$(slot_for "$(cget NODE_NAME)")"
    local i
    for ((i = 0; i < 90; i++)); do
        psql_peer "SELECT 1" >/dev/null && break
        sleep 1
    done
    [ "$i" -lt 90 ] || { event "error" "Primary beim Partner ueber den Tunnel nicht erreichbar"; return 1; }
    ensure_slot_on_peer || true

    local rewound="no"
    if [ "$full" != "full" ] && docker exec -u postgres "$PG_C" test -s "$pgdata/PG_VERSION" 2>/dev/null; then
        if PGPASSWORD="$pw" timeout 1800 docker exec -u postgres -e PGPASSWORD "$PG_C" \
            pg_rewind --target-pgdata="$pgdata" \
            --source-server="host=cluster-peer port=5432 user=$DB_USER dbname=$DB_NAME connect_timeout=10" \
            >/dev/null 2>"$STATE_DIR/rewind.err"; then
            rewound="yes"
            event "rejoin" "pg_rewind erfolgreich"
        else
            event "rejoin" "pg_rewind nicht moeglich ($(tail -n1 "$STATE_DIR/rewind.err" 2>/dev/null)) - vollstaendiger Abgleich"
        fi
    fi
    if [ "$rewound" != "yes" ]; then
        if ! PGPASSWORD="$rpw" timeout 86400 docker exec -u postgres -e PGPASSWORD -e PGDATA_DIR="$pgdata" -e SLOT="$slot" "$PG_C" sh -c '
                set -e
                find "$PGDATA_DIR" -mindepth 1 -delete
                pg_basebackup -h cluster-peer -p 5432 -U rimperio_repl -D "$PGDATA_DIR" \
                    -X stream -S "$SLOT" -c fast --no-password' >/dev/null 2>"$STATE_DIR/basebackup.err"; then
            event "error" "pg_basebackup fehlgeschlagen: $(tail -n1 "$STATE_DIR/basebackup.err" 2>/dev/null)"
            return 1
        fi
        event "rejoin" "Vollstaendiger Abgleich (pg_basebackup) erfolgreich"
    fi
    set_role_file standby
    node_state_set last_role standby
    wait_pg_ready 180 || { event "error" "Standby startet nicht"; return 1; }
    return 0
}

# Eigene Datenbank abschotten (auf Bitte des Partners, beim Abgeben oder wenn
# dieser Knoten selbst abgeschnitten ist).
do_fence() {  # do_fence [GRUND]
    local mode="${1:-}"
    set_role_file fenced
    if container_running "$PG_C"; then
        psql_local "CHECKPOINT" >/dev/null 2>&1 || true   # kuerzerer Stopp
        docker restart -t 120 "$PG_C" >/dev/null 2>&1 || true
        wait_pg_stopped || true
    fi
    event "fenced" "Datenbank abgeschottet${mode:+ ($mode)}"
}

# ===========================================================================
# Abgleich der Konfiguration (Datei-Sync, beide Richtungen, ueber SSH)
# ===========================================================================
# Was abgeglichen wird - die Datenbank selbst repliziert PostgreSQL in
# Echtzeit, hier geht es um alles, was in Dateien liegt:
#   env         gemeinsame Werte der .env (Passwoerter, Schluessel, Domain ...)
#   secrets     <install>/secrets  (Schluessel fuer lokale Geheimnisse)
#   data        <install>/data     (Zusatzdienste)
#   appdata     Branding (branding_config.json, assets/)
#   caddycerts  eigenes Zertifikat (custom.crt/.key)
#   caddydata   Zertifikate und interne CA von Caddy
SYNC_SAFE_RE='^[A-Za-z0-9._@+=,:/-]+$'

item_root() {
    case "$1" in
        secrets) echo "$INSTALL_DIR/secrets" ;;
        data)    echo "$INSTALL_DIR/data" ;;
        appdata) volume_path "$BACKEND_C" /app/data ;;
        caddycerts) volume_path "$CADDY_C" /etc/caddy/certs ;;
        caddydata)
            local d; d="$(volume_path "$CADDY_C" /data)"
            [ -n "$d" ] && echo "$d/caddy" ;;
    esac
}

item_files() {  # Relative Pfade der Dateien eines Bereichs
    local item="$1" root
    root="$(item_root "$item")"
    [ -n "$root" ] && [ -d "$root" ] || return 0
    case "$item" in
        secrets|caddycerts)
            (cd "$root" && find . -type f -printf '%P\n') ;;
        data)
            # update-state.json & Co. gehoeren dem Knoten.
            (cd "$root" && find . -type f ! -name 'update*' ! -name '*.log' -printf '%P\n') ;;
        appdata)
            (cd "$root" && { [ -f branding_config.json ] && echo branding_config.json
                             [ -d assets ] && find assets -type f; }) ;;
        caddydata)
            (cd "$root" && for d in certificates pki acme; do
                 [ -d "$d" ] && find "$d" -type f ! -name '*.lock'
             done) ;;
    esac | grep -E "$SYNC_SAFE_RE" | grep -v '\.\.' | sort
}

env_shared() {  # gemeinsamer Teil der .env, sortiert
    grep -E '^[A-Z][A-Z0-9_]*=' "$(env_file)" 2>/dev/null \
        | awk -F= -v re="$ENV_LOCAL_RE" '$1 !~ re' | sort -t= -k1,1 -u
}

# Manifest: Bereich<TAB>Pfad<TAB>sha256<TAB>mtime
manifest() {
    local item root rel f sum mt
    for item in $SYNC_ITEMS; do
        if [ "$item" = "env" ]; then
            sum="$(env_shared | sha256sum | cut -d' ' -f1)"
            mt="$(stat -c %Y "$(env_file)" 2>/dev/null || echo 0)"
            printf 'env\tshared.env\t%s\t%s\n' "$sum" "$mt"
            continue
        fi
        root="$(item_root "$item")"
        [ -n "$root" ] || continue
        while IFS= read -r rel; do
            [ -n "$rel" ] || continue
            f="$root/$rel"
            [ -f "$f" ] || continue
            sum="$(sha256sum "$f" | cut -d' ' -f1)"
            mt="$(stat -c %Y "$f")"
            printf '%s\t%s\t%s\t%s\n' "$item" "$rel" "$sum" "$mt"
        done < <(item_files "$item")
    done | sort
}

# Schneller Fingerabdruck (nur Groesse und Zeit) - fuer "hat sich etwas
# geaendert?" alle paar Sekunden, ohne jede Datei zu hashen.
quick_fingerprint() {
    local item root
    {
        env_shared | sha256sum
        for item in $SYNC_ITEMS; do
            [ "$item" = "env" ] && continue
            root="$(item_root "$item")"
            [ -n "$root" ] && [ -d "$root" ] || continue
            item_files "$item" | while IFS= read -r rel; do
                stat -c "$item %n %s %Y" "$root/$rel" 2>/dev/null
            done
        done
    } | sha256sum | cut -d' ' -f1
}

# Paket bauen: Dateien + Loeschliste + neues gemeinsames Manifest.
# build_bundle LISTE LOESCHUNGEN BASIS AUSGABE
build_bundle() {
    local list="$1" deletes="$2" base="$3" out="$4" stage item rel root
    stage="$(mktemp -d "$SYNC_DIR/stage.XXXXXX")" || return 1
    mkdir -p "$stage/files"
    while IFS=$'\t' read -r item rel; do
        [ -n "$item" ] || continue
        if [ "$item" = "env" ]; then
            mkdir -p "$stage/files/env"
            env_shared > "$stage/files/env/shared.env"
            touch -r "$(env_file)" "$stage/files/env/shared.env"
            continue
        fi
        root="$(item_root "$item")"
        [ -n "$root" ] && [ -f "$root/$rel" ] || continue
        mkdir -p "$stage/files/$item/$(dirname "$rel")"
        cp -p "$root/$rel" "$stage/files/$item/$rel"
    done < "$list"
    cp "$deletes" "$stage/deletes"
    cp "$base" "$stage/base.manifest"
    printf 'from=%s\nat=%s\n' "$(cget NODE_NAME)" "$(now)" > "$stage/meta"
    tar -C "$stage" -czf "$out.tgz" files deletes base.manifest meta || { rm -rf "$stage"; return 1; }
    rm -rf "$stage"
    local sum size
    sum="$(sha256sum "$out.tgz" | cut -d' ' -f1)"; size="$(stat -c %s "$out.tgz")"
    { printf 'RIMPERIO-SYNC 1 %s %s\n' "$sum" "$size"; cat "$out.tgz"; } > "$out"
    rm -f "$out.tgz"
}

# Liest ein Paket von stdin, prueft Kopf, Groesse, Pruefsumme und Inhalt.
# receive_bundle ZIELVERZEICHNIS
receive_bundle() {
    local dest="$1" header magic ver sum size
    IFS= read -r header || return 1
    read -r magic ver sum size <<<"$header"
    [ "$magic" = "RIMPERIO-SYNC" ] && [ "$ver" = "1" ] || { echo "falscher Kopf"; return 1; }
    [[ "$sum" =~ ^[0-9a-f]{64}$ ]] && [[ "$size" =~ ^[0-9]+$ ]] || { echo "falscher Kopf"; return 1; }
    [ "$size" -le "$SYNC_MAX_BYTES" ] || { echo "Paket zu gross"; return 1; }
    head -c "$size" > "$dest/bundle.tgz"
    [ "$(stat -c %s "$dest/bundle.tgz")" = "$size" ] || { echo "Paket unvollstaendig"; return 1; }
    [ "$(sha256sum "$dest/bundle.tgz" | cut -d' ' -f1)" = "$sum" ] || { echo "Pruefsumme falsch"; return 1; }
    # Nur erwartete Namen, nur Dateien und Verzeichnisse, nichts ausserhalb.
    local bad
    bad="$(tar -tvzf "$dest/bundle.tgz" 2>/dev/null | awk '{t=substr($1,1,1); if (t!="-" && t!="d") print "TYP:" $0}')"
    [ -z "$bad" ] || { echo "unerlaubter Eintrag im Paket"; return 1; }
    while IFS= read -r name; do
        name="${name%/}"
        case "$name" in
            files|deletes|base.manifest|meta) continue ;;
        esac
        [[ "$name" =~ ^files/(env|secrets|data|appdata|caddycerts|caddydata)(/.*)?$ ]] || { echo "unerlaubter Pfad: $name"; return 1; }
        [[ "$name" == *..* || "$name" == /* ]] && { echo "unerlaubter Pfad: $name"; return 1; }
        local rest="${name#files/}"
        [[ "$rest" =~ $SYNC_SAFE_RE ]] || { echo "unerlaubte Zeichen: $name"; return 1; }
    done < <(tar -tzf "$dest/bundle.tgz")
    mkdir -p "$dest/x"
    tar -C "$dest/x" --no-same-owner --no-overwrite-dir -xzf "$dest/bundle.tgz" || { echo "Entpacken fehlgeschlagen"; return 1; }
    return 0
}

file_mode_for() {  # Schluessel bleiben 600
    case "$1/$2" in
        secrets/*|env/*|*.key|*/pki/authorities/*/*key*|data/*password*) echo 600 ;;
        *) echo 644 ;;
    esac
}

# Wendet ein entpacktes Paket an. force=yes: ohne Konfliktpruefung (Beitritt).
# Gibt die geaenderten Bereiche aus (fuer die Neustarts danach).
apply_bundle() {  # apply_bundle VERZEICHNIS [force]
    local x="$1/x" force="${2:-}" item rel root target mode changed=""
    local base_old="$SYNC_DIR/last.manifest"
    # Lokale Aenderungen, die der Partner noch nicht kennt, nicht ueberschreiben
    # (beide gleichzeitig geaendert -> die neuere Datei gewinnt).
    local localnow; localnow="$(mktemp "$SYNC_DIR/local.XXXXXX")"
    manifest > "$localnow"
    if [ -d "$x/files" ]; then
        while IFS= read -r -d '' f; do
            rel="${f#"$x/files/"}"; item="${rel%%/*}"; rel="${rel#*/}"
            if [ "$force" != "force" ]; then
                local cur base_sum in_mt cur_mt
                cur="$(awk -F'\t' -v i="$item" -v p="$rel" '$1==i && $2==p {print $3" "$4}' "$localnow")"
                base_sum="$(awk -F'\t' -v i="$item" -v p="$rel" '$1==i && $2==p {print $3}' "$base_old" 2>/dev/null)"
                in_mt="$(stat -c %Y "$f")"
                if [ -n "$cur" ] && [ "${cur%% *}" != "$base_sum" ]; then
                    cur_mt="${cur##* }"
                    if [ "$cur_mt" -gt "$in_mt" ]; then
                        event "sync" "Konflikt $item/$rel: lokale Fassung ist neuer und bleibt"
                        continue
                    fi
                fi
            fi
            if [ "$item" = "env" ]; then
                apply_env_shared "$f" && changed="$changed env"
                continue
            fi
            root="$(item_root "$item")"
            [ -n "$root" ] || continue
            target="$root/$rel"
            mkdir -p "$(dirname "$target")"
            if [ -f "$target" ] && cmp -s "$f" "$target"; then continue; fi
            if [ -f "$target" ]; then
                mkdir -p "$SYNC_DIR/conflicts"
                cp -p "$target" "$SYNC_DIR/conflicts/$(now)-${item}-$(echo "$rel" | tr '/' '_')" 2>/dev/null || true
            fi
            mode="$(file_mode_for "$item" "$rel")"
            install -m "$mode" "$f" "$target.rimperio-new" && touch -r "$f" "$target.rimperio-new" \
                && mv -f "$target.rimperio-new" "$target"
            changed="$changed $item"
        done < <(find "$x/files" -type f -print0)
    fi
    if [ -s "$x/deletes" ]; then
        while IFS=$'\t' read -r item rel; do
            [[ " $SYNC_ITEMS " == *" $item "* ]] || continue
            [ "$item" = "env" ] && continue
            [[ "$rel" =~ $SYNC_SAFE_RE ]] && [[ "$rel" != *..* ]] || continue
            root="$(item_root "$item")"
            [ -n "$root" ] && [ -f "$root/$rel" ] || continue
            mkdir -p "$SYNC_DIR/conflicts"
            mv -f "$root/$rel" "$SYNC_DIR/conflicts/$(now)-deleted-${item}-$(echo "$rel" | tr '/' '_')"
            changed="$changed $item"
        done < "$x/deletes"
    fi
    rm -f "$localnow"
    [ -f "$x/base.manifest" ] && install -m 600 "$x/base.manifest" "$base_old"
    # Alte Konfliktkopien nach 30 Tagen weg.
    find "$SYNC_DIR/conflicts" -type f -mtime +30 -delete 2>/dev/null || true
    printf '%s\n' "$changed" | tr ' ' '\n' | sort -u | tr '\n' ' '
}

apply_env_shared() {  # gemeinsame .env-Werte uebernehmen, eigene bleiben
    local f="$1" line key val changed=1
    while IFS= read -r line; do
        [[ "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}"; val="${BASH_REMATCH[2]}"
        [[ "$key" =~ $ENV_LOCAL_RE ]] && continue
        if [ "$(env_get "$key")" != "$val" ] || ! grep -qE "^$key=" "$(env_file)"; then
            env_set "$key" "$val" && changed=0
        fi
    done < "$f"
    return $changed
}

# Nach dem Uebernehmen: was neu geladen werden muss.
after_apply() {  # after_apply "BEREICHE"
    local changed=" $1 "
    if [[ "$changed" == *" env "* ]]; then
        event "sync" ".env geaendert - Container werden angepasst"
        compose up -d --remove-orphans >/dev/null 2>&1 || event "error" "docker compose up nach Abgleich fehlgeschlagen"
        return 0
    fi
    [[ "$changed" == *" secrets "* ]] && docker restart "$BACKEND_C" >/dev/null 2>&1
    if [[ "$changed" == *" caddydata "* || "$changed" == *" caddycerts "* ]]; then
        docker restart "$CADDY_C" >/dev/null 2>&1
    fi
    return 0
}

# Bidirektionaler Abgleich mit dem Partner. Rueckgabe 0 = gleich.
SYNC_LAST_ERROR=""
sync_run() {
    SYNC_LAST_ERROR=""
    mkdir -p "$SYNC_DIR"; chmod 700 "$SYNC_DIR"
    exec 9>"$RUN_DIR/sync.lock"
    flock -w 30 9 || { SYNC_LAST_ERROR="Abgleich laeuft bereits"; return 1; }
    local work; work="$(mktemp -d "$SYNC_DIR/run.XXXXXX")"
    local L="$work/local" R="$work/remote" B="$SYNC_DIR/last.manifest"
    [ -f "$B" ] || : > "$B"
    manifest > "$L"
    if ! peer_ctl manifest 30 </dev/null > "$R" 2>/dev/null; then
        SYNC_LAST_ERROR="Partner nicht erreichbar"
        rm -rf "$work"; flock -u 9; return 1
    fi
    # Vergleich je Datei: wer hat sich seit dem letzten gemeinsamen Stand bewegt?
    awk -F'\t' -v OFS='\t' -v Lf="$L" -v Rf="$R" -v Bf="$B" -v out="$work" '
        FILENAME==Lf {l[$1"\t"$2]=$3; lm[$1"\t"$2]=$4; k[$1"\t"$2]=1; next}
        FILENAME==Rf {r[$1"\t"$2]=$3; rm_[$1"\t"$2]=$4; k[$1"\t"$2]=1; next}
        FILENAME==Bf {b[$1"\t"$2]=$3; bm[$1"\t"$2]=$4; k[$1"\t"$2]=1; next}
        END {
            for (key in k) {
                L=l[key]; R=r[key]; Bv=b[key]
                if (L == R) { if (L != "") print key, L, lm[key] > (out "/merged"); continue }
                if (R == Bv)      { act="push" }
                else if (L == Bv) { act="pull" }
                else if (L == "") { act="pull" }
                else if (R == "") { act="push" }
                else              { act=(lm[key] >= rm_[key]) ? "push" : "pull" }
                if (act == "push") {
                    if (L == "") print key > (out "/push_del"); else { print key > (out "/push"); print key, L, lm[key] > (out "/merged") }
                } else {
                    if (R == "") print key > (out "/pull_del"); else { print key > (out "/pull"); print key, R, rm_[key] > (out "/merged") }
                }
            }
        }' "$L" "$R" "$B"
    touch "$work/push" "$work/push_del" "$work/pull" "$work/pull_del" "$work/merged"
    sort -o "$work/merged" "$work/merged"

    local n_push n_pull changed=""
    n_push=$(( $(wc -l < "$work/push") + $(wc -l < "$work/push_del") ))
    n_pull=$(( $(wc -l < "$work/pull") + $(wc -l < "$work/pull_del") ))

    if [ "$n_push" -eq 0 ] && [ "$n_pull" -eq 0 ]; then
        # Gleich - gemeinsamen Stand trotzdem festhalten.
        cp "$work/merged" "$B"
        rm -rf "$work"; flock -u 9
        node_state_set last_sync "$(now)"
        return 0
    fi

    # 1) Vom Partner holen, was dort neuer ist.
    if [ "$n_pull" -gt 0 ]; then
        if [ -s "$work/pull" ]; then
            if ! peer_ctl export 120 < "$work/pull" > "$work/pull.bundle" 2>/dev/null; then
                SYNC_LAST_ERROR="Holen vom Partner fehlgeschlagen"
                rm -rf "$work"; flock -u 9; return 1
            fi
            mkdir -p "$work/in"
            local err
            if ! err="$(receive_bundle "$work/in" < "$work/pull.bundle")"; then
                SYNC_LAST_ERROR="Paket vom Partner abgelehnt: $err"
                rm -rf "$work"; flock -u 9; return 1
            fi
            # Ohne Loeschliste und ohne Basis - die kommen unten.
            : > "$work/in/x/deletes"; rm -f "$work/in/x/base.manifest"
            changed="$(apply_bundle "$work/in")"
        fi
        if [ -s "$work/pull_del" ]; then
            mkdir -p "$work/del/x"
            cp "$work/pull_del" "$work/del/x/deletes"
            changed="$changed $(apply_bundle "$work/del")"
        fi
    fi

    # 2) Zum Partner schicken, was hier neuer ist - plus den gemeinsamen Stand.
    build_bundle "$work/push" "$work/push_del" "$work/merged" "$work/push.bundle" || {
        SYNC_LAST_ERROR="Paket bauen fehlgeschlagen"; rm -rf "$work"; flock -u 9; return 1; }
    local answer
    answer="$(peer_ctl push 120 < "$work/push.bundle" 2>&1)"
    if [ "${answer%%$'\n'*}" != "ok" ]; then
        SYNC_LAST_ERROR="Partner hat das Paket nicht angenommen: $(printf '%s' "$answer" | head -n1)"
        rm -rf "$work"; flock -u 9; return 1
    fi
    cp "$work/merged" "$B"
    rm -rf "$work"; flock -u 9
    node_state_set last_sync "$(now)"
    event "sync" "Abgleich: $n_push an den Partner, $n_pull vom Partner"
    [ -n "${changed// /}" ] && after_apply "$changed"
    return 0
}

sync_pending_count() {  # Wie viele Dateien weichen vom gemeinsamen Stand ab?
    local B="$SYNC_DIR/last.manifest"
    [ -f "$B" ] || { echo "-1"; return; }
    manifest | awk -F'\t' -v Bf="$B" 'FILENAME==Bf {b[$1"\t"$2]=$3; next} {k=$1"\t"$2; seen[k]=1; if (b[k] != $3) n++}
        END {for (k in b) if (!(k in seen)) n++; print n+0}' "$B" -
}

# ===========================================================================
# Zustand fuer die Oberflaeche (state.json im geteilten Verzeichnis)
# ===========================================================================
write_state() {
    local takeover_json="null" t_id t_at t_node t_from t_reason
    if [ -f "$STATE_DIR/takeover" ]; then
        t_id="$(grep '^id=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        t_at="$(grep '^at=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        t_node="$(grep '^node=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        t_from="$(grep '^from=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        t_reason="$(grep '^reason=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        takeover_json="{\"id\":$(json_str "$t_id"),\"at\":$(json_num "$t_at"),\"node\":$(json_str "$t_node"),\"from\":$(json_str "$t_from"),\"reason\":$(json_str "$t_reason")}"
    fi
    local events_json="[" first=1 ts typ msg
    if [ -f "$EVENTS" ]; then
        while IFS=$'\t' read -r ts typ msg; do
            [ $first -eq 1 ] || events_json+=","
            first=0
            events_json+="{\"at\":$(json_num "$ts"),\"type\":$(json_str "$typ"),\"message\":$(json_str "$msg")}"
        done < <(tail -n 30 "$EVENTS")
    fi
    events_json+="]"
    local leader=""
    [ "$L_PG" = "primary" ] && leader="$(cget NODE_NAME)"
    [ -z "$leader" ] && [ "$P_PG" = "primary" ] && [ "$P_SEEN" = "yes" ] && leader="$(cget PEER_NAME)"
    {
        printf '{"version":1,"updated":%s,' "$(now)"
        printf '"cluster_id":%s,"mode":%s,"vip":%s,"vip_prefix":%s,' \
            "$(json_str "$(cget CLUSTER_ID)")" "$(json_str "$(cget MODE)")" "$(json_str "$(cget VIP)")" "$(json_num "$(cget VIP_PREFIX)")"
        printf '"nic_layout":%s,"leader":%s,' "$(json_str "$(cget NIC_LAYOUT single)")" "$(json_str "$leader")"
        printf '"node":{"name":%s,"id":%s,"lan_ip":%s,"sync_ip":%s,"vrrp":%s,"pg_role":%s,"streaming":%s,"timeline":%s,"lsn":%s,"version":%s,"gateway_ok":%s},' \
            "$(json_str "$(cget NODE_NAME)")" "$(json_num "$(cget NODE_ID)")" "$(json_str "$(cget LAN_IP)")" "$(json_str "$(cget SYNC_IP)")" \
            "$(json_str "$(vrrp_state)")" "$(json_str "$L_PG")" "$(json_bool "$L_STREAM")" "$(json_num "$L_TL")" "$(json_str "$L_LSN")" \
            "$(json_str "$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION" 2>/dev/null)")" "$(json_bool "${G_GW_OK:-yes}")"
        printf '"peer":{"name":%s,"address":%s,"lan_ip":%s,"reachable":%s,"ping":%s,"vrrp":%s,"pg_role":%s,"streaming":%s,"timeline":%s,"lsn":%s,"version":%s,"last_seen":%s,"configured":%s},' \
            "$(json_str "$(cget PEER_NAME)")" "$(json_str "$(cget PEER_ADDR)")" "$(json_str "$(cget PEER_LAN_IP)")" \
            "$(json_bool "$P_SEEN")" "$(json_bool "${G_PEER_ICMP:-no}")" "$(json_str "$P_VRRP")" "$(json_str "$P_PG")" \
            "$(json_bool "$P_STREAM")" "$(json_num "$P_TL")" "$(json_str "$P_LSN")" "$(json_str "$P_VERSION")" \
            "$(json_num "$(node_state_get peer_last_seen)")" "$( [ -n "$(cget PEER_ADDR)" ] && echo true || echo false)"
        printf '"sync":{"mode":%s,"pending":%s,"last_sync":%s,"last_error":%s},' \
            "$(json_str "$(cget SYNC_MODE auto)")" "$(json_num "${G_PENDING:--1}")" "$(json_num "$(node_state_get last_sync)")" \
            "$(json_str "${G_SYNC_ERROR:-}")"
        printf '"takeover":%s,"events":%s}\n' "$takeover_json" "$events_json"
    } | write_atomic "$SHARE/state.json" 644
}

# ===========================================================================
# Daemon: alle 2-3 Sekunden schauen, entscheiden, handeln
# ===========================================================================
G_GW_OK="yes"; G_PEER_ICMP="no"; G_PENDING="-1"; G_SYNC_ERROR=""
PEER_LOST_SINCE=""; PEER_PGDOWN_SINCE=""; NOTSTREAM_SINCE=""; DAEMON_START=""; GW_DOWN_SINCE=""
LAST_FP=""; LAST_SYNC_TRY=0; LAST_PENDING_CALC=0; LAST_ACTION=""; LAST_ACTION_AT=0
LAST_UPDATE_TRY=""

process_requests() {
    local f req
    mkdir -p "$SHARE/requests"; chmod 700 "$SHARE/requests"
    for f in "$SHARE/requests"/*.req; do
        [ -f "$f" ] || continue
        req="$(head -c 64 "$f" | tr -cd 'a-z -')"
        rm -f "$f"
        case "$req" in
            "sync-now")
                event "sync" "Abgleich von Hand angestossen (Oberflaeche)"
                if sync_run; then G_SYNC_ERROR=""; else G_SYNC_ERROR="$SYNC_LAST_ERROR"; fi ;;
            "sync-mode auto"|"sync-mode manual")
                set_sync_mode "${req#sync-mode }" both ;;
            *) dlog "Unbekannter Auftrag verworfen: $req" ;;
        esac
    done
}

set_sync_mode() {  # set_sync_mode auto|manual [both]
    conf_load
    conf_set SYNC_MODE "$1"; conf_save
    event "sync" "Abgleich-Modus: $1"
    if [ "${2:-}" = "both" ]; then
        peer_ctl "sync-mode-$1" 10 </dev/null >/dev/null 2>&1 || event "sync" "Partner nicht erreichbar - Modus dort spaeter setzen"
    fi
}

# Version folgt dem Leader: hat der Partner (Primary) einen neueren Stand,
# zieht der Standby nach - mit dem Wartungsskript (Sicherung, Rueckfall).
follow_update() {
    [ "$(cget AUTO_FOLLOW_UPDATE yes)" = "yes" ] || return 0
    [ "$P_SEEN" = "yes" ] && [ "$P_PG" = "primary" ] && [ "$L_PG" = "standby" ] || return 0
    [[ "$P_COMMIT" =~ ^[0-9a-f]{40}$ ]] || return 0
    local mine; mine="$(git -C "$INSTALL_DIR" rev-parse HEAD 2>/dev/null)"
    [ -n "$mine" ] && [ "$mine" != "$P_COMMIT" ] || return 0
    local version; version="$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION" 2>/dev/null)"
    [ "$version" != "$P_VERSION" ] || return 0
    [ "$LAST_UPDATE_TRY" = "$P_COMMIT" ] && return 0
    LAST_UPDATE_TRY="$P_COMMIT"
    local script="$INSTALL_DIR/server/backend/scripts/rimperio-update.sh"
    [ -f "$script" ] || return 0
    event "update" "Partner laeuft mit $P_VERSION, hier $version - ziehe nach"
    systemd-run --unit="rimperio-cluster-follow-$(now)" --collect \
        bash "$script" apply --dir "$INSTALL_DIR" --ref "$P_COMMIT" >/dev/null 2>&1 \
        || event "error" "Nachziehen des Updates nicht gestartet"
}

reconcile_once() {
    conf_load || return 0
    load_runtime
    local t; t="$(now)"
    read_local_pg
    G_GW_OK="yes"; gateway_ok || G_GW_OK="no"
    if [ "$G_GW_OK" = "no" ]; then GW_DOWN_SINCE="${GW_DOWN_SINCE:-$t}"; else GW_DOWN_SINCE=""; fi

    if [ -n "$(cget PEER_ADDR)" ]; then
        if read_peer; then
            PEER_LOST_SINCE=""
            node_state_set peer_last_seen "$t"
            G_PEER_ICMP="yes"
            if [ "$P_PG" = "down" ]; then PEER_PGDOWN_SINCE="${PEER_PGDOWN_SINCE:-$t}"; else PEER_PGDOWN_SINCE=""; fi
        else
            PEER_LOST_SINCE="${PEER_LOST_SINCE:-$t}"
            PEER_PGDOWN_SINCE=""
            G_PEER_ICMP="no"
            ping_any "$(cget PEER_LAN_IP)" "$(cget PEER_SYNC_IP)" && G_PEER_ICMP="yes"
        fi
    else
        P_SEEN="no"; P_PG="unknown"
    fi

    if [ "$L_PG" = "standby" ] && [ "$L_STREAM" != "yes" ]; then
        NOTSTREAM_SINCE="${NOTSTREAM_SINCE:-$t}"
    else
        NOTSTREAM_SINCE=""
    fi

    # Ohne Partner (erster Knoten, noch niemand beigetreten): allein Primary.
    if [ -z "$(cget PEER_ADDR)" ]; then
        if [ "$L_PG" = "fenced" ]; then
            do_promote "einzelner Knoten, noch kein Partner"
        fi
        return 0
    fi

    D_LOCAL="$L_PG"; D_LAST_ROLE="$(node_state_get last_role)"; D_STREAMING="$L_STREAM"
    D_NOTSTREAM_SECS=$(( NOTSTREAM_SINCE ? t - NOTSTREAM_SINCE : 0 ))
    D_VRRP="$(vrrp_state)"; D_PEER_SEEN="$P_SEEN"; D_PEER_PG="$P_PG"; D_PEER_VRRP="$P_VRRP"
    D_PEER_ICMP="$G_PEER_ICMP"; D_GW_OK="$G_GW_OK"
    D_GW_DOWN_SECS=$(( GW_DOWN_SINCE ? t - GW_DOWN_SINCE : 0 ))
    D_PEER_LOST_SECS=$(( PEER_LOST_SINCE ? t - PEER_LOST_SINCE : 0 ))
    D_PEER_PGDOWN_SECS=$(( PEER_PGDOWN_SINCE ? t - PEER_PGDOWN_SINCE : 0 ))
    D_BOOT_SECS=$(( t - DAEMON_START ))
    D_DATA_CMP="$(compare_data "$L_TL" "$L_LSN" "$P_TL" "$P_LSN")"
    D_NODE_ID="$(cget NODE_ID 1)"
    local action; action="$(decide)"

    # Gerade abgegeben (switchover/fence)? Dann nicht selbst zurueckholen.
    if hold_active && { [ "$action" = "promote" ] || [ "$action" = "fence_peer_promote" ]; }; then
        action="none"
    fi
    # Dieselbe Aktion nicht im Sekundentakt wiederholen, wenn sie scheitert.
    if [ "$action" != "none" ] && [ "$action" = "$LAST_ACTION" ] && [ $((t - LAST_ACTION_AT)) -lt 30 ]; then
        return 0
    fi
    [ "$action" != "none" ] && { LAST_ACTION="$action"; LAST_ACTION_AT="$t"; }
    [ "$action" = "none" ] && return 0
    # Ein Befehl von Hand ist dran? Dann diese Runde auslassen.
    action_lock 0 || return 0

    case "$action" in
        none) ;;
        split_keep)
            event "split" "Beide Knoten sind Primary - dieser bleibt, $(cget PEER_NAME) baut sich neu auf" ;;
        promote)
            # Unmittelbar davor noch einmal nachsehen - nicht auf alten Stand handeln.
            if [ "$P_SEEN" != "yes" ] && read_peer; then
                dlog "Partner antwortet doch wieder - keine Uebernahme."
                return 0
            fi
            if [ "$P_SEEN" = "yes" ]; then
                do_promote "kein Primary im Cluster (Kaltstart), dieser Knoten hat den neuesten Stand"
            elif [ "$G_PEER_ICMP" = "yes" ]; then
                do_promote "Partner $(cget PEER_NAME) seit ${D_PEER_LOST_SECS}s nicht steuerbar"
            else
                do_promote "Partner $(cget PEER_NAME) ausgefallen"
            fi ;;
        fence_peer_promote)
            if [ "$(peer_ctl fence 150 </dev/null 2>/dev/null | head -n1)" = "ok" ]; then
                do_promote "Datenbank auf $(cget PEER_NAME) laeuft seit ${D_PEER_PGDOWN_SECS}s nicht"
            else
                event "error" "Partner liess sich nicht abschotten - keine Uebernahme"
            fi ;;
        fence_self)
            # Noch einmal nachsehen - vielleicht war es nur ein Aussetzer.
            if read_peer; then
                dlog "Partner antwortet doch wieder - keine Selbstabschottung."
            else
                if [ "$G_GW_OK" = "no" ]; then
                    do_fence "isoliert: weder Gateway noch $(cget PEER_NAME) erreichbar"
                else
                    do_fence "$(cget PEER_NAME) haelt die Cluster-IP, ist aber seit ${D_PEER_LOST_SECS}s nicht steuerbar"
                fi
                hold_set 30
            fi ;;
        become_standby)
            do_become_standby ;;
        rejoin)
            do_rejoin ;;
    esac
    action_unlock
}

sync_tick() {
    [ -n "$(cget PEER_ADDR)" ] || return 0
    [ "$P_SEEN" = "yes" ] || return 0
    local t; t="$(now)"
    local fp; fp="$(quick_fingerprint)"
    if [ "$(cget SYNC_MODE auto)" = "auto" ]; then
        # Bei Aenderung sofort, sonst alle 5 Minuten (Gegenseite kann sich
        # ebenfalls bewegt haben). Knoten 2 etwas versetzt - beide zugleich
        # wuerden nur aufeinander warten.
        local due=300
        if [ "$fp" != "$LAST_FP" ] || [ $((t - LAST_SYNC_TRY)) -ge $due ]; then
            [ "$(cget NODE_ID)" = "2" ] && sleep 1
            LAST_SYNC_TRY="$t"
            if sync_run; then LAST_FP="$fp"; G_SYNC_ERROR=""; G_PENDING=0
            else G_SYNC_ERROR="$SYNC_LAST_ERROR"; fi
        fi
    elif [ "$fp" != "$LAST_FP" ] || [ $((t - LAST_PENDING_CALC)) -ge 60 ]; then
        LAST_FP="$fp"; LAST_PENDING_CALC="$t"
        G_PENDING="$(sync_pending_count)"
    fi
}

cmd_daemon() {
    [ "$(id -u)" -eq 0 ] || die "Nur als root."
    mkdir -p "$RUN_DIR" "$SHARE/requests" "$SYNC_DIR"; chmod 700 "$RUN_DIR"
    DAEMON_START="$(now)"
    event "daemon" "Cluster-Dienst gestartet"
    while :; do
        conf_load || { sleep 5; continue; }
        load_runtime
        process_requests || true
        reconcile_once || true
        sync_tick || true
        follow_update || true
        write_state || true
        sleep 2
    done
}

# ===========================================================================
# Aufrufe von keepalived
# ===========================================================================
cmd_check() {  # check node|app
    conf_load || exit 1
    case "${1:-node}" in
        node)
            # Cluster-IP an den Partner abgeben (vip-move): eine Weile "krank".
            local y; y="$(cat "$RUN_DIR/yield-until" 2>/dev/null || echo 0)"
            [ "$(now)" -lt "${y:-0}" ] && exit 1
            [ "$(cat "/sys/class/net/$(cget LAN_IF)/operstate" 2>/dev/null)" = "down" ] && exit 1
            gateway_ok || exit 1
            timeout 4 docker info >/dev/null 2>&1 || exit 1
            exit 0 ;;
        app)
            systemctl is-active --quiet haproxy || exit 1
            curl -fsS -m 3 -o /dev/null "http://$(cget LAN_IP):$(cget CHECK_PORT 8099)/api/health" || exit 1
            exit 0 ;;
    esac
    exit 1
}

cmd_vrrp_notify() {  # keepalived: TYP NAME ZUSTAND PRIO
    local state="${3:-UNKNOWN}"
    case "$state" in MASTER|BACKUP|FAULT|STOP) ;; *) state="UNKNOWN" ;; esac
    mkdir -p "$STATE_DIR"
    printf '%s %s\n' "$state" "$(now)" | write_atomic "$STATE_DIR/vrrp.state" 644
    conf_load
    case "$state" in
        MASTER) event "vrrp" "Cluster-IP $(cget VIP) liegt jetzt auf diesem Knoten" ;;
        BACKUP) event "vrrp" "Cluster-IP liegt beim Partner" ;;
        FAULT)  event "vrrp" "Eigene Pruefung fehlgeschlagen (Netz/Gateway/Docker) - Cluster-IP abgegeben" ;;
    esac
    return 0
}

# Laeuft vor docker.service: nach einem Neustart weiss niemand, ob der Partner
# inzwischen Primary ist. Darum erst einmal abschotten - der Dienst entscheidet.
cmd_boot() {
    conf_load || exit 0
    mkdir -p "$SHARE"
    set_role_file fenced
    printf 'UNKNOWN %s\n' "$(now)" | write_atomic "$STATE_DIR/vrrp.state" 644
    exit 0
}

# ===========================================================================
# Fernaufrufe (SSH vom Partner)
# ===========================================================================
# Laeuft als Konto rimperio-cluster (erzwungener Befehl in authorized_keys).
# Laesst nur feste Befehle durch; jeder steht einzeln in sudoers.
cmd_ssh_gate() {
    local verb="${SSH_ORIGINAL_COMMAND:-}"
    case "$verb" in
        status|manifest|push|export|export-all|step-down|fence|ping|sync-mode-auto|sync-mode-manual)
            exec sudo -n "$BIN" _remote "$verb" ;;
        *)
            echo "Nicht erlaubt." >&2
            exit 1 ;;
    esac
}

cmd_remote() {  # als root, ueber sudo
    [ "$(id -u)" -eq 0 ] || die "Nur ueber sudo."
    conf_load || die "Kein Cluster konfiguriert."
    load_runtime
    case "${1:-}" in
        ping) echo "pong" ;;
        status)
            read_local_pg
            echo "cluster_id=$(cget CLUSTER_ID)"
            echo "node_name=$(cget NODE_NAME)"
            echo "pg_role=$L_PG"
            echo "streaming=$L_STREAM"
            echo "tl=$L_TL"
            echo "lsn=$L_LSN"
            echo "last_role=$(node_state_get last_role)"
            echo "vrrp=$(vrrp_state)"
            echo "version=$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION" 2>/dev/null)"
            echo "commit=$(git -C "$INSTALL_DIR" rev-parse HEAD 2>/dev/null)"
            echo "sync_mode=$(cget SYNC_MODE auto)"
            echo "time=$(now)" ;;
        manifest)
            manifest ;;
        export)
            # Liste der gewuenschten Dateien auf stdin (Bereich<TAB>Pfad).
            mkdir -p "$SYNC_DIR"
            local w; w="$(mktemp -d "$SYNC_DIR/exp.XXXXXX")"
            head -c 1048576 | awk -F'\t' -v items=" $SYNC_ITEMS " -v re="$SYNC_SAFE_RE" \
                'NF>=2 && index(items, " "$1" ") && $2 ~ re && $2 !~ /\.\./ {print $1"\t"$2}' > "$w/list"
            : > "$w/none"
            build_bundle "$w/list" "$w/none" "$w/none" "$w/out" && cat "$w/out"
            rm -rf "$w" ;;
        export-all)
            mkdir -p "$SYNC_DIR"
            local w; w="$(mktemp -d "$SYNC_DIR/exp.XXXXXX")"
            manifest | cut -f1,2 > "$w/list"
            : > "$w/none"
            manifest > "$w/base"
            build_bundle "$w/list" "$w/none" "$w/base" "$w/out" && cat "$w/out"
            rm -rf "$w" ;;
        push)
            mkdir -p "$SYNC_DIR" "$RUN_DIR"
            exec 9>"$RUN_DIR/sync.lock"
            flock -w 25 9 || { echo "busy"; exit 1; }
            local w err changed; w="$(mktemp -d "$SYNC_DIR/in.XXXXXX")"
            if ! err="$(receive_bundle "$w")"; then
                echo "abgelehnt: $err"; rm -rf "$w"; exit 1
            fi
            changed="$(apply_bundle "$w")"
            rm -rf "$w"
            node_state_set last_sync "$(now)"
            flock -u 9
            echo "ok"
            [ -n "${changed// /}" ] && { event "sync" "Vom Partner uebernommen:$changed"; after_apply "$changed"; } >/dev/null 2>&1
            exit 0 ;;
        step-down)
            action_lock 120 || { echo "busy"; exit 1; }
            hold_set 300
            do_fence stepdown >/dev/null 2>&1
            action_unlock
            local pgdata; pgdata="$(pg_container_pgdata)"
            echo "ok"
            docker exec -u postgres "$PG_C" pg_controldata "${pgdata:-/var/lib/postgresql/data}" 2>/dev/null \
                | awk -F': *' '/Latest checkpoint location/ {print "final_lsn="$2}' ;;
        fence)
            action_lock 120 || { echo "busy"; exit 1; }
            hold_set 300
            do_fence peer-request >/dev/null 2>&1
            action_unlock
            echo "ok" ;;
        sync-mode-auto)   set_sync_mode auto >/dev/null 2>&1; echo "ok" ;;
        sync-mode-manual) set_sync_mode manual >/dev/null 2>&1; echo "ok" ;;
        *) echo "Nicht erlaubt." >&2; exit 1 ;;
    esac
}

# ===========================================================================
# Bedienung von Hand
# ===========================================================================
need_root() { [ "$(id -u)" -eq 0 ] || die "Bitte als root (sudo) aufrufen."; }
need_cluster() { conf_load || die "Auf diesem Knoten ist kein Cluster eingerichtet (rimperio-cluster setup)."; load_runtime; }

cmd_status() {
    need_root; need_cluster
    read_local_pg
    local peer_txt="nicht erreichbar"
    if [ -z "$(cget PEER_ADDR)" ]; then
        peer_txt="noch keiner beigetreten"
    elif read_peer; then
        peer_txt="erreichbar - Datenbank $P_PG, VRRP $P_VRRP, Version $P_VERSION"
    fi
    echo ""
    echo -e "${BOLD}RIMPERIO-Cluster $(cget CLUSTER_ID)${NC}  ($(cget MODE))"
    echo "  Cluster-IP:     $(cget VIP)/$(cget VIP_PREFIX)  (VRID $(cget VRID))"
    echo "  Netzwerk:       $( [ "$(cget NIC_LAYOUT)" = "split" ] && echo "eigene NIC fuer den Abgleich ($(cget SYNC_IF))" || echo "eine NIC fuer alles ($(cget LAN_IF))")"
    echo ""
    echo -e "  ${BOLD}Dieser Knoten${NC}  $(cget NODE_NAME) (Knoten $(cget NODE_ID), $(cget LAN_IP))"
    echo "    Cluster-IP:   $(vrrp_state)"
    echo "    Datenbank:    $L_PG$( [ "$L_PG" = "standby" ] && echo " - empfaengt: $L_STREAM")  (Zeitleiste ${L_TL:-?}, Stand ${L_LSN:-?})"
    echo "    Gateway:      $(gateway_ok && echo ok || echo NICHT erreichbar)"
    echo ""
    echo -e "  ${BOLD}Partner${NC}        $(cget PEER_NAME) ($(cget PEER_ADDR), SSH-Port $(cget PEER_SSH_PORT 22))"
    echo "    $peer_txt"
    echo ""
    echo "  Abgleich:       $(cget SYNC_MODE auto)$( [ "$(cget SYNC_MODE)" = "manual" ] && echo " - offen: $(sync_pending_count) Datei(en), abgleichen mit: rimperio-cluster sync")"
    local ls; ls="$(node_state_get last_sync)"
    [ -n "$ls" ] && echo "  Letzter Abgleich: $(date -d "@$ls" '+%F %T')"
    echo ""
    echo "  Dienste:        keepalived $(systemctl is-active keepalived 2>/dev/null), haproxy $(systemctl is-active haproxy 2>/dev/null), rimperio-cluster $(systemctl is-active rimperio-cluster 2>/dev/null)"
    echo ""
}

cmd_events() {
    need_root
    [ -f "$EVENTS" ] || { echo "Noch keine Ereignisse."; return 0; }
    tail -n "${1:-40}" "$EVENTS" | while IFS=$'\t' read -r ts typ msg; do
        printf '%s  %-9s %s\n' "$(date -d "@$ts" '+%F %T')" "$typ" "$msg"
    done
}

cmd_sync() {
    need_root; need_cluster
    mkdir -p "$RUN_DIR"
    log_info "Gleiche mit $(cget PEER_NAME) ab ..."
    if sync_run; then log_ok "Beide Knoten sind auf demselben Stand."; else die "$SYNC_LAST_ERROR"; fi
}

cmd_sync_mode() {
    need_root; need_cluster
    case "${1:-}" in auto|manual) ;; *) die "Aufruf: rimperio-cluster sync-mode auto|manual" ;; esac
    set_sync_mode "$1" both
    log_ok "Abgleich steht auf '$1' (beide Knoten)."
    [ "$1" = "manual" ] && log_info "Abgleichen dann mit: rimperio-cluster sync  (oder in der Oberflaeche)"
}

cmd_switchover() {
    need_root; need_cluster
    read_local_pg
    read_peer || die "Partner nicht erreichbar - geplanter Wechsel geht nur, wenn beide laufen."
    [ "$P_PG" = "primary" ] || die "Der Partner ist nicht Primary (sondern $P_PG). Hier: $L_PG."
    [ "$L_PG" = "standby" ] && [ "$L_STREAM" = "yes" ] || die "Dieser Knoten empfaengt gerade nicht vom Primary - erst 'rimperio-cluster rejoin'."
    action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt - gleich noch einmal."
    log_info "Bitte $(cget PEER_NAME), die Datenbank sauber abzugeben ..."
    local out final; out="$(peer_ctl step-down 180 </dev/null)" || die "Partner antwortet nicht."
    [ "$(head -n1 <<<"$out")" = "ok" ] || die "Partner lehnt ab: $out"
    final="$(sed -n 's/^final_lsn=//p' <<<"$out")"
    log_info "Warte, bis hier alles angekommen ist (bis $final) ..."
    local i replay
    for ((i = 0; i < 60; i++)); do
        replay="$(psql_local "SELECT pg_last_wal_replay_lsn()")"
        [ "$(lsn_int "$replay")" -ge "$(lsn_int "$final")" ] && break
        sleep 1
    done
    do_promote "geplanter Wechsel (switchover)" || die "Befoerdern fehlgeschlagen - Zustand: rimperio-cluster status"
    log_ok "Dieser Knoten ist jetzt Primary. $(cget PEER_NAME) folgt in wenigen Sekunden als Standby."
}

cmd_vip_move() {
    need_root; need_cluster
    mkdir -p "$RUN_DIR"
    echo "$(( $(now) + 60 ))" > "$RUN_DIR/yield-until"
    event "vrrp" "Cluster-IP wird von Hand an den Partner abgegeben (60 s)"
    log_ok "Cluster-IP geht an $(cget PEER_NAME) (die Datenbank bleibt, wo sie ist)."
}

cmd_rejoin() {
    need_root; need_cluster
    read_peer || die "Partner nicht erreichbar."
    [ "$P_PG" = "primary" ] || die "Der Partner ist nicht Primary - von wem sollte neu aufgebaut werden?"
    echo -e "${YELLOW}Die Datenbank DIESES Knotens wird durch die von $(cget PEER_NAME) ersetzt.${NC}"
    local a=""; read -r -p "  Weiter? [j/N]: " a </dev/tty || true
    [[ "$a" =~ ^[jJyY] ]] || die "Abgebrochen."
    action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt - gleich noch einmal."
    do_rejoin "${1:-}" && log_ok "Fertig - dieser Knoten ist Standby." || die "Neuaufbau fehlgeschlagen - siehe rimperio-cluster events"
}

cmd_promote() {
    need_root; need_cluster
    [ "${1:-}" = "--force" ] || die "Nur fuer den Notfall: rimperio-cluster promote --force  (der Dienst uebernimmt sonst von selbst)."
    if read_peer && [ "$P_PG" = "primary" ]; then
        die "Der Partner ist erreichbar und Primary - dafuer gibt es 'rimperio-cluster switchover'."
    fi
    echo -e "${RED}Zwei Primaries waeren schlimmer als keiner. Sicher, dass $(cget PEER_NAME) aus ist?${NC}"
    local a=""; read -r -p "  Zum Bestaetigen PRIMARY eintippen: " a </dev/tty || true
    [ "$a" = "PRIMARY" ] || die "Abgebrochen."
    action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt - gleich noch einmal."
    do_promote "von Hand (promote --force)" && log_ok "Dieser Knoten ist Primary."
}

# ===========================================================================
# Einrichtung: Pakete, Konto, SSH, sudo, sysctl, systemd
# ===========================================================================
pkg_install() {
    if have apt-get; then
        DEBIAN_FRONTEND=noninteractive apt-get update -qq >/dev/null
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" >/dev/null
    elif have dnf; then
        dnf install -y -q "$@" >/dev/null
    else
        die "Paketverwaltung unbekannt - bitte von Hand installieren: $*"
    fi
}

ensure_packages() {
    local need=()
    have keepalived || need+=(keepalived)
    have haproxy || need+=(haproxy)
    have sshd || [ -x /usr/sbin/sshd ] || need+=(openssh-server)
    have ssh || need+=(openssh-client)
    have sudo || need+=(sudo)
    have curl || need+=(curl)
    have ping || need+=(iputils-ping)
    have flock || need+=(util-linux)
    if [ ${#need[@]} -gt 0 ]; then
        log_info "Installiere: ${need[*]}"
        pkg_install "${need[@]}" || die "Installation fehlgeschlagen: ${need[*]}"
    fi
    # Nur die Pakete - gestartet wird erst mit fertiger Konfiguration.
    systemctl disable --now keepalived >/dev/null 2>&1 || true
    log_ok "Pakete vorhanden (keepalived, HAProxy, OpenSSH, sudo)"
}

check_compose_version() {
    local v; v="$(docker compose version --short 2>/dev/null)"; v="${v#v}"
    [ -n "$v" ] || die "Docker Compose fehlt."
    local a b c; IFS=. read -r a b c <<<"$v"; c="${c%%[^0-9]*}"
    if [ "${a:-0}" -lt 2 ] || { [ "$a" -eq 2 ] && { [ "${b:-0}" -lt 24 ] || { [ "$b" -eq 24 ] && [ "${c:-0}" -lt 4 ]; }; }; }; then
        die "Docker Compose $v ist zu alt - der Cluster braucht 2.24.4 oder neuer."
    fi
}

install_bin() {
    local self; self="$(readlink -f "$INSTALL_DIR/server/cluster/rimperio-cluster.sh")"
    [ -f "$self" ] || die "Werkzeug nicht gefunden: $self"
    chmod 755 "$self"
    # sudo und keepalived verlangen root-eigene, fremd nicht beschreibbare Pfade.
    local p="$self"
    while [ "$p" != "/" ]; do
        [ "$(stat -c %u "$p")" = "0" ] || die "$p gehoert nicht root - so laesst sich das nicht sicher ausfuehren."
        [ $(( 0$(stat -c %a "$p") & 022 )) -eq 0 ] || die "$p ist fuer andere beschreibbar - so laesst sich das nicht sicher ausfuehren."
        p="$(dirname "$p")"
    done
    ln -sfn "$self" "$BIN"
}

ensure_service_user() {
    if ! id "$SVC_USER" >/dev/null 2>&1; then
        useradd --system --home-dir "$SVC_HOME" --shell /bin/sh --user-group "$SVC_USER" \
            || die "Konto $SVC_USER nicht angelegt."
    fi
    # Kein Passwort, aber nicht "gesperrt" (sonst lehnt sshd ohne PAM ab).
    usermod -p '*' "$SVC_USER" >/dev/null 2>&1 || true
    mkdir -p "$SVC_HOME/.ssh"
    chown root:root "$SVC_HOME" "$SVC_HOME/.ssh"; chmod 755 "$SVC_HOME" "$SVC_HOME/.ssh"
    touch "$SVC_HOME/.ssh/authorized_keys"
    chown root:root "$SVC_HOME/.ssh/authorized_keys"; chmod 644 "$SVC_HOME/.ssh/authorized_keys"
}

ensure_sshd() {
    local main="/etc/ssh/sshd_config" block
    # Bewusst KEIN ForceCommand: das wuerde das command= der Schluesselzeilen
    # ueberstimmen - dann koennte der Tunnel-Schluessel (liegt fuer den
    # Container lesbar) Steuerbefehle wie "fence" ausloesen. So gilt je
    # Schluessel genau seine Zeile in authorized_keys (root gehoert die Datei),
    # PermitOpen sperrt die Tunnelziele hier ein zweites Mal.
    block="# RIMPERIO-Cluster: Konto fuer den Abgleich zwischen den Knoten.
# Nur Schluessel, kein Terminal, nur die freigegebenen Tunnel - was ein
# Schluessel darf, steht in seiner Zeile in authorized_keys.
Match User $SVC_USER
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    PubkeyAuthentication yes
    AuthenticationMethods publickey
    AuthorizedKeysFile .ssh/authorized_keys
    AllowTcpForwarding local
    PermitOpen 127.0.0.1:$(env_get DB_HOST_PORT 5432) 127.0.0.1:$(cget API_PORT 18000)
    AllowAgentForwarding no
    AllowStreamLocalForwarding no
    X11Forwarding no
    PermitTTY no
    PermitTunnel no
    GatewayPorts no
    PermitUserRC no"
    if grep -qE '^\s*Include\s+/etc/ssh/sshd_config.d/\*\.conf' "$main" 2>/dev/null; then
        mkdir -p /etc/ssh/sshd_config.d
        printf '%s\n' "$block" | write_atomic "$SSHD_DROPIN" 644
    else
        # Ohne Include: Match-Block ans Ende der Hauptdatei (dort muss er stehen).
        cp -p "$main" "$main.rimperio-bak"
        sed -i '/^# >>> rimperio-cluster/,/^# <<< rimperio-cluster/d' "$main"
        { echo "# >>> rimperio-cluster"; printf '%s\n' "$block"; echo "# <<< rimperio-cluster"; } >> "$main"
    fi
    local sshd_bin; sshd_bin="$(command -v sshd || echo /usr/sbin/sshd)"
    mkdir -p /run/sshd
    if ! "$sshd_bin" -t 2>/tmp/rimperio-sshd.err; then
        rm -f "$SSHD_DROPIN"
        [ -f "$main.rimperio-bak" ] && cp -p "$main.rimperio-bak" "$main"
        die "sshd-Konfiguration ungueltig: $(cat /tmp/rimperio-sshd.err) - zurueckgenommen."
    fi
    # Steht eine AllowUsers/AllowGroups-Liste in der Konfiguration, kaeme das Konto nicht rein.
    local eff; eff="$("$sshd_bin" -T -C "user=$SVC_USER,host=peer,addr=127.0.0.1" 2>/dev/null)"
    if grep -qE '^allowusers ' <<<"$eff" && ! grep -qE "^allowusers .*\b$SVC_USER\b" <<<"$eff"; then
        log_warn "In sshd_config steht AllowUsers ohne '$SVC_USER' - bitte ergaenzen, sonst klappt der Abgleich nicht."
    fi
    if grep -qE '^allowgroups ' <<<"$eff" && ! grep -qE "^allowgroups .*\b$SVC_USER\b" <<<"$eff"; then
        log_warn "In sshd_config steht AllowGroups ohne '$SVC_USER' - bitte ergaenzen."
    fi
    systemctl enable --now ssh >/dev/null 2>&1 || systemctl enable --now sshd >/dev/null 2>&1 || true
    systemctl reload ssh >/dev/null 2>&1 || systemctl reload sshd >/dev/null 2>&1 || true
    log_ok "SSH vorbereitet (Konto $SVC_USER: nur Schluessel, kein Terminal)"
}

ensure_sudoers() {
    local v list=""
    for v in status manifest push export export-all step-down fence ping sync-mode-auto sync-mode-manual; do
        list="${list:+$list, }$BIN _remote $v"
    done
    local tmp; tmp="$(mktemp)"
    {
        echo "# RIMPERIO-Cluster: der Partner darf genau diese Befehle - sonst nichts."
        echo "Defaults:$SVC_USER !requiretty"
        echo "Defaults:$SVC_USER env_reset"
        echo "$SVC_USER ALL=(root) NOPASSWD: $list"
    } > "$tmp"
    visudo -cf "$tmp" >/dev/null 2>&1 || { rm -f "$tmp"; die "sudoers-Regel ungueltig."; }
    install -m 440 -o root -g root "$tmp" "$SUDOERS"; rm -f "$tmp"
}

ensure_sysctl() {
    printf '%s\n' "# RIMPERIO-Cluster: HAProxy darf auf die Cluster-IP lauschen, auch wenn sie" \
        "# gerade beim Partner liegt - dann ist er beim Umschalten sofort bereit." \
        "net.ipv4.ip_nonlocal_bind = 1" | write_atomic "$SYSCTL_CONF" 644
    sysctl -q -p "$SYSCTL_CONF" >/dev/null 2>&1 || sysctl -q -w net.ipv4.ip_nonlocal_bind=1 >/dev/null
}

ensure_units() {
    printf '%s\n' \
        "[Unit]" \
        "Description=RIMPERIO-Cluster: Datenbank nach dem Start abschotten, bis die Rolle feststeht" \
        "DefaultDependencies=no" \
        "Before=docker.service" \
        "After=local-fs.target" \
        "" \
        "[Service]" \
        "Type=oneshot" \
        "ExecStart=$BIN boot" \
        "RemainAfterExit=yes" \
        "" \
        "[Install]" \
        "WantedBy=multi-user.target" | write_atomic "$UNIT_BOOT" 644
    printf '%s\n' \
        "[Unit]" \
        "Description=RIMPERIO-Cluster: Rollen, Failover und Abgleich" \
        "After=docker.service network-online.target" \
        "Wants=network-online.target" \
        "Requires=docker.service" \
        "" \
        "[Service]" \
        "Type=simple" \
        "ExecStart=$BIN daemon" \
        "Restart=always" \
        "RestartSec=3" \
        "" \
        "[Install]" \
        "WantedBy=multi-user.target" | write_atomic "$UNIT_DAEMON" 644
    systemctl daemon-reload
    systemctl enable rimperio-cluster-boot.service >/dev/null 2>&1
    systemctl enable rimperio-cluster.service >/dev/null 2>&1
}

ensure_keys() {
    mkdir -p "$CONF_DIR" "$LINK_DIR" "$PG_SECRET_DIR"
    chmod 700 "$CONF_DIR" "$PG_SECRET_DIR"
    [ -f "$CTL_KEY" ] || ssh-keygen -q -t ed25519 -N '' -C "rimperio-cluster-ctl@$(cget NODE_NAME)" -f "$CTL_KEY"
    [ -f "$LINK_DIR/id_ed25519" ] || ssh-keygen -q -t ed25519 -N '' -C "rimperio-cluster-link@$(cget NODE_NAME)" -f "$LINK_DIR/id_ed25519"
    chown -R "$LINK_UID:$LINK_UID" "$LINK_DIR"; chmod 700 "$LINK_DIR"; chmod 600 "$LINK_DIR/id_ed25519"
    [ -f /etc/ssh/ssh_host_ed25519_key.pub ] || ssh-keygen -q -A
}

host_pubkey() { cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub; }
host_fingerprint() { ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | awk '{print $2}'; }

# authorized_keys fuer das Konto: Steuerschluessel (nur der erzwungene Befehl)
# und Tunnelschluessel (nur die zwei Ports) des Partners, nur von seinen Adressen.
write_authorized_keys() {
    local ctl="$1" link="$2" from=""
    [ -n "$(cget PEER_FROM)" ] && from="from=\"$(cget PEER_FROM)\","
    {
        echo "# RIMPERIO-Cluster - von rimperio-cluster geschrieben"
        echo "${from}restrict,command=\"$BIN _ssh\" $ctl"
        echo "${from}restrict,port-forwarding,permitopen=\"127.0.0.1:$(env_get DB_HOST_PORT 5432)\",permitopen=\"127.0.0.1:$(cget API_PORT 18000)\",command=\"/bin/false\" $link"
    } | write_atomic "$SVC_HOME/.ssh/authorized_keys" 644
    chown root:root "$SVC_HOME/.ssh/authorized_keys"
}

# ssh_config fuer Steuerung (root) und Tunnel (Container), Host-Schluessel fest.
write_ssh_configs() {
    local peer_hostkey="$1"
    printf 'rimperio-peer %s\n' "$peer_hostkey" | write_atomic "$KNOWN_HOSTS" 600
    local common="    HostName $(cget PEER_ADDR)
    Port $(cget PEER_SSH_PORT 22)
    User $SVC_USER
    IdentitiesOnly yes
    HostKeyAlias rimperio-peer
    StrictHostKeyChecking yes
    UpdateHostKeys no
    CheckHostIP no
    HostKeyAlgorithms ssh-ed25519
    PubkeyAcceptedAlgorithms ssh-ed25519
    BatchMode yes
    PasswordAuthentication no
    KbdInteractiveAuthentication no
    ForwardAgent no
    ForwardX11 no
    ConnectTimeout 5
    ServerAliveInterval 5
    ServerAliveCountMax 3
    LogLevel ERROR"
    {
        echo "Host rimperio-peer"
        echo "$common"
        echo "    IdentityFile $CTL_KEY"
        echo "    UserKnownHostsFile $KNOWN_HOSTS"
        echo "    ControlMaster auto"
        echo "    ControlPath $RUN_DIR/ctl-%C"
        echo "    ControlPersist 120"
    } | write_atomic "$SSH_CONFIG" 600
    {
        echo "Host rimperio-peer"
        echo "$common"
        echo "    IdentityFile /link/id_ed25519"
        echo "    UserKnownHostsFile /link/known_hosts"
        echo "    ExitOnForwardFailure yes"
    } | write_atomic "$LINK_DIR/ssh_config" 600
    printf 'rimperio-peer %s\n' "$peer_hostkey" | write_atomic "$LINK_DIR/known_hosts" 600
    chown -R "$LINK_UID:$LINK_UID" "$LINK_DIR"
}

write_pg_secrets() {
    printf '%s\n' "$1" | write_atomic "$PG_SECRET_DIR/repl_password" 600
    printf '%s\n' "$(cget NODE_NAME)" | write_atomic "$PG_SECRET_DIR/node_name" 600
    printf '%s\n' "$(slot_for "$(cget NODE_NAME)")" | write_atomic "$PG_SECRET_DIR/slot_name" 600
}

# keepalived: VRRP per Unicast auf der LAN-Schnittstelle (dort liegt auch die
# VIP - so kann sie nie auf beiden Knoten zugleich im LAN stehen).
write_keepalived() {
    mkdir -p /etc/keepalived
    [ -f "$KEEPALIVED_CONF" ] && ! grep -q 'rimperio-cluster' "$KEEPALIVED_CONF" && cp -p "$KEEPALIVED_CONF" "$KEEPALIVED_CONF.rimperio-bak"
    local prio=100; [ "$(cget NODE_ID)" = "1" ] && prio=150
    cat <<EOF | write_atomic "$KEEPALIVED_CONF" 644
# RIMPERIO-Cluster - von rimperio-cluster geschrieben. Aendern: rimperio-cluster setup
global_defs {
    router_id rimperio_$(cget NODE_NAME)
    script_user root
    enable_script_security
    vrrp_garp_master_delay 1
    vrrp_garp_master_repeat 5
    vrrp_garp_master_refresh 60
    vrrp_garp_master_refresh_repeat 2
}

# Knoten gesund? Netz, Gateway, Docker. Schnell: 3 x 2 s.
vrrp_script chk_node {
    script "$BIN check node"
    interval 2
    timeout 6
    fall 3
    rise 3
}

# RIMPERIO auf diesem Knoten erreichbar? Bewusst traege (1 min), damit ein
# Neustart des Backends die Cluster-IP nicht sinnlos wandern laesst.
vrrp_script chk_app {
    script "$BIN check app"
    interval 5
    timeout 8
    fall 12
    rise 2
}

vrrp_instance RIMPERIO {
    state BACKUP
    nopreempt
    interface $(cget LAN_IF)
    virtual_router_id $(cget VRID)
    priority $prio
    advert_int 1
    unicast_src_ip $(cget LAN_IP)
    unicast_peer {
        $(cget PEER_LAN_IP)
    }
    check_unicast_src
    track_interface {
        $(cget LAN_IF)
    }
    track_script {
        chk_node
        chk_app
    }
    virtual_ipaddress {
        $(cget VIP)/$(cget VIP_PREFIX) dev $(cget LAN_IF) label $(cget LAN_IF):rcl
    }
    notify "$BIN vrrp-notify"
}
EOF
}

# HAProxy auf der Cluster-IP. Die Weboberflaeche jedes Knotens bekommt die
# echte Client-IP per PROXY-Protokoll; die Gesundheit prueft Port 8099.
write_haproxy() {
    mkdir -p /etc/haproxy
    [ -f "$HAPROXY_CONF" ] && ! grep -q 'rimperio-cluster' "$HAPROXY_CONF" && cp -p "$HAPROXY_CONF" "$HAPROXY_CONF.rimperio-bak"
    local mode balance peer_flag http_port https_port check_port local_ip peer_ip
    mode="$(cget MODE)"; http_port="$(cget HTTP_PORT 80)"; https_port="$(cget HTTPS_PORT 443)"
    check_port="$(cget CHECK_PORT 8099)"; local_ip="$(cget LAN_IP)"; peer_ip="$(cget PEER_LAN_IP)"
    if [ "$mode" = "active-active" ]; then
        balance="balance source
    hash-type consistent"
        peer_flag=""
    else
        balance="balance first"
        peer_flag=" backup"
    fi
    cat <<EOF | write_atomic "$HAPROXY_CONF" 644
# RIMPERIO-Cluster - von rimperio-cluster geschrieben. Aendern: rimperio-cluster setup
# Modus: $mode
global
    log /dev/log local0 notice
    maxconn 20000
    user haproxy
    group haproxy
    stats socket /run/haproxy/admin.sock mode 600 level admin
    stats timeout 30s

defaults
    mode tcp
    log global
    option tcplog
    option dontlognull
    option redispatch
    retries 2
    timeout connect 5s
    timeout client 1h
    timeout server 1h
    timeout tunnel 1h
    timeout check 3s

frontend rimperio_https
    bind $(cget VIP):$https_port
    default_backend rimperio_https

frontend rimperio_http
    bind $(cget VIP):$http_port
    # Port 80 (auch Let's Encrypt): bevorzugt der Leader, sonst wer gesund ist.
    use_backend rimperio_http_leader if { nbsrv(rimperio_http_leader) gt 0 }
    default_backend rimperio_http_any

backend rimperio_https
    $balance
    option httpchk
    http-check send meth GET uri /api/health ver HTTP/1.1 hdr Host rimperio-cluster
    http-check expect status 200
    default-server inter 2s fall 3 rise 2 on-marked-down shutdown-sessions send-proxy-v2 check port $check_port
    server $(cget NODE_NAME) $local_ip:$https_port
    server $(cget PEER_NAME) $peer_ip:$https_port$peer_flag

backend rimperio_http_leader
    balance first
    option httpchk
    http-check send meth GET uri /api/cluster/leader ver HTTP/1.1 hdr Host rimperio-cluster
    http-check expect status 200
    default-server inter 2s fall 2 rise 2 on-marked-down shutdown-sessions send-proxy-v2 check port $check_port
    server $(cget NODE_NAME) $local_ip:$http_port
    server $(cget PEER_NAME) $peer_ip:$http_port

backend rimperio_http_any
    $balance
    option httpchk
    http-check send meth GET uri /api/health ver HTTP/1.1 hdr Host rimperio-cluster
    http-check expect status 200
    default-server inter 2s fall 3 rise 2 on-marked-down shutdown-sessions send-proxy-v2 check port $check_port
    server $(cget NODE_NAME) $local_ip:$http_port
    server $(cget PEER_NAME) $peer_ip:$http_port$peer_flag
EOF
    haproxy -c -f "$HAPROXY_CONF" >/dev/null 2>"$STATE_DIR/haproxy.err" \
        || die "HAProxy-Konfiguration ungueltig: $(tail -n3 "$STATE_DIR/haproxy.err")"
}

# .env fuer den Cluster: Overlay einbinden, knoteneigene Werte setzen.
apply_env_cluster() {
    local cf; cf="$(env_get COMPOSE_FILE)"
    [ -z "$cf" ] && cf="docker-compose.yml"
    [[ ":$cf:" == *":$OVERLAY:"* ]] || cf="$cf:$OVERLAY"
    env_set COMPOSE_FILE "$cf"
    env_set PUBLISH_IP "$(cget LAN_IP)"
    env_set RIMPERIO_CLUSTER true
    env_set CLUSTER_API_PORT "$(cget API_PORT 18000)"
    env_set CLUSTER_CHECK_PORT "$(cget CHECK_PORT 8099)"
    env_set CLUSTER_PEER_DB_PORT "$(cget PEER_DB_PORT 5432)"
    env_set CLUSTER_PEER_API_PORT "$(cget PEER_API_PORT 18000)"
    env_set CLUSTER_SHARE_DIR "$SHARE"
    env_set CLUSTER_LINK_DIR "$LINK_DIR"
    env_set CLUSTER_PG_SECRET_DIR "$PG_SECRET_DIR"
}

prepare_dirs() {
    mkdir -p "$STATE_DIR" "$SHARE" "$SHARE/requests" "$SYNC_DIR" "$RUN_DIR"
    chmod 711 "$STATE_DIR"; chmod 755 "$SHARE"; chmod 700 "$SHARE/requests"; chmod 700 "$SYNC_DIR" "$RUN_DIR"
}

start_ha_services() {
    systemctl enable haproxy >/dev/null 2>&1; systemctl restart haproxy || die "HAProxy startet nicht (journalctl -u haproxy)."
    systemctl enable keepalived >/dev/null 2>&1; systemctl restart keepalived || die "keepalived startet nicht (journalctl -u keepalived)."
    systemctl restart rimperio-cluster.service
}

# ===========================================================================
# Assistent
# ===========================================================================
ask() {  # ask VAR "Frage" "Vorgabe"
    local __n="$1" p="$2" d="${3:-}" a=""
    if [ -n "$d" ]; then read -r -p "  $p [$d]: " a </dev/tty || true; else read -r -p "  $p: " a </dev/tty || true; fi
    [ -z "$a" ] && a="$d"
    printf -v "$__n" '%s' "$a"
}
ask_valid() {  # ask_valid VAR "Frage" "Vorgabe" PRUEFFUNKTION "Fehlertext"
    local __n="$1" v=""
    while :; do
        ask v "$2" "$3"
        "$4" "$v" && break
        log_warn "$5"
    done
    printf -v "$__n" '%s' "$v"
}
ask_secret_in() {
    local __n="$1" v=""
    read -r -s -p "  $2 (Eingabe unsichtbar): " v </dev/tty || true; echo "" >&2
    printf -v "$__n" '%s' "$v"
}
yes_no() {
    local a="" d="${2:-n}" hint="j/N"; [ "$d" = "j" ] && hint="J/n"
    read -r -p "  $1 [$hint]: " a </dev/tty || true
    [ -z "$a" ] && a="$d"
    [[ "$a" =~ ^[jJyY] ]]
}
heading() { echo "" >&2; echo -e "${BOLD}$1${NC}" >&2; echo -e "${DIM}$(printf '%*s' "${#1}" '' | tr ' ' -)${NC}" >&2; }

iface_ip() { ip -o -4 addr show dev "$1" scope global 2>/dev/null | awk '{print $4; exit}'; }
default_iface() { ip -4 route show default 2>/dev/null | awk '{print $5; exit}'; }
default_gw() { ip -4 route show default 2>/dev/null | awk '{print $3; exit}'; }
valid_iface() { [ -n "$1" ] && [ -d "/sys/class/net/$1" ] && [ -n "$(iface_ip "$1")" ]; }
valid_mode_choice() { [[ "$1" =~ ^[12]$ ]]; }
valid_ssh_port() { valid_port "$1"; }
valid_vrid() { [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge 1 ] && [ "$1" -le 255 ]; }
valid_node_name() { valid_name "$1"; }
valid_peer() { valid_host "$1"; }

show_ifaces() {
    echo "  Netzwerkkarten auf diesem Rechner:" >&2
    ip -o -4 addr show scope global | awk '{printf "    %-12s %s\n", $2, $4}' >&2
}

ask_network() {  # fragt NIC-Aufteilung, LAN und Sync ab
    heading "Netzwerk"
    show_ifaces
    echo "" >&2
    echo "  Wie sind die Aufgaben auf die Netzwerkkarten verteilt?" >&2
    echo "    1) Eine NIC fuer alles  - Zugriff, Cluster-IP und Abgleich (Standard)" >&2
    echo "    2) Eigene NIC je Aufgabe - Zugriff/Internet auf der einen, der Abgleich" >&2
    echo "       zwischen den Knoten auf einer eigenen (Appliance, Direktkabel, VLAN)" >&2
    local c; ask_valid c "Auswahl" "1" valid_mode_choice "Bitte 1 oder 2."
    local lan_if; ask_valid lan_if "NIC fuer Zugriff und Cluster-IP" "$(default_iface)" valid_iface "Diese NIC gibt es nicht oder sie hat keine IPv4-Adresse."
    local cidr; cidr="$(iface_ip "$lan_if")"
    conf_set LAN_IF "$lan_if"; conf_set LAN_IP "${cidr%/*}"; conf_set LAN_PREFIX "${cidr#*/}"
    if [ "$c" = "2" ]; then
        local sync_if
        while :; do
            ask_valid sync_if "NIC fuer den Abgleich (Cluster-Sync)" "" valid_iface "Diese NIC gibt es nicht oder sie hat keine IPv4-Adresse."
            [ "$sync_if" != "$lan_if" ] && break
            log_warn "Das ist dieselbe NIC wie fuer den Zugriff - dann bitte '1' waehlen."
        done
        cidr="$(iface_ip "$sync_if")"
        conf_set NIC_LAYOUT split; conf_set SYNC_IF "$sync_if"; conf_set SYNC_IP "${cidr%/*}"
    else
        conf_set NIC_LAYOUT single; conf_set SYNC_IF "$lan_if"; conf_set SYNC_IP "$(cget LAN_IP)"
    fi
    echo "" >&2
    echo "  Pruefziele: Ein Knoten, der keines davon erreicht, gibt die Cluster-IP ab." >&2
    echo "  Mehrere mit Leerzeichen trennen. Leer = nur die Netzwerkverbindung pruefen." >&2
    local gw; ask gw "Pruefziele" "$(default_gw)"
    local t ok=""
    for t in $gw; do valid_ipv4 "$t" && ok="$ok $t"; done
    conf_set GW_TARGETS "${ok# }"
    if [ -n "$(cget GW_TARGETS)" ] && ! gateway_ok; then
        log_warn "Keines der Pruefziele antwortet gerade auf Ping. Ohne Antwort wuerde dieser Knoten nie Cluster-IP-Halter."
        yes_no "Trotzdem so lassen?" "n" || { conf_set GW_TARGETS ""; log_info "Pruefziele entfernt."; }
    fi
}

ask_mode() {
    heading "Betriebsart"
    echo "  1) active-passive  Ein Knoten bedient die Cluster-IP, der andere steht bereit." >&2
    echo "                     Am stabilsten - empfohlen." >&2
    echo "  2) active-active   Der Loadbalancer verteilt auf beide Knoten (jeder Client bleibt" >&2
    echo "                     bei seinem Knoten). Schreibende Aufrufe landen immer beim Leader." >&2
    local c; ask_valid c "Auswahl" "1" valid_mode_choice "Bitte 1 oder 2."
    [ "$c" = "2" ] && conf_set MODE active-active || conf_set MODE active-passive
}

ask_sync_mode() {
    heading "Abgleich der Konfiguration"
    echo "  Die Datenbank wird immer sofort repliziert. Hier geht es um Dateien:" >&2
    echo "  Schluessel, Zertifikate, .env-Werte, Branding, Zusatzdienste." >&2
    echo "    1) automatisch  - jede erkannte Aenderung geht sofort zum Partner (empfohlen)" >&2
    echo "    2) von Hand     - erst auf Knopfdruck (Oberflaeche oder rimperio-cluster sync)" >&2
    local c; ask_valid c "Auswahl" "1" valid_mode_choice "Bitte 1 oder 2."
    [ "$c" = "2" ] && conf_set SYNC_MODE manual || conf_set SYNC_MODE auto
}

check_rimperio_installed() {
    [ -f "$INSTALL_DIR/docker-compose.yml" ] && [ -f "$INSTALL_DIR/.env" ] \
        || die "In $INSTALL_DIR ist kein RIMPERIO installiert. Zuerst installieren (setup.sh -> 1)."
    local pw; pw="$(env_get DB_PASSWORD)"
    [[ "$pw" =~ ^[A-Za-z0-9]+$ ]] || die "DB_PASSWORD in $INSTALL_DIR/.env enthaelt Sonderzeichen - im Cluster nur Buchstaben und Ziffern (Verbindungs-URL)."
    [ "${#pw}" -ge "$MIN_SECRET_LEN" ] || die "DB_PASSWORD ist kuerzer als $MIN_SECRET_LEN Zeichen - bitte zuerst ersetzen."
}

wizard_common_prechecks() {
    need_root
    have docker || die "Docker fehlt."
    check_compose_version
    have ip || die "Das Programm 'ip' (iproute2) fehlt."
}

wait_container_up() {
    local i
    for ((i = 0; i < 90; i++)); do container_running "$1" && return 0; sleep 1; done
    return 1
}

# --- Erster Knoten -----------------------------------------------------------
cmd_init() {
    heading "Neuen Cluster anlegen - dieser Rechner wird Knoten 1"
    C=()
    resolve_install_dir
    local d; ask d "RIMPERIO-Verzeichnis" "$INSTALL_DIR"; INSTALL_DIR="${d%/}"
    check_rimperio_installed
    load_runtime
    conf_set INSTALL_DIR "$INSTALL_DIR"
    local name; ask_valid name "Name dieses Knotens (a-z, 0-9, _)" "$(hostname -s | tr 'A-Z-' 'a-z_' | tr -cd 'a-z0-9_' | cut -c1-31)" valid_node_name "Kleinbuchstaben, Ziffern, _ (max. 31)."
    conf_set NODE_NAME "$name"; conf_set NODE_ID 1
    ask_mode
    ask_network
    heading "Cluster-IP"
    echo "  Die gemeinsame Adresse. Sie muss im selben Netz liegen wie $(cget LAN_IP)/$(cget LAN_PREFIX)" >&2
    echo "  und darf noch nicht vergeben sein." >&2
    local vip
    while :; do
        ask vip "Cluster-IP" ""
        if ! valid_ipv4 "$vip"; then log_warn "Keine gueltige IPv4-Adresse."; continue; fi
        if ! same_subnet "$vip" "$(cget LAN_IP)" "$(cget LAN_PREFIX)"; then
            log_warn "Liegt nicht im Netz $(cget LAN_IP)/$(cget LAN_PREFIX). Zu Beginn muessen beide Knoten und die Cluster-IP im selben Netz liegen (siehe docs/cluster/README.md - Plan: verschiedene Netze)."
            continue
        fi
        if [ "$vip" = "$(cget LAN_IP)" ]; then log_warn "Das ist die eigene Adresse dieses Knotens."; continue; fi
        if ping -c2 -W1 "$vip" >/dev/null 2>&1; then log_warn "$vip antwortet schon - Adresse ist vergeben."; continue; fi
        break
    done
    conf_set VIP "$vip"; conf_set VIP_PREFIX "$(cget LAN_PREFIX)"
    local vrid; ask_valid vrid "VRRP-Kennung (1-255, im Netz eindeutig)" "$(( ($(ip_to_int "$vip") % 200) + 20 ))" valid_vrid "Zahl von 1 bis 255."
    conf_set VRID "$vrid"
    ask_sync_mode
    local sshp; ask_valid sshp "SSH-Port dieses Knotens (fuer den Partner)" "$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || echo 22)" valid_ssh_port "Port 1-65535."
    conf_set SSH_PORT "${sshp:-22}"
    conf_set CLUSTER_ID "rc$(gen_secret 10 | tr 'A-Z' 'a-z')"
    conf_set API_PORT 18000; conf_set CHECK_PORT 8099
    conf_set HTTP_PORT "$(env_get HTTP_PORT 80)"; conf_set HTTPS_PORT "$(env_get HTTPS_PORT 443)"
    conf_set AUTO_FOLLOW_UPDATE yes

    heading "Zusammenfassung"
    echo "  Knoten 1:      $(cget NODE_NAME)  $(cget LAN_IP)  (Abgleich ueber $(cget SYNC_IF) $(cget SYNC_IP))" >&2
    echo "  Betriebsart:   $(cget MODE)" >&2
    echo "  Cluster-IP:    $(cget VIP)/$(cget VIP_PREFIX)  VRID $(cget VRID)" >&2
    echo "  Abgleich:      $(cget SYNC_MODE)" >&2
    echo "" >&2
    echo "  Es werden installiert/eingerichtet: keepalived, HAProxy, ein SSH-Konto" >&2
    echo "  '$SVC_USER' (nur Schluessel), sudo-Regel, systemd-Dienste. RIMPERIO wird mit der" >&2
    echo "  Cluster-Erweiterung neu gestartet (kurze Unterbrechung)." >&2
    yes_no "Einrichten?" "j" || die "Abgebrochen - nichts geaendert."

    ensure_packages
    prepare_dirs
    install_bin
    ensure_service_user
    ensure_keys
    ensure_sshd
    ensure_sudoers
    ensure_sysctl
    conf_save

    local repl; repl="$(gen_secret 48)"
    write_pg_secrets "$repl"
    set_role_file primary
    node_state_set last_role primary
    apply_env_cluster
    log_info "Starte RIMPERIO mit Cluster-Erweiterung neu ..."
    compose up -d --build --remove-orphans >/dev/null || die "docker compose up fehlgeschlagen - Ausgabe: cd $INSTALL_DIR && docker compose up -d"
    wait_pg_ready 120 || die "PostgreSQL kommt nicht hoch (docker logs $PG_C)."
    ensure_repl_user || die "Replikationskonto nicht angelegt."
    ensure_units
    systemctl restart rimperio-cluster.service

    # Beitrittscode: einmalig, 2 Stunden gueltig, gespeichert nur als Abdruck.
    local token; token="$(gen_secret 32)"
    printf 'hash=%s\nexpires=%s\n' "$(printf '%s' "$token" | sha256sum | cut -d' ' -f1)" "$(( $(now) + 7200 ))" \
        | write_atomic "$STATE_DIR/join-token" 600
    event "setup" "Cluster $(cget CLUSTER_ID) angelegt, Knoten 1 = $(cget NODE_NAME)"

    echo ""
    echo -e "${GREEN}${BOLD}Knoten 1 ist bereit.${NC}"
    echo ""
    echo "  Jetzt auf dem zweiten Rechner (RIMPERIO dort in derselben Version installiert):"
    echo ""
    echo -e "    ${GREEN}sudo rimperio-cluster setup${NC}   -> 2) Einem Cluster beitreten"
    echo "    (oder: curl -sSL .../server/setup.sh | sudo bash -> Cluster)"
    echo ""
    echo "  Dort gefragt wird:"
    echo "    Adresse dieses Knotens:  $(cget SYNC_IP)  (oder sein DNS-Name)"
    echo "    SSH-Port:                $(cget SSH_PORT)"
    echo -e "    Beitrittscode:           ${BOLD}$token${NC}   (2 Stunden gueltig, einmalig)"
    echo "    Fingerabdruck SSH:       $(host_fingerprint)"
    echo ""
    echo "  Den Fingerabdruck beim Beitreten vergleichen - stimmt er nicht, abbrechen."
    echo "  Neuer Code: sudo rimperio-cluster join-code"
    echo ""
}

cmd_join_code() {
    need_root; need_cluster
    [ "$(cget NODE_ID)" = "1" ] || die "Beitrittscodes gibt Knoten 1 aus."
    [ -z "$(cget PEER_ADDR)" ] || die "Es ist bereits ein Partner beigetreten ($(cget PEER_NAME)). Erst 'rimperio-cluster leave' auf dem Partner."
    local token; token="$(gen_secret 32)"
    printf 'hash=%s\nexpires=%s\n' "$(printf '%s' "$token" | sha256sum | cut -d' ' -f1)" "$(( $(now) + 7200 ))" \
        | write_atomic "$STATE_DIR/join-token" 600
    echo "Beitrittscode: $token  (2 Stunden gueltig)"
    echo "Fingerabdruck SSH: $(host_fingerprint)"
}

# --- Auf Knoten 1, aufgerufen vom Beitretenden per SSH ------------------------
cmd_accept_join() {
    need_root
    conf_load || die "Hier ist kein Cluster angelegt."
    load_runtime
    [ "$(cget NODE_ID)" = "1" ] || die "Dieser Knoten nimmt keine Beitritte an."
    [ -z "$(cget PEER_ADDR)" ] || die "Es ist bereits ein Partner beigetreten."
    local raw; raw="$(printf '%s' "${1:-}" | base64 -d 2>/dev/null)" || die "Anfrage unlesbar."
    local nonce="${2:-}"
    [[ "$nonce" =~ ^[A-Za-z0-9]{24}$ ]] || die "Anfrage unvollstaendig."
    declare -A R=()
    local line
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_]+)=(.*)$ ]] && R[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"
    done <<<"$raw"
    # Beitrittscode pruefen: Abdruck, Ablauf, einmalig.
    local th te
    th="$(sed -n 's/^hash=//p' "$STATE_DIR/join-token" 2>/dev/null)"
    te="$(sed -n 's/^expires=//p' "$STATE_DIR/join-token" 2>/dev/null)"
    [ -n "$th" ] && [ "$(now)" -le "${te:-0}" ] || die "Kein gueltiger Beitrittscode (abgelaufen?). Neuen holen: rimperio-cluster join-code"
    [ "$(printf '%s' "${R[token]:-}" | sha256sum | cut -d' ' -f1)" = "$th" ] || { event "security" "Beitritt mit falschem Code abgelehnt"; die "Beitrittscode falsch."; }
    rm -f "$STATE_DIR/join-token"
    # Eingaben pruefen - nichts davon wird ungeprueft verwendet.
    valid_name "${R[name]:-}" || die "Ungueltiger Knotenname."
    [ "${R[name]}" != "$(cget NODE_NAME)" ] || die "Beide Knoten heissen ${R[name]} - bitte einen anderen Namen waehlen."
    valid_ipv4 "${R[lan_ip]:-}" && valid_ipv4 "${R[sync_ip]:-}" || die "Ungueltige Adressen."
    valid_port "${R[ssh_port]:-}" && valid_port "${R[db_port]:-}" && valid_port "${R[api_port]:-}" || die "Ungueltige Ports."
    valid_pubkey "${R[ctl_key]:-}" && valid_pubkey "${R[link_key]:-}" || die "Ungueltige Schluessel."
    [[ "${R[host_key]:-}" =~ ^ssh-ed25519\ [A-Za-z0-9+/]{60,80}={0,2}$ ]] || die "Ungueltiger Host-Schluessel."
    local myver; myver="$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")"
    [ "${R[version]:-}" = "$myver" ] || die "Versionen unterschiedlich: hier $myver, dort ${R[version]:-?}. Erst angleichen (install.sh update)."
    same_subnet "${R[lan_ip]}" "$(cget LAN_IP)" "$(cget LAN_PREFIX)" \
        || die "${R[lan_ip]} liegt nicht im Netz $(cget LAN_IP)/$(cget LAN_PREFIX). Zu Beginn muessen beide Knoten im selben Netz liegen."

    conf_set PEER_NAME "${R[name]}"
    conf_set PEER_LAN_IP "${R[lan_ip]}"
    conf_set PEER_SYNC_IP "${R[sync_ip]}"
    conf_set PEER_ADDR "${R[sync_ip]}"
    conf_set PEER_SSH_PORT "${R[ssh_port]}"
    conf_set PEER_DB_PORT "${R[db_port]}"
    conf_set PEER_API_PORT "${R[api_port]}"
    local from="${R[sync_ip]}"; [ "${R[lan_ip]}" != "${R[sync_ip]}" ] && from="$from,${R[lan_ip]}"
    conf_set PEER_FROM "$from"
    conf_save

    write_authorized_keys "${R[ctl_key]}" "${R[link_key]}"
    write_ssh_configs "${R[host_key]}"
    apply_env_cluster
    ensure_slot_local
    write_keepalived
    write_haproxy
    compose up -d --remove-orphans >/dev/null 2>&1 || true
    start_ha_services
    event "setup" "Knoten 2 ${R[name]} (${R[lan_ip]}) ist beigetreten"

    local repl; repl="$(tr -d '[:space:]' < "$PG_SECRET_DIR/repl_password")"
    local resp
    resp="$(printf '%s\n' \
        "cluster_id=$(cget CLUSTER_ID)" "mode=$(cget MODE)" "vip=$(cget VIP)" "vip_prefix=$(cget VIP_PREFIX)" \
        "vrid=$(cget VRID)" "sync_mode=$(cget SYNC_MODE)" "name=$(cget NODE_NAME)" "lan_ip=$(cget LAN_IP)" \
        "sync_ip=$(cget SYNC_IP)" "ssh_port=$(cget SSH_PORT 22)" "db_port=$(env_get DB_HOST_PORT 5432)" \
        "api_port=$(cget API_PORT 18000)" "check_port=$(cget CHECK_PORT 8099)" \
        "http_port=$(cget HTTP_PORT 80)" "https_port=$(cget HTTPS_PORT 443)" \
        "ctl_key=$(cat "$CTL_KEY.pub")" "link_key=$(cat "$LINK_DIR/id_ed25519.pub")" \
        "host_key=$(host_pubkey)" "repl_password=$repl" "version=$myver" | base64 -w0)"
    # Antwort (enthaelt das Replikationspasswort) nicht auf den Bildschirm,
    # sondern in eine Datei, die nur das anmeldende Konto lesen kann. Der
    # Beitretende holt sie ueber dieselbe SSH-Verbindung ab und loescht sie.
    local owner="${SUDO_USER:-root}" out="/tmp/rimperio-join-$nonce"
    ( set -C; umask 077; printf '%s\n' "$resp" > "$out" ) || die "Antwortdatei nicht anlegbar."
    chown "$owner" "$out" 2>/dev/null || true
    # Nicht abgeholt? Nach 10 Minuten weg.
    systemd-run --on-active=600 --collect --quiet rm -f "$out" >/dev/null 2>&1 || true
    log_ok "Knoten ${R[name]} aufgenommen - die Einrichtung geht auf Knoten 2 weiter."
}

# --- Zweiter Knoten ----------------------------------------------------------
cmd_join() {
    heading "Einem Cluster beitreten - dieser Rechner wird Knoten 2"
    C=()
    resolve_install_dir
    local d; ask d "RIMPERIO-Verzeichnis" "$INSTALL_DIR"; INSTALL_DIR="${d%/}"
    check_rimperio_installed
    load_runtime
    conf_set INSTALL_DIR "$INSTALL_DIR"
    local name; ask_valid name "Name dieses Knotens (a-z, 0-9, _)" "$(hostname -s | tr 'A-Z-' 'a-z_' | tr -cd 'a-z0-9_' | cut -c1-31)" valid_node_name "Kleinbuchstaben, Ziffern, _ (max. 31)."
    conf_set NODE_NAME "$name"; conf_set NODE_ID 2
    ask_network

    heading "Knoten 1"
    echo "  Adresse als IP oder DNS-Name - ueber diese Adresse laeuft spaeter der Abgleich (SSH)." >&2
    local peer; ask_valid peer "Adresse von Knoten 1" "" valid_peer "IP-Adresse oder Hostname."
    local pport; ask_valid pport "SSH-Port von Knoten 1" "22" valid_ssh_port "Port 1-65535."
    local admin; ask admin "Anmeldung auf Knoten 1 (Konto mit sudo, nur fuer diesen einen Schritt)" "root"
    [[ "$admin" =~ ^[a-z_][a-z0-9_.-]{0,31}$ ]] || die "Ungueltiger Kontoname."
    local token=""
    while :; do
        ask_secret_in token "Beitrittscode von Knoten 1"
        valid_secret "$token" && break
        log_warn "Der Code hat mindestens $MIN_SECRET_LEN Zeichen (Buchstaben und Ziffern)."
    done
    local sshp; ask_valid sshp "SSH-Port DIESES Knotens (fuer Knoten 1)" "$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || echo 22)" valid_ssh_port "Port 1-65535."
    conf_set SSH_PORT "$sshp"
    conf_set API_PORT 18000; conf_set CHECK_PORT 8099

    echo "" >&2
    echo -e "  ${YELLOW}${BOLD}Achtung:${NC} Die Daten von RIMPERIO auf DIESEM Rechner (Logs, Geraete," >&2
    echo "  Einstellungen) werden durch die des Clusters ersetzt. Die Schluessel und" >&2
    echo "  Passwoerter in $INSTALL_DIR/.env uebernimmt dieser Knoten von Knoten 1." >&2
    yes_no "Beitreten?" "n" || die "Abgebrochen - nichts geaendert."

    ensure_packages
    prepare_dirs
    install_bin
    ensure_service_user
    ensure_keys
    ensure_sshd
    ensure_sudoers
    ensure_sysctl

    # Anfrage an Knoten 1. Einmalige Anmeldung mit dem Admin-Konto; der
    # Host-Schluessel wird dabei angezeigt und muss bestaetigt werden.
    local req
    req="$(printf '%s\n' "token=$token" "name=$(cget NODE_NAME)" "lan_ip=$(cget LAN_IP)" "sync_ip=$(cget SYNC_IP)" \
        "ssh_port=$(cget SSH_PORT)" "db_port=$(env_get DB_HOST_PORT 5432)" "api_port=$(cget API_PORT)" \
        "ctl_key=$(cat "$CTL_KEY.pub")" "link_key=$(cat "$LINK_DIR/id_ed25519.pub")" \
        "host_key=$(host_pubkey)" "version=$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")" | base64 -w0)"
    local nonce; nonce="$(gen_secret 24)"
    local remote_cmd="$BIN accept-join $req $nonce"
    [ "$admin" != "root" ] && remote_cmd="sudo $remote_cmd"
    local boot_dir; boot_dir="$(mktemp -d)"
    local sshopts=(-p "$pport" -o HostKeyAlias=rimperio-peer -o UserKnownHostsFile="$boot_dir/known_hosts"
        -o StrictHostKeyChecking=ask -o HostKeyAlgorithms=ssh-ed25519 -o ConnectTimeout=10
        -o ControlPath="$boot_dir/cm" -o ControlPersist=120)
    echo "" >&2
    log_info "Verbinde mit $admin@$peer:$pport - beim ersten Mal den Fingerabdruck mit dem von Knoten 1 vergleichen."
    # Erste Sitzung mit Terminal (Fingerabdruck, ggf. sudo-Passwort sichtbar),
    # die Antwort legt Knoten 1 in eine Datei, die nur das Admin-Konto lesen kann.
    if ! ssh -t "${sshopts[@]}" -o ControlMaster=yes "$admin@$peer" "$remote_cmd" </dev/tty; then
        ssh "${sshopts[@]}" -O exit "$admin@$peer" >/dev/null 2>&1 || true
        rm -rf "$boot_dir"
        die "Beitritt auf Knoten 1 fehlgeschlagen (siehe Meldung oben)."
    fi
    # Zweite Sitzung ueber dieselbe Verbindung - keine neue Anmeldung.
    local b64
    b64="$(ssh "${sshopts[@]}" -o ControlMaster=no "$admin@$peer" \
        "cat /tmp/rimperio-join-$nonce && rm -f /tmp/rimperio-join-$nonce" </dev/null | tr -d '[:space:]')"
    ssh "${sshopts[@]}" -O exit "$admin@$peer" >/dev/null 2>&1 || true
    local seen_key; seen_key="$(awk '{print $2" "$3}' "$boot_dir/known_hosts" | head -n1)"
    rm -rf "$boot_dir"
    [ -n "$b64" ] || die "Keine Antwort von Knoten 1."
    declare -A A=()
    local line
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_]+)=(.*)$ ]] && A[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"
    done < <(printf '%s' "$b64" | base64 -d)
    [ "${A[host_key]:-}" = "$seen_key" ] || die "Host-Schluessel von Knoten 1 passt nicht zu dem der Anmeldung - abgebrochen."
    valid_pubkey "${A[ctl_key]:-}" && valid_pubkey "${A[link_key]:-}" || die "Antwort von Knoten 1 ungueltig."
    valid_secret "${A[repl_password]:-}" || die "Antwort von Knoten 1 ungueltig (Replikationspasswort)."
    valid_name "${A[name]:-}" && valid_ipv4 "${A[lan_ip]:-}" && valid_ipv4 "${A[vip]:-}" || die "Antwort von Knoten 1 ungueltig."

    conf_set CLUSTER_ID "${A[cluster_id]}"; conf_set MODE "${A[mode]}"
    conf_set VIP "${A[vip]}"; conf_set VIP_PREFIX "${A[vip_prefix]}"; conf_set VRID "${A[vrid]}"
    conf_set SYNC_MODE "${A[sync_mode]}"; conf_set AUTO_FOLLOW_UPDATE yes
    conf_set PEER_NAME "${A[name]}"; conf_set PEER_LAN_IP "${A[lan_ip]}"; conf_set PEER_SYNC_IP "${A[sync_ip]}"
    conf_set PEER_ADDR "$peer"; conf_set PEER_SSH_PORT "$pport"
    conf_set PEER_DB_PORT "${A[db_port]}"; conf_set PEER_API_PORT "${A[api_port]}"
    conf_set HTTP_PORT "${A[http_port]}"; conf_set HTTPS_PORT "${A[https_port]}"
    local from="${A[sync_ip]}"; [ "${A[lan_ip]}" != "${A[sync_ip]}" ] && from="$from,${A[lan_ip]}"
    conf_set PEER_FROM "$from"
    same_subnet "$(cget VIP)" "$(cget LAN_IP)" "$(cget LAN_PREFIX)" \
        || die "Die Cluster-IP $(cget VIP) liegt nicht im Netz dieses Knotens."
    conf_save
    write_pg_secrets "${A[repl_password]}"
    write_authorized_keys "${A[ctl_key]}" "${A[link_key]}"
    write_ssh_configs "${A[host_key]}"
    [ "$(peer_ctl ping 15 </dev/null)" = "pong" ] || die "Steuerverbindung zu Knoten 1 klappt nicht (SSH als $SVC_USER)."
    log_ok "Verschluesselte Verbindung zu Knoten 1 steht."

    # Gemeinsame Konfiguration von Knoten 1 uebernehmen (Schluessel, .env ...).
    log_info "Uebernehme die Konfiguration von Knoten 1 ..."
    local w; w="$(mktemp -d "$SYNC_DIR/join.XXXXXX")"
    peer_ctl export-all 120 </dev/null > "$w/bundle" || die "Konfiguration nicht abrufbar."
    local err; err="$(receive_bundle "$w" < "$w/bundle")" || die "Paket von Knoten 1 abgelehnt: $err"
    apply_bundle "$w" force >/dev/null
    rm -rf "$w"
    apply_env_cluster

    log_info "Starte RIMPERIO als Knoten 2 und gleiche die Datenbank ab ..."
    set_role_file rebuild
    node_state_set last_role standby
    compose up -d --build --remove-orphans >/dev/null || die "docker compose up fehlgeschlagen."
    wait_container_up "$PG_C" || die "Postgres-Container startet nicht."
    wait_container_up "$PEER_C" || die "Tunnel-Container startet nicht."
    do_rejoin full || die "Abgleich der Datenbank fehlgeschlagen - Details: rimperio-cluster events"
    log_ok "Datenbank repliziert."

    write_keepalived
    write_haproxy
    ensure_units
    start_ha_services
    # Gemeinsamen Stand festhalten (beide Seiten).
    sync_run >/dev/null 2>&1 || true
    event "setup" "Cluster beigetreten als Knoten 2 ($(cget NODE_NAME))"

    echo ""
    echo -e "${GREEN}${BOLD}Der Cluster steht.${NC}"
    echo ""
    echo "  Cluster-IP:    http(s)://$(cget VIP)"
    echo "  Knoten 1:      http(s)://$(cget PEER_LAN_IP)  ($(cget PEER_NAME))"
    echo "  Knoten 2:      http(s)://$(cget LAN_IP)  ($(cget NODE_NAME))"
    echo "  Zustand:       sudo rimperio-cluster status   (oder RIMPERIO-Server -> Cluster)"
    echo ""
    echo "  Agents, Syslog und Benutzer sollten ab jetzt die Cluster-IP (bzw. einen"
    echo "  DNS-Namen darauf) verwenden."
    echo ""
}

cmd_leave() {
    need_root; need_cluster
    echo -e "${YELLOW}Der Cluster wird auf DIESEM Knoten aufgeloest.${NC} keepalived, HAProxy und"
    echo "der Cluster-Dienst werden gestoppt, RIMPERIO laeuft danach hier allein weiter."
    echo "Der Partner laeuft ebenfalls allein weiter (oder uebernimmt)."
    local a=""; read -r -p "  Zum Bestaetigen AUFLOESEN eintippen: " a </dev/tty || true
    [ "$a" = "AUFLOESEN" ] || die "Abgebrochen."
    read_local_pg
    systemctl disable --now keepalived haproxy rimperio-cluster.service rimperio-cluster-boot.service >/dev/null 2>&1 || true
    if [ "$L_PG" = "standby" ]; then
        log_info "Diese Datenbank war Standby - sie wird eigenstaendig (pg_promote)."
        psql_local "SELECT pg_promote(true, 90)" >/dev/null || true
    fi
    set_role_file primary
    local cf; cf="$(env_get COMPOSE_FILE)"; cf="${cf//:$OVERLAY/}"
    env_set COMPOSE_FILE "$cf"
    env_set RIMPERIO_CLUSTER false
    compose up -d --remove-orphans >/dev/null 2>&1 || true
    : > "$SVC_HOME/.ssh/authorized_keys"
    rm -f "$SSHD_DROPIN" "$SUDOERS" "$KEEPALIVED_CONF" "$CONF"
    systemctl reload ssh >/dev/null 2>&1 || systemctl reload sshd >/dev/null 2>&1 || true
    event "setup" "Cluster auf diesem Knoten aufgeloest"
    log_ok "Aufgeloest. Die Konfiguration bleibt unter $CONF_DIR und $STATE_DIR liegen (zum Nachsehen)."
}

cmd_setup() {
    wizard_common_prechecks
    echo ""
    echo "=============================================="
    echo "  RIMPERIO-Cluster"
    echo "=============================================="
    echo ""
    echo "  Zwei RIMPERIO-Knoten, eine Cluster-IP, Loadbalancer davor."
    echo "  Zu Beginn muessen beide Knoten im selben Netz liegen."
    echo ""
    if conf_load; then
        load_runtime
        echo "  Auf diesem Knoten ist bereits ein Cluster eingerichtet ($(cget CLUSTER_ID), $(cget MODE))."
        echo ""
        echo "    1) Zustand anzeigen"
        echo "    2) Abgleich: automatisch / von Hand umstellen (jetzt: $(cget SYNC_MODE auto))"
        echo "    3) Jetzt abgleichen"
        echo "    4) Neuen Beitrittscode (nur Knoten 1, solange kein Partner da ist)"
        echo "    5) Cluster auf diesem Knoten aufloesen"
        echo "    0) Beenden"
        local c; ask c "Auswahl" "1"
        case "$c" in
            1) cmd_status ;;
            2) if [ "$(cget SYNC_MODE auto)" = "auto" ]; then cmd_sync_mode manual; else cmd_sync_mode auto; fi ;;
            3) cmd_sync ;;
            4) cmd_join_code ;;
            5) cmd_leave ;;
            *) exit 0 ;;
        esac
        return
    fi
    echo "    1) Neuen Cluster anlegen    - dieser Rechner wird Knoten 1"
    echo "    2) Einem Cluster beitreten  - dieser Rechner wird Knoten 2"
    echo "    0) Beenden"
    local c; ask c "Auswahl" ""
    case "$c" in
        1) cmd_init ;;
        2) cmd_join ;;
        *) exit 0 ;;
    esac
}

show_help() {
    sed -n '/^#   Ein Werkzeug/,/^#   accept-join/p' "$(readlink -f "${BASH_SOURCE[0]}")" | sed 's/^# \{0,1\}//'
}

main() {
    local cmd="${1:-help}"; [ $# -gt 0 ] && shift
    case "$cmd" in
        _ssh)          cmd_ssh_gate ;;
        _remote)       cmd_remote "$@" ;;
        daemon)        cmd_daemon ;;
        boot)          cmd_boot ;;
        check)         cmd_check "$@" ;;
        vrrp-notify)   cmd_vrrp_notify "$@" ;;
        accept-join)   cmd_accept_join "$@" ;;
        setup)         cmd_setup ;;
        status)        cmd_status ;;
        events)        cmd_events "$@" ;;
        sync)          cmd_sync ;;
        sync-mode)     cmd_sync_mode "$@" ;;
        switchover)    cmd_switchover ;;
        vip-move)      cmd_vip_move ;;
        rejoin)        cmd_rejoin "$@" ;;
        promote)       cmd_promote "$@" ;;
        join-code)     cmd_join_code ;;
        leave)         cmd_leave ;;
        help|-h|--help) show_help ;;
        *) log_error "Unbekannter Befehl: $cmd"; show_help; exit 2 ;;
    esac
}

main "$@"
