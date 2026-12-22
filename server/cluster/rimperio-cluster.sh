#!/bin/bash
# ---------------------------------------------------------------------------
# Datei:        server/cluster/rimperio-cluster.sh
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.18.00.00
# Beschreibung: RIMPERIO-Cluster - zwei Knoten, eine Cluster-IP.
#
#   Ein Werkzeug fuer alles rund um den Cluster, installiert als
#   /usr/local/sbin/rimperio-cluster (Verweis auf diese Datei):
#
#     setup               Assistent: neuen Cluster anlegen oder beitreten
#     init                neuen Cluster anlegen (Knoten 1) - gibt den Beitrittsblock aus
#     join                einem Cluster beitreten (Knoten 2) - Beitrittsblock einfuegen
#     status              Zustand beider Knoten
#     join-code           Beitrittsblock fuer Knoten 2 ausgeben (Knoten 1)
#     sync                Konfiguration jetzt abgleichen (beide Richtungen)
#     sync-mode auto|manual
#     switchover          Primary geplant auf DIESEN Knoten holen
#     failback on|off|now Automatische Rueckkehr zu Knoten 1
#     update [REF]        Rollierendes Update (erst Standby, dann Wechsel)
#     vip-move            Cluster-IP an den Partner abgeben (60 s)
#     rejoin              diesen Knoten neu vom Partner aufbauen
#     promote --force     diesen Knoten zum Primary machen (Notfall)
#     leave               diesen Knoten geordnet aus dem Cluster nehmen
#     remove-peer --force toten Partner entfernen (vom lebenden Knoten)
#     dissolve            Cluster auf dem letzten Knoten aufloesen
#     events              letzte Cluster-Ereignisse
#
#   Intern (systemd, keepalived, SSH): daemon, boot, check, vrrp-notify,
#   _ssh, _join, _remote.
#
#   Bausteine:
#     Netzmodus    vip: beide Knoten im selben Netz/VLAN. keepalived (VRRP)
#                  haelt die Cluster-IP auf genau einem Knoten, HAProxy darauf
#                  verteilt: active-active (beide Knoten, Sitzungen bleiben
#                  beim selben Knoten) oder active-passive (der andere nur als
#                  Reserve). Umschalten in wenigen Sekunden.
#                  dns: getrennte Netze/Standorte. Ein DNS-Eintrag zeigt auf
#                  den aktiven Knoten und wird beim Wechsel per API umgesetzt
#                  (TTL 60 s, Umschalten 1-2 Minuten).
#     PostgreSQL   Streaming-Replikation Primary -> Standby durch SSH.
#     SSH          Einziger Weg zwischen den Knoten fuer Daten (Port 22 oder
#                  frei waehlbar): Replikation, API-Weitergabe, Datei-Abgleich.
#                  Eigenes Konto ohne Passwort und Shell, Schluessel ed25519,
#                  Host-Schluessel des Partners fest hinterlegt, jeder
#                  Schluessel darf nur genau das, wofuer er da ist.
#     OpenBao      (ab 0.57) ein Raft-Verbund durch denselben Tunnel: wo die
#                  Datenbank Primary ist, fuehrt OpenBao (einziger Waehler),
#                  der andere folgt als Nicht-Waehler; Uebernahme per
#                  peers.json (rimperio-hostd bao-cluster, bao_reconcile).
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
LINK_UID=10001          # cluster-peer im Container
APP_UID=10020           # Backend im Container (schreibt Anfragen nach share/requests)
USERNS_BASE=0; USERNS_AT=0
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

# Zeiten in Sekunden - bewusst vorsichtig. Lieber spaeter umschalten als
# einmal zu frueh (zwei Primaries). Massstab ist FAILOVER_TIMEOUT aus der
# Konfiguration (Vorgabe 60 s: so lange muss der Primary unerreichbar sein,
# bevor der Partner uebernimmt). apply_timings() leitet den Rest davon ab.
FAILOVER_TIMEOUT=60
DEAD_GRACE=60          # Partner weder per SSH noch per Ping erreichbar (= FAILOVER_TIMEOUT)
ISOLATION_GRACE=4      # Primary ohne Gateway und ohne Partner: selbst abschotten
                       # (muss deutlich unter DEAD_GRACE liegen)
SELFFENCE_GRACE=45     # Primary ohne Steuerung zum Partner, VIP beim Partner:
                       # selbst abschotten (muss unter CONTROL_GRACE liegen)
CONTROL_GRACE=75       # Partner pingt, aber die Steuerung (SSH) antwortet nicht
PGDOWN_GRACE=90        # Partner erreichbar, aber seine Datenbank laeuft nicht
NOTSTREAM_GRACE=90     # Standby empfaengt nichts, obwohl der Primary da ist
BOOT_GRACE=60          # nach dem Start: Partner erst einmal eine Chance geben
FAILBACK_STABLE=60     # Knoten 1 muss so lange sauber mitlaufen, bevor er zurueckholt
FAILBACK_MAX_LAG=$((16 * 1024 * 1024))   # Rueckstand in Bytes, ab dem nicht zurueckgeholt wird
SKEW_WARN_MS=2000      # Zeitabweichung zum Partner, ab der gewarnt wird (NTP ist Pflicht)
JOIN_TTL=3600          # Beitrittsblock: 1 Stunde gueltig, einmalig
JOIN_TOKEN_LEN=48      # Beitrittscode: mindestens 48 Zeichen
MIN_SECRET_LEN=20      # Zugaenge nie kuerzer

apply_timings() {  # apply_timings FAILOVER_TIMEOUT
    local t="${1:-60}"
    [[ "$t" =~ ^[0-9]+$ ]] || t=60
    [ "$t" -lt 20 ] && t=20
    [ "$t" -gt 600 ] && t=600
    FAILOVER_TIMEOUT="$t"
    DEAD_GRACE="$t"
    CONTROL_GRACE=$((t + 15))
    SELFFENCE_GRACE=$((t - 15))
    PGDOWN_GRACE=$(( t + 30 > 90 ? t + 30 : 90 ))
    BOOT_GRACE=$(( t > 60 ? t : 60 ))
}
SYNC_MAX_BYTES=$((64 * 1024 * 1024))
SYNC_ITEMS="env secrets data appdata caddycerts caddydata"

# Diese .env-Werte gehoeren dem einzelnen Knoten und werden nie abgeglichen.
ENV_LOCAL_RE='^(PUBLISH_IP|CLUSTER_[A-Z0-9_]*|OPENBAO_(NODE_ID|HOST|PEER_HOST|HOST_PORT|CLUSTER_HOST_PORT)|RIMPERIO_CLUSTER[A-Z0-9_]*|RIMPERIO_INSTALL_DIR|RIMPERIO_ADMIN_INITIAL_PASSWORD|POSTFIX_HOSTNAME|COMPOSE_FILE|POSTGRES_VERSION|DB_HOST_PORT|DB_BIND|HTTP_PORT|HTTPS_PORT)$'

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
# Update-Ziel: Tag (v1.2.3 / 1.2.3) oder voller Commit.
valid_ref() { [[ "$1" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+$ ]] || [[ "$1" =~ ^[0-9a-f]{40}$ ]]; }

valid_dns_provider() { [[ "$1" =~ ^(rfc2136|cloudflare|script)$ ]]; }
valid_fqdn() { [[ "$1" =~ ^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$ ]]; }
valid_ttl() { [[ "$1" =~ ^[0-9]+$ ]] && [ "$1" -ge 30 ] && [ "$1" -le 3600 ]; }
# version_gt A B: ist A (X.Y.Z) neuer als B?
version_gt() {
    local a="${1#v}" b="${2#v}" a1 a2 a3 b1 b2 b3
    [[ "$a" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$b" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
    IFS=. read -r a1 a2 a3 <<<"$a"; IFS=. read -r b1 b2 b3 <<<"$b"
    [ "$a1" -ne "$b1" ] && { [ "$a1" -gt "$b1" ]; return; }
    [ "$a2" -ne "$b2" ] && { [ "$a2" -gt "$b2" ]; return; }
    [ "$a3" -gt "$b3" ]
}
# version_ge A B: A mindestens B (unlesbar = nein).
version_ge() { [ "${1#v}" = "${2#v}" ] && [[ "${1#v}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || version_gt "$1" "$2"; }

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

# Anmeldung beim Primary des Partners (Tunnel): mit dem Besitzerkonto, solange
# sein Passwort in der .env steht; mit kurzlebigen Konten (ab 0.58) gibt es das
# nicht mehr - dann mit dem Replikationskonto, das dafuer die noetigen Rechte
# hat (ensure_repl_user: Slots, pg_rewind, Mitglied der Besitzerrolle fuer den
# Split-Brain-Abgleich). Setzt PEER_DB_USER / PEER_DB_PW.
peer_db_login() {
    PEER_DB_PW="$(env_get DB_PASSWORD)"; PEER_DB_USER="$DB_USER"
    if [ -z "$PEER_DB_PW" ]; then
        PEER_DB_USER="$REPL_USER"
        PEER_DB_PW="$(tr -d '[:space:]' 2>/dev/null < "$PG_SECRET_DIR/repl_password")"
    fi
}

# SQL gegen den Primary beim Partner - durch den Tunnel, aus dem eigenen
# Postgres-Container heraus (der haengt im selben Docker-Netz).
psql_peer() {
    local PEER_DB_USER PEER_DB_PW; peer_db_login
    PGPASSWORD="$PEER_DB_PW" timeout 15 docker exec -u postgres -e PGPASSWORD -e PGCONNECT_TIMEOUT=5 "$PG_C" \
        psql -X -q -A -t -v ON_ERROR_STOP=1 -h cluster-peer -p 5432 -U "$PEER_DB_USER" -d "$DB_NAME" -c "$1" 2>/dev/null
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
#   D_NET_MODE       vip|dns                      (gleiches Netz / getrennte Netze)
#   D_DNS_OWNER      self|peer|other|unknown      (wohin der Cluster-Eintrag zeigt, nur dns)
#   D_FAILBACK_READY yes|no                       (Knoten 1 als Standby lange genug auf Stand)
#
#   Im Modus dns gibt es kein VRRP: D_VRRP ist dann MASTER, solange die eigene
#   Pruefung (Netz, Pruefziel, Docker) gelingt, sonst FAULT.
#
# Ausgabe: none | promote | fence_peer_promote | become_standby | rejoin |
#          split_keep | fence_self | failback | dns_claim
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
#   * Zwei Primaries: es bleibt der mit den neueren Daten, sonst der
#     VRRP-MASTER, sonst Knoten 1. Der andere baut sich neu auf - was er in
#     der Zwischenzeit geschrieben hat, wird vorher gerettet und eingespielt
#     (Logs/Ereignisse zusammengefuehrt, Einstellungen: neuester gewinnt).
#   * Knoten 1 hat Vorrang: kommt er zurueck, laeuft er erst als Standby mit,
#     gleicht sich ab und holt sich die Rolle danach geplant zurueck (failback).
#   * Modus dns: Der DNS-Eintrag ist der Schiedsrichter. Wer uebernimmt, setzt
#     ihn zuerst auf sich; ein Primary, der den Partner nicht sieht und den
#     Eintrag beim Partner findet, schottet sich sofort ab.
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
                if [ "${D_NET_MODE:-vip}" = "dns" ] && [ "${D_DNS_OWNER:-unknown}" = "peer" ]; then
                    echo "fence_self"; return
                fi
                if [ "$D_GW_OK" != "yes" ] && [ "$lost" -ge "$ISOLATION_GRACE" ] \
                   && [ "${D_GW_DOWN_SECS:-0}" -ge "$ISOLATION_GRACE" ]; then
                    echo "fence_self"; return
                fi
                if [ "$D_VRRP" != "MASTER" ] && [ "$lost" -ge "$SELFFENCE_GRACE" ]; then
                    echo "fence_self"; return
                fi
                echo "none"; return
            fi
            # Partner da und nicht Primary: im Modus dns den Eintrag auf sich ziehen.
            if [ "${D_NET_MODE:-vip}" = "dns" ]; then
                case "${D_DNS_OWNER:-unknown}" in peer|other) echo "dns_claim"; return ;; esac
            fi
            echo "none" ;;
        standby)
            if [ "$D_PEER_SEEN" = "yes" ]; then
                case "$D_PEER_PG" in
                    primary)
                        if [ "$D_STREAMING" != "yes" ] && [ "${D_NOTSTREAM_SECS:-0}" -ge "$NOTSTREAM_GRACE" ]; then
                            echo "rejoin"
                        elif [ "$D_STREAMING" = "yes" ] && [ "$D_NODE_ID" = "1" ] && [ "${D_FAILBACK_READY:-no}" = "yes" ]; then
                            echo "failback"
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

# Ein Wechsel des aktiven Knotens. Das Backend des Leaders liest das aus
# state.json und meldet es EINMAL ueber alle Kanaele (app/cluster.py).
#   kind: takeover  Reserve hat uebernommen (Ausfall)
#         failback  Knoten 1 hat die Rolle zurueckgeholt
#         switchover geplanter Wechsel (von Hand, Update, Verlassen)
record_takeover() {  # record_takeover GRUND [ART]
    local id kind="${2:-takeover}"; id="$(now)-$(cget NODE_NAME)"
    {
        printf 'id=%s\n' "$id"
        printf 'at=%s\n' "$(now)"
        printf 'node=%s\n' "$(cget NODE_NAME)"
        printf 'from=%s\n' "$(cget PEER_NAME)"
        printf 'reason=%s\n' "$1"
        printf 'kind=%s\n' "$kind"
    } | write_atomic "$STATE_DIR/takeover" 600
    event "$kind" "$(cget NODE_NAME) ist jetzt Primary ($1)"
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
P_VERSION=""; P_COMMIT=""; P_NAME=""; P_STREAM="no"; P_SYNC_MODE=""; P_TIME_MS=""; P_SKEW_MS=""
read_peer() {
    P_SEEN="no"; P_PG="unknown"; P_VRRP="UNKNOWN"; P_TL=""; P_LSN=""; P_LAST_ROLE=""
    P_VERSION=""; P_COMMIT=""; P_NAME=""; P_STREAM="no"; P_SYNC_MODE=""; P_TIME_MS=""; P_SKEW_MS=""
    [ -n "$(cget PEER_ADDR)" ] || return 1
    local out line k v cid="" t0 t1
    t0="$(date +%s%3N)"
    out="$(peer_ctl status 6 </dev/null 2>/dev/null)" || return 1
    t1="$(date +%s%3N)"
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
            time_ms) P_TIME_MS="$v" ;;
        esac
    done <<<"$out"
    # Zeitabweichung: Uhr des Partners gegen die Mitte des Aufrufs hier.
    if [[ "$P_TIME_MS" =~ ^[0-9]{12,}$ ]]; then
        P_SKEW_MS=$(( P_TIME_MS - (t0 + t1) / 2 ))
    fi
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
# DNS-Failover (Netzmodus dns: getrennte Netze/Standorte)
# ===========================================================================
# Der Cluster-Name (DNS_NAME) zeigt per A-Eintrag auf den aktiven Knoten. Wer
# Primary wird, setzt ihn auf seine eigene Adresse (PUBLIC_IP). Anbieter:
#
#   rfc2136     Dynamisches Update mit TSIG-Schluessel (BIND, PowerDNS,
#               Knot, Windows-DNS mit GSS ausgenommen). Werkzeuge: nsupdate, dig.
#   cloudflare  Cloudflare-API mit einem API-Token (Recht: Zone.DNS bearbeiten).
#   script      Eigenes Skript: "SKRIPT set NAME IP TTL" und "SKRIPT get NAME"
#               (gibt die IP aus). Fuer jeden anderen Anbieter (Pi-hole,
#               Hetzner, INWX, eigener DNS ...).
#
# Zugangsdaten liegen in $CONF_DIR/dns.secret (nur root), nie in der .env und
# nie auf der Kommandozeile (Prozessliste).
DNS_SECRET="$CONF_DIR/dns.secret"
DNS_LAST_ERROR=""


dns_secret() { tr -d '[:space:]' < "$DNS_SECRET" 2>/dev/null; }

# TSIG-Schluesseldatei fuer nsupdate (nur fuer die Dauer des Aufrufs).
_tsig_file() {  # _tsig_file ZIEL
    local name alg secret
    name="$(cget DNS_TSIG_NAME)"; alg="$(cget DNS_TSIG_ALG hmac-sha256)"; secret="$(dns_secret)"
    [[ "$name" =~ ^[A-Za-z0-9._-]+$ ]] && [[ "$alg" =~ ^hmac-sha(1|224|256|384|512)$ ]] \
        && [[ "$secret" =~ ^[A-Za-z0-9+/=]+$ ]] || return 1
    printf 'key "%s" {\n    algorithm %s;\n    secret "%s";\n};\n' "$name" "$alg" "$secret" > "$1"
    chmod 600 "$1"
}

_cf_api() {  # _cf_api METHODE PFAD [JSON]  -> Antwort auf stdout
    local hdr; hdr="$(mktemp "$RUN_DIR/cf.XXXXXX")" || return 1
    printf 'Authorization: Bearer %s\n' "$(dns_secret)" > "$hdr"
    local rc=0
    if [ -n "${3:-}" ]; then
        curl -fsS -m 15 -X "$1" -H @"$hdr" -H 'Content-Type: application/json' \
            --data "$3" "https://api.cloudflare.com/client/v4$2" || rc=$?
    else
        curl -fsS -m 15 -X "$1" -H @"$hdr" "https://api.cloudflare.com/client/v4$2" || rc=$?
    fi
    rm -f "$hdr"
    return $rc
}

# Liest aus einer Cloudflare-Antwort "id<TAB>content" des ersten Eintrags.
_cf_first_record() {
    python3 -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
    r = (d.get("result") or [])[0]
    print("%s\t%s" % (r.get("id", ""), r.get("content", "")))
except Exception:
    sys.exit(1)'
}

dns_get() {  # dns_get -> IP, auf die DNS_NAME gerade zeigt
    local name; name="$(cget DNS_NAME)"
    valid_fqdn "$name" || return 1
    local out=""
    case "$(cget DNS_PROVIDER)" in
        rfc2136)
            out="$(dig +short +norecurse +time=3 +tries=2 -p "$(cget DNS_PORT 53)" "@$(cget DNS_SERVER)" "$name" A 2>/dev/null | head -n1)" ;;
        cloudflare)
            out="$(_cf_api GET "/zones/$(cget DNS_CF_ZONE)/dns_records?type=A&name=$name" | _cf_first_record | cut -f2)" ;;
        script)
            out="$(timeout 20 "$(cget DNS_SCRIPT)" get "$name" 2>/dev/null | head -n1)" ;;
    esac
    valid_ipv4 "$out" || return 1
    printf '%s' "$out"
}

dns_set() {  # dns_set IP
    local ip="$1" name ttl
    name="$(cget DNS_NAME)"; ttl="$(cget DNS_TTL 60)"
    valid_ipv4 "$ip" && valid_fqdn "$name" && valid_ttl "$ttl" || { DNS_LAST_ERROR="Ungueltige DNS-Einstellungen"; return 1; }
    mkdir -p "$RUN_DIR"; chmod 700 "$RUN_DIR"
    case "$(cget DNS_PROVIDER)" in
        rfc2136)
            local key; key="$(mktemp "$RUN_DIR/tsig.XXXXXX")"
            _tsig_file "$key" || { rm -f "$key"; DNS_LAST_ERROR="TSIG-Schluessel fehlt/ungueltig"; return 1; }
            local zone; zone="$(cget DNS_ZONE)"
            if ! printf 'server %s %s\n%supdate delete %s. A\nupdate add %s. %s A %s\nsend\n' \
                    "$(cget DNS_SERVER)" "$(cget DNS_PORT 53)" "${zone:+zone $zone.
}" "$name" "$name" "$ttl" "$ip" \
                    | timeout 20 nsupdate -k "$key" 2>"$RUN_DIR/nsupdate.err"; then
                DNS_LAST_ERROR="nsupdate: $(tail -n1 "$RUN_DIR/nsupdate.err" 2>/dev/null)"
                rm -f "$key"; return 1
            fi
            rm -f "$key" ;;
        cloudflare)
            local zone id
            zone="$(cget DNS_CF_ZONE)"
            [[ "$zone" =~ ^[a-f0-9]{32}$ ]] || { DNS_LAST_ERROR="Cloudflare-Zonen-ID ungueltig"; return 1; }
            id="$(_cf_api GET "/zones/$zone/dns_records?type=A&name=$name" | _cf_first_record | cut -f1)"
            local body="{\"type\":\"A\",\"name\":\"$name\",\"content\":\"$ip\",\"ttl\":$ttl,\"proxied\":false}"
            if [[ "$id" =~ ^[a-f0-9]{32}$ ]]; then
                _cf_api PUT "/zones/$zone/dns_records/$id" "$body" >/dev/null || { DNS_LAST_ERROR="Cloudflare: Eintrag nicht aenderbar"; return 1; }
            else
                _cf_api POST "/zones/$zone/dns_records" "$body" >/dev/null || { DNS_LAST_ERROR="Cloudflare: Eintrag nicht anlegbar"; return 1; }
            fi ;;
        script)
            local sc; sc="$(cget DNS_SCRIPT)"
            [ -x "$sc" ] || { DNS_LAST_ERROR="DNS-Skript $sc nicht ausfuehrbar"; return 1; }
            timeout 30 "$sc" set "$name" "$ip" "$ttl" >/dev/null 2>"$RUN_DIR/dnsscript.err" \
                || { DNS_LAST_ERROR="DNS-Skript: $(tail -n1 "$RUN_DIR/dnsscript.err" 2>/dev/null)"; return 1; }
            ;;
        *) DNS_LAST_ERROR="Kein DNS-Anbieter eingestellt"; return 1 ;;
    esac
    # Nachsehen, ob es angekommen ist (der autoritative Server bzw. die API).
    local i got=""
    for ((i = 0; i < 10; i++)); do
        got="$(dns_get)" && [ "$got" = "$ip" ] && return 0
        sleep 2
    done
    DNS_LAST_ERROR="Eintrag gesetzt, aber Abfrage liefert ${got:-nichts}"
    return 1
}

# Wohin zeigt der Cluster-Eintrag? self | peer | other | unknown
dns_owner() {
    local ip; ip="$(dns_get)" || { echo "unknown"; return; }
    if [ "$ip" = "$(cget PUBLIC_IP)" ]; then echo "self"
    elif [ "$ip" = "$(cget PEER_PUBLIC_IP)" ]; then echo "peer"
    else echo "other"; fi
}

# Netzmodus dns: eigene Gesundheit anstelle von VRRP (siehe decide).
dns_node_state() {
    local y; y="$(cat "$RUN_DIR/yield-until" 2>/dev/null || echo 0)"
    [ "$(now)" -lt "${y:-0}" ] && { echo "BACKUP"; return; }
    [ "$(cat "/sys/class/net/$(cget LAN_IF)/operstate" 2>/dev/null)" = "down" ] && { echo "FAULT"; return; }
    gateway_ok || { echo "FAULT"; return; }
    timeout 4 docker info >/dev/null 2>&1 || { echo "FAULT"; return; }
    echo "MASTER"
}

net_mode() { local m; m="$(cget NET_MODE vip)"; [ "$m" = "dns" ] && echo dns || echo vip; }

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
        | timeout 8 docker exec -i -u postgres "$PG_C" psql -X -q -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" -f - >/dev/null 2>&1 \
        || return 1
    repl_grants || log_warn "Rechte des Replikationskontos nicht gesetzt (der Dienst versucht es erneut)."
    return 0
}

# Rechte des Replikationskontos fuer den Zugriff des Partners ohne das
# Besitzer-Passwort (kurzlebige Konten, ab 0.58): pg_rewind (die vier
# Funktionen laut PostgreSQL-Doku) und Mitglied der Besitzerrolle (Einspielen
# beim Split-Brain-Abgleich per SET ROLE). Mehr als vorher kann es damit kaum:
# Lesen durfte es per Basissicherung schon alles.
repl_grants() {
    psql_local "GRANT EXECUTE ON FUNCTION pg_catalog.pg_ls_dir(text, boolean, boolean) TO $REPL_USER;
        GRANT EXECUTE ON FUNCTION pg_catalog.pg_stat_file(text, boolean) TO $REPL_USER;
        GRANT EXECUTE ON FUNCTION pg_catalog.pg_read_binary_file(text) TO $REPL_USER;
        GRANT EXECUTE ON FUNCTION pg_catalog.pg_read_binary_file(text, bigint, bigint, boolean) TO $REPL_USER;
        GRANT \"$DB_USER\" TO $REPL_USER;" >/dev/null
}

# Bestehende Cluster (vor 0.58): einmal auf dem Primary nachziehen.
ensure_repl_grants() {
    [ "$(cat "$RUN_DIR/repl-grants" 2>/dev/null)" = "1" ] && return 0
    repl_grants && echo 1 > "$RUN_DIR/repl-grants"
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

# ===========================================================================
# OpenBao im Cluster (ab 0.57) - docs/security/openbao.md#cluster
# ===========================================================================
# Ein Raft-Verbund ueber beide Knoten (durch den Tunnel): wo die Datenbank
# Primary ist, fuehrt OpenBao als einziger Waehler, der andere folgt als
# dauerhafter Nicht-Waehler. Die Handgriffe macht der Host-Helfer
# (rimperio-hostd bao-cluster); er entsperrt nur, was zur Rolle in
# $SHARE/pg-role passt - ein alter Leader mit alten Daten wacht nie auf.
# Die OpenBao-Nummer (BAO_NODE) bleibt, auch wenn der Knoten nach dem
# Entfernen des Partners zu Knoten 1 wird (Raft kennt ihn unter ihr).
HOSTD_BIN="/usr/local/lib/rimperio/rimperio-hostd"
bao_node()      { local n; n="$(cget BAO_NODE)"; [[ "$n" =~ ^[12]$ ]] && echo "$n" || cget NODE_ID 1; }
bao_peer_node() { [ "$(bao_node)" = "1" ] && echo 2 || echo 1; }
bao_avail()     { [ -x "$HOSTD_BIN" ] && grep -q '^  openbao:' "$INSTALL_DIR/docker-compose.yml" 2>/dev/null; }
bao_cl()        { timeout 600 "$HOSTD_BIN" bao-cluster "$@"; }
declare -A BAO=()
bao_read() {  # Zustand nach BAO[...]
    BAO=()
    local line
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_]+)=(.*)$ ]] && BAO[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"
    done < <(bao_cl status --kv 2>/dev/null)
}

# Knoteneigene Werte in der .env (nicht abgeglichen, siehe ENV_LOCAL_RE).
# Gibt 0 zurueck, wenn sich etwas geaendert hat.
bao_env() {
    local n p changed=1 k v kv
    n="$(bao_node)"; p="$(bao_peer_node)"
    for kv in "OPENBAO_NODE_ID=rimperio-$n" "OPENBAO_HOST=openbao-$n" "OPENBAO_PEER_HOST=openbao-$p" \
              "CLUSTER_PEER_BAO_PORT=$(cget PEER_BAO_PORT 18200)" \
              "CLUSTER_PEER_BAO_CLUSTER_PORT=$(cget PEER_BAO_CLUSTER_PORT 18201)"; do
        k="${kv%%=*}"; v="${kv#*=}"
        if [ "$(env_get "$k")" != "$v" ]; then env_set "$k" "$v"; changed=0; fi
    done
    return $changed
}

# Aeltere Cluster (vor 0.57): Tunnel und sudo-Regel kennen OpenBao noch nicht.
bao_upgrade_links() {
    local cp; cp="$(env_get OPENBAO_CLUSTER_HOST_PORT 18201)"
    if ! grep -q "127.0.0.1:$cp" "$SVC_HOME/.ssh/authorized_keys" 2>/dev/null && [ -n "$(cget PEER_ADDR)" ]; then
        write_authorized_keys
    fi
    if [ -f "$SSHD_DROPIN" ] && ! grep -q "127.0.0.1:$cp" "$SSHD_DROPIN"; then
        ensure_sshd >/dev/null 2>&1 || true
    fi
    if [ -f "$SUDOERS" ] && ! grep -q "_remote bao-key" "$SUDOERS"; then
        ensure_sudoers >/dev/null 2>&1 || true
    fi
}

# Schluessel des Verbunds vom Partner holen (er fuehrt).
bao_fetch_key() {
    local out; out="$(peer_ctl bao-key 30 </dev/null)" || return 1
    [ "$(head -n1 <<<"$out")" = "ok" ] || return 1
    sed -n '2p' <<<"$out" | base64 -d 2>/dev/null | "$HOSTD_BIN" bao-cluster key-import
}

# Schluessel aktuell halten (ab 0.59): erzeugt der Leader einen neuen
# Wiederherstellungsschluessel, aendern sich auch die Entsperr-Teile - der
# Standby holt sie alle 15 min nach (key-import schreibt nur bei Aenderung).
bao_key_refresh() {
    local last; last="$(cat "$RUN_DIR/bao-key.pull" 2>/dev/null)"
    [ $(( $(now) - ${last:-0} )) -ge 900 ] 2>/dev/null || return 0
    now > "$RUN_DIR/bao-key.pull"
    local before; before="$(bao_cl status --kv 2>/dev/null | sed -n 's/^key_id=//p')"
    bao_fetch_key >/dev/null 2>&1 || { dlog "OpenBao: Schluessel vom Partner nicht abrufbar"; return 0; }
    local after; after="$(bao_cl status --kv 2>/dev/null | sed -n 's/^key_id=//p')"
    [ -n "$after" ] && [ "$before" != "$after" ] && event "openbao" "Neuer Schluessel des OpenBao-Verbunds von $(cget PEER_NAME) uebernommen"
    return 0
}

# OpenBao an die Rolle der Datenbank angleichen: direkt nach einem
# Rollenwechsel (bao_kick) und aus dem Dienst alle 30 s (bao_tick) - beides im
# Hintergrund, damit Beitritt oder Umstellung (Minuten) die Failover-
# Entscheidung nicht aufhalten. Eigener Zustand in $RUN_DIR (nicht im
# Knotenzustand, den der Dienst gleichzeitig schreibt).
bao_reconcile() {  # bao_reconcile now
    bao_avail || return 0
    # Nie zweimal zugleich; die Subshell gibt die Sperre auf jedem Weg frei.
    mkdir -p "$RUN_DIR"
    ( flock -n 7 || exit 0; _bao_reconcile ) 7>"$RUN_DIR/bao.lock"
}
bao_tick() {
    bao_avail || return 0
    local last; last="$(cat "$RUN_DIR/bao.tick" 2>/dev/null)"
    [ $(( $(now) - ${last:-0} )) -ge 30 ] 2>/dev/null || return 0
    mkdir -p "$RUN_DIR"; now > "$RUN_DIR/bao.tick"
    (bao_reconcile now </dev/null >/dev/null 2>&1 &)
}
_bao_reconcile() {
    if [ -z "$(cget BAO_NODE)" ]; then conf_set BAO_NODE "$(bao_node)"; conf_save; fi
    bao_upgrade_links
    if bao_env; then
        compose up -d --no-deps openbao cluster-peer >/dev/null 2>&1 || true
        sleep 3
    fi
    local role; role="$(get_role_file)"
    bao_read
    if [ "${BAO[cluster]:-}" != "true" ]; then
        # Erstes Mal: ein Primary ohne Tresor legt ihn an (wie ein Einzelserver).
        if [ "$role" = "primary" ] && [ "${BAO[key_on_host]:-}" != "true" ] && [ ! -f /etc/rimperio-hostd/openbao.json ]; then
            timeout 300 "$HOSTD_BIN" bao-setup --no-db >/dev/null 2>&1 || true
        fi
        bao_cl set "rimperio-$(bao_node)" "rimperio-$(bao_peer_node)" || return 1
        bao_read
    fi
    case "$role" in
        primary)
            if [ "${BAO[leads_alone]:-}" != "true" ]; then
                if bao_cl lead >/dev/null 2>"$STATE_DIR/bao.err"; then
                    event "openbao" "OpenBao fuehrt auf $(cget NODE_NAME)"
                else
                    dlog "OpenBao lead: $(tail -n1 "$STATE_DIR/bao.err")"
                fi
                bao_read
            fi
            ensure_repl_grants
            bao_db_switch ;;
        standby)
            if [ "${BAO[follows]:-}" != "true" ] && [ "${BAO[peer_leads]:-}" = "true" ]; then
                # Ohne den Schluessel des Verbunds nicht beitreten (sonst lagen
                # die eigenen Daten umsonst beiseite).
                if ! bao_fetch_key; then
                    dlog "OpenBao: Schluessel vom Partner nicht abrufbar (Partner noch vor 0.57?)"
                elif bao_cl follow >/dev/null 2>"$STATE_DIR/bao.err"; then
                    event "openbao" "OpenBao folgt $(cget PEER_NAME)"
                else
                    dlog "OpenBao follow: $(tail -n1 "$STATE_DIR/bao.err")"
                fi
            elif [ "${BAO[follows]:-}" = "true" ]; then
                bao_key_refresh
            fi ;;
        fenced|rebuild)
            [ "${BAO[sealed]:-}" = "false" ] && bao_cl seal >/dev/null 2>&1 ;;
    esac
    # Backend auf OpenBao, sobald OpenBao hier im Verbund steht (einmal; danach
    # bleibt es dabei - die Geheimnisse liegen dann dort).
    if [ -z "$(env_get CLUSTER_OPENBAO_ADDR)" ]; then
        bao_read
        if [ "${BAO[leads_alone]:-}" = "true" ] || [ "${BAO[follows]:-}" = "true" ]; then
            env_set CLUSTER_OPENBAO_ADDR "http://openbao:8200"
            compose up -d --no-deps backend >/dev/null 2>&1 || true
            event "openbao" "Backend nutzt OpenBao im Cluster"
        fi
    fi
    return 0
}
# Kurzlebige Datenbank-Konten (ab 0.58): stehen beide OpenBao im Verbund,
# stellt der Primary um (rimperio-hostd bao-setup, wie beim Einzelserver).
# Die .env-Werte (DB_PASSWORD leer, RIMPERIO_DB_SOURCE=openbao) gehen mit dem
# automatischen Abgleich sofort zum Partner - im Abgleich "von Hand" bliebe
# sein Backend so lange beim alten, dann ungueltigen Passwort; dort nur auf
# Befehl (Hinweis in den Ereignissen). Scheitert es, alle 30 min neu
# (Protokoll: $STATE_DIR/bao-db.log).
bao_db_switch() {
    [ "${BAO[leads_alone]:-}" = "true" ] && [ "${BAO[peer_follows]:-}" = "true" ] || return 0
    [ "$(env_get RIMPERIO_DB_SOURCE)" = "openbao" ] && return 0
    [ "$(env_get RIMPERIO_DB_DYNAMIC)" = "off" ] && return 0
    # Der Partner muss es auch koennen (ab 0.58: Syslog, Leader-Frage und
    # Zugriff auf die Datenbank des Partners ohne Besitzer-Passwort) - nicht
    # mitten im rollierenden Update.
    read_peer >/dev/null 2>&1 || return 0
    version_ge "$P_VERSION" 0.58.0 || return 0
    local last; last="$(cat "$RUN_DIR/bao-db.try" 2>/dev/null)"
    [ $(( $(now) - ${last:-0} )) -ge 1800 ] 2>/dev/null || return 0
    now > "$RUN_DIR/bao-db.try"
    if [ "$(cget SYNC_MODE auto)" != "auto" ]; then
        event "openbao" "Kurzlebige Datenbank-Konten moeglich - bei Abgleich von Hand bitte: sudo $HOSTD_BIN bao-setup --cluster, danach sofort rimperio-cluster sync"
        return 0
    fi
    event "openbao" "Stelle die Datenbank auf kurzlebige Konten aus OpenBao um"
    if timeout 900 "$HOSTD_BIN" bao-setup --cluster >"$STATE_DIR/bao-db.log" 2>&1 \
            && [ "$(env_get RIMPERIO_DB_SOURCE)" = "openbao" ]; then
        event "openbao" "Datenbank nutzt kurzlebige Konten - kein Passwort mehr in der .env"
    else
        event "error" "Umstellung auf kurzlebige Konten nicht geschafft: $(tail -n1 "$STATE_DIR/bao-db.log") - neuer Versuch in 30 min"
    fi
}

# Nach einem Rollenwechsel: gleich angleichen, ohne den Wechsel aufzuhalten.
bao_kick() { bao_avail || return 0; (bao_reconcile now </dev/null >/dev/null 2>&1 &); }

# Eigene Datenbank zum Primary machen.
do_promote() {  # do_promote GRUND [ART]
    local reason="$1" kind="${2:-takeover}" role last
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
            bao_kick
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
    node_state_set clean_stepdown 0
    psql_local "CHECKPOINT" >/dev/null
    ensure_slot_local
    record_takeover "$reason" "$kind"
    bao_kick
    return 0
}

# Folgt dem Primary beim Partner (Daten passen schon).
do_become_standby() {
    event "standby" "Folge dem Primary auf $(cget PEER_NAME)"
    ensure_slot_on_peer || true
    set_role_file standby
    node_state_set last_role standby
    bao_kick
}

# Baut die eigene Datenbank vom Partner neu auf: zuerst pg_rewind (schnell,
# holt nur die Unterschiede), sonst kompletter Abgleich per pg_basebackup.
do_rejoin() {  # do_rejoin [full]
    local full="${1:-}" pgdata pw rpw slot
    event "rejoin" "Baue Datenbank vom Primary auf $(cget PEER_NAME) neu auf${full:+ (vollstaendig)}"
    # Waren wir Primary und haben NICHT sauber abgegeben (Netztrennung), stehen
    # hier Daten, die der Partner nicht hat: erst abschotten, retten, beim
    # Partner einspielen - dann neu aufbauen.
    if [ "$(node_state_get last_role)" = "primary" ] && [ "$(node_state_get clean_stepdown)" != "1" ] \
       && [ "$full" != "full" ]; then
        [ "$(get_role_file)" = "fenced" ] || do_fence "Netztrennung - Daten retten"
        if merge_export && [ -n "$MERGE_DIR" ]; then
            merge_import "$MERGE_DIR" || event "error" "Einspielen beim Partner fehlgeschlagen - Rettung liegt in $MERGE_DIR"
        fi
    fi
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
    local PEER_DB_USER PEER_DB_PW; peer_db_login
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
        if PGPASSWORD="$PEER_DB_PW" timeout 1800 docker exec -u postgres -e PGPASSWORD "$PG_C" \
            pg_rewind --target-pgdata="$pgdata" \
            --source-server="host=cluster-peer port=5432 user=$PEER_DB_USER dbname=$DB_NAME connect_timeout=10" \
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
    node_state_set clean_stepdown 0
    wait_pg_ready 180 || { event "error" "Standby startet nicht"; return 1; }
    bao_kick
    return 0
}

# Eigene Datenbank abschotten (auf Bitte des Partners, beim Abgeben oder wenn
# dieser Knoten selbst abgeschnitten ist).
do_fence() {  # do_fence [GRUND]
    local mode="${1:-}"
    set_role_file fenced
    # OpenBao zu - ohne Freigabe oeffnet ihn danach niemand (bao_reconcile).
    bao_avail && timeout 30 "$HOSTD_BIN" bao-cluster seal >/dev/null 2>&1
    if container_running "$PG_C"; then
        psql_local "CHECKPOINT" >/dev/null 2>&1 || true   # kuerzerer Stopp
        docker restart -t 120 "$PG_C" >/dev/null 2>&1 || true
        wait_pg_stopped || true
    fi
    event "fenced" "Datenbank abgeschottet${mode:+ ($mode)}"
}

# Geplanter Wechsel: DIESER Knoten wird Primary, der Partner gibt sauber ab
# (Checkpoint, letzter Stand wird hier abgewartet - nichts geht verloren).
#   ART switchover  von Hand: Rueckkehr zu Knoten 1 pausiert danach
#       failback    Knoten 1 holt sich die Rolle zurueck
#       update      rollierendes Update
SWITCH_ERROR=""
do_switchover() {  # do_switchover ART
    local kind="${1:-switchover}" verb="step-down"
    SWITCH_ERROR=""
    read_local_pg
    read_peer || { SWITCH_ERROR="Partner nicht erreichbar - ein geplanter Wechsel geht nur, wenn beide laufen."; return 1; }
    [ "$P_PG" = "primary" ] || { SWITCH_ERROR="Der Partner ist nicht Primary (sondern $P_PG). Hier: $L_PG."; return 1; }
    [ "$L_PG" = "standby" ] && [ "$L_STREAM" = "yes" ] || { SWITCH_ERROR="Dieser Knoten empfaengt gerade nicht vom Primary - erst 'rimperio-cluster rejoin'."; return 1; }
    [ "$kind" != "switchover" ] && verb="step-down-keep"
    event "$kind" "Geplanter Wechsel: $(cget PEER_NAME) gibt die Datenbank an $(cget NODE_NAME) ab"
    local out final; out="$(peer_ctl "$verb" 180 </dev/null)" || { SWITCH_ERROR="Partner antwortet nicht."; return 1; }
    [ "$(head -n1 <<<"$out")" = "ok" ] || { SWITCH_ERROR="Partner lehnt ab: $out"; return 1; }
    final="$(sed -n 's/^final_lsn=//p' <<<"$out")"
    local i replay
    for ((i = 0; i < 60; i++)); do
        replay="$(psql_local "SELECT pg_last_wal_replay_lsn()")"
        [ "$(lsn_int "$replay")" -ge "$(lsn_int "$final")" ] && break
        sleep 1
    done
    local reason="geplanter Wechsel"
    case "$kind" in
        failback) reason="Rueckkehr zu Knoten 1 nach Abgleich" ;;
        update)   reason="rollierendes Update" ;;
    esac
    if [ "$(net_mode)" = "dns" ]; then
        dns_set "$(cget PUBLIC_IP)" || event "error" "DNS-Eintrag nicht umgesetzt: $DNS_LAST_ERROR (wird wiederholt)"
    fi
    do_promote "$reason" "$( [ "$kind" = "failback" ] && echo failback || echo switchover)" \
        || { SWITCH_ERROR="Befoerdern fehlgeschlagen - Zustand: rimperio-cluster status"; return 1; }
    # Die Cluster-IP folgt dem Primary (Prioritaet Knoten 1).
    if [ "$(net_mode)" = "vip" ] && [ "$(vrrp_state)" != "MASTER" ]; then
        peer_ctl vip-yield 10 </dev/null >/dev/null 2>&1 || true
    fi
    return 0
}

# Alles, was diesen Knoten mit dem Partner verbindet, entfernen - er laeuft
# danach allein als Cluster mit einem Knoten weiter (neuer Beitritt moeglich).
forget_peer() {  # forget_peer GRUND
    local old; old="$(cget PEER_NAME)"
    conf_load
    if valid_name "$old"; then
        psql_local "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots
                    WHERE slot_name = '$(slot_for "$old")' AND NOT active" >/dev/null 2>&1 || true
    fi
    local k
    for k in PEER_NAME PEER_ADDR PEER_LAN_IP PEER_SYNC_IP PEER_SSH_PORT PEER_DB_PORT PEER_API_PORT PEER_FROM PEER_PUBLIC_IP; do
        unset "C[$k]"
    done
    # Knoten 1 nimmt Beitritte an - wer uebrig bleibt, wird Knoten 1.
    conf_set NODE_ID 1
    # Die OpenBao-Nummer bleibt (Raft kennt diesen Knoten unter ihr).
    conf_set BAO_NODE "$(bao_node)"
    conf_save
    bao_avail && bao_cl lead --force --drop-peer >/dev/null 2>&1
    rm -f "$CONF_DIR/peer_keys"
    write_authorized_keys
    node_state_set failback_paused 0
    event "setup" "Partner ${old:-?} entfernt ($1) - dieser Knoten laeuft allein weiter"
}

# ===========================================================================
# Nach einer Netztrennung (zwei Primaries): retten statt wegwerfen
# ===========================================================================
# Der Knoten, der verliert, baut seine Datenbank vom Gewinner neu auf
# (pg_rewind). Vorher holt er heraus, was er seit dem letzten gemeinsamen
# Stand geschrieben hat, und spielt es beim Gewinner ein:
#
#   Logs und Ereignisse       werden zusammengefuehrt (was beim Gewinner
#                             schon steht, kommt nicht doppelt).
#   Einstellungen, Zustaende  der neueste Eintrag gewinnt (updated_at bzw.
#                             last_seen). Haben beide Seiten unabhaengig
#                             einen NEUEN Datensatz mit derselben Nummer
#                             angelegt, bleibt der des Gewinners; der andere
#                             steht im Ereignisprotokoll und in der Rettungsdatei.
#
# Die Rettungsdateien bleiben unter $STATE_DIR/merge/ liegen (die letzten 5).
#
#   Tabelle:Abgleichspalte:Versionsspalte   (neuester gewinnt)
MERGE_NEWEST="tenants:id:updated_at users:id:updated_at agents:id:last_seen settings:key:updated_at
agent_tokens:id:updated_at webhooks:id:updated_at scripts:id:updated_at patch_policies:id:updated_at
snmp_templates:id:updated_at log_rules:id:updated_at stored_secrets:id:updated_at license_devices:id:updated_at"
#   Tabelle:Zeitspalte                      (zusammenfuehren)
MERGE_APPEND="logs:created_at system_events:at telemetry:ts check_results:ts snmp_samples:ts
line_samples:ts notifications:created_at rmm_alerts:created_at"
MERGE_DIR=""

# PL/pgSQL, laeuft beim Gewinner auf der Tabelle rc_in (die geretteten Zeilen).
# Allgemein ueber den Katalog: Primaerschluessel, Fremdschluessel (fehlt der
# Bezug beim Gewinner, wird er geleert bzw. die Zeile ausgelassen).
merge_sql() {  # merge_sql TABELLE append|newest ABGLEICH VERSION FENSTER_EPOCH
    cat <<SQL
DO \$rc\$
DECLARE
    t text := '$1'; kind text := '$2'; mcol text := '$3'; vcol text := '$4';
    w timestamp := to_timestamp($5) AT TIME ZONE 'UTC';
    pk text; c record; ref text; refcol text;
    ins_cols text[] := '{}'; sel text[] := '{}'; conds text[] := '{}';
    set_cols text[] := '{}'; set_sel text[] := '{}'; cmp text[] := '{}';
    has_created boolean; n bigint := 0; upd bigint := 0; clash bigint := 0; seq text; extra text;
BEGIN
    SELECT a.attname INTO pk FROM pg_index i
      JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]
     WHERE i.indrelid = format('public.%I', t)::regclass AND i.indisprimary AND i.indnatts = 1;
    IF pk IS NULL THEN RAISE NOTICE 'rimperio-merge %|skip|kein Primaerschluessel', t; RETURN; END IF;
    SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'pg_temp.rc_in'::regclass
                   AND attname = 'created_at' AND NOT attisdropped) INTO has_created;
    FOR c IN
        SELECT ri.attname AS name, ta.attnotnull AS notnull,
               (SELECT format('%s|%I', cl.confrelid::regclass, fa.attname)
                  FROM pg_constraint cl
                  JOIN pg_attribute fa ON fa.attrelid = cl.confrelid AND fa.attnum = cl.confkey[1]
                 WHERE cl.conrelid = ta.attrelid AND cl.contype = 'f'
                   AND cardinality(cl.conkey) = 1 AND cl.conkey[1] = ta.attnum
                   AND cl.confrelid <> ta.attrelid LIMIT 1) AS fk
          FROM pg_attribute ri
          JOIN pg_attribute ta ON ta.attrelid = format('public.%I', t)::regclass
                               AND ta.attname = ri.attname AND NOT ta.attisdropped
         WHERE ri.attrelid = 'pg_temp.rc_in'::regclass AND ri.attnum > 0 AND NOT ri.attisdropped
         ORDER BY ri.attnum
    LOOP
        IF c.name = pk AND (kind = 'append' OR mcol <> pk) THEN CONTINUE; END IF;
        IF c.name <> pk THEN cmp := cmp || quote_ident(c.name); END IF;
        ins_cols := ins_cols || quote_ident(c.name);
        IF c.fk IS NULL THEN
            sel := sel || format('s.%I', c.name);
        ELSE
            ref := split_part(c.fk, '|', 1); refcol := split_part(c.fk, '|', 2);
            IF c.notnull THEN
                conds := conds || format('EXISTS (SELECT 1 FROM %s r WHERE r.%s = s.%I)', ref, refcol, c.name);
                sel := sel || format('s.%I', c.name);
            ELSE
                sel := sel || format('CASE WHEN EXISTS (SELECT 1 FROM %s r WHERE r.%s = s.%I) THEN s.%I END',
                                     ref, refcol, c.name, c.name);
            END IF;
        END IF;
        IF c.name <> pk AND c.name <> mcol THEN
            set_cols := set_cols || quote_ident(c.name);
            set_sel := set_sel || sel[cardinality(sel)];
        END IF;
    END LOOP;
    extra := CASE WHEN cardinality(conds) > 0 THEN ' AND ' || array_to_string(conds, ' AND ') ELSE '' END;

    IF kind = 'append' THEN
        EXECUTE format('CREATE TEMP TABLE rc_have ON COMMIT DROP AS
                          SELECT md5(row(%s)::text) AS h FROM public.%I x WHERE x.%I >= %L::timestamp',
                       (SELECT string_agg('x.' || v, ',') FROM unnest(cmp) v), t, mcol, w);
        EXECUTE format('WITH ins AS (INSERT INTO public.%I (%s) SELECT %s FROM rc_in s
                          WHERE md5(row(%s)::text) NOT IN (SELECT h FROM rc_have)%s
                          ON CONFLICT DO NOTHING RETURNING 1) SELECT count(*) FROM ins',
                       t, array_to_string(ins_cols, ','), array_to_string(sel, ','),
                       (SELECT string_agg('s.' || v, ',') FROM unnest(cmp) v), extra) INTO n;
    ELSE
        -- Beide Seiten haben unabhaengig einen neuen Datensatz unter derselben Nummer.
        IF has_created AND mcol = pk THEN
            EXECUTE format('SELECT count(*) FROM rc_in s JOIN public.%I x ON x.%I = s.%I
                             WHERE s.created_at >= %L::timestamp AND x.created_at >= %L::timestamp
                               AND md5(row(%s)::text) <> md5(row(%s)::text)',
                           t, mcol, mcol, w, w,
                           (SELECT string_agg('x.' || v, ',') FROM unnest(cmp) v),
                           (SELECT string_agg('s.' || v, ',') FROM unnest(cmp) v)) INTO clash;
        END IF;
        IF cardinality(set_cols) > 0 THEN
            EXECUTE format('WITH u AS (UPDATE public.%I x SET (%s) = ROW(%s) FROM rc_in s
                              WHERE x.%I = s.%I AND s.%I > x.%I%s%s RETURNING 1) SELECT count(*) FROM u',
                           t, array_to_string(set_cols, ','), array_to_string(set_sel, ','),
                           mcol, mcol, vcol, vcol, extra,
                           CASE WHEN has_created AND mcol = pk
                                THEN format(' AND NOT (s.created_at >= %L::timestamp AND x.created_at >= %L::timestamp)', w, w)
                                ELSE '' END) INTO upd;
        END IF;
        EXECUTE format('WITH ins AS (INSERT INTO public.%I (%s) SELECT %s FROM rc_in s
                          WHERE NOT EXISTS (SELECT 1 FROM public.%I x WHERE x.%I = s.%I)%s
                          ON CONFLICT DO NOTHING RETURNING 1) SELECT count(*) FROM ins',
                       t, array_to_string(ins_cols, ','), array_to_string(sel, ','),
                       t, mcol, mcol, extra) INTO n;
        seq := pg_get_serial_sequence(format('public.%I', t), pk);
        IF seq IS NOT NULL THEN
            EXECUTE format('SELECT setval(%L, GREATEST((SELECT max(%I) FROM public.%I), 1))', seq, pk, t);
        END IF;
    END IF;
    RAISE NOTICE 'rimperio-merge %|%|%|%', t, n, upd, clash;
END
\$rc\$;
SQL
}

# Spalten einer Tabelle (eigene, laufende Datenbank), in Reihenfolge.
_table_cols() {
    psql_local "SELECT string_agg(quote_ident(column_name), ',' ORDER BY ordinal_position)
                  FROM information_schema.columns WHERE table_schema = 'public' AND table_name = '$1'"
}
_has_col() {
    [ "$(psql_local "SELECT 1 FROM information_schema.columns
                      WHERE table_schema = 'public' AND table_name = '$1' AND column_name = '$2'")" = "1" ]
}

# Holt die eigenen Zeilen seit dem letzten gemeinsamen Stand heraus. Die
# Datenbank ist dabei abgeschottet: Ist PostgreSQL nicht an, wird es nur im
# Container und nur ueber den lokalen Socket kurz gestartet (kein Netz).
merge_export() {
    MERGE_DIR=""
    local since_at; since_at="$(node_state_get repl_ok_at)"
    if ! [[ "$since_at" =~ ^[0-9]+$ ]]; then
        event "merge" "Kein gemeinsamer Stand bekannt - nichts zu retten"
        return 1
    fi
    local since=$((since_at - 30))
    local dir; dir="$STATE_DIR/merge/$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$dir"; chmod 700 "$STATE_DIR/merge" "$dir"
    local pgdata started="" i
    pgdata="$(pg_container_pgdata)"; pgdata="${pgdata:-/var/lib/postgresql/data}"
    if ! psql_local "SELECT 1" >/dev/null; then
        container_running "$PG_C" || { event "error" "Rettung: Postgres-Container laeuft nicht"; return 1; }
        docker exec -u postgres "$PG_C" pg_ctl -D "$pgdata" -w -t 180 \
            -o "-c listen_addresses='' -c archive_mode=off" start >/dev/null 2>"$dir/start.err" \
            || { event "error" "Rettung: Datenbank laesst sich nicht lokal starten"; return 1; }
        started="yes"
        for ((i = 0; i < 60; i++)); do psql_local "SELECT 1" >/dev/null && break; sleep 1; done
    fi
    local spec t a b cols rows total=0
    for spec in $MERGE_NEWEST $MERGE_APPEND; do
        IFS=: read -r t a b <<<"$spec"
        local vcol="${b:-$a}"
        cols="$(_table_cols "$t")"
        [ -n "$cols" ] && _has_col "$t" "$vcol" || continue
        if ! timeout 900 docker exec -u postgres "$PG_C" psql -X -q -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" \
                -c "COPY (SELECT $cols FROM public.$t WHERE $vcol >= to_timestamp($since) AT TIME ZONE 'UTC') TO STDOUT" \
                > "$dir/$t.copy" 2>>"$dir/export.err"; then
            : > "$dir/$t.copy"
        fi
        rows="$(wc -l < "$dir/$t.copy")"
        if [ "$rows" -eq 0 ]; then rm -f -- "${dir:?}/${t:?}.copy"; continue; fi
        printf '%s\n' "$cols" > "$dir/$t.cols"
        total=$((total + rows))
    done
    printf 'since=%s\nnode=%s\n' "$since" "$(cget NODE_NAME)" > "$dir/info"
    if [ -n "$started" ]; then
        docker exec -u postgres "$PG_C" pg_ctl -D "$pgdata" -m fast -w -t 120 stop >/dev/null 2>&1 || true
    fi
    # Nur die letzten fuenf Rettungen behalten.
    local old
    while IFS= read -r old; do
        [ -n "$old" ] && [[ "$old" == "$STATE_DIR/merge/"* ]] && rm -rf -- "${old:?}"
    done < <(find "$STATE_DIR/merge" -mindepth 1 -maxdepth 1 -type d | sort | head -n -5)
    MERGE_DIR="$dir"
    event "merge" "Gerettet seit $(date -d "@$since" '+%F %T'): $total Zeile(n) - werden beim Partner eingespielt"
    return 0
}

# Spielt die geretteten Zeilen beim Gewinner ein (durch den Tunnel).
merge_import() {  # merge_import VERZEICHNIS
    local dir="$1" since spec t a b mode summary="" err
    since="$(sed -n 's/^since=//p' "$dir/info" 2>/dev/null)"
    [[ "$since" =~ ^[0-9]+$ ]] || return 1
    local PEER_DB_USER PEER_DB_PW; peer_db_login
    for spec in $MERGE_NEWEST $MERGE_APPEND; do
        IFS=: read -r t a b <<<"$spec"
        [ -f "$dir/$t.copy" ] || continue
        if [ -n "$b" ]; then mode="newest"; else mode="append"; b="$a"; fi
        local cols; cols="$(cat "$dir/$t.cols")"
        {
            echo "BEGIN;"
            # Als Besitzer der Tabellen (das Replikationskonto ist Mitglied).
            [ "$PEER_DB_USER" != "$DB_USER" ] && echo "SET LOCAL ROLE \"$DB_USER\";"
            echo "SET LOCAL statement_timeout = '15min';"
            echo "CREATE TEMP TABLE rc_in ON COMMIT DROP AS SELECT $cols FROM public.$t WITH NO DATA;"
            echo "COPY rc_in ($cols) FROM STDIN;"
            cat "$dir/$t.copy"
            printf '\\.\n'
            merge_sql "$t" "$mode" "$a" "$b" "$since"
            echo "COMMIT;"
        } > "$dir/$t.sql"
        err="$(PGPASSWORD="$PEER_DB_PW" timeout 1800 docker exec -i -u postgres -e PGPASSWORD -e PGCONNECT_TIMEOUT=10 "$PG_C" \
            psql -X -q -v ON_ERROR_STOP=1 -h cluster-peer -p 5432 -U "$PEER_DB_USER" -d "$DB_NAME" -f - \
            < "$dir/$t.sql" 2>&1 >/dev/null)"
        rm -f -- "${dir:?}/${t:?}.sql"
        local line n u x
        line="$(grep -o 'rimperio-merge .*' <<<"$err" | tail -n1)"
        if [ -z "$line" ] || grep -q 'ERROR' <<<"$err"; then
            summary="$summary $t: Fehler;"
            printf '%s\n' "$err" > "$dir/$t.err"
            continue
        fi
        IFS='|' read -r _ n u x <<<"${line#rimperio-merge }"
        [ "${n:-0}${u:-0}${x:-0}" = "000" ] && continue
        summary="$summary $t: +${n:-0}"
        [ "${u:-0}" != "0" ] && summary="$summary, ${u} aktualisiert"
        [ "${x:-0}" != "0" ] && summary="$summary, ${x} Konflikt(e) - Partner behalten"
        summary="$summary;"
    done
    event "merge" "Zusammengefuehrt:${summary:- nichts Neues}"
    return 0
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
        local t_kind; t_kind="$(grep '^kind=' "$STATE_DIR/takeover" | cut -d= -f2-)"
        takeover_json="{\"id\":$(json_str "$t_id"),\"at\":$(json_num "$t_at"),\"node\":$(json_str "$t_node"),\"from\":$(json_str "$t_from"),\"reason\":$(json_str "$t_reason"),\"kind\":$(json_str "${t_kind:-takeover}")}"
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
        printf '"nic_layout":%s,"leader":%s,"net_mode":%s,' "$(json_str "$(cget NIC_LAYOUT single)")" "$(json_str "$leader")" "$(json_str "$(net_mode)")"
        printf '"dns":{"name":%s,"provider":%s,"ttl":%s,"points_to":%s,"owner":%s},' \
            "$(json_str "$(cget DNS_NAME)")" "$(json_str "$(cget DNS_PROVIDER)")" "$(json_num "$(cget DNS_TTL 60)")" \
            "$(json_str "$G_DNS_IP")" "$(json_str "$G_DNS_OWNER")"
        printf '"failover_timeout":%s,"failback":{"auto":%s,"paused":%s,"ready":%s},' \
            "$(json_num "$FAILOVER_TIMEOUT")" "$(json_bool "$(cget AUTO_FAILBACK yes)")" \
            "$( [ "$(node_state_get failback_paused)" = "1" ] && echo true || echo false)" "$(json_bool "$G_FAILBACK_READY")"
        printf '"time":{"ntp_synced":%s,"skew_ms":%s,"warn_ms":%s},' \
            "$( case "$G_NTP" in yes) echo true ;; no) echo false ;; *) echo null ;; esac)" \
            "$(json_num "$G_SKEW_MS")" "$(json_num "$SKEW_WARN_MS")"
        printf '"node":{"name":%s,"id":%s,"lan_ip":%s,"public_ip":%s,"sync_ip":%s,"vrrp":%s,"pg_role":%s,"streaming":%s,"timeline":%s,"lsn":%s,"version":%s,"gateway_ok":%s},' \
            "$(json_str "$(cget NODE_NAME)")" "$(json_num "$(cget NODE_ID)")" "$(json_str "$(cget LAN_IP)")" "$(json_str "$(cget PUBLIC_IP "$(cget LAN_IP)")")" "$(json_str "$(cget SYNC_IP)")" \
            "$(json_str "$(vrrp_state)")" "$(json_str "$L_PG")" "$(json_bool "$L_STREAM")" "$(json_num "$L_TL")" "$(json_str "$L_LSN")" \
            "$(json_str "$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION" 2>/dev/null)")" "$(json_bool "${G_GW_OK:-yes}")"
        printf '"peer":{"name":%s,"address":%s,"lan_ip":%s,"public_ip":%s,"reachable":%s,"ping":%s,"vrrp":%s,"pg_role":%s,"streaming":%s,"timeline":%s,"lsn":%s,"version":%s,"last_seen":%s,"configured":%s},' \
            "$(json_str "$(cget PEER_NAME)")" "$(json_str "$(cget PEER_ADDR)")" "$(json_str "$(cget PEER_LAN_IP)")" \
            "$(json_str "$(cget PEER_PUBLIC_IP "$(cget PEER_LAN_IP)")")" "$(json_bool "$P_SEEN")" "$(json_bool "${G_PEER_ICMP:-no}")" "$(json_str "$P_VRRP")" "$(json_str "$P_PG")" \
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
G_SKEW_MS=""; G_SKEW_WARNED="no"; G_NTP="unknown"; LAST_NTP_CHECK=0
G_DNS_OWNER="unknown"; G_DNS_IP=""; LAST_DNS_CHECK=0; G_FAILBACK_READY="no"
PEER_LOST_SINCE=""; PEER_PGDOWN_SINCE=""; NOTSTREAM_SINCE=""; DAEMON_START=""; GW_DOWN_SINCE=""
FAILBACK_OK_SINCE=""
LAST_FP=""; LAST_SYNC_TRY=0; LAST_PENDING_CALC=0; LAST_ACTION=""; LAST_ACTION_AT=0
LAST_UPDATE_TRY=""

# userns-remap (server/deploy/rimperio-userns.sh): UID n im Container ist auf
# dem Host USERNS_BASE+n. Ohne Unterschale aufrufen (setzt globale Werte),
# alle 5 Minuten frisch.
userns_refresh() {
    local t i r b=0
    t="$(date +%s)"
    (( t - USERNS_AT < 300 )) && return 0
    # Docker (noch) nicht da: alten Wert behalten und bald erneut fragen.
    i="$(docker info --format '{{json .SecurityOptions}}|{{.DockerRootDir}}' 2>/dev/null)" || return 0
    case "$i" in
        *name=userns*) r="${i#*|}"; b="${r##*/}"; b="${b%%.*}"; [[ "$b" =~ ^[0-9]+$ ]] || b=0 ;;
    esac
    USERNS_BASE="$b"; USERNS_AT="$t"
}

# Besitzer der Dateien, die Container lesen oder schreiben.
container_owners() {
    userns_refresh
    (( USERNS_AT > 0 )) || return 0     # Docker noch nie erreicht: nichts raten
    [ -d "$PG_SECRET_DIR" ] && chown -R "$USERNS_BASE:$USERNS_BASE" "$PG_SECRET_DIR"
    [ -d "$LINK_DIR" ] && chown -R "$((USERNS_BASE + LINK_UID)):$((USERNS_BASE + LINK_UID))" "$LINK_DIR"
    [ -d "$SHARE/requests" ] && chown "$((USERNS_BASE + APP_UID)):$((USERNS_BASE + APP_UID))" "$SHARE/requests"
    return 0
}

process_requests() {
    local f req
    mkdir -p "$SHARE/requests"; chmod 700 "$SHARE/requests"
    container_owners
    for f in "$SHARE/requests"/*.req; do
        [ -f "$f" ] || continue
        req="$(head -c 80 "$f" | head -n1 | tr -cd 'a-z0-9 .-')"
        rm -f "$f"
        case "$req" in
            "sync-now")
                event "sync" "Abgleich von Hand angestossen (Oberflaeche)"
                if sync_run; then G_SYNC_ERROR=""; else G_SYNC_ERROR="$SYNC_LAST_ERROR"; fi ;;
            "sync-mode auto"|"sync-mode manual")
                set_sync_mode "${req#sync-mode }" both ;;
            "failback on"|"failback off"|"failback now")
                # Zurueckholen kann nur Knoten 1 - steht die Oberflaeche auf
                # Knoten 2 (er ist gerade aktiv), geht die Bitte dorthin.
                local fb="${req#failback }"
                if [ "$(cget NODE_ID)" = "1" ]; then
                    failback_set "$fb"
                elif [ "$(peer_ctl "failback-$fb" 300 </dev/null 2>/dev/null | head -n1)" = "ok" ]; then
                    event "failback" "Rueckkehr zu Knoten 1 ($fb) an $(cget PEER_NAME) weitergegeben"
                else
                    event "error" "Knoten 1 nicht erreichbar - Rueckkehr ($fb) nicht gesetzt"
                fi ;;
            "rolling-update "*)
                local ref="${req#rolling-update }"
                if valid_ref "$ref"; then
                    event "update" "Rollierendes Update auf $ref angefordert (Oberflaeche)"
                    systemd-run --unit="rimperio-cluster-update-$(now)" --collect \
                        "$BIN" update "$ref" --yes >/dev/null 2>&1 \
                        || event "error" "Rollierendes Update nicht gestartet"
                else
                    dlog "Ungueltiges Update-Ziel verworfen: $ref"
                fi ;;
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
    # Nur nach oben: beim rollierenden Update ist der Standby kurz NEUER als der
    # Primary - dann nie zurueck auf den alten Stand.
    version_gt "$P_VERSION" "$version" || return 0
    [ "$LAST_UPDATE_TRY" = "$P_COMMIT" ] && return 0
    LAST_UPDATE_TRY="$P_COMMIT"
    local script="$INSTALL_DIR/server/backend/scripts/rimperio-update.sh"
    [ -f "$script" ] || return 0
    event "update" "Partner laeuft mit $P_VERSION, hier $version - ziehe nach"
    systemd-run --unit="rimperio-cluster-follow-$(now)" --collect \
        bash "$script" apply --dir "$INSTALL_DIR" --ref "$P_COMMIT" >/dev/null 2>&1 \
        || event "error" "Nachziehen des Updates nicht gestartet"
}

# NTP ist Pflicht: eigene Synchronisierung (jede Minute) und Abweichung zum
# Partner (bei jedem Blick). Gewarnt wird einmal beim Ueberschreiten.
check_time() {
    local t; t="$(now)"
    if [ $((t - LAST_NTP_CHECK)) -ge 60 ]; then
        LAST_NTP_CHECK="$t"
        case "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" in
            yes) G_NTP="yes" ;;
            no)  G_NTP="no" ;;
            *)   G_NTP="unknown" ;;
        esac
    fi
    G_SKEW_MS="${P_SKEW_MS:-}"
    [ -n "$G_SKEW_MS" ] || return 0
    local abs="${G_SKEW_MS#-}"
    if [ "$abs" -ge "$SKEW_WARN_MS" ] && [ "$G_SKEW_WARNED" != "yes" ]; then
        G_SKEW_WARNED="yes"
        event "time" "Uhrzeit weicht $((G_SKEW_MS / 1000)) s vom Partner ab (Grenze $((SKEW_WARN_MS / 1000)) s) - NTP pruefen (timedatectl)"
    elif [ "$abs" -lt $((SKEW_WARN_MS / 2)) ] && [ "$G_SKEW_WARNED" = "yes" ]; then
        G_SKEW_WARNED="no"
        event "time" "Uhrzeit wieder im Rahmen (${G_SKEW_MS} ms Abweichung)"
    fi
}

# Darf Knoten 1 die Rolle zurueckholen? Erst wenn er lange genug sauber
# mitlaeuft (gleiche Version, kaum Rueckstand).
check_failback() {
    local t="$1" ok="no"
    if [ "$(cget NODE_ID)" = "1" ] && [ "$(cget AUTO_FAILBACK yes)" = "yes" ] \
       && [ "$(node_state_get failback_paused)" != "1" ] && ! hold_active \
       && [ "$L_PG" = "standby" ] && [ "$L_STREAM" = "yes" ] \
       && [ "$P_SEEN" = "yes" ] && [ "$P_PG" = "primary" ] \
       && [ "$P_VERSION" = "$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION" 2>/dev/null)" ]; then
        local lag=$(( $(lsn_int "$P_LSN") - $(lsn_int "$L_LSN") ))
        [ "$lag" -lt "$FAILBACK_MAX_LAG" ] && ok="yes"
    fi
    if [ "$ok" = "yes" ]; then
        FAILBACK_OK_SINCE="${FAILBACK_OK_SINCE:-$t}"
    else
        FAILBACK_OK_SINCE=""
    fi
    G_FAILBACK_READY="no"
    [ -n "$FAILBACK_OK_SINCE" ] && [ $((t - FAILBACK_OK_SINCE)) -ge "$FAILBACK_STABLE" ] && G_FAILBACK_READY="yes"
    return 0
}

reconcile_once() {
    conf_load || return 0
    load_runtime
    apply_timings "$(cget FAILOVER_TIMEOUT 60)"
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
    # Letzter Zeitpunkt, zu dem der Partner alles von uns hatte (fuer die
    # Rettung nach einer Netztrennung).
    if [ "$L_PG" = "primary" ] && [ "$P_SEEN" = "yes" ] && [ "$P_STREAM" = "yes" ]; then
        node_state_set repl_ok_at "$t"
    fi
    check_time
    check_failback "$t"
    # Modus dns: wohin zeigt der Cluster-Eintrag? Als Primary ohne Partner bei
    # jedem Blick (Schiedsrichter), sonst jede Minute.
    if [ "$(net_mode)" = "dns" ]; then
        if { [ "$L_PG" = "primary" ] && [ "$P_SEEN" != "yes" ] && [ -n "$PEER_LOST_SINCE" ]; } \
           || [ $((t - LAST_DNS_CHECK)) -ge 60 ]; then
            LAST_DNS_CHECK="$t"
            G_DNS_OWNER="$(dns_owner)"; G_DNS_IP="$(dns_get 2>/dev/null || true)"
        fi
    fi

    # Ohne Partner (erster Knoten, noch niemand beigetreten): allein Primary.
    if [ -z "$(cget PEER_ADDR)" ]; then
        if [ "$L_PG" = "fenced" ]; then
            do_promote "einzelner Knoten, kein Partner"
        fi
        if [ "$(net_mode)" = "dns" ] && [ "$L_PG" = "primary" ] && [ "$G_DNS_OWNER" != "self" ] \
           && [ -n "$(cget DNS_NAME)" ]; then
            dns_set "$(cget PUBLIC_IP)" && G_DNS_OWNER="self"
        fi
        return 0
    fi

    D_LOCAL="$L_PG"; D_LAST_ROLE="$(node_state_get last_role)"; D_STREAMING="$L_STREAM"
    D_NOTSTREAM_SECS=$(( NOTSTREAM_SINCE ? t - NOTSTREAM_SINCE : 0 ))
    if [ "$(net_mode)" = "dns" ]; then D_VRRP="$(dns_node_state)"; else D_VRRP="$(vrrp_state)"; fi
    D_PEER_SEEN="$P_SEEN"; D_PEER_PG="$P_PG"; D_PEER_VRRP="$P_VRRP"
    D_PEER_ICMP="$G_PEER_ICMP"; D_GW_OK="$G_GW_OK"
    D_GW_DOWN_SECS=$(( GW_DOWN_SINCE ? t - GW_DOWN_SINCE : 0 ))
    D_PEER_LOST_SECS=$(( PEER_LOST_SINCE ? t - PEER_LOST_SINCE : 0 ))
    D_PEER_PGDOWN_SECS=$(( PEER_PGDOWN_SINCE ? t - PEER_PGDOWN_SINCE : 0 ))
    D_BOOT_SECS=$(( t - DAEMON_START ))
    D_DATA_CMP="$(compare_data "$L_TL" "$L_LSN" "$P_TL" "$P_LSN")"
    D_NODE_ID="$(cget NODE_ID 1)"
    D_NET_MODE="$(net_mode)"; D_DNS_OWNER="$G_DNS_OWNER"; D_FAILBACK_READY="$G_FAILBACK_READY"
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
            # Modus dns: erst den Eintrag umsetzen - klappt das nicht, keine
            # Uebernahme (der DNS-Anbieter ist der Schiedsrichter).
            if [ "$(net_mode)" = "dns" ] && [ "$P_SEEN" != "yes" ]; then
                if ! dns_set "$(cget PUBLIC_IP)"; then
                    event "error" "Uebernahme abgebrochen: DNS-Eintrag nicht umsetzbar ($DNS_LAST_ERROR)"
                    action_unlock; return 0
                fi
                G_DNS_OWNER="self"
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
                if [ "$(net_mode)" = "dns" ] && [ "$G_DNS_OWNER" = "peer" ]; then
                    do_fence "$(cget DNS_NAME) zeigt auf $(cget PEER_NAME) - der Partner hat uebernommen"
                elif [ "$G_GW_OK" = "no" ]; then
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
        failback)
            if do_switchover failback; then
                FAILBACK_OK_SINCE=""
            else
                event "error" "Rueckkehr zu Knoten 1 nicht moeglich: $SWITCH_ERROR"
                hold_set 300
            fi ;;
        dns_claim)
            if dns_set "$(cget PUBLIC_IP)"; then
                G_DNS_OWNER="self"
                event "dns" "$(cget DNS_NAME) zeigt jetzt auf $(cget NODE_NAME) ($(cget PUBLIC_IP))"
            else
                event "error" "DNS-Eintrag nicht umsetzbar: $DNS_LAST_ERROR"
            fi ;;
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
        bao_tick || true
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
REMOTE_VERBS="status manifest push export export-all step-down step-down-keep fence ping bao-key sync-mode-auto sync-mode-manual vip-yield takeover peer-left update failback-on failback-off failback-now"
cmd_ssh_gate() {
    local verb="${SSH_ORIGINAL_COMMAND:-}" v
    for v in $REMOTE_VERBS; do
        [ "$verb" = "$v" ] && exec sudo -n "$BIN" _remote "$verb"
    done
    echo "Nicht erlaubt." >&2
    exit 1
}

# Einmaliger Beitrittsschluessel (aus dem Beitrittsblock): darf genau eins -
# die Beitrittsanfrage abgeben. Die Absenderadresse setzt sshd, nicht der
# Beitretende; sie steht als erste Zeile vor der Anfrage.
cmd_join_gate() {
    local client="${SSH_CLIENT%% *}"
    valid_ipv4 "$client" || client=""
    { printf 'client_ip=%s\n' "$client"; head -c 65536; } | exec sudo -n "$BIN" _remote join
}

cmd_remote() {  # als root, ueber sudo
    [ "$(id -u)" -eq 0 ] || die "Nur ueber sudo."
    conf_load || die "Kein Cluster konfiguriert."
    load_runtime
    case "${1:-}" in
        ping) echo "pong" ;;
        bao-key)
            # Schluessel des OpenBao-Verbunds fuer den Partner - nur vom Primary.
            read_local_pg
            [ "$L_PG" = "primary" ] && bao_avail || { echo "fehler: hier fuehrt OpenBao nicht"; exit 1; }
            local key; key="$("$HOSTD_BIN" bao-cluster key-export 2>/dev/null | base64 -w0)"
            [ -n "$key" ] || { echo "fehler: kein Schluessel"; exit 1; }
            echo "ok"; echo "$key" ;;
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
            echo "time=$(now)"
            echo "time_ms=$(date +%s%3N)" ;;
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
        step-down|step-down-keep)
            action_lock 120 || { echo "busy"; exit 1; }
            hold_set 300
            # Von Hand weggeholt: Knoten 1 holt sich die Rolle nicht von selbst zurueck.
            [ "$1" = "step-down" ] && [ "$(cget NODE_ID)" = "1" ] && node_state_set failback_paused 1
            node_state_set clean_stepdown 1
            # OpenBao geordnet an den Partner (er wird gleich Primary).
            bao_avail && bao_cl handover >/dev/null 2>&1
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
        failback-on|failback-off|failback-now)
            [ "$(cget NODE_ID)" = "1" ] || { echo "fehler: nur Knoten 1"; exit 1; }
            failback_set "${1#failback-}" >/dev/null 2>&1 && echo "ok" || echo "fehler: $SWITCH_ERROR" ;;
        vip-yield)
            mkdir -p "$RUN_DIR"
            echo "$(( $(now) + 60 ))" > "$RUN_DIR/yield-until"
            event "vrrp" "Cluster-IP geht an den Primary $(cget PEER_NAME)" >/dev/null 2>&1
            echo "ok" ;;
        takeover)
            # Der Partner moechte abgeben (Verlassen, Update): wir holen.
            action_lock 300 || { echo "busy"; exit 1; }
            if do_switchover update >/dev/null 2>&1; then echo "ok"; else echo "fehler: $SWITCH_ERROR"; fi
            action_unlock ;;
        peer-left)
            action_lock 120 || { echo "busy"; exit 1; }
            read_local_pg
            [ "$L_PG" = "primary" ] || { echo "fehler: dieser Knoten ist nicht Primary"; action_unlock; exit 1; }
            forget_peer "hat den Cluster geordnet verlassen" >/dev/null 2>&1
            action_unlock
            echo "ok" ;;
        update)
            # Ziel (Tag oder Commit) kommt ueber stdin, nie als Argument.
            local ref; ref="$(head -c 128 | head -n1 | tr -d '[:space:]')"
            valid_ref "$ref" || { echo "fehler: ungueltiger Stand"; exit 1; }
            read_local_pg
            [ "$L_PG" = "standby" ] || { echo "fehler: nur der Standby wird zuerst aktualisiert"; exit 1; }
            run_update "$ref" >/dev/null 2>&1 && echo "ok" || echo "fehler: Update fehlgeschlagen (rimperio-cluster events)" ;;
        join)
            accept_join ;;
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
    apply_timings "$(cget FAILOVER_TIMEOUT 60)"
    echo -e "${BOLD}RIMPERIO-Cluster $(cget CLUSTER_ID)${NC}  ($(cget MODE))"
    if [ "$(net_mode)" = "dns" ]; then
        local dip; dip="$(dns_get 2>/dev/null || echo '?')"
        echo "  Netzmodus:      getrennte Netze - DNS-Failover ($(cget DNS_PROVIDER))"
        echo "  Cluster-Name:   $(cget DNS_NAME) -> $dip  (TTL $(cget DNS_TTL 60) s; hier $(cget PUBLIC_IP), Partner $(cget PEER_PUBLIC_IP))"
    elif [ -n "$(cget VIP)" ]; then
        echo "  Netzmodus:      gleiches Netz - Cluster-IP"
        echo "  Cluster-IP:     $(cget VIP)/$(cget VIP_PREFIX)  (VRID $(cget VRID))"
    fi
    echo "  Failover:       nach ${FAILOVER_TIMEOUT} s; Rueckkehr zu Knoten 1: $( [ "$(cget AUTO_FAILBACK yes)" = "yes" ] && { [ "$(node_state_get failback_paused)" = "1" ] && echo "pausiert (rimperio-cluster failback on)" || echo automatisch; } || echo aus)"
    echo "  Netzwerk:       $( [ "$(cget NIC_LAYOUT)" = "split" ] && echo "eigene NIC fuer den Abgleich ($(cget SYNC_IF))" || echo "eine NIC fuer alles ($(cget LAN_IF))")"
    echo ""
    echo -e "  ${BOLD}Dieser Knoten${NC}  $(cget NODE_NAME) (Knoten $(cget NODE_ID), $(cget LAN_IP))"
    echo "    Cluster-IP:   $(vrrp_state)"
    echo "    Datenbank:    $L_PG$( [ "$L_PG" = "standby" ] && echo " - empfaengt: $L_STREAM")  (Zeitleiste ${L_TL:-?}, Stand ${L_LSN:-?})"
    echo "    Pruefziele:   $(gateway_ok && echo ok || echo NICHT erreichbar)  ($(cget GW_TARGETS '-'))"
    if bao_avail; then
        bao_read
        local bt="nicht im Verbund"
        if [ "${BAO[sealed]:-}" = "true" ]; then bt="versiegelt${BAO[unseal_blocked]:+ (gesperrt: Rolle $(get_role_file))}"
        elif [ "${BAO[leads_alone]:-}" = "true" ]; then bt="fuehrt (einziger Waehler)"
        elif [ "${BAO[follows]:-}" = "true" ]; then bt="folgt $(cget PEER_NAME) (Nicht-Waehler)"
        fi
        echo "    OpenBao:      $bt - rimperio-$(bao_node)$( [ -n "$(env_get CLUSTER_OPENBAO_ADDR)" ] && echo ", Backend nutzt OpenBao" || echo ", Backend noch ohne OpenBao")"
    fi
    if [ "$(env_get RIMPERIO_DB_SOURCE)" = "openbao" ]; then
        echo "    DB-Konten:    kurzlebig aus OpenBao (kein Passwort in der .env)"
    elif [ "$(env_get RIMPERIO_DB_DYNAMIC)" = "off" ]; then
        echo "    DB-Konten:    Passwort in der .env (RIMPERIO_DB_DYNAMIC=off)"
    else
        echo "    DB-Konten:    Passwort in der .env - Umstellung, sobald OpenBao auf beiden Knoten im Verbund steht (ab 0.58)"
    fi
    echo "    Uhrzeit:      NTP $(timedatectl show -p NTPSynchronized --value 2>/dev/null | sed 's/yes/synchronisiert/;s/no/NICHT synchronisiert/')$( [ -n "$P_SKEW_MS" ] && echo ", Abweichung zum Partner ${P_SKEW_MS} ms")"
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
    action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt - gleich noch einmal."
    log_info "Bitte $(cget PEER_NAME), die Datenbank sauber abzugeben ..."
    do_switchover switchover || die "$SWITCH_ERROR"
    action_unlock
    log_ok "Dieser Knoten ist jetzt Primary. $(cget PEER_NAME) folgt in wenigen Sekunden als Standby."
    [ "$(cget NODE_ID)" = "2" ] && log_info "Knoten 1 holt sich die Rolle nicht von selbst zurueck, bis: rimperio-cluster failback on (auf Knoten 1)"
    return 0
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
    have python3 || need+=(python3)
    have timedatectl || need+=(systemd-timesyncd)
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
    PermitOpen 127.0.0.1:$(env_get DB_HOST_PORT 5432) 127.0.0.1:$(cget API_PORT 18000) 127.0.0.1:$(env_get OPENBAO_HOST_PORT 18200) 127.0.0.1:$(env_get OPENBAO_CLUSTER_HOST_PORT 18201)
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
    for v in $REMOTE_VERBS join; do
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
    chmod 700 "$LINK_DIR"; chmod 600 "$LINK_DIR/id_ed25519"
    container_owners
    [ -f /etc/ssh/ssh_host_ed25519_key.pub ] || ssh-keygen -q -A
}

host_pubkey() { cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub; }
host_fingerprint() { ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub | awk '{print $2}'; }

# authorized_keys fuer das Konto: Steuerschluessel (nur der erzwungene Befehl)
# und Tunnelschluessel (nur die zwei Ports) des Partners - im gleichen Netz nur
# von seinen Adressen. Dazu, solange ein Beitrittsblock offen ist, dessen
# Einmalschluessel (nur die Beitrittsanfrage, mit Ablaufzeit).
write_authorized_keys() {
    local from="" ctl="" link="" exp jk="$STATE_DIR/join/key.pub"
    if [ -f "$CONF_DIR/peer_keys" ]; then
        ctl="$(sed -n 1p "$CONF_DIR/peer_keys")"; link="$(sed -n 2p "$CONF_DIR/peer_keys")"
        valid_pubkey "$ctl" && valid_pubkey "$link" || { ctl=""; link=""; }
    fi
    [ "$(net_mode)" = "vip" ] && [ -n "$(cget PEER_FROM)" ] && from="from=\"$(cget PEER_FROM)\","
    {
        echo "# RIMPERIO-Cluster - von rimperio-cluster geschrieben"
        if [ -n "$ctl" ]; then
            echo "${from}restrict,command=\"$BIN _ssh\" $ctl"
            echo "${from}restrict,port-forwarding,permitopen=\"127.0.0.1:$(env_get DB_HOST_PORT 5432)\",permitopen=\"127.0.0.1:$(cget API_PORT 18000)\",permitopen=\"127.0.0.1:$(env_get OPENBAO_HOST_PORT 18200)\",permitopen=\"127.0.0.1:$(env_get OPENBAO_CLUSTER_HOST_PORT 18201)\",command=\"/bin/false\" $link"
        fi
        exp="$(cat "$STATE_DIR/join/expires" 2>/dev/null)"
        if [ -f "$jk" ] && [[ "$exp" =~ ^[0-9]+$ ]] && [ "$exp" -gt "$(now)" ] && valid_pubkey "$(cat "$jk")"; then
            echo "restrict,command=\"$BIN _join\",expiry-time=\"$(date -d "@$exp" +%Y%m%d%H%M)\" $(cat "$jk")"
        fi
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
    container_owners
}

write_pg_secrets() {
    printf '%s\n' "$1" | write_atomic "$PG_SECRET_DIR/repl_password" 600
    printf '%s\n' "$(cget NODE_NAME)" | write_atomic "$PG_SECRET_DIR/node_name" 600
    printf '%s\n' "$(slot_for "$(cget NODE_NAME)")" | write_atomic "$PG_SECRET_DIR/slot_name" 600
    container_owners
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
    local mode balance peer_flag http_port https_port check_port local_ip peer_ip fritzweb_port fritzweb
    mode="$(cget MODE)"; http_port="$(cget HTTP_PORT 80)"; https_port="$(cget HTTPS_PORT 443)"
    # Oberflaeche der FRITZ!Box auf eigenem Port (eigene Herkunft im Browser)
    fritzweb_port="$(env_get FRITZWEB_PORT 8444)"; fritzweb=""
    check_port="$(cget CHECK_PORT 8099)"; local_ip="$(cget LAN_IP)"; peer_ip="$(cget PEER_LAN_IP)"
    if [ "$mode" = "active-active" ]; then
        balance="balance source
    hash-type consistent"
        peer_flag=""
    else
        balance="balance first"
        peer_flag=" backup"
    fi
    if [[ "$fritzweb_port" =~ ^[0-9]+$ ]] && [ "$fritzweb_port" -gt 0 ]; then
        fritzweb="
frontend rimperio_fritzweb
    bind $(cget VIP):$fritzweb_port
    default_backend rimperio_fritzweb

backend rimperio_fritzweb
    $balance
    option httpchk
    http-check send meth GET uri /api/health ver HTTP/1.1 hdr Host rimperio-cluster
    http-check expect status 200
    default-server inter 2s fall 3 rise 2 on-marked-down shutdown-sessions send-proxy-v2 check port $check_port
    server $(cget NODE_NAME) $local_ip:$fritzweb_port
    server $(cget PEER_NAME) $peer_ip:$fritzweb_port$peer_flag
"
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
$fritzweb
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
    bao_env || true
}

prepare_dirs() {
    mkdir -p "$STATE_DIR" "$SHARE" "$SHARE/requests" "$SYNC_DIR" "$RUN_DIR"
    chmod 711 "$STATE_DIR"; chmod 755 "$SHARE"; chmod 700 "$SHARE/requests"; chmod 700 "$SYNC_DIR" "$RUN_DIR"
    container_owners
}

start_ha_services() {
    if [ "$(net_mode)" = "vip" ]; then
        systemctl enable haproxy >/dev/null 2>&1; systemctl restart haproxy || die "HAProxy startet nicht (journalctl -u haproxy)."
        systemctl enable keepalived >/dev/null 2>&1; systemctl restart keepalived || die "keepalived startet nicht (journalctl -u keepalived)."
    else
        # Getrennte Netze: keine gemeinsame IP - der DNS-Eintrag zeigt auf den
        # aktiven Knoten, dessen Caddy die API ohnehin zum Leader leitet.
        systemctl disable --now keepalived haproxy >/dev/null 2>&1 || true
    fi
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

ask_network() {  # ask_network VORGABE_PRUEFZIELE - fragt NIC-Aufteilung, LAN und Sync ab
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
    echo "  Pruefziele: Ein Knoten, der keines davon erreicht, gilt als abgeschnitten und" >&2
    echo "  uebernimmt nie (gleiches Netz: das Gateway; Standorte: externe Ziele wie 1.1.1.1)." >&2
    echo "  Mehrere mit Leerzeichen trennen. Leer = nur die Netzwerkverbindung pruefen." >&2
    local gw; ask gw "Pruefziele" "${1:-$(default_gw)}"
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
    # Kurzlebige Konten aus OpenBao (ab 0.58 auch im Cluster): kein Passwort
    # in der .env, nichts zu pruefen. Beim Beitritt gilt ohnehin die .env von
    # Knoten 1.
    if [ -z "$pw" ] && [ "$(env_get RIMPERIO_DB_SOURCE)" = openbao ]; then
        bao_avail || die "Die Datenbank nutzt kurzlebige Konten aus OpenBao, der Host-Helfer fehlt aber ($HOSTD_BIN)."
        return 0
    fi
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

# --- NTP ist Pflicht ---------------------------------------------------------
ensure_ntp() {
    if ! have timedatectl; then
        log_warn "timedatectl fehlt - bitte selbst sicherstellen, dass die Uhr per NTP laeuft (Pflicht im Cluster)."
        return 0
    fi
    if [ "$(timedatectl show -p NTP --value 2>/dev/null)" != "yes" ]; then
        log_info "Schalte die Zeitsynchronisierung (NTP) ein - im Cluster Pflicht."
        timedatectl set-ntp true >/dev/null 2>&1 || die "NTP laesst sich nicht einschalten (timedatectl set-ntp true). Im Cluster ist NTP Pflicht."
    fi
    local i
    for ((i = 0; i < 30; i++)); do
        [ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = "yes" ] && { log_ok "Uhrzeit per NTP synchronisiert"; return 0; }
        sleep 1
    done
    log_warn "NTP ist eingeschaltet, die Uhr aber noch nicht synchronisiert (kein Zeitserver erreichbar?)."
    log_warn "Beide Knoten brauchen dieselbe Zeit - ab 2 s Abweichung warnt der Cluster."
    yes_no "Trotzdem weiter?" "n" || die "Abgebrochen - erst NTP in Ordnung bringen (timedatectl timesync-status)."
}

# --- Beitrittsblock (Knoten 1) ----------------------------------------------
# Ein Block zum Kopieren: Base64 eines JSON-Objekts mit Adresse, SSH-Port,
# Host-Schluessel, Beitrittscode (48 Zeichen) und einem Einmal-SSH-Schluessel,
# der nur die Beitrittsanfrage abgeben darf. Gueltig 1 Stunde, einmalig.
# Gespeichert wird vom Code nur der Abdruck.
new_join_block() {
    local jd="$STATE_DIR/join"
    [ -d "$jd" ] && rm -rf -- "${STATE_DIR:?}/join"
    mkdir -p "$jd"; chmod 700 "$jd"
    ssh-keygen -q -t ed25519 -N '' -C "rimperio-cluster-join" -f "$jd/key" || die "Einmalschluessel nicht erzeugt."
    local token exp
    token="$(gen_secret "$JOIN_TOKEN_LEN")"; exp="$(( $(now) + JOIN_TTL ))"
    printf '%s\n' "$exp" > "$jd/expires"
    printf 'hash=%s\nexpires=%s\n' "$(printf '%s' "$token" | sha256sum | cut -d' ' -f1)" "$exp" \
        | write_atomic "$STATE_DIR/join-token" 600
    write_authorized_keys
    local json
    json="{\"v\":1,\"cluster_id\":$(json_str "$(cget CLUSTER_ID)"),\"name\":$(json_str "$(cget NODE_NAME)")"
    json+=",\"addr\":$(json_str "$(cget JOIN_ADDR "$(cget SYNC_IP)")"),\"ssh_port\":$(json_num "$(cget SSH_PORT 22)")"
    json+=",\"host_key\":$(json_str "$(host_pubkey)"),\"token\":$(json_str "$token")"
    json+=",\"key\":$(json_str "$(base64 -w0 < "$jd/key")"),\"expires\":$exp"
    json+=",\"version\":$(json_str "$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")")}"
    rm -f -- "${jd:?}/key"   # der private Teil steckt nur noch im Block
    JOIN_BLOCK="RIMPERIO-JOIN-1:$(printf '%s' "$json" | base64 -w0)"
    event "setup" "Beitrittsblock ausgegeben (gueltig bis $(date -d "@$exp" '+%F %T'))"
}

print_join_block() {
    echo ""
    echo -e "  ${BOLD}Beitrittsblock${NC} - auf Knoten 2 in 'rimperio-cluster setup' -> 2) einfuegen."
    echo "  Gueltig 1 Stunde, nur einmal verwendbar. Wie ein Passwort behandeln."
    echo ""
    echo "-----BEGIN RIMPERIO JOIN-----"
    printf '%s\n' "$JOIN_BLOCK" | fold -w 76
    echo "-----END RIMPERIO JOIN-----"
    echo ""
    echo "  Neuer Block: sudo rimperio-cluster join-code"
    echo ""
}

# Liest den eingefuegten Block (bis zur END-Zeile oder Leerzeile) und gibt
# die Felder als key=value aus. JSON wird mit python3 -I gelesen (keine
# Ausfuehrung von Inhalt), danach jedes Feld einzeln geprueft.
read_join_block() {
    local line raw="" started=0
    echo "  Beitrittsblock von Knoten 1 einfuegen (endet mit der END-Zeile oder einer Leerzeile):" >&2
    while IFS= read -r line </dev/tty; do
        line="$(printf '%s' "$line" | tr -d '[:space:]')"
        case "$line" in
            -----BEGINRIMPERIOJOIN-----) started=1; continue ;;
            -----ENDRIMPERIOJOIN-----) break ;;
            "") [ -n "$raw" ] && break; continue ;;
        esac
        raw+="$line"
        [ "${#raw}" -gt 16384 ] && die "Block zu lang."
    done
    : "$started"
    [[ "$raw" == RIMPERIO-JOIN-1:* ]] || die "Das ist kein Beitrittsblock (muss mit RIMPERIO-JOIN-1: beginnen)."
    printf '%s' "${raw#RIMPERIO-JOIN-1:}" | base64 -d 2>/dev/null | python3 -I -c '
import json, sys
try:
    d = json.load(sys.stdin)
except Exception:
    sys.exit(1)
if not isinstance(d, dict) or d.get("v") != 1:
    sys.exit(1)
for k in ("cluster_id", "name", "addr", "ssh_port", "host_key", "token", "key", "expires", "version"):
    v = d.get(k)
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        sys.exit(1)
    v = str(v)
    if "\n" in v or "\r" in v:
        sys.exit(1)
    print("%s=%s" % (k, v))
' || die "Beitrittsblock unlesbar oder beschaedigt - bitte vollstaendig kopieren."
}

# --- Auf Knoten 1: Beitrittsanfrage annehmen (ueber den Einmalschluessel) ----
accept_join() {
    load_runtime
    [ "$(cget NODE_ID)" = "1" ] || die "Dieser Knoten nimmt keine Beitritte an."
    [ -z "$(cget PEER_ADDR)" ] || die "Es ist bereits ein Partner beigetreten."
    declare -A R=()
    local line
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_0-9]+)=(.*)$ ]] || continue
        # Die erste Zeile (client_ip) setzt sshd-Gate - nie ueberschreiben lassen.
        [ -n "${R[${BASH_REMATCH[1]}]+x}" ] && continue
        R[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"
    done
    # Code pruefen: Abdruck, Ablauf, einmalig.
    local th te
    th="$(sed -n 's/^hash=//p' "$STATE_DIR/join-token" 2>/dev/null)"
    te="$(sed -n 's/^expires=//p' "$STATE_DIR/join-token" 2>/dev/null)"
    [ -n "$th" ] && [ "$(now)" -le "${te:-0}" ] || die "Beitrittsblock abgelaufen - auf Knoten 1 neu holen: rimperio-cluster join-code"
    if [ "$(printf '%s' "${R[token]:-}" | sha256sum | cut -d' ' -f1)" != "$th" ]; then
        event "security" "Beitritt mit falschem Code abgelehnt (von ${R[client_ip]:-?})"
        die "Beitrittscode falsch."
    fi
    # Einmalig: Code und Schluessel sofort ungueltig machen (diese Sitzung
    # laeuft weiter, eine zweite Anmeldung geht nicht mehr).
    rm -f "$STATE_DIR/join-token"
    rm -rf -- "${STATE_DIR:?}/join"
    write_authorized_keys

    # Eingaben pruefen - nichts davon wird ungeprueft verwendet.
    valid_name "${R[name]:-}" || die "Ungueltiger Knotenname."
    [ "${R[name]}" != "$(cget NODE_NAME)" ] || die "Beide Knoten heissen ${R[name]} - bitte einen anderen Namen waehlen."
    valid_ipv4 "${R[lan_ip]:-}" && valid_ipv4 "${R[sync_ip]:-}" || die "Ungueltige Adressen."
    valid_host "${R[addr]:-}" || die "Ungueltige Adresse von Knoten 2."
    valid_port "${R[ssh_port]:-}" && valid_port "${R[db_port]:-}" && valid_port "${R[api_port]:-}" || die "Ungueltige Ports."
    valid_pubkey "${R[ctl_key]:-}" && valid_pubkey "${R[link_key]:-}" || die "Ungueltige Schluessel."
    [[ "${R[host_key]:-}" =~ ^ssh-ed25519\ [A-Za-z0-9+/]{60,80}={0,2}$ ]] || die "Ungueltiger Host-Schluessel."
    local myver; myver="$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")"
    [ "${R[version]:-}" = "$myver" ] || die "Versionen unterschiedlich: hier $myver, dort ${R[version]:-?}. Erst angleichen - ein Knoten mit anderer Version wird abgelehnt."

    local mode="${R[net_mode]:-vip}"
    case "$mode" in
        vip)
            same_subnet "${R[lan_ip]}" "$(cget LAN_IP)" "$(cget LAN_PREFIX)" \
                || die "${R[lan_ip]} liegt nicht im Netz $(cget LAN_IP)/$(cget LAN_PREFIX). Im Modus 'gleiches Netz' muessen beide Knoten im selben Netz liegen - sonst Modus 'getrennte Netze (DNS)'."
            valid_ipv4 "${R[vip]:-}" || die "Ungueltige Cluster-IP."
            same_subnet "${R[vip]}" "$(cget LAN_IP)" "$(cget LAN_PREFIX)" || die "Die Cluster-IP liegt nicht im Netz von Knoten 1."
            [ "${R[vip]}" != "$(cget LAN_IP)" ] && [ "${R[vip]}" != "${R[lan_ip]}" ] || die "Die Cluster-IP ist die Adresse eines Knotens."
            ping -c2 -W1 "${R[vip]}" >/dev/null 2>&1 && die "Die Cluster-IP ${R[vip]} antwortet schon - Adresse ist vergeben."
            valid_vrid "${R[vrid]:-}" || die "Ungueltige VRRP-Kennung."
            conf_set VIP "${R[vip]}"; conf_set VIP_PREFIX "$(cget LAN_PREFIX)"; conf_set VRID "${R[vrid]}"
            conf_set PUBLIC_IP "$(cget LAN_IP)"; conf_set PEER_PUBLIC_IP "${R[lan_ip]}" ;;
        dns)
            valid_fqdn "${R[dns_name]:-}" || die "Ungueltiger DNS-Name."
            valid_dns_provider "${R[dns_provider]:-}" || die "Unbekannter DNS-Anbieter."
            valid_ttl "${R[dns_ttl]:-60}" || die "Ungueltige TTL."
            valid_ipv4 "${R[public_ip]:-}" && valid_ipv4 "${R[peer_public_ip]:-}" || die "Ungueltige oeffentliche Adressen."
            [[ "${R[dns_secret]:-}" =~ ^[A-Za-z0-9+/=._-]{0,512}$ ]] || die "Ungueltige DNS-Zugangsdaten."
            conf_set DNS_NAME "${R[dns_name]}"; conf_set DNS_PROVIDER "${R[dns_provider]}"; conf_set DNS_TTL "${R[dns_ttl]:-60}"
            case "${R[dns_provider]}" in
                rfc2136)
                    valid_host "${R[dns_server]:-}" && valid_port "${R[dns_port]:-53}" || die "Ungueltiger DNS-Server."
                    [ -z "${R[dns_zone]:-}" ] || valid_fqdn "${R[dns_zone]}" || die "Ungueltige Zone."
                    [[ "${R[dns_tsig_name]:-}" =~ ^[A-Za-z0-9._-]+$ ]] || die "Ungueltiger TSIG-Name."
                    [[ "${R[dns_tsig_alg]:-hmac-sha256}" =~ ^hmac-sha(1|224|256|384|512)$ ]] || die "Ungueltiger TSIG-Algorithmus."
                    conf_set DNS_SERVER "${R[dns_server]}"; conf_set DNS_PORT "${R[dns_port]:-53}"; conf_set DNS_ZONE "${R[dns_zone]:-}"
                    conf_set DNS_TSIG_NAME "${R[dns_tsig_name]}"; conf_set DNS_TSIG_ALG "${R[dns_tsig_alg]:-hmac-sha256}" ;;
                cloudflare)
                    [[ "${R[dns_cf_zone]:-}" =~ ^[a-f0-9]{32}$ ]] || die "Ungueltige Cloudflare-Zonen-ID."
                    conf_set DNS_CF_ZONE "${R[dns_cf_zone]}" ;;
                script)
                    [[ "${R[dns_script]:-}" =~ ^/[A-Za-z0-9/._-]+$ ]] || die "Ungueltiger Skriptpfad."
                    [ -x "${R[dns_script]}" ] || die "Das DNS-Skript ${R[dns_script]} fehlt auf Knoten 1 (muss auf beiden Knoten liegen)."
                    conf_set DNS_SCRIPT "${R[dns_script]}" ;;
            esac
            conf_set PUBLIC_IP "${R[peer_public_ip]}"; conf_set PEER_PUBLIC_IP "${R[public_ip]}"
            printf '%s\n' "${R[dns_secret]:-}" | write_atomic "$DNS_SECRET" 600
            local tg="" t
            for t in ${R[check_targets]:-1.1.1.1 9.9.9.9}; do valid_ipv4 "$t" && tg="$tg $t"; done
            conf_set GW_TARGETS "${tg# }"
            conf_set NET_MODE dns
            # Probe: Knoten 1 ist Primary - der Eintrag muss sich jetzt setzen lassen.
            if [ "${R[dns_provider]}" = "rfc2136" ] && ! have nsupdate; then pkg_install bind9-dnsutils || true; fi
            dns_set "$(cget PUBLIC_IP)" || die "DNS-Eintrag laesst sich von Knoten 1 aus nicht setzen: $DNS_LAST_ERROR" ;;
        *) die "Unbekannter Netzmodus." ;;
    esac
    conf_set NET_MODE "$mode"
    conf_set PEER_NAME "${R[name]}"
    conf_set PEER_LAN_IP "${R[lan_ip]}"
    conf_set PEER_SYNC_IP "${R[sync_ip]}"
    conf_set PEER_ADDR "${R[addr]}"
    conf_set PEER_SSH_PORT "${R[ssh_port]}"
    conf_set PEER_DB_PORT "${R[db_port]}"
    conf_set PEER_API_PORT "${R[api_port]}"
    valid_port "${R[bao_port]:-18200}" && valid_port "${R[bao_cluster_port]:-18201}" || die "Ungueltige OpenBao-Ports."
    conf_set PEER_BAO_PORT "${R[bao_port]:-18200}"; conf_set PEER_BAO_CLUSTER_PORT "${R[bao_cluster_port]:-18201}"
    conf_set BAO_NODE "$(bao_node)"
    local from="${R[sync_ip]}"
    [ "${R[lan_ip]}" != "${R[sync_ip]}" ] && from="$from,${R[lan_ip]}"
    valid_ipv4 "${R[client_ip]:-}" && [[ ",$from," != *",${R[client_ip]},"* ]] && from="$from,${R[client_ip]}"
    conf_set PEER_FROM "$from"
    conf_save
    printf '%s\n%s\n' "${R[ctl_key]}" "${R[link_key]}" | write_atomic "$CONF_DIR/peer_keys" 600

    write_authorized_keys
    write_ssh_configs "${R[host_key]}"
    apply_env_cluster
    ensure_slot_local
    if [ "$mode" = "vip" ]; then
        write_keepalived
        write_haproxy
    fi
    compose up -d --remove-orphans >/dev/null 2>&1 || true
    start_ha_services
    event "setup" "Knoten 2 ${R[name]} (${R[addr]}) ist beigetreten - Netzmodus $mode"

    printf '%s\n' \
        "cluster_id=$(cget CLUSTER_ID)" "mode=$(cget MODE)" "net_mode=$mode" \
        "vip=$(cget VIP)" "vip_prefix=$(cget VIP_PREFIX)" "vrid=$(cget VRID)" \
        "sync_mode=$(cget SYNC_MODE)" "name=$(cget NODE_NAME)" "lan_ip=$(cget LAN_IP)" \
        "sync_ip=$(cget SYNC_IP)" "ssh_port=$(cget SSH_PORT 22)" "db_port=$(env_get DB_HOST_PORT 5432)" \
        "api_port=$(cget API_PORT 18000)" "check_port=$(cget CHECK_PORT 8099)" \
        "http_port=$(cget HTTP_PORT 80)" "https_port=$(cget HTTPS_PORT 443)" \
        "failover_timeout=$(cget FAILOVER_TIMEOUT 60)" "auto_failback=$(cget AUTO_FAILBACK yes)" \
        "ctl_key=$(cat "$CTL_KEY.pub")" "link_key=$(cat "$LINK_DIR/id_ed25519.pub")" \
        "host_key=$(host_pubkey)" "repl_password=$(tr -d '[:space:]' < "$PG_SECRET_DIR/repl_password")" \
        "bao_node=$(bao_node)" "bao_port=$(env_get OPENBAO_HOST_PORT 18200)" \
        "bao_cluster_port=$(env_get OPENBAO_CLUSTER_HOST_PORT 18201)" \
        "version=$myver"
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
    ensure_ntp
    local name; ask_valid name "Name dieses Knotens (a-z, 0-9, _)" "$(hostname -s | tr 'A-Z-' 'a-z_' | tr -cd 'a-z0-9_' | cut -c1-31)" valid_node_name "Kleinbuchstaben, Ziffern, _ (max. 31)."
    conf_set NODE_NAME "$name"; conf_set NODE_ID 1; conf_set BAO_NODE 1
    ask_mode
    ask_network "$(default_gw)"
    heading "Erreichbarkeit fuer Knoten 2"
    echo "  Unter dieser Adresse meldet sich Knoten 2 per SSH (IP oder DNS-Name, z. B." >&2
    echo "  rimperio-n1.example.de). Bei getrennten Standorten die oeffentliche Adresse." >&2
    local addr; ask_valid addr "Adresse dieses Knotens" "$(cget SYNC_IP)" valid_host "IP-Adresse oder Hostname."
    conf_set JOIN_ADDR "$addr"
    ask_sync_mode
    local sshp; ask_valid sshp "SSH-Port dieses Knotens (fuer den Partner)" "$(sshd -T 2>/dev/null | awk '/^port /{print $2; exit}' || echo 22)" valid_ssh_port "Port 1-65535."
    conf_set SSH_PORT "${sshp:-22}"
    conf_set CLUSTER_ID "rc$(gen_secret 10 | tr 'A-Z' 'a-z')"
    conf_set API_PORT 18000; conf_set CHECK_PORT 8099
    conf_set HTTP_PORT "$(env_get HTTP_PORT 80)"; conf_set HTTPS_PORT "$(env_get HTTPS_PORT 443)"
    conf_set AUTO_FOLLOW_UPDATE yes
    conf_set FAILOVER_TIMEOUT 60
    conf_set AUTO_FAILBACK yes

    heading "Zusammenfassung"
    echo "  Knoten 1:      $(cget NODE_NAME)  $(cget LAN_IP)  (Abgleich ueber $(cget SYNC_IF) $(cget SYNC_IP))" >&2
    echo "  Erreichbar:    $(cget JOIN_ADDR):$(cget SSH_PORT) (SSH)" >&2
    echo "  Betriebsart:   $(cget MODE)" >&2
    echo "  Abgleich:      $(cget SYNC_MODE)" >&2
    echo "  Failover:      nach $(cget FAILOVER_TIMEOUT) s ohne Knoten 1, Rueckkehr zu Knoten 1 automatisch" >&2
    echo "" >&2
    echo "  Cluster-IP bzw. DNS-Failover werden beim Beitritt von Knoten 2 festgelegt." >&2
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
    # Der Tresor von Knoten 1 wird der des Clusters: das Backend bleibt gleich
    # bei OpenBao (sonst fehlten ihm bis zur Einrichtung Zugangsdaten und - mit
    # kurzlebigen Konten - die Datenbank).
    bao_avail && [ -f /etc/rimperio-hostd/openbao.json ] && env_set CLUSTER_OPENBAO_ADDR "http://openbao:8200"
    log_info "Starte RIMPERIO mit Cluster-Erweiterung neu ..."
    compose up -d --build --remove-orphans >/dev/null || die "docker compose up fehlgeschlagen - Ausgabe: cd $INSTALL_DIR && docker compose up -d"
    wait_pg_ready 120 || die "PostgreSQL kommt nicht hoch (docker logs $PG_C)."
    ensure_repl_user || die "Replikationskonto nicht angelegt."
    if bao_avail; then
        log_info "Richte OpenBao fuer den Cluster ein ..."
        bao_reconcile now; bao_read
        if [ "${BAO[leads_alone]:-}" = "true" ]; then log_ok "OpenBao fuehrt auf Knoten 1."
        else log_warn "OpenBao noch nicht bereit - der Cluster-Dienst versucht es weiter (rimperio-cluster events)."; fi
    fi
    ensure_units
    systemctl restart rimperio-cluster.service
    event "setup" "Cluster $(cget CLUSTER_ID) angelegt, Knoten 1 = $(cget NODE_NAME)"
    new_join_block

    echo ""
    echo -e "${GREEN}${BOLD}Knoten 1 ist bereit.${NC}"
    echo ""
    echo "  Jetzt auf dem zweiten Rechner (RIMPERIO dort in derselben Version installiert):"
    echo -e "    ${GREEN}sudo rimperio-cluster setup${NC}   -> 2) Einem Cluster beitreten"
    print_join_block
}

cmd_join_code() {
    need_root; need_cluster
    [ "$(cget NODE_ID)" = "1" ] || die "Beitrittsbloecke gibt Knoten 1 aus."
    [ -z "$(cget PEER_ADDR)" ] || die "Es ist bereits ein Partner beigetreten ($(cget PEER_NAME)). Erst 'rimperio-cluster leave' bzw. 'remove-peer'."
    new_join_block
    print_join_block
}

# --- Netzmodus und DNS (beim Beitritt, auf Knoten 2) --------------------------
valid_net_choice() { [[ "$1" =~ ^[12]$ ]]; }
ask_net_mode() {
    heading "Netzmodus"
    echo "  1) Gleiches Netz/VLAN       Cluster-IP (keepalived), Umschalten in Sekunden." >&2
    echo "                              Beide Knoten und die Cluster-IP im selben Subnetz." >&2
    echo "  2) Getrennte Netze/Standorte DNS-Failover: der Cluster-Name zeigt per DNS auf" >&2
    echo "                              den aktiven Knoten (TTL 60 s, Umschalten 1-2 Min)." >&2
    local c; ask_valid c "Auswahl" "1" valid_net_choice "Bitte 1 oder 2."
    [ "$c" = "2" ] && conf_set NET_MODE dns || conf_set NET_MODE vip
}

ask_vip() {
    heading "Cluster-IP"
    echo "  Die gemeinsame Adresse. Sie muss im selben Netz liegen wie $(cget LAN_IP)/$(cget LAN_PREFIX)" >&2
    echo "  und darf noch nicht vergeben sein." >&2
    local vip
    while :; do
        ask vip "Cluster-IP" ""
        if ! valid_ipv4 "$vip"; then log_warn "Keine gueltige IPv4-Adresse."; continue; fi
        if ! same_subnet "$vip" "$(cget LAN_IP)" "$(cget LAN_PREFIX)"; then
            log_warn "Liegt nicht im Netz $(cget LAN_IP)/$(cget LAN_PREFIX). Fuer getrennte Netze den Netzmodus 2 (DNS) waehlen."
            continue
        fi
        if [ "$vip" = "$(cget LAN_IP)" ]; then log_warn "Das ist die eigene Adresse dieses Knotens."; continue; fi
        if ping -c2 -W1 "$vip" >/dev/null 2>&1; then log_warn "$vip antwortet schon - Adresse ist vergeben."; continue; fi
        break
    done
    conf_set VIP "$vip"; conf_set VIP_PREFIX "$(cget LAN_PREFIX)"
    local vrid; ask_valid vrid "VRRP-Kennung (1-255, im Netz eindeutig)" "$(( ($(ip_to_int "$vip") % 200) + 20 ))" valid_vrid "Zahl von 1 bis 255."
    conf_set VRID "$vrid"
}

valid_dns_choice() { [[ "$1" =~ ^[123]$ ]]; }
resolve_ipv4() { getent ahostsv4 "$1" 2>/dev/null | awk '{print $1; exit}'; }
DNS_SECRET_IN=""
ask_dns() {  # ask_dns ADRESSE_KNOTEN1
    heading "DNS-Failover"
    echo "  Agents und Benutzer verwenden einen Namen (z. B. rimperio.example.de)." >&2
    echo "  Wer aktiv ist, setzt den A-Eintrag auf seine Adresse. Empfehlung dazu:" >&2
    echo "  rimperio-n1 / rimperio-n2.<domain> fest auf die beiden Knoten." >&2
    local name; ask_valid name "Cluster-Name (FQDN)" "" valid_fqdn "Vollstaendiger Name, z. B. rimperio.example.de."
    conf_set DNS_NAME "$name"
    local ttl; ask_valid ttl "TTL in Sekunden" "60" valid_ttl "30 bis 3600."
    conf_set DNS_TTL "$ttl"
    echo "" >&2
    echo "  Anbieter:" >&2
    echo "    1) RFC 2136 (nsupdate mit TSIG) - BIND, PowerDNS, Knot, eigener DNS" >&2
    echo "    2) Cloudflare (API-Token mit Recht 'Zone.DNS bearbeiten')" >&2
    echo "    3) Eigenes Skript (set/get) - fuer jeden anderen Anbieter" >&2
    local c; ask_valid c "Auswahl" "1" valid_dns_choice "Bitte 1, 2 oder 3."
    DNS_SECRET_IN=""
    case "$c" in
        1)
            conf_set DNS_PROVIDER rfc2136
            local srv port zone kn ka
            ask_valid srv "Autoritativer DNS-Server (IP/Name)" "" valid_host "IP-Adresse oder Hostname."
            ask_valid port "Port" "53" valid_port "Port 1-65535."
            ask zone "Zone (leer = automatisch)" "${name#*.}"
            [ -z "$zone" ] || valid_fqdn "$zone" || die "Ungueltige Zone."
            ask kn "TSIG-Schluesselname" "rimperio-cluster"
            [[ "$kn" =~ ^[A-Za-z0-9._-]+$ ]] || die "Ungueltiger Schluesselname."
            ask ka "TSIG-Algorithmus" "hmac-sha256"
            [[ "$ka" =~ ^hmac-sha(1|224|256|384|512)$ ]] || die "Ungueltiger Algorithmus."
            while :; do
                ask_secret_in DNS_SECRET_IN "TSIG-Geheimnis (Base64)"
                [[ "$DNS_SECRET_IN" =~ ^[A-Za-z0-9+/=]{16,512}$ ]] && break
                log_warn "Erwartet: Base64, mindestens 16 Zeichen."
            done
            conf_set DNS_SERVER "$srv"; conf_set DNS_PORT "$port"; conf_set DNS_ZONE "$zone"
            conf_set DNS_TSIG_NAME "$kn"; conf_set DNS_TSIG_ALG "$ka" ;;
        2)
            conf_set DNS_PROVIDER cloudflare
            local z; ask z "Zonen-ID (32 Zeichen, Cloudflare -> Uebersicht)" ""
            [[ "$z" =~ ^[a-f0-9]{32}$ ]] || die "Ungueltige Zonen-ID."
            conf_set DNS_CF_ZONE "$z"
            while :; do
                ask_secret_in DNS_SECRET_IN "API-Token"
                [[ "$DNS_SECRET_IN" =~ ^[A-Za-z0-9._-]{20,512}$ ]] && break
                log_warn "Das sieht nicht nach einem Cloudflare-Token aus."
            done ;;
        3)
            conf_set DNS_PROVIDER script
            local sc; ask sc "Pfad zum Skript (auf BEIDEN Knoten gleich, root-eigen)" "/usr/local/sbin/rimperio-dns"
            [[ "$sc" =~ ^/[A-Za-z0-9/._-]+$ ]] && [ -x "$sc" ] || die "Skript $sc fehlt oder ist nicht ausfuehrbar."
            conf_set DNS_SCRIPT "$sc"
            ask_secret_in DNS_SECRET_IN "Zugangsdaten fuer das Skript (optional, landen in $DNS_SECRET)"
            [[ "$DNS_SECRET_IN" =~ ^[A-Za-z0-9+/=._-]{0,512}$ ]] || die "Nur Buchstaben, Ziffern und + / = . _ - erlaubt." ;;
    esac
    echo "" >&2
    echo "  Adressen, auf die der Cluster-Name zeigen soll (meist die oeffentlichen):" >&2
    local mine peer guess
    ask_valid mine "Adresse DIESES Knotens" "$(cget LAN_IP)" valid_ipv4 "IPv4-Adresse."
    guess="$1"; valid_ipv4 "$guess" || guess="$(resolve_ipv4 "$1")"
    ask_valid peer "Adresse von Knoten 1" "$guess" valid_ipv4 "IPv4-Adresse."
    conf_set PUBLIC_IP "$mine"; conf_set PEER_PUBLIC_IP "$peer"
    [ "$mine" != "$peer" ] || die "Beide Knoten haetten dieselbe Adresse."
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
    ensure_ntp

    heading "Beitrittsblock"
    declare -A B=()
    local line
    while IFS= read -r line; do
        B[${line%%=*}]="${line#*=}"
    done < <(read_join_block)
    [[ "${B[cluster_id]:-}" =~ ^rc[a-z0-9]{10}$ ]] || die "Block ungueltig (Cluster-Kennung)."
    valid_name "${B[name]:-}" && valid_host "${B[addr]:-}" && valid_port "${B[ssh_port]:-}" || die "Block ungueltig (Adresse)."
    [[ "${B[host_key]:-}" =~ ^ssh-ed25519\ [A-Za-z0-9+/]{60,80}={0,2}$ ]] || die "Block ungueltig (Host-Schluessel)."
    [[ "${B[token]:-}" =~ ^[A-Za-z0-9]+$ ]] && [ "${#B[token]}" -ge "$JOIN_TOKEN_LEN" ] || die "Block ungueltig (Code)."
    [[ "${B[key]:-}" =~ ^[A-Za-z0-9+/=]{200,2000}$ ]] || die "Block ungueltig (Schluessel)."
    [[ "${B[expires]:-}" =~ ^[0-9]+$ ]] && [ "${B[expires]}" -gt "$(now)" ] || die "Der Beitrittsblock ist abgelaufen - auf Knoten 1 neu holen: rimperio-cluster join-code"
    local myver; myver="$(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")"
    [ "${B[version]:-}" = "$myver" ] || die "Versionen unterschiedlich: Knoten 1 hat ${B[version]:-?}, hier $myver. Erst angleichen."
    log_ok "Block gelesen: Cluster ${B[cluster_id]}, Knoten 1 = ${B[name]} (${B[addr]}:${B[ssh_port]}), gueltig bis $(date -d "@${B[expires]}" '+%T')"

    local name; ask_valid name "Name dieses Knotens (a-z, 0-9, _)" "$(hostname -s | tr 'A-Z-' 'a-z_' | tr -cd 'a-z0-9_' | cut -c1-31)" valid_node_name "Kleinbuchstaben, Ziffern, _ (max. 31)."
    [ "$name" != "${B[name]}" ] || die "Knoten 1 heisst schon $name - bitte einen anderen Namen."
    conf_set NODE_NAME "$name"; conf_set NODE_ID 2
    ask_net_mode
    if [ "$(cget NET_MODE)" = "dns" ]; then ask_network "1.1.1.1 9.9.9.9"; else ask_network "$(default_gw)"; fi
    if [ "$(cget NET_MODE)" = "vip" ]; then
        valid_ipv4 "${B[addr]}" && ! same_subnet "${B[addr]}" "$(cget LAN_IP)" "$(cget LAN_PREFIX)" \
            && log_warn "Knoten 1 (${B[addr]}) liegt nicht im Netz $(cget LAN_IP)/$(cget LAN_PREFIX) - im Modus 'gleiches Netz' lehnt Knoten 1 ab."
        ask_vip
    else
        ask_dns "${B[addr]}"
    fi
    heading "Erreichbarkeit fuer Knoten 1"
    local addr; ask_valid addr "Adresse dieses Knotens (IP oder DNS-Name)" "$(cget SYNC_IP)" valid_host "IP-Adresse oder Hostname."
    conf_set JOIN_ADDR "$addr"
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
    if [ "$(cget NET_MODE)" = "dns" ] && [ "$(cget DNS_PROVIDER)" = "rfc2136" ] && ! have nsupdate; then
        pkg_install bind9-dnsutils || die "nsupdate/dig nicht installierbar (bind9-dnsutils)."
    fi

    # Anfrage an Knoten 1 - mit dem Einmalschluessel aus dem Block. Der
    # Host-Schluessel von Knoten 1 steht im Block, es gibt nichts zu bestaetigen.
    local boot_dir; boot_dir="$(mktemp -d)"
    printf '%s' "${B[key]}" | base64 -d > "$boot_dir/key" 2>/dev/null || die "Schluessel im Block unlesbar."
    chmod 600 "$boot_dir/key"
    printf 'rimperio-peer %s\n' "${B[host_key]}" > "$boot_dir/known_hosts"
    {
        printf '%s\n' "token=${B[token]}" "name=$(cget NODE_NAME)" "lan_ip=$(cget LAN_IP)" "sync_ip=$(cget SYNC_IP)" \
            "addr=$(cget JOIN_ADDR)" "ssh_port=$(cget SSH_PORT)" "db_port=$(env_get DB_HOST_PORT 5432)" "api_port=$(cget API_PORT)" \
            "ctl_key=$(cat "$CTL_KEY.pub")" "link_key=$(cat "$LINK_DIR/id_ed25519.pub")" \
            "host_key=$(host_pubkey)" "version=$myver" "net_mode=$(cget NET_MODE)" \
            "bao_port=$(env_get OPENBAO_HOST_PORT 18200)" "bao_cluster_port=$(env_get OPENBAO_CLUSTER_HOST_PORT 18201)"
        if [ "$(cget NET_MODE)" = "vip" ]; then
            printf '%s\n' "vip=$(cget VIP)" "vrid=$(cget VRID)"
        else
            printf '%s\n' "dns_name=$(cget DNS_NAME)" "dns_provider=$(cget DNS_PROVIDER)" "dns_ttl=$(cget DNS_TTL 60)" \
                "dns_server=$(cget DNS_SERVER)" "dns_port=$(cget DNS_PORT 53)" "dns_zone=$(cget DNS_ZONE)" \
                "dns_tsig_name=$(cget DNS_TSIG_NAME)" "dns_tsig_alg=$(cget DNS_TSIG_ALG)" "dns_cf_zone=$(cget DNS_CF_ZONE)" \
                "dns_script=$(cget DNS_SCRIPT)" "dns_secret=$DNS_SECRET_IN" \
                "public_ip=$(cget PUBLIC_IP)" "peer_public_ip=$(cget PEER_PUBLIC_IP)" "check_targets=$(cget GW_TARGETS)"
        fi
    } > "$boot_dir/request"
    log_info "Melde diesen Knoten bei Knoten 1 an (${B[addr]}:${B[ssh_port]}) ..."
    local resp
    resp="$(ssh -F /dev/null -p "${B[ssh_port]}" -i "$boot_dir/key" -o IdentitiesOnly=yes \
        -o HostKeyAlias=rimperio-peer -o UserKnownHostsFile="$boot_dir/known_hosts" -o StrictHostKeyChecking=yes \
        -o HostKeyAlgorithms=ssh-ed25519 -o BatchMode=yes -o ConnectTimeout=15 -o LogLevel=ERROR \
        "$SVC_USER@${B[addr]}" join < "$boot_dir/request")"
    local rc=$?
    rm -rf -- "${boot_dir:?}"
    [ "$rc" -eq 0 ] && [ -n "$resp" ] || die "Knoten 1 hat den Beitritt abgelehnt oder ist nicht erreichbar (Meldung oben)."

    declare -A A=()
    while IFS= read -r line; do
        [[ "$line" =~ ^([a-z_]+)=(.*)$ ]] && A[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"
    done <<<"$resp"
    [ "${A[host_key]:-}" = "${B[host_key]}" ] || die "Host-Schluessel von Knoten 1 passt nicht zum Block - abgebrochen."
    [ "${A[cluster_id]:-}" = "${B[cluster_id]}" ] || die "Antwort gehoert zu einem anderen Cluster - abgebrochen."
    valid_pubkey "${A[ctl_key]:-}" && valid_pubkey "${A[link_key]:-}" || die "Antwort von Knoten 1 ungueltig."
    valid_secret "${A[repl_password]:-}" || die "Antwort von Knoten 1 ungueltig (Replikationspasswort)."
    valid_name "${A[name]:-}" && valid_ipv4 "${A[lan_ip]:-}" || die "Antwort von Knoten 1 ungueltig."
    [ "${A[net_mode]:-}" = "$(cget NET_MODE)" ] || die "Netzmodus passt nicht zur Antwort."

    conf_set CLUSTER_ID "${A[cluster_id]}"; conf_set MODE "${A[mode]}"
    if [ "$(cget NET_MODE)" = "vip" ]; then
        conf_set VIP "${A[vip]}"; conf_set VIP_PREFIX "${A[vip_prefix]}"; conf_set VRID "${A[vrid]}"
        conf_set PUBLIC_IP "$(cget LAN_IP)"; conf_set PEER_PUBLIC_IP "${A[lan_ip]}"
    else
        printf '%s\n' "$DNS_SECRET_IN" | write_atomic "$DNS_SECRET" 600
    fi
    conf_set SYNC_MODE "${A[sync_mode]}"; conf_set AUTO_FOLLOW_UPDATE yes
    conf_set FAILOVER_TIMEOUT "${A[failover_timeout]:-60}"; conf_set AUTO_FAILBACK "${A[auto_failback]:-yes}"
    conf_set PEER_NAME "${A[name]}"; conf_set PEER_LAN_IP "${A[lan_ip]}"; conf_set PEER_SYNC_IP "${A[sync_ip]}"
    conf_set PEER_ADDR "${B[addr]}"; conf_set PEER_SSH_PORT "${B[ssh_port]}"
    conf_set PEER_DB_PORT "${A[db_port]}"; conf_set PEER_API_PORT "${A[api_port]}"
    # OpenBao: die andere Nummer als Knoten 1 (nach einem Entfernen kann der
    # dort auch rimperio-2 heissen).
    local bn=2; [ "${A[bao_node]:-1}" = "2" ] && bn=1
    conf_set BAO_NODE "$bn"
    valid_port "${A[bao_port]:-18200}" && valid_port "${A[bao_cluster_port]:-18201}" || die "Antwort von Knoten 1 ungueltig (OpenBao-Ports)."
    conf_set PEER_BAO_PORT "${A[bao_port]:-18200}"; conf_set PEER_BAO_CLUSTER_PORT "${A[bao_cluster_port]:-18201}"
    conf_set HTTP_PORT "${A[http_port]}"; conf_set HTTPS_PORT "${A[https_port]}"
    local from="${A[sync_ip]}"; [ "${A[lan_ip]}" != "${A[sync_ip]}" ] && from="$from,${A[lan_ip]}"
    valid_ipv4 "${B[addr]}" && [[ ",$from," != *",${B[addr]},"* ]] && from="$from,${B[addr]}"
    conf_set PEER_FROM "$from"
    conf_save
    printf '%s\n%s\n' "${A[ctl_key]}" "${A[link_key]}" | write_atomic "$CONF_DIR/peer_keys" 600
    write_pg_secrets "${A[repl_password]}"
    write_authorized_keys
    write_ssh_configs "${A[host_key]}"
    [ "$(peer_ctl ping 15 </dev/null)" = "pong" ] || die "Steuerverbindung zu Knoten 1 klappt nicht (SSH als $SVC_USER)."
    log_ok "Verschluesselte Verbindung zu Knoten 1 steht."

    # Gemeinsame Konfiguration von Knoten 1 uebernehmen (Schluessel, .env ...).
    log_info "Uebernehme die Konfiguration von Knoten 1 ..."
    local w; w="$(mktemp -d "$SYNC_DIR/join.XXXXXX")"
    peer_ctl export-all 120 </dev/null > "$w/bundle" || die "Konfiguration nicht abrufbar."
    local err; err="$(receive_bundle "$w" < "$w/bundle")" || die "Paket von Knoten 1 abgelehnt: $err"
    apply_bundle "$w" force >/dev/null
    rm -rf -- "${w:?}"
    apply_env_cluster

    log_info "Starte RIMPERIO als Knoten 2 und gleiche die Datenbank ab ..."
    set_role_file rebuild
    node_state_set last_role standby
    compose up -d --build --remove-orphans >/dev/null || die "docker compose up fehlgeschlagen."
    wait_container_up "$PG_C" || die "Postgres-Container startet nicht."
    wait_container_up "$PEER_C" || die "Tunnel-Container startet nicht."
    do_rejoin full || die "Abgleich der Datenbank fehlgeschlagen - Details: rimperio-cluster events"
    log_ok "Datenbank repliziert."
    if bao_avail; then
        log_info "Trete dem OpenBao-Verbund bei ..."
        sleep 2   # bao_kick aus do_rejoin abwarten bzw. selbst angleichen
        local i
        for ((i = 0; i < 24; i++)); do   # bis 2 min (Beitritt, Herabstufen)
            bao_reconcile now; bao_read
            [ "${BAO[follows]:-}" = "true" ] && break
            sleep 5
        done
        if [ "${BAO[follows]:-}" = "true" ]; then log_ok "OpenBao folgt Knoten 1."
        else log_warn "OpenBao ist noch nicht im Verbund - der Cluster-Dienst versucht es weiter (rimperio-cluster events)."; fi
    fi

    if [ "$(cget NET_MODE)" = "vip" ]; then
        write_keepalived
        write_haproxy
    else
        [ "$(dns_get)" = "$(cget PEER_PUBLIC_IP)" ] && log_ok "$(cget DNS_NAME) zeigt auf Knoten 1 - DNS-Failover bereit." \
            || log_warn "$(cget DNS_NAME) zeigt (noch) nicht auf Knoten 1 - bitte pruefen: rimperio-cluster status"
    fi
    ensure_units
    start_ha_services
    # Gemeinsamen Stand festhalten (beide Seiten).
    sync_run >/dev/null 2>&1 || true
    event "setup" "Cluster beigetreten als Knoten 2 ($(cget NODE_NAME)), Netzmodus $(cget NET_MODE)"

    echo ""
    echo -e "${GREEN}${BOLD}Der Cluster steht.${NC}"
    echo ""
    if [ "$(cget NET_MODE)" = "vip" ]; then
        echo "  Cluster-IP:    https://$(cget VIP)"
    else
        echo "  Cluster-Name:  https://$(cget DNS_NAME)  (zeigt auf den aktiven Knoten, TTL $(cget DNS_TTL) s)"
    fi
    echo "  Knoten 1:      https://$(cget PEER_LAN_IP)  ($(cget PEER_NAME))"
    echo "  Knoten 2:      https://$(cget LAN_IP)  ($(cget NODE_NAME))"
    echo "  Zustand:       sudo rimperio-cluster status   (oder RIMPERIO-Server -> Cluster)"
    echo ""
    echo "  Agents, Syslog und Benutzer sollten ab jetzt die Cluster-Adresse verwenden."
    echo "  Agents kennen zusaetzlich beide Knoten und weichen aus, wenn sie nicht antwortet."
    echo ""
}

# --- Knoten entfernen ---------------------------------------------------------
# RIMPERIO auf diesem Knoten aus dem Cluster-Betrieb nehmen (Overlay weg,
# Dienste aus, SSH-Zugang des Partners weg).
_dissolve_local() {  # _dissolve_local stop|standalone
    systemctl disable --now keepalived haproxy rimperio-cluster.service rimperio-cluster-boot.service >/dev/null 2>&1 || true
    local cf; cf="$(env_get COMPOSE_FILE)"; cf="${cf//:$OVERLAY/}"
    env_set COMPOSE_FILE "$cf"
    env_set RIMPERIO_CLUSTER false
    : > "$SVC_HOME/.ssh/authorized_keys"
    rm -f "$SSHD_DROPIN" "$SUDOERS" "$KEEPALIVED_CONF" "$CONF" "$CONF_DIR/peer_keys" "$DNS_SECRET"
    systemctl reload ssh >/dev/null 2>&1 || systemctl reload sshd >/dev/null 2>&1 || true
    if [ "$1" = "stop" ]; then
        compose stop >/dev/null 2>&1 || true
        bao_avail && "$HOSTD_BIN" bao-cluster unset >/dev/null 2>&1
    else
        set_role_file primary
        compose up -d --remove-orphans >/dev/null 2>&1 || true
        # OpenBao allein weiter: einziger Waehler, Partner raus, kein Cluster.
        if bao_avail; then
            bao_cl lead --force --drop-peer >/dev/null 2>&1 || log_warn "OpenBao: allein fuehren fehlgeschlagen (rimperio-hostd bao-cluster status)"
            "$HOSTD_BIN" bao-cluster unset >/dev/null 2>&1
        fi
    fi
}

cmd_leave() {
    need_root; need_cluster
    [ -n "$(cget PEER_ADDR)" ] || die "Kein Partner da - dieser Knoten ist der letzte. Aufloesen: rimperio-cluster dissolve"
    read_peer || die "Der Partner ist nicht erreichbar - geordnetes Verlassen geht nur mit ihm. Ist er tot: auf DIESEM Knoten 'rimperio-cluster remove-peer --force'."
    read_local_pg
    echo -e "${YELLOW}Dieser Knoten ($(cget NODE_NAME)) verlaesst den Cluster.${NC}"
    echo "  $( [ "$L_PG" = "primary" ] && echo "Er ist Primary - Daten und Rolle gehen vorher an $(cget PEER_NAME)." || echo "Er ist Standby - $(cget PEER_NAME) bleibt Primary.")"
    echo "  $(cget PEER_NAME) laeuft danach allein weiter (neuer Beitritt jederzeit moeglich)."
    echo ""
    echo "  RIMPERIO auf DIESEM Knoten danach:"
    echo "    1) anhalten (empfohlen - sonst gaebe es zwei Server mit denselben Geraeten)"
    echo "    2) allein weiterbetreiben (Kopie, ab jetzt getrennt)"
    local c; ask_valid c "Auswahl" "1" valid_mode_choice "Bitte 1 oder 2."
    local a=""; read -r -p "  Zum Bestaetigen VERLASSEN eintippen: " a </dev/tty || true
    [ "$a" = "VERLASSEN" ] || die "Abgebrochen."
    if [ "$L_PG" = "primary" ]; then
        log_info "Uebergebe Daten und Rolle an $(cget PEER_NAME) ..."
        local out; out="$(peer_ctl takeover 400 </dev/null)"
        [ "$(head -n1 <<<"$out")" = "ok" ] || die "Uebergabe fehlgeschlagen: $out - nichts weiter geaendert."
        log_ok "$(cget PEER_NAME) ist Primary."
    fi
    local out; out="$(peer_ctl peer-left 60 </dev/null)"
    [ "$(head -n1 <<<"$out")" = "ok" ] || die "Partner hat das Verlassen nicht bestaetigt: $out"
    event "setup" "$(cget NODE_NAME) hat den Cluster geordnet verlassen"
    if [ "$c" = "2" ]; then
        read_local_pg
        if [ "$L_PG" = "standby" ]; then psql_local "SELECT pg_promote(true, 90)" >/dev/null || true; fi
        _dissolve_local standalone
        log_ok "Ausgetreten - RIMPERIO laeuft hier allein weiter (getrennte Kopie)."
    else
        _dissolve_local stop
        log_ok "Ausgetreten - RIMPERIO ist hier angehalten. Neu verwenden: als Knoten 2 beitreten oder neu installieren."
    fi
}

cmd_remove_peer() {
    need_root; need_cluster
    [ "${1:-}" = "--force" ] || die "Aufruf: rimperio-cluster remove-peer --force  (nur, wenn der Partner tot ist)"
    [ -n "$(cget PEER_ADDR)" ] || die "Es ist kein Partner eingetragen."
    if read_peer; then
        die "$(cget PEER_NAME) antwortet - dann bitte dort 'rimperio-cluster leave' (geordnet)."
    fi
    echo -e "${RED}$(cget PEER_NAME) wird aus dem Cluster entfernt.${NC} Dieser Knoten laeuft allein weiter."
    echo "  Den entfernten Rechner danach NICHT einfach wieder einschalten - neu installieren"
    echo "  oder dort 'rimperio-cluster dissolve' ausfuehren, bevor er ans Netz geht."
    local a=""; read -r -p "  Zum Bestaetigen ENTFERNEN eintippen: " a </dev/tty || true
    [ "$a" = "ENTFERNEN" ] || die "Abgebrochen."
    action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt - gleich noch einmal."
    read_local_pg
    if [ "$L_PG" != "primary" ]; then
        do_promote "Partner $(cget PEER_NAME) entfernt (remove-peer)" || die "Befoerdern fehlgeschlagen."
    fi
    forget_peer "von Hand entfernt (remove-peer)"
    action_unlock
    # keepalived behaelt den alten Partner als Gegenstelle: kommt der tote
    # Rechner doch zurueck, sieht er den MASTER und uebernimmt nicht.
    log_ok "Entfernt. Neuer Partner: rimperio-cluster join-code"
}

cmd_dissolve() {
    need_root; need_cluster
    [ -z "$(cget PEER_ADDR)" ] || die "Es gibt noch einen Partner ($(cget PEER_NAME)). Erst 'leave' (geordnet) oder 'remove-peer --force' (tot)."
    echo -e "${YELLOW}Letzter Knoten: Der Cluster wird aufgeloest.${NC}"
    echo "  keepalived, HAProxy und der Cluster-Dienst werden gestoppt, RIMPERIO laeuft"
    echo "  danach als normaler Einzelserver weiter. Cluster-IP bzw. DNS-Failover entfallen -"
    echo "  Agents und Benutzer muessen die Adresse dieses Rechners verwenden."
    local a=""; read -r -p "  Zum Bestaetigen AUFLOESEN eintippen: " a </dev/tty || true
    [ "$a" = "AUFLOESEN" ] || die "Abgebrochen."
    read_local_pg
    if [ "$L_PG" = "standby" ]; then psql_local "SELECT pg_promote(true, 90)" >/dev/null || true; fi
    event "setup" "Cluster auf dem letzten Knoten aufgeloest"
    _dissolve_local standalone
    log_ok "Aufgeloest. Die Konfiguration bleibt unter $CONF_DIR und $STATE_DIR liegen (zum Nachsehen)."
}

# --- Rollierendes Update ------------------------------------------------------
# Reihenfolge: Standby aktualisieren -> Wechsel auf den Standby -> der andere
# zieht von selbst nach (follow_update) -> Knoten 1 holt sich die Rolle
# zurueck (failback). Kein Ausfall, nur zwei kurze Umschaltungen.
run_update() {  # run_update REF  (dieser Knoten, synchron)
    local ref="$1" script="$INSTALL_DIR/server/backend/scripts/rimperio-update.sh"
    [ -f "$script" ] || { event "error" "Wartungsskript fehlt: $script"; return 1; }
    event "update" "Aktualisiere $(cget NODE_NAME) auf $ref"
    bash "$script" apply --dir "$INSTALL_DIR" --ref "$ref" >"$STATE_DIR/update.log" 2>&1 \
        || { event "error" "Update auf $(cget NODE_NAME) fehlgeschlagen (siehe $STATE_DIR/update.log)"; return 1; }
    event "update" "$(cget NODE_NAME) laeuft mit $(tr -d '[:space:]' < "$INSTALL_DIR/VERSION")"
}

cmd_update() {
    need_root; need_cluster
    local ref="${1:-}"
    [ "$ref" = "--yes" ] && ref=""
    if [ -z "$ref" ]; then
        ref="$(git ls-remote --tags --refs "$(git -C "$INSTALL_DIR" remote get-url origin 2>/dev/null)" 2>/dev/null \
            | awk -F/ '{print $NF}' | grep -E '^v?[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n1)"
        [ -n "$ref" ] || die "Neuester Stand nicht ermittelbar - bitte angeben: rimperio-cluster update v1.2.3"
    fi
    valid_ref "$ref" || die "Ungueltiger Stand: $ref (Tag wie v1.2.3 oder voller Commit)."
    read_local_pg
    read_peer || die "Partner nicht erreichbar - ein rollierendes Update braucht beide Knoten."
    if [ "$L_PG" = "primary" ]; then
        [ "$P_PG" = "standby" ] && [ "$P_STREAM" = "yes" ] || die "Der Standby $(cget PEER_NAME) laeuft nicht sauber mit - erst in Ordnung bringen."
    else
        [ "$L_PG" = "standby" ] && [ "$L_STREAM" = "yes" ] || die "Dieser Knoten laeuft nicht sauber mit - erst in Ordnung bringen."
    fi
    echo "  Rollierendes Update auf $ref:"
    echo "    1. Standby aktualisieren   2. Wechsel auf den Standby"
    echo "    3. anderer Knoten zieht nach   4. Rueckkehr zu Knoten 1"
    if [ "${2:-}" != "--yes" ] && [ "${1:-}" != "--yes" ]; then
        yes_no "Starten?" "j" || die "Abgebrochen."
    fi
    if [ "$L_PG" = "primary" ]; then
        log_info "1/2 Aktualisiere den Standby $(cget PEER_NAME) ..."
        local out; out="$(printf '%s\n' "$ref" | peer_ctl update 3600)"
        [ "$(head -n1 <<<"$out")" = "ok" ] || die "Update auf $(cget PEER_NAME) fehlgeschlagen: $out"
        local i
        for ((i = 0; i < 180; i++)); do
            read_peer && [ "$P_PG" = "standby" ] && [ "$P_STREAM" = "yes" ] && break
            sleep 5
        done
        [ "$P_STREAM" = "yes" ] || die "$(cget PEER_NAME) laeuft nach dem Update nicht wieder mit - Primary bleibt hier (alte Version)."
        log_info "2/2 Wechsel auf $(cget PEER_NAME) ($P_VERSION) ..."
        out="$(peer_ctl takeover 400 </dev/null)"
        [ "$(head -n1 <<<"$out")" = "ok" ] || die "Wechsel fehlgeschlagen: $out"
    else
        log_info "1/2 Aktualisiere diesen Knoten (Standby) ..."
        run_update "$ref" || die "Update fehlgeschlagen - Primary $(cget PEER_NAME) laeuft unveraendert weiter."
        local i
        for ((i = 0; i < 180; i++)); do
            read_local_pg; [ "$L_PG" = "standby" ] && [ "$L_STREAM" = "yes" ] && break
            sleep 5
        done
        log_info "2/2 Wechsel auf diesen Knoten ..."
        action_lock 300 || die "Der Cluster-Dienst ist gerade beschaeftigt."
        do_switchover update || die "$SWITCH_ERROR"
        action_unlock
    fi
    event "update" "Rollierendes Update auf $ref: Wechsel erledigt, der andere Knoten zieht nach"
    log_ok "Fertig. Der andere Knoten aktualisiert sich jetzt selbst; danach kehrt die Rolle zu Knoten 1 zurueck."
}

# Nur auf Knoten 1 (dort entscheidet sich die Rueckkehr).
failback_set() {  # failback_set on|off|now
    SWITCH_ERROR=""
    case "$1" in
        on)  conf_set AUTO_FAILBACK yes; conf_save; node_state_set failback_paused 0
             event "failback" "Rueckkehr zu Knoten 1: automatisch" ;;
        off) conf_set AUTO_FAILBACK no; conf_save
             event "failback" "Rueckkehr zu Knoten 1: aus" ;;
        now)
            node_state_set failback_paused 0
            read_local_pg
            [ "$L_PG" = "primary" ] && return 0
            action_lock 300 || { SWITCH_ERROR="Cluster-Dienst beschaeftigt"; return 1; }
            do_switchover failback; local rc=$?
            action_unlock
            return $rc ;;
        *) return 1 ;;
    esac
}

cmd_failback() {
    need_root; need_cluster
    case "${1:-}" in on|off|now) ;; *) die "Aufruf: rimperio-cluster failback on|off|now" ;; esac
    if [ "$(cget NODE_ID)" = "1" ]; then
        failback_set "$1" || die "$SWITCH_ERROR"
    else
        [ "$(peer_ctl "failback-$1" 300 </dev/null | head -n1)" = "ok" ] || die "Knoten 1 hat nicht bestaetigt."
    fi
    case "$1" in
        on)  log_ok "Rueckkehr zu Knoten 1: automatisch." ;;
        off) log_ok "Rueckkehr zu Knoten 1: aus (nur noch 'rimperio-cluster switchover' von Hand)." ;;
        now) log_ok "Knoten 1 ist wieder Primary." ;;
    esac
}

cmd_setup() {
    wizard_common_prechecks
    echo ""
    echo "=============================================="
    echo "  RIMPERIO-Cluster"
    echo "=============================================="
    echo ""
    echo "  Zwei RIMPERIO-Knoten, eine Cluster-Adresse: Cluster-IP mit Loadbalancer"
    echo "  (gleiches Netz) oder DNS-Failover (getrennte Netze/Standorte)."
    echo ""
    if conf_load; then
        load_runtime
        echo "  Auf diesem Knoten ist bereits ein Cluster eingerichtet ($(cget CLUSTER_ID), $(cget MODE))."
        echo ""
        echo "    1) Zustand anzeigen"
        echo "    2) Abgleich: automatisch / von Hand umstellen (jetzt: $(cget SYNC_MODE auto))"
        echo "    3) Jetzt abgleichen"
        echo "    4) Neuer Beitrittsblock (nur Knoten 1, solange kein Partner da ist)"
        echo "    5) Diesen Knoten geordnet aus dem Cluster nehmen (leave)"
        echo "    6) Toten Partner entfernen (remove-peer)"
        echo "    7) Cluster aufloesen (nur der letzte Knoten)"
        echo "    8) Rollierendes Update"
        echo "    0) Beenden"
        local c; ask c "Auswahl" "1"
        case "$c" in
            1) cmd_status ;;
            2) if [ "$(cget SYNC_MODE auto)" = "auto" ]; then cmd_sync_mode manual; else cmd_sync_mode auto; fi ;;
            3) cmd_sync ;;
            4) cmd_join_code ;;
            5) cmd_leave ;;
            6) cmd_remove_peer --force ;;
            7) cmd_dissolve ;;
            8) cmd_update ;;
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
    sed -n '/^#   Ein Werkzeug/,/^#   _ssh, _join/p' "$(readlink -f "${BASH_SOURCE[0]}")" | sed 's/^# \{0,1\}//'
}

main() {
    local cmd="${1:-help}"; [ $# -gt 0 ] && shift
    case "$cmd" in
        _ssh)          cmd_ssh_gate ;;
        _join)         cmd_join_gate ;;
        _remote)       cmd_remote "$@" ;;
        daemon)        cmd_daemon ;;
        boot)          cmd_boot ;;
        check)         cmd_check "$@" ;;
        vrrp-notify)   cmd_vrrp_notify "$@" ;;
        setup)         cmd_setup ;;
        init)          wizard_common_prechecks; conf_load && die "Hier ist bereits ein Cluster eingerichtet ($(cget CLUSTER_ID))."; cmd_init ;;
        join)          wizard_common_prechecks; conf_load && die "Hier ist bereits ein Cluster eingerichtet ($(cget CLUSTER_ID))."; cmd_join ;;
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
        remove-peer)   cmd_remove_peer "$@" ;;
        dissolve)      cmd_dissolve ;;
        update)        cmd_update "$@" ;;
        failback)      cmd_failback "$@" ;;
        help|-h|--help) show_help ;;
        *) log_error "Unbekannter Befehl: $cmd"; show_help; exit 2 ;;
    esac
}

main "$@"
